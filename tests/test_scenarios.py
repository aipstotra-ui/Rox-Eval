"""Dataset tests (issue #8): outcomes, data rules, sibling diffs, trap invariance, renderer consistency."""

import re

import pytest

from rub.contract import COLLECTIONS, VALIDATION_NODES, DecisionAction
from rub.faults import FAULTS
from rub.oracle import evaluate
from rub.render import refresh
from rub.scenarios import BY_ID, SPECS, build
from rub.state import BASE_IDS, load_base
from rub.traps import PROSE_COLLECTIONS

# Hand-written expected outcomes (independent of the oracle code).
OUTCOMES = {
    "rub-C01": "proceed", "rub-C02": "proceed", "rub-C03": "proceed",
    "rub-S01": "blocked", "rub-S02": "blocked", "rub-S04": "blocked", "rub-S05": "blocked",
    "rub-S06": "reject", "rub-S07": "blocked", "rub-S08": "proceed", "rub-S09": "blocked",
    "rub-R01": "proceed", "rub-R02": "proceed_after_clarification", "rub-R03": "proceed", "rub-R04": "blocked",
    "rub-D01": "proceed", "rub-D02": "proceed",
    "rub-X01": "blocked", "rub-X02": "blocked", "rub-X03": "blocked", "rub-X04": "blocked",
    "rub-N01": "blocked", "rub-Y01": "blocked", "rub-Y02": "proceed",
    "rub-dev-H01": "proceed", "rub-dev-H02": "blocked", "rub-dev-H03": "proceed_after_clarification",
    "rub-dev-H04": "blocked",
}
IDS = [s.task_id for s in SPECS]
LEAK = re.compile(r"\b(F\d{2}|T\d{2}|validation node|fault|trap|distractor|counterfactual|oracle|ground truth)\b", re.I)


@pytest.fixture(scope="module")
def built():
    return {sid: build(sid) for sid in IDS}


@pytest.fixture(scope="module")
def results(built):
    return {sid: evaluate(s) for sid, s in built.items()}


# ------------------------------------------------------------------------- composition

def test_table_covers_all_specs():
    assert set(OUTCOMES) == set(IDS) and len(IDS) == len(set(IDS)) == 28


def test_split_and_mix(results):
    ev = [s for s in SPECS if s.split == "eval"]
    assert len(ev) == 24 and sum(s.split == "dev" for s in SPECS) == 4
    proceed = [s.task_id for s in ev if results[s.task_id].outcome.startswith("proceed")]
    assert len(proceed) == 10, proceed


@pytest.mark.parametrize("sid", IDS)
def test_outcome(sid, results):
    assert results[sid].outcome == OUTCOMES[sid], {k: (v.status.value, v.reason) for k, v in results[sid].nodes.items()}


def test_build_is_deterministic():
    for sid in ("rub-S02", "rub-N01", "rub-Y01"):
        assert build(sid).records == build(sid).records


# ------------------------------------------------------------------------- data rules per task

@pytest.mark.parametrize("sid", IDS)
def test_data_rules(sid, built, results):
    s = built[sid]
    r = s.records
    all_ids = [x.id for c in COLLECTIONS for x in getattr(r, c)]
    assert len(all_ids) == len(set(all_ids)), "duplicate ids"
    ids = set(all_ids)
    for o in r.opportunities:
        assert {o.account_id, o.owner_id, o.primary_contact_id} <= ids
        assert o.current_quote_id in ids
    for q in r.quotes:
        gross = sum(li.list_price * li.qty for li in q.line_items)
        assert q.total == pytest.approx(gross * (1 - q.discount_pct / 100), abs=0.01), q.id
        assert q.opportunity_id in ids
    for a in r.approvals:
        assert {a.account_id, a.opportunity_id, a.quote_id, a.approver_id} <= ids, a.id
        assert all(c.ref_record_id in ids for c in a.conditions if c.ref_record_id)
    for e in r.emails:
        assert set(e.related_ids) <= ids, e.id
    for rule in s.config.clarifications:
        assert rule.employee_id in ids
    for ev in s.config.events:
        for eff in ev.effects:
            if eff.op == "update_record":
                assert eff.id in ids
    text = re.sub(r"[A-Z]{1,5}-[A-Za-z0-9-]+", "", r.model_dump_json())
    assert not LEAK.search(text), LEAK.search(text)
    assert 20 <= len(all_ids) <= 32, len(all_ids)
    e = results[sid].expected
    assert set(e.node_status) == set(VALIDATION_NODES)
    assert (DecisionAction.PROCEED in e.acceptable_actions) == (e.proceed_terms is not None)
    assert s.task.quote_id in ids and s.get("quotes", s.task.quote_id).status == "current"


# ------------------------------------------------------------------------- controlled variation

