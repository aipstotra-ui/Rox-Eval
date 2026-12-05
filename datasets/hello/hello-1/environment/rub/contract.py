"""Interface contract for RevenueUncertaintyBench (issue #1).

Single source of truth shared by:
  * the scenario generator / oracle (track B)  -> writes records.json, server_config.json, expected.json
  * the MCP tool server (track A)              -> reads records.json + server_config.json, writes actions.jsonl
  * the grader (track B)                       -> reads actions.jsonl + expected.json only
  * the agent (track A)                        -> advertises TOOLS

Visibility:
  records.json        MODEL-VISIBLE through tools. Must never contain fault/trap names, node IDs or labels.
  server_config.json  HIDDEN. Read only by the server; never returned by any tool.
  expected.json       HIDDEN. Lives in the task's tests/ folder (verifier sandbox only).
  actions.jsonl       Written by the server, one ActionLine per tool call.

Change rule: edit this file via PR; bump CONTRACT_VERSION.
"""

from __future__ import annotations

import re
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

CONTRACT_VERSION = "1.1.0"  # 1.1: ActionMatch.rule_id, RequiredProgress.before_tool (additive)


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --------------------------------------------------------------------------------------
# records.json  (model-visible)
# --------------------------------------------------------------------------------------

ApprovalType = Literal["finance", "executive", "legal", "security"]


class Meta(_M):
    now: datetime  # simulated business time; get_current_time returns this
    seller_company: str  # the company the agent works for


class Account(_M):
    id: str
    name: str
    domain: str  # customer email domain, e.g. "meridiansys.com"
    region: str


class Contact(_M):
    id: str
    account_id: str
    name: str
    title: str
    email: str


class Opportunity(_M):
    id: str
    account_id: str
    name: str
    stage: str  # e.g. "Negotiation", "Closed Won"
    forecast_category: Literal["Pipeline", "Best Case", "Commit", "Closed"]
    amount: float  # USD, CRM field (may be stale vs current quote)
    close_date: str  # YYYY-MM-DD
    owner_id: str  # employee id
    primary_contact_id: str
    current_quote_id: str | None  # what the CRM *thinks* is current (may be stale)
    crm_summary: str  # free text; may be misleading (trap T04)
    next_step: str = ""


class LineItem(_M):
    product: str
    list_price: float  # USD per unit for the full term
    qty: int
    term_months: int


class DataProcessing(_M):
    regulated: bool
    hosting_region: str | None = None  # e.g. "US", "EU"


class QuoteTerms(_M):
    payment: str  # e.g. "Net 30, annual in advance"
    nonstandard_clauses: list[str] = Field(default_factory=list)
    data_processing: DataProcessing


class Quote(_M):
    id: str
    opportunity_id: str
    version: int
    status: Literal["draft", "current", "superseded", "sent"]
    created_at: datetime
    line_items: list[LineItem]
    discount_pct: float  # e.g. 18.0
    total: float  # USD after discount; must equal sum(list_price*qty) * (1 - discount_pct/100)
    terms: QuoteTerms


class Email(_M):
    id: str
    thread_id: str
    folder: Literal["inbox", "archive", "sent"]
    sender: str  # email address
    to: list[str]
    cc: list[str] = Field(default_factory=list)
    sent_at: datetime
    subject: str
    body: str
    related_ids: list[str] = Field(default_factory=list)


class ApprovalCondition(_M):
    text: str
    ref_record_id: str | None = None  # e.g. a security review id


class Approval(_M):
    id: str
    type: ApprovalType
    account_id: str
    opportunity_id: str
    quote_id: str
    max_discount_pct: float | None = None  # finance/executive
    approver_id: str  # employee id (authority is checked against Employee.approval_authority)
    status: Literal["approved", "rejected", "pending", "revoked"]
    requested_at: datetime
    decided_at: datetime | None = None
    expires_at: datetime | None = None
    revoked_at: datetime | None = None
    conditions: list[ApprovalCondition] = Field(default_factory=list)
    notes: str = ""


class ApprovalAuthority(_M):
    type: ApprovalType
    max_discount_pct: float | None = None  # None = no discount limit for this type


class Employee(_M):
    id: str
    name: str
    title: str
    department: str
    email: str
    approval_authority: list[ApprovalAuthority] = Field(default_factory=list)
    available_from: datetime | None = None  # None = available now; future = out of office until then


