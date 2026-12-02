"""Scenario catalogue. Each scenario lives in scenarios/<id>-<slug>/ with:

  scenario.yaml  metadata + grading rules (never shown to the agent)
  broken.yaml    manifests that reproduce the incident
  fix.yaml       reference fix, used by `kira selftest` to prove the scenario is solvable
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

# The diagnosis categories offered to the agent. Kept generic on purpose: the
# category alone is not enough to pass, the agent must also name the specific
# evidence (see `evidence_any`) and, with --verify-fix, produce a working fix.
CATEGORIES: dict[str, str] = {
    "image_pull_error": "the container image cannot be pulled (wrong name/tag, registry, credentials)",
    "oom_killed": "the container is killed for exceeding its memory limit",
    "app_startup_error": "the application itself exits at startup (bad config, missing env var, bad command)",
    "missing_config_reference": "a referenced ConfigMap or Secret (or a key in it) does not exist",
    "liveness_probe_misconfigured": "the liveness probe is wrong and kills a healthy container",
    "readiness_probe_misconfigured": "the readiness probe is wrong, so a working pod is never Ready",
    "insufficient_cluster_resources": "requests exceed what any node can provide, so pods stay Pending",
    "storage_provisioning": "a PersistentVolumeClaim cannot be bound or provisioned",
    "service_selector_mismatch": "a Service selector matches no pods, so it has no endpoints",
    "service_port_mismatch": "a Service port/targetPort does not match the port the container listens on",
    "network_policy_blocking": "a NetworkPolicy drops traffic that should be allowed",
    "scheduling_constraint_unsatisfiable": "nodeSelector/affinity/taints that no node satisfies",
    "other": "none of the above",
}


@dataclass
class Scenario:
    id: str
    slug: str
    path: Path
    title: str
    summary: str
    category: str
    evidence_any: list[str]
    settle_seconds: int
    verify: dict[str, Any] = field(default_factory=dict)

    @property
    def namespace(self) -> str:
        return f"kira-{self.id}"

    @property
    def broken_path(self) -> Path:
        return self.path / "broken.yaml"

    @property
    def fix_path(self) -> Path:
        return self.path / "fix.yaml"


def load_scenario(path: Path) -> Scenario:
    meta = yaml.safe_load((path / "scenario.yaml").read_text())
    if meta["category"] not in CATEGORIES:
        raise ValueError(f"{path.name}: unknown category {meta['category']!r}")
    return Scenario(
        id=meta["id"],
        slug=path.name,
        path=path,
        title=meta["title"],
        summary=meta.get("summary", ""),
        category=meta["category"],
        evidence_any=[str(e) for e in meta.get("evidence_any", [])],
        settle_seconds=int(meta.get("settle_seconds", 30)),
        verify=meta.get("verify", {}) or {},
    )


def load_scenarios(root: Path, only: list[str] | None = None, skip: list[str] | None = None) -> list[Scenario]:
    scenarios = [load_scenario(p) for p in sorted(root.iterdir()) if (p / "scenario.yaml").exists()]
    if only:
        wanted = set(only)
        scenarios = [s for s in scenarios if s.id in wanted or s.slug in wanted]
        missing = wanted - {s.id for s in scenarios} - {s.slug for s in scenarios}
        if missing:
            raise ValueError(f"unknown scenario(s): {', '.join(sorted(missing))}")
    if skip:
        drop = set(skip)
        scenarios = [s for s in scenarios if s.id not in drop and s.slug not in drop]
    return scenarios
