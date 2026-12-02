#!/usr/bin/env bash
# Creates the read-only identity for the agent and writes .kira/reader.kubeconfig.
set -euo pipefail

CONTEXT="${KIRA_CONTEXT:-kind-kira}"
OUT="${KIRA_READER_KUBECONFIG:-.kira/reader.kubeconfig}"
K="kubectl --context ${CONTEXT}"

$K apply -f cluster/rbac-reader.yaml >/dev/null

echo "Waiting for the ServiceAccount token..."
for _ in $(seq 1 30); do
  TOKEN="$($K -n kira-system get secret kira-reader-token -o jsonpath='{.data.token}' 2>/dev/null | base64 --decode || true)"
  [ -n "${TOKEN}" ] && break
  sleep 1
done
[ -n "${TOKEN:-}" ] || { echo "token not created"; exit 1; }

SERVER="$(kubectl config view --raw --minify --context "${CONTEXT}" -o jsonpath='{.clusters[0].cluster.server}')"
CA="$(kubectl config view --raw --minify --context "${CONTEXT}" -o jsonpath='{.clusters[0].cluster.certificate-authority-data}')"

mkdir -p "$(dirname "${OUT}")"
umask 077
cat > "${OUT}" <<KUBECONFIG
apiVersion: v1
kind: Config
clusters:
  - name: kira
    cluster:
      server: ${SERVER}
      certificate-authority-data: ${CA}
users:
  - name: kira-reader
    user:
      token: ${TOKEN}
contexts:
  - name: kira-reader
    context:
      cluster: kira
      user: kira-reader
current-context: kira-reader
KUBECONFIG

echo "Wrote ${OUT}"
echo -n "reader can list pods:      "; kubectl --kubeconfig "${OUT}" auth can-i list pods -A || true
echo -n "reader can read secrets:   "; kubectl --kubeconfig "${OUT}" auth can-i get secrets -A || true
echo -n "reader can delete pods:    "; kubectl --kubeconfig "${OUT}" auth can-i delete pods -A || true
