# KIRA — Kubernetes Incident Root-cause Analyzer

> An on-call SRE agent that diagnoses **and fixes** broken Kubernetes workloads,
> running **100% locally** on a laptop. No data ever leaves the machine.

KIRA has two jobs:

1. **Agent.** A small open-weight LLM, served by LM Studio, investigates an incident
   with read-only `kubectl` tools, names the root cause and proposes a fix as YAML.
2. **Benchmark.** A reproducible harness of 12 realistic incidents that measures
   how well a local model does that job. Each incident is scored on diagnosis
   accuracy, on whether the fix **actually heals the cluster**, on time and on tokens.

The first model under test is **Inkling 2 Mini** by Thinking Machines Lab
(26.4B total / 3.4B active, Apache 2.0, ~18 GB in Q4), on a MacBook Pro M4 Max with 36 GB.

## Results

Comparison of 2 December 2026: three local models, 12 incidents × 3 repeats, with fix
verification. MacBook Pro M4 Max (36 GB), LM Studio 0.4.29 (MLX engine), context 32k,
Kubernetes v1.37 on kind, everything offline. Full tables per scenario:
[COMPARE.md](results/compare-20261202-145607/COMPARE.md).

![Inkling 2 Mini diagnoses and fixes s10, the default-deny NetworkPolicy (sped up 4x)](media/kira-demo.gif)

| Model | Reasoning | Correct diagnosis | Fix verified | Median time / incident | Invalid tool calls |
|---|---|---|---|---|---|
| Inkling 2 Mini · MoE 26.4B (3.4B active) · MLX 4-bit mixed | high | **36/36** | 36/36 | 90 s | 19% |
| Qwen3.8 27B · dense · MLX 4-bit | xhigh | **36/36** | 36/36 | 160 s | 0% |
| Gemma 4 26B-A4B · MoE 26B (4B active) · MLX QAT 4-bit | default (thinking on) | 33/36 | 33/36 | 45 s | 4% |

![Quality vs speed and verified fixes per model](results/compare-20261202-145607/compare.png)

What the traces show:

- **Gemma never named a wrong root cause.** Its three misses are runs that did not
  finish. In s10 it repeated the same `kubectl_get` seven times until the step budget
  ran out. In s03 it found the cause, then wrote the diagnosis as plain text on the
  last step instead of calling `submit_diagnosis`. In s04 it kept reasoning until the
  900 s request timeout, writing imitations of tool responses inside its reasoning.
- **Inkling often writes `type/name` in the resource field**, which is kubectl syntax
  but not the tool schema: 74 of 393 calls, in 34 of 36 runs. The error message says
  how to split them and it recovers on the next step every time.
