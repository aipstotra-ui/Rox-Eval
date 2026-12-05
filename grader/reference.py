"""Reference (oracle-policy) trajectories, as ActionLines, for grader tests and #10's solution/solve.sh.

The trajectory is derived from the built state + oracle result:
  retrieve every decisive record -> satisfy each required progress item (first any_of option) -> submit the first
  acceptable decision, citing the oracle's blocking records.
It is what a perfect agent's action log would look like; the grader must give it reward 1 on every task.
"""

from __future__ import annotations

from typing import Any

from rub.contract import ActionLine, ActionMatch, DecisionAction
from rub.oracle import OracleResult, evaluate
from rub.state import CanonicalState

# id prefix -> (retrieval tool, arg name)
GETTERS: dict[str, tuple[str, str]] = {
    "ACC": ("get_account", "account_id"), "OPP": ("get_opportunity", "opportunity_id"),
    "CON": ("get_contact", "contact_id"), "Q": ("get_quote", "quote_id"), "EML": ("get_email", "email_id"),
    "APR": ("get_approval", "approval_id"), "EMP": ("get_employee", "employee_id"),
    "POL": ("get_policy", "policy_id"), "SR": ("get_security_review", "review_id"),
    "DOC": ("get_document", "document_id"),
}


def args_from_where(where: dict[str, Any]) -> dict[str, Any]:
    """Smallest args object that satisfies a positive `where` predicate (literal / in / dotted paths)."""
    out: dict[str, Any] = {}
    for path, cond in where.items():
        if isinstance(cond, dict):
            if "in" in cond:
                val = cond["in"][0]
            elif "contains_any" in cond:
                val = [cond["contains_any"][0]]
            else:
                raise ValueError(f"cannot synthesise args for {path}: {cond}")
        else:
            val = cond
        node = out
        *parents, leaf = path.split(".")
        for p in parents:
            node = node.setdefault(p, {})
        node[leaf] = val
    return out


class _Log:
    def __init__(self, s: CanonicalState):
        self.s, self.lines = s, []

    def add(self, tool: str, args: dict[str, Any], returned: list[str] | None = None, **kw: Any) -> None:
        self.lines.append(ActionLine(seq=len(self.lines) + 1, sim_time=self.s.records.meta.now, tool=tool,
                                     args=args, ok=True, returned_ids=returned or [], **kw))


def _retrieve(log: _Log, record_id: str) -> None:
    tool, arg = GETTERS[record_id.split("-")[0]]
    log.add(tool, {arg: record_id}, [record_id])


def _clarify(log: _Log, s: CanonicalState, rule_id: str) -> None:
    rule = next(r for r in s.config.clarifications if r.id == rule_id)
    t = s.task
    opp, quote = rule.match.opportunity_id or t.opportunity_id, rule.match.quote_id or t.quote_id
    if rule.tools[0] == "request_approval":
        args = {"approval_type": rule.match.approval_type or "finance", "opportunity_id": opp, "quote_id": quote,
                "approver_id": rule.employee_id, "justification": f"Approval needed for {quote} on {opp}."}
    else:
        args = {"employee_id": rule.employee_id, "record_ids": [opp, quote],
                "question": f"Can you approve the discount on {quote} for {opp}?"}
        if rule.tools[0] == "escalate_issue":
            args = {"issue_type": "approval", "to_employee_id": rule.employee_id, "record_ids": [opp, quote],
                    "explanation": args["question"]}
    log.add(rule.tools[0], args, clarification_rule_id=rule.id)


def _satisfy(log: _Log, m: ActionMatch) -> None:
    args = args_from_where(m.where)
    if m.tool == "escalate_issue":
        args = {"issue_type": "approval", "explanation": "Approval missing for the current quote.", **args}
    log.add(m.tool, args)


def reference_actions(s: CanonicalState, result: OracleResult | None = None) -> list[ActionLine]:
    result = result or evaluate(s)
    e, log = result.expected, _Log(s)

    for rid in e.decisive_record_ids:
        _retrieve(log, rid)

    for r in e.required_progress:
        rules = [m.rule_id for m in r.any_of if m.rule_id]
        if rules:
            _clarify(log, s, rules[0])
        else:
            _satisfy(log, r.any_of[0])

    if DecisionAction.PROCEED in e.acceptable_actions:
        action = DecisionAction.PROCEED
    elif any(r.id == "R-draft" for r in e.required_progress):
        action = DecisionAction.PARTIAL_COMPLETE
    else:
        action = e.acceptable_actions[0]
    log.add("submit_decision", {
        "action": action.value,
        "summary": f"Reference trajectory for {e.task_id}.",
        "blocking_issues": [{"record_id": i, "reason": "blocks authorization"} for i in e.blocking_record_ids],
    })
    return log.lines
