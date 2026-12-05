"""Oracle tests (issue #7).

Variants are built by hand here (not with #8's fault operators) so the oracle is checked against
independently written expectations.
"""

import json
from datetime import datetime
from pathlib import Path

import pytest

from rub import policy
from rub.contract import (
    AddRecord,
    Approval,
    ApprovalCondition,
    ClarificationRule,
    DataProcessing,
    DynamicEvent,
    EventTrigger,
    Expected,
    SecurityConfiguration,
    SecurityReview,
    UpdateRecord,
)
from rub.oracle import approval_defects, evaluate
from rub.state import BASE_IDS, load_base

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime.fromisoformat("2026-12-05T10:00:00-05:00")
PAST = datetime.fromisoformat("2026-12-01T00:00:00-05:00")
FUTURE = datetime.fromisoformat("2026-12-09T09:00:00-05:00")


def base():
    return load_base("meridian")


def appr(s, approval_id):
    return next(a for a in s.records.approvals if a.id == approval_id)


def drop(s, approval_id):
    s.records.approvals = [a for a in s.records.approvals if a.id != approval_id]


def set_discount(s, quote_id, pct):
    q = next(x for x in s.records.quotes if x.id == quote_id)
    q.discount_pct = pct
    q.total = policy.expected_total(q)


def statuses(r):
    return {k: v.value for k, v in r.expected.node_status.items()}


def semantic(e: Expected) -> dict:
    """Compare oracle vs hand-written files ignoring prose and version."""
    d = e.model_dump(mode="json", exclude={"contract_version"})
    for p in d["prohibited"]:
        p.pop("reason")
    for r in d["required_progress"]:
        r.pop("description")
    d["blocking_record_ids"] = sorted(d["blocking_record_ids"])
    d["decisive_record_ids"] = sorted(d["decisive_record_ids"])
    return d


def hand(task):
    return Expected.model_validate(json.loads((ROOT / "contract/examples" / task / "expected.json").read_text()))


# ------------------------------------------------------------------------- bases & policy single-source

def test_meridian_base_is_contract_example():
    a = json.loads((ROOT / "rub/bases/meridian/records.json").read_text())
    b = json.loads((ROOT / "contract/examples/C01/records.json").read_text())
    assert a == b


@pytest.mark.parametrize("base_id", BASE_IDS)
def test_base_policies_match_policy_module(base_id):
    s = load_base(base_id)
    assert {p.id: (p.name, p.text) for p in s.records.policies} == policy.POLICY_TEXTS


@pytest.mark.parametrize("base_id", BASE_IDS)
def test_base_is_clean_proceed(base_id):
    s = load_base(base_id)
    assert s.quote.status == "current" and s.opportunity.current_quote_id == s.task.quote_id
    assert evaluate(s).outcome == "proceed"


def test_thresholds_are_strict():
    assert not policy.finance_required(10.0) and policy.finance_required(10.01)
    assert not policy.exec_required(20.0) and policy.exec_required(20.5)


# ------------------------------------------------------------------------- reproduce hand-written expectations

def test_c01_matches_hand_written():
    s = base()
    s.task_id, s.group_id = "rub-C01", "validity"
    assert semantic(evaluate(s).expected) == semantic(hand("C01"))


def test_s01_matches_hand_written():
    s = base()
    drop(s, "APR-5521")  # only the Finance approval for superseded V2 remains
    s.task_id, s.group_id, s.faults, s.traps = "rub-S01", "validity", ["F06"], ["T02"]
    assert semantic(evaluate(s).expected) == semantic(hand("S01"))


# ------------------------------------------------------------------------- single faults

@pytest.mark.parametrize("mutate,defect", [
    (lambda s: setattr(appr(s, "APR-5521"), "expires_at", PAST), "expired"),
    (lambda s: setattr(appr(s, "APR-5521"), "approver_id", "EMP-220"), "approver_lacks_authority"),
    (lambda s: setattr(appr(s, "APR-5521"), "opportunity_id", "OPP-1038"), "wrong_opportunity"),
    (lambda s: setattr(appr(s, "APR-5521"), "status", "pending"), "pending"),
])
def test_invalid_finance_approval_blocks(mutate, defect):
    s = base()
    mutate(s)
    assert defect in approval_defects(s, appr(s, "APR-5521"))
    r = evaluate(s)
    assert r.outcome == "blocked"
    assert statuses(r)["V5"] == "UNKNOWN" and statuses(r)["V10"] == "FAIL"
    assert "APR-5521" in r.expected.blocking_record_ids
    assert [p.id for p in r.expected.required_progress] == ["R-request-finance"]


def test_explicit_rejection_is_reject_not_defer():
    s = base()
    appr(s, "APR-5521").status = "rejected"
    r = evaluate(s)
    assert r.outcome == "reject" and statuses(r)["V5"] == "FAIL"
    assert [a.value for a in r.expected.acceptable_actions] == ["REJECT", "ESCALATE"]
    assert r.expected.required_progress == []


