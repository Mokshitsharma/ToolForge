PYTHON ?= python

.PHONY: test eval lint bench clean

test:
	$(PYTHON) -m pytest tests/ -v

eval:
	$(PYTHON) -m scripts.benchmark_specs

lint:
	$(PYTHON) -m ruff check .
	$(PYTHON) -m mypy

clean:
	rm -rf .pytest_cache generated/*
