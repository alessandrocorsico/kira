"""Reasoning settings per model: LM Studio silently replaces an unsupported effort,
so KIRA must refuse it instead of recording a wrong label."""

from pathlib import Path

from kira.cli import _effort_problems
from kira.llm import effort_problem, lmstudio_reasoning_settings

# Shapes of LM Studio hub definitions (~/.lmstudio/hub/models/<id>/model.yaml).
LEVELS_AND_TOGGLE = """
model: example/levels-and-toggle
customFields:
  - key: reasoningEffort
    type: select
    defaultValue: xhigh
    options:
      - value: xhigh
      - value: medium
      - value: low
  - key: enableThinking
    type: boolean
    defaultValue: true
"""
TOGGLE_ONLY = """
customFields:
  - key: enableThinking
    type: boolean
    defaultValue: true
"""
LEVELS_ONLY = """
customFields:
  - key: reasoningEffort
    type: select
    defaultValue: high
    options:
      - value: none
      - value: low
      - value: high
      - value: xhigh
"""


def _hub(home: Path, model_id: str, text: str) -> Path:
    folder = home / "hub" / "models" / model_id
    folder.mkdir(parents=True)
    (folder / "model.yaml").write_text(text)
    return home


def test_reads_levels_and_thinking_toggle(tmp_path):
    home = _hub(tmp_path, "pub/both", LEVELS_AND_TOGGLE)
    expected = ["xhigh", "medium", "low", "on", "off"]
    assert lmstudio_reasoning_settings("pub/both", home) == expected
    assert lmstudio_reasoning_settings("pub/both@4bit", home) == expected  # variant suffix ignored


def test_thinking_toggle_only(tmp_path):
    home = _hub(tmp_path, "pub/toggle", TOGGLE_ONLY)
    assert lmstudio_reasoning_settings("pub/toggle", home) == ["on", "off"]


def test_unknown_model_or_unsafe_id(tmp_path):
    assert lmstudio_reasoning_settings("pub/missing", tmp_path) is None
    assert lmstudio_reasoning_settings("../etc", tmp_path) is None
    _hub(tmp_path, "pub/broken", "customFields: [")
    assert lmstudio_reasoning_settings("pub/broken", tmp_path) is None


def test_effort_problem():
    both = ["xhigh", "medium", "low", "on", "off"]
    assert "xhigh" in effort_problem("high", both)  # names what the model offers
    assert "'on'" not in effort_problem("high", both)  # and only what the API can send
    assert "default" in effort_problem("high", ["on", "off"])  # nothing sendable: use default
    assert effort_problem("xhigh", both) is None
    assert effort_problem("default", both) is None  # nothing is sent
    assert effort_problem("default", ["on", "off"]) is None
    assert effort_problem("high", None) is None  # unknown: check warns, bench cannot judge


def test_effort_problem_rejects_values_the_api_refuses():
    # LM Studio answers HTTP 400 for anything outside the OpenAI set, even a model's own setting.
    for value in ("on", "off", "True", "max"):
        problem = effort_problem(value, ["xhigh", "medium", "low", "on", "off"])
        assert problem and "rejected by LM Studio's API" in problem
    assert effort_problem("on", None)  # refused even when the model is unknown


def test_bench_refuses_efforts_a_model_does_not_have(tmp_path, monkeypatch):
    _hub(tmp_path, "pub/both", LEVELS_AND_TOGGLE)
    _hub(tmp_path, "pub/levels", LEVELS_ONLY)
    _hub(tmp_path, "pub/toggle", TOGGLE_ONLY)
    monkeypatch.setenv("KIRA_LMSTUDIO_HOME", str(tmp_path))
    ok = [("pub/levels", ["high"]), ("pub/both", ["xhigh"]), ("pub/toggle", ["default"])]
    assert _effort_problems(ok) == []
    problems = _effort_problems([("pub/both", ["high"]), ("pub/toggle", ["on"])])
    assert [p.split(":")[0] for p in problems] == ["pub/both", "pub/toggle"]
