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
SUITES += bundles
SUITES += sales_activity
SUITES += return_import
SUITES += combined_schema integrated_business
SUITES += acceptance_batches books business directory portal printing tracking trade vouchers ops_governance ops_config ops_integration ops_security
SUITES += report_snapshot
SUITES += ticket_info
SUITES += profit_sources
SUITES += order_product
SUITES += exchange_import
SUITES += inventory_finder
SUITES += move_notes
SUITES += isolation
SUITES += compare_stock
SUITES += demo
SUITES += archive purge
PORT ?= 1313
HOST ?= 127.0.0.1
APP_PORT ?= 8000
OPS_PORT ?= 8001
WEB_VERSION = $(shell python3 -c 'import json; print(json.load(open("apps/web/package.json"))["version"])')

.PHONY: help app app-setup web ops-web ops-user ios ios-check android android-check android-device android-release bundle bundle-sign test test-app test-web test-migrations api api-check docs serve verify

help:
	@printf '%s\n' 'make app-setup           安装进销存要用的东西（只要一次）' 'make app                 打开进销存和运营后台，带示例数据' 'make ops-user PHONE=… NAME=… ROLE=admin  建本机运营后台账号，要先开着 make app' 'make -j6 test-app        进销存的全部测试' 'make test-web            前端业务规则测试' 'make test-migrations     跨工作树迁移检查' 'make web                 改过客户页面以后重新打包' 'make ops-web             改过运营后台页面以后重新打包' 'make ios                 打测试包：打包页面、装进 iOS 工程并打开 Xcode' 'make ios-check           编译 iOS 工程并在模拟器里跑原生检查' 'make android             生成安卓调试 APK' 'make android-check       安卓单元测试和 lint' 'make android-device      已连接的模拟器上运行安卓测试' 'make android-release     固定 VITE_SERVER，生成未签名 APK 和 AAB' 'make bundle              打远程下发的页面包 .lab/bundle-版本号.zip；正式包加 SERVER=https://域名' 'make bundle-sign KEY=…   用私钥文件给页面包签名' 'make api                 改过接口以后重新导出接口说明' 'make serve               本地文档站' 'make docs / make verify  生成文档站 / 测试、核对接口说明并检查文档'

app-setup:
	"$(PYTHON)" -m venv .venv-app
	"$(APP_PY)" -m pip install -r apps/server/requirements-dev.txt
	cd apps/web && npm ci && npm run build
	cd apps/ops && npm ci && npm run build
	cd apps/mobile && npm ci

app:
	@test "$(APP_PORT)" != "$(OPS_PORT)" || { echo 'APP_PORT 和 OPS_PORT 不能一样，例如：make app APP_PORT=8010 OPS_PORT=8011'; exit 1; }
	@mkdir -p .lab
	@test -f .lab/ops_key || (umask 077 && "$(APP_PY)" -c "import secrets; print(secrets.token_hex(32))" > .lab/ops_key)
	@set -eu; \
	OPS_KEY="$$(cat .lab/ops_key)"; \
	OPS_WEB_DIR="$$(pwd)/apps/ops/dist"; \
	APP_PID=""; OPS_PID=""; \
	cleanup() { \
		if [ -n "$$OPS_PID" ]; then kill "$$OPS_PID" 2>/dev/null || true; fi; \
		if [ -n "$$APP_PID" ]; then kill "$$APP_PID" 2>/dev/null || true; fi; \
		wait 2>/dev/null || true; \
	}; \
	trap cleanup EXIT INT TERM; \
	ERP_ROLE=app ERP_OPS_KEY="$$OPS_KEY" "$(APP_PY)" apps/server/local.py --host "$(HOST)" --port "$(APP_PORT)" & \
	APP_PID=$$!; \
	i=0; \
	while [ $$i -lt 60 ]; do \
		if [ -f .lab/pgdata/postmaster.pid ] && [ -f .lab/pg.secret ] && "$(APP_PY)" -c "import socket,sys; s=socket.socket(); sys.exit(0 if s.connect_ex(('127.0.0.1', $(APP_PORT)))==0 else 1)"; then \
			break; \
		fi; \
		kill -0 "$$APP_PID" 2>/dev/null || wait "$$APP_PID"; \
		i=$$((i + 1)); \
		sleep 0.5; \
	done; \
	if [ $$i -ge 60 ]; then echo "主站启动超时"; exit 1; fi; \
	DB_URLS="$$("$(APP_PY)" -c "import json,pathlib; p=pathlib.Path('.lab/pgdata/postmaster.pid').read_text().splitlines()[3]; s=pathlib.Path('.lab/pg.secret').read_text(); print(json.dumps({n:f'postgresql://erp_app:{s}@127.0.0.1:{p}/{n}' for n in ('platform','biz0')}))")"; \
	(cd apps/server && export DB_URLS ERP_ROLE=ops ERP_OPS_KEY="$$OPS_KEY" ERP_OPS_WEB_DIR="$$OPS_WEB_DIR" PYTHONDONTWRITEBYTECODE=1 && exec "$(abspath $(APP_PY))" -m uvicorn erp.main:app --host "$(HOST)" --port "$(OPS_PORT)" --log-level warning) & \
	OPS_PID=$$!; \
	sleep 2; \
	kill -0 "$$OPS_PID" 2>/dev/null || { echo "运营后台没有启动，多半是 $(OPS_PORT) 端口被占用，换一个：make app OPS_PORT=8011"; exit 1; }; \
	DISPLAY_HOST="$(HOST)"; \
	if [ "$$DISPLAY_HOST" = "0.0.0.0" ]; then DISPLAY_HOST="127.0.0.1"; fi; \
	printf '\n  客户主站：http://%s:%s\n  运营后台：http://%s:%s\n  按 Ctrl+C 同时停止两个进程\n\n' "$$DISPLAY_HOST" "$(APP_PORT)" "$$DISPLAY_HOST" "$(OPS_PORT)"; \
	wait "$$APP_PID"

