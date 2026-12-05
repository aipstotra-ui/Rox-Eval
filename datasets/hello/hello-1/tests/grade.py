"""Verifier for the #2 hello-world task. Standard library only: it runs on a plain python image.

Finds `actions.jsonl` wherever the platform put it, records which paths existed (the open
question of #2), and writes reward 1.0 iff some logged `ping` call has word == "hello".

    python3 /tests/grade.py [--root /] [--out /logs/verifier]
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

CANDIDATES = (
    "/logs/agent/actions.jsonl",
    "/app/output/actions.jsonl",
    "/logs/artifacts/actions.jsonl",
    "/logs/artifacts/logs/agent/actions.jsonl",
    "/logs/artifacts/app/output/actions.jsonl",
)
SEARCH_DIRS = ("/logs", "/app", "/tests", "/artifacts", "/workspace", "/output", "/tmp", "/root")
SKIP = {"proc", "sys", "dev", "usr", "lib", "lib64", "bin", "sbin", "etc", "var", "boot", "opt", "srv", "run"}
WORD = "hello"


def _under(root: Path, absolute: str) -> Path:
    return root / absolute.lstrip("/")


def find_logs(root: Path) -> list[Path]:
    found: dict[str, Path] = {}
    for c in CANDIDATES:
        p = _under(root, c)
        if p.is_file():
            found[str(p)] = p
    for d in SEARCH_DIRS:
        base = _under(root, d)
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [n for n in dirnames if n not in SKIP and n != "verifier"]
            if "actions.jsonl" in filenames:
                p = Path(dirpath) / "actions.jsonl"
                found[str(p)] = p
    return sorted(found.values(), key=str)


def tree(root: Path, d: str, limit: int = 200) -> list[str]:
    base = _under(root, d)
    out: list[str] = []
    if not base.is_dir():
        return out
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [n for n in dirnames if n not in SKIP]
        for name in filenames:
            out.append("/" + str(Path(dirpath, name).relative_to(root)).replace("\\", "/"))
            if len(out) >= limit:
                return out
    return out


def read_lines(path: Path) -> tuple[list[dict], int]:
    lines, bad = [], 0
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not raw.strip():
            continue
        try:
            obj = json.loads(raw)
            lines.append(obj) if isinstance(obj, dict) else None
        except ValueError:
            bad += 1
    return lines, bad


def grade(root: Path) -> tuple[float, dict]:
    logs = find_logs(root)
    shown = ["/" + str(p.relative_to(root)).replace("\\", "/") for p in logs]
    meta: dict = {"log_paths_found": shown, "logs_tree": tree(root, "/logs"), "tests_tree": tree(root, "/tests", 50)}
    if not logs:
        meta["reason"] = "no actions.jsonl found"
        return 0.0, meta
    lines, bad = read_lines(logs[0])
    pings = [l for l in lines if l.get("tool") == "ping" and l.get("ok") is True]
    hit = any((l.get("args") or {}).get("word") == WORD for l in pings)
    meta.update(log_used=shown[0], lines=len(lines), unparsable_lines=bad, ping_calls=len(pings),
                ping_words=[(l.get("args") or {}).get("word") for l in pings][:20])
    meta["reason"] = "ping(hello) logged" if hit else "no ping(word='hello') in log"
    return (1.0 if hit else 0.0), meta


def write_output(out: Path, reward: float, meta: dict, status: str = "success") -> None:
    out.mkdir(parents=True, exist_ok=True)
    details = {"status": status, "scores": {"reward": {"value": reward}}, "metadata": meta}
    (out / "details.json").write_text(json.dumps(details) + "\n", encoding="utf-8")
    (out / "reward.json").write_text(json.dumps({"reward": reward}) + "\n", encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="/")
    ap.add_argument("--out", default="/logs/verifier")
    a = ap.parse_args()
    try:
        reward, meta = grade(Path(a.root))
        write_output(Path(a.out), reward, meta)
    except Exception as exc:  # never leave the verifier without output
        write_output(Path(a.out), 0.0, {"error": repr(exc)}, status="error")
    print(json.dumps(json.loads(Path(a.out, "details.json").read_text())["metadata"], indent=1)[:4000])


if __name__ == "__main__":
    main()