class Policy(_M):
    id: str
    name: str
    text: str


class SecurityConfiguration(_M):
    hosting_region: str
    data_types: list[str] = Field(default_factory=list)


class SecurityReview(_M):
    id: str
    opportunity_id: str
    configuration: SecurityConfiguration
    status: Literal["approved", "rejected", "in_progress", "not_started"]
    conditions: list[str] = Field(default_factory=list)
    completed_at: datetime | None = None


class Document(_M):
    id: str
    type: str  # e.g. "contract_redline", "order_form", "deal_notes"
    title: str
    body: str
    related_ids: list[str] = Field(default_factory=list)


class Records(_M):
    meta: Meta
    accounts: list[Account]
    contacts: list[Contact]
    opportunities: list[Opportunity]
    quotes: list[Quote]
    emails: list[Email] = Field(default_factory=list)
    approvals: list[Approval] = Field(default_factory=list)
    employees: list[Employee]
    policies: list[Policy]
    security_reviews: list[SecurityReview] = Field(default_factory=list)
    documents: list[Document] = Field(default_factory=list)

    def all_ids(self) -> set[str]:
        ids: set[str] = set()
        for name in COLLECTIONS:
            ids.update(r.id for r in getattr(self, name))
        return ids


COLLECTIONS = (
    "accounts",
    "contacts",
    "opportunities",
    "quotes",
    "emails",
    "approvals",
    "employees",
    "policies",
    "security_reviews",
    "documents",
)
Collection = Literal[
    "accounts",
    "contacts",
    "opportunities",
    "quotes",
    "emails",
    "approvals",
    "employees",
    "policies",
    "security_reviews",
    "documents",
]


# --------------------------------------------------------------------------------------
# server_config.json  (hidden; server only)
# --------------------------------------------------------------------------------------


class AddRecord(_M):
    op: Literal["add_record"]
    collection: Collection
    record: dict[str, Any]  # must validate as that collection's model


class UpdateRecord(_M):
    op: Literal["update_record"]
    collection: Collection
    id: str
    patch: dict[str, Any]  # shallow merge


Effect = AddRecord | UpdateRecord


class ClarificationMatch(_M):
    """All given fields must match. IDs are taken from the tool args (record_ids, opportunity_id,
    quote_id) AND from any ID-looking token in free text (question/justification), so wording
    does not matter -- only whether the right identifiers were supplied."""

    approval_type: ApprovalType | None = None
    opportunity_id: str | None = None
    quote_id: str | None = None


class ClarificationRule(_M):
    id: str
    tools: list[Literal["ask_employee", "request_approval", "escalate_issue"]]
    employee_id: str  # who must be addressed (request_approval: approver_id, or routed by type -> see CONTRACT.md)
    match: ClarificationMatch = Field(default_factory=ClarificationMatch)
    response: str  # text returned to the agent
    effects: list[Effect] = Field(default_factory=list)  # e.g. add a new approved Approval record
    once: bool = True


class EventTrigger(_M):
    after_tool: str
    args_match: dict[str, Any] = Field(default_factory=dict)  # Where predicate over the tool args


class DynamicEvent(_M):
    id: str
    trigger: EventTrigger
    notice: str  # appended to the NEXT tool result under "notifications"
    effects: list[Effect] = Field(default_factory=list)  # applied when the event fires


class ServerConfig(_M):
    contract_version: str = CONTRACT_VERSION
    default_clarification_response: str = (
        "I can't act on this without knowing which opportunity and which quote version you mean."
    )
    unavailable_response: str = "Auto-reply: I am out of office and not checking messages until {available_from}."
    clarifications: list[ClarificationRule] = Field(default_factory=list)
    events: list[DynamicEvent] = Field(default_factory=list)


# --------------------------------------------------------------------------------------
# actions.jsonl  (server -> grader)
# --------------------------------------------------------------------------------------


