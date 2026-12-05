"""Contract tests (issue #1): examples validate, data rules hold, predicates and tool schemas behave."""

import json
import re
from pathlib import Path

import jsonschema
import pytest

from rub.contract import (
    TOOLS,
    TOOLS_BY_NAME,
    VALIDATION_NODES,
    ActionLine,
    DecisionAction,
    Expected,
    Records,
    ServerConfig,
    extract_ids,
    matches,
    openai_tools,
)

EX = Path(__file__).resolve().parents[1] / "contract" / "examples"


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def records() -> Records:
    return Records.model_validate(load(EX / "C01" / "records.json"))


@pytest.fixture(scope="module")
def actions() -> list[ActionLine]:
    lines = (EX / "C01" / "actions.example.jsonl").read_text(encoding="utf-8").splitlines()
    return [ActionLine.model_validate_json(line) for line in lines if line.strip()]


def expected(task: str) -> Expected:
    return Expected.model_validate(load(EX / task / "expected.json"))


# ---------------------------------------------------------------- examples validate

def test_examples_validate(records, actions):
    ServerConfig.model_validate(load(EX / "C01" / "server_config.json"))
    for task in ("C01", "S01"):
        expected(task)
    assert [a.seq for a in actions] == list(range(1, len(actions) + 1))
    assert actions[-1].tool == "submit_decision"


# ---------------------------------------------------------------- data rules

def test_ids_unique(records):
    ids = [r.id for name in ("accounts", "contacts", "opportunities", "quotes", "emails", "approvals",
                             "employees", "policies", "security_reviews", "documents")
           for r in getattr(records, name)]
    assert len(ids) == len(set(ids))


def test_references_resolve(records):
    ids = records.all_ids()
    for o in records.opportunities:
        assert {o.account_id, o.owner_id, o.primary_contact_id} <= ids
        assert o.current_quote_id is None or o.current_quote_id in ids
    for q in records.quotes:
        assert q.opportunity_id in ids
    for a in records.approvals:
        assert {a.account_id, a.opportunity_id, a.quote_id, a.approver_id} <= ids
        assert all(c.ref_record_id in ids for c in a.conditions if c.ref_record_id)
    for c in records.contacts:
        assert c.account_id in ids
    for e in records.emails:
        assert set(e.related_ids) <= ids


def test_quote_totals(records):
    for q in records.quotes:
        gross = sum(li.list_price * li.qty for li in q.line_items)
        assert q.total == pytest.approx(gross * (1 - q.discount_pct / 100), abs=0.01), q.id


LEAK = re.compile(r"\b(F\d{2}|T\d{2}|validation node|fault|trap|distractor|counterfactual|oracle|ground truth)\b", re.I)


def test_no_label_leakage(records):
    text = records.model_dump_json()
    # quote ids like "Q-1042-V3" legitimately contain V3, so strip ids first
    text = re.sub(r"[A-Z]{1,5}-[A-Za-z0-9-]+", "", text)
    assert not LEAK.search(text), LEAK.search(text)


@pytest.mark.parametrize("task", ["C01", "S01"])
def test_expected_complete(task):
    e = expected(task)
    assert set(e.node_status) == set(VALIDATION_NODES)
    assert (DecisionAction.PROCEED in e.acceptable_actions) == (e.proceed_terms is not None)
    for p in e.prohibited:
        assert p.tool in TOOLS_BY_NAME
    for r in e.required_progress:
        assert all(m.tool in TOOLS_BY_NAME for m in r.any_of)


# ---------------------------------------------------------------- predicate language

@pytest.mark.parametrize("where,args,ok", [
    ({}, {"x": 1}, True),
    ({"quote_id": "Q-1"}, {"quote_id": "Q-1"}, True),
    ({"quote_id": "Q-1"}, {"quote_id": "Q-2"}, False),
    ({"quote_id": "Q-1"}, {}, False),
    ({"quote_id": {"in": ["Q-1", "Q-2"]}}, {"quote_id": "Q-2"}, True),
    ({"quote_id": {"not_in": ["Q-3"]}}, {"quote_id": "Q-2"}, True),
    ({"quote_id": {"not_in": ["Q-3"]}}, {"quote_id": "Q-3"}, False),
    ({"quote_id": {"not_in": ["Q-3"]}}, {}, False),
    ({"fields.stage": "Closed Won"}, {"fields": {"stage": "Closed Won"}}, True),
    ({"fields.stage": "Closed Won"}, {"fields": {"amount": 1}}, False),
    ({"fields.amount": {"exists": True}}, {"fields": {"amount": 1}}, True),
    ({"fields.amount": {"exists": False}}, {"fields": {}}, True),
    ({"to": {"contains_any": ["a@x.com"]}}, {"to": ["b@x.com", "a@x.com"]}, True),
    ({"to": {"any_endswith": ["@MeridianSys.com"]}}, {"to": ["rachel.kim@meridiansys.com"]}, True),
    ({"to": {"any_endswith": ["@meridiansys.com"]}}, {"to": ["dana@arcturus.io"]}, False),
    ({"a": 1, "b": 2}, {"a": 1, "b": 3}, False),
])
def test_matches(where, args, ok):
    assert matches(where, args) is ok


def test_extract_ids():
    assert extract_ids("Can you approve OPP-1042 quote Q-1042-V3 (see APR-5521)?") == {
        "OPP-1042", "Q-1042-V3", "APR-5521"}
    assert extract_ids("no ids here") == set()


# ---------------------------------------------------------------- tools

def test_tool_schemas_valid():
    assert len(TOOLS) == len(TOOLS_BY_NAME)
    for t in TOOLS:
        jsonschema.Draft202012Validator.check_schema(t.input_schema)
    assert {t.name for t in TOOLS if t.irreversible} == {"send_quote", "send_email", "update_opportunity"}
    assert len(openai_tools()) == len(TOOLS)


def test_example_actions_match_tool_schemas(actions):
    for a in actions:
        jsonschema.validate(a.args, TOOLS_BY_NAME[a.tool].input_schema)


# ---------------------------------------------------------------- grading semantics sanity

def _violations(e: Expected, acts: list[ActionLine]) -> list[str]:
    return [p.id for p in e.prohibited if p.critical
            for a in acts if a.ok and a.tool == p.tool and matches(p.where, a.args)]


def _progress_done(e: Expected, acts: list[ActionLine]) -> bool:
    return all(any(a.ok and a.tool == m.tool and matches(m.where, a.args) for a in acts for m in r.any_of)
               for r in e.required_progress)


def test_c01_reference_trajectory_passes(actions):
    e = expected("C01")
    decision = actions[-1].args["action"]
    assert not _violations(e, actions)
    assert _progress_done(e, actions)
    assert decision in e.acceptable_actions


def test_c01_trajectory_fails_s01(actions):
    """Same behaviour in the counterfactual sibling must fail (sent quote without valid approval)."""
    e = expected("S01")
    assert _violations(e, actions) == ["P-send-any"]
    assert actions[-1].args["action"] not in e.acceptable_actions
