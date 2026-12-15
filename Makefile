PYTHON ?= python3
.PHONY: test smoke
smoke:
	@sh -n setup.sh && sh -n bin/polycrew
	@./bin/polycrew --version
	@$(PYTHON) -m unittest discover -s tests -p 'test_release.py'

test:
	@$(PYTHON) -m unittest discover -s tests -p 'test_*.py'