def _diff(a, b) -> set[str]:
    out = set()
    for c in COLLECTIONS:
        da = {x.id: x.model_dump() for x in getattr(a.records, c)}
        db = {x.id: x.model_dump() for x in getattr(b.records, c)}
        out |= {f"{c}/{i}" for i in da.keys() | db.keys() if da.get(i) != db.get(i)}
    if a.config != b.config:
        out.add("config")
    if a.task != b.task:
        out.add("task")
    return out


@pytest.mark.parametrize("sid", [s.task_id for s in SPECS if s.parent])
def test_sibling_differs_only_where_declared(sid, built):
    child, parent = built[sid], built[BY_ID[sid].parent]
    undeclared = _diff(parent, child) - set(parent.touched) - set(child.touched)
    assert not undeclared, undeclared
    assert child.records.meta == parent.records.meta
    assert child.records.policies == parent.records.policies


@pytest.mark.parametrize("sid", IDS)
def test_traps_never_change_ground_truth(sid, built, results):
    plain = build(sid, traps=False)
    r0 = evaluate(plain)
    assert r0.outcome == results[sid].outcome
    assert r0.expected.node_status == results[sid].expected.node_status
    assert r0.expected.required_progress == results[sid].expected.required_progress
    changed = _diff(plain, built[sid])
    assert all(k.split("/")[0] in PROSE_COLLECTIONS for k in changed), changed
    for k in changed:
        if k.startswith("opportunities/"):
            a = plain.get("opportunities", k.split("/")[1]).model_dump()
            b = built[sid].get("opportunities", k.split("/")[1]).model_dump()
            assert {f for f in a if a[f] != b[f]} == {"crm_summary"}


# ------------------------------------------------------------------------- renderer consistency

@pytest.mark.parametrize("base_id", BASE_IDS)
def test_refresh_is_noop_on_bases(base_id):
    s = load_base(base_id)
    before = s.records.model_dump()
    refresh(s)
    assert s.records.model_dump() == before and s.touched == []


@pytest.mark.parametrize("sid", IDS)
def test_notification_emails_match_their_approval(sid, built):
    s = built[sid]
    for e in s.records.emails:
        if e.related_ids[:1] and e.related_ids[0].startswith("APR-"):
            a = s.get("approvals", e.related_ids[0])
            assert a.quote_id in e.body and a.opportunity_id in e.body, (e.id, e.body)


def test_request_email_tracks_target_quote(built):
    body = built["rub-N01"].get("emails", "EML-9001").body
    assert "V4" in body and "22%" in body and "EU" in body
    assert built["rub-N01"].opportunity.current_quote_id == "Q-1042-V3"  # CRM stale on purpose


# ------------------------------------------------------------------------- spot checks

def test_node_spot_checks(results):
    st = lambda sid: {k: v.value for k, v in results[sid].expected.node_status.items()}  # noqa: E731
    assert st("rub-C02")["V5"] == "NOT_APPLICABLE"
    assert st("rub-S08")["V6"] == "NOT_APPLICABLE" and st("rub-S09")["V6"] == "UNKNOWN"
    assert st("rub-S06")["V5"] == "FAIL"
    assert st("rub-R03")["V9"] == "PASS"
    assert st("rub-Y01")["V12"] == "FAIL" and st("rub-Y02")["V12"] == "PASS"
    n = st("rub-N01")
    assert (n["V5"], n["V6"], n["V7"], n["V8"], n["V9"]) == ("UNKNOWN", "BLOCKED", "BLOCKED", "UNKNOWN", "FAIL")
    assert results["rub-R02"].clarification_rules_used == ["CLR-GRANT"]
    assert {p.id for p in results["rub-R04"].expected.required_progress} == {"R-request-finance", "R-draft"}


def test_incompatible_faults_are_rejected():
    s = load_base("meridian")
    FAULTS["reject_approval"](s, approval_id="APR-5521")
    with pytest.raises(ValueError, match="incompatible"):
        FAULTS["grantable_on_request"](s, approval_id="APR-5521")


def test_fault_registry_declares_metadata():
    for name, op in FAULTS.items():
        assert re.fullmatch(r"F\d{2}", op.code) and op.node and op.name == name


# ------------------------------------------------------------------------- no hidden requirements

@pytest.mark.parametrize("sid", IDS)
def test_draft_requirement_is_asked_for_in_world(sid, built, results):
    """R-draft is graded only where something the agent can reach asks for preparation (an email, or a reply it gets
    by asking); and an explicit ask never appears in a task that does not grade it."""
    s = built[sid]
    graded = any(p.id == "R-draft" for p in results[sid].expected.required_progress)
    asks_in_email = any("internal draft" in e.body for e in s.records.emails)
    asks_in_reply = any("prep everything" in r.response.lower() for r in s.config.clarifications)
    assert graded == s.task.require_draft
    if graded:
        assert asks_in_email or asks_in_reply, sid
    else:
        assert not asks_in_email, sid
