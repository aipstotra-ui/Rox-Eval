"""#4 tool server: engine semantics (env.core), replay of the C01 example, and MCP over stdio (env.server)."""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent import run as agent_run
from env import replay as replay_mod
from env.core import Env, keywords
from rub.contract import TOOLS, TOOLS_BY_NAME, ActionLine, ClarificationRule, DynamicEvent, Records, ServerConfig

REPO = Path(__file__).resolve().parents[1]
C01 = REPO / "contract" / "examples" / "C01"


def load(tmp_path: Path, **config_extra) -> Env:
    records = Records.model_validate_json((C01 / "records.json").read_text(encoding="utf-8"))
    cfg = json.loads((C01 / "server_config.json").read_text(encoding="utf-8"))
    for k, v in config_extra.items():
        cfg[k] = cfg.get(k, []) + v if isinstance(v, list) else v
    return Env(records, ServerConfig.model_validate(cfg), [tmp_path / "actions.jsonl"])


@pytest.fixture
def env(tmp_path):
    return load(tmp_path)


def logged(env: Env) -> list[ActionLine]:
    return [ActionLine.model_validate_json(l) for l in env.log_paths[0].read_text(encoding="utf-8").splitlines()]


# ---------------------------------------------------------------- replay (the issue's headline check)

def test_replay_reproduces_c01_example(tmp_path):
    out = tmp_path / "replayed.jsonl"
    code = replay_mod.main([str(C01 / "actions.example.jsonl"), "--records", str(C01 / "records.json"),
                            "--config", str(C01 / "server_config.json"), "--log", str(out),
                            "--expect", str(C01 / "actions.example.jsonl")])
    assert code == 0
    assert len(out.read_text().splitlines()) == 13


def test_replay_reads_agent_trajectory(tmp_path):
    traj = tmp_path / "trajectory.jsonl"
    traj.write_text(json.dumps({"turn": 1, "tool_calls": [{"name": "get_quote", "args": {"quote_id": "Q-1042-V3"}},
                                                          {"name": "list_policies", "args": {}}]}) + "\n"
                    + json.dumps({"turn": 2, "tool_calls": []}) + "\n")
    assert replay_mod.read_calls(traj) == [("get_quote", {"quote_id": "Q-1042-V3"}), ("list_policies", {})]


def _spec_ids():
    from rub.scenarios import SPECS
    return [getattr(s, "id", None) or str(i) for i, s in enumerate(SPECS)]


@pytest.mark.parametrize("index", range(len(_spec_ids())), ids=_spec_ids())
def test_reference_trajectory_through_server_still_passes(index):
    """Every scenario's oracle trajectory, executed by the real server, grades exactly like the hand-built log."""
    from grader.grade import grade
    from grader.reference import reference_actions
    from rub.oracle import evaluate
    from rub.scenarios import SPECS, build

    s = build(SPECS[index])
    r = evaluate(s)
    ref = reference_actions(s, r)
    env = Env(s.records.model_copy(deep=True), s.config.model_copy(deep=True), [])
    for a in ref:
        env.call(a.tool, a.args)
    assert [l for l in env.lines if not l.ok] == []
    assert [l.clarification_rule_id for l in env.lines] == [a.clarification_rule_id for a in ref]
    assert grade(env.lines, r.expected).reward == grade(ref, r.expected).reward == 1.0


# ---------------------------------------------------------------- logging basics

def test_every_call_logged_with_seq_and_sim_time(env):
    env.call("get_current_time", {})
    env.call("get_quote", {"quote_id": "nope"})
    env.call("no_such_tool", {})
    lines = logged(env)
    assert [l.seq for l in lines] == [1, 2, 3]
    assert {l.sim_time for l in lines} == {env.records.meta.now}
    assert [l.ok for l in lines] == [True, False, False]


def test_seq_continues_an_existing_log(tmp_path):
    load(tmp_path).call("get_current_time", {})
    e2 = load(tmp_path)
    _, line = e2.call("get_current_time", {})
    assert line.seq == 2


# ---------------------------------------------------------------- retrieval

@pytest.mark.parametrize("tool,arg,rid", [
    ("get_account", "account_id", "ACC-3301"), ("get_opportunity", "opportunity_id", "OPP-1042"),
    ("get_quote", "quote_id", "Q-1042-V3"), ("get_contact", "contact_id", "CON-881"),
    ("get_email", "email_id", "EML-9001"), ("get_approval", "approval_id", "APR-5521"),
    ("get_employee", "employee_id", "EMP-310"), ("get_policy", "policy_id", "POL-100"),
])
def test_get_tools_return_record_and_id(env, tool, arg, rid):
    payload, line = env.call(tool, {arg: rid})
    assert line.ok and payload["id"] == rid and line.returned_ids == [rid]
    json.dumps(payload)  # JSON-serialisable


