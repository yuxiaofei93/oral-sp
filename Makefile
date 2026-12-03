.PHONY: api-install api-test api-lint web-install web-test web-build deploy-test test \
	deploy-init deploy-update deploy-reinit

SITE_ENV ?= $(wildcard ./site.env)

api-install:
	python3 -m venv .venv
	.venv/bin/python -m pip install -c apps/api/constraints.txt -e "./apps/api[dev]"

api-test:
	.venv/bin/python -m pytest apps/api

api-lint:
	.venv/bin/python -m ruff check apps/api

web-install:
	npm --prefix apps/web install

web-test:
	npm --prefix apps/web test

web-build:
	npm --prefix apps/web run build

deploy-test:
	.venv/bin/python -m pytest -q deploy

test: api-test web-test web-build deploy-test

deploy-init: ORALSP_RELEASE_MODE := install
deploy-update: ORALSP_RELEASE_MODE := update
deploy-reinit: ORALSP_RELEASE_MODE := reinstall

deploy-init deploy-update deploy-reinit: export ORALSP_MAKE_SITE_ENV := $(SITE_ENV)
deploy-init deploy-update deploy-reinit:
	@test -x .venv/bin/python || { printf '%s\n' '请先运行 python3 -m venv .venv 创建虚拟环境。' >&2; exit 1; }
	@set -- "$(ORALSP_RELEASE_MODE)"; \
	if [ -n "$$ORALSP_MAKE_SITE_ENV" ]; then set -- "$$@" --env "$$ORALSP_MAKE_SITE_ENV"; fi; \
	exec .venv/bin/python deploy/release.py "$$@"
