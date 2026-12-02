import json

from kira.compare import build_comparison, load_models_file
from kira.live import as_command


def _run_dir(root, name, model, label, runs):
    d = root / name
    d.mkdir()
    (d / "meta.json").write_text(json.dumps({"model": model, "model_label": label, "repeats": 1, "scenarios": ["s01", "s02"]}))
    (d / "runs.jsonl").write_text("\n".join(json.dumps(r) for r in runs))
    return d


def test_models_file(tmp_path):
    f = tmp_path / "m.yaml"
    f.write_text("models:\n  - id: a/b\n    label: 'B · x'\n    efforts: [high]\n  - id: c\n")
    specs = load_models_file(f)
    assert specs[0].efforts == ["high"] and specs[1].efforts == ["default"]


def test_comparison(tmp_path):
    base = {"title": "T", "category_ok": True}
    a = _run_dir(tmp_path, "20260101-a", "tm/inkling-2-mini", "Inkling 2 Mini · MoE", [
        {**base, "scenario": "s01", "effort": "high", "diagnosis_ok": True, "fix_ok": True, "wall_s": 40, "tool_calls": 5, "output_tok_s": 70},
        {**base, "scenario": "s02", "effort": "high", "diagnosis_ok": True, "fix_ok": False, "wall_s": 50, "tool_calls": 6, "output_tok_s": 70},
    ])
    b = _run_dir(tmp_path, "20260101-b", "qwen/qwen3.8-27b", "Qwen3.8 27B · dense", [
        {**base, "scenario": "s01", "effort": "default", "diagnosis_ok": True, "fix_ok": True, "wall_s": 150, "tool_calls": 4, "output_tok_s": 20},
        {**base, "scenario": "s02", "effort": "default", "diagnosis_ok": False, "fix_ok": False, "wall_s": 170, "tool_calls": 4, "output_tok_s": 20},
    ])
    out = build_comparison([a, b], tmp_path)
    md = (out / "COMPARE.md").read_text()
    assert "| Inkling 2 Mini · MoE | high | **2/2 (100%)** | 1/2 (50%) |" in md
    assert "| s02 T | 1/1 | 0/1 |" in md
    assert (out / "compare.png").stat().st_size > 10_000


def test_as_command():
    assert as_command("kubectl_logs", {"pod": "p", "namespace": "n", "previous": True}) == "kubectl logs p -n n --previous"
    assert as_command("kubectl_get", {"resource": "svc", "name": "x", "output": "yaml"}) == "kubectl get svc x -o yaml"