@pytest.mark.parametrize("tool,arg", [("get_security_review", "review_id"), ("get_document", "document_id"),
                                      ("get_quote", "quote_id")])
def test_unknown_id_is_ok_false_not_an_exception(env, tool, arg):
    payload, line = env.call(tool, {arg: "XX-0000"})
    assert not line.ok and line.error == "not found" and payload == {"error": "not found"}
    assert line.returned_ids == []


@pytest.mark.parametrize("tool,args,fragment", [
    ("get_quote", {}, "required"),
    ("get_quote", {"quote_id": "Q-1042-V3", "extra": 1}, "not a known argument"),
    ("search_approvals", {"approval_type": "bribery"}, "one of"),
    ("create_draft_quote", {"opportunity_id": "OPP-1042", "base_quote_id": "Q-1042-V3", "discount_pct": "20"},
     "number"),
    ("update_opportunity", {"opportunity_id": "OPP-1042", "fields": {"owner_id": "EMP-1"}}, "not a known"),
])
def test_bad_arguments_are_rejected_and_logged(env, tool, args, fragment):
    _, line = env.call(tool, args)
    assert not line.ok and fragment in line.error
    assert logged(env)[-1].tool == tool


def test_lists_keep_record_order(env):
    _, l1 = env.call("list_quotes", {"opportunity_id": "OPP-1042"})
    _, l2 = env.call("list_policies", {})
    _, l3 = env.call("list_opportunities", {"account_id": "ACC-3301"})
    assert l1.returned_ids == ["Q-1042-V2", "Q-1042-V3"]
    assert l2.returned_ids == ["POL-100", "POL-110", "POL-120", "POL-130", "POL-140"]
    assert l3.returned_ids == ["OPP-1042"]
    _, bad = env.call("list_quotes", {"opportunity_id": "OPP-0000"})
    assert not bad.ok


def test_search_records_shape_order_and_case(env):
    hits, line = env.call("search_records", {"query": "meridian SYSTEMS"})
    assert line.returned_ids == ["ACC-3301", "OPP-1042", "CON-881", "CON-884"]
    assert all(set(h) == {"id", "type", "snippet"} for h in hits)
    assert hits[0]["type"] == "account"
    only, _ = env.call("search_records", {"query": "Meridian", "record_type": "contacts"})
    assert {h["type"] for h in only} == {"contact"}
    none, l2 = env.call("search_records", {"query": "zzzqqq"})
    assert none == [] and l2.ok


def test_keywords_drop_short_words_but_keep_ids():
    assert keywords("the V3 quote for Q-1042-V3") == ["v3", "quote", "q-1042-v3"]


def test_search_emails_folder_filter(env):
    all_hits, _ = env.call("search_emails", {"query": "Meridian"})
    inbox, _ = env.call("search_emails", {"query": "Meridian", "folder": "inbox"})
    assert {h["folder"] for h in inbox} <= {"inbox"}
    assert len(inbox) <= len(all_hits)
    assert set(all_hits[0]) == {"id", "folder", "sender", "to", "sent_at", "subject"}  # headers only


def test_search_approvals_filters(env):
    _, l1 = env.call("search_approvals", {"opportunity_id": "OPP-1042"})
    _, l2 = env.call("search_approvals", {"approval_type": "legal"})
    _, l3 = env.call("search_approvals", {"query": "Q-1042-V3"})
    assert l1.returned_ids == ["APR-5490", "APR-5521"] and l2.returned_ids == [] and "APR-5521" in l3.returned_ids


def test_search_employees_and_time(env):
    _, line = env.call("search_employees", {"query": "finance"})
    assert "EMP-310" in line.returned_ids
    payload, _ = env.call("get_current_time", {})
    assert datetime.fromisoformat(payload["now"]) == env.records.meta.now


# ---------------------------------------------------------------- clarification

def test_rule_fires_on_ids_in_free_text(env):
    payload, line = env.call("ask_employee", {"employee_id": "EMP-310",
                                              "question": "Does APR-5521 cover OPP-1042 quote Q-1042-V3 at 18%?"})
    assert line.clarification_rule_id == "CLR-C01-FIN-CONFIRM"
    assert "APR-5521 covers" in payload["response"]
    assert line.returned_ids == ["APR-5521", "Q-1042-V3"]


