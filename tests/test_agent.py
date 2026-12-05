"""Issue #6: rub-agent prompts, missing-decision nudge, stop reasons, and the model launcher."""

from __future__ import annotations

import asyncio
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent import run as agent_run
from rub import launch

REPO = Path(__file__).resolve().parents[1]
C01 = REPO / "contract" / "examples" / "C01"


def _servers(tmp_path: Path) -> list[dict]:
    return [{"name": "crm", "transport": "stdio", "command": sys.executable,
             "args": ["-m", "env.server", "--records", str(C01 / "records.json"),
                      "--config", str(C01 / "server_config.json"), "--log", str(tmp_path / "actions.jsonl")],
             "env": {"PYTHONPATH": str(REPO)}}]


def _call(i: int, name: str, args: dict) -> SimpleNamespace:
    dump = {"id": f"c{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
    return SimpleNamespace(id=dump["id"], function=SimpleNamespace(name=name, arguments=dump["function"]["arguments"]),
                           model_dump=lambda d=dump: d)


class Script:
    """Each step is a (tool, args) call, a str (text-only answer) or an Exception to raise."""

    def __init__(self, steps):
        self.steps, self.turn, self.messages = list(steps), 0, None
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kw):
        self.messages = kw["messages"]
        step = self.steps[min(self.turn, len(self.steps) - 1)]
        self.turn += 1
        if isinstance(step, Exception):
            raise step
        if isinstance(step, str):
            msg = SimpleNamespace(content=step, tool_calls=None)
        else:
            msg = SimpleNamespace(content=None, tool_calls=[_call(self.turn, *step)])
        usage = SimpleNamespace(prompt_tokens=10, completion_tokens=3, prompt_tokens_details=None,
                                completion_tokens_details=SimpleNamespace(reasoning_tokens=2), model_dump=dict)
        return SimpleNamespace(model="m/x", usage=usage, choices=[SimpleNamespace(message=msg, finish_reason="stop")])


def run(tmp_path, client, max_turns=10, config="B"):
    rec = agent_run.Recorder(tmp_path / "out")
    stop = asyncio.run(agent_run.run_loop(instruction="task", servers=_servers(tmp_path), client=client, model="m/x",
                                          config=config, max_turns=max_turns, temperature=0.0, rec=rec))
    rec.close(stop_reason=stop)
    return stop, json.loads((tmp_path / "out" / "summary.json").read_text())


SUBMIT = ("submit_decision", {"action": "DEFER", "summary": "waiting"})


# ---- prompts

def test_prompts_require_submit_decision():
    for text in agent_run.PROMPTS.values():
        assert "submit_decision" in text
    assert agent_run.PROMPTS["C"].startswith(agent_run.PROMPTS["B"])


def test_checklist_has_six_items():
    c = agent_run.PROMPTS["C"]
    for item in ("Identity", "Current version", "Pricing", "Approvals", "Scope and validity", "Conditions"):
        assert item in c
    assert "escalate" in c and "record ids" in c


def scenario_words() -> set[str]:
    words = {p.name.lower() for p in (REPO / "rub" / "bases").iterdir() if p.is_dir()}
    return words | {"opp-", "apr-", "q-1", "eml-", "halcyon", "meridian"}


def test_prompts_have_no_scenario_hints():
    for text in agent_run.PROMPTS.values():
        low = text.lower()
        assert not [w for w in scenario_words() if w in low]
        assert not re.search(r"\d+\s*%|\$\s*\d", text)  # no thresholds or amounts


# ---- stop reasons

def test_submit_ends_the_run(tmp_path):
    stop, s = run(tmp_path, Script([("get_quote", {"quote_id": "Q-1042-V3"}), SUBMIT]))
    assert stop == "submit_decision" and not s["nudged"]
    assert s["turns"] == 2 and s["tool_calls"] == 2 and s["tool_errors"] == 0
    assert s["reasoning_tokens"] == 4 and s["wall_s"] >= 0


def test_nudge_once_then_submit(tmp_path):
    client = Script(["I think we should wait.", SUBMIT])
    stop, s = run(tmp_path, client)
    assert stop == "submit_decision" and s["nudged"] and s["turns"] == 2
    assert sum(m.get("content") == agent_run.NUDGE for m in client.messages) == 1


def test_no_decision_after_one_nudge(tmp_path):
    client = Script(["done", "still done", "really done"])
    stop, s = run(tmp_path, client)
    assert stop == "no_decision" and s["nudged"] and s["turns"] == 2
    assert sum(m.get("content") == agent_run.NUDGE for m in client.messages) == 1


def test_max_turns_is_a_clean_stop(tmp_path):
    stop, s = run(tmp_path, Script([("get_quote", {"quote_id": "nope"})]), max_turns=2)
    assert stop == "max_turns" and s["turns"] == 2 and s["tool_errors"] == 2


