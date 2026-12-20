.DEFAULT_GOAL := check

SHELL := /bin/bash -euo pipefail

.PHONY: install-deps
install-deps:
	uv sync --all-groups --locked

.PHONY: lint
lint:
	bun fmt --check
	uv run --locked ruff check
	uv run --locked ruff format --check

.PHONY: lint-fix
lint-fix:
	bun fmt
	uv run --locked ruff check --fix
	uv run --locked ruff format

.PHONY: check-types
check-types:
	uv run --locked ty check .

.PHONY: check-deps
check-deps:
	uv run --locked deptry .

.PHONY: check-vulns
check-vulns:
	uv tool run --python '>=3.13,<3.15' --exclude-newer 3d --no-build 'pysentry-rs>=0.5.0' .

.PHONY: check-config
check-config:
	env -i PATH="$$PATH" HOME="$$HOME" uv run --locked --no-dev --env-file .env.example python -c 'import config'

.PHONY: check-static
check-static: lint check-types check-deps check-config
	lefthook validate
	actionlint

.PHONY: check-static-fix
check-static-fix: lint-fix
	$(MAKE) check-static

.PHONY: check
check: check-static check-vulns

.PHONY: check-fix
check-fix: lint-fix
	$(MAKE) check

.PHONY: ensure-env
ensure-env:
	if [ ! -e .env ] && [ ! -L .env ]; then (umask 077 && cp .env.example .env); fi
