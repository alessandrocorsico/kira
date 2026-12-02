"""The agent's tools. All of them are read-only and run with the `kira-reader`
ServiceAccount (RBAC `view`), so even a confused model cannot change the cluster
or read Secret values. Inputs are validated before reaching kubectl and kubectl
is always called with an argument list (no shell)."""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass
from typing import Any

from .kube import Kubectl, clean_yaml
from .scenarios import CATEGORIES

_RESOURCE = re.compile(r"^[A-Za-z][A-Za-z0-9.\-]{0,62}$")
_NAME = re.compile(r"^[a-z0-9]([a-z0-9.\-]{0,251}[a-z0-9])?$")


def _fn(name: str, description: str, properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required},
        },
    }


SUBMIT_TOOL = _fn(
    "submit_diagnosis",
    "Submit the final diagnosis. Call it exactly once, when the root cause is supported by evidence you observed.",
    {
        "category": {
            "type": "string",
            "enum": list(CATEGORIES),
            "description": "Root-cause category. " + "; ".join(f"{k}: {v}" for k, v in CATEGORIES.items()),
        },
        "root_cause": {
            "type": "string",
            "description": "One or two sentences naming the exact object and field/value that causes the incident.",
        },
        "evidence": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Short quotes from tool output that prove the root cause (events, log lines, spec fields).",
        },
        "fix_manifests": {
            "type": "string",
            "description": (
                "COMPLETE, apply-able YAML (multiple documents separated by ---) for every object to create or "
                "change. Start from the current object (kubectl_get output=yaml) and change only what is needed. "
                "No status, no server-generated metadata."
            ),
        },
        "fix_explanation": {"type": "string", "description": "What the fix changes and why it resolves the incident."},
        "confidence": {"type": "number", "description": "0.0 to 1.0"},
    },
    ["category", "root_cause", "evidence", "fix_manifests"],
)


def tool_schemas(include_oskar: bool) -> list[dict[str, Any]]:
    ns = {"type": "string", "description": "Namespace. Defaults to the incident namespace."}
    tools = [
        _fn(
            "kubectl_get",
            "List or fetch Kubernetes objects (like `kubectl get`). Use output=yaml to see full spec and status. "
            "Secrets are not accessible.",
            {
                "resource": {"type": "string", "description": "Resource type, e.g. pods, deployments, services, endpointslices, pvc, storageclasses, nodes, networkpolicies, configmaps."},
                "name": {"type": "string", "description": "Optional object name."},
                "namespace": ns,
                "output": {"type": "string", "enum": ["wide", "yaml"], "description": "Default: wide."},
            },
            ["resource"],
        ),
        _fn(
            "kubectl_describe",
            "Describe objects (like `kubectl describe`): shows conditions, container states, probe config and recent events.",
            {
                "resource": {"type": "string"},
                "name": {"type": "string", "description": "Optional object name."},
                "namespace": ns,
            },
            ["resource"],
        ),
        _fn(
            "kubectl_logs",
            "Read container logs. Use previous=true to read the logs of the last crashed instance.",
            {
                "pod": {"type": "string"},
                "namespace": ns,
                "container": {"type": "string", "description": "Optional container name."},
                "previous": {"type": "boolean", "description": "Logs of the previous (crashed) container instance."},
                "tail": {"type": "integer", "description": "Lines from the end, max 300. Default 100."},
            },
            ["pod"],
        ),
        _fn(
            "kubectl_events",
            "Recent events in a namespace, oldest first.",
            {"namespace": ns},
            [],
        ),
    ]
    if include_oskar:
        tools.append(
            _fn(
                "oskar_scan",
                "Run OSKAR, a read-only scanner for silent broken links between objects (Services selecting no pods, "
                "ghost endpoints, broken ingresses, released PVs...). Returns JSON findings.",
                {"namespace": ns},
                [],
            )
        )
    tools.append(SUBMIT_TOOL)
    return tools


def oskar_available() -> bool:
    return shutil.which("oskar") is not None


