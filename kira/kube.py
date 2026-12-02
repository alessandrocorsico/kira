"""Thin kubectl wrapper plus the harness-side operations: namespace reset,
health verification and (validated) fix application.

Two identities are used, on purpose:
  * admin  -> kubeconfig context `kind-kira`, used ONLY by the harness
              (create the broken scenario, apply a fix, verify it).
  * reader -> ServiceAccount `kira-reader` bound to the built-in `view`
              ClusterRole, used ONLY by the agent's tools. It cannot read
              Secrets and cannot change anything.
"""

from __future__ import annotations

import json
import re
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

# ---------------------------------------------------------------------------
# kubectl runner
# ---------------------------------------------------------------------------


@dataclass
class Result:
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    @property
    def text(self) -> str:
        out = self.stdout.strip()
        err = self.stderr.strip()
        if out and err:
            return f"{out}\n{err}"
        return out or err


class KubeError(RuntimeError):
    pass


@dataclass
class Kubectl:
    kubeconfig: str | None = None
    context: str | None = None
    timeout_s: int = 30
    binary: str = "kubectl"

    def run(self, args: list[str], *, stdin: str | None = None, timeout_s: int | None = None, check: bool = False) -> Result:
        cmd = [self.binary]
        if self.kubeconfig:
            cmd += ["--kubeconfig", self.kubeconfig]
        if self.context:
            cmd += ["--context", self.context]
        cmd += args
        try:
            p = subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=timeout_s or self.timeout_s)
            res = Result(p.returncode, p.stdout, p.stderr)
        except subprocess.TimeoutExpired:
            res = Result(124, "", f"timeout after {timeout_s or self.timeout_s}s: kubectl {' '.join(args)}")
        except FileNotFoundError:
            res = Result(127, "", f"{self.binary} not found on PATH")
        if check and not res.ok:
            raise KubeError(f"kubectl {' '.join(args)} failed: {res.text}")
        return res


def admin_kubectl(context: str) -> Kubectl:
    return Kubectl(context=context)


def reader_kubectl(kubeconfig: Path) -> Kubectl:
    return Kubectl(kubeconfig=str(kubeconfig))


def ensure_admin_context(admin: Kubectl) -> None:
    """Refuse to run against anything that is not the dedicated kind cluster."""
    res = Kubectl().run(["config", "get-contexts", "-o", "name"])
    if not res.ok:
        raise KubeError(f"cannot list kubeconfig contexts: {res.text}")
    contexts = res.stdout.split()
    if admin.context not in contexts:
        raise KubeError(
            f"kubeconfig context '{admin.context}' not found. Create the cluster with `make cluster` "
            f"(available contexts: {', '.join(contexts) or 'none'})."
        )


# ---------------------------------------------------------------------------
# YAML cleaning
# ---------------------------------------------------------------------------

_STRIP_META = ("managedFields", "uid", "resourceVersion", "creationTimestamp", "generation", "selfLink")
_STRIP_ANNOTATIONS = (
    "kubectl.kubernetes.io/last-applied-configuration",
    "deployment.kubernetes.io/revision",
)


def strip_object(obj: dict[str, Any], keep_status: bool = True) -> dict[str, Any]:
    md = obj.get("metadata")
    if isinstance(md, dict):
        for key in _STRIP_META:
            md.pop(key, None)
        ann = md.get("annotations")
        if isinstance(ann, dict):
            for key in _STRIP_ANNOTATIONS:
                ann.pop(key, None)
            if not ann:
                md.pop("annotations", None)
    if not keep_status:
        obj.pop("status", None)
    return obj


def clean_yaml(text: str, keep_status: bool = True) -> str:
    """Remove server-generated noise from `kubectl get -o yaml` output to save tokens."""
    try:
        docs = list(yaml.safe_load_all(text))
    except yaml.YAMLError:
        return text
    out = []
    for doc in docs:
        if not isinstance(doc, dict):
            continue
        if doc.get("kind", "").endswith("List") and isinstance(doc.get("items"), list):
            doc["items"] = [strip_object(i, keep_status) for i in doc["items"] if isinstance(i, dict)]
            doc.pop("metadata", None)
        else:
            strip_object(doc, keep_status)
        out.append(doc)
    return yaml.safe_dump_all(out, sort_keys=False, default_flow_style=False)


# ---------------------------------------------------------------------------
# Scenario lifecycle
# ---------------------------------------------------------------------------


def reset_namespace(admin: Kubectl, namespace: str, manifest: Path) -> None:
    admin.run(["delete", "namespace", namespace, "--ignore-not-found", "--wait=true", "--timeout=180s"], timeout_s=200)
    admin.run(["create", "namespace", namespace], check=True)
    admin.run(["label", "namespace", namespace, "kira.dev/benchmark=true", "--overwrite"], check=True)
    admin.run(["apply", "-n", namespace, "-f", str(manifest)], check=True, timeout_s=60)


def delete_namespace(admin: Kubectl, namespace: str, wait: bool = False) -> None:
    admin.run(["delete", "namespace", namespace, "--ignore-not-found", f"--wait={'true' if wait else 'false'}"], timeout_s=200)


def _restart_counts(admin: Kubectl, namespace: str) -> dict[str, int]:
    res = admin.run(["get", "pods", "-n", namespace, "-o", "json"])
    if not res.ok:
        return {}
    counts: dict[str, int] = {}
    for pod in json.loads(res.stdout).get("items", []):
        if pod.get("metadata", {}).get("deletionTimestamp"):
            continue
        statuses = pod.get("status", {}).get("containerStatuses", []) or []
        counts[pod["metadata"]["name"]] = sum(int(s.get("restartCount", 0)) for s in statuses)
    return counts


