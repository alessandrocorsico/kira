# KIRA - common tasks. Run `make help`.
SHELL := /bin/bash
CLUSTER := kira
CONTEXT := kind-$(CLUSTER)
EFFORTS ?= low,medium,high
REPEATS ?= 1
S ?= s01
EFFORT ?= high

.PHONY: help tools-check runtime cluster rbac setup selftest check run bench report test clean cluster-down runtime-stop

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

tools-check: ## Check that the CLI tools are installed
	@for t in docker kind kubectl uv; do \
	  if command -v $$t >/dev/null; then printf "  %-8s ok  (%s)\n" $$t "$$(command -v $$t)"; \
	  else printf "  %-8s MISSING -> brew install %s\n" $$t $$t; fi; done
	@docker info >/dev/null 2>&1 && echo "  docker   daemon reachable" || echo "  docker   daemon NOT reachable -> make runtime"

runtime: ## Start Colima (Docker runtime VM: 4 CPU, 4 GB RAM)
	colima start --cpu 4 --memory 4 --disk 40 --vm-type vz

runtime-stop: ## Stop Colima
	colima stop

cluster: ## Create the kind cluster `kira`
	@kind get clusters 2>/dev/null | grep -qx $(CLUSTER) && echo "cluster $(CLUSTER) already exists" || kind create cluster --config cluster/kind-config.yaml
	kubectl --context $(CONTEXT) wait --for=condition=Ready nodes --all --timeout=120s
	kubectl --context $(CONTEXT) get nodes

rbac: ## Create the read-only identity used by the agent
	bash scripts/make-reader-kubeconfig.sh

setup: tools-check cluster rbac ## Cluster + read-only identity + Python deps
	uv sync

selftest: ## Prove every scenario is broken and solvable (no LLM, ~5 min)
	uv run kira selftest

check: ## Verify cluster, RBAC and LM Studio (model, tool calling, effort)
	uv run kira check

run: ## Run the agent on one scenario with live output: make run S=s03 EFFORT=high
	uv run kira run $(S) --effort $(EFFORT) --verify-fix

bench: ## Full benchmark: make bench EFFORTS=low,medium,high REPEATS=1
	uv run kira bench --efforts $(EFFORTS) --repeats $(REPEATS) --verify-fix

report: ## Rebuild the report of the latest run
	uv run kira report

test: ## Unit tests (no cluster, no LLM)
	uv run pytest -q

clean: ## Delete leftover scenario namespaces
	@for ns in $$(kubectl --context $(CONTEXT) get ns -l kira.dev/benchmark=true -o name); do \
	  kubectl --context $(CONTEXT) delete $$ns --wait=false; done

cluster-down: ## Delete the kind cluster
	kind delete cluster --name $(CLUSTER)
