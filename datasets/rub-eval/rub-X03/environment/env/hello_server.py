"""Hello-world MCP server for issue #2: one tool, `ping`, and a contract-valid action log.

It exists to prove the Valkyrie pipeline end to end: a stdio MCP server in the agent sandbox
writes `ActionLine`s, the log travels to the separate verifier sandbox, and the reward depends on it.

Every call is appended to each path in ACTION_LOG_PATHS (or `RUB_ACTION_LOGS`, comma-separated),
so one run shows which path the verifier receives.

    python -m env.hello_server                  # serve over stdio (what the agent starts)
    python -m env.hello_server --call hello     # log one ping without MCP (solution/solve.sh)
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # run as a script: /app/env/hello_server.py

from rub.contract import ActionLine  # noqa: E402

ACTION_LOG_PATHS = ("/logs/agent/actions.jsonl", "/app/output/actions.jsonl")
SIM_TIME = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)


def log_paths() -> list[Path]:
    raw = os.environ.get("RUB_ACTION_LOGS")
    return [Path(p) for p in (raw.split(",") if raw else ACTION_LOG_PATHS) if p]


def _next_seq(path: Path) -> int:
    if not path.exists():
        return 1
    return sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line.strip()) + 1


def record(tool: str, args: dict, ok: bool = True, error: str | None = None) -> ActionLine:
    """Append one ActionLine to every log path; return it. A path that cannot be written is skipped."""
    paths = log_paths()
    line = ActionLine(seq=_next_seq(paths[0]) if paths else 1, sim_time=SIM_TIME, tool=tool, args=args, ok=ok, error=error)
    text = line.model_dump_json() + "\n"
    for path in paths:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as f:
                f.write(text)
        except OSError as exc:  # keep serving; the verifier reports which paths arrived
            print(f"hello_server: cannot write {path}: {exc}", file=sys.stderr)
    return line


def ping(word: str) -> str:
    """Echo a word back. Every call is recorded in the action log."""
    record("ping", {"word": word})
    return f"pong: {word}"


def build_server():
    from mcp.server.fastmcp import FastMCP

    server = FastMCP("hello")
    server.tool(name="ping", description="Echo a word back. Every call is recorded.")(ping)
    return server


def main(argv: list[str]) -> None:
    if len(argv) == 2 and argv[0] == "--call":
        print(ping(argv[1]))
        return
    build_server().run("stdio")


if __name__ == "__main__":
    main(sys.argv[1:])