def check_healthy(admin: Kubectl, namespace: str, verify: dict[str, Any], timeout_s: int) -> tuple[bool, str]:
    """A scenario is healthy when every rollout target completes and, if
    `stable_seconds` is set, no container restarts during that window."""
    deadline = time.monotonic() + timeout_s
    for target in verify.get("rollout", []):
        remaining = max(5, int(deadline - time.monotonic()))
        res = admin.run(
            ["rollout", "status", target, "-n", namespace, f"--timeout={remaining}s"], timeout_s=remaining + 15
        )
        if not res.ok:
            return False, f"{target} not available: {res.text[-300:]}"
    stable = int(verify.get("stable_seconds", 0) or 0)
    if stable:
        before = _restart_counts(admin, namespace)
        time.sleep(stable)
        after = _restart_counts(admin, namespace)
        restarted = [p for p, n in after.items() if n > before.get(p, 0)]
        if restarted:
            return False, f"containers restarted during the {stable}s stability window: {', '.join(restarted)}"
    return True, "healthy"


# ---------------------------------------------------------------------------
# Fix application (harness side, admin identity, heavily validated)
# ---------------------------------------------------------------------------

ALLOWED_FIX_KINDS = {
    "Deployment",
    "StatefulSet",
    "DaemonSet",
    "Service",
    "ConfigMap",
    "PersistentVolumeClaim",
    "NetworkPolicy",
}

_FENCE = re.compile(r"^```[a-zA-Z]*\s*$", re.MULTILINE)
_IMMUTABLE = ("immutable", "may not change")


@dataclass
class FixPlan:
    docs: list[dict[str, Any]] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)
    parse_error: str | None = None


def parse_fix(fix_yaml: str, namespace: str) -> FixPlan:
    """Validate the agent's (or reference) fix before anything touches the cluster.

    Rules: only namespaced workload/config kinds, never Secrets or RBAC, and
    every object is forced into the scenario namespace."""
    plan = FixPlan()
    text = _FENCE.sub("", fix_yaml or "").strip()
    if not text:
        plan.parse_error = "empty fix"
        return plan
    try:
        raw_docs = [d for d in yaml.safe_load_all(text) if d is not None]
    except yaml.YAMLError as exc:
        plan.parse_error = f"invalid YAML: {exc}"
        return plan
    for doc in raw_docs:
        if not isinstance(doc, dict):
            plan.rejected.append(f"not an object: {str(doc)[:60]}")
            continue
        kind = doc.get("kind")
        name = (doc.get("metadata") or {}).get("name")
        if kind not in ALLOWED_FIX_KINDS:
            plan.rejected.append(f"kind {kind!r} is not allowed in a fix")
            continue
        if not name:
            plan.rejected.append(f"{kind} without metadata.name")
            continue
        md = doc.setdefault("metadata", {})
        doc_ns = md.get("namespace")
        if doc_ns not in (None, "", namespace):
            plan.rejected.append(f"{kind}/{name} targets namespace {doc_ns!r}, outside the incident namespace")
            continue
        md["namespace"] = namespace
        strip_object(doc, keep_status=False)
        plan.docs.append(doc)
    return plan


def _recreate(admin: Kubectl, namespace: str, doc: dict[str, Any], log: list[str]) -> bool:
    """Delete-and-create for immutable changes (e.g. PVC storageClassName).
    Safe here because the namespace is a disposable benchmark sandbox."""
    ref = f"{doc['kind'].lower()}/{doc['metadata']['name']}"
    admin.run(["delete", ref, "-n", namespace, "--wait=false", "--ignore-not-found"])
    # A PVC referenced by a pod keeps the pvc-protection finalizer; drop it in the sandbox.
    admin.run(["patch", ref, "-n", namespace, "--type=merge", "-p", '{"metadata":{"finalizers":null}}'])
    for _ in range(60):
        if not admin.run(["get", ref, "-n", namespace]).ok:
            break
        time.sleep(1)
    res = admin.run(["create", "-n", namespace, "-f", "-"], stdin=yaml.safe_dump(doc, sort_keys=False))
    log.append(f"recreate {ref}: {'ok' if res.ok else res.text}")
    return res.ok


def apply_fix(admin: Kubectl, namespace: str, plan: FixPlan) -> tuple[bool, list[str]]:
    log: list[str] = []
    if plan.parse_error:
        return False, [plan.parse_error]
    if not plan.docs:
        return False, ["no applicable objects in the fix"] + plan.rejected
    log += [f"rejected: {r}" for r in plan.rejected]
    ok = True
    for doc in plan.docs:
        ref = f"{doc['kind']}/{doc['metadata']['name']}"
        res = admin.run(["apply", "-n", namespace, "-f", "-"], stdin=yaml.safe_dump(doc, sort_keys=False))
        if res.ok:
            log.append(f"apply {ref}: ok")
            continue
        if any(marker in res.text.lower() for marker in _IMMUTABLE):
            log.append(f"apply {ref}: immutable field, recreating")
            ok = _recreate(admin, namespace, doc, log) and ok
        else:
            log.append(f"apply {ref}: FAILED {res.text[-300:]}")
            ok = False
    return ok, log
