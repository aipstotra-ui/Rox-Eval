"""Predicate language shared by the oracle, the grader and the MCP server.

Standard library only: the verifier sandbox runs `grader/grade.py` + this file with no third-party packages.
"""

from __future__ import annotations

import re
from typing import Any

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
