"""RevenueUncertaintyBench MCP tool server (#4): stdio, stateful, one ActionLine per call.

Started by the agent inside the task sandbox, as `rub/build.py` declares:

    python -m env.server --records /app/env/records.json --config /app/env/server_config.json \
        --log /logs/agent/actions.jsonl

Advertises exactly `rub.contract.TOOLS` (names, descriptions, input schemas). The logic lives in
`env/core.py`; this file only speaks MCP. `RUB_ACTION_LOGS` (comma-separated) overrides `--log`.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # also runnable as a script

from rub.contract import TOOLS  # noqa: E402

from env.core import Env, result_text  # noqa: E402


def build_server(env: Env):
    import mcp.types as types
    from mcp.server.lowlevel import Server

    server = Server("rub-crm")
    tools = [types.Tool(name=t.name, description=t.description, inputSchema=t.input_schema) for t in TOOLS]

    @server.list_tools()
    async def list_tools() -> list[types.Tool]:
        return tools

    @server.call_tool(validate_input=False)  # invalid calls must reach Env so they are logged
    async def call_tool(name: str, arguments: dict | None) -> types.CallToolResult:
        payload, line = env.call(name, arguments or {})
        return types.CallToolResult(content=[types.TextContent(type="text", text=result_text(payload))],
                                    isError=not line.ok)

    return server


async def serve(env: Env) -> None:
    from mcp.server.stdio import stdio_server

    server = build_server(env)
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--records", default="/app/env/records.json")
    ap.add_argument("--config", default="/app/env/server_config.json")
    ap.add_argument("--log", default="/logs/agent/actions.jsonl")
    a = ap.parse_args(argv)
    raw = os.environ.get("RUB_ACTION_LOGS")
    logs = [Path(p) for p in raw.split(",") if p] if raw else [Path(a.log)]
    asyncio.run(serve(Env.from_files(Path(a.records), Path(a.config), logs)))


if __name__ == "__main__":
    main()
