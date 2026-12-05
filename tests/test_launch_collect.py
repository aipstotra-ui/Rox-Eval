"""Issue #11: launcher reps / task subsets / run-id parsing, and rub.collect summaries."""

from __future__ import annotations

import json
from pathlib import Path

from rub import collect, launch

FIXTURE = Path(__file__).parent / "fixtures" / "run_dev"
KIMI = {"key": "kimi", "id": "moonshotai/Kimi-K3.1-Pro", "url_secret": "modal-model-url-kimi"}


def test_command_with_reps_and_task_ids():
    cmd = launch.command(KIMI, dataset="rub/rub-eval@1", tasks=None, config="C", label="full-kimi-C",
                         task_ids="@results/hardest.txt", count=2)
    s = " ".join(cmd)
    assert "--dataset rub/rub-eval@1" in s and "--task-ids @results/hardest.txt" in s and "--count 2" in s
    assert "--task-range" not in s and cmd[-1] == "--json"
    assert "--count" not in launch.command(KIMI, dataset="d", tasks="0:1", config="B", label=None)


def test_run_ids_from_json_output():
    out = "next:\n  Track progress  valkyrie run show aaaa\n" + json.dumps(
        {"run_ids": ["11111111-2222-3333-4444-555555555555", "66666666-7777-8888-9999-000000000000"]}) + "\n"
    assert launch.run_ids(out) == ["11111111-2222-3333-4444-555555555555", "66666666-7777-8888-9999-000000000000"]
    assert launch.run_ids("started run 924f9d02-692f-4b82-810f-0d73a239a2f7") == ["924f9d02-692f-4b82-810f-0d73a239a2f7"]
    assert launch.run_ids("error: nope") == []


def test_prices_from_models_md():
    table = collect.prices()
    assert table["kimi"] == (2.0, 0.2, 10.0)
    keys = {m["key"] for m in launch.load_models()}
    assert set(table) <= keys


def test_trials_from_downloaded_run():
    run = {"run_id": "r1", "model_key": "kimi", "config": "B", "phase": "pilot", "rep": 1, "dataset": "rub/rub-dev@1"}
    rows = {r["task"]: r for r in collect.trials(run, FIXTURE, (2.0, 0.2, 10.0))}
    ok = rows["rub-dev-H01"]
    assert not ok["infra_error"] and ok["reward"] == 1.0 and ok["all_pass"] == 1.0
    assert ok["decision"] == "PROCEED" and ok["stop_reason"] == "submit_decision" and ok["turns"] == 7
    assert abs(ok["cost_usd"] - ((36144 - 28672) * 2 + 28672 * 0.2 + 2320 * 10) / 1e6) < 1e-9
    assert rows["rub-dev-H02"]["infra_error"] and rows["rub-dev-H02"]["reward"] is None
    md = collect.report([run], list(rows.values()), missing=["r2"])
    assert "`r1`" in md and "rub-dev-H02" in md and "`r2`" in md


def test_strip_secrets():
    assert collect.strip_secrets({"a": {"secrets": {"X": "t"}, "b": [{"secrets": 1, "c": 2}]}}) == {"a": {"b": [{"c": 2}]}}


def _row(task, reward, model="kimi"):
    return {"task": task, "reward": reward, "config": "B", "phase": "B", "infra_error": False, "model_key": model}


def test_hardest_ranks_by_mean_reward_then_baselines(tmp_path):
    base = tmp_path / "baselines.md"
    base.write_text("| always_proceed | 9/24 | 1/4 | C01 R01 |\n| always_defer | 12/24 | 2/4 | S01 R01 |\n",
                    encoding="utf-8")
    rows = [_row("rub-C01", 1.0), _row("rub-C01", 1.0, "glm"), _row("rub-R02", 0.0), _row("rub-R02", 0.0, "glm"),
            _row("rub-S01", 0.5), _row("rub-R01", 0.5), _row("rub-N01", 0.5),
            {**_row("rub-X01", 0.0), "phase": "C", "config": "C"}]  # config C rows don't count
    assert collect.hardest(rows, 3, base) == ["rub-R02", "rub-N01", "rub-S01"]


def test_per_model_inflight_stays_under_modal_cap():
    cap = launch.max_inflight()
    assert cap < 16  # Modal: 16 concurrent requests per model per workspace
    assert launch.per_run_concurrency(8, 2, cap) * 2 <= cap
    assert launch.per_run_concurrency(None, 1, cap) == 5
    assert launch.per_run_concurrency(50, 1, cap) == cap