# 示例账号进不了运营后台：员工要有角色和动态码。读 .lab 里正在运行的本机数据库，不碰别的环境
ops-user:
	@test -n "$(PHONE)" -a -n "$(NAME)" || { echo '用法：make ops-user PHONE=手机号 NAME=姓名 ROLE=admin（角色还有 support、finance、release）'; exit 1; }
	@test -f .lab/pgdata/postmaster.pid -a -f .lab/ops_key || { echo '请先在另一个终端运行 make app'; exit 1; }
	@DB_OWNER_URLS="$$("$(APP_PY)" -c "import json,pathlib; p=pathlib.Path('.lab/pgdata/postmaster.pid').read_text().splitlines()[3]; s=pathlib.Path('.lab/pg.secret').read_text(); print(json.dumps({'platform': f'postgresql://erp_owner:{s}@127.0.0.1:{p}/platform'}))")"; \
	OPS_KEY="$$(cat .lab/ops_key)"; \
	cd apps/server && DB_OWNER_URLS="$$DB_OWNER_URLS" ERP_OPS_KEY="$$OPS_KEY" PYTHONDONTWRITEBYTECODE=1 "$(abspath $(APP_PY))" -m erp vendor "$(PHONE)" "$(NAME)" "$(or $(ROLE),admin)"

web:
	cd apps/web && npm run build

ops-web:
	cd apps/ops && npm run build

.PHONY: harmony-check harmony-lab
harmony-check:
	"$(abspath $(APP_PY))" -B apps/harmony/tests/check_emulator.py
	"$(abspath $(APP_PY))" -B apps/harmony/tests/check_export.py
	"$(abspath $(APP_PY))" -B apps/harmony/tests/check_import.py
	"$(abspath $(APP_PY))" -B apps/harmony/tests/check_menu.py
	"$(abspath $(APP_PY))" -B apps/harmony/tests/check_rewards.py
	"$(abspath $(APP_PY))" -B apps/harmony/tests/check_terminal.py
	"$(abspath $(APP_PY))" -B apps/harmony/tests/check_history.py
	"$(abspath $(APP_PY))" -B apps/harmony/tests/check_order_replies.py
	"$(abspath $(APP_PY))" -B apps/harmony/tests/check_lab.py
	ERP_PYTHON="$(abspath $(APP_PY))" bash apps/harmony/tools/verify.sh local

harmony-lab:
	ERP_PYTHON="$(abspath $(APP_PY))" bash apps/harmony/tools/verify.sh lab

ios:
	cd apps/web && VITE_SERVER_EDITABLE=1 npm run build
	cd apps/mobile && ./node_modules/.bin/cap sync ios && ./node_modules/.bin/cap open ios

ios-check:
	cd apps/web && VITE_SERVER_EDITABLE=1 npm run build
	cd apps/mobile && ./node_modules/.bin/cap sync ios
	sh tools/ios_check.sh

android:
	cd apps/web && VITE_SERVER_EDITABLE=1 npm run build
	cd apps/mobile && ./node_modules/.bin/cap sync android
	cd apps/mobile/android && ./gradlew :app:assembleDebug

android-check: android
	cd apps/mobile/android && ./gradlew :app:testDebugUnitTest :app:lintDebug

android-device: android
	cd apps/mobile/android && ./gradlew :app:connectedDebugAndroidTest

android-release:
	@test -n "$$VITE_SERVER" || { echo '请先设置正式服务器的 HTTPS 根地址 VITE_SERVER'; exit 1; }
	cd apps/web && VITE_SERVER_EDITABLE=0 npm run build
	cd apps/mobile && ./node_modules/.bin/cap sync android
	cd apps/mobile/android && ./gradlew :app:assembleRelease :app:bundleRelease

# 远程下发的页面包。正式包写死服务器地址，App 要认签名，所以要带上签名公钥 ERP_BUNDLE_KEYS
bundle:
	@test -z "$(SERVER)" || test -n "$$ERP_BUNDLE_KEYS" || { echo '正式页面包要用 ERP_BUNDLE_KEYS 指明签名公钥文件'; exit 1; }
	cd apps/web && VITE_SERVER="$(SERVER)" VITE_SERVER_EDITABLE=$(if $(SERVER),0,1) npm run build
	python3 tools/bundle.py pack apps/web/dist .lab/bundle-$(WEB_VERSION).zip

bundle-sign:
	@test -n "$(KEY)" || { echo '请用 KEY=私钥文件 指明签名用的私钥'; exit 1; }
	python3 tools/bundle.py sign .lab/bundle-$(WEB_VERSION).zip "$(KEY)"

test: test-app test-web test-migrations

test-web:
	node --test apps/web/tests/*.test.mjs apps/ops/tests/*.test.mjs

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

verify: test api-check ops-web docs
	"$(APP_PY)" -B tools/check_site.py
