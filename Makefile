PYTHON ?= python3
RUFF ?= ruff

.PHONY: check test lint format js-check

check: lint js-check test

test:
	$(PYTHON) -m pytest

lint:
	$(RUFF) check .
	$(RUFF) format --check .

format:
	$(RUFF) check --fix .
	$(RUFF) format .

js-check:
	node --input-type=module --check < desktop/plugin.js
	node --check dashboard/dist/index.js
