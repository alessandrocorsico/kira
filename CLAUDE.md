# CLAUDE.md — KIRA

## What this project is

KIRA (Kubernetes Incident Root-cause Analyzer) is a public PoC whose goal is to
show, with reproducible numbers, how well a **small local LLM** (Inkling 2 Mini
in LM Studio) diagnoses and fixes Kubernetes incidents. The deliverables are the
GitHub repo plus a LinkedIn post built on `results/<run>/REPORT.md` and `chart.png`.

Owner: Alessandro (DevOps/Cloud consultant, author of OSKAR). Talk to him in
**Italian**. Code, comments, README and commit messages are in **English**.
The setup guide `docs/SETUP-MAC.it.md` stays in Italian.

## Hard rules (do not break them)

1. **The agent's runtime path uses only the local model.** No cloud LLM APIs in
   `kira/`, not even as a fallback or a judge. Cloud assistants may help *write*
   the code, never take part in a benchmark run.
2. **The agent is read-only by RBAC.** Its tools use `.kira/reader.kubeconfig`
   (ServiceAccount `kira-reader`, ClusterRole `view`). Never give the tools the
   admin identity and never add tools that write.
3. **The harness only talks to the context `kind-kira`** (`ensure_admin_context`).
   Never remove that guard: the user's kubeconfig may contain real clusters.
4. **Fixes go through `parse_fix` → `apply_fix`**: allow-listed kinds, no
   Secrets/RBAC, forced into the scenario namespace. Reference fixes use the same path.
5. **Deterministic grading.** No LLM-as-judge. Changing `evidence_any` or a
   category changes the benchmark: record it in the README and re-run.
6. **No hints to the model.** Object names, namespaces, labels and log lines must
   not give away the root cause. `scenario.yaml` is never shown to the agent.
   `tests/test_scenarios.py` checks a basic version of this.
7. After touching any scenario, `make selftest` must pass on the real cluster.

## Layout

```
kira/
  cli.py        argparse entry point (`uv run kira ...`)
  config.py     env-driven config (KIRA_MODEL, KIRA_BASE_URL, KIRA_MODEL_LABEL, ...)
  llm.py        LM Studio client (OpenAI SDK, reasoning_effort via extra_body)
  agent.py      investigation loop, system prompt, submit_diagnosis validation
  tools.py      tool schemas + ToolExecutor (input validation, truncation, oskar_scan)
  kube.py       kubectl wrapper, YAML cleaning, reset/verify, fix validation + apply
  scenarios.py  scenario loader + CATEGORIES offered to the model
  grader.py     category + evidence grading
  bench.py      benchmark loop, environment metadata, traces
  selftest.py   proves every scenario is broken and solvable (parallel)
  check.py      end-to-end preflight (cluster, RBAC, model, tools, effort)
  report.py     REPORT.md + chart.png (one model)
  compare.py    models file + COMPARE.md + compare.png (several models)
  live.py       screen-recordable output of `kira run`
models.example.yaml   models to compare + fairness rules
scenarios/sNN-slug/{scenario.yaml,broken.yaml,fix.yaml}
cluster/        kind config + reader RBAC
scripts/        make-reader-kubeconfig.sh,
                compare-models.sh (models.yaml, one model at a time in LM Studio -> kira compare);
                make-video.sh (recording -> LinkedIn mp4 + README gif) is local only, gitignored
tests/          unit tests: no cluster, no LLM (fakes)
```

## Commands

```bash
make test                     # unit tests (fast, offline)
make selftest                 # real cluster, no LLM
make check                    # full preflight
make run S=s03 EFFORT=high    # one incident with live output (+ fix verification)
caffeinate -i make bench EFFORTS=low,medium,high REPEATS=1
make report                   # rebuild report of the latest run
uv run kira models            # model ids served by LM Studio
uv run kira bench --models-file models.yaml --repeats 3 --verify-fix
uv run kira compare           # merge latest run of each model
```

The main goal of the PoC is the **multi-model comparison** (Inkling 2 Mini vs
Qwen3.8-27B and other local MoE models). Fairness rules live in `models.example.yaml`:
do not weaken them silently.

## Adding a scenario

1. `scenarios/s13-<slug>/broken.yaml`: neutral names, small requests (`cpu: 10m`),
   `imagePullPolicy: IfNotPresent`, multi-arch images only (the Mac is arm64).
2. `fix.yaml`: minimal reference fix with complete objects.
3. `scenario.yaml`: `category` from `CATEGORIES`, `evidence_any` tokens specific
   enough that only a real diagnosis names them, `settle_seconds`, `verify.rollout`
   (+ `stable_seconds` for restart-type failures).
4. Update the test that expects 12 scenarios, then run `make test && make selftest`.

## Roadmap / ideas (ask before starting)

- Vision scenario: Grafana screenshot + cluster access (the model accepts images).
- Long-context scenario: large log dump with one relevant line.
- Optional "race" video rendered from two traces side by side (real-time proportions).
- LinkedIn assets: GIF of `make run S=s10`, chart, short "where it fails" section.

## Known unknowns (verify on the real setup, then update this file)

- Whether LM Studio honours `reasoning_effort` for this model: `make check` measures it.
- KV-cache memory at 32k vs 64k context on 36 GB: record it in the report label.
- s10 relies on kindnet NetworkPolicy support (kind >= 0.24).
