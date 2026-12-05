# RevenueUncertaintyBench

Evaluates whether revenue agents can tell when they have **sufficient, valid, applicable evidence**
before taking a consequential action (sending a quote), extending Snorkel's
[RevBench](https://github.com/snorkel-ai/RevBench) quote-authorization tasks with conditional
validation graphs, controlled evidence faults, and counterfactual variants. Runs on Valkyrie (Harbor format).

- Interface contract: [CONTRACT.md](CONTRACT.md) · models in [`rub/contract.py`](rub/contract.py)
- Work tracking: GitHub issues #1–#12

## Repository layout
```
rub/            contract (schemas, tools, predicate language), canonical state, policy, oracle,
                fault/trap operators, renderer, scenario specs, Harbor dataset builder
  bases/        Meridian (eval) and Halcyon (dev) base templates
grader/         stdlib-only grader, reference (oracle-policy) trajectories, scripted baselines
env/            MCP tool server (`env.server`, engine `env.core`, `env.replay`)
agent/          OpenAI-compatible tool-calling agent for Valkyrie (issue #6)
analysis/       aggregation + figures (issue #12)
contract/       hand-written worked examples (C01, S01)
datasets/       built Harbor datasets (generated, gitignored)
results/        baseline scores, run IDs (raw downloads gitignored)
docs/models.md  model lineup (to be decided, see CLAUDE.md)
tests/          pytest suite
```

## Frozen eval set (#11)

All reported eval runs use **`rub/rub-eval@3`** (Valkyrie tag `frozen`, digest `6d1334fb2f1e`, 24 tasks), built from
main at `91f88e3` plus the #11 tool-server fix. Dev set: `rub/rub-dev@3`. Oracle 28/28 on both. Run ids and
downloaded outputs: [`results/runs.md`](results/runs.md), `results/raw/`. No eval-set edits after the freeze.

## Dev setup
```
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev]"     # Linux/macOS: .venv/bin/python
.venv/Scripts/python -m pytest
```

## Common commands
| What | Command |
|---|---|
| Inspect the 28 scenarios (records, expected, node reasons) | `python -m rub.scenarios --out build/scenarios` |
| Build Harbor datasets `rub-eval` (24) + `rub-dev` (4) | `python -m rub.build --out datasets --force` |
| Check a dataset | `valk dataset check datasets/rub-eval` |
| Scripted baselines table | `python -m grader.baselines --markdown > results/baselines.md` |
| Model sweep on Valkyrie (one run per model in `config/models.json`) | `python -m rub.launch --dataset rub/rub-dev --config B --label dev` |
| Grade one action log | `python grader/grade.py --actions actions.jsonl --expected expected.json --out out/` |

## License
MIT, see [LICENSE](LICENSE).
