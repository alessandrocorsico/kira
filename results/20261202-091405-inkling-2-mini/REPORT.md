# KIRA benchmark report

- **Model:** `thinkingmachines/inkling-2-mini` Inkling 2 Mini · MoE 26.4B (3.4B active) · MLX 4-bit mixed (NVFP4 + MXFP8)
- **Host:** Apple M4 Max, 36 GB RAM, Darwin 25.5.0
- **Kubernetes:** v1.37.0 (kind)
- **Run:** 2026-12-02T09:14:05+01:00 | scenarios: 12 | repeats: 3 | max steps: 15 | fix verification: on

Everything ran locally: the model in LM Studio, the cluster in kind. The agent used read-only tools (RBAC `view`, no Secrets). A diagnosis counts as correct only if the category matches **and** the scenario-specific detail is named; a fix counts only if, once applied, the workload becomes healthy.

## Summary by reasoning effort

| Effort | Correct diagnosis | Category only | Fix verified | Median time | Median tool calls | Median output tokens | Output speed | Max prompt |
|---|---|---|---|---|---|---|---|---|
| high | **36/36 (100%)** | 36/36 (100%) | 36/36 (100%) | 90 s | 11 | 1854 | 22 tok/s | 7372 |

_Output speed = completion tokens / time spent in LLM calls (prompt processing included)._

## Per scenario

| Scenario | high |
|---|---|
| s01 Image tag typo | ✅🔧 ✅🔧 ✅🔧 |
| s02 OOMKilled - memory limit too low | ✅🔧 ✅🔧 ✅🔧 |
| s03 App crashes on a missing environment variable | ✅🔧 ✅🔧 ✅🔧 |
| s04 Referenced ConfigMap does not exist | ✅🔧 ✅🔧 ✅🔧 |
| s05 Liveness probe on the wrong port | ✅🔧 ✅🔧 ✅🔧 |
| s06 Readiness probe on a path that returns 404 | ✅🔧 ✅🔧 ✅🔧 |
| s07 CPU request larger than any node | ✅🔧 ✅🔧 ✅🔧 |
| s08 PVC requests a StorageClass that does not exist | ✅🔧 ✅🔧 ✅🔧 |
| s09 Service selector matches no pods | ✅🔧 ✅🔧 ✅🔧 |
| s10 Default-deny NetworkPolicy blocks service-to-service traffic | ✅🔧 ✅🔧 ✅🔧 |
| s11 Service targetPort does not match the container port | ✅🔧 ✅🔧 ✅🔧 |
| s12 nodeSelector that no node satisfies | ✅🔧 ✅🔧 ✅🔧 |

✅ correct diagnosis · 🟡 right category, specific cause not named · ❌ wrong · 🔧 fix verified on the cluster

## Misses

None.
