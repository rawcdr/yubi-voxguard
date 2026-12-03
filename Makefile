.PHONY: install run test lint format typecheck check

UV ?= uv

install:
	$(UV) sync

run:
	$(UV) run uvicorn voxguard.main:app --host 0.0.0.0 --port 8000 --reload

test:
	$(UV) run pytest

lint:
	$(UV) run ruff check .

format:
	$(UV) run ruff format .

typecheck:
	$(UV) run mypy src scripts alembic

check: lint
	$(UV) run ruff format --check .
	$(MAKE) typecheck
	$(MAKE) test
