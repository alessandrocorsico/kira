"""`kira check`: verifies the whole chain before a long benchmark run."""

from __future__ import annotations

from typing import Callable

from .config import Config
from .kube import Kubectl, KubeError, ensure_admin_context
from .llm import LLM, effort_problem, lmstudio_reasoning_settings

NODE_TOOL = {
    "type": "function",
    "function": {
        "name": "get_node_count",
        "description": "Return how many nodes a Kubernetes cluster has.",
        "parameters": {"type": "object", "properties": {"cluster": {"type": "string"}}, "required": ["cluster"]},
    },
}

PUZZLE = (
    "A pod restarts every 40 seconds. Its liveness probe has initialDelaySeconds=10, periodSeconds=10 and "
    "failureThreshold=3. Is the liveness probe a plausible cause? Answer yes or no and one short sentence."
)


def run_check(cfg: Config, say: Callable[[str], None], effort: str = "high") -> bool:
    """`effort` is the reasoning setting the benchmark will use for this model."""
    ok = True

    def result(passed: bool, label: str, detail: str = "") -> None:
        nonlocal ok
        ok &= passed
        say(f"[{'OK' if passed else 'FAIL'}] {label}" + (f" - {detail}" if detail else ""))

    # 1. Cluster (admin identity)
    admin = Kubectl(context=cfg.admin_context)
    try:
        ensure_admin_context(admin)
        nodes = admin.run(["get", "nodes", "--no-headers"])
        ready = nodes.ok and " Ready" in nodes.stdout
        result(ready, f"cluster context {cfg.admin_context}", nodes.stdout.strip() or nodes.text)
    except KubeError as exc:
        result(False, "cluster", str(exc))

    # 2. Reader identity is read-only
    reader = Kubectl(kubeconfig=str(cfg.reader_kubeconfig))
    if not cfg.reader_kubeconfig.exists():
        result(False, "reader kubeconfig", f"{cfg.reader_kubeconfig} missing: run `make rbac`")
    else:
        can = lambda *a: reader.run(["auth", "can-i", *a]).stdout.strip()  # noqa: E731
        result(can("list", "pods", "-A") == "yes", "reader can list pods")
        result(can("get", "pods/log", "-A") == "yes", "reader can read logs")
        result(can("get", "secrets", "-A") == "no", "reader CANNOT read secrets")
        result(can("delete", "pods", "-A") == "no", "reader CANNOT delete pods")
        result(can("patch", "deployments", "-A") == "no", "reader CANNOT patch deployments")

    # 3. LM Studio
    llm = LLM(cfg.base_url, cfg.model, cfg.api_key, timeout_s=300)
    try:
        models = llm.list_models()
    except Exception as exc:
        result(False, f"LM Studio server at {cfg.base_url}", f"{exc}. Start it: LM Studio > Developer > Start server")
        return False
    if cfg.model not in models:
        result(False, f"model '{cfg.model}' loaded/available",
               f"server lists: {', '.join(models) or 'nothing'}. Set KIRA_MODEL to the right id.")
        return False
    result(True, f"model '{cfg.model}' available")

    # The levels differ per model (low/medium/xhigh, or only thinking on/off, which the API
    # cannot send), and LM Studio silently replaces one the model does not have. Compare
    # `effort` with the lowest level the model offers and the API accepts.
    supported = lmstudio_reasoning_settings(cfg.model)
    baseline = next((e for e in ("low", "minimal") if supported is None or e in supported), None)

    # 4. Tool calling (at the cheapest level, to keep the check short)
    try:
        reply = llm.chat(
            [{"role": "user", "content": "How many nodes does the cluster 'kira' have? Use the tool."}],
            [NODE_TOOL],
            effort=baseline or "default",
        )
        called = any(tc["function"]["name"] == "get_node_count" for tc in reply.tool_calls)
        result(called, "tool calling", f"{reply.seconds:.1f}s" if called else f"no tool call, got: {reply.content[:120]!r}")
    except Exception as exc:
        result(False, "tool calling", str(exc))

    # 5. The requested reasoning_effort exists for this model and changes its behaviour
    if supported is None:
        say(f"[WARN] reasoning settings of '{cfg.model}' unknown (no LM Studio hub definition): after a run, "
            "search the LM Studio server log for 'Falling back to reasoning setting'")
    problem = effort_problem(effort, supported)
    if problem:
        result(False, f"reasoning_effort '{effort}'", problem)
    elif baseline is None or effort == baseline:
        # Nothing lower to compare with (e.g. a model with only thinking on/off): at least
        # show that this setting makes the model reason.
        try:
            only = llm.chat([{"role": "user", "content": PUZZLE}], None, effort=effort)
            thinks = only.reasoning_tokens > 0
            say(f"[{'OK' if thinks else 'WARN'}] reasoning_effort '{effort}' - no lower level to compare with; "
                f"reasoning tokens {only.reasoning_tokens} of {only.completion_tokens}"
                + ("" if thinks else ": thinking looks OFF for this model"))
        except Exception as exc:
            if type(exc).__name__ == "APITimeoutError":
                say(f"[OK] reasoning_effort '{effort}' - still thinking after {llm.timeout_s}s: expect long agent steps")
            else:
                result(False, f"reasoning_effort '{effort}'", str(exc))
    else:
        if supported:
            result(True, f"reasoning_effort '{effort}' is a setting of this model", ", ".join(supported))
        try:
            low = llm.chat([{"role": "user", "content": PUZZLE}], None, effort=baseline)
        except Exception as exc:
            result(False, f"reasoning_effort '{baseline}'", str(exc))
        else:
            try:
                high = llm.chat([{"role": "user", "content": PUZZLE}], None, effort=effort)
            except Exception as exc:
                if type(exc).__name__ == "APITimeoutError":
                    # The low level answered and this one is still thinking: the setting clearly
                    # has an effect. Not a failure, but agent steps at this level can be long.
                    say(f"[OK] reasoning_effort changes behaviour - '{baseline}' answered in {low.seconds:.0f}s, "
                        f"'{effort}' was still thinking after {llm.timeout_s}s: expect long agent steps")
                else:
                    result(False, f"reasoning_effort '{effort}'", str(exc))
            else:
                detail = (f"completion tokens {baseline}={low.completion_tokens} {effort}={high.completion_tokens} | "
                          f"output speed ~{high.completion_tokens / max(high.seconds, 0.001):.0f} tok/s")
                honoured = high.completion_tokens > low.completion_tokens * 1.3
                say(f"[{'OK' if honoured else 'WARN'}] reasoning_effort changes behaviour - {detail}")
                if not honoured:
                    say("       The effort levels may be ignored by this LM Studio/model build: comparisons across "
                        "efforts would be meaningless. Update LM Studio, or benchmark a single effort.")

    say("")
    say("All checks passed." if ok else "Some checks failed: fix them before running the benchmark.")
    return ok
