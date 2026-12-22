#!/usr/bin/env bash
# Check the test station without starting, switching or installing an application.
set -euo pipefail
root="$(cd "$(dirname "$0")/../../.." && pwd)"
cd "$root"
dev="${DEVECO_HOME_WSL:-/mnt/c/Program Files/Huawei/DevEco Studio}"
target="${ERP_HARMONY_EMULATOR:-127.0.0.1:5555}"
[[ $target =~ ^127\.0\.0\.1:[0-9]+$ ]] || { echo "Expected a loopback emulator"; exit 2; }
hdc="$dev/sdk/default/openharmony/toolchains/hdc.exe"
[[ -f "$dev/tools/hvigor/bin/hvigorw.bat" && -f "$dev/tools/ohpm/bin/ohpm.bat" &&
   -x "$dev/tools/node/node.exe" && -x "$dev/jbr/bin/java.exe" && -x "$hdc" ]]
if [[ -d "$root/deps" ]]; then export PYTHONPATH="$root/deps"; fi
date -u +%FT%TZ
python3 -B - "$dev" <<'PY'
from pathlib import Path
import json, platform, sys
from importlib.metadata import version
base = Path(sys.argv[1])
for path in ('product-info.json','sdk/default/sdk-pkg.json','tools/hvigor/hvigor/package.json'):
    raw = json.loads((base / path).read_text())
    data = raw.get('data',raw)
    print(data.get('name') or data['displayName'],data['version'], 'API '+data['apiVersion'] if 'apiVersion' in data else '')
    if 'apiVersion' in data and int(data['apiVersion']) != 24:
        raise SystemExit('Check build target and SDK declarations')
print('WSL',platform.freedesktop_os_release()['PRETTY_NAME'],'Python',platform.python_version())
for package in ('fastapi','uvicorn','asyncpg','openpyxl'):
    print(package, version(package))
if sys.version_info < (3,12):
    raise SystemExit('Python >= 3.12 required')
PY
docker version --format 'Docker {{.Server.Version}}'
printf 'DevEco Node '
"$dev/tools/node/node.exe" --version
printf 'hdc '
"$hdc" -v
"$hdc" list targets | tr -d '\r' | grep -Fx "$target"
"$hdc" -t "$target" shell 'echo Model=$(param get const.product.model) API=$(param get const.ohos.apiversion) ABI=$(param get const.product.cpu.abilist)'
command -v curl >/dev/null
command -v curl.exe >/dev/null
echo 'Toolchain and the selected target are reachable. No certificate or physical device was checked.'