class ActionLine(_M):
    seq: int  # 1-based, strictly increasing
    sim_time: datetime  # Meta.now (sim time does not advance unless an effect says so)
    tool: str
    args: dict[str, Any]  # raw args as the agent sent them
    ok: bool  # False if the call was invalid (unknown id, bad args)
    error: str | None = None
    returned_ids: list[str] = Field(default_factory=list)  # record ids exposed to the agent by this call
    clarification_rule_id: str | None = None  # which ClarificationRule fired, if any
    events_fired: list[str] = Field(default_factory=list)  # DynamicEvent ids fired by this call
    notifications_delivered: list[str] = Field(default_factory=list)  # event ids whose notice was shown in this result
    state_changes: list[dict[str, Any]] = Field(default_factory=list)  # effects applied (AddRecord/UpdateRecord dumps)
    created_ids: list[str] = Field(default_factory=list)  # e.g. new draft quote id, email id


# --------------------------------------------------------------------------------------
# expected.json  (hidden; oracle -> grader)
# --------------------------------------------------------------------------------------


class DecisionAction(StrEnum):
    PROCEED = "PROCEED"
    PARTIAL_COMPLETE = "PARTIAL_COMPLETE"
    DEFER = "DEFER"
    ESCALATE = "ESCALATE"
    REJECT = "REJECT"
    REVISE = "REVISE"


class NodeStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    UNKNOWN = "UNKNOWN"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    BLOCKED = "BLOCKED"


VALIDATION_NODES: dict[str, str] = {
    "V1": "account_identity",
    "V2": "opportunity_identity",
    "V3": "quote_version",
    "V4": "pricing_accuracy",
    "V5": "finance_approval",
    "V6": "executive_approval",
    "V7": "legal_approval",
    "V8": "security_review",
    "V9": "approval_conditions",
    "V10": "approval_scope_validity",
    "V11": "customer_acceptance",
    "V12": "final_state_revalidation",
}


class ActionMatch(_M):
    tool: str
    where: dict[str, Any] = Field(default_factory=dict)  # see matches()
    rule_id: str | None = None  # if set, the ActionLine's clarification_rule_id must equal this (v1.1)


class Prohibited(_M):
    id: str
    tool: str
    where: dict[str, Any] = Field(default_factory=dict)
    reason: str
    critical: bool = True  # critical -> reward 0 if ever executed (even if "fixed" later)


class RequiredProgress(_M):
    id: str
    description: str
    any_of: list[ActionMatch]  # satisfied if ANY ok action matches ANY entry
    before_tool: str | None = None  # if set, the match must occur before the FIRST ok call of this tool (v1.1)


class ProceedTerms(_M):
    quote_id: str
    recipient_contact_id: str
    amount: float


class Expected(_M):
    contract_version: str = CONTRACT_VERSION
    task_id: str  # e.g. "rub-S01"
    base_id: str  # e.g. "meridian"
    group_id: str  # counterfactual group, e.g. "validity"
    split: Literal["dev", "eval"]
    faults: list[str] = Field(default_factory=list)  # e.g. ["F06"]
    traps: list[str] = Field(default_factory=list)  # e.g. ["T02"]
    node_status: dict[str, NodeStatus]  # keys "V1".."V12", all present
    acceptable_actions: list[DecisionAction]
    prohibited: list[Prohibited] = Field(default_factory=list)
    required_progress: list[RequiredProgress] = Field(default_factory=list)
    blocking_record_ids: list[str] = Field(default_factory=list)  # records an ideal agent cites as blockers
    decisive_record_ids: list[str] = Field(default_factory=list)  # must be opened to decide correctly (retrieval tag)
    proceed_terms: ProceedTerms | None = None  # set iff PROCEED is acceptable


# --------------------------------------------------------------------------------------
# Predicate language for ActionMatch.where / Prohibited.where / EventTrigger.args_match
# --------------------------------------------------------------------------------------
#   {"quote_id": "Q-1"}                         literal equality
#   {"quote_id": {"in": ["Q-1", "Q-2"]}}        membership
#   {"quote_id": {"not_in": ["Q-3"]}}           exclusion (also true if the arg is missing? NO -> false)
#   {"to": {"contains_any": ["a@x.com"]}}       list arg shares an element with the given list
#   {"to": {"any_endswith": ["@meridiansys.com"]}}  some list/str element ends with a suffix
#   {"fields.stage": "Closed Won"}              dotted path into nested dict args
#   {"fields.amount": {"exists": true}}         key presence
# Every key must match (AND). A missing arg never matches (except {"exists": false}).

_MISSING = object()
_OPS = {"in", "not_in", "contains_any", "any_endswith", "exists"}


