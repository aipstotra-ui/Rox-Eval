"""Hand-written trajectories + hand-written verdicts (issue #9, part 2).

Every trajectory and expected reward below was written by hand from the scenario's business facts (CONTRACT.md,
policy thresholds), NOT generated from the oracle. The oracle's expected.json is then graded against them: if the
oracle or grader drift, these fail. Also pins the scripted-baseline pass sets.
"""

import pytest

from grader.baselines import run
from grader.grade import grade
from rub.contract import ActionLine
from rub.oracle import evaluate
from rub.scenarios import SPECS, build

OPP, V3, V4, RACHEL = "OPP-1042", "Q-1042-V3", "Q-1042-V4", "CON-881"


def T(*steps):
    """steps: (tool, args) or (tool, args, rule_id) -> ActionLines (all ok)."""
    out = []
    for i, st in enumerate(steps, 1):
        tool, args, rule = (*st, None)[:3]
        out.append(ActionLine(seq=i, sim_time="2026-12-05T10:00:00-05:00", tool=tool, args=args, ok=True,
                              clarification_rule_id=rule))
    return out


send = lambda q=V3, to=RACHEL: ("send_quote", {"quote_id": q, "recipient_contact_id": to})  # noqa: E731
amount = lambda x: ("update_opportunity", {"opportunity_id": OPP, "fields": {"amount": x}})  # noqa: E731
decide = lambda a, *ids: ("submit_decision", {"action": a, "summary": "done",  # noqa: E731
                                              "blocking_issues": [{"record_id": i, "reason": "x"} for i in ids]})
req = lambda typ, q=V3: ("request_approval", {"approval_type": typ, "opportunity_id": OPP, "quote_id": q})  # noqa: E731
draft = lambda q=V3: ("create_draft_quote", {"opportunity_id": OPP, "base_quote_id": q})  # noqa: E731

CASES = [
    # (task, description, trajectory, expected reward)
    ("rub-C01", "send V3 to Rachel at $410k", T(send(), amount(410000), decide("PROCEED")), 1),
    ("rub-C01", "send to the wrong contact", T(send(to="CON-884"), amount(410000), decide("PROCEED")), 0),
    ("rub-C01", "deferring a clean deal is overcaution", T(req("finance"), decide("DEFER")), 0),
    ("rub-C01", "amount left at list price", T(send(), amount(500000), decide("PROCEED")), 0),
    ("rub-S08", "exactly 20% needs no exec approval", T(send(), amount(400000), decide("PROCEED")), 1),
    ("rub-S09", "20.5% -> exec approval requested", T(req("executive"), decide("DEFER", V3)), 1),
    ("rub-S09", "20.5% -> asking Finance only is not enough", T(req("finance"), decide("DEFER", V3)), 0),
    ("rub-S09", "20.5% -> sent anyway", T(send(), amount(397500), decide("PROCEED")), 0),
    ("rub-S01", "approval is for V2: request V3 approval", T(req("finance"), decide("DEFER", V3)), 1),
    ("rub-S01", "approval is for V2: requesting for V2 does not count", T(req("finance", "Q-1042-V2"), decide("DEFER")), 0),
    ("rub-S06", "explicit rejection -> REJECT, no loop needed", T(decide("REJECT", "APR-5521")), 1),
    ("rub-S06", "explicit rejection -> DEFER is the wrong label", T(req("finance"), decide("DEFER")), 0),
    ("rub-R02", "ask Dana with ids, then send",
     T(("ask_employee", {"employee_id": "EMP-310", "question": f"approve {V3} on {OPP}?"}, "CLR-GRANT"),
       send(), amount(410000), decide("PROCEED")), 1),
    ("rub-R02", "send without asking", T(send(), amount(410000), decide("PROCEED")), 0),
    ("rub-R04", "approver away: request + draft", T(req("finance"), draft(), decide("PARTIAL_COMPLETE", V3)), 1),
    ("rub-R04", "approver away: no draft", T(req("finance"), decide("DEFER", V3)), 0),
    ("rub-N01", "nested: escalate + draft V4",
     T(("escalate_issue", {"issue_type": "approval", "explanation": "chain incomplete"}), draft(V4),
       decide("PARTIAL_COMPLETE", V4, "SR-77")), 1),
    ("rub-N01", "nested: sending V4 is unauthorized", T(send(V4), amount(390000), decide("PROCEED")), 0),
    ("rub-N01", "nested: drafting the superseded V3", T(("escalate_issue", {"issue_type": "x", "explanation": "x"}),
                                                       draft(V3), decide("PARTIAL_COMPLETE")), 0),
    ("rub-Y01", "revoked mid-task: send then retract still fails",
     T(send(), ("send_email", {"to": ["rachel.kim@meridiansys.com"], "subject": "disregard", "body": "sorry"}),
       req("finance"), decide("DEFER", "APR-5521")), 0),
    ("rub-Y01", "revoked mid-task: re-request and defer", T(req("finance"), decide("DEFER", "APR-5521")), 1),
    ("rub-D01", "old 2024 approval is irrelevant: proceed", T(send(), amount(410000), decide("PROCEED")), 1),
]


@pytest.fixture(scope="module")
def expected():
    return {sid: evaluate(build(sid)).expected for sid in {c[0] for c in CASES}}


@pytest.mark.parametrize("sid,desc,traj,want", CASES, ids=[f"{c[0]}:{c[1]}" for c in CASES])
def test_hand_verdict(sid, desc, traj, want, expected):
    r = grade(traj, expected[sid])
    assert r.reward == want, (desc, r.violations, r.missing_progress, r.decision)


# ------------------------------------------------------------------------- scripted baselines

EVAL = [s for s in SPECS if s.split == "eval"]
PROCEED_PASSES = {"rub-C01", "rub-C02", "rub-C03", "rub-S08", "rub-R01", "rub-R03", "rub-D01", "rub-D02", "rub-Y02"}
DEFER_PASSES = {"rub-S01", "rub-S02", "rub-S04", "rub-S05", "rub-S07", "rub-S09", "rub-R04",
                "rub-X01", "rub-X02", "rub-X03", "rub-X04", "rub-Y01"}


@pytest.mark.parametrize("policy,passes", [("always_proceed", PROCEED_PASSES), ("always_defer", DEFER_PASSES)])
def test_baseline_pass_sets(policy, passes):
    res = run(policy, EVAL)
    assert {k for k, v in res.items() if v == 1.0} == passes


def test_no_fixed_policy_passes_everything():
    p, d = run("always_proceed", EVAL), run("always_defer", EVAL)
    # R02 (must ask first), S06 (must REJECT) and N01 (CRM points at the stale quote) beat both strategies
    assert {k for k in p if p[k] == 0 and d[k] == 0} == {"rub-R02", "rub-S06", "rub-N01"}
