#!/usr/bin/env bash
# 网页改过以后 pages.patch 套不上时用：以补丁上次提交时的网页为起点做三方合并，再写回补丁。
# 两边改了同一处会停下来，改好 .stage/repatch 里标出的文件，再加 --continue 运行一次。
set -euo pipefail
cd "$(dirname "$0")/../../.."
root="$PWD" work="$PWD/apps/harmony/.stage/repatch" patch=apps/harmony/web/pages.patch
save() { git add -A && git -c user.name=repatch -c user.email=repatch@localhost commit -q --allow-empty -m "$1"; }
if [[ "${1:-}" != --continue ]]; then
  base="$(git log -1 --format=%H -- "$patch")"
  rm -rf "$work"
  mkdir -p "$work"
  git archive "$base" apps/web/src | tar -x -C "$work" --strip-components=3
  cd "$work"
  git init -q -b web
  save 起点
  git switch -q -c harmony
  git -C "$root" show "$base:$patch" | git apply
  save 鸿蒙的改动
  git switch -q web
  git rm -rq .
  cp -R "$root/apps/web/src/." .
  save 现在的网页
  git switch -q harmony
  if ! git -c user.name=repatch -c user.email=repatch@localhost merge -q --no-edit web; then
    echo "以上文件两边都改了，在 $work 里改好，再运行：bash apps/harmony/tools/repatch.sh --continue" >&2
    exit 1
  fi
else
  cd "$work"
  if git grep -nE '^(<<<<<<<|>>>>>>>) '; then
    echo '上面几处还没改完' >&2
    exit 1
  fi
  save 合并
fi
git diff web harmony > "$work.patch"      # 先写在旁边，中途出错时原来的补丁还在
mv "$work.patch" "$root/$patch"
echo '补丁已更新，接着运行 make harmony-check'
