"""Deterministic grading. No LLM-as-judge: a diagnosis is correct only when
  1. the category matches, AND
  2. root_cause/evidence mention the scenario-specific detail (e.g. the wrong tag,
     the missing ConfigMap name, the bad port).
With --verify-fix the proposed fix is also applied and must make the workload healthy."""

from __future__ import annotations

from typing import Any

from .scenarios import Scenario


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return " ".join(_as_text(v) for v in value)
    return str(value)


def grade(scenario: Scenario, diagnosis: dict[str, Any] | None) -> dict[str, Any]:
    if not diagnosis:
        return {"category_ok": False, "evidence_ok": False, "diagnosis_ok": False, "matched_evidence": None}
    category_ok = diagnosis.get("category") == scenario.category
    haystack = (_as_text(diagnosis.get("root_cause")) + " " + _as_text(diagnosis.get("evidence"))).lower()
    matched = next((tok for tok in scenario.evidence_any if tok.lower() in haystack), None)
    evidence_ok = matched is not None
    return {
        "category_ok": category_ok,
        "evidence_ok": evidence_ok,
        "diagnosis_ok": category_ok and evidence_ok,
        "matched_evidence": matched,
    }