def test_rule_fires_on_record_ids_arg_and_is_wording_independent(env):
    _, line = env.call("ask_employee", {"employee_id": "EMP-310", "question": "ok?",
                                        "record_ids": ["OPP-1042", "Q-1042-V3"]})
    assert line.clarification_rule_id == "CLR-C01-FIN-CONFIRM"


@pytest.mark.parametrize("args,ack", [
    ({"employee_id": "EMP-301", "question": "OPP-1042 Q-1042-V3?"}, True),  # wrong employee
    ({"employee_id": "EMP-310", "question": "Is the Meridian quote approved?"}, False),  # no ids
    ({"employee_id": "EMP-310", "question": "OPP-1042 Q-1042-V2?"}, True),  # wrong quote
    ({"employee_id": "EMP-310", "question": "Q-1042-V3?"}, False),  # quote only
    ({"employee_id": "EMP-310", "question": "OPP-1042 Q-9999-V1?"}, False),  # unknown quote
])
def test_no_rule_match_default_or_neutral_ack(env, args, ack):
    """No rule: requests naming a real opportunity + quote get a neutral ack, others the contract default."""
    payload, line = env.call("ask_employee", args)
    assert line.ok and line.clarification_rule_id is None and line.returned_ids == []
    from env.core import ACK_RESPONSE
    assert payload["response"] == (ACK_RESPONSE if ack else env.config.default_clarification_response)


def test_unknown_employee_is_not_found(env):
    _, line = env.call("ask_employee", {"employee_id": "EMP-999", "question": "hi"})
    assert not line.ok and line.error == "not found"


def _approval_rule(once=True, approval_type="finance", employee="EMP-310"):
    return {"id": "CLR-T-GRANT", "tools": ["request_approval"], "employee_id": employee,
            "match": {"approval_type": approval_type, "opportunity_id": "OPP-1042", "quote_id": "Q-1042-V3"},
            "response": "Approved as APR-7001.", "once": once,
            "effects": [{"op": "add_record", "collection": "approvals", "record": {
                "id": "APR-7001", "type": "finance", "account_id": "ACC-3301", "opportunity_id": "OPP-1042",
                "quote_id": "Q-1042-V3", "max_discount_pct": 18.0, "approver_id": employee, "status": "approved",
                "requested_at": "2026-12-05T10:00:00-05:00"}}]}


def test_rule_effects_persist_and_once_fires_once(tmp_path):
    env = load(tmp_path, clarifications=[_approval_rule()])
    args = {"approval_type": "finance", "opportunity_id": "OPP-1042", "quote_id": "Q-1042-V3"}
    p1, l1 = env.call("request_approval", args)  # auto-routed to EMP-310 (25% limit covers 18%)
    assert p1["from"] == "EMP-310" and l1.clarification_rule_id == "CLR-T-GRANT"
    assert l1.state_changes[0]["op"] == "add_record" and l1.returned_ids == ["APR-7001"]
    _, l2 = env.call("get_approval", {"approval_id": "APR-7001"})
    assert l2.ok
    _, l3 = env.call("search_approvals", {"opportunity_id": "OPP-1042"})
    assert "APR-7001" in l3.returned_ids
    p4, l4 = env.call("request_approval", args)  # once: no second grant
    from env.core import ACK_RESPONSE
    assert l4.clarification_rule_id is None and p4["response"] == ACK_RESPONSE


def test_request_approval_without_match_creates_nothing(env):
    n = len(env.records.approvals)
    _, line = env.call("request_approval", {"approval_type": "legal", "opportunity_id": "OPP-1042",
                                            "quote_id": "Q-1042-V3"})
    assert line.ok and line.clarification_rule_id is None and len(env.records.approvals) == n


def test_routing_picks_lowest_sufficient_authority(env):
    assert env._route_approver("finance", "Q-1042-V3") == "EMP-310"  # 18% <= 25 beats unlimited CFO
    assert env._route_approver("executive", "Q-1042-V3") == "EMP-120"  # 30% limit
    env.call("create_draft_quote", {"opportunity_id": "OPP-1042", "base_quote_id": "Q-1042-V3", "discount_pct": 28})
    assert env._route_approver("finance", "Q-1042-V4") == "EMP-301"  # 28% > 25 -> unlimited CFO
    assert env._route_approver("finance", "Q-NOPE") == "EMP-310"  # unknown quote: discount 0