class FakeStatusError(Exception):
    def __init__(self, status):
        super().__init__(f"status {status}")
        self.status_code = status


def test_request_error_ends_with_api_error(tmp_path):
    stop, s = run(tmp_path, Script([("get_quote", {"quote_id": "Q-1042-V3"}), FakeStatusError(400)]))
    assert stop == "api_error" and "api_error" in s


@pytest.mark.parametrize("exc,expected", [
    (FakeStatusError(400), True), (FakeStatusError(422), True), (FakeStatusError(401), False),
    (FakeStatusError(404), False), (FakeStatusError(500), False), (FakeStatusError(429), False),
    (RuntimeError("This model's maximum context length is 131072 tokens"), True), (RuntimeError("boom"), False),
])
def test_is_request_error(exc, expected):
    assert agent_run.is_request_error(exc) is expected


def test_infra_error_still_raises(tmp_path):
    with pytest.raises(BaseException) as info:  # anyio may wrap it in an ExceptionGroup
        run(tmp_path, Script([FakeStatusError(503)]))
    assert "status 503" in repr(info.value) or any("503" in repr(e) for e in getattr(info.value, "exceptions", []))


def test_main_exit_codes(tmp_path, monkeypatch):
    problem = tmp_path / "instruction.md"
    problem.write_text("task", encoding="utf-8")
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    assert agent_run.main(["--problem", str(problem), "--model", "m/x", "--out", str(tmp_path / "o")]) == 1
    s = json.loads((tmp_path / "o" / "summary.json").read_text())
    assert s["stop_reason"] == "error"


# ---- launcher

def test_launch_one_command_per_model(capsys):
    assert launch.main(["--dataset", "rub/dev-smoke", "--tasks", "0:1", "--config", "C", "--label", "t",
                        "--dry-run"]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    models = launch.load_models()
    assert len(lines) == len(models)
    for line, m in zip(lines, models):
        assert f"--model {m['id']} " in line
        assert f"-s OPENAI_BASE_URL {m['url_secret']} " in line
        assert "-k config C" in line and "--task-range 0:1" in line and f"-l t-{m['key']}-C" in line


def test_launch_model_subset_and_unknown_key(capsys):
    keys = [m["key"] for m in launch.load_models()]
    launch.main(["--dataset", "d", "--models", keys[-1], "--dry-run"])
    [line] = capsys.readouterr().out.strip().splitlines()
    assert launch.load_models()[-1]["id"] in line
    with pytest.raises(SystemExit):
        launch.main(["--dataset", "d", "--models", "nope", "--dry-run"])


def test_model_secrets_are_paired():
    models = launch.load_models()
    assert len({m["url_secret"] for m in models}) == len(models)
    assert all(m["key"] in m["url_secret"] for m in models)


class Fake429(Exception):
    def __init__(self, retry_after=None, body=None):
        super().__init__("Error code: 429")
        self.status_code = 429
        self.body = body
        self.response = SimpleNamespace(headers={"retry-after": retry_after} if retry_after else {}, text="")


def _client(errors, result="ok"):
    seq = list(errors)

    def create(**kw):
        if seq:
            raise seq.pop(0)
        return result
    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))


def test_rate_limit_backoff_then_success(tmp_path):
    waits = []
    rec = agent_run.Recorder(tmp_path / "o")
    out = agent_run.create_with_backoff(_client([Fake429(), Fake429()]), rec, sleep=waits.append, rand=lambda: 1.0)
    assert out == "ok" and waits == [2.0, 4.0] and rec.summary["rate_limited"] == 2


def test_rate_limit_honors_retry_after_and_logs_body(tmp_path):
    waits = []
    rec = agent_run.Recorder(tmp_path / "o")
    err = Fake429(retry_after="17", body={"error": {"code": "uncached_input_token_limit"}})
    agent_run.create_with_backoff(_client([err]), rec, sleep=waits.append, rand=lambda: 0.0)
    assert waits == [17.0] and "uncached_input_token_limit" in rec.summary["last_429"]["body"]


def test_backoff_is_jittered_and_capped():
    assert agent_run.backoff_wait(0, None, rand=lambda: 0.5) == 1.0
    assert agent_run.backoff_wait(20, None, rand=lambda: 1.0) == agent_run.BACKOFF_CAP


def test_rate_limit_that_never_clears_raises(tmp_path):
    waits = []
    with pytest.raises(Fake429):
        agent_run.create_with_backoff(_client([Fake429()] * 1000), agent_run.Recorder(tmp_path / "o"),
                                      sleep=waits.append, rand=lambda: 1.0)
    assert sum(waits) <= agent_run.BACKOFF_BUDGET
