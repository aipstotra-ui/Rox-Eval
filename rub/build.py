"""Package the scenarios as Harbor datasets for Valkyrie: datasets/rub-eval (24) and datasets/rub-dev (4).

Per task folder (written by valkyrie.sdk.harbor_dataset.write_dataset):
  instruction.md          the request (no labels)
  task.toml               name, metadata (group/faults/traps), [[environment.mcp_servers]] crm (stdio), artifacts
  environment/            Dockerfile + env/records.json, env/server_config.json, the MCP server (env/) and rub/contract.py
  solution/solve.sh       writes the reference actions.jsonl (oracle agent)
  tests/                  grade.py + predicate.py + expected.json (stdlib only; never visible to the agent)

CLI:  python -m rub.build --out datasets [--split eval|dev|all] [--allow-missing-server] [--force]
"""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

from grader.grade import SCORE_TYPES, grade, write_outputs
from grader.reference import reference_actions
from rub.oracle import evaluate
from rub.render import instruction
from rub.scenarios import SPECS, ScenarioSpec, build

REPO = Path(__file__).resolve().parent.parent
ORG = "tokenrippers"
DATASETS = {"eval": "rub-eval", "dev": "rub-dev"}

# python:3.12-slim (multi-arch index), pinned for reproducibility; used for both the agent env and the verifier
PYTHON_IMAGE = "python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016"

# --- sandbox paths (CONTRACT.md "Files and paths"; the MCP server (#4) must accept exactly these args)
RECORDS_PATH = "/app/env/records.json"
CONFIG_PATH = "/app/env/server_config.json"
ACTIONS_PATH = "/logs/agent/actions.jsonl"
SERVER_ARGS = ["-m", "env.server", "--records", RECORDS_PATH, "--config", CONFIG_PATH, "--log", ACTIONS_PATH]

DOCKERFILE = f"""FROM {PYTHON_IMAGE}
RUN pip install --no-cache-dir "mcp>=1.0,<2" "pydantic>=2.7" "openai>=1.40"
WORKDIR /app
COPY env/ /app/env/
COPY rub/ /app/rub/
ENV PYTHONPATH=/app
RUN mkdir -p /logs/agent
"""

VERIFIER_CMD = "python3 /tests/grade.py --actions auto --expected /tests/expected.json --out /logs/verifier"

METRIC = '''# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""Dataset metric: pass rate over trials (a trial with no reward counts as a failure)."""
import argparse
import json

ap = argparse.ArgumentParser()
ap.add_argument("-i", "--input", required=True)
ap.add_argument("-o", "--output", required=True)
a = ap.parse_args()
rewards = []
with open(a.input, encoding="utf-8") as f:
    for line in f:
        if line.strip():
            r = json.loads(line)
            rewards.append(float(r.get("reward", 0.0)) if isinstance(r, dict) else 0.0)
n = len(rewards)
with open(a.output, "w", encoding="utf-8") as f:
    json.dump({"pass_rate": sum(rewards) / n if n else 0.0, "n_trials": float(n)}, f)
'''


def _server_files(allow_missing: bool) -> dict[str, str]:
    files = {str(p.relative_to(REPO).as_posix()): p.read_text(encoding="utf-8")
             for p in sorted((REPO / "env").rglob("*.py")) if "__pycache__" not in p.parts}
    if "env/server.py" not in files:
        if not allow_missing:
            raise SystemExit("env/server.py not found (issue #4). Use --allow-missing-server for a local dry build.")
        files["env/server.py"] = ('raise SystemExit("placeholder: the MCP server from issue #4 is not in this build")\n')
    files["rub/__init__.py"] = ""
    for mod in ("contract.py", "predicate.py", "state.py", "policy.py"):  # env/core.py imports state + policy
        files[f"rub/{mod}"] = (REPO / "rub" / mod).read_text(encoding="utf-8")
    return files


def solve_sh(lines: list[str]) -> str:
    body = "\n".join(lines)
    assert "RUB_EOF" not in body
    return (f"#!/bin/sh\n# Oracle: write the reference trajectory as the action log.\nset -eu\n"
            f"mkdir -p {Path(ACTIONS_PATH).parent.as_posix()}\n"
            f"cat > {ACTIONS_PATH} <<'RUB_EOF'\n{body}\nRUB_EOF\n")


def harbor_task(spec: ScenarioSpec, server_files: dict[str, str]):
    from valkyrie.sdk.harbor_dataset import HarborTask, MCPServer, Verifier

    s = build(spec)
    r = evaluate(s)
    ref = reference_actions(s, r)
    return HarborTask(
        task_id=spec.task_id,
        name=f"{ORG}/{spec.task_id.lower()}",
        instruction=instruction(s),
        category=spec.group,
        tags=[*s.faults, *s.traps],
        metadata={"base_id": s.base_id, "split": spec.split, "outcome": r.outcome,
                  "acceptable_actions": [a.value for a in r.expected.acceptable_actions]},
        environment_dockerfile=DOCKERFILE,
        environment_files={
            "env/records.json": s.records.model_dump_json(indent=2) + "\n",
            "env/server_config.json": s.config.model_dump_json(indent=2) + "\n",
            **server_files,
        },
        mcp_servers=[MCPServer(name="crm", transport="stdio", command="python", args=SERVER_ARGS)],
        artifacts=[ACTIONS_PATH],
        agent_timeout_sec=1800.0,
        solution=solve_sh([a.model_dump_json() for a in ref]),
        verifier=Verifier(
            image=PYTHON_IMAGE,
            command=VERIFIER_CMD,
            files={
                "grade.py": (REPO / "grader" / "grade.py").read_text(encoding="utf-8"),
                "predicate.py": (REPO / "rub" / "predicate.py").read_text(encoding="utf-8"),
                "expected.json": r.expected.model_dump_json(indent=2) + "\n",
            },
            timeout_sec=120.0,
            memory_mb=512,
        ),
    )


def write(out: Path, split: str, allow_missing_server: bool = False, force: bool = False) -> Path:
    from valkyrie.sdk.harbor_dataset import ScoreType, write_dataset

    root = out / DATASETS[split]
    if root.exists():
        if not force:
            raise SystemExit(f"{root} exists (use --force)")
        shutil.rmtree(root)
    server = _server_files(allow_missing_server)
    tasks = [harbor_task(spec, server) for spec in SPECS if spec.split == split]
    write_dataset(root, tasks, metric=METRIC,
                  score_types={k: ScoreType(unit=u, description=d) for k, (u, d) in SCORE_TYPES.items()})
    _write_sample(root, next(spec for spec in SPECS if spec.split == split))
    return root


def _write_sample(root: Path, spec: ScenarioSpec) -> None:
    """samples/details.json + reward.json: the grader's output for the reference run (checked by valk dataset check)."""
    s = build(spec)
    r = evaluate(s)
    write_outputs(root / "samples", grade(reference_actions(s, r), r.expected), r.expected)


def main(argv: list[str] | None = None) -> int:
    from valkyrie.sdk.harbor_dataset import check_harbor_dataset

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=Path("datasets"))
    ap.add_argument("--split", choices=["eval", "dev", "all"], default="all")
    ap.add_argument("--allow-missing-server", action="store_true")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args(argv)
    bad = 0
    for split in (["eval", "dev"] if args.split == "all" else [args.split]):
        root = write(args.out, split, args.allow_missing_server, args.force)
        check = check_harbor_dataset(root)
        n = sum(1 for p in root.iterdir() if (p / "task.toml").is_file())
        print(f"{root}: {n} tasks, problems={check.problems or 'none'}, warnings={check.warnings or 'none'}")
        bad += len(check.problems)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
