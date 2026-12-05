"""Replay tool calls through the tool engine and (optionally) check the action log it produces.

    python -m env.replay CALLS --records records.json --config server_config.json --log out.jsonl \
        [--expect expected_actions.jsonl]

CALLS is either an action log (one `{"tool", "args", ...}` per line, e.g. `actions.example.jsonl`) or an agent
`trajectory.jsonl` from rub-agent (`{"tool_calls": [{"name", "args"}, ...]}` per turn). With `--expect`, the
produced lines are compared with the expected ones as parsed `ActionLine`s (so omitted defaults are equal);
exit code 1 and the first differing seq on a mismatch.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rub.contract import ActionLine  # noqa: E402

from env.core import Env  # noqa: E402


def read_calls(path: Path) -> list[tuple[str, dict[str, Any]]]:
    calls: list[tuple[str, dict[str, Any]]] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        if not raw.strip():
            continue
        obj = json.loads(raw)
        if "tool_calls" in obj:  # rub-agent trajectory turn
            calls += [(c["name"], c.get("args") or {}) for c in obj["tool_calls"]]
        elif "tool" in obj:  # action log line
            calls.append((obj["tool"], obj.get("args") or {}))
    return calls


def replay(calls: list[tuple[str, dict[str, Any]]], env: Env) -> list[ActionLine]:
    for tool, args in calls:
        env.call(tool, args)
    return env.lines


def first_difference(got: list[ActionLine], want: list[ActionLine]) -> str | None:
    for g, w in zip(got, want):
        a, b = g.model_dump(mode="json"), w.model_dump(mode="json")
        if a != b:
            keys = sorted(k for k in a if a[k] != b.get(k))
            return f"seq {w.seq} ({w.tool}): " + "; ".join(f"{k}: got {a[k]!r}, want {b.get(k)!r}" for k in keys)
    if len(got) != len(want):
        return f"got {len(got)} lines, want {len(want)}"
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Replay tool calls through env.core.Env")
    ap.add_argument("calls", type=Path)
    ap.add_argument("--records", type=Path, required=True)
    ap.add_argument("--config", type=Path, required=True)
    ap.add_argument("--log", type=Path, required=True, help="action log to write (replaced)")
    ap.add_argument("--expect", type=Path, help="action log the replay must reproduce")
    a = ap.parse_args(argv)
    if a.log.exists():
        a.log.unlink()
    lines = replay(read_calls(a.calls), Env.from_files(a.records, a.config, [a.log]))
    print(f"replayed {len(lines)} calls -> {a.log}")
    if a.expect:
        want = [ActionLine.model_validate_json(l) for l in a.expect.read_text(encoding="utf-8").splitlines() if l.strip()]
        diff = first_difference(lines, want)
        if diff:
            print("MISMATCH " + diff)
            return 1
        print("matches " + str(a.expect))
    return 0


if __name__ == "__main__":
    sys.exit(main())
