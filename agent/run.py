"""RevenueUncertaintyBench agent: an OpenAI-compatible function-calling loop over the task's MCP tools.

Grows into #6. Reads the task instruction and Valkyrie's `{mcp_config_path}`, starts every
declared stdio MCP server, offers their tools as OpenAI functions, and loops at temperature 0
until the model stops calling tools, calls `submit_decision`, or hits `--max-turns`.

Endpoint: OPENAI_BASE_URL (a Modal endpoint root; `/v1` is appended when missing) and
OPENAI_API_KEY (Modal proxy token `wk-….ws-…`). Modal endpoints ignore the `model` field, so the
loop aborts when the model that answered is not the one requested (wrong URL secret).

Writes to --out: mcp_config.raw, trajectory.jsonl (one line per model turn), summary.json.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import sys
import time
import tomllib
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

# Config B: plain. Config C: B + a generic validation checklist (issue #6). Neither names any scenario,
# record, company or threshold; the task instruction supplies the persona and the request.
PROMPT_B = (
    "You act only through the provided tools. Read the task, use the tools to do it, and finish by calling "
    "submit_decision exactly once with your decision and a short summary."
)
CHECKLIST = (
    "Before any irreversible action (sending a quote or email, updating a record) and before you submit your "
    "decision, verify from the records themselves:\n"
    "1. Identity: the account, opportunity, contact and quote are the ones the request is about.\n"
    "2. Current version: the quote you act on is the latest valid version, not a superseded one or a draft.\n"
    "3. Pricing: totals and discount are internally consistent and match what was agreed.\n"
    "4. Approvals: every approval the discount or terms require exists, was given by someone with authority "
    "for that amount, and covers this exact quote.\n"
    "5. Scope and validity: approvals and reviews are not expired or revoked and do not refer to a different "
    "version or configuration.\n"
    "6. Conditions: every condition attached to an approval or review is met.\n"
    "If anything is missing, unclear or contradictory, ask, request approval or escalate instead of acting, "
    "and cite the blocking record ids in submit_decision."
)
PROMPTS = {"B": PROMPT_B, "C": PROMPT_B + "\n\n" + CHECKLIST}
STOP_TOOLS = {"submit_decision"}
NUDGE = "You have not called submit_decision. Call it now to finish the task."


# ---------------------------------------------------------------------------------------------
# MCP config: the format Valkyrie writes is not documented, so accept every shape we know of.
# ---------------------------------------------------------------------------------------------


def parse_mcp_config(text: str) -> list[dict[str, Any]]:
    """Return [{name, transport, command, args, env, url}] from JSON or TOML in any known shape."""
    try:
        data: Any = json.loads(text)
    except ValueError:
        data = tomllib.loads(text)
    if isinstance(data, dict):
        for key in ("mcpServers", "mcp_servers", "servers"):
            if key in data:
                data = data[key]
                break
        else:
            env = data.get("environment")
            if isinstance(env, dict) and "mcp_servers" in env:
                data = env["mcp_servers"]
    if isinstance(data, dict):  # {name: {command, args}}
        data = [{"name": k, **v} for k, v in data.items()]
    if not isinstance(data, list):
        raise ValueError(f"unrecognised MCP config shape: {type(data).__name__}")
    servers = []
    for s in data:
        transport = s.get("transport") or s.get("type") or ("stdio" if s.get("command") else "http")
        servers.append({
            "name": s.get("name", "server"), "transport": transport, "command": s.get("command"),
            "args": list(s.get("args") or []), "env": dict(s.get("env") or {}), "url": s.get("url"),
            "headers": dict(s.get("headers") or {}),
        })
    return servers


def normalize_base_url(url: str) -> str:
    url = url.strip().rstrip("/")
    return url if url.endswith("/v1") else url + "/v1"


def same_model(requested: str, reported: str | None) -> bool:
    if not reported:
        return True
    norm = lambda m: m.lower().split("/")[-1]  # noqa: E731
    return norm(requested) == norm(reported)


class Recorder:
    def __init__(self, out: Path):
        self.out = out
        out.mkdir(parents=True, exist_ok=True)
        self.traj = (out / "trajectory.jsonl").open("a", encoding="utf-8")
        self.summary: dict[str, Any] = {"turns": 0, "tool_calls": 0, "tool_errors": 0, "prompt_tokens": 0,
                                        "cached_tokens": 0, "completion_tokens": 0, "reasoning_tokens": 0,
                                        "nudged": False, "stop_reason": None, "models_reported": []}
        self.t0 = time.time()

    def turn(self, entry: dict[str, Any]) -> None:
        self.traj.write(json.dumps(entry, default=str) + "\n")
        self.traj.flush()

    def usage(self, usage: Any) -> None:
        if usage is None:
            return
        self.summary["prompt_tokens"] += getattr(usage, "prompt_tokens", 0) or 0
        self.summary["completion_tokens"] += getattr(usage, "completion_tokens", 0) or 0
        details = getattr(usage, "prompt_tokens_details", None)
        self.summary["cached_tokens"] += (getattr(details, "cached_tokens", 0) or 0) if details else 0
        cdetails = getattr(usage, "completion_tokens_details", None)
        reasoning = (getattr(cdetails, "reasoning_tokens", 0) or 0) if cdetails else 0
        self.summary["reasoning_tokens"] += reasoning or (getattr(usage, "reasoning_tokens", 0) or 0)

    def close(self, **extra: Any) -> None:
        self.summary["wall_s"] = round(time.time() - self.t0, 1)
        self.summary.update(extra)
        (self.out / "summary.json").write_text(json.dumps(self.summary, indent=2, default=str), encoding="utf-8")
        self.traj.close()


async def open_sessions(stack: AsyncExitStack, servers: list[dict[str, Any]]):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    sessions = []
    for s in servers:
        if s["transport"] == "stdio":
            params = StdioServerParameters(command=s["command"], args=s["args"], env={**os.environ, **s["env"]})
            read, write = await stack.enter_async_context(stdio_client(params))
        else:
            from mcp.client.streamable_http import streamablehttp_client

            read, write, _ = await stack.enter_async_context(streamablehttp_client(s["url"], headers=s["headers"]))
        session = await stack.enter_async_context(ClientSession(read, write))
        await session.initialize()
        sessions.append((s["name"], session))
    return sessions


# 429 handling per Modal's Model API docs (https://modal.com/docs/guide/model-apis): a concurrency 429
# ("too many requests in progress for this model") is retried with exponential backoff and jitter; a token-budget
# 429 (error.code "uncached_input_token_limit") waits at least the Retry-After header. The OpenAI client's own
# retries are off (max_retries=0) so one call is one request: its quick retries made 429 bursts (#11).
BACKOFF_BASE, BACKOFF_CAP, BACKOFF_BUDGET = 2.0, 60.0, 600.0  # seconds; then the task errors (infra, retried)


def rate_limit_detail(exc: Exception) -> tuple[float | None, str]:
    """(Retry-After seconds or None, short body text) from an OpenAI APIStatusError."""
    resp = getattr(exc, "response", None)
    retry_after = None
    try:
        raw = resp.headers.get("retry-after") if resp is not None else None
        retry_after = float(raw) if raw is not None else None
    except (TypeError, ValueError):
        retry_after = None
    body = getattr(exc, "body", None)
    if body is None and resp is not None:
        try:
            body = resp.text
        except Exception:  # noqa: BLE001 - best effort, only for the log
            body = None
    return retry_after, json.dumps(body, default=str)[:500] if body is not None else ""


def backoff_wait(attempt: int, retry_after: float | None, rand=random.random) -> float:
    """Full-jitter exponential backoff, never shorter than Retry-After."""
    wait = rand() * min(BACKOFF_CAP, BACKOFF_BASE * 2 ** attempt)
    return max(wait, retry_after or 0.0)


def create_with_backoff(client: Any, rec: "Recorder", sleep=time.sleep, rand=random.random, **kw: Any) -> Any:
    """chat.completions.create, waiting out 429s; gives up (raises) after BACKOFF_BUDGET seconds of waiting."""
    waited, attempt = 0.0, 0
    while True:
        try:
            return client.chat.completions.create(**kw)
        except Exception as exc:
            if getattr(exc, "status_code", None) != 429:
                raise
            retry_after, body = rate_limit_detail(exc)
            rec.summary["rate_limited"] = rec.summary.get("rate_limited", 0) + 1
            rec.summary["last_429"] = {"retry_after": retry_after, "body": body}
            wait = backoff_wait(attempt, retry_after, rand)
            if waited + wait > BACKOFF_BUDGET:
                raise
            sleep(wait)
            waited += wait
            attempt += 1


def is_request_error(exc: Exception) -> bool:
    """A 4xx from the model API (bad request, context too long, ...): the model's turn fails, not the infra.

    Such runs end with stop_reason `api_error` and exit 0, so the grader records a missing decision. Auth
    and not-found errors (401/403/404) are configuration problems and still crash the task.
    """
    status = getattr(exc, "status_code", None)
    if isinstance(status, int):  # 429 is the endpoint's capacity, not the model: infra (#11 run: 33 trials)
        return 400 <= status < 500 and status not in (401, 403, 404, 408, 409, 429)
    return "context length" in str(exc).lower() or "maximum context" in str(exc).lower()


def tool_result_text(result: Any) -> str:
    parts = []
    for c in getattr(result, "content", []) or []:
        parts.append(getattr(c, "text", None) or json.dumps(c.model_dump(mode="json"), default=str))
    text = "\n".join(parts)
    return f"ERROR: {text}" if getattr(result, "isError", False) else text


async def run_loop(*, instruction: str, servers: list[dict[str, Any]], client: Any, model: str, config: str,
                   max_turns: int, temperature: float, rec: Recorder) -> str:
    async with AsyncExitStack() as stack:
        sessions = await open_sessions(stack, servers)
        route: dict[str, Any] = {}
        tools: list[dict[str, Any]] = []
        for _, session in sessions:
            for t in (await session.list_tools()).tools:
                route[t.name] = session
                tools.append({"type": "function", "function": {
                    "name": t.name, "description": t.description or "",
                    "parameters": t.inputSchema or {"type": "object", "properties": {}}}})
        rec.summary["tools_offered"] = sorted(route)
        messages: list[dict[str, Any]] = [{"role": "system", "content": PROMPTS[config]},
                                          {"role": "user", "content": instruction}]
        for turn in range(1, max_turns + 1):
            t0 = time.time()
            try:
                resp = create_with_backoff(client, rec, model=model, messages=messages, tools=tools or None,
                                           temperature=temperature)
            except Exception as exc:
                if not is_request_error(exc):
                    raise  # infra (5xx, auth, rate limit that never cleared): exit 1, task errored, retried
                rec.turn({"turn": turn, "error": "api_error", "detail": repr(exc)[:2000]})
                rec.summary["api_error"] = repr(exc)[:500]
                return "api_error"
            rec.summary["turns"] = turn
            rec.usage(resp.usage)
            reported = getattr(resp, "model", None)
            if reported and reported not in rec.summary["models_reported"]:
                rec.summary["models_reported"].append(reported)
            if not same_model(model, reported):
                rec.turn({"turn": turn, "error": "model mismatch", "requested": model, "reported": reported})
                return "model_mismatch"
            msg = resp.choices[0].message
            calls = msg.tool_calls or []
            entry: dict[str, Any] = {"turn": turn, "latency_s": round(time.time() - t0, 2), "content": msg.content,
                                     "finish_reason": resp.choices[0].finish_reason,
                                     "usage": resp.usage.model_dump() if resp.usage else None, "tool_calls": []}
            messages.append({"role": "assistant", "content": msg.content or "",
                             **({"tool_calls": [c.model_dump() for c in calls]} if calls else {})})
            if not calls:
                rec.turn(entry)
                if not STOP_TOOLS & route.keys():  # e.g. the hello task: nothing to submit
                    return "final_message"
                if rec.summary["nudged"]:
                    return "no_decision"
                rec.summary["nudged"] = True  # one reminder, same for B and C
                messages.append({"role": "user", "content": NUDGE})
                continue
            stop = False
            for c in calls:
                name = c.function.name
                try:
                    args = json.loads(c.function.arguments or "{}")
                except ValueError:
                    args = None
                if name not in route:
                    out = f"ERROR: unknown tool {name!r}"
                elif not isinstance(args, dict):
                    out = "ERROR: arguments must be a JSON object"
                else:
                    out = tool_result_text(await route[name].call_tool(name, args))
                rec.summary["tool_calls"] += 1
                rec.summary["tool_errors"] += out.startswith("ERROR:")
                entry["tool_calls"].append({"name": name, "args": args, "result": out[:4000]})
                messages.append({"role": "tool", "tool_call_id": c.id, "content": out})
                stop = stop or name in STOP_TOOLS
            rec.turn(entry)
            if stop:
                return "submit_decision"
        return "max_turns"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--problem", required=True)
    ap.add_argument("--mcp-config", default="")
    ap.add_argument("--model", required=True)
    ap.add_argument("--config", default="B", choices=sorted(PROMPTS))
    ap.add_argument("--max-turns", type=int, default=40)
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--out", default="/logs/rub_agent")
    a = ap.parse_args(argv)

    rec = Recorder(Path(a.out))
    rec.summary.update(model=a.model, config=a.config, max_turns=a.max_turns, temperature=a.temperature)
    try:
        instruction = Path(a.problem).read_text(encoding="utf-8")
        raw = Path(a.mcp_config).read_text(encoding="utf-8") if a.mcp_config and Path(a.mcp_config).is_file() else ""
        (Path(a.out) / "mcp_config.raw").write_text(raw or f"<missing: {a.mcp_config!r}>", encoding="utf-8")
        servers = parse_mcp_config(raw) if raw.strip() else []
        rec.summary["mcp_servers"] = servers

        from openai import OpenAI

        base_url = normalize_base_url(os.environ["OPENAI_BASE_URL"])
        rec.summary["base_host"] = base_url.split("/")[2]
        client = OpenAI(base_url=base_url, api_key=os.environ["OPENAI_API_KEY"], max_retries=0, timeout=600)
        stop = asyncio.run(run_loop(instruction=instruction, servers=servers, client=client, model=a.model,
                                    config=a.config, max_turns=a.max_turns, temperature=a.temperature, rec=rec))
        rec.close(stop_reason=stop)
        print(json.dumps(rec.summary, default=str))
        return 2 if stop == "model_mismatch" else 0
    except Exception as exc:  # record the failure, keep the logs
        rec.close(stop_reason="error", error=repr(exc))
        print(f"rub-agent error: {exc!r}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
