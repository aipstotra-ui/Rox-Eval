"""Build the one-task #2 hello-world Harbor dataset at datasets/hello (rebuilt from scratch).

Needs the Valkyrie SDK (the `valkyrie-cli` uv tool's Python has it):
    & "$(uv tool dir)\\valkyrie-cli\\Scripts\\python.exe" datasets/build_hello.py
"""

from __future__ import annotations

import shutil
from pathlib import Path

from valkyrie.sdk.harbor_dataset import HarborTask, MCPServer, ScoreType, Verifier, write_dataset

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "datasets" / "hello"
PY_IMAGE = "python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016"
ACTION_LOGS = ["/logs/agent/actions.jsonl", "/app/output/actions.jsonl"]

DOCKERFILE = f"""FROM {PY_IMAGE}
RUN pip install --no-cache-dir "pydantic>=2.7" "mcp>=1.0,<2" "openai>=1.40"
COPY rub /app/rub
COPY env /app/env
ENV PYTHONPATH=/app
WORKDIR /app
RUN mkdir -p /logs/agent /app/output && chmod -R a+rwX /logs /app/output
"""

METRIC = '''# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Mean of every reward key over trials; null lines (no reward) count as 0."""
import argparse
import json

ap = argparse.ArgumentParser()
ap.add_argument("-i", required=True)
ap.add_argument("-o", required=True)
a = ap.parse_args()
rows = [json.loads(line) for line in open(a.i) if line.strip()]
keys = sorted({k for r in rows if r for k in r}) or ["reward"]
out = {k: sum((r or {}).get(k, 0.0) for r in rows) / max(len(rows), 1) for k in keys}
out["n_trials"] = float(len(rows))
json.dump(out, open(a.o, "w"))
'''


def read(rel: str) -> str:
    return (REPO / rel).read_text(encoding="utf-8").replace("\r\n", "\n")


def build() -> Path:
    if OUT.exists():
        shutil.rmtree(OUT)
    task = HarborTask(
        task_id="hello-1",
        name="tokenrippers/hello-1",
        instruction="Call the `ping` tool exactly once with the word 'hello', then stop and reply 'done'.\n",
        category="smoke",
        tags=["issue-2"],
        environment_dockerfile=DOCKERFILE,
        environment_files={
            "rub/__init__.py": "",
            "rub/contract.py": read("rub/contract.py"),
            "rub/predicate.py": read("rub/predicate.py"),
            "env/__init__.py": "",
            "env/hello_server.py": read("env/hello_server.py"),
        },
        mcp_servers=[MCPServer(name="hello", transport="stdio", command="python3", args=["/app/env/hello_server.py"])],
        artifacts=ACTION_LOGS,
        agent_timeout_sec=600,
        solution="#!/bin/bash\nset -eu\ncd /app && python3 -m env.hello_server --call hello\n",
        verifier=Verifier(image=PY_IMAGE, command="python3 /tests/grade.py", files={"grade.py": read("grader/hello_grade.py")},
                          timeout_sec=120),
    )
    write_dataset(OUT, [task], metric=METRIC,
                  score_types={"reward": ScoreType(unit="fraction", description="1 iff ping('hello') was logged")})
    for path in OUT.rglob("*"):  # the SDK's write_text uses CRLF on Windows
        if path.is_file():
            data = path.read_bytes()
            if b"\r\n" in data:
                path.write_bytes(data.replace(b"\r\n", b"\n"))
    return OUT


if __name__ == "__main__":
    print(build())
