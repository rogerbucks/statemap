# Local gate. No cloud CI: main takes only changes whose `make check` passes on this machine.
PY := python3
RUFF := $(shell command -v ruff >/dev/null 2>&1 && echo ruff || (command -v uvx >/dev/null 2>&1 && echo "uvx ruff"))

.PHONY: check lint test eval gold hooks install

check: lint test eval

lint:
	@if [ -n "$(RUFF)" ]; then $(RUFF) check .; else echo "ruff not available: lint skipped"; fi

test:
	$(PY) -m unittest discover -s tests

# Score the deterministic pipeline on the planted-defect fixtures, and planning on the tasks fixture.
eval:
	@sh evals/run_gold.sh > /dev/null && echo "eval: shop fixture passes"
	@sh evals/run_ui_gold.sh > /dev/null && echo "eval: notes (UI) fixture passes"
	@sh evals/run_plan_gold.sh > /dev/null && echo "eval: tasks (planning) fixture passes"
	@sh evals/run_deploy_gold.sh > /dev/null && echo "eval: edge and cluster (deployment) fixtures pass"

# Refresh the gold fragments' hashes after editing the fixture code.
gold:
	$(PY) evals/fixtures/shop/make_gold.py
	$(PY) evals/fixtures/expenses/make_gold.py
	$(PY) evals/fixtures/notes/make_gold.py
	$(PY) evals/fixtures/tasks/make_gold.py
	$(PY) evals/fixtures/edge/make_gold.py
	$(PY) evals/fixtures/cluster/make_gold.py

hooks:
	git config core.hooksPath .githooks
	chmod +x .githooks/pre-push
	@echo "pre-push hook installed (runs make check)"

# Copy the skill into the user's Claude Code skills folder as a generated, read-only copy.
install:
	sh scripts/install.sh