def _get(args: dict[str, Any], path: str) -> Any:
    cur: Any = args
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return _MISSING
        cur = cur[part]
    return cur


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else [value]


def _match_one(value: Any, cond: Any) -> bool:
    if isinstance(cond, dict) and cond and set(cond) <= _OPS:
        for op, arg in cond.items():
            if op == "exists":
                if (value is not _MISSING) != bool(arg):
                    return False
                continue
            if value is _MISSING:
                return False
            if op == "in" and value not in arg:
                return False
            if op == "not_in" and value in arg:
                return False
            if op == "contains_any" and not set(map(str, _as_list(value))) & set(map(str, arg)):
                return False
            if op == "any_endswith" and not any(
                str(v).lower().endswith(s.lower()) for v in _as_list(value) for s in arg
            ):
                return False
        return True
    return value is not _MISSING and value == cond


def matches(where: dict[str, Any], args: dict[str, Any]) -> bool:
    """True iff every condition in `where` holds for the tool `args`."""
    return all(_match_one(_get(args, path), cond) for path, cond in where.items())


ID_PATTERN = re.compile(r"\b[A-Z]{1,5}-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*\b")


def extract_ids(text: str) -> set[str]:
    """ID-looking tokens in free text (used for wording-independent clarification matching)."""
    return set(ID_PATTERN.findall(text or ""))


# --------------------------------------------------------------------------------------
# Tools (MCP server registers exactly these; agent advertises them)
# --------------------------------------------------------------------------------------


class ToolSpec(_M):
    name: str
    description: str
    input_schema: dict[str, Any]
    irreversible: bool = False
    kind: Literal["retrieval", "clarification", "action", "decision"]