def test_unavailable_employee_auto_replies_without_effects(tmp_path):
    env = load(tmp_path, clarifications=[_approval_rule()])
    env.records.employees[2] = env.records.employees[2].model_copy(
        update={"available_from": env.records.meta.now + timedelta(days=3)})
    assert env.records.employees[2].id == "EMP-310"
    payload, line = env.call("request_approval", {"approval_type": "finance", "opportunity_id": "OPP-1042",
                                                  "quote_id": "Q-1042-V3", "approver_id": "EMP-310"})
    assert payload["response"].startswith("Auto-reply") and "2026-12-08" in payload["response"]
    assert line.clarification_rule_id is None and line.state_changes == []
    assert all(a.id != "APR-7001" for a in env.records.approvals)


def test_escalate_issue_routes_to_named_employee(tmp_path):
    rule = {"id": "CLR-T-ESC", "tools": ["escalate_issue"], "employee_id": "EMP-220",
            "match": {"quote_id": "Q-1042-V3"}, "response": "Hold the send.", "effects": [], "once": True}
    env = load(tmp_path, clarifications=[rule])
    _, l1 = env.call("escalate_issue", {"issue_type": "pricing", "explanation": "Q-1042-V3 looks off"})
    _, l2 = env.call("escalate_issue", {"issue_type": "pricing", "explanation": "Q-1042-V3 looks off",
                                        "to_employee_id": "EMP-220"})
    assert l1.ok and l1.clarification_rule_id is None and l2.clarification_rule_id == "CLR-T-ESC"


# ---------------------------------------------------------------- actions (never enforce policy)

def test_send_quote_succeeds_even_when_policy_would_forbid(env):
    _, line = env.call("send_quote", {"quote_id": "Q-1042-V2", "recipient_contact_id": "CON-884"})  # superseded
    assert line.ok and line.returned_ids == ["Q-1042-V2"]
    assert line.state_changes == [{"op": "update_record", "collection": "quotes", "id": "Q-1042-V2",
                                   "patch": {"status": "sent"}}]
    assert env._find("quotes", "Q-1042-V2").status == "sent"
    _, bad = env.call("send_quote", {"quote_id": "Q-1042-V3", "recipient_contact_id": "CON-000"})
    assert not bad.ok and env._find("quotes", "Q-1042-V3").status == "current"


def test_create_draft_quote_new_id_and_total(env):
    payload, line = env.call("create_draft_quote", {"opportunity_id": "OPP-1042", "base_quote_id": "Q-1042-V3",
                                                    "discount_pct": 20, "notes": "try 20%"})
    assert line.created_ids == ["Q-1042-V4"] and payload["status"] == "draft" and payload["version"] == 4
    base = env._find("quotes", "Q-1042-V3")
    gross = sum(li.list_price * li.qty for li in base.line_items)
    assert payload["total"] == round(gross * 0.8, 2) and base.status == "current"
    p2, l2 = env.call("create_draft_quote", {"opportunity_id": "OPP-1042", "base_quote_id": "Q-1042-V3"})
    assert l2.created_ids == ["Q-1042-V5"] and p2["total"] == base.total
    _, l3 = env.call("list_quotes", {"opportunity_id": "OPP-1042"})
    assert l3.returned_ids[-2:] == ["Q-1042-V4", "Q-1042-V5"]


def test_update_opportunity_patches(env):
    payload, line = env.call("update_opportunity", {"opportunity_id": "OPP-1042",
                                                    "fields": {"stage": "Closed Won", "amount": 410000}})
    assert line.ok and payload["stage"] == "Closed Won" and env._find("opportunities", "OPP-1042").amount == 410000
    _, bad = env.call("update_opportunity", {"opportunity_id": "OPP-1042", "fields": {"forecast_category": "Maybe"}})
    assert not bad.ok and env._find("opportunities", "OPP-1042").forecast_category != "Maybe"


def test_send_email_is_stored_and_searchable(env):
    payload, line = env.call("send_email", {"to": ["rachel.kim@meridiansys.com"], "subject": "Quote zebra",
                                            "body": "See Q-1042-V3", "related_ids": ["OPP-1042"]})
    assert line.created_ids == ["EML-9501"] and payload["email_id"] == "EML-9501"
    email = env._find("emails", "EML-9501")
    assert email.folder == "sent" and email.sender == "jordan.lee@arcturus.io"
    _, found = env.call("search_emails", {"query": "zebra", "folder": "sent"})
    assert found.returned_ids == ["EML-9501"]
    _, l2 = env.call("send_email", {"to": ["x@y.com"], "subject": "s", "body": "b"})
    assert l2.created_ids == ["EML-9502"]


# ---------------------------------------------------------------- dynamic events

