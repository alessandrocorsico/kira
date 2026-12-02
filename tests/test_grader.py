from kira.config import Config
from kira.grader import grade
from kira.scenarios import load_scenarios


def scenario(sid):
    return load_scenarios(Config().scenarios_dir, [sid])[0]


def test_correct_needs_category_and_specific_evidence():
    s = scenario("s04")
    good = {"category": "missing_config_reference", "root_cause": "ConfigMap payments-config does not exist", "evidence": []}
    vague = {"category": "missing_config_reference", "root_cause": "a configmap is missing", "evidence": []}
    wrong = {"category": "app_startup_error", "root_cause": "payments-config missing", "evidence": []}
    assert grade(s, good)["diagnosis_ok"]
    assert not grade(s, vague)["diagnosis_ok"] and grade(s, vague)["category_ok"]
    assert not grade(s, wrong)["diagnosis_ok"]
    assert not grade(s, None)["diagnosis_ok"]


def test_evidence_list_is_searched_case_insensitively():
    s = scenario("s03")
    d = {"category": "app_startup_error", "root_cause": "env var missing", "evidence": ["FATAL: ... DATABASE_URL is not set"]}
    assert grade(s, d)["diagnosis_ok"]
