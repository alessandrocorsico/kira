import json

from kira.agent import run_agent
from kira.llm import LLMReply
from kira.tools import ToolExecutor, tool_schemas


def reply(*calls, content=""):
    return LLMReply(
        content=content,
        tool_calls=[{"id": f"c{i}", "type": "function", "function": {"name": n, "arguments": a}} for i, (n, a) in enumerate(calls)],
        reasoning="",
        usage={"prompt_tokens": 100, "completion_tokens": 50},
        seconds=0.5,
    )


class ScriptedModel:
    def __init__(self, replies):
        self.replies = list(replies)
        self.seen = []

    def chat(self, messages, tools, effort):
        self.seen.append(list(messages))
        return self.replies.pop(0)


class FakeExecutor:
    def __init__(self):
        self.calls = []

    def execute(self, name, args):
        self.calls.append((name, args))
        return "NAME READY STATUS\nweb-1 0/1 CreateContainerConfigError"


DIAG = json.dumps({"category": "missing_config_reference", "root_cause": "configmap payments-config not found",
                   "evidence": ["configmap \"payments-config\" not found"], "fix_manifests": "kind: ConfigMap"})


def test_happy_path():
    model = ScriptedModel([reply(("kubectl_get", '{"resource": "pods"}')), reply(("submit_diagnosis", DIAG))])
    ex = FakeExecutor()
    run = run_agent(model, ex, tool_schemas(False), "kira-s04", "high", max_steps=5)
    assert run.diagnosis["category"] == "missing_config_reference"
    assert run.steps == 2 and run.tool_calls == 2 and run.error is None
    assert ex.calls == [("kubectl_get", {"resource": "pods"})]
    # tool result is fed back with the matching id
    assert model.seen[1][-1]["role"] == "tool" and model.seen[1][-1]["tool_call_id"] == "c0"
    assert "CreateContainerConfigError" in model.seen[1][-1]["content"]


def test_invalid_json_and_bad_category_are_reported_back():
    bad = json.dumps({"category": "nope", "root_cause": "x", "evidence": [], "fix_manifests": ""})
    model = ScriptedModel([reply(("kubectl_get", "{not json")), reply(("submit_diagnosis", bad)), reply(("submit_diagnosis", DIAG))])
    run = run_agent(model, FakeExecutor(), tool_schemas(False), "ns", "low", max_steps=5)
    assert run.invalid_tool_calls == 2 and run.diagnosis is not None


def test_step_budget_and_last_call():
    model = ScriptedModel([reply(("kubectl_events", "{}")) for _ in range(3)])
    run = run_agent(model, FakeExecutor(), tool_schemas(False), "ns", "low", max_steps=3)
    assert run.diagnosis is None and "no diagnosis" in run.error
    assert "almost out of steps" in model.seen[-1][-1]["content"]


def test_text_only_replies_get_nudged_then_stop():
    model = ScriptedModel([reply(content="thinking...") for _ in range(4)])
    run = run_agent(model, FakeExecutor(), tool_schemas(False), "ns", "low", max_steps=10)
    assert run.nudges == 4 and run.diagnosis is None


def test_executor_blocks_secrets_and_bad_names():
    class Boom:
        kubeconfig = None

        def run(self, *a, **k):
            raise AssertionError("kubectl must not be called")

    ex = ToolExecutor(Boom(), "ns")
    assert ex.execute("kubectl_get", {"resource": "secrets"}).startswith("ERROR")
    assert ex.execute("kubectl_get", {"resource": "pods", "name": "x; rm -rf /"}).startswith("ERROR")
    assert ex.execute("kubectl_logs", {"pod": "../etc"}).startswith("ERROR")


def test_executor_explains_type_slash_name():
    class Boom:
        kubeconfig = None

        def run(self, *a, **k):
            raise AssertionError("kubectl must not be called")

    ex = ToolExecutor(Boom(), "ns")
    for tool in ("kubectl_get", "kubectl_describe"):
        out = ex.execute(tool, {"resource": "deployments/payments-api"})
        # still an invalid call for the metrics, but the message says how to fix it
        assert out.startswith("ERROR: invalid resource")
        assert 'resource="deployments", name="payments-api"' in out
