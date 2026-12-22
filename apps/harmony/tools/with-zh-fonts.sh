#!/usr/bin/env bash
# Scope font lookup to one WSL test command. Use already installed fonts, with no font redistribution.
set -euo pipefail
if [[ "$#" == 0 ]]; then echo 'Usage: bash tools/with-zh-fonts.sh command [args...]' >&2; exit 2; fi
command -v fc-list >/dev/null && command -v fc-match >/dev/null || { echo 'Install fontconfig for Linux browser tests' >&2; exit 2; }
if [[ -n "$(fc-list :lang=zh-cn family)" ]]; then
  exec "$@"
fi
fonts=/mnt/c/Windows/Fonts
[[ -r "$fonts/msyh.ttc" && -r "$fonts/msyhbd.ttc" && -r /etc/fonts/fonts.conf ]] ||
  { echo 'A Simplified Chinese font is required for text and layout acceptance.' >&2; exit 2; }
work=$(mktemp -d /tmp/erp2-fonts-XXXXXXXX)
trap 'rm -rf -- "$work"' EXIT
mkdir "$work/fonts" "$work/cache"
ln -s "$fonts/msyh.ttc" "$fonts/msyhbd.ttc" "$work/fonts/"
cat >"$work/fonts.conf" <<EOF
<?xml version="1.0"?>
<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">
<fontconfig>
  <cachedir>$work/cache</cachedir>
  <include>/etc/fonts/fonts.conf</include>
  <dir>$work/fonts</dir>
</fontconfig>
EOF
export FONTCONFIG_FILE="$work/fonts.conf"
[[ -n "$(fc-list :lang=zh-cn family)" ]] || { echo 'Cannot find Simplified Chinese font' >&2; exit 2; }
echo "WSL temporary font lookup: $(fc-match -f '%{family}' ':lang=zh-cn')"
"$@"
