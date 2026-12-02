"""Multi-model comparison.

Local models are benchmarked one after the other (two ~17 GB models do not fit
in memory together), each into its own results/<ts>-<model>/ directory. This
module defines the models file and merges several run directories into
COMPARE.md + compare.png."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from .report import BAR, GRID, INK, INK_2, _fmt, _pct, load_runs, summarize


@dataclass
class ModelSpec:
    id: str
    label: str = ""
    efforts: list[str] = field(default_factory=lambda: ["default"])


def load_models_file(path: Path) -> list[ModelSpec]:
    data = yaml.safe_load(path.read_text()) or {}
    specs = []
    for item in data.get("models", []):
        if not item.get("id"):
            raise ValueError(f"{path}: every model needs an 'id'")
        efforts = item.get("efforts") or ["default"]
        specs.append(ModelSpec(id=str(item["id"]), label=str(item.get("label", "")), efforts=[str(e) for e in efforts]))
    if not specs:
        raise ValueError(f"{path}: no models listed")
    return specs


def _short(meta: dict[str, Any]) -> str:
    label = meta.get("model_label") or ""
    return label.split("·")[0].strip() if label else str(meta.get("model", "?")).split("/")[-1]


def collect(run_dirs: list[Path]) -> list[dict[str, Any]]:
    """One row per (model, effort) across the given run directories."""
    rows = []
    for run_dir in run_dirs:
        meta, runs = load_runs(run_dir)
        for row in summarize(runs):
            row.update(
                {
                    "model": meta.get("model", "?"),
                    "label": meta.get("model_label", ""),
                    "short": _short(meta),
                    "run_dir": run_dir.name,
                    "warmup_s": meta.get("warmup_s"),
                    "repeats": meta.get("repeats"),
                    "_runs": [r for r in runs if r.get("effort") == row["effort"] and not r.get("skipped")],
                }
            )
            rows.append(row)
    return rows


def render_markdown(rows: list[dict[str, Any]]) -> str:
    n = len({x["scenario"] for r in rows for x in r["_runs"]})
    lines = [
        "# KIRA model comparison",
        "",
        f"Same {n} incidents, same prompt, same read-only tools, same step budget; every model served locally "
        "by LM Studio on the same Mac, one at a time. A diagnosis is correct only if the category matches **and** "
        "the specific cause is named; a fix counts only if it heals the workload on the cluster.",
        "",
        "| Model | Effort | Correct diagnosis | Fix verified | Median time / incident | Median tool calls | Output speed | Runs |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        name = r["label"] or r["model"]
        fix = _pct(r["fix_ok"], r["fix_runs"]) if r["fix_runs"] else "n/a"
        lines.append(
            f"| {name} | {r['effort']} | **{_pct(r['diagnosis_ok'], r['runs'])}** | {fix} | "
            f"{_fmt(r['median_wall_s'], 0, ' s')} | {_fmt(r['median_tool_calls'])} | "
            f"{_fmt(r['mean_output_tok_s'], 0, ' tok/s')} | {r['runs']} |"
        )
    lines += ["", "## Per scenario (correct diagnoses / runs)", ""]
    heads = [f"{r['short']} ({r['effort']})" for r in rows]
    lines.append("| Scenario | " + " | ".join(heads) + " |")
    lines.append("|---|" + "---|" * len(rows))
    scenario_ids = sorted({x["scenario"] for r in rows for x in r["_runs"]})
    titles = {x["scenario"]: x.get("title", "") for r in rows for x in r["_runs"]}
    for sid in scenario_ids:
        cells = []
        for r in rows:
            mine = [x for x in r["_runs"] if x["scenario"] == sid]
            ok = sum(bool(x.get("diagnosis_ok")) for x in mine)
            cells.append(f"{ok}/{len(mine)}" if mine else "-")
        lines.append(f"| {sid} {titles.get(sid, '')} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "_Output speed = completion tokens / time in LLM calls (prompt processing included). "
        "Speed depends on the runtime too (GGUF/llama.cpp vs MLX): compare models in the same format._",
        "",
    ]
    return "\n".join(lines)


def render_chart(rows: list[dict[str, Any]], path: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    names = [f"{r['short']} · {r['effort']}" if len({x['effort'] for x in rows}) > 1 else r["short"] for r in rows]
    acc = [100 * r["diagnosis_ok"] / r["runs"] if r["runs"] else 0 for r in rows]
    t = [r["median_wall_s"] or 0 for r in rows]
    fix = [100 * r["fix_ok"] / r["fix_runs"] if r["fix_runs"] else 0 for r in rows]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11, 4.6), dpi=200, gridspec_kw={"width_ratios": [1.25, 1]})

    # Left: quality vs speed. Upper-left is better.
    ax1.scatter(t, acc, s=90, color=BAR, edgecolor="white", linewidth=2, zorder=3)
    for x, y, n in zip(t, acc, names):
        ax1.annotate(n, (x, y), xytext=(8, 6), textcoords="offset points", color=INK, fontsize=9)
    ax1.set_xlim(0, max(t + [1]) * 1.35)
    ax1.set_ylim(0, 108)
    ax1.set_xlabel("median time per incident (s)  ← faster", color=INK_2, fontsize=9)
    ax1.set_ylabel("correct diagnosis (%)", color=INK_2, fontsize=9)
    ax1.set_title("Quality vs speed (upper-left is better)", color=INK, fontsize=12, loc="left", pad=10)

    # Right: fix actually verified on the cluster.
    order = sorted(range(len(rows)), key=lambda i: fix[i])
    bars = ax2.barh([names[i] for i in order], [fix[i] for i in order], color=BAR, height=0.55,
                    edgecolor="white", linewidth=2)
    for bar, i in zip(bars, order):
        ax2.annotate(f"{fix[i]:.0f}%", (bar.get_width(), bar.get_y() + bar.get_height() / 2),
                     xytext=(4, 0), textcoords="offset points", va="center", color=INK, fontsize=9)
    ax2.set_xlim(0, 110)
    ax2.set_title("Fix verified on the cluster", color=INK, fontsize=12, loc="left", pad=10)

    for ax in (ax1, ax2):
        ax.grid(True, color=GRID, linewidth=0.8)
        ax.set_axisbelow(True)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        ax.spines["left"].set_color(INK_2)
        ax.spines["bottom"].set_color(INK_2)
        ax.tick_params(colors=INK_2, length=0, labelsize=9)
    ax2.yaxis.grid(False)

    n = len({x["scenario"] for r in rows for x in r["_runs"]})
    fig.suptitle(f"Local LLMs as Kubernetes on-call agents - {n} incidents, same Mac, 100% offline",
                 color=INK, fontsize=13, x=0.01, ha="left")
    fig.tight_layout(rect=(0, 0, 1, 0.95))
    fig.savefig(path, facecolor="white")
    plt.close(fig)


def build_comparison(run_dirs: list[Path], results_dir: Path) -> Path:
    rows = collect(run_dirs)
    if not rows:
        raise ValueError("no completed runs in the given directories")
    out = results_dir / f"compare-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    out.mkdir(parents=True, exist_ok=True)
    (out / "COMPARE.md").write_text(render_markdown(rows))
    (out / "sources.json").write_text(json.dumps([str(d) for d in run_dirs], indent=2))
    render_chart(rows, out / "compare.png")
    return out
