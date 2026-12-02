"""`kira selftest`: proves the benchmark is fair before any model runs.

For every scenario it checks that (1) broken.yaml really produces an unhealthy
workload and (2) the reference fix.yaml, applied through the SAME validated
pipeline used for the agent's fixes, makes it healthy again. All scenarios run
in parallel namespaces, so the whole check takes a few minutes. It also warms
the node's image cache, so later benchmark runs don't measure image downloads."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

from .kube import Kubectl, apply_fix, check_healthy, delete_namespace, parse_fix, reset_namespace
from .scenarios import Scenario


def run_selftest(admin: Kubectl, scenarios: list[Scenario], say: Callable[[str], None], keep: bool = False) -> bool:
    say(f"Creating {len(scenarios)} broken scenarios in parallel namespaces...")
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda s: reset_namespace(admin, s.namespace, s.broken_path), scenarios))
    settle = max(s.settle_seconds for s in scenarios) + 30  # +30s: first run also pulls images
    say(f"Waiting {settle}s for failures to develop (first run also downloads images)...")
    time.sleep(settle)

    def broken_check(s: Scenario) -> tuple[Scenario, bool, str]:
        healthy, detail = check_healthy(admin, s.namespace, s.verify, timeout_s=10)
        return s, not healthy, detail

    say("Phase 1/2: every scenario must be broken...")
    with ThreadPoolExecutor(max_workers=6) as pool:
        broken = list(pool.map(broken_check, scenarios))

    def fix_check(s: Scenario) -> tuple[Scenario, bool, str]:
        plan = parse_fix(s.fix_path.read_text(), s.namespace)
        applied, log = apply_fix(admin, s.namespace, plan)
        if not applied:
            return s, False, "; ".join(log)
        healthy, detail = check_healthy(admin, s.namespace, s.verify, timeout_s=180)
        return s, healthy, detail

    say("Phase 2/2: the reference fix must heal every scenario...")
    with ThreadPoolExecutor(max_workers=6) as pool:
        fixed = list(pool.map(fix_check, scenarios))

    all_ok = True
    say("")
    say(f"{'scenario':<38} {'broken?':<9} {'fixed?':<8} detail")
    for (s, is_broken, bdetail), (_, is_fixed, fdetail) in zip(broken, fixed):
        ok = is_broken and is_fixed
        all_ok &= ok
        detail = fdetail if is_broken else "NOT BROKEN before the fix - scenario is invalid"
        say(f"{s.slug:<38} {'yes' if is_broken else 'NO':<9} {'yes' if is_fixed else 'NO':<8} {'' if ok else detail[:160]}")
    if not keep:
        for s in scenarios:
            delete_namespace(admin, s.namespace)
    say("")
    say("SELFTEST PASSED: every scenario is broken and solvable." if all_ok else "SELFTEST FAILED: see the rows marked NO.")
    return all_ok
