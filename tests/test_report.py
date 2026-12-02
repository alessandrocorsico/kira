import json

from kira.report import build_report


def test_report_and_chart(tmp_path):
    (tmp_path / "meta.json").write_text(json.dumps({"model": "m", "scenarios": ["s01", "s02"], "verify_fix": True}))
    runs = [
        {"scenario": "s01", "title": "A", "effort": "low", "diagnosis_ok": True, "category_ok": True, "fix_ok": True, "wall_s": 30, "tool_calls": 4, "output_tok_s": 60, "completion_tokens": 900},
        {"scenario": "s02", "title": "B", "effort": "low", "diagnosis_ok": False, "category_ok": True, "fix_ok": False, "wall_s": 50, "tool_calls": 6, "output_tok_s": 55, "completion_tokens": 1200, "expected_category": "oom_killed", "predicted_category": "oom_killed", "root_cause": "vague"},
        {"scenario": "s01", "title": "A", "effort": "high", "diagnosis_ok": True, "category_ok": True, "fix_ok": True, "wall_s": 70, "tool_calls": 5, "output_tok_s": 58, "completion_tokens": 3000},
        {"scenario": "s02", "title": "B", "effort": "high", "skipped": True, "error": "not broken"},
    ]
    (tmp_path / "runs.jsonl").write_text("\n".join(json.dumps(r) for r in runs))
    report = build_report(tmp_path).read_text()
    assert "| low | **1/2 (50%)**" in report
    assert "| high | **1/1 (100%)**" in report
    assert (tmp_path / "chart.png").stat().st_size > 10_000
