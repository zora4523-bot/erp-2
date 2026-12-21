PYTHON ?= python3.12
APP_PY ?= .venv-app/bin/python
SUITES := flow fund_transfer people queries load sheets move profit_export retail_core retail exchange product_kits invoices order_report trade_compare commission inventory_flow customer_prices
SUITES += commission_tools
SUITES += order_tools
SUITES += retail_picks
SUITES += transfer_log
SUITES += kit_image
SUITES += product_batch
SUITES += move_tools
SUITES += exchange_tools
SUITES += money_export
SUITES += compare_tools
SUITES += invoice_tools
SUITES += ticket_tools
SUITES += inventory_tools
SUITES += tier_bulk
SUITES += line_import
SUITES += exchange_import
PORT ?= 1313
HOST ?= 127.0.0.1
APP_PORT ?= 8000

.PHONY: help app app-setup web test test-app test-web test-migrations api api-check docs serve verify

help:
	@printf '%s\n' 'make app-setup           安装进销存要用的东西（只要一次）' 'make app                 打开进销存，带示例数据' 'make -j6 test-app        进销存的服务端测试' 'make test-web            前端业务规则测试' 'make test-migrations     跨工作树的迁移检查工具测试' 'make web                 改过页面以后重新打包' 'make api                 改过接口以后重新导出接口说明' 'make serve               本地文档站' 'make docs / make verify  生成文档站 / 测试、核对接口说明并检查文档'

app-setup:
	"$(PYTHON)" -m venv .venv-app
	"$(APP_PY)" -m pip install -r apps/server/requirements-dev.txt
	cd apps/web && npm ci && npm run build

app:
	"$(APP_PY)" apps/server/local.py --host "$(HOST)" --port "$(APP_PORT)"

web:
	cd apps/web && npm run build

test: test-app test-web test-migrations

test-web:
	node --test apps/web/tests/*.test.mjs

test-migrations:
	"$(APP_PY)" -B -m unittest discover -s tools/migration_check/tests

test-app: $(SUITES:%=test-app-%)

test-app-%:
	cd apps/server && "$(abspath $(APP_PY))" -B -W ignore -m unittest tests.test_$*

api:
	"$(APP_PY)" -B tools/app_openapi.py

api-check:
	"$(APP_PY)" -B tools/app_openapi.py --check

docs:
	sh tools/docs.sh build

serve:
	PORT="$(PORT)" sh tools/docs.sh serve

verify: test api-check docs
	"$(APP_PY)" -B tools/check_site.py
