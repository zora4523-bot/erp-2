#!/usr/bin/env bash
# 只看指定的模拟器：有别的 hdc 在上面跑测试或装包就返回 3。
# 目标只认紧跟在 hdc 后面的 -t。没写或认不出来时无法判断是哪台，也算占用。
set -euo pipefail
target="$1"
option="hdc(\\.exe)?[\"']? +-t +[\"']?([^\"' ]+)"
while read -r line; do
  [[ $line =~ $option && ${BASH_REMATCH[2]} != "$target" ]] && continue
  echo "Another device test is using $target. Wait, or start a second emulator." >&2
  exit 3
done < <(pgrep -af "hdc(\\.exe)?[\"']? .*(aa test|[^a-z]install )" || true)
