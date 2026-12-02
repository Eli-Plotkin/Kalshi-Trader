# The gates (docs/repo-structure.md). `make check` is the full gate: the pre-commit hook and CI
# run exactly this. Protected file: agents cannot edit it.
.PHONY: check imports rules test commits

# Use the repo's venv when there is one (locally); plain python otherwise (CI).
BIN := $(if $(wildcard venv/bin/python),venv/bin/,)
PY := $(BIN)python
export PYTHONPATH := src:.

# Fake credentials: the old kalshi/config.py raises at import without them. Real ones never reach
# the tests. Becomes unnecessary once settings follow rules D1 and D2.
TEST_ENV := API_KEY_ID=gate-dummy PRIVATE_KEY_PATH=/nonexistent/gate.pem KALSHI_ENV=demo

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
