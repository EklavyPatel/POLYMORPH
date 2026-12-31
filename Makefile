SHELL := /bin/bash
export PYTHONPATH := $(CURDIR)/backend/src
export PATH := $(CURDIR)/backend/.venv/bin:$(PATH)
RUN = cd backend &&
.PHONY: setup doctor dev test lint format typecheck migrate demo test-contracts verify clean contracts codex-health codex-smoke coverage
setup:
	./scripts/bootstrap.sh
doctor:
	$(RUN) python -m pip check
	$(RUN) python -c 'import fastapi, uvicorn, pydantic, sqlalchemy, alembic, httpx, python_multipart, tree_sitter, tree_sitter_cpp, pytest, dotenv, polymorph.main; print("Core imports OK")'
	@for cmd in git docker codex; do $$cmd --version || true; done
dev:
	$(RUN) python -c 'import uvicorn; from polymorph.main import app,Settings; c=Settings.load(); uvicorn.run(app,host=c.app_host,port=c.app_port,workers=1,access_log=False,proxy_headers=False)'
test:
	$(RUN) python -m pytest -q tests
test-contracts:
	$(RUN) python -m pytest -q tests/test_contracts.py
lint:
	$(RUN) ruff check src tests alembic ../scripts && ruff format --check src tests alembic ../scripts
format:
	$(RUN) ruff format src tests alembic ../scripts
typecheck:
	$(RUN) python -m mypy src
migrate:
	$(RUN) alembic upgrade head && alembic check
demo:
	$(RUN) python -m polymorph.demo
contracts:
	$(RUN) python ../scripts/contracts.py
codex-health:
	$(RUN) APP_ENV=development APP_HOST=127.0.0.1 ENABLE_CODEX_PROVIDER=true python -m polymorph.ai --health
codex-smoke:
	$(RUN) APP_ENV=development APP_HOST=127.0.0.1 ENABLE_CODEX_PROVIDER=true python -m polymorph.ai --generate
coverage:
	$(RUN) if python -c 'import pytest_cov' 2>/dev/null; then python -m pytest -q tests --cov=polymorph --cov-report=term-missing; else python ../scripts/line_coverage.py; fi
verify: doctor migrate lint coverage demo typecheck
clean:
	rm -rf backend/.pytest_cache backend/.ruff_cache backend/.mypy_cache
