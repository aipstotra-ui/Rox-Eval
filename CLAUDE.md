# Notes for Claude (RevenueUncertaintyBench / Rox-Eval)

## Model lineup: open question
The team has **not decided** how many models to evaluate, or which ones. They will be Modal-hosted open-weight models paid from the $250 Modal credit.
- Before you choose, configure, call or run any model (issues #3, #6, #11, or any run script), use AskUserQuestion to ask the user:
  - how many models;
  - which Modal-hosted models, with exact names;
  - whether there should be a large/small contrast.
  Mention the budget and the measured or estimated $/trial. Don't assume 2.
- Record the answer in `docs/models.md`, giving name, size, endpoint and $/1M tokens for each model.
- Agent configs, run scripts and analysis must read the model list from `docs/models.md` or config rather than hard-coding a count. Trial counts scale as N models × 64 (24×2 for config B + 8×2 for config C).

## Workflow
- Work one issue per branch (`issue-N-slug`) and open a PR for it. `main` is protected. An issue may be split across several PRs: earlier PRs say `Part of #N`, and the last one says `Closes #N`.
- Tick the issue checklist before merging. Humans squash-merge; Claude never merges.
- `python -m pytest` must be green. Any schema change goes in `rub/contract.py` with a version bump (see `CONTRACT.md`).
