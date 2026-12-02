"""Runtime configuration. Every value can be overridden with an environment variable
or a CLI flag; the defaults match the setup described in docs/SETUP-MAC.it.md."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _env(name: str, default: str) -> str:
    value = os.environ.get(name)
    return value if value not in (None, "") else default


@dataclass
class Config:
    # LLM (LM Studio OpenAI-compatible server)
    base_url: str = field(default_factory=lambda: _env("KIRA_BASE_URL", "http://localhost:1234/v1"))
    model: str = field(default_factory=lambda: _env("KIRA_MODEL", "thinkingmachines/inkling-2-mini"))
    api_key: str = field(default_factory=lambda: _env("KIRA_API_KEY", "lm-studio"))
    llm_timeout_s: int = field(default_factory=lambda: int(_env("KIRA_LLM_TIMEOUT", "900")))
    # Free-text label recorded in results (e.g. "Q4_K_M, ctx 32768"); LM Studio's API
    # does not expose the quantization, so we ask the user to state it.
    model_label: str = field(default_factory=lambda: _env("KIRA_MODEL_LABEL", ""))

    # Kubernetes
    # The harness (reset, fix verification) only ever talks to this context:
    # it refuses to run if the context is missing, so it cannot touch a real cluster.
    admin_context: str = field(default_factory=lambda: _env("KIRA_CONTEXT", "kind-kira"))
    # The agent's tools use this kubeconfig (ServiceAccount bound to the read-only
    # "view" ClusterRole). Read-only is enforced by RBAC, not by the prompt.
    reader_kubeconfig: Path = field(
        default_factory=lambda: Path(_env("KIRA_READER_KUBECONFIG", str(REPO_ROOT / ".kira" / "reader.kubeconfig")))
    )

    # Agent
    max_steps: int = field(default_factory=lambda: int(_env("KIRA_MAX_STEPS", "15")))
    tool_output_chars: int = field(default_factory=lambda: int(_env("KIRA_TOOL_OUTPUT_CHARS", "5000")))
    enable_oskar: bool = field(default_factory=lambda: _env("KIRA_ENABLE_OSKAR", "auto") != "off")

    # Paths
    scenarios_dir: Path = REPO_ROOT / "scenarios"
    results_dir: Path = field(default_factory=lambda: Path(_env("KIRA_RESULTS_DIR", str(REPO_ROOT / "results"))))
