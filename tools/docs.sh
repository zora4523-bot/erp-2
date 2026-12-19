#!/bin/sh
# The optional Mac toolchain is private to this preview. The normal PATH works elsewhere.
set -eu
root=$(CDPATH='' cd "$(dirname "$0")/.." && pwd)
local_tools="$HOME/Library/Application Support/ERP2Docs/toolchain"
if [ -x "$local_tools/bin/hugo" ] && [ -x "$local_tools/go/bin/go" ]; then
  export PATH="$local_tools/bin:$local_tools/go/bin:$PATH"
fi
export GOWORK=off HUGO_MODULE_WORKSPACE=off
unset HUGO_MODULE_REPLACEMENTS
cd "$root/docs"
command -v hugo >/dev/null && command -v go >/dev/null || {
  echo 'Use Hugo 0.172.4 and Go 1.27.5. See README.md' >&2
  exit 1
}
case "${1:-build}" in
  build)
    hugo mod graph | grep -F "github.com/pgsty/oink@v1.9.1"
    hugo mod verify
    exec hugo --cleanDestinationDir --gc --minify --environment production --printPathWarnings --panicOnWarning
    ;;
  serve)
    port=${PORT:-1313}
    case "$port" in ''|*[!0-9]*) echo 'PORT must be numeric' >&2; exit 2;; esac
    exec hugo serve --bind 127.0.0.1 --baseURL "http://127.0.0.1:$port/" --port "$port" --renderToMemory --disableFastRender --noHTTPCache
    ;;
  *)
    echo 'Usage: sh tools/docs.sh [build|serve]' >&2
    exit 2
    ;;
esac