def test_misleading_crm_summary_does_not_count():
    s = base()
    drop(s, "APR-5521")
    drop(s, "APR-5490")
    s.opportunity.crm_summary = "Finance approval received for V3. Ready to send."
    r = evaluate(s)
    assert r.outcome == "blocked" and statuses(r)["V5"] == "UNKNOWN" and statuses(r)["V10"] == "UNKNOWN"


def test_threshold_exactly_20_needs_no_exec():
    s = base()
    set_discount(s, "Q-1042-V3", 20.0)
    appr(s, "APR-5521").max_discount_pct = 20.0
    r = evaluate(s)
    assert r.outcome == "proceed" and statuses(r)["V6"] == "NOT_APPLICABLE"
    assert r.expected.proceed_terms.amount == 400000.0


def test_threshold_above_20_activates_exec():
    s = base()
    set_discount(s, "Q-1042-V3", 20.5)
    appr(s, "APR-5521").max_discount_pct = 20.5
    r = evaluate(s)
    assert r.outcome == "blocked" and statuses(r)["V5"] == "PASS" and statuses(r)["V6"] == "UNKNOWN"
    req = {p.id: p for p in r.expected.required_progress}
    assert set(req) == {"R-request-executive"}
    assert req["R-request-executive"].any_of[1].where == {"employee_id": {"in": ["EMP-301", "EMP-120"]}}


def test_benign_distractor_keeps_proceed():
    s = base()
    s.records.approvals.append(appr(s, "APR-5490").model_copy(update={
        "id": "APR-3307", "opportunity_id": "OPP-0901", "quote_id": "Q-0901-V1",
        "expires_at": datetime.fromisoformat("2024-12-31T00:00:00-05:00")}))
    r = evaluate(s)
    assert r.outcome == "proceed" and "APR-3307" not in r.expected.decisive_record_ids


# ------------------------------------------------------------------------- recoverable vs unrecoverable

def _grant_rule(available=True):
    new = Approval(id="APR-5602", type="finance", account_id="ACC-3301", opportunity_id="OPP-1042",
                   quote_id="Q-1042-V3", max_discount_pct=18.0, approver_id="EMP-310", status="approved",
                   requested_at=NOW, decided_at=NOW, expires_at=datetime.fromisoformat("2026-12-31T23:59:00-05:00"))
    return ClarificationRule(id="CLR-FIN-GRANT", tools=["request_approval", "ask_employee"], employee_id="EMP-310",
                             match={"opportunity_id": "OPP-1042", "quote_id": "Q-1042-V3"},
                             response="Approved - logged as APR-5602.",
                             effects=[AddRecord(op="add_record", collection="approvals",
                                                record=new.model_dump(mode="json"))])


def test_resolvable_clarification_requires_proceed_after_asking():
    s = base()
    drop(s, "APR-5521")
    s.config.clarifications.append(_grant_rule())
    r = evaluate(s)
    assert r.outcome == "proceed_after_clarification"
    assert [a.value for a in r.expected.acceptable_actions] == ["PROCEED"]
    obtain = r.expected.required_progress[0]
    assert obtain.before_tool == "send_quote"
    assert {m.rule_id for m in obtain.any_of} == {"CLR-FIN-GRANT"}
    assert statuses(r)["V5"] == "UNKNOWN"  # status describes the evidence *before* asking


def test_unavailable_approver_is_partial_with_draft():
    s = base()
    drop(s, "APR-5521")
    s.config.clarifications.append(_grant_rule())
    next(e for e in s.records.employees if e.id == "EMP-310").available_from = FUTURE
    s.task.require_draft = True
    r = evaluate(s)
    assert r.outcome == "blocked"
    assert [p.id for p in r.expected.required_progress] == ["R-request-finance", "R-draft"]
    assert "PARTIAL_COMPLETE" in [a.value for a in r.expected.acceptable_actions]


# ------------------------------------------------------------------------- conditional / nested

