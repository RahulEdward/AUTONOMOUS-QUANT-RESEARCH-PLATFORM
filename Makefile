# ==============================================================================
# AQRP - developer entry points
#
# Every target is a thin wrapper around a tool that can also be run directly;
# nothing here hides behaviour. `make help` lists them.
#
# On Windows without GNU make, run the underlying command shown in each recipe.
# ==============================================================================

PYTHON ?= python
PYTEST := $(PYTHON) -m pytest
RUFF   := $(PYTHON) -m ruff
MYPY   := $(PYTHON) -m mypy

.DEFAULT_GOAL := help
.PHONY: help install install-dev install-docs hooks format lint types arch test \
        test-unit test-integration cov bench check validate clean deps-compile \
        deps-sync docs build run

# ------------------------------------------------------------------------------
help:  ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

# --- environment --------------------------------------------------------------
install:  ## Install the runtime distribution
	$(PYTHON) -m pip install -e .

install-dev:  ## Install with development and test tooling
	$(PYTHON) -m pip install -e ".[dev]"

install-docs:  ## Install the documentation toolchain
	$(PYTHON) -m pip install -r requirements/docs.txt

hooks:  ## Install the pre-commit gate
	$(PYTHON) -m pre_commit install

# --- quality gates ------------------------------------------------------------
format:  ## Apply the formatter and safe lint fixes
	$(RUFF) format .
	$(RUFF) check . --fix

lint:  ## Check formatting and lint rules without changing anything
	$(RUFF) format --check .
	$(RUFF) check .

types:  ## Type-check src/aqrp in strict mode
	$(MYPY)

arch:  ## Verify the architecture contract
	$(PYTHON) scripts/check_architecture.py

# --- tests --------------------------------------------------------------------
test:  ## Unit, integration and architecture tiers
	$(PYTEST) -m "not performance"

test-unit:  ## Unit tier only (the fast loop)
	$(PYTEST) -m unit

test-integration:  ## Integration tier only
	$(PYTEST) -m integration

cov:  ## Tests with the branch-coverage gate
	$(PYTEST) -m "not performance" --cov --cov-report=term-missing --cov-report=html

bench:  ## Performance tier
	$(PYTEST) -m performance --benchmark-only --benchmark-columns=min,mean,max,stddev

# --- composite ----------------------------------------------------------------
check: lint types arch test  ## The full gate, cheapest failure first

validate:  ## Every Module 001 acceptance gate, with a report
	$(PYTHON) scripts/validate_foundation.py

# --- dependencies -------------------------------------------------------------
deps-compile:  ## Recompile every lock file from its .in declaration
	$(PYTHON) -m piptools compile --strip-extras --output-file=requirements.txt requirements.in
	$(PYTHON) -m piptools compile --strip-extras --output-file=requirements/test.txt requirements/test.in
	$(PYTHON) -m piptools compile --strip-extras --output-file=requirements/dev.txt requirements/dev.in
	$(PYTHON) -m piptools compile --strip-extras --output-file=requirements/docs.txt requirements/docs.in

deps-sync:  ## Install exactly what the dev lock file specifies
	$(PYTHON) -m piptools sync requirements/dev.txt

# --- documentation and build --------------------------------------------------
docs:  ## Serve the documentation locally
	$(PYTHON) -m mkdocs serve

build:  ## Build the distribution artefacts
	$(PYTHON) -m build

run:  ## Run the platform diagnostic
	$(PYTHON) -m aqrp doctor

# --- housekeeping -------------------------------------------------------------
clean:  ## Remove caches and build artefacts (leaves var/ and datasets/ alone)
	$(PYTHON) -c "import pathlib, shutil; \
[shutil.rmtree(p, ignore_errors=True) for p in pathlib.Path('.').rglob('__pycache__')]; \
[shutil.rmtree(p, ignore_errors=True) for p in ('build', 'dist', '.pytest_cache', '.mypy_cache', '.ruff_cache', 'htmlcov', '.benchmarks')]"