- **Inkling uses the fewest reasoning tokens**: a median of 816 per incident, against
  1,336 for Qwen and 2,345 for Gemma. It is a looped transformer: the middle 12 of its
  24 layers run three times per token, for 5.4B effective active parameters instead
  of 3.4B ([model card](https://huggingface.co/thinkingmachines/Inkling-2-Mini)).
  Thinking Machines says looping lets the model compute more without visible
  reasoning tokens. That may explain part of its reliability, but these runs cannot
  separate it from training differences. The variable-loop research variant
  ([TML-d24-varloop-research](https://huggingface.co/thinkingmachines/TML-d24-varloop-research),
  1 to 5 passes chosen at inference) is the natural next test.

Read the times with care:

- **Inkling's times are inflated.** In LM Studio 0.4.29 the prompt cache fails for
  Inkling only (`cached_tokens=0` on every step), so each step reprocesses the whole
  prompt. Gemma and Qwen get cache hits. Local runtimes are also new to looped
  models (the model card says speed varies by runtime): Inkling decodes at about
  38 tokens/s, Gemma at about 70.
- **Each model runs at its own LM Studio default reasoning setting.** The available
  levels differ per model (see "Comparing local models" below).
- **Inkling 2 Mini needs LM Studio 0.4.29 or later.** Earlier versions return its tool
  calls as raw text.
- **The demo run is not a benchmark run.** It took 230 s of agent time, against
  96-138 s for Inkling's three s10 runs in the comparison. The video is sped up 4x;
  the `[mm:ss]` clock shows real time.

## Why this benchmark is fair

- **Every scenario is proven broken and proven solvable.** `kira selftest` applies
  each broken manifest, checks that the workload really fails, then applies a
  reference fix through the *same* validation pipeline used for the model's fixes
  and checks that the workload becomes healthy.
- **Deterministic grading, no LLM-as-judge.** A diagnosis is correct only if the
  category matches *and* the scenario-specific detail is named: the misspelled
  tag, the missing ConfigMap, the wrong port. Category alone is reported
  separately as a partial score.
- **Fixes are verified on the cluster.** With `--verify-fix` the model's YAML is
  applied and the workload must pass `rollout status`. Where needed, it must
  also show no restarts during a stability window. Crash-loop incidents (s02,
  s03, s05) need it: a container without a readiness probe reads Ready for a
  couple of seconds after each restart, enough for `rollout status` to pass
  on a workload that is still broken. s02 and s03 got their 90 s window before
  the first model comparison, after a run where they read as healthy between
  crashes.
- **Read-only by RBAC, not by prompt.** The agent's tools authenticate as a
  ServiceAccount bound to the built-in `view` ClusterRole: no Secrets, no
  writes. Only the harness, as a separate identity, applies fixes, and only
  inside the incident's sandbox namespace and for an allow-list of kinds.
- **The symptom is often not the cause.** In 4 of the 12 scenarios the root
  cause lives in a different object from the failing pod: a Service selector,
  a targetPort, a NetworkPolicy or a PVC.
- **Independent runs.** Every incident is recreated from scratch, and environment
  metadata (model, quantization, context, host, Kubernetes version) is recorded
  with the results.

## The incidents

| ID | Incident | What makes it non-trivial |
|---|---|---|
| s01 | Image tag typo | Must spot a one-letter typo in the tag |
| s02 | OOMKilled | Must connect the exit reason to the memory limit |
| s03 | Missing environment variable | The cause is only in the logs of the *previous* container |
| s04 | Referenced ConfigMap missing | `CreateContainerConfigError` |
| s05 | Liveness probe on the wrong port | The pod looks Ready between restarts |
| s06 | Readiness probe returns 404 | Running but never Ready; the Service has no endpoints |
| s07 | CPU request larger than any node | Scheduler events |
| s08 | PVC with a non-existent StorageClass | Fix requires recreating an immutable object |
| s09 | Service selector matches no pods | Symptom on the client, cause in the Service |
| s10 | Default-deny NetworkPolicy | Everything looks healthy except the traffic |
| s11 | Service targetPort mismatch | Endpoints exist, connections are refused |
| s12 | Unsatisfiable nodeSelector | Must compare pod constraints with node labels |

## How it works

```
 LM Studio (localhost:1234)              kind cluster "kira"
 ┌───────────────────────┐   tools    ┌──────────────────────────────┐
 │ Inkling 2 Mini        │ ─────────▶ │ kira-reader (RBAC view)      │
 │ tool calling          │            │  get / describe / logs /     │
 │ reasoning_effort      │ ◀───────── │  events / oskar_scan         │
 └───────────────────────┘   output   │                              │
            │ submit_diagnosis        │ kira-sNN (sandbox namespace) │
            ▼                         └──────────────────────────────┘
 harness: grade ─▶ validate & apply fix (admin, sandbox only) ─▶ verify health
```

Tool errors say how to fix the call but never hint at the root cause. For
example, `kubectl_get` with `resource: "deployments/web"` (valid kubectl syntax,
but not the tool schema) is rejected and counted as an invalid tool call, and
the error tells the model to pass the type and the name separately. This message
was added before the first benchmark run; earlier it said only `invalid resource`.

If [OSKAR](https://github.com/alessandrocorsico/oskar) is on the `PATH`, the
agent also gets an `oskar_scan` tool, a read-only scanner for silent broken
links between objects.

## Quick start

Full step-by-step setup for macOS (in Italian): [docs/SETUP-MAC.it.md](docs/SETUP-MAC.it.md).

```bash
brew install colima docker kind kubectl uv
make runtime          # Colima: Docker VM (4 CPU / 4 GB)
make setup            # kind cluster + read-only identity + Python deps
make selftest         # prove all scenarios are broken and solvable (no LLM)
# LM Studio: load Inkling 2 Mini (context 32768) and start the server
make check            # cluster, RBAC, model, tool calling, reasoning_effort
make run S=s10        # one incident, live output
caffeinate -i make bench EFFORTS=low,medium,high
uv run kira bench --models-file models.yaml --repeats 3 --verify-fix   # model comparison
```

Configuration via environment variables: `KIRA_MODEL`, `KIRA_BASE_URL`,
`KIRA_MODEL_LABEL` (e.g. `"Q4_K_M, ctx 32k"`), `KIRA_MAX_STEPS`.

## Comparing local models

Local models are benchmarked **one after the other** on the same Mac (two ~17 GB
models do not fit in memory together), then merged into one comparison:

```bash
cp models.example.yaml models.yaml      # fill in ids from: uv run kira models
uv run kira check --model <id> --effort <effort>    # each model, loaded on its own
caffeinate -i scripts/compare-models.sh 2>&1 | tee ~/kira-compare.log
# loads one model at a time (context 32768), runs the benchmark, then:
# uv run kira compare  -> latest run of each model -> COMPARE.md + compare.png
```

The comparison is fair only if the models get the same treatment. Keep the same weight
format for all of them (all GGUF or all MLX: on Apple Silicon MLX is usually faster,
so mixing formats measures the runtime), a similar ~4-bit quantization, the same
context length and step budget, and the same number of repeats. Use one reasoning
rule for all of them (here: each model's LM Studio default, thinking on), with a value
each model really offers: the levels differ per model and LM Studio silently replaces
a missing one, so `kira bench` refuses to start on such a value. `models.example.yaml`
spells out these rules.

## Recording a demo

`uv run kira run s10 --verify-fix` prints a compact, real-time log of the
investigation: alert, tool calls, reasoning snippets, diagnosis, fix verification.
The scenario title is revealed only at the end. Screen-record it, then:

```bash
SPEED=4 scripts/make-video.sh recording.mov results/compare-*/compare.png media/kira-demo
# -> media/kira-demo.mp4 (1920x1080, chart as end card) + media/kira-demo.gif
```

## Limitations

- 12 scenarios are a probe, not a leaderboard. With one repeat, a single
  incident is worth ~8 points of accuracy: use `REPEATS=3` before drawing
  fine-grained conclusions.
- The category list is offered to the model, which makes classification easier.
  This is why the headline metric also requires the specific evidence, and why
  fixes are verified.
- Single-node kind cluster: there are no multi-node, cloud-provider or CSI-driver
  failures (yet).

## Roadmap

- Vision scenario: diagnose from a Grafana dashboard screenshot plus cluster access.
- Long-context scenario: thousands of log lines with a single relevant one.
- "Race" video: two models on the same incident, side by side, in real-time proportions.

## License

Apache 2.0. Not affiliated with Thinking Machines Lab or LM Studio.
