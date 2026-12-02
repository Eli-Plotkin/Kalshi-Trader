# The gates (docs/repo-structure.md). `make check` is the full gate: the pre-commit hook and CI
# run exactly this. Protected file: agents cannot edit it.
.PHONY: check imports rules test commits live

# Use the repo's venv when there is one (locally); plain python otherwise (CI).
BIN := $(if $(wildcard venv/bin/python),venv/bin/,)
PY := $(BIN)python
export PYTHONPATH := src

# The tests run with no Kalshi credentials at all: nothing reads settings at import (rule D2), and
# removing them here means a test that needs real ones fails instead of quietly using them.
TEST_ENV := env -u API_KEY_ID -u PRIVATE_KEY_PATH -u KALSHI_ENV

# Full gate.
check: imports test commits

# Fast structural checks (sections A to E). The edit hook runs this.
imports: rules
	$(BIN)lint-imports --no-cache

rules:
	$(PY) scripts/gates/check_rules.py

# Tests, then the test-count floor (H1).
test:
	@mkdir -p .gate
	$(TEST_ENV) $(PY) -m pytest -q --junitxml=.gate/junit.xml
	$(PY) scripts/gates/check_test_floor.py .gate/junit.xml

# Migration commit labels and pure moves (H2, H3).
commits:
	$(PY) scripts/gates/check_commits.py

# Checks against real outside services (needs the network; not part of `make check`).
live:
	$(TEST_ENV) $(PY) -m pytest -q -s -m live tests/live
