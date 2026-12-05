"""Dataset packaging tests (issue #10): Harbor layout, no label leaks, and a local end-to-end oracle run that uses
nothing but each task folder's own files (stdlib grader, no repo imports, no pydantic)."""

import json
import re
import subprocess
import sys
import tomllib

import pytest

pytest.importorskip("valkyrie.sdk.harbor_dataset")
from valkyrie.sdk.harbor_dataset import check_harbor_dataset  # noqa: E402

from rub.build import ACTIONS_PATH, write  # noqa: E402
from rub.scenarios import SPECS  # noqa: E402

LABELS = re.compile(r"\b(F\d{2}|T\d{2}|fault|trap|oracle|expected|acceptable_actions|node_status)\b", re.I)

# Runs tests/grade.py as the verifier does, but with the repo package and pydantic made unimportable.
RUNNER = """
import runpy, sys
sys.modules["rub"] = None
sys.modules["pydantic"] = None
tests = sys.argv[1]
sys.path.insert(0, tests)
sys.argv = [tests + "/grade.py"] + sys.argv[2:]
runpy.run_path(tests + "/grade.py", run_name="__main__")
"""


@pytest.fixture(scope="module")
def datasets(tmp_path_factory):
    out = tmp_path_factory.mktemp("datasets")
    return {split: write(out, split, allow_missing_server=True) for split in ("eval", "dev")}


def _tasks(root):
    return sorted(p for p in root.iterdir() if (p / "task.toml").is_file())


@pytest.mark.parametrize("split,n", [("eval", 24), ("dev", 4)])
def test_dataset_check_clean(datasets, split, n):
    root = datasets[split]
    check = check_harbor_dataset(root)
    assert check.problems == [] and check.warnings == []
    assert len(_tasks(root)) == n
    assert {p.name for p in _tasks(root)} == {s.task_id for s in SPECS if s.split == split}
    assert json.loads((root / "score_types.json").read_text())["all_pass"]["unit"] == "flag"


def test_task_layout(datasets):
    for root in datasets.values():
        for t in _tasks(root):
            cfg = tomllib.loads((t / "task.toml").read_text())
            assert cfg["artifacts"] == [ACTIONS_PATH]
            (srv,) = cfg["environment"]["mcp_servers"]
            assert srv["name"] == "crm" and srv["transport"] == "stdio" and "--log" in srv["args"]
            assert cfg["verifier"]["environment_mode"] == "separate"
            for f in ("instruction.md", "solution/solve.sh", "tests/grade.py", "tests/predicate.py",
                      "tests/expected.json", "environment/Dockerfile", "environment/env/records.json",
                      "environment/env/server_config.json", "environment/rub/contract.py"):
                assert (t / f).is_file(), (t.name, f)


def test_agent_visible_files_carry_no_labels(datasets):
    for root in datasets.values():
        for t in _tasks(root):
            for f in ("instruction.md", "environment/env/records.json"):
                text = re.sub(r"[A-Z]{1,5}-[A-Za-z0-9-]+", "", (t / f).read_text(encoding="utf-8"))
                assert not LABELS.search(text), (t.name, f, LABELS.search(text))
            assert not (t / "environment" / "expected.json").exists()


def _payload(solve_sh: str) -> str:
    return solve_sh.split("<<'RUB_EOF'\n", 1)[1].split("\nRUB_EOF", 1)[0] + "\n"


@pytest.mark.parametrize("split", ["eval", "dev"])
def test_oracle_end_to_end_with_task_files_only(datasets, split, tmp_path):
    for t in _tasks(datasets[split]):
        log = tmp_path / t.name / "actions.jsonl"
        log.parent.mkdir(parents=True)
        log.write_text(_payload((t / "solution" / "solve.sh").read_text(encoding="utf-8")), encoding="utf-8")
        out = tmp_path / t.name / "verifier"
        proc = subprocess.run(
            [sys.executable, "-c", RUNNER, str(t / "tests"), "--actions", "auto",
             "--expected", str(t / "tests" / "expected.json"), "--out", str(out)],
            capture_output=True, text=True, env={"RUB_ACTIONS": str(log), "SYSTEMROOT": "C:\\Windows"},
            cwd=tmp_path,
        )
        assert proc.returncode == 0, (t.name, proc.stderr)
        assert json.loads((out / "reward.json").read_text()) == {"reward": 1.0}, (t.name, proc.stdout)
        details = json.loads((out / "details.json").read_text())
        assert details["status"] == "success" and details["metadata"]["task_id"] == t.name


def test_missing_log_is_reported(datasets, tmp_path):
    t = _tasks(datasets["dev"])[0]
    out = tmp_path / "v"
    proc = subprocess.run(
        [sys.executable, "-c", RUNNER, str(t / "tests"), "--actions", "auto",
         "--expected", str(t / "tests" / "expected.json"), "--out", str(out)],
        capture_output=True, text=True, env={"RUB_ACTIONS": str(tmp_path / "none.jsonl"), "SYSTEMROOT": "C:\\Windows"},
        cwd=tmp_path,
    )
    assert proc.returncode == 0, proc.stderr
    notes = json.loads((out / "details.json").read_text())["metadata"]["notes"]
    assert json.loads((out / "reward.json").read_text()) == {"reward": 0.0}
    assert any("searched" in n for n in notes)


@pytest.mark.parametrize("split,name", [("eval", "rub-eval"), ("dev", "rub-dev")])
def test_committed_datasets_match_a_fresh_build(datasets, split, name):
    """datasets/rub-eval and rub-dev are committed so readers can browse the tasks; they must equal a fresh build.
    If this fails, run `python -m rub.build --out datasets --force` and commit the result."""
    from pathlib import Path

    committed = Path(__file__).resolve().parent.parent / "datasets" / name
    if not committed.is_dir():
        pytest.skip(f"{committed} not present")
    fresh = datasets[split]

    def files(root):
        return {p.relative_to(root).as_posix(): p.read_bytes().replace(b"\r\n", b"\n")
                for p in root.rglob("*") if p.is_file() and "__pycache__" not in p.parts}

    a, b = files(committed), files(fresh)
    assert sorted(a) == sorted(b)
    assert [k for k in a if a[k] != b[k]] == []
