PYTHON ?= python3.12
APP_PY ?= .venv-app/bin/python
SUITES := flow people queries load sheets move
PORT ?= 1313
HOST ?= 127.0.0.1
APP_PORT ?= 8000

.PHONY: help app app-setup web win-check win-package win-device test test-app api api-check docs serve verify

help:
	@printf '%s\n' 'make app-setup           安装进销存要用的东西（只要一次）' 'make app                 打开进销存，带示例数据' 'make -j6 test-app        进销存的全部测试' 'make web                 改过页面以后重新打包' 'make win-check           构建 Windows 技术验证版并跑单元测试' 'make win-package         Windows x64 上打包和验签' 'make win-device          已安装测试版的 Windows 桌面验证' 'make api                 改过接口以后重新导出接口说明' 'make serve               本地文档站' 'make docs / make verify  生成文档站 / 测试、核对接口说明并检查文档'

app-setup:
	"$(PYTHON)" -m venv .venv-app
	"$(APP_PY)" -m pip install -r apps/server/requirements-dev.txt
	cd apps/web && npm ci && npm run build

app:
	"$(APP_PY)" apps/server/local.py --host "$(HOST)" --port "$(APP_PORT)"

web:
	cd apps/web && npm run build

win-check:
	cd apps/desktop && npm ci --ignore-scripts && npm run win:check

win-package:
	cd apps/desktop && npm run win:package

win-device:
	cd apps/desktop && npm run win:device

test: test-app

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
