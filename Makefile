PYTHON ?= python3
RUFF ?= ruff
MYPY ?= mypy

.PHONY: check test lint typecheck format js-check

check: lint typecheck js-check test

test:
	$(PYTHON) -m pytest

lint:
	$(RUFF) check .
	$(RUFF) format --check .

typecheck:
	$(MYPY)

format:
	$(RUFF) check --fix .
	$(RUFF) format .

js-check:
	node --input-type=module --check < desktop/plugin.js
	node scripts/build_desktop_plugin.mjs --check
	node --test 'desktop/tests/**/*.test.mjs'
	node --check dashboard/dist/index.js
