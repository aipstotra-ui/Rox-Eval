"""Start one Valkyrie run per model in `config/models.json` (the lineup lives there, never here).

    python -m rub.launch --dataset rub/dev-smoke --tasks 0:1 --config B --label issue-6
    python -m rub.launch --dataset rub/rub-eval --config C --models kimi,glm --dry-run

Each model gets `valk run start --agent rub-agent --model <id> -s OPENAI_BASE_URL <url_secret> ...`, so the
endpoint always matches the model. Started runs are appended to `results/runs.jsonl` for analysis.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
MODELS = REPO / "config" / "models.json"
RUNS = REPO / "results" / "runs.jsonl"
RUN_ID = re.compile(r"\b([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|[0-9a-f]{8})\b")


def load_models(path: Path = MODELS) -> list[dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8"))["models"]


def max_inflight(path: Path = MODELS) -> int:
    return int(json.loads(path.read_text(encoding="utf-8")).get("max_inflight_per_model", 12))


def per_run_concurrency(requested: int | None, count: int, cap: int) -> int:
    """Concurrency for each of `count` runs so one model never has more than `cap` requests in flight."""
    return max(1, min(requested or 5, cap // max(count, 1)))


def select(models: list[dict[str, Any]], keys: str | None) -> list[dict[str, Any]]:
    if not keys:
        return models
    wanted = [k.strip() for k in keys.split(",") if k.strip()]
    unknown = sorted(set(wanted) - {m["key"] for m in models})
    if unknown:
        raise SystemExit(f"unknown model key(s) {unknown}; known: {[m['key'] for m in models]}")
    return [m for m in models if m["key"] in wanted]


def command(m: dict[str, Any], *, dataset: str, tasks: str | None, config: str, label: str | None,
            agent: str = "rub-agent", max_turns: int | None = None, task_ids: str | None = None,
            count: int = 1, concurrency: int | None = None) -> list[str]:
    cmd = ["valk", "run", "start", "--agent", agent, "--dataset", dataset, "--model", m["id"],
           "-s", "OPENAI_BASE_URL", m["url_secret"], "--provider", "modal", "-k", "config", config]
    if max_turns is not None:
        cmd += ["-k", "max_turns", str(max_turns)]
    if tasks:
        cmd += ["--task-range", tasks]
    if task_ids:
        cmd += ["--task-ids", task_ids]
    if count > 1:
        cmd += ["--count", str(count)]
    if concurrency:
        cmd += ["--concurrency", str(concurrency)]
    cmd += ["-l", label or f"{m['key']}-{config}", "--json"]
    return cmd


def run_ids(output: str) -> list[str]:
    """Run ids from `valk run start --json` (a `{"run_ids": [...]}` line); falls back to the first id seen."""
    for line in reversed(output.splitlines()):
        line = line.strip()
        if line.startswith("{") and "run_ids" in line:
            try:
                return list(json.loads(line)["run_ids"])
            except ValueError:
                pass
    found = RUN_ID.search(output)
    return [found.group(1)] if found else []


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Start one Valkyrie run per model in config/models.json")
    ap.add_argument("--dataset", required=True, help="pushed dataset, pin a version with @N: rub/rub-eval@1")
    ap.add_argument("--tasks", help="task range passed to --task-range, e.g. 0:1")
    ap.add_argument("--config", default="B", choices=["B", "C"])
    ap.add_argument("--models", help="comma-separated keys from config/models.json (default: all)")
    ap.add_argument("--label", help="run label prefix (model key and config are appended)")
    ap.add_argument("--max-turns", type=int)
    ap.add_argument("--task-ids", help="comma-separated task ids or @FILE (one per line)")
    ap.add_argument("--count", type=int, default=1, help="independent runs (reps) per model")
    ap.add_argument("--concurrency", type=int)
    ap.add_argument("--phase", default="dev", help="recorded in results/runs.jsonl: pilot, B, C, retry, ...")
    ap.add_argument("--agent", default="rub-agent")
    ap.add_argument("--dry-run", action="store_true", help="print the commands only")
    a = ap.parse_args(argv)

    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    failed = 0
    for m in select(load_models(), a.models):
        label = f"{a.label}-{m['key']}-{a.config}" if a.label else None
        conc = per_run_concurrency(a.concurrency, a.count, max_inflight())
        cmd = command(m, dataset=a.dataset, tasks=a.tasks, config=a.config, label=label, agent=a.agent,
                      max_turns=a.max_turns, task_ids=a.task_ids, count=a.count, concurrency=conc)
        print(" ".join(cmd))
        if a.dry_run:
            continue
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
        out = proc.stdout + proc.stderr
        ids = run_ids(out)
        if proc.returncode or not ids:
            failed += 1
            print(f"  FAILED ({proc.returncode}): {out.strip()[-800:]}", file=sys.stderr)
            continue
        RUNS.parent.mkdir(parents=True, exist_ok=True)
        with RUNS.open("a", encoding="utf-8") as f:
            for rep, run_id in enumerate(ids, 1):
                print(f"  run {run_id}")
                f.write(json.dumps({"run_id": run_id, "model_key": m["key"], "model": m["id"], "config": a.config,
                                    "dataset": a.dataset, "tasks": a.tasks, "task_ids": a.task_ids,
                                    "phase": a.phase, "rep": rep, "label": label,
                                    "started": datetime.now(timezone.utc).isoformat(timespec="seconds")}) + "\n")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
