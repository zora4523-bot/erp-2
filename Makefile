PYTHON ?= python3.12
TEST_PY ?= .venv/bin/python
LAB_PY ?= .venv-lab/bin/python
PORT ?= 1313

.PHONY: help setup test test-clients docs serve verify capacity lab-setup lab-odoo lab-pg

help:
	@printf '%s\n' 'make setup / make test   契约与规则检查' 'make serve               本地 Oink 文档站' 'make docs / make verify  构建 / 检查代码与文档' 'make capacity            容量模型' 'make lab-setup           准备隔离实验和固定版上游源码' 'make lab-pg / lab-odoo   传入 PG_BIN 运行临时数据库实验'

setup:
	"$(PYTHON)" -m venv .venv
	"$(TEST_PY)" -m pip install -r tests/requirements.txt

test:
	"$(TEST_PY)" -B -m unittest discover -s tests -v

test-clients:
	node --test tests/clients.test.mjs

capacity:
	"$(TEST_PY)" -B reference/capacity.py

docs:
	sh tools/docs.sh build

serve:
	PORT="$(PORT)" sh tools/docs.sh serve

verify: test test-clients docs
	"$(TEST_PY)" -B tools/check_site.py

lab-setup:
	"$(PYTHON)" -m venv .venv-lab
	"$(LAB_PY)" -m pip install -r tests/odoo/requirements.txt
	"$(LAB_PY)" -B tests/odoo/fetch.py .refs

lab-odoo:
	@test -x "$(PG_BIN)/pg_ctl" || (echo "Set PG_BIN to the PostgreSQL 18 bin directory" >&2; exit 2)
	"$(LAB_PY)" -B tests/odoo/run_lab.py --pg-bin "$(PG_BIN)" --refs .refs

lab-pg:
	@test -x "$(PG_BIN)/pg_ctl" || (echo "Set PG_BIN to the PostgreSQL 18 bin directory" >&2; exit 2)
	"$(TEST_PY)" -B tests/postgres/recover.py --pg-bin "$(PG_BIN)"
