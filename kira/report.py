"""Turn results/<run>/runs.jsonl into REPORT.md and chart.png."""

from __future__ import annotations

import json
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any

EFFORT_ORDER = ["none", "minimal", "low", "medium", "high", "default"]

# Chart styling (single-hue small multiples; text in neutral inks).
INK = "#191919"
INK_2 = "#666666"
GRID = "#e6e6e6"
BAR = "#257de0"


def load_runs(run_dir: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    meta = json.loads((run_dir / "meta.json").read_text()) if (run_dir / "meta.json").exists() else {}
    runs = [json.loads(line) for line in (run_dir / "runs.jsonl").read_text().splitlines() if line.strip()]
    return meta, runs


def _median(values: list[float]) -> float | None:
    values = [v for v in values if v is not None]
    return statistics.median(values) if values else None


def _mean(values: list[float]) -> float | None:
    values = [v for v in values if v]
    return statistics.fmean(values) if values else None


def _fmt(value: float | None, digits: int = 0, suffix: str = "") -> str:
    return "-" if value is None else f"{value:.{digits}f}{suffix}"


def summarize(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_effort: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in runs:
        if not r.get("skipped"):
            by_effort[r["effort"]].append(r)
    rows = []
    for effort in sorted(by_effort, key=lambda e: EFFORT_ORDER.index(e) if e in EFFORT_ORDER else 99):
        rs = by_effort[effort]
        n = len(rs)
        fix_runs = [r for r in rs if "fix_ok" in r]
        rows.append(
            {
                "effort": effort,
                "runs": n,
                "diagnosis_ok": sum(bool(r.get("diagnosis_ok")) for r in rs),
                "category_ok": sum(bool(r.get("category_ok")) for r in rs),
                "fix_runs": len(fix_runs),
                "fix_ok": sum(bool(r.get("fix_ok")) for r in fix_runs),
                "median_wall_s": _median([r.get("wall_s") for r in rs]),
                "median_tool_calls": _median([r.get("tool_calls") for r in rs]),
                "median_completion_tokens": _median([r.get("completion_tokens") for r in rs]),
                "mean_output_tok_s": _mean([r.get("output_tok_s") for r in rs]),
                "max_prompt_tokens": max((r.get("prompt_tokens_max") or 0) for r in rs),
                "errors": sum(bool(r.get("error")) for r in rs),
            }
        )
    return rows


def _pct(k: int, n: int) -> str:
    return f"{k}/{n} ({100 * k / n:.0f}%)" if n else "-"


def render_markdown(meta: dict[str, Any], runs: list[dict[str, Any]], rows: list[dict[str, Any]]) -> str:
    host = meta.get("host", {})
    lines = [
        "# KIRA benchmark report",
        "",
        f"- **Model:** `{meta.get('model', '?')}` {meta.get('model_label', '')}".rstrip(),
        f"- **Host:** {host.get('cpu') or host.get('machine', '?')}, {host.get('memory_gb') or '?'} GB RAM, {host.get('system', '')} {host.get('release', '')}",
        f"- **Kubernetes:** {meta.get('kubernetes', '?')} (kind)",
        f"- **Run:** {meta.get('timestamp', '?')} | scenarios: {len(meta.get('scenarios', []))} | "
        f"repeats: {meta.get('repeats', '?')} | max steps: {meta.get('max_steps', '?')} | fix verification: "
        f"{'on' if meta.get('verify_fix') else 'off'}",
        "",
        "Everything ran locally: the model in LM Studio, the cluster in kind. The agent used read-only tools "
        "(RBAC `view`, no Secrets). A diagnosis counts as correct only if the category matches **and** the "
        "scenario-specific detail is named; a fix counts only if, once applied, the workload becomes healthy.",
        "",
        "## Summary by reasoning effort",
        "",
        "| Effort | Correct diagnosis | Category only | Fix verified | Median time | Median tool calls | Median output tokens | Output speed | Max prompt |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| {r['effort']} | **{_pct(r['diagnosis_ok'], r['runs'])}** | {_pct(r['category_ok'], r['runs'])} | "
            f"{_pct(r['fix_ok'], r['fix_runs']) if r['fix_runs'] else 'n/a'} | {_fmt(r['median_wall_s'], 0, ' s')} | "
            f"{_fmt(r['median_tool_calls'])} | {_fmt(r['median_completion_tokens'])} | "
            f"{_fmt(r['mean_output_tok_s'], 0, ' tok/s')} | {r['max_prompt_tokens']} |"
        )
    lines += [
        "",
        "_Output speed = completion tokens / time spent in LLM calls (prompt processing included)._",
        "",
        "## Per scenario",
        "",
    ]
    efforts = [r["effort"] for r in rows]
    lines.append("| Scenario | " + " | ".join(efforts) + " |")
    lines.append("|---|" + "---|" * len(efforts))
    cells: dict[tuple[str, str], list[str]] = defaultdict(list)
    titles: dict[str, str] = {}
    for r in runs:
        titles[r["scenario"]] = r.get("title", r["scenario"])
        if r.get("skipped"):
            mark = "skip"
        else:
            mark = "✅" if r.get("diagnosis_ok") else ("🟡" if r.get("category_ok") else "❌")
            if "fix_ok" in r:
                mark += "🔧" if r["fix_ok"] else ""
        cells[(r["scenario"], r["effort"])].append(mark)
    for sid in sorted(titles):
        lines.append(f"| {sid} {titles[sid]} | " + " | ".join(" ".join(cells[(sid, e)]) or "-" for e in efforts) + " |")
    lines += [
        "",
        "✅ correct diagnosis · 🟡 right category, specific cause not named · ❌ wrong · 🔧 fix verified on the cluster",
        "",
        "## Misses",
        "",
    ]
    misses = [r for r in runs if not r.get("skipped") and not r.get("diagnosis_ok")]
    if not misses:
        lines.append("None.")
    for r in misses:
        lines.append(
            f"- **{r['scenario']}** ({r['effort']}, run {r.get('repeat')}): expected `{r.get('expected_category')}`, "
            f"got `{r.get('predicted_category')}`. {(r.get('root_cause') or r.get('error') or '')[:300]}"
        )
    lines.append("")
    return "\n".join(lines)


def render_chart(rows: list[dict[str, Any]], path: Path, title: str) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    efforts = [r["effort"] for r in rows]
    acc = [100 * r["diagnosis_ok"] / r["runs"] if r["runs"] else 0 for r in rows]
    fix = [100 * r["fix_ok"] / r["fix_runs"] if r["fix_runs"] else None for r in rows]
    time_s = [r["median_wall_s"] or 0 for r in rows]

    panels = [("Correct diagnosis", acc, "%", 108)]
    if any(v is not None for v in fix):
        panels.append(("Fix verified on cluster", [v or 0 for v in fix], "%", 108))
    panels.append(("Median time per incident", time_s, "s", None))

    fig, axes = plt.subplots(1, len(panels), figsize=(4.2 * len(panels), 4.2), dpi=200)
    if len(panels) == 1:
        axes = [axes]
    for ax, (label, values, unit, ymax) in zip(axes, panels):
        bars = ax.bar(efforts, values, color=BAR, width=0.55, edgecolor="white", linewidth=2)
        ax.set_title(label, color=INK, fontsize=12, loc="left", pad=10)
        ax.set_ylim(0, ymax if ymax else max(values + [1]) * 1.2)
        ax.yaxis.grid(True, color=GRID, linewidth=0.8)
        ax.set_axisbelow(True)
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.spines["bottom"].set_color(INK_2)
        ax.tick_params(colors=INK_2, length=0)
        ax.set_xlabel("reasoning effort", color=INK_2, fontsize=9)
        for bar, v in zip(bars, values):
            ax.annotate(f"{v:.0f}{unit}", (bar.get_x() + bar.get_width() / 2, bar.get_height()),
                        ha="center", va="bottom", xytext=(0, 4), textcoords="offset points", color=INK, fontsize=10)
    fig.suptitle(title, color=INK, fontsize=13, x=0.01, ha="left")
    fig.tight_layout(rect=(0, 0, 1, 0.93))
    fig.savefig(path, facecolor="white")
    plt.close(fig)


def build_report(run_dir: Path) -> Path:
    meta, runs = load_runs(run_dir)
    rows = summarize(runs)
    report = run_dir / "REPORT.md"
    report.write_text(render_markdown(meta, runs, rows))
    if rows:
        n = len(meta.get("scenarios", [])) or len({r["scenario"] for r in runs})
        title = f"{meta.get('model', 'model')} - {n} Kubernetes incidents, 100% local"
        render_chart(rows, run_dir / "chart.png", title)
    return report
