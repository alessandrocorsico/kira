from kira.kube import parse_fix


def test_fences_and_namespace_forcing():
    plan = parse_fix("```yaml\napiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: a\ndata: {x: '1'}\n```", "kira-s04")
    assert plan.parse_error is None
    assert plan.docs[0]["metadata"]["namespace"] == "kira-s04"


def test_rejects_secrets_rbac_and_other_namespaces():
    text = """
apiVersion: v1
kind: Secret
metadata: {name: s}
---
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRoleBinding
metadata: {name: x}
---
apiVersion: v1
kind: Service
metadata: {name: svc, namespace: kube-system}
---
apiVersion: v1
kind: Service
metadata: {name: ok}
spec: {ports: [{port: 80}]}
"""
    plan = parse_fix(text, "kira-s09")
    assert [d["metadata"]["name"] for d in plan.docs] == ["ok"]
    assert len(plan.rejected) == 3


def test_strips_server_fields():
    text = """
apiVersion: v1
kind: Service
metadata:
  name: svc
  uid: 123
  resourceVersion: "9"
  managedFields: [{}]
spec: {ports: [{port: 80}]}
status: {loadBalancer: {}}
"""
    doc = parse_fix(text, "ns").docs[0]
    assert "uid" not in doc["metadata"] and "status" not in doc and "managedFields" not in doc["metadata"]


def test_invalid_yaml():
    assert parse_fix("kind: [unclosed", "ns").parse_error
    assert parse_fix("", "ns").parse_error
