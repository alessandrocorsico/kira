"""Human-friendly live output for `kira run`: readable enough to screen-record.

The header shows only the alert (like a real page), never the scenario title:
the expected answer is revealed at the end, after the model has committed."""

from __future__ import annotations

import os
import re
import sys
import time
from typing import Any

_COLOR = sys.stdout.isatty() and os.environ.get("NO_COLOR") is None


def _c(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m" if _COLOR else text


def dim(t: str) -> str:
    return _c("2", t)


def bold(t: str) -> str:
    return _c("1", t)


def cyan(t: str) -> str:
    return _c("36", t)


def green(t: str) -> str:
    return _c("32", t)


def red(t: str) -> str:
    return _c("31", t)


def yellow(t: str) -> str:
    return _c("33", t)


def as_command(name: str, args: dict[str, Any]) -> str:
    """Render a tool call as the kubectl command a human would type."""
    ns = args.get("namespace")
    ns_flag = f" -n {ns}" if ns else ""
    if name == "kubectl_get":
        out = " -o yaml" if args.get("output") == "yaml" else ""
        return f"kubectl get {args.get('resource', '?')}{' ' + args['name'] if args.get('name') else ''}{ns_flag}{out}"
    if name == "kubectl_describe":
        return f"kubectl describe {args.get('resource', '?')}{' ' + args['name'] if args.get('name') else ''}{ns_flag}"
    if name == "kubectl_logs":
        prev = " --previous" if args.get("previous") else ""
        cont = f" -c {args['container']}" if args.get("container") else ""
        return f"kubectl logs {args.get('pod', '?')}{cont}{ns_flag}{prev}"
    if name == "kubectl_events":
        return f"kubectl get events{ns_flag}"
    if name == "oskar_scan":
        return f"oskar scan{ns_flag}"
    return f"{name} {args}"


class LivePrinter:
    def __init__(self, model: str, effort: str, namespace: str, show_thinking: bool = True):
        self.model = model
        self.effort = effort
        self.namespace = namespace
        self.show_thinking = show_thinking
        self.start: float | None = None
        self.tokens = 0

    def clock(self) -> str:
        if self.start is None:
            return "       "
        s = int(time.perf_counter() - self.start)
        return dim(f"[{s // 60:02d}:{s % 60:02d}]")

    def header(self) -> None:
        print(bold("KIRA") + dim(" · local Kubernetes on-call agent · ") + cyan(self.model.split("/")[-1])
              + dim(f" · effort {self.effort}"))
        print(red(bold("ALERT ")) + f"{self.namespace}: workloads unhealthy, users report errors")
        print()

    def harness(self, msg: str) -> None:
        print(f"{self.clock()} {dim(msg.strip())}", flush=True)

    def start_clock(self) -> None:
        if self.start is None:
            self.start = time.perf_counter()

    def __call__(self, kind: str, data: dict[str, Any]) -> None:
        self.start_clock()
        if kind == "llm":
            reply = data["reply"]
            self.tokens += reply.completion_tokens
            tok_s = reply.completion_tokens / reply.seconds if reply.seconds else 0
            print(f"{self.clock()} 🧠 {dim(f'thinking {reply.seconds:.1f}s · {reply.completion_tokens} tok · {tok_s:.0f} tok/s')}")
            if self.show_thinking and reply.reasoning.strip():
                text = re.sub(r"\s+", " ", reply.reasoning).strip()
                print("         " + dim("… " + text[-170:]))
            if reply.content.strip():
                print("         💬 " + re.sub(r"\s+", " ", reply.content).strip()[:170])
        elif kind == "tool":
            name, args = data["name"], data["args"]
            if name == "submit_diagnosis":
                if data["output"].startswith("ERROR"):
                    print(f"{self.clock()} {yellow('⚠ invalid diagnosis, retrying: ' + data['output'][:120])}")
                    return
                conf = args.get("confidence")
                conf_txt = f" (confidence {conf:.2f})" if isinstance(conf, (int, float)) else ""
                print(f"{self.clock()} 📋 {bold('DIAGNOSIS')} {cyan(str(args.get('category')))}{dim(conf_txt)}")
                print("         " + re.sub(r"\s+", " ", str(args.get("root_cause", ""))).strip()[:300])
                return
            print(f"{self.clock()} 🔍 {as_command(name, {'namespace': self.namespace, **args})}")
            lines = [ln for ln in data["output"].splitlines() if ln.strip()][:4]
            for ln in lines:
                print("         " + dim(ln[:110]))
        sys.stdout.flush()

    def footer(self, record: dict[str, Any], expected_title: str) -> None:
        print()
        ok = record.get("diagnosis_ok")
        diag = green("✓ correct diagnosis") if ok else (
            yellow("~ right category, cause not named") if record.get("category_ok") else red("✗ wrong diagnosis"))
        parts = [diag]
        if "fix_ok" in record:
            parts.append(green("✓ fix verified on cluster") if record["fix_ok"] else red("✗ fix did not heal it"))
        parts.append(f"agent time {record.get('wall_s', '?')}s")
        parts.append(f"{record.get('tool_calls', '?')} tool calls")
        parts.append(f"{record.get('completion_tokens', 0):,} tokens")
        print(bold("RESULT  ") + dim(" · ").join(parts))
        print(dim("Expected: ") + expected_title)
        if record.get("error"):
            print(red("error: ") + str(record["error"]))
