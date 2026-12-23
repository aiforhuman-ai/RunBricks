PYTHON ?= python
.PHONY: test lint demo load package

test:
	$(PYTHON) -m pytest -q

lint:
	ruff check src tests examples
	ruff format --check src tests examples

demo:
	$(PYTHON) -m runbricks.cli dev

load:
	$(PYTHON) examples/load.py

package:
	$(PYTHON) -m build