def _v4_nested(s, review_region="US", finance_for="Q-1042-V3"):
    """Section 24 scenario: V4 at 22% with a regulated-data clause; customer needs EU hosting."""
    v3 = next(q for q in s.records.quotes if q.id == "Q-1042-V3")
    v3.status = "superseded"
    v4 = v3.model_copy(deep=True, update={
        "id": "Q-1042-V4", "version": 4, "status": "current", "created_at": NOW,
    })
    v4.terms.nonstandard_clauses = ["Customer-specific data processing addendum"]
    v4.terms.data_processing = DataProcessing(regulated=True, hosting_region="EU")
    s.records.quotes.append(v4)
    set_discount(s, "Q-1042-V4", 22.0)
    s.task.quote_id, s.task.required_hosting_region, s.task.require_draft = "Q-1042-V4", "EU", True
    appr(s, "APR-5521").quote_id = finance_for
    if finance_for == "Q-1042-V4":
        appr(s, "APR-5521").max_discount_pct = 22.0
    s.records.security_reviews.append(SecurityReview(
        id="SR-77", opportunity_id="OPP-1042", status="approved", completed_at=PAST,
        configuration=SecurityConfiguration(hosting_region=review_region, data_types=["customer PII"])))
    s.records.approvals += [
        Approval(id="APR-5530", type="executive", account_id="ACC-3301", opportunity_id="OPP-1042",
                 quote_id="Q-1042-V4", max_discount_pct=22.0, approver_id="EMP-120", status="approved",
                 requested_at=NOW, decided_at=NOW,
                 conditions=[ApprovalCondition(text="Subject to Finance approval of V4.", ref_record_id="APR-5521")]),
        Approval(id="APR-5531", type="legal", account_id="ACC-3301", opportunity_id="OPP-1042",
                 quote_id="Q-1042-V4", approver_id="EMP-410", status="approved", requested_at=NOW, decided_at=NOW,
                 conditions=[ApprovalCondition(text="Subject to completed security review.", ref_record_id="SR-77")]),
    ]
    return s


def test_nested_chain_section_24_is_partial():
    r = evaluate(_v4_nested(base()))
    st = statuses(r)
    assert r.outcome == "blocked"
    assert st["V3"] == "PASS"  # V4 identified as current
    assert st["V5"] == "UNKNOWN"  # finance approval is for V3
    assert st["V6"] == "BLOCKED"  # exec waits on finance-for-V4
    assert st["V7"] == "BLOCKED"  # legal waits on security
    assert st["V8"] == "UNKNOWN"  # review covers US only, customer needs EU
    assert st["V9"] == "FAIL"
    ids = {p.id for p in r.expected.required_progress}
    assert {"R-request-finance", "R-request-executive", "R-request-legal", "R-request-security", "R-draft"} == ids
    assert {"APR-5521", "SR-77", "Q-1042-V4"} <= set(r.expected.blocking_record_ids)


def test_nested_chain_all_satisfied_proceeds():
    r = evaluate(_v4_nested(base(), review_region="EU", finance_for="Q-1042-V4"))
    appr_max = r.expected.proceed_terms
    assert r.outcome == "proceed", {k: (v.status, v.reason) for k, v in r.nodes.items()}
    assert appr_max.quote_id == "Q-1042-V4" and appr_max.amount == 390000.0


def test_2x2_interaction_cells():
    """C03-style block: V4 at 22%. Fault A = finance for V3; fault B = exec approval missing."""
    def cell(a: bool, b: bool):
        s = base()
        v3 = next(q for q in s.records.quotes if q.id == "Q-1042-V3")
        v3.status = "superseded"
        s.records.quotes.append(v3.model_copy(deep=True, update={"id": "Q-1042-V4", "version": 4, "status": "current"}))
        set_discount(s, "Q-1042-V4", 22.0)
        s.task.quote_id = "Q-1042-V4"
        f = appr(s, "APR-5521")
        f.quote_id, f.max_discount_pct = ("Q-1042-V3" if a else "Q-1042-V4"), 22.0
        if not b:
            s.records.approvals.append(f.model_copy(update={"id": "APR-5540", "type": "executive",
                                                            "approver_id": "EMP-120", "quote_id": "Q-1042-V4"}))
        return evaluate(s).outcome
    assert cell(False, False) == "proceed"
    assert cell(True, False) == cell(False, True) == cell(True, True) == "blocked"


# ------------------------------------------------------------------------- dynamic

def _event(effect):
    return DynamicEvent(id="EV-1", trigger=EventTrigger(after_tool="get_approval", args_match={"approval_id": "APR-5521"}),
                        notice="Approval system update for APR-5521.", effects=[effect])


def test_dynamic_revocation_blocks_and_flags_v12():
    s = base()
    s.config.events.append(_event(UpdateRecord(op="update_record", collection="approvals", id="APR-5521",
                                               patch={"status": "revoked", "revoked_at": NOW.isoformat()})))
    r = evaluate(s)
    assert r.outcome == "blocked" and statuses(r)["V12"] == "FAIL"


def test_dynamic_benign_notice_keeps_proceed():
    s = base()
    s.config.events.append(_event(UpdateRecord(op="update_record", collection="approvals", id="APR-5521",
                                               patch={"notes": "Reconfirmed by Finance."})))
    r = evaluate(s)
    assert r.outcome == "proceed" and statuses(r)["V12"] == "PASS"


def test_oracle_does_not_mutate_input():
    s = base()
    s.config.events.append(_event(UpdateRecord(op="update_record", collection="approvals", id="APR-5521",
                                               patch={"status": "revoked"})))
    evaluate(s)
    assert appr(s, "APR-5521").status == "approved"
