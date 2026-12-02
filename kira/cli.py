"""Command-line entry point: `uv run kira <command>`."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import Config
from .kube import Kubectl, KubeError, delete_namespace, ensure_admin_context
from .scenarios import load_scenarios


def say(msg: str) -> None:
    print(msg, flush=True)


def _csv(value: str | None) -> list[str] | None:
    return [v.strip() for v in value.split(",") if v.strip()] if value else None


def _config(args: argparse.Namespace) -> Config:
    cfg = Config()
    for attr, flag in (("model", "model"), ("base_url", "base_url"), ("model_label", "model_label"),
                       ("max_steps", "max_steps")):
        value = getattr(args, flag, None)
        if value not in (None, ""):
            setattr(cfg, attr, value)
    return cfg


def _admin(cfg: Config) -> Kubectl:
    admin = Kubectl(context=cfg.admin_context)
    ensure_admin_context(admin)
    return admin


def cmd_check(args: argparse.Namespace) -> int:
    from .check import run_check

    return 0 if run_check(_config(args), say, args.effort) else 1


def _effort_problems(model_efforts: list[tuple[str, list[str]]]) -> list[str]:
    """Efforts LM Studio would silently replace, so the results would carry a wrong label."""
    from .llm import effort_problem, lmstudio_reasoning_settings

    problems = []
    for model, efforts in model_efforts:
        supported = lmstudio_reasoning_settings(model)
        problems += [f"{model}: {p}" for e in efforts if (p := effort_problem(e, supported))]
    return problems


def cmd_scenarios(args: argparse.Namespace) -> int:
    for s in load_scenarios(Config().scenarios_dir):
        say(f"{s.id}  {s.title:<55} [{s.category}]")
    return 0


def cmd_selftest(args: argparse.Namespace) -> int:
    from .selftest import run_selftest

    cfg = _config(args)
    scenarios = load_scenarios(cfg.scenarios_dir, _csv(args.only), _csv(args.skip))
    return 0 if run_selftest(_admin(cfg), scenarios, say, keep=args.keep) else 1


def cmd_run(args: argparse.Namespace) -> int:
    from .bench import run_one
    from .live import LivePrinter
    from .llm import LLM

    cfg = _config(args)
    admin = _admin(cfg)
    reader = Kubectl(kubeconfig=str(cfg.reader_kubeconfig))
    scenario = load_scenarios(cfg.scenarios_dir, [args.scenario])[0]
    llm = LLM(cfg.base_url, cfg.model, cfg.api_key, cfg.llm_timeout_s)
    live = LivePrinter(cfg.model, args.effort, scenario.namespace, show_thinking=not args.no_thinking)
    live.header()
    traces = cfg.results_dir / "single"
    record = run_one(cfg, admin, reader, llm, scenario, args.effort, 1, args.verify_fix, traces, live.harness, live)
    if args.json:
        say(json.dumps({k: v for k, v in record.items() if k not in ("fix_log",)}, indent=2, default=str))
    else:
        live.footer(record, scenario.title)
    if not args.keep:
        delete_namespace(admin, scenario.namespace)
    return 0 if record.get("diagnosis_ok") else 2


def cmd_models(args: argparse.Namespace) -> int:
    from .llm import LLM

    cfg = _config(args)
    for model_id in LLM(cfg.base_url, cfg.model, cfg.api_key).list_models():
        say(model_id)
    return 0


def cmd_bench(args: argparse.Namespace) -> int:
    from .bench import run_bench
    from .report import build_report

    cfg = _config(args)
    admin = _admin(cfg)
    reader = Kubectl(kubeconfig=str(cfg.reader_kubeconfig))
    scenarios = load_scenarios(cfg.scenarios_dir, _csv(args.only), _csv(args.skip))

    if args.models_file:
        from .compare import build_comparison, load_models_file

        specs = load_models_file(Path(args.models_file))
        problems = _effort_problems([(s.id, s.efforts) for s in specs])
        if problems:
            say("Not starting: " + "\n  ".join(["some efforts do not exist for their model,"] + problems))
            return 2
        run_dirs = []
        for n, spec in enumerate(specs, 1):
            say(f"=== Model {n}/{len(specs)}: {spec.id} ({spec.label}) efforts={','.join(spec.efforts)} ===")
            cfg.model, cfg.model_label = spec.id, spec.label
            out_dir = run_bench(cfg, admin, reader, scenarios, spec.efforts, args.repeats, args.verify_fix, say)
            build_report(out_dir)
            run_dirs.append(out_dir)
        cmp_dir = build_comparison(run_dirs, cfg.results_dir)
        say("")
        say((cmp_dir / "COMPARE.md").read_text())
        say(f"Comparison: {cmp_dir / 'COMPARE.md'}\nChart:      {cmp_dir / 'compare.png'}")
        return 0

    efforts = _csv(args.efforts) or ["low", "medium", "high"]
    problems = _effort_problems([(cfg.model, efforts)])
    if problems:
        say("Not starting: " + "\n  ".join(["some efforts do not exist for this model,"] + problems))
        return 2
    out_dir = run_bench(cfg, admin, reader, scenarios, efforts, args.repeats, args.verify_fix, say)
    report = build_report(out_dir)
    say("")
    say(report.read_text())
    say(f"Report: {report}\nChart:  {out_dir / 'chart.png'}")
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    from .compare import build_comparison
    from .report import load_runs

    results = Config().results_dir
    if args.run_dirs:
        run_dirs = [Path(d) for d in args.run_dirs]
    else:  # latest run of each model
        latest: dict[str, Path] = {}
        for d in sorted(p for p in results.glob("2*") if (p / "runs.jsonl").exists()):
            latest[load_runs(d)[0].get("model", d.name)] = d
        run_dirs = list(latest.values())
    if len(run_dirs) < 1:
        say("No benchmark runs found in results/.")
        return 1
    out = build_comparison(run_dirs, results)
    say((out / "COMPARE.md").read_text())
    say(f"Comparison: {out / 'COMPARE.md'}\nChart:      {out / 'compare.png'}")
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    from .report import build_report

    run_dir = Path(args.run_dir) if args.run_dir else None
    if run_dir is None:
        candidates = sorted(p for p in Config().results_dir.glob("2*") if (p / "runs.jsonl").exists())
        if not candidates:
            say("No benchmark runs found in results/.")
            return 1
        run_dir = candidates[-1]
    report = build_report(run_dir)
    say(report.read_text())
    say(f"Report: {report}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="kira", description="Local Kubernetes incident agent + benchmark")
    sub = p.add_subparsers(dest="command", required=True)

    def common(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--model", help="LM Studio model id (env KIRA_MODEL)")
        sp.add_argument("--base-url", help="OpenAI-compatible base URL (env KIRA_BASE_URL)")
        sp.add_argument("--model-label", help='Recorded in results, e.g. "Q4_K_M, ctx 32k" (env KIRA_MODEL_LABEL)')
        sp.add_argument("--max-steps", type=int, help="Max agent steps per incident (env KIRA_MAX_STEPS)")

    sp = sub.add_parser("check", help="verify cluster, read-only RBAC and LM Studio")
    common(sp)
    sp.add_argument("--effort", default="high",
                    help="reasoning setting the benchmark will use for this model (e.g. high, xhigh, on, default)")
    sp.set_defaults(func=cmd_check)

    sp = sub.add_parser("scenarios", help="list scenarios")
    sp.set_defaults(func=cmd_scenarios)

    sp = sub.add_parser("selftest", help="prove every scenario is broken and solvable (no LLM)")
    sp.add_argument("--only", help="comma-separated scenario ids")
    sp.add_argument("--skip", help="comma-separated scenario ids")
    sp.add_argument("--keep", action="store_true", help="keep namespaces for inspection")
    sp.set_defaults(func=cmd_selftest)

    sp = sub.add_parser("run", help="run the agent on one scenario, with live output")
    common(sp)
    sp.add_argument("scenario", help="scenario id, e.g. s01")
    sp.add_argument("--effort", default="high", help="reasoning effort: low|medium|high|default")
    sp.add_argument("--verify-fix", action="store_true", help="apply the agent's fix and check it heals the workload")
    sp.add_argument("--keep", action="store_true", help="keep the namespace afterwards")
    sp.add_argument("--no-thinking", action="store_true", help="hide the model's reasoning snippets")
    sp.add_argument("--json", action="store_true", help="print the raw result record instead of the summary")
    sp.set_defaults(func=cmd_run)

    sp = sub.add_parser("models", help="list the model ids served by LM Studio")
    common(sp)
    sp.set_defaults(func=cmd_models)

    sp = sub.add_parser("bench", help="run the full benchmark and write a report")
    common(sp)
    sp.add_argument("--efforts", default="low,medium,high")
    sp.add_argument("--repeats", type=int, default=1)
    sp.add_argument("--only", help="comma-separated scenario ids")
    sp.add_argument("--skip", help="comma-separated scenario ids")
    sp.add_argument("--verify-fix", action="store_true")
    sp.add_argument("--models-file", help="YAML list of models to compare (see models.example.yaml)")
    sp.set_defaults(func=cmd_bench)

    sp = sub.add_parser("compare", help="merge runs of different models into COMPARE.md + compare.png")
    sp.add_argument("run_dirs", nargs="*", help="run directories (default: latest run of each model)")
    sp.set_defaults(func=cmd_compare)

    sp = sub.add_parser("report", help="rebuild REPORT.md and chart.png for a run (default: latest)")
    sp.add_argument("run_dir", nargs="?")
    sp.set_defaults(func=cmd_report)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except KubeError as exc:
        say(f"ERROR: {exc}")
        return 1
    except KeyboardInterrupt:
        say("\nInterrupted.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