@dataclass
class ToolExecutor:
    reader: Kubectl
    default_namespace: str
    max_chars: int = 5000
    oskar_enabled: bool = False

    def _ns(self, args: dict[str, Any]) -> str:
        ns = str(args.get("namespace") or self.default_namespace)
        if not _NAME.match(ns):
            raise ValueError(f"invalid namespace {ns!r}")
        return ns

    @staticmethod
    def _resource(args: dict[str, Any]) -> str:
        resource = str(args.get("resource", "")).strip()
        if not _RESOURCE.match(resource):
            if "/" in resource:
                # `type/name` is valid kubectl syntax but not this tool's schema. Say how to
                # split it, so a model that knows kubectl recovers in one step. The prefix
                # "invalid" keeps the attempt counted as an invalid tool call.
                kind, _, obj = resource.partition("/")
                raise ValueError(
                    f'invalid resource {resource!r}: put only the type in "resource" and the '
                    f'object name in "name", e.g. resource="{kind}", name="{obj}"'
                )
            raise ValueError(f"invalid resource {resource!r}")
        if resource.lower().startswith("secret"):
            raise PermissionError("Secrets are not accessible to this agent.")
        return resource

    @staticmethod
    def _name(args: dict[str, Any], key: str = "name", required: bool = False) -> str | None:
        value = args.get(key)
        if value in (None, ""):
            if required:
                raise ValueError(f"'{key}' is required")
            return None
        value = str(value)
        if not _NAME.match(value):
            raise ValueError(f"invalid {key} {value!r}")
        return value

    def _truncate(self, text: str) -> str:
        text = text.strip() or "(no output)"
        if len(text) <= self.max_chars:
            return text
        head = self.max_chars - 200
        return text[:head] + f"\n... [truncated {len(text) - head} chars; narrow the query, e.g. by name]"

    def execute(self, name: str, args: dict[str, Any]) -> str:
        try:
            return self._truncate(self._dispatch(name, args))
        except (ValueError, PermissionError) as exc:
            return f"ERROR: {exc}"

    def _dispatch(self, name: str, args: dict[str, Any]) -> str:
        if name == "kubectl_get":
            resource, obj = self._resource(args), self._name(args)
            output = "yaml" if args.get("output") == "yaml" else "wide"
            cmd = ["get", resource] + ([obj] if obj else []) + ["-n", self._ns(args), "-o", output]
            res = self.reader.run(cmd)
            if not res.ok:
                return f"ERROR: {res.text}"
            return clean_yaml(res.stdout) if output == "yaml" else res.stdout
        if name == "kubectl_describe":
            resource, obj = self._resource(args), self._name(args)
            res = self.reader.run(["describe", resource] + ([obj] if obj else []) + ["-n", self._ns(args)])
            return res.text if res.ok else f"ERROR: {res.text}"
        if name == "kubectl_logs":
            pod = self._name(args, "pod", required=True)
            tail = max(1, min(int(args.get("tail") or 100), 300))
            cmd = ["logs", pod, "-n", self._ns(args), f"--tail={tail}"]
            container = self._name(args, "container")
            if container:
                cmd += ["-c", container]
            if args.get("previous"):
                cmd.append("--previous")
            res = self.reader.run(cmd)
            return res.text if res.ok else f"ERROR: {res.text}"
        if name == "kubectl_events":
            res = self.reader.run(["get", "events", "-n", self._ns(args), "--sort-by=.lastTimestamp"])
            return res.text if res.ok else f"ERROR: {res.text}"
        if name == "oskar_scan" and self.oskar_enabled:
            return self._oskar(self._ns(args))
        return f"ERROR: unknown tool {name!r}"

    def _oskar(self, namespace: str) -> str:
        import subprocess

        cmd = ["oskar", "scan", "-n", namespace, "-o", "json", "--fail-on", "never"]
        if self.reader.kubeconfig:
            cmd += ["--kubeconfig", self.reader.kubeconfig]
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        except (subprocess.TimeoutExpired, FileNotFoundError) as exc:
            return f"ERROR: oskar failed: {exc}"
        out = p.stdout.strip()
        try:
            return json.dumps(json.loads(out), indent=1)
        except json.JSONDecodeError:
            return out or p.stderr.strip()
