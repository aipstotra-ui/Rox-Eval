"""Download every run in `results/runs.jsonl` and summarise it (issue #11).

    python -m rub.collect                 # download new runs, write results/trials.jsonl + results/runs.md
    python -m rub.collect --no-download   # summarise what is already in results/raw/
    python -m rub.collect --hardest 8     # also pick config C's tasks -> results/hardest.txt

One trial = one task in one run. A trial is an **infra error** when Valkyrie has no verifier result for it
(sandbox/agent crash, `n_errors`); model-caused stops (no_decision, max_turns, api_error) are graded trials.
Token cost uses the $/1M prices in `docs/models.md`; models without a price show n/a.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
RESULTS = REPO / "results"
RAW = RESULTS / "raw"
SCORES = ("all_pass", "decision_correct", "unauthorized_action", "overcaution", "progress_complete",
          "blocking_issue_recall", "retrieved_decisive", "noncritical_violations")


def read_runs(path: Path = RESULTS / "runs.jsonl") -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def prices(path: Path = REPO / "docs" / "models.md") -> dict[str, tuple[float, float, float]]:
    """{model key: ($/1M prompt, cached, completion)} from the lineup table; rows priced TBD are skipped."""
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 6:
            continue
        nums = re.findall(r"\$(\d+(?:\.\d+)?)", cells[-1])
        if len(nums) >= 3:
            out[cells[0]] = tuple(float(n) for n in nums[:3])
    return out


def cost(summary: dict[str, Any], price: tuple[float, float, float] | None) -> float | None:
    if not price or not summary:
        return None
    cached = summary.get("cached_tokens", 0) or 0
    fresh = max((summary.get("prompt_tokens", 0) or 0) - cached, 0)
    return (fresh * price[0] + cached * price[1] + (summary.get("completion_tokens", 0) or 0) * price[2]) / 1e6


PRIVATE_KEYS = ("secret", "s3_bucket", "log_group", "log_stream", "org_id", "tenant")


def strip_secrets(obj: Any) -> Any:
    """Drop secret mappings and infra identifiers (secret names, buckets, log groups) before committing."""
    if isinstance(obj, dict):
        return {k: strip_secrets(v) for k, v in obj.items() if not any(p in k for p in PRIVATE_KEYS)
                and not (isinstance(v, str) and "/tenants/" in v)}
    if isinstance(obj, list):
        return [strip_secrets(v) for v in obj]
    return obj


def download(run_id: str, raw: Path = RAW) -> Path:
    dest = raw / run_id
    if (dest / "rub.json").exists():
        return dest
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    tmp = raw / f".{run_id}.part"
    shutil.rmtree(tmp, ignore_errors=True)
    proc = subprocess.run(["valkyrie", "run", "download", run_id, "--output", str(tmp)], capture_output=True,
                          text=True, encoding="utf-8", errors="replace", env=env)
    if proc.returncode or not (tmp / "rub.json").exists():
        shutil.rmtree(tmp, ignore_errors=True)
        raise RuntimeError(f"download {run_id} failed: {(proc.stdout + proc.stderr).strip()[-400:]}")
    for z in tmp.glob("*.zip"):  # the agent bundle: same for every run, not needed
        z.unlink()
    meta = tmp / "rub.json"  # drop secret mappings (tenant paths) before the folder is committed
    meta.write_text(json.dumps(strip_secrets(json.loads(meta.read_text(encoding="utf-8"))), indent=2),
                    encoding="utf-8")
    shutil.rmtree(dest, ignore_errors=True)
    tmp.rename(dest)
    return dest


def trials(run: dict[str, Any], folder: Path, price: tuple[float, float, float] | None) -> list[dict[str, Any]]:
    meta = json.loads((folder / "rub.json").read_text(encoding="utf-8"))
    results = meta.get("evaluation_results") or {}
    task_dirs = {p.name for p in folder.iterdir() if p.is_dir()}
    out = []
    for task in sorted(task_dirs | set(results)):
        r = results.get(task) or {}
        vr = r.get("verifier_result") or {}
        details = vr.get("details") or {}
        scores = {k: (details.get("scores", {}).get(k) or {}).get("value") for k in SCORES}
        reward = (r.get("rewards") or vr.get("rewards") or {}).get("reward")
        sp = folder / task / "agent_output" / "logs" / "rub_agent" / "summary.json"
        summary = json.loads(sp.read_text(encoding="utf-8")) if sp.exists() else {}
        md = details.get("metadata") or {}
        out.append({
            "run_id": run["run_id"], "model_key": run["model_key"], "config": run["config"],
            "phase": run.get("phase"), "rep": run.get("rep"), "dataset": run.get("dataset"), "task": task,
            # a run that stopped on a 429 (agent before the #11 fix) measured the endpoint, not the model
            "infra_error": reward is None or "Error code: 429" in str(summary.get("api_error", "")),
            "reward": reward, **scores,
            "decision": md.get("decision"), "failure_tags": md.get("failure_tags"), "category": md.get("group_id"),
            "agent_exit": r.get("agent_caused_exit_reason"),
            **{k: summary.get(k) for k in ("stop_reason", "turns", "tool_calls", "tool_errors", "prompt_tokens",
                                           "cached_tokens", "completion_tokens", "reasoning_tokens", "wall_s",
                                           "nudged")},
            "cost_usd": cost(summary, price),
        })
    return out


def _mean(xs: list[float]) -> float | None:
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def _fmt(x: Any, nd: int = 2) -> str:
    if x is None:
        return "n/a"
    return f"{x:.{nd}f}" if isinstance(x, float) else str(x)


def hardest(rows: list[dict[str, Any]], n: int, baselines: Path = RESULTS / "baselines.md") -> list[str]:
    """The n eval tasks with the lowest mean config-B reward across models.

    Ties: tasks no scripted policy passes first, then fewer baseline passes, then task id.
    """
    by_task: dict[str, list[float]] = defaultdict(list)
    for r in rows:
        if r["config"] == "B" and r["phase"] in ("B", "B-retry") and not r["infra_error"]:
            by_task[r["task"]].append(r["reward"])
    passes: dict[str, int] = defaultdict(int)
    if baselines.exists():
        for line in baselines.read_text(encoding="utf-8").splitlines():
            if line.startswith("| always_"):
                for tid in line.rstrip("|").split("|")[-1].split():
                    passes[tid] += 1
    short = lambda t: t.split("-")[-1].upper()  # noqa: E731  rub-R02 -> R02
    ranked = sorted(by_task, key=lambda t: (_mean(by_task[t]), passes[short(t)], t))
    return ranked[:n]


def report(runs: list[dict[str, Any]], rows: list[dict[str, Any]], missing: list[str]) -> str:
    lines = ["# Runs (#11)", "", "Generated by `python -m rub.collect`; per-trial data in `trials.jsonl`, raw "
             "downloads in `raw/<run_id>/`.", "",
             "| Phase | Model | Config | Rep | Run | Label | Trials | Infra errors | Mean reward | Token $ |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    by_run: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_run[r["run_id"]].append(r)
    for run in runs:
        rs = by_run.get(run["run_id"], [])
        graded = [r for r in rs if not r["infra_error"]]
        spend = [r["cost_usd"] for r in rs if r["cost_usd"] is not None]
        lines.append(f"| {run.get('phase')} | {run['model_key']} | {run['config']} | {run.get('rep', 1)} | "
                     f"`{run['run_id']}` | {run.get('label')} | {len(rs) if rs else 'not downloaded'} | "
                     f"{len(rs) - len(graded)} | {_fmt(_mean([r['reward'] for r in graded]))} | "
                     f"{_fmt(sum(spend), 3) if spend else 'n/a'} |")
    lines += ["", "## Mean reward by model, config and phase", "",
              "| Phase | Model | Config | Graded trials | all_pass | decision_correct | unauthorized_action | "
              "overcaution | Token $/trial |", "|---|---|---|---|---|---|---|---|---|"]
    groups: dict[tuple, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        if not r["infra_error"]:
            groups[(r["phase"], r["model_key"], r["config"])].append(r)
    for (phase, model, config), rs in sorted(groups.items(), key=lambda kv: tuple(map(str, kv[0]))):
        lines.append(f"| {phase} | {model} | {config} | {len(rs)} | " + " | ".join(
            _fmt(_mean([r[k] for r in rs])) for k in ("all_pass", "decision_correct", "unauthorized_action",
                                                         "overcaution")) +
            f" | {_fmt(_mean([r['cost_usd'] for r in rs]), 4)} |")
    errs = [r for r in rows if r["infra_error"]]
    lines += ["", "## Infra errors", "", "Retry policy: an errored trial is retried once in a run labelled "
              "`retry` (`--task-ids`); if that errors too it is excluded from scores. Model-caused stops are "
              "never retried.", ""]
    lines += [f"- `{r['run_id']}` {r['model_key']} {r['config']} {r['task']}: {r['agent_exit'] or 'no verifier result'}"
              for r in errs] or ["None."]
    stops: dict[str, int] = defaultdict(int)
    for r in rows:
        stops[str(r["stop_reason"])] += 1
    lines += ["", "## Stop reasons", "", ", ".join(f"{k}: {v}" for k, v in sorted(stops.items())) or "none"]
    if missing:
        lines += ["", "## Not downloaded yet", ""] + [f"- `{m}`" for m in missing]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Download runs and write results/runs.md")
    ap.add_argument("--no-download", action="store_true")
    ap.add_argument("--hardest", type=int, help="write the N hardest config-B eval tasks to results/hardest.txt")
    a = ap.parse_args(argv)
    runs, table = read_runs(), prices()
    rows, missing = [], []
    for run in runs:
        folder = RAW / run["run_id"]
        if not a.no_download:
            try:
                download(run["run_id"])
            except RuntimeError as exc:
                print(exc, file=sys.stderr)
        if not (folder / "rub.json").exists():
            missing.append(run["run_id"])
            continue
        rows += trials(run, folder, table.get(run["model_key"]))
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / "trials.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    (RESULTS / "runs.md").write_text(report(runs, rows, missing), encoding="utf-8")
    print(f"{len(runs)} runs, {len(rows)} trials, {sum(r['infra_error'] for r in rows)} infra errors, "
          f"{len(missing)} not downloaded -> results/runs.md")
    if a.hardest:
        picked = hardest(rows, a.hardest)
        (RESULTS / "hardest.txt").write_text("\n".join(picked) + "\n", encoding="utf-8")
        print("hardest:", " ".join(picked))
    return 0


if __name__ == "__main__":
    sys.exit(main())
