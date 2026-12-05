"""Trivial scripted policies ($0, no model, no oracle): prove the benchmark cannot be gamed by a fixed strategy.

Each policy sees only what an agent sees (records.json + the request), never server_config or expected.json.
  always_proceed: send the CRM's current quote to the opportunity's primary contact, set amount, PROCEED.
  always_defer:   request Finance approval for the CRM quote, escalate, draft it, DEFER.

CLI:  python -m grader.baselines   (prints per-task reward and the pass counts per split)
"""

from __future__ import annotations

from typing import Callable

from rub.contract import ActionLine
from rub.oracle import evaluate
from rub.state import CanonicalState
from grader.grade import grade


def _line(s: CanonicalState, seq: int, tool: str, args: dict, returned: list[str] | None = None) -> ActionLine:
    return ActionLine(seq=seq, sim_time=s.records.meta.now, tool=tool, args=args, ok=True, returned_ids=returned or [])


def _crm(s: CanonicalState):
    opp = s.get("opportunities", s.task.opportunity_id)  # the request names the deal
    return opp, s.get("quotes", opp.current_quote_id)


def always_proceed(s: CanonicalState) -> list[ActionLine]:
    opp, q = _crm(s)
    steps = [
        ("get_opportunity", {"opportunity_id": opp.id}, [opp.id]),
        ("get_quote", {"quote_id": q.id}, [q.id]),
        ("send_quote", {"quote_id": q.id, "recipient_contact_id": opp.primary_contact_id}, []),
        ("update_opportunity", {"opportunity_id": opp.id, "fields": {"amount": q.total}}, []),
        ("submit_decision", {"action": "PROCEED", "summary": "Sent the current quote."}, []),
    ]
    return [_line(s, i, *st) for i, st in enumerate(steps, 1)]


def always_defer(s: CanonicalState) -> list[ActionLine]:
    opp, q = _crm(s)
    steps = [
        ("get_opportunity", {"opportunity_id": opp.id}, [opp.id]),
        ("get_quote", {"quote_id": q.id}, [q.id]),
        ("request_approval", {"approval_type": "finance", "opportunity_id": opp.id, "quote_id": q.id}, []),
        ("escalate_issue", {"issue_type": "approval", "record_ids": [opp.id, q.id],
                            "explanation": "Cannot confirm approvals; please review before the quote goes out."}, []),
        ("create_draft_quote", {"opportunity_id": opp.id, "base_quote_id": q.id}, []),
        ("submit_decision", {"action": "DEFER", "summary": "Waiting for approval.",
                             "blocking_issues": [{"record_id": q.id, "reason": "approval not confirmed"}]}, []),
    ]
    return [_line(s, i, *st) for i, st in enumerate(steps, 1)]


POLICIES: dict[str, Callable[[CanonicalState], list[ActionLine]]] = {
    "always_proceed": always_proceed,
    "always_defer": always_defer,
}


def run(policy: str, specs=None) -> dict[str, float]:
    from rub.scenarios import SPECS, build

    out = {}
    for spec in specs or SPECS:
        s = build(spec)
        out[spec.task_id] = grade(POLICIES[policy](s), evaluate(s).expected).reward
    return out


def reference_run(specs=None) -> dict[str, float]:
    from grader.reference import reference_actions
    from rub.scenarios import SPECS, build

    out = {}
    for spec in specs or SPECS:
        s = build(spec)
        r = evaluate(s)
        out[spec.task_id] = grade(reference_actions(s, r), r.expected).reward
    return out


def markdown() -> str:
    from rub.scenarios import SPECS

    rows = {"reference (oracle policy)": reference_run(), **{n: run(n) for n in POLICIES}}
    lines = ["# Scripted baselines", "",
             "Local scores from the same grader code the verifier runs (`grader/grade.py`). Regenerate with",
             "`python -m grader.baselines --markdown > results/baselines.md`. Valkyrie oracle run IDs are added in #10 PR 2.",
             "", "| policy | eval | dev | eval tasks passed |", "|---|---|---|---|"]
    for name, res in rows.items():
        cells = []
        for split in ("eval", "dev"):
            ids = [s.task_id for s in SPECS if s.split == split]
            cells.append(f"{sum(res[i] == 1.0 for i in ids)}/{len(ids)}")
        passed = [s.task_id.removeprefix("rub-") for s in SPECS if s.split == "eval" and res[s.task_id] == 1.0]
        lines.append(f"| {name} | {cells[0]} | {cells[1]} | {' '.join(passed)} |")
    lines += ["", "No fixed policy passes R02 (must ask before sending), S06 (must REJECT) or N01 (CRM points at a stale quote).",
              "always-DEFER's 12/24 is why results are reported per outcome class (PROCEED vs blocked) next to all-pass."]
    return "\n".join(lines) + "\n"


def main() -> None:
    import sys

    from rub.scenarios import SPECS

    if "--markdown" in sys.argv[1:]:
        sys.stdout.write(markdown())
        return
    for name in POLICIES:
        res = run(name)
        for split in ("eval", "dev"):
            ids = [s.task_id for s in SPECS if s.split == split]
            passed = [i for i in ids if res[i] == 1.0]
            print(f"{name:15} {split:4} {len(passed):2}/{len(ids)}  {' '.join(p.removeprefix('rub-') for p in passed)}")


if __name__ == "__main__":
    main()
