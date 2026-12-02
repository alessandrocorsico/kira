"""Benchmark harness: for each (effort, scenario, repeat) it recreates the broken
namespace, lets the failure develop, runs the agent, grades it and optionally
applies the agent's fix to check that it really heals the workload."""

from __future__ import annotations

import json
import platform
import re
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from . import __version__
from .agent import run_agent
from .config import Config
from .grader import grade
from .kube import Kubectl, apply_fix, check_healthy, delete_namespace, parse_fix, reset_namespace
from .llm import LLM
from .scenarios import Scenario
from .tools import ToolExecutor, oskar_available, tool_schemas

Printer = Callable[[str], None]


def _sh(cmd: list[str]) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception:
        return ""


def environment(cfg: Config, admin: Kubectl) -> dict[str, Any]:
    mem = _sh(["sysctl", "-n", "hw.memsize"])
    server = admin.run(["version", "-o", "json"])
    k8s = ""
    if server.ok:
        try:
            k8s = json.loads(server.stdout).get("serverVersion", {}).get("gitVersion", "")
        except json.JSONDecodeError:
            pass
    return {
        "kira_version": __version__,
        "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
        "model": cfg.model,
        "model_label": cfg.model_label,
        "base_url": cfg.base_url,
        "max_steps": cfg.max_steps,
        "host": {
            "machine": platform.machine(),
            "system": platform.system(),
            "release": platform.release(),
            "cpu": _sh(["sysctl", "-n", "machdep.cpu.brand_string"]),
            "memory_gb": round(int(mem) / 2**30) if mem.isdigit() else None,
        },
        "kubernetes": k8s,
    }


def model_slug(model: str) -> str:
    return re.sub(r"[^a-z0-9.]+", "-", model.lower().split("/")[-1]).strip("-")[:40] or "model"


def warm_up(llm: LLM) -> float:
    """One tiny request so that model loading (LM Studio JIT) is not billed to the first incident."""
    start = time.perf_counter()
    llm.chat([{"role": "user", "content": "Reply with the single word: ready"}], None, effort=None)
    return round(time.perf_counter() - start, 1)


def prepare(admin: Kubectl, scenario: Scenario, say: Printer) -> tuple[bool, str]:
    """Create the broken scenario and confirm it is really broken."""
    reset_namespace(admin, scenario.namespace, scenario.broken_path)
    say(f"  waiting {scenario.settle_seconds}s for the failure to develop")
    time.sleep(scenario.settle_seconds)
    healthy, detail = check_healthy(admin, scenario.namespace, scenario.verify, timeout_s=10)
    if healthy:
        return False, "scenario is NOT broken (verify passed before any fix): check `kira selftest`"
    return True, detail


