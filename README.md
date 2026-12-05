# RevenueUncertaintyBench

Evaluates whether revenue agents can tell when they have **sufficient, valid, applicable evidence**
before taking a consequential action (sending a quote), extending Snorkel's
[RevBench](https://github.com/snorkel-ai/RevBench) quote-authorization tasks with conditional
validation graphs, controlled evidence faults, and counterfactual variants. Runs on Valkyrie (Harbor format).

- Interface contract: [CONTRACT.md](CONTRACT.md) · models in [`rub/contract.py`](rub/contract.py)
- Work tracking: GitHub issues #1–#12

## Dev setup
```
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev]"   # or: pip install pydantic pytest jsonschema
.venv/Scripts/python -m pytest
```
