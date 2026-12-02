#!/bin/bash
# Multi-model comparison: every model in models.yaml, one at a time in memory (two ~17 GB
# models do not fit together), each loaded at context 32768, all scenarios x REPEATS with
# fix verification, then `kira compare`. Ids, labels and efforts come only from
# models.yaml. At the end the first model of the list is loaded again.
#
#   caffeinate -i scripts/compare-models.sh 2>&1 | tee ~/kira-compare.log
#   REPEATS=1 caffeinate -i scripts/compare-models.sh     # quicker trial
#
# Needs: LM Studio running (the `lms` CLI in ~/.lmstudio/bin), the kind cluster, `make rbac`.
set -u
cd "$(dirname "$0")/.." || exit 1
L="${LMS:-$HOME/.lmstudio/bin/lms}"
REPEATS="${REPEATS:-3}"
CONTEXT="${CONTEXT:-32768}"
LIST="$(mktemp)"
trap 'rm -f "$LIST"' EXIT

uv run python -c '
from pathlib import Path
from kira.compare import load_models_file
for s in load_models_file(Path("models.yaml")):
    print("\t".join([s.id, s.label, ",".join(s.efforts)]))
' > "$LIST" || { echo "cannot read models.yaml"; exit 1; }

echo "=== $(date '+%F %T') START  repeats=$REPEATS  context=$CONTEXT"
cat "$LIST"
"$L" server start 2>&1 | tail -1

while IFS=$'\t' read -r id label efforts <&3; do
  echo
  echo "=== $(date +%T) MODEL $id  efforts=$efforts"
  "$L" unload --all 2>&1 | tail -1
  "$L" load "$id" --context-length "$CONTEXT" -y 2>&1 | tr '\r' '\n' | grep -E 'loaded|rror' | tail -1
  "$L" ps 2>&1 | sed -n 3p
  uv run kira bench --model "$id" --model-label "$label" --efforts "$efforts" \
    --repeats "$REPEATS" --verify-fix
  echo "=== $(date +%T) END $id exit=$?"
done 3< "$LIST"

echo
echo "=== $(date +%T) COMPARE"
uv run kira compare

first="$(head -n 1 "$LIST" | cut -f1)"
"$L" unload --all 2>&1 | tail -1
"$L" load "$first" --context-length "$CONTEXT" -y 2>&1 | tr '\r' '\n' | grep -E 'loaded|rror' | tail -1
echo "=== $(date '+%F %T') ALL DONE"
