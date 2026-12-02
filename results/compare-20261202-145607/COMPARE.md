# KIRA model comparison

Same 12 incidents, same prompt, same read-only tools, same step budget; every model served locally by LM Studio on the same Mac, one at a time. A diagnosis is correct only if the category matches **and** the specific cause is named; a fix counts only if it heals the workload on the cluster.

| Model | Effort | Correct diagnosis | Fix verified | Median time / incident | Median tool calls | Output speed | Runs |
|---|---|---|---|---|---|---|---|
| Gemma 4 26B-A4B · MoE 26B (4B active) · MLX QAT 4bit | default | **33/36 (92%)** | 33/36 (92%) | 45 s | 8 | 63 tok/s | 36 |
| Qwen3.8 27B · dense · MLX 4bit | xhigh | **36/36 (100%)** | 36/36 (100%) | 160 s | 8 | 18 tok/s | 36 |
| Inkling 2 Mini · MoE 26.4B (3.4B active) · MLX 4-bit mixed (NVFP4 + MXFP8) | high | **36/36 (100%)** | 36/36 (100%) | 90 s | 11 | 22 tok/s | 36 |

## Per scenario (correct diagnoses / runs)

| Scenario | Gemma 4 26B-A4B (default) | Qwen3.8 27B (xhigh) | Inkling 2 Mini (high) |
|---|---|---|---|
| s01 Image tag typo | 3/3 | 3/3 | 3/3 |
| s02 OOMKilled - memory limit too low | 3/3 | 3/3 | 3/3 |
| s03 App crashes on a missing environment variable | 2/3 | 3/3 | 3/3 |
| s04 Referenced ConfigMap does not exist | 2/3 | 3/3 | 3/3 |
| s05 Liveness probe on the wrong port | 3/3 | 3/3 | 3/3 |
| s06 Readiness probe on a path that returns 404 | 3/3 | 3/3 | 3/3 |
| s07 CPU request larger than any node | 3/3 | 3/3 | 3/3 |
| s08 PVC requests a StorageClass that does not exist | 3/3 | 3/3 | 3/3 |
| s09 Service selector matches no pods | 3/3 | 3/3 | 3/3 |
| s10 Default-deny NetworkPolicy blocks service-to-service traffic | 2/3 | 3/3 | 3/3 |
| s11 Service targetPort does not match the container port | 3/3 | 3/3 | 3/3 |
| s12 nodeSelector that no node satisfies | 3/3 | 3/3 | 3/3 |

_Output speed = completion tokens / time in LLM calls (prompt processing included). Speed depends on the runtime too (GGUF/llama.cpp vs MLX): compare models in the same format._
