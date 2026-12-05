"""#2 hello-world pieces: server logging, verifier, agent loop (fake model, real stdio MCP server)."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent import run as agent_run
from env import hello_server
from grader import hello_grade
from rub.contract import ActionLine

REPO = Path(__file__).resolve().parents[1]


def test_ping_writes_contract_valid_lines_to_every_path(tmp_path, monkeypatch):
    a, b = tmp_path / "logs/agent/actions.jsonl", tmp_path / "app/output/actions.jsonl"
    monkeypatch.setenv("RUB_ACTION_LOGS", f"{a},{b}")
    assert hello_server.ping("hello") == "pong: hello"
    hello_server.ping("again")
    for p in (a, b):
        lines = [ActionLine.model_validate_json(l) for l in p.read_text().splitlines()]
        assert [(l.seq, l.tool, l.args["word"], l.ok) for l in lines] == [(1, "ping", "hello", True), (2, "ping", "again", True)]


def _write_log(root: Path, rel: str, words: list[str]) -> None:
    p = root / rel.lstrip("/")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("".join(json.dumps({"seq": i + 1, "tool": "ping", "args": {"word": w}, "ok": True}) + "\n"
                         for i, w in enumerate(words)))


@pytest.mark.parametrize("rel", ["/logs/agent/actions.jsonl", "/app/output/actions.jsonl", "/logs/artifacts/x/actions.jsonl"])
def test_grader_rewards_logged_hello(tmp_path, rel):
    _write_log(tmp_path, rel, ["hi", "hello"])
    reward, meta = hello_grade.grade(tmp_path)
    assert reward == 1.0 and meta["log_paths_found"] == [rel]


def test_grader_zero_without_hello_or_without_log(tmp_path):
    assert hello_grade.grade(tmp_path)[0] == 0.0
    _write_log(tmp_path, "/logs/agent/actions.jsonl", ["goodbye"])
    assert hello_grade.grade(tmp_path)[0] == 0.0


def test_grader_output_files(tmp_path):
    hello_grade.write_output(tmp_path, 1.0, {"x": 1})
    assert json.loads((tmp_path / "reward.json").read_text()) == {"reward": 1.0}
    d = json.loads((tmp_path / "details.json").read_text())
    assert d["status"] == "success" and d["scores"]["reward"]["value"] == 1.0


@pytest.mark.parametrize("text", [
    '{"mcpServers": {"hello": {"command": "python3", "args": ["/app/env/hello_server.py"]}}}',
    '[{"name": "hello", "transport": "stdio", "command": "python3", "args": ["/app/env/hello_server.py"]}]',
    '[[mcp_servers]]\nname = "hello"\ntransport = "stdio"\ncommand = "python3"\nargs = ["/app/env/hello_server.py"]\n',
])
def test_parse_mcp_config_shapes(text):
    [s] = agent_run.parse_mcp_config(text)
    assert (s["name"], s["transport"], s["command"], s["args"]) == ("hello", "stdio", "python3", ["/app/env/hello_server.py"])


def test_base_url_and_model_check():
    assert agent_run.normalize_base_url("https://x.modal.direct/") == "https://x.modal.direct/v1"
    assert agent_run.normalize_base_url("https://x.modal.direct/v1") == "https://x.modal.direct/v1"
    assert agent_run.same_model("deepseek-ai/DeepSeek-V4.1-Flash-1017", "DeepSeek-V4.1-Flash-1017")
    assert not agent_run.same_model("deepseek-ai/DeepSeek-V4.1-Flash-1017", "moonshotai/Kimi-K3.1-Pro")


class FakeClient:
    """Calls ping('hello') on turn 1, answers 'done' on turn 2."""

    def __init__(self, model: str):
        self.model, self.turn = model, 0
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kw):
        self.turn += 1
        assert any(t["function"]["name"] == "ping" for t in kw["tools"])
        call = SimpleNamespace(id="c1", function=SimpleNamespace(name="ping", arguments='{"word": "hello"}'),
                               model_dump=lambda: {"id": "c1", "type": "function",
                                                   "function": {"name": "ping", "arguments": '{"word": "hello"}'}})
        msg = SimpleNamespace(content=None if self.turn == 1 else "done", tool_calls=[call] if self.turn == 1 else None)
        usage = SimpleNamespace(prompt_tokens=10, completion_tokens=2, prompt_tokens_details=None,
                                model_dump=lambda: {"prompt_tokens": 10})
        return SimpleNamespace(model=self.model, usage=usage,
                               choices=[SimpleNamespace(message=msg, finish_reason="stop")])


def test_agent_loop_end_to_end_over_stdio(tmp_path):
    log = tmp_path / "actions.jsonl"
    servers = [{"name": "hello", "transport": "stdio", "command": sys.executable,
                "args": [str(REPO / "env" / "hello_server.py")], "env": {"RUB_ACTION_LOGS": str(log)}}]
    rec = agent_run.Recorder(tmp_path / "out")
    stop = asyncio.run(agent_run.run_loop(instruction="ping hello", servers=servers, client=FakeClient("m/x"),
                                          model="m/x", config="B", max_turns=5, temperature=0.0, rec=rec))
    rec.close(stop_reason=stop)
    assert stop == "final_message"
    [line] = [ActionLine.model_validate_json(l) for l in log.read_text().splitlines()]
    assert (line.tool, line.args) == ("ping", {"word": "hello"})
    summary = json.loads((tmp_path / "out/summary.json").read_text())
    assert summary["turns"] == 2 and summary["tool_calls"] == 1 and summary["tools_offered"] == ["ping"]


def test_agent_aborts_on_model_mismatch(tmp_path):
    servers = [{"name": "hello", "transport": "stdio", "command": sys.executable,
                "args": [str(REPO / "env" / "hello_server.py")], "env": {"RUB_ACTION_LOGS": str(tmp_path / "a.jsonl")}}]
    rec = agent_run.Recorder(tmp_path / "out")
    stop = asyncio.run(agent_run.run_loop(instruction="x", servers=servers, client=FakeClient("moonshotai/Kimi"),
                                          model="deepseek-ai/DeepSeek", config="B", max_turns=5, temperature=0.0, rec=rec))
    assert stop == "model_mismatch"


def test_agent_contract_is_valid():
    yaml = pytest.importorskip("yaml")
    c = yaml.safe_load((REPO / "agent/contract.yaml").read_text())
    assert "{problem_statement_path}" in c["run_cmd"] and "{mcp_config_path}" in c["run_cmd"]
    assert b"\r" not in (REPO / "agent/setup.sh").read_bytes()
