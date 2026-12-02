"""OpenAI-compatible client for LM Studio's local server (default http://localhost:1234/v1).

`reasoning_effort` is sent as a top-level field of /v1/chat/completions
(supported by LM Studio >= 0.4.8). The accepted values differ per model, and LM
Studio silently replaces an unsupported one with the model's default (its server
log says "Falling back to reasoning setting 'on'"). Run `kira check --effort <e>`
to confirm the level exists for the loaded model and changes its behaviour."""

from __future__ import annotations

import os
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


def lmstudio_reasoning_settings(model_id: str, lmstudio_home: str | Path | None = None) -> list[str] | None:
    """Reasoning settings LM Studio accepts for this model, read from its hub definition
    (~/.lmstudio/hub/models/<publisher>/<name>/model.yaml), or None when unknown.

    A select field `reasoningEffort` lists the levels (e.g. low/medium/xhigh); a boolean
    `enableThinking` adds "on" and "off" (some models offer only those two)."""
    name = model_id.split("@", 1)[0]  # drop a variant suffix such as "@4bit"
    if not name or ".." in name.split("/"):
        return None
    home = Path(lmstudio_home or os.environ.get("KIRA_LMSTUDIO_HOME") or Path.home() / ".lmstudio")
    try:
        doc = yaml.safe_load((home / "hub" / "models" / name / "model.yaml").read_text()) or {}
    except (OSError, yaml.YAMLError):
        return None
    settings: list[str] = []
    for item in doc.get("customFields") or []:
        if not isinstance(item, dict):
            continue
        if item.get("key") == "reasoningEffort":
            settings += [str(o["value"]) for o in item.get("options") or [] if isinstance(o, dict) and "value" in o]
        elif item.get("key") == "enableThinking":
            settings += ["on", "off"]
    return settings or None


# The only values LM Studio's /v1/chat/completions accepts for `reasoning_effort` (the
# OpenAI set): anything else is rejected with HTTP 400. A model's own "on"/"off" settings
# are never sent; for a model that has only those, `default` sends nothing and LM Studio
# applies the model's default (thinking on).
API_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh")


def effort_problem(effort: str, supported: list[str] | None) -> str | None:
    """Why `effort` would not be used as asked for a model with these settings, or None.

    `default` sends no reasoning_effort at all, so it is always what the model gets.
    A value outside API_EFFORTS fails every request. With unknown settings only the API
    rule can be checked: `kira check` warns about the rest."""
    if effort == "default":
        return None
    if effort not in API_EFFORTS:
        return (f"reasoning effort '{effort}' is rejected by LM Studio's API (it accepts {', '.join(API_EFFORTS)}); "
                "use `default` to send nothing and get the model's default, e.g. thinking on")
    if supported is None or effort in supported:
        return None
    levels = [s for s in supported if s in API_EFFORTS]
    offers = ", ".join(levels) if levels else "no level that can be sent: use `default`"
    return (f"reasoning effort '{effort}' is not a setting of this model (it offers: {offers}); "
            "LM Studio would silently use the model's default instead")


@dataclass
class LLMReply:
    content: str
    tool_calls: list[dict[str, Any]]
    reasoning: str
    usage: dict[str, Any]
    seconds: float
    finish_reason: str | None = None

    @property
    def completion_tokens(self) -> int:
        return int(self.usage.get("completion_tokens") or 0)

    @property
    def prompt_tokens(self) -> int:
        return int(self.usage.get("prompt_tokens") or 0)

    @property
    def reasoning_tokens(self) -> int:
        details = self.usage.get("completion_tokens_details") or {}
        return int(details.get("reasoning_tokens") or 0)


@dataclass
class LLM:
    base_url: str
    model: str
    api_key: str = "lm-studio"
    timeout_s: int = 900
    _client: Any = field(default=None, init=False, repr=False)

    @property
    def client(self):
        if self._client is None:
            from openai import OpenAI

            self._client = OpenAI(base_url=self.base_url, api_key=self.api_key, timeout=self.timeout_s, max_retries=0)
        return self._client

    def list_models(self) -> list[str]:
        return [m.id for m in self.client.models.list().data]

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None, effort: str | None) -> LLMReply:
        kwargs: dict[str, Any] = {"model": self.model, "messages": messages}
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"
        if effort and effort != "default":
            kwargs["extra_body"] = {"reasoning_effort": effort}
        start = time.perf_counter()
        resp = self.client.chat.completions.create(**kwargs)
        seconds = time.perf_counter() - start

        choice = resp.choices[0]
        msg = choice.message
        extra = getattr(msg, "model_extra", None) or {}
        reasoning = getattr(msg, "reasoning_content", None) or extra.get("reasoning_content") or extra.get("reasoning") or ""
        tool_calls = []
        for tc in msg.tool_calls or []:
            tool_calls.append(
                {
                    "id": tc.id or f"call_{uuid.uuid4().hex[:12]}",
                    "type": "function",
                    "function": {"name": tc.function.name, "arguments": tc.function.arguments or "{}"},
                }
            )
        usage = resp.usage.model_dump() if resp.usage else {}
        return LLMReply(
            content=msg.content or "",
            tool_calls=tool_calls,
            reasoning=reasoning if isinstance(reasoning, str) else str(reasoning),
            usage=usage,
            seconds=seconds,
            finish_reason=choice.finish_reason,
        )
