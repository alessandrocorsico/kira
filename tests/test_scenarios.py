import yaml

from kira.config import Config
from kira.kube import parse_fix
from kira.scenarios import CATEGORIES, load_scenarios


def test_all_scenarios_load_and_are_consistent():
    scenarios = load_scenarios(Config().scenarios_dir)
    assert len(scenarios) == 12
    assert len({s.id for s in scenarios}) == 12
    for s in scenarios:
        assert s.category in CATEGORIES
        assert s.evidence_any, s.id
        assert s.verify.get("rollout"), s.id
        broken = [d for d in yaml.safe_load_all(s.broken_path.read_text()) if d]
        names = {f"{d['kind'].lower()}/{d['metadata']['name']}" for d in broken}
        for target in s.verify["rollout"]:
            assert target in names, f"{s.id}: verify target {target} not in broken.yaml"
        # the reference fix must pass the same validation used for the agent's fixes
        plan = parse_fix(s.fix_path.read_text(), s.namespace)
        assert plan.parse_error is None and not plan.rejected and plan.docs, s.id


def test_evidence_tokens_do_not_leak_into_agent_visible_names():
    # The evidence must come from investigation, not from object names alone.
    for s in load_scenarios(Config().scenarios_dir):
        assert not any(tok.lower() in s.namespace for tok in s.evidence_any), s.id