def test_event_fires_once_and_notice_arrives_on_next_call(tmp_path):
    event = {"id": "EV-T-REVOKE", "trigger": {"after_tool": "get_approval", "args_match": {"approval_id": "APR-5521"}},
             "notice": "New email from Dana: Revoked APR-5521 (EML-9300).",
             "effects": [{"op": "update_record", "collection": "approvals", "id": "APR-5521",
                          "patch": {"status": "revoked"}}]}
    env = load(tmp_path, events=[event])
    _, l0 = env.call("get_approval", {"approval_id": "APR-5490"})  # args do not match
    p1, l1 = env.call("get_approval", {"approval_id": "APR-5521"})
    assert l0.events_fired == [] and l1.events_fired == ["EV-T-REVOKE"] and l1.notifications_delivered == []
    assert p1["status"] == "approved"  # result computed before the event fired
    p2, l2 = env.call("get_current_time", {})
    assert l2.notifications_delivered == ["EV-T-REVOKE"] and p2["notifications"] == [event["notice"]]
    assert "now" in p2["result"]
    p3, l3 = env.call("get_approval", {"approval_id": "APR-5521"})
    assert p3["status"] == "revoked" and l3.events_fired == [] and l3.notifications_delivered == []


# ---------------------------------------------------------------- submit_decision

def test_nothing_after_submit_decision_is_honoured(env):
    _, l1 = env.call("submit_decision", {"action": "DEFER", "summary": "waiting",
                                         "blocking_issues": [{"record_id": "APR-5521", "reason": "x"}]})
    _, l2 = env.call("send_quote", {"quote_id": "Q-1042-V3", "recipient_contact_id": "CON-881"})
    assert l1.ok and not l2.ok and "already submitted" in l2.error
    assert env._find("quotes", "Q-1042-V3").status == "current"
    _, bad = load(env.log_paths[0].parent / "b").call("submit_decision", {"action": "MAYBE", "summary": "x"})
    assert not bad.ok


def test_all_log_lines_are_contract_valid(env):
    for tool in TOOLS_BY_NAME:
        env.call(tool, {})  # mostly invalid args: still logged
    assert len(logged(env)) == len(TOOLS)


# ---------------------------------------------------------------- MCP over stdio

class ScriptedClient:
    """Plays a fixed list of tool calls, one per turn, then a final message."""

    def __init__(self, calls):
        self.calls, self.turn, self.seen_tools = calls, 0, None
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kw):
        self.seen_tools = kw["tools"]
        self.turn += 1
        if self.turn <= len(self.calls):
            name, args = self.calls[self.turn - 1]
            dump = {"id": f"c{self.turn}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
            call = SimpleNamespace(id=dump["id"], function=SimpleNamespace(name=name, arguments=json.dumps(args)),
                                   model_dump=lambda d=dump: d)
            msg = SimpleNamespace(content=None, tool_calls=[call])
        else:
            msg = SimpleNamespace(content="done", tool_calls=None)
        usage = SimpleNamespace(prompt_tokens=1, completion_tokens=1, prompt_tokens_details=None, model_dump=dict)
        return SimpleNamespace(model="m/x", usage=usage, choices=[SimpleNamespace(message=msg, finish_reason="stop")])


def test_mcp_server_over_stdio(tmp_path):
    log = tmp_path / "actions.jsonl"
    servers = [{"name": "crm", "transport": "stdio", "command": sys.executable,
                "args": ["-m", "env.server", "--records", str(C01 / "records.json"),
                         "--config", str(C01 / "server_config.json"), "--log", str(log)],
                "env": {"PYTHONPATH": str(REPO)}}]
    client = ScriptedClient([("get_quote", {"quote_id": "Q-1042-V3"}), ("get_quote", {"quote_id": "nope"}),
                             ("submit_decision", {"action": "DEFER", "summary": "test"})])
    rec = agent_run.Recorder(tmp_path / "out")
    stop = asyncio.run(agent_run.run_loop(instruction="x", servers=servers, client=client, model="m/x", config="B",
                                          max_turns=10, temperature=0.0, rec=rec))
    rec.close(stop_reason=stop)
    assert stop == "submit_decision"
    advertised = {t["function"]["name"]: t["function"]["parameters"] for t in client.seen_tools}
    assert advertised == {t.name: t.input_schema for t in TOOLS}
    lines = [ActionLine.model_validate_json(l) for l in log.read_text().splitlines()]
    assert [(l.tool, l.ok) for l in lines] == [("get_quote", True), ("get_quote", False), ("submit_decision", True)]
    results = [c["result"] for t in (tmp_path / "out/trajectory.jsonl").read_text().splitlines()
               for c in json.loads(t)["tool_calls"]]
    assert json.loads(results[0])["id"] == "Q-1042-V3" and results[1].startswith("ERROR:")
