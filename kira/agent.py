"""The investigation loop: the model calls read-only tools until it submits a diagnosis."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from .llm import LLMReply
from .scenarios import CATEGORIES

SYSTEM_PROMPT = """You are KIRA, an on-call SRE agent investigating a Kubernetes incident.

How to work:
- You only have read-only tools. Every claim must be backed by tool output you have seen.
- Start broad (pods, events), then drill into the objects that look wrong.
- The object showing the symptom is not always the cause: follow the chain
  (Deployment -> Pod -> Service -> endpoints -> NetworkPolicy, PVC -> StorageClass,
  scheduling constraints vs nodes, referenced ConfigMaps, container logs).
- Be efficient: do not repeat a call you have already made.

When you are confident, call submit_diagnosis exactly once:
- category: the best matching category.
- root_cause: name the exact object and the exact field/value that is wrong.
- evidence: short quotes from tool output.
- fix_manifests: COMPLETE, apply-able YAML for every object to create or change, in the
  incident namespace. Fetch the current object with output=yaml and change only what is
  needed. Remove status and server-generated metadata. Prefer the minimal fix.
"""

USER_PROMPT = (
    "ALERT [{namespace}]: workloads in namespace '{namespace}' are unhealthy and users report errors. "
    "Investigate and submit your diagnosis."
)

NUDGE = "Continue the investigation with the tools, or call submit_diagnosis if you are confident."
LAST_CALL = "You are almost out of steps: call submit_diagnosis now with your best diagnosis."


class ChatModel(Protocol):
    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None, effort: str | None) -> LLMReply: ...


class Executor(Protocol):
    def execute(self, name: str, args: dict[str, Any]) -> str: ...


@dataclass
class AgentRun:
    diagnosis: dict[str, Any] | None = None
    steps: int = 0
    tool_calls: int = 0
    invalid_tool_calls: int = 0
    nudges: int = 0
    llm_seconds: float = 0.0
    wall_seconds: float = 0.0
    prompt_tokens_max: int = 0
    completion_tokens: int = 0
    reasoning_tokens: int = 0
    error: str | None = None
    trace: list[dict[str, Any]] = field(default_factory=list)

    @property
    def output_tokens_per_s(self) -> float:
        return self.completion_tokens / self.llm_seconds if self.llm_seconds else 0.0


def validate_diagnosis(args: dict[str, Any]) -> str | None:
    if args.get("category") not in CATEGORIES:
        return f"category must be one of: {', '.join(CATEGORIES)}"
    if not str(args.get("root_cause", "")).strip():
        return "root_cause is required"
    if not isinstance(args.get("fix_manifests", ""), str):
        return "fix_manifests must be a YAML string"
    return None


def run_agent(
    model: ChatModel,
    executor: Executor,
    tools: list[dict[str, Any]],
    namespace: str,
    effort: str | None,
    max_steps: int = 15,
    on_event: Callable[[str, dict[str, Any]], None] | None = None,
) -> AgentRun:
    emit = on_event or (lambda kind, data: None)
    run = AgentRun()
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": USER_PROMPT.format(namespace=namespace)},
    ]
    started = time.perf_counter()
    try:
        for step in range(1, max_steps + 1):
            run.steps = step
            if step == max_steps and run.diagnosis is None:
                messages.append({"role": "user", "content": LAST_CALL})
            reply = model.chat(messages, tools, effort)
            run.llm_seconds += reply.seconds
            run.completion_tokens += reply.completion_tokens
            run.reasoning_tokens += reply.reasoning_tokens
            run.prompt_tokens_max = max(run.prompt_tokens_max, reply.prompt_tokens)
            run.trace.append(
                {
                    "step": step,
                    "type": "llm",
                    "seconds": round(reply.seconds, 2),
                    "usage": reply.usage,
                    "reasoning": reply.reasoning,
                    "content": reply.content,
                    "tool_calls": reply.tool_calls,
                }
            )
            emit("llm", {"step": step, "reply": reply})

            assistant: dict[str, Any] = {"role": "assistant", "content": reply.content or ""}
            if reply.tool_calls:
                assistant["tool_calls"] = reply.tool_calls
            messages.append(assistant)

            if not reply.tool_calls:
                run.nudges += 1
                if run.nudges > 3:
                    run.error = "model stopped calling tools without submitting a diagnosis"
                    break
                messages.append({"role": "user", "content": NUDGE})
                continue

            for call in reply.tool_calls:
                name = call["function"]["name"]
                run.tool_calls += 1
                try:
                    args = json.loads(call["function"]["arguments"] or "{}")
                    if not isinstance(args, dict):
                        raise ValueError("arguments must be a JSON object")
                except (json.JSONDecodeError, ValueError) as exc:
                    run.invalid_tool_calls += 1
                    output = f"ERROR: invalid JSON arguments ({exc}). Retry with a valid JSON object."
                    args = {}
                else:
                    if name == "submit_diagnosis":
                        problem = validate_diagnosis(args)
                        if problem:
                            run.invalid_tool_calls += 1
                            output = f"ERROR: {problem}. Call submit_diagnosis again."
                        elif run.diagnosis is None:
                            run.diagnosis = args
                            output = "Diagnosis received."
                        else:
                            output = "Diagnosis already received; ignoring."
                    else:
                        t0 = time.perf_counter()
                        output = executor.execute(name, args)
                        if output.startswith("ERROR: unknown tool") or output.startswith("ERROR: invalid"):
                            run.invalid_tool_calls += 1
                        run.trace.append(
                            {"step": step, "type": "tool", "name": name, "args": args,
                             "seconds": round(time.perf_counter() - t0, 2), "output": output}
                        )
                messages.append({"role": "tool", "tool_call_id": call["id"], "content": output})
                emit("tool", {"step": step, "name": name, "args": args, "output": output})
            if run.diagnosis is not None:
                break
        else:
            if run.diagnosis is None:
                run.error = f"no diagnosis within {max_steps} steps"
    except Exception as exc:  # surface LLM/server errors (e.g. context overflow) in the results
        run.error = f"{type(exc).__name__}: {exc}"
    run.wall_seconds = time.perf_counter() - started
    return run