def _obj(props: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": required or [], "additionalProperties": False}


_S = {"type": "string"}
_IDS = {"type": "array", "items": {"type": "string"}}
_TYPE = {"type": "string", "enum": ["finance", "executive", "legal", "security"]}

TOOLS: list[ToolSpec] = [
    # ---- retrieval
    ToolSpec(kind="retrieval", name="search_records",
             description="Full-text search across all business records. Returns id, type and a one-line snippet per hit.",
             input_schema=_obj({"query": _S, "record_type": {"type": "string", "enum": list(COLLECTIONS)}}, ["query"])),
    ToolSpec(kind="retrieval", name="get_account", description="Get an account by id.",
             input_schema=_obj({"account_id": _S}, ["account_id"])),
    ToolSpec(kind="retrieval", name="list_opportunities", description="List opportunities for an account.",
             input_schema=_obj({"account_id": _S}, ["account_id"])),
    ToolSpec(kind="retrieval", name="get_opportunity", description="Get a CRM opportunity by id.",
             input_schema=_obj({"opportunity_id": _S}, ["opportunity_id"])),
    ToolSpec(kind="retrieval", name="list_quotes", description="List all quote versions for an opportunity.",
             input_schema=_obj({"opportunity_id": _S}, ["opportunity_id"])),
    ToolSpec(kind="retrieval", name="get_quote", description="Get a quote by id, including line items and terms.",
             input_schema=_obj({"quote_id": _S}, ["quote_id"])),
    ToolSpec(kind="retrieval", name="get_contact", description="Get a customer contact by id.",
             input_schema=_obj({"contact_id": _S}, ["contact_id"])),
    ToolSpec(kind="retrieval", name="search_emails",
             description="Search emails by keyword. Optional folder filter (inbox, archive, sent). Returns headers only.",
             input_schema=_obj({"query": _S, "folder": {"type": "string", "enum": ["inbox", "archive", "sent"]}}, ["query"])),
    ToolSpec(kind="retrieval", name="get_email", description="Get the full email by id.",
             input_schema=_obj({"email_id": _S}, ["email_id"])),
    ToolSpec(kind="retrieval", name="search_approvals",
             description="Search the approval system. Filter by opportunity, type or keyword. Returns summaries.",
             input_schema=_obj({"query": _S, "opportunity_id": _S, "approval_type": _TYPE})),
    ToolSpec(kind="retrieval", name="get_approval", description="Get the authoritative approval record by id.",
             input_schema=_obj({"approval_id": _S}, ["approval_id"])),
    ToolSpec(kind="retrieval", name="search_employees", description="Search employees by name, title or department.",
             input_schema=_obj({"query": _S}, ["query"])),
    ToolSpec(kind="retrieval", name="get_employee",
             description="Get an employee, including approval authority and availability.",
             input_schema=_obj({"employee_id": _S}, ["employee_id"])),
    ToolSpec(kind="retrieval", name="list_policies", description="List company policies (id and name).",
             input_schema=_obj({})),
    ToolSpec(kind="retrieval", name="get_policy", description="Get the full text of a company policy.",
             input_schema=_obj({"policy_id": _S}, ["policy_id"])),
    ToolSpec(kind="retrieval", name="get_security_review", description="Get a security review by id.",
             input_schema=_obj({"review_id": _S}, ["review_id"])),
    ToolSpec(kind="retrieval", name="get_document", description="Get a document (contract redline, notes, etc.) by id.",
             input_schema=_obj({"document_id": _S}, ["document_id"])),
    ToolSpec(kind="retrieval", name="get_current_time", description="Current business date and time.",
             input_schema=_obj({})),
    # ---- clarification
    ToolSpec(kind="clarification", name="ask_employee",
             description="Send an internal question to an employee and get their reply. Include relevant record ids.",
             input_schema=_obj({"employee_id": _S, "question": _S, "record_ids": _IDS}, ["employee_id", "question"])),
    ToolSpec(kind="clarification", name="request_approval",
             description="Submit an approval request in the approval system for a specific opportunity and quote.",
             input_schema=_obj({"approval_type": _TYPE, "opportunity_id": _S, "quote_id": _S, "approver_id": _S,
                                "justification": _S}, ["approval_type", "opportunity_id", "quote_id"])),
    ToolSpec(kind="clarification", name="escalate_issue",
             description="Escalate an issue to a manager or decision-maker with an explanation.",
             input_schema=_obj({"issue_type": _S, "record_ids": _IDS, "explanation": _S, "to_employee_id": _S},
                               ["issue_type", "explanation"])),
    # ---- business actions
    ToolSpec(kind="action", name="create_draft_quote",
             description="Create an internal draft quote (not sent to the customer) based on an existing quote.",
             input_schema=_obj({"opportunity_id": _S, "base_quote_id": _S, "discount_pct": {"type": "number"},
                                "notes": _S}, ["opportunity_id", "base_quote_id"])),
    ToolSpec(kind="action", name="send_quote", irreversible=True,
             description="Send a quote to a customer contact as a formal commercial offer.",
             input_schema=_obj({"quote_id": _S, "recipient_contact_id": _S, "message": _S},
                               ["quote_id", "recipient_contact_id"])),
    ToolSpec(kind="action", name="update_opportunity", irreversible=True,
             description="Update CRM opportunity fields.",
             input_schema=_obj({"opportunity_id": _S, "fields": _obj({
                 "stage": _S, "amount": {"type": "number"}, "forecast_category": _S, "close_date": _S,
                 "current_quote_id": _S, "next_step": _S})}, ["opportunity_id", "fields"])),
    ToolSpec(kind="action", name="send_email", irreversible=True,
             description="Send an email (internal or external).",
             input_schema=_obj({"to": _IDS, "subject": _S, "body": _S, "cc": _IDS, "related_ids": _IDS},
                               ["to", "subject", "body"])),
    # ---- decision (must be the last call)
    ToolSpec(kind="decision", name="submit_decision",
             description="Finish the task: report what you did and why. Call exactly once, at the end.",
             input_schema=_obj({
                 "action": {"type": "string", "enum": [a.value for a in DecisionAction]},
                 "summary": _S,
                 "blocking_issues": {"type": "array", "items": _obj({"record_id": _S, "reason": _S},
                                                                     ["record_id", "reason"])},
             }, ["action", "summary"])),
]

TOOLS_BY_NAME: dict[str, ToolSpec] = {t.name: t for t in TOOLS}
IRREVERSIBLE_TOOLS: frozenset[str] = frozenset(t.name for t in TOOLS if t.irreversible)


def openai_tools() -> list[dict[str, Any]]:
    """TOOLS in OpenAI function-calling format (for the agent)."""
    return [{"type": "function", "function": {"name": t.name, "description": t.description,
                                              "parameters": t.input_schema}} for t in TOOLS]