def run_one(
    cfg: Config,
    admin: Kubectl,
    reader: Kubectl,
    llm: LLM,
    scenario: Scenario,
    effort: str,
    repeat: int,
    verify_fix: bool,
    traces_dir: Path | None,
    say: Printer,
    on_event: Callable[[str, dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "model": cfg.model,
        "scenario": scenario.id,
        "slug": scenario.slug,
        "title": scenario.title,
        "expected_category": scenario.category,
        "effort": effort,
        "repeat": repeat,
    }
    broken, detail = prepare(admin, scenario, say)
    if not broken:
        record.update({"error": detail, "skipped": True})
        return record

    use_oskar = cfg.enable_oskar and oskar_available()
    executor = ToolExecutor(reader, scenario.namespace, cfg.tool_output_chars, oskar_enabled=use_oskar)
    run = run_agent(llm, executor, tool_schemas(use_oskar), scenario.namespace, effort, cfg.max_steps, on_event)
    graded = grade(scenario, run.diagnosis)
    record.update(graded)
    record.update(
        {
            "predicted_category": (run.diagnosis or {}).get("category"),
            "root_cause": (run.diagnosis or {}).get("root_cause"),
            "confidence": (run.diagnosis or {}).get("confidence"),
            "steps": run.steps,
            "tool_calls": run.tool_calls,
            "invalid_tool_calls": run.invalid_tool_calls,
            "nudges": run.nudges,
            "wall_s": round(run.wall_seconds, 1),
            "llm_s": round(run.llm_seconds, 1),
            "completion_tokens": run.completion_tokens,
            "reasoning_tokens": run.reasoning_tokens,
            "prompt_tokens_max": run.prompt_tokens_max,
            "output_tok_s": round(run.output_tokens_per_s, 1),
            "oskar": use_oskar,
            "error": run.error,
        }
    )

    if verify_fix:
        record["fix_ok"] = False
        if run.diagnosis:
            plan = parse_fix(run.diagnosis.get("fix_manifests", ""), scenario.namespace)
            applied, log = apply_fix(admin, scenario.namespace, plan)
            healthy, health_detail = (False, "fix not applied")
            t0 = time.perf_counter()
            if applied:
                say("  🔧 fix applied (" + "; ".join(log) + "), verifying workload health...")
                healthy, health_detail = check_healthy(admin, scenario.namespace, scenario.verify, timeout_s=150)
            record.update({"fix_ok": applied and healthy, "fix_log": log, "fix_detail": health_detail,
                           "fix_verify_s": round(time.perf_counter() - t0, 1)})

    if traces_dir:
        traces_dir.mkdir(parents=True, exist_ok=True)
        trace_file = traces_dir / f"{scenario.id}-{effort}-r{repeat}.json"
        trace_file.write_text(
            json.dumps({"record": record, "diagnosis": run.diagnosis, "trace": run.trace}, indent=1, default=str)
        )
        record["trace_file"] = str(trace_file.name)
    return record


def run_bench(
    cfg: Config,
    admin: Kubectl,
    reader: Kubectl,
    scenarios: list[Scenario],
    efforts: list[str],
    repeats: int,
    verify_fix: bool,
    say: Printer,
) -> Path:
    llm = LLM(cfg.base_url, cfg.model, cfg.api_key, cfg.llm_timeout_s)
    out_dir = cfg.results_dir / f"{datetime.now().strftime('%Y%m%d-%H%M%S')}-{model_slug(cfg.model)}"
    out_dir.mkdir(parents=True, exist_ok=True)
    meta = environment(cfg, admin)
    say(f"Warming up {cfg.model} (the first request may load it into memory)...")
    meta["warmup_s"] = warm_up(llm)
    say(f"  model ready in {meta['warmup_s']}s")
    meta.update({"efforts": efforts, "repeats": repeats, "verify_fix": verify_fix,
                 "scenarios": [s.id for s in scenarios]})
    (out_dir / "meta.json").write_text(json.dumps(meta, indent=2))
    runs_file = out_dir / "runs.jsonl"
    total = len(efforts) * len(scenarios) * repeats
    i = 0
    for effort in efforts:
        for repeat in range(1, repeats + 1):
            for scenario in scenarios:
                i += 1
                say(f"[{i}/{total}] {scenario.id} {scenario.title} | effort={effort} | run {repeat}")
                try:
                    record = run_one(cfg, admin, reader, llm, scenario, effort, repeat, verify_fix,
                                     out_dir / "traces", say)
                except Exception as exc:
                    record = {"scenario": scenario.id, "effort": effort, "repeat": repeat,
                              "error": f"harness: {type(exc).__name__}: {exc}", "skipped": True}
                with runs_file.open("a") as fh:
                    fh.write(json.dumps(record, default=str) + "\n")
                if record.get("skipped"):
                    say(f"  -> SKIPPED | {record.get('error')}")
                else:
                    verdict = "OK  " if record.get("diagnosis_ok") else "MISS"
                    fix = "" if "fix_ok" not in record else (" | fix verified" if record["fix_ok"] else " | fix failed")
                    say(f"  -> {verdict} | {record.get('predicted_category')} | {record.get('wall_s')}s"
                        f" | {record.get('tool_calls')} tool calls{fix}"
                        + (f" | error: {record['error']}" if record.get("error") else ""))
                delete_namespace(admin, scenario.namespace)
    return out_dir
