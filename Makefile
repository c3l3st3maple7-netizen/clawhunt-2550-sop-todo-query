PYTHON ?= python3

.PHONY: install migrate run gate bench

install:
	$(PYTHON) -m pip install -r requirements-dev.txt

migrate:
	$(PYTHON) -m alembic upgrade head

run:
	$(PYTHON) -m uvicorn --factory sop.main:build_app --port 8000

# Full quality gate: PostgreSQL 16.4 → schema reset → migration → ruff → mypy → pytest.
gate:
	PYTHON=$(PYTHON) sh scripts/test.sh

# 50,000-todo benchmark (writes docs/benchmark.txt, exits 1 if P95 >= 200 ms).
bench:
	$(PYTHON) -m scripts.bench_50k --rows 50000 --samples 40
