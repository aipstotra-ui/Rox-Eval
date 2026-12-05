# Models (#3)

**Lineup (decided 2026-12-05):** four Modal-hosted open-weight models. Some may be dropped if the budget
runs short. Machine-readable list: [`config/models.json`](../config/models.json). Run scripts and analysis
read that file; nothing hard-codes the model count. Never commit keys (`.env` is gitignored).

| Key | Exact model id | Size | Modal endpoint (`/v1` is appended by the agent) | URL secret | $/1M prompt / cached / completion |
|---|---|---|---|---|---|
| kimi | `moonshotai/Kimi-K3.1-Pro` | large | `https://stevekang49--ep-kimi-k3-1-pro-server.us-west.modal.direct` | `modal-model-url-kimi` | $2.00 / $0.20 / $10.00 |
| deepseek | `deepseek-ai/DeepSeek-V4.1-Flash-1017` | small ("Flash") | `https://stevekang49--ep-deepseek-v4-1-flash-1017-server.us-west.modal.direct` | `modal-model-url-deepseek` | $0.25 / $0.005 / $1.00 (from the model list card; confirm) |
| glm | `zai-org/GLM-5.4` | TBD | `https://stevekang49--ep-glm-5-4-server.us-west.modal.direct` | `modal-model-url-glm` | TBD |
| muse | `meta-models/Muse-Spark-Open-816B-A42B` | 816B total / 42B active (MoE, from the name) | `https://stevekang49--ep-muse-spark-open-816b-a42b-server.us-west.modal.direct` | `modal-model-url-muse` | TBD |

Auth for all four: `OPENAI_API_KEY ← modal-proxy-key` (Modal proxy token `wk-….ws-…`, valid for every
endpoint in workspace env `main`). This replaces the `modal-model-key` secret the issue mentions. The ids above
are what each endpoint reports in `response.model`. They were found by probing with `--model probe`: the
agent's model check stops the run and logs the reported id.

Old secret `modal-model-url` also points at Kimi. Prefer `modal-model-url-kimi`, whose name says which model it serves.

## Each model answers a tool call through our agent loop

`rub/hello` task (call `ping("hello")`) with `rub-agent`, config B:

| Model | Run | Reward | Turns | Prompt / completion tokens |
|---|---|---|---|---|
| Kimi K3.1 Pro | `3baa3036-e10b-4917-84dc-cb89052c4c1f` | 1.0 | 2 | 559 / 102 |
| DeepSeek V4.1 Flash | `b1b861d0-d623-482b-9d1e-94c126fd9fbb` | 1.0 | 2 | 773 / 41 |
| GLM-5.4 | `373eade4-bf65-4e6c-9b82-7030d1ca0e13` | 1.0 | 2 | 470 / 14 |
| Muse Spark Open | `fd2d6cc6-9808-48dc-8804-9547966ed10d` | 1.0 | 2 | 1455 / 459 |

```powershell
valk run start --agent rub-agent --dataset rub/hello --model <id> -s OPENAI_BASE_URL <url_secret> --provider modal --task-range 0:1 --follow
```

## Cost per trial and budget

The plan was **N models × 64 trials** (24 tasks × 2 for config B + 8 × 2 for config C); the run we did is config B only, N models × 48 trials. Budget: the $250 Modal
credit, if the hackathon credits are claimed (about $29 left on the Starter plan at 14:45).

Measured on terminal-bench task 0 through Claude Code, a heavier agent than ours. These are only an upper reference:

| Model | Run | Fresh in / cached in / out tokens | $/trial |
|---|---|---|---|
| Kimi | `56ca211e-3430-49ca-a1d3-6efaef5ff80a` | 25,017 / 623,488 / 31,234 | $0.49 |
| Kimi | `65b8c65a-6be9-48f9-8c3f-c72a50514d8a` | 37,953 / 335,616 / 12,730 | $0.27 |
| GLM-5.4 | `a3235d80-8c8a-49e7-bf26-d401cd0b9208` | 109,224 / 2,774,912 / 109,584 | TBD (price TBD); reward 0, 8/9 tests passed (sample file had a header line), 11.3 min |
| Muse Spark Open | `2fe77c47-68ed-4439-ad7c-9a3a0d08b6f0` | 150,396 / 599,680 / 36,117 | TBD (price TBD); reward 0, 8/9 tests passed (`ars` bounds check too strict), 3.8 min |

Estimate for our tasks (≤ 40 turns): Kimi ≤ $0.50/trial → ≤ $32 for 64 trials. DeepSeek at the same tokens
≈ $0.03/trial → ≈ $2. GLM and Muse are TBD until their prices are recorded. Target ≤ $1.50/trial. Re-measure
on the 4 dev tasks in #11 before the full run.
