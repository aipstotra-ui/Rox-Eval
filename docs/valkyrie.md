# Running on Valkyrie (proven in #2)

Org `tokenrippers`, sandbox provider `modal`. Run from the repo root in PowerShell.

## Pieces

| Piece | Where | Notes |
|---|---|---|
| Agent `rub-agent` | [`agent/`](../agent) | `contract.yaml`, `setup.sh`, `run.py`: OpenAI-compatible tool loop over the task's MCP servers, temperature 0, ≤ `max_turns` turns |
| Hello MCP server | [`env/hello_server.py`](../env/hello_server.py) | one tool `ping(word)`; every call appends a `rub.contract.ActionLine` |
| Hello verifier | [`grader/hello_grade.py`](../grader/hello_grade.py) | stdlib only; reward 1 iff `ping(word="hello")` is in `actions.jsonl` |
| Hello dataset | [`datasets/build_hello.py`](../datasets/build_hello.py) → `datasets/hello/` | published as `rub/hello` |

## Commands

```powershell
# build + check the dataset (the Valkyrie SDK lives in the valkyrie-cli uv tool)
& "$(uv tool dir)\valkyrie-cli\Scripts\python.exe" datasets/build_hello.py
valk dataset check datasets/hello
valk dataset push rub/hello datasets/hello          # a local dataset folder only runs on a local Tracker

# oracle (runs solution/solve.sh, no model): checks sandbox + artifacts + verifier
valk run start --agent oracle --dataset rub/hello --provider modal --task-range 0:1 --follow

# our agent. After editing agent/, republish first: valk agent push agent
# --model and its endpoint are always explicit (lineup: config/models.json, docs/models.md)
valk run start --agent rub-agent --dataset rub/hello --model <exact-model-id> -s OPENAI_BASE_URL <url-secret-for-that-model> --provider modal --task-range 0:1 --follow

# one run per model in config/models.json (never a hand-typed lineup); pairs each --model with its URL secret
python -m rub.launch --dataset rub/rub-dev --tasks 0:4 --config B --label dev   # add --dry-run to print only

valkyrie run download <RUN_ID> --output ..\run-<name>
```

`rub.launch` takes `--models kimi,glm` (keys from `config/models.json`, default all), `--config B|C` and
`--max-turns`, and appends each started run to `results/runs.jsonl` (run id, model, config, dataset, label).

## Agent configs (`agent/run.py`, issue #6)

- **B (plain):** act only through the tools; finish with exactly one `submit_decision`.
- **C (checklist):** B plus a generic six-point check before any irreversible action and before submitting:
  identity, current version, pricing, approvals (authority and exact quote), scope/validity, conditions. If
  something is missing, ask or escalate and cite the blocking record ids. No scenario names, ids or thresholds.
- Both: temperature 0, `-k max_turns` (default 40). A model that stops talking without calling
  `submit_decision` gets **one** reminder; if it still doesn't submit, the run stops with `no_decision`.
- Stop reasons in `summary.json`: `submit_decision`, `no_decision`, `max_turns`, `api_error` (a 4xx such as
  context too long; graded as no decision) and `final_message` (tasks without `submit_decision`, e.g. hello)
  all exit 0 and are graded. `model_mismatch` exits 2 and infra errors exit 1 (task errored, not graded).
- `summary.json` also records turns, tool_calls, tool_errors, prompt/cached/completion/reasoning tokens,
  wall_s and nudged.

`-k` takes two words: `-k config C`, `-k max_turns 0`. `-s ENV_VAR secret-name` overrides the contract's `secrets`.

## Model endpoints

The contract maps only `OPENAI_API_KEY ← modal-proxy-key`; `--model` is required and has no default, and
`OPENAI_BASE_URL` must be passed per run with `-s`. Each Modal endpoint answers with its own model
**whatever `model` says**, so the URL secret must belong to the requested model. Each model's URL secret is
its `url_secret` in `config/models.json`; `rub.launch` pairs them for you. The URL secrets hold the endpoint root;
`run.py` appends `/v1`. If the model that answers is not the one requested, `run.py` stops at turn 1
and exits 2. Valkyrie then marks the task **errored** and does not grade it, so a wrong URL can never
turn into a silent 0.

## Facts confirmed by runs

| Question | Answer | Run |
|---|---|---|
| How does `actions.jsonl` reach the separate verifier? | Every path in the task's `artifacts` appears in the verifier sandbox **at the same absolute path**. `/logs/agent/actions.jsonl` (CONTRACT.md) works. | oracle `3f7c59a4-775a-4b91-b8f3-864fd7149ef9` |
| Artifact missing? | The verifier still runs; the download shows `<path>.absent`. Our grader gives 0. | `6cebf22d-49db-4156-9571-e0acdd57392a` (`-k max_turns 0`) → reward 0.0 |
| Format of `{mcp_config_path}` | JSON `{"mcpServers": {"hello": {"type": "stdio", "command": "python3", "args": ["/app/env/hello_server.py"]}}}` | `b1b861d0-d623-482b-9d1e-94c126fd9fbb` |
| Agent egress to Modal | `egress_allowlist: ["*.modal.direct"]` works | same |
| End to end with a model | DeepSeek V4.1 Flash called `ping("hello")`: reward 1.0, 2 turns, 773 prompt / 41 completion tokens | same |
| Agent exits non-zero | Task errors (`AgentRunFailedError`), no verifier. `run.py` exits 0 for every normal stop (see Agent configs) so those are graded. | `eda21a25-5fc4-45da-a0fe-4ca9ce426b42` |
| Download layout | `<task>/artifacts/<abs path>/<file>`, `<task>/agent_output/logs/...` (agent `final_output: /logs`), `<task>/verifier_output/verifier/{reward.json,test-stdout.txt}` | all |

## Gotchas

- Python `mcp` 2.x renamed `FastMCP` and changed the client API: pin `mcp>=1.0,<2` (pyproject, task image, `agent/setup.sh`).
- `run start --agent ./agent` publishes `rub-agent` the first time; later it refuses to overwrite. Use `valk agent push agent` then `--agent rub-agent`.
- Keep LF line endings (`.gitattributes`); a CRLF `setup.sh` fails the agent install.
