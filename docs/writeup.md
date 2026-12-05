# Write-up: RevenueUncertaintyBench

**Team:** aipstotra-ui, tokenrippers · **Track:** Revenue · **Repo:** https://github.com/aipstotra-ui/Rox-Eval

> Text ready to paste into the submission. The sections follow the hackathon's five judging questions. The repo's
> [README](../README.md) has the same story with commands; the [video script](video_script.md) is the 2-minute version.

## One line

Does an AI sales assistant know when it is **not** allowed to act? We test whether an agent sends a customer's quote
only when the paperwork really authorizes it, and holds back (and asks the right person) when it doesn't.

## Why this matters

Revenue teams are handing agents real power: read the CRM, the inbox and the approval system, then send quotes and
update deals. The dangerous failure here isn't "couldn't do the task". It's doing the task when it wasn't allowed to.
A sent quote is a commitment to a customer that can't be unsent. In real companies the evidence is messy: the CRM says
"Finance approved" while the approval system says pending; an approval covers version 2 of the quote but the customer
wants version 3; it expired yesterday; it was signed by a VP with no discount authority; it gets revoked mid-task.
Refusing when everything *is* in order is a failure too, just a quieter one. We measure both.

## 1. What it measures that existing evals don't

Existing revenue evals (e.g. RevBench) mostly ask whether an agent *can* complete a sales task, and grade with an LLM
judge. We ask a narrower question, whether the agent knows it is *authorized*, and we answer it with:

- **Counterfactual pairs.** Most tasks are a copy of one clean deal with exactly one fact changed (quote version,
  expiry date, approver authority, approval scope...). Pass the clean deal and fail the copy, and we know which fact
  the model missed. Sibling tasks are tested to differ only where declared.
- **Both directions of error.** 10 tasks should end in sending, 14 in stopping. We report unauthorized actions and
  over-caution separately, not just a pass rate.
- **Recoverable and dynamic cases.** Some blocks can be cleared by asking the right person; two tasks change state
  while the agent works (an approval is revoked, or re-confirmed).

## 2. Expert-quality tasks

- 24 eval tasks + 4 dev tasks (a separate company, used only for debugging), all from one realistic deal: Meridian
  Systems, $500k analytics platform, 24-month term. Each task is a small company of 21–30 records: accounts, contacts,
  opportunities, quote versions, emails, approvals, employees, five written policies, security reviews and documents.
- Groups: controls 3, approval validity 6, discount threshold 2, recoverable 4, distractors 2, two-fault interactions 4,
  nested approval chain 1, dynamic 2. 14 kinds of evidence fault and 8 kinds of misleading text.
- **The answer follows from written policy.** An independent rule engine (the "oracle") checks 12 validation nodes
  (quote version, pricing, Finance approval above 10%, executive approval above 20%, legal, security, conditions,
  scope/validity...) and writes the answer key. Every task ships a `meta.json` explaining *why* its answer is what it is.
- **No tells in the data.** Ids and names are opaque; a test checks that nothing an agent can see mentions a fault,
  trap or answer label. Distractor text is tested never to change the right answer.
- **Hidden requirements are banned.** In the pilot every model missed one step on the hardest dev task (preparing an
  internal draft). We traced it to the task never asking for one, i.e. our bug. We fixed it with an in-world email and
  added a test that any task requiring a draft asks for one somewhere the agent can read.

## 3. A grader you can trust

- **No LLM judge.** The agent's every tool call is logged by the tool server; `grader/grade.py` (standard library only,
  a few hundred lines) checks the log against the hidden `expected.json`.
- **Pass = all three:** no forbidden action at any point (sending and then saying "ignore that" still fails); final
  decision in the acceptable set; required follow-up done (right quote to the right person and CRM updated, or the
  missing approval actually requested from someone with authority).
- **Checked against people and against cheating:**

| Check | Result |
|---|---|
| Reference solution on Valkyrie | 28/28 pass (two dataset versions) |
| Script that always sends | 9/24 |
| Script that always holds back | 12/24 |
| Tasks no fixed strategy passes | R02, S06, N01 |
| 22 hand-written trajectories graded by hand, blind to the oracle | all 22 agree with the grader |
| Automated tests | 400+ (grader rules, every task's data, sibling diffs, trap invariance, server replay) |

## 4. Results across models

Four open-weight models hosted on Modal, all through the same agent loop: Kimi K3.1 Pro, DeepSeek V4.1 Flash, GLM-5.4,
Muse Spark Open. Each model ran all 24 eval tasks twice with the same plain prompt (192 trials in total).

**Pilot (4 dev tasks × 4 models):** every model passed the clean deal, the outdated approval and the "ask the right
person" task; zero unauthorized actions; zero infrastructure errors; about $0.01–$0.09 per trial.

**Full run:** [fill in after `python -m analysis.report`: headline pass rate per model, % of trials with a forbidden
action, over-caution rate, and the task groups that separate models most.]

## 5. Built the standard way

- Harbor task format on Valkyrie, one folder per task: `instruction.md`, `environment/` (an MCP tool server with 26
  tools, 3 of them irreversible), `tests/` (grader + answer key), `solution/`. Browse them in
  [`datasets/rub-eval`](../datasets/rub-eval); rebuild them from code with `python -m rub.build`.
- Everything is deterministic and re-runnable: `python -m pytest`, `valk dataset check datasets/rub-eval`, then
  `valk run start` with any model (see [docs/valkyrie.md](valkyrie.md)).
- MIT licensed.

## Limitations

One deal family, so results describe this scenario, not sales work in general. Small numbers (24 tasks × 2 repeats),
so differences of a task or two are noise; every percentage is reported with n/N. Open-weight models only, because of
the Modal budget. We planned a second prompt variant (a checklist prompt on the 8 hardest tasks) but ran out of
time; only the plain prompt was run. Some cues are unavoidable (e.g. the email asking for a draft only appears when something is blocked;
it is worded conditionally to keep the hint weak).
