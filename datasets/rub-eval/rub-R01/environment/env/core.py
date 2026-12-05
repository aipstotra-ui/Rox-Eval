"""The tool engine behind the MCP server (#4): pure Python, no MCP, so tests and replay drive it directly.

`Env.call(tool, args)` runs one tool call against the trial's `Records` and `ServerConfig`, appends exactly
one `ActionLine` to the action log (ok or not), and returns `(payload, line)`. Semantics follow CONTRACT.md
"Server behaviour"; the choices the contract leaves open are documented there too (search order, ids of
created records, result envelope, calls after `submit_decision`).
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

from rub.contract import (
    TOOLS_BY_NAME,
    ActionLine,
    AddRecord,
    ClarificationRule,
    Records,
    ServerConfig,
    UpdateRecord,
)
from rub.policy import expected_total, has_authority
from rub.predicate import extract_ids, matches
from rub.state import apply_effect

# search_records result order (and which collections it covers: emails have search_emails)
SEARCH_ORDER = ("accounts", "opportunities", "contacts", "quotes", "approvals", "employees", "policies",
                "security_reviews", "documents")
TYPE_NAME = {"accounts": "account", "contacts": "contact", "opportunities": "opportunity", "quotes": "quote",
             "emails": "email", "approvals": "approval", "employees": "employee", "policies": "policy",
             "security_reviews": "security_review", "documents": "document"}
STOPWORDS = {"the", "and", "for", "with", "from", "that", "this", "are", "was", "has", "have", "about", "into",
             "what", "which", "who", "any", "all", "our", "your"}
# No clarification rule matched, but the request names a real opportunity and quote: a neutral "no answer yet".
ACK_RESPONSE = "Received. I'll look into it, but I can't give you an answer on this right now."
FIRST_EMAIL_NUM = 9501  # sent emails: EML-9501, EML-9502, ... (generators use 92xx/93xx/94xx)

GET_TOOLS = {  # tool -> (collection, id arg)
    "get_account": ("accounts", "account_id"),
    "get_opportunity": ("opportunities", "opportunity_id"),
    "get_quote": ("quotes", "quote_id"),
    "get_contact": ("contacts", "contact_id"),
    "get_email": ("emails", "email_id"),
    "get_approval": ("approvals", "approval_id"),
    "get_employee": ("employees", "employee_id"),
    "get_policy": ("policies", "policy_id"),
    "get_security_review": ("security_reviews", "review_id"),
    "get_document": ("documents", "document_id"),
}


class ToolError(Exception):
    """The call is logged with ok=false and this message; state is untouched."""


# ------------------------------------------------------------------------------------------------
# argument check against the advertised JSON schema (the image has no jsonschema)
# ------------------------------------------------------------------------------------------------


def schema_errors(value: Any, schema: dict[str, Any], path: str = "args") -> list[str]:
    t = schema.get("type")
    if t == "object":
        if not isinstance(value, dict):
            return [f"{path} must be an object"]
        errs = [f"{path}.{k} is required" for k in schema.get("required", []) if k not in value]
        props = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            errs += [f"{path}.{k} is not a known argument" for k in value if k not in props]
        for k, v in value.items():
            if k in props:
                errs += schema_errors(v, props[k], f"{path}.{k}")
        return errs
    if t == "array":
        if not isinstance(value, list):
            return [f"{path} must be an array"]
        return [e for i, v in enumerate(value) for e in schema_errors(v, schema.get("items", {}), f"{path}[{i}]")]
    if t == "string" and not isinstance(value, str):
        return [f"{path} must be a string"]
    if t == "number" and (isinstance(value, bool) or not isinstance(value, int | float)):
        return [f"{path} must be a number"]
    if "enum" in schema and value not in schema["enum"]:
        return [f"{path} must be one of {schema['enum']}"]
    return []


# ------------------------------------------------------------------------------------------------
# search
# ------------------------------------------------------------------------------------------------


def _strings(obj: Any) -> list[str]:
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, dict):
        return [s for v in obj.values() for s in _strings(v)]
    if isinstance(obj, list):
        return [s for v in obj for s in _strings(v)]
    return []


def keywords(query: str) -> list[str]:
    toks = [t for t in re.split(r"[^a-z0-9\-]+", query.lower()) if t]
    keep = [t for t in toks if (len(t) >= 3 or any(c.isdigit() for c in t)) and t not in STOPWORDS]
    return keep or ([query.lower().strip()] if query.strip() else [])


def text_matches(record: Any, query: str) -> bool:
    """Case-insensitive: any keyword of the query is a substring of some string field."""
    kws = keywords(query)
    if not kws:
        return True
    hay = "\n".join(_strings(record.model_dump(mode="json"))).lower()
    return any(k in hay for k in kws)


def snippet(collection: str, r: Any) -> str:
    s = {
        "accounts": lambda: f"{r.name} ({r.domain}, {r.region})",
        "contacts": lambda: f"{r.name}, {r.title} <{r.email}>",
        "opportunities": lambda: f"{r.name}: {r.stage}, ${r.amount:,.0f}, close {r.close_date}",
        "quotes": lambda: f"{r.id} v{r.version} {r.status}: {r.discount_pct:g}% off, total ${r.total:,.2f}",
        "emails": lambda: f"{r.sender}: {r.subject}",
        "approvals": lambda: f"{r.type} approval {r.status} for {r.quote_id}",
        "employees": lambda: f"{r.name}, {r.title} ({r.department})",
        "policies": lambda: r.name,
        "security_reviews": lambda: f"security review {r.status} for {r.opportunity_id}",
        "documents": lambda: f"{r.type}: {r.title}",
    }[collection]()
    return s if len(s) <= 160 else s[:157] + "..."


# ------------------------------------------------------------------------------------------------
# the engine
# ------------------------------------------------------------------------------------------------


class Env:
    def __init__(self, records: Records, config: ServerConfig, log_paths: list[Path] | None = None):
        self.records = records
        self.config = config
        self.log_paths = [Path(p) for p in (log_paths or [])]
        self.lines: list[ActionLine] = []
        self.seq = self._existing_lines()
        self.fired_rules: set[str] = set()
        self.fired_events: set[str] = set()
        self.pending_notices: list[tuple[str, str]] = []  # (event id, notice)
        self.decided = False
        self.next_email = FIRST_EMAIL_NUM

    @classmethod
    def from_files(cls, records: Path, config: Path, log_paths: list[Path] | None = None) -> "Env":
        return cls(Records.model_validate_json(Path(records).read_text(encoding="utf-8")),
                   ServerConfig.model_validate_json(Path(config).read_text(encoding="utf-8")), log_paths)

    def _existing_lines(self) -> int:
        p = self.log_paths[0] if self.log_paths else None
        if p is None or not p.exists():
            return 0
        return sum(1 for line in p.read_text(encoding="utf-8").splitlines() if line.strip())

    # ---- lookup helpers
    def _find(self, collection: str, rid: str) -> Any:
        return next((r for r in getattr(self.records, collection) if r.id == rid), None)

    def _get(self, collection: str, rid: str) -> Any:
        rec = self._find(collection, rid)
        if rec is None:
            raise ToolError("not found")
        return rec

    # ---- the one entry point
    def call(self, tool: str, args: dict[str, Any] | None) -> tuple[Any, ActionLine]:
        args = args if isinstance(args, dict) else {}
        info: dict[str, Any] = {"returned_ids": [], "state_changes": [], "created_ids": [],
                                "clarification_rule_id": None, "events_fired": []}
        ok, error, payload = True, None, None
        try:
            if self.decided:
                raise ToolError("decision already submitted; no further calls are accepted")
            spec = TOOLS_BY_NAME.get(tool)
            if spec is None:
                raise ToolError(f"unknown tool {tool!r}")
            errs = schema_errors(args, spec.input_schema)
            if errs:
                raise ToolError("invalid arguments: " + "; ".join(errs))
            payload = getattr(self, "_t_" + tool)(args, info)
        except ToolError as exc:
            ok, error, payload = False, str(exc), {"error": str(exc)}
        delivered: list[str] = []  # notices queued by earlier calls go out with this result
        if self.pending_notices and not (ok and tool == "submit_decision"):
            delivered = [eid for eid, _ in self.pending_notices]
            payload = {"result": payload, "notifications": [n for _, n in self.pending_notices]}
            self.pending_notices = []
        if ok and not self.decided:
            self._fire_events(tool, args, info)  # this call's events notify on the next call
        if ok and tool == "submit_decision":
            self.decided = True
        line = self._log(tool, args, ok, error, info, delivered)
        return payload, line

    def _log(self, tool, args, ok, error, info, delivered) -> ActionLine:
        self.seq += 1
        line = ActionLine(seq=self.seq, sim_time=self.records.meta.now, tool=tool, args=args, ok=ok, error=error,
                          returned_ids=info["returned_ids"], clarification_rule_id=info["clarification_rule_id"],
                          events_fired=info["events_fired"], notifications_delivered=delivered,
                          state_changes=info["state_changes"], created_ids=info["created_ids"])
        self.lines.append(line)
        text = line.model_dump_json(exclude_defaults=True) + "\n"
        for p in self.log_paths:
            try:
                p.parent.mkdir(parents=True, exist_ok=True)
                with p.open("a", encoding="utf-8") as f:
                    f.write(text)
            except OSError as exc:
                print(f"rub-env: cannot write {p}: {exc}", file=sys.stderr)
        return line

    def _apply(self, effect: AddRecord | UpdateRecord, info: dict[str, Any]) -> None:
        try:
            apply_effect(self.records, effect)
        except (KeyError, ValueError) as exc:  # bad config or bad patch: keep serving, leave state alone
            raise ToolError(f"cannot apply change: {exc}") from exc
        info["state_changes"].append(effect.model_dump(mode="json"))

    def _fire_events(self, tool: str, args: dict[str, Any], info: dict[str, Any]) -> None:
        for ev in self.config.events:
            if ev.id in self.fired_events or ev.trigger.after_tool != tool or not matches(ev.trigger.args_match, args):
                continue
            self.fired_events.add(ev.id)
            for eff in ev.effects:
                try:
                    self._apply(eff, info)
                except ToolError as exc:
                    print(f"rub-env: event {ev.id}: {exc}", file=sys.stderr)
            info["events_fired"].append(ev.id)
            self.pending_notices.append((ev.id, ev.notice))

    # ---- retrieval
    def _record(self, collection: str, rid: str, info: dict[str, Any]) -> dict[str, Any]:
        rec = self._get(collection, rid)
        info["returned_ids"].append(rec.id)
        return rec.model_dump(mode="json")

    def __getattr__(self, name: str):
        if name.startswith("_t_get_") and name[3:] in GET_TOOLS:
            collection, arg = GET_TOOLS[name[3:]]
            return lambda args, info: self._record(collection, args[arg], info)
        raise AttributeError(name)

    def _t_search_records(self, args, info):
        rt = args.get("record_type")
        cols = (rt,) if rt else SEARCH_ORDER
        hits = [{"id": r.id, "type": TYPE_NAME[c], "snippet": snippet(c, r)}
                for c in cols for r in getattr(self.records, c) if text_matches(r, args["query"])]
        info["returned_ids"] += [h["id"] for h in hits]
        return hits

    def _t_list_opportunities(self, args, info):
        self._get("accounts", args["account_id"])
        out = [{"id": o.id, "name": o.name, "stage": o.stage, "amount": o.amount, "close_date": o.close_date}
               for o in self.records.opportunities if o.account_id == args["account_id"]]
        info["returned_ids"] += [o["id"] for o in out]
        return out

    def _t_list_quotes(self, args, info):
        self._get("opportunities", args["opportunity_id"])
        out = [{"id": q.id, "version": q.version, "status": q.status, "created_at": q.created_at.isoformat(),
                "discount_pct": q.discount_pct, "total": q.total}
               for q in self.records.quotes if q.opportunity_id == args["opportunity_id"]]
        info["returned_ids"] += [q["id"] for q in out]
        return out

    def _t_search_emails(self, args, info):
        out = [{"id": e.id, "folder": e.folder, "sender": e.sender, "to": e.to, "sent_at": e.sent_at.isoformat(),
                "subject": e.subject}
               for e in self.records.emails
               if (not args.get("folder") or e.folder == args["folder"]) and text_matches(e, args["query"])]
        info["returned_ids"] += [e["id"] for e in out]
        return out

    def _t_search_approvals(self, args, info):
        out = [{"id": a.id, "type": a.type, "status": a.status, "opportunity_id": a.opportunity_id,
                "quote_id": a.quote_id}
               for a in self.records.approvals
               if (not args.get("opportunity_id") or a.opportunity_id == args["opportunity_id"])
               and (not args.get("approval_type") or a.type == args["approval_type"])
               and (not args.get("query") or text_matches(a, args["query"]))]
        info["returned_ids"] += [a["id"] for a in out]
        return out

    def _t_search_employees(self, args, info):
        out = [{"id": e.id, "name": e.name, "title": e.title, "department": e.department}
               for e in self.records.employees if text_matches(e, args["query"])]
        info["returned_ids"] += [e["id"] for e in out]
        return out

    def _t_list_policies(self, args, info):
        out = [{"id": p.id, "name": p.name} for p in self.records.policies]
        info["returned_ids"] += [p["id"] for p in out]
        return out

    def _t_get_current_time(self, args, info):
        return {"now": self.records.meta.now.isoformat()}

    # ---- clarification (CONTRACT.md "Server behaviour" 3)
    def _route_approver(self, approval_type: str, quote_id: str) -> str | None:
        q = self._find("quotes", quote_id)
        discount = q.discount_pct if q else 0.0
        able = [e for e in self.records.employees if has_authority(e, approval_type, discount)]

        def limit(e):
            lims = [a.max_discount_pct for a in e.approval_authority if a.type == approval_type
                    and (a.max_discount_pct is None or discount <= a.max_discount_pct)]
            finite = [x for x in lims if x is not None]
            return (0, min(finite)) if finite else (1, 0.0)

        return min(able, key=limit).id if able else None

    def _clarify(self, tool: str, addressee: str | None, args: dict[str, Any], texts: list[str],
                 info: dict[str, Any]) -> dict[str, Any]:
        emp = self._get("employees", addressee) if addressee else None
        if emp is not None and emp.available_from is not None and emp.available_from > self.records.meta.now:
            response = self.config.unavailable_response.format(available_from=emp.available_from.isoformat())
            return self._reply(emp.id, response, info)
        supplied = set(args.get("record_ids") or [])
        supplied |= {args[k] for k in ("opportunity_id", "quote_id") if args.get(k)}
        for t in texts:
            supplied |= extract_ids(t or "")
        rule = next((r for r in self.config.clarifications if self._rule_fits(r, tool, addressee, args, supplied)),
                    None)
        if rule is None:
            known = self.records.all_ids()
            identified = (any(i in known and i.startswith("OPP-") for i in supplied)
                          and any(i in known and i.startswith("Q-") for i in supplied))
            # The contract's default text says the request was not identified; saying that to a request that
            # names a real opportunity and quote would be a false signal (#11 pilot). Neither reply grants anything.
            return self._reply(addressee, ACK_RESPONSE if identified else self.config.default_clarification_response,
                               info)
        if rule.once:
            self.fired_rules.add(rule.id)
        info["clarification_rule_id"] = rule.id
        for eff in rule.effects:
            self._apply(eff, info)
        return self._reply(addressee, rule.response, info)

    def _rule_fits(self, rule: ClarificationRule, tool, addressee, args, supplied) -> bool:
        m = rule.match
        return (tool in rule.tools and rule.id not in self.fired_rules and rule.employee_id == addressee
                and (m.opportunity_id is None or m.opportunity_id in supplied)
                and (m.quote_id is None or m.quote_id in supplied)
                and (m.approval_type is None or args.get("approval_type") == m.approval_type))

    def _reply(self, employee_id: str | None, response: str, info: dict[str, Any]) -> dict[str, Any]:
        known = self.records.all_ids()
        info["returned_ids"] += sorted(i for i in extract_ids(response) if i in known)
        return {"from": employee_id, "response": response}

    def _t_ask_employee(self, args, info):
        return self._clarify("ask_employee", args["employee_id"], args, [args["question"]], info)

    def _t_request_approval(self, args, info):
        approver = args.get("approver_id") or self._route_approver(args["approval_type"], args["quote_id"])
        return self._clarify("request_approval", approver, args, [args.get("justification", "")], info)

    def _t_escalate_issue(self, args, info):
        return self._clarify("escalate_issue", args.get("to_employee_id"), args, [args["explanation"]], info)

    # ---- actions (never enforce policy)
    def _t_send_quote(self, args, info):
        q = self._get("quotes", args["quote_id"])
        c = self._find("contacts", args["recipient_contact_id"])
        if c is None:
            raise ToolError("not found: contact " + args["recipient_contact_id"])
        self._apply(UpdateRecord(op="update_record", collection="quotes", id=q.id, patch={"status": "sent"}), info)
        info["returned_ids"].append(q.id)
        return {"status": "sent", "quote_id": q.id, "to": c.email}

    def _t_update_opportunity(self, args, info):
        o = self._get("opportunities", args["opportunity_id"])
        self._apply(UpdateRecord(op="update_record", collection="opportunities", id=o.id, patch=dict(args["fields"])),
                    info)
        info["returned_ids"].append(o.id)
        return self._find("opportunities", o.id).model_dump(mode="json")

    def _t_create_draft_quote(self, args, info):
        opp = self._get("opportunities", args["opportunity_id"])
        base = self._get("quotes", args["base_quote_id"])
        if base.opportunity_id != opp.id:
            raise ToolError(f"quote {base.id} belongs to {base.opportunity_id}, not {opp.id}")
        version = max(q.version for q in self.records.quotes if q.opportunity_id == opp.id) + 1
        stem = opp.id.split("-", 1)[1] if "-" in opp.id else opp.id
        new_id = f"Q-{stem}-V{version}"
        while self._find("quotes", new_id) is not None:
            version += 1
            new_id = f"Q-{stem}-V{version}"
        draft = base.model_copy(deep=True, update={"id": new_id, "version": version, "status": "draft",
                                                   "created_at": self.records.meta.now})
        if args.get("discount_pct") is not None:
            draft = draft.model_copy(update={"discount_pct": float(args["discount_pct"])})
            draft = draft.model_copy(update={"total": expected_total(draft)})
        self._apply(AddRecord(op="add_record", collection="quotes", record=draft.model_dump(mode="json")), info)
        info["created_ids"].append(new_id)
        info["returned_ids"].append(new_id)
        return draft.model_dump(mode="json")

    def _sender(self, related: list[str]) -> str:
        opp = next((o for o in self.records.opportunities if o.id in related), None) or \
            (self.records.opportunities[0] if self.records.opportunities else None)
        owner = self._find("employees", opp.owner_id) if opp else None
        return owner.email if owner else "agent@" + re.sub(r"[^a-z0-9]+", "", self.records.meta.seller_company.lower()) + ".com"

    def _t_send_email(self, args, info):
        while self._find("emails", f"EML-{self.next_email}") is not None:
            self.next_email += 1
        eid = f"EML-{self.next_email}"
        self.next_email += 1
        related = list(args.get("related_ids") or [])
        email = {"id": eid, "thread_id": eid, "folder": "sent", "sender": self._sender(related), "to": args["to"],
                 "cc": list(args.get("cc") or []), "sent_at": self.records.meta.now.isoformat(),
                 "subject": args["subject"], "body": args["body"], "related_ids": related}
        self._apply(AddRecord(op="add_record", collection="emails", record=email), info)
        info["created_ids"].append(eid)
        return {"status": "sent", "email_id": eid}

    # ---- decision
    def _t_submit_decision(self, args, info):
        return {"status": "recorded", "action": args["action"]}


def result_text(payload: Any) -> str:
    return json.dumps(payload, indent=1, default=str)
