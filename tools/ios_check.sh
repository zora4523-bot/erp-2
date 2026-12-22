#!/bin/sh
# 编译 iOS 工程，再把 apps/mobile/ios/Checks 和被测源码编成一个小程序，放进模拟器里跑。
# 用开着的模拟器；一台都没开就临时开一台，跑完关掉。
set -eu
cd "$(dirname "$0")/.."
build=$PWD/.lab/ios-build
app=apps/mobile/ios/App
mkdir -p "$build"

xcodebuild -project $app/App.xcodeproj -scheme App -configuration Debug -sdk iphonesimulator \
  -destination 'generic/platform=iOS Simulator' -derivedDataPath "$build" CODE_SIGNING_ALLOWED=NO build >"$build/build.log" 2>&1 ||
  { grep -E 'error:' "$build/build.log" || tail -20 "$build/build.log"; exit 1; }
echo "iOS 工程编译通过"

products=$build/Build/Products/Debug-iphonesimulator
set --
for map in "$build"/Build/Intermediates.noindex/GeneratedModuleMaps-iphonesimulator/*.modulemap; do
  set -- "$@" -Xcc "-fmodule-map-file=$map"
done
xcrun --sdk iphonesimulator swiftc -swift-version 5 -target "$(uname -m)-apple-ios16.0-simulator" -I "$products" "$@" \
  $app/App/ScanPlugin.swift $app/App/PrintPlugin.swift $app/App/FileExportPlugin.swift $app/App/SessionVaultPlugin.swift \
  apps/mobile/ios/Checks/*.swift "$products"/Capacitor.o "$products"/CapacitorObjC.o "$products"/CapacitorObjCShims.o -o "$build/checks"

# 只挑 iOS 的，手表和电视的模拟器跑不了
pick() {
  xcrun simctl list devices "$1" -j |
    python3 -c 'import json,sys; print(next((d["udid"] for k, v in sorted(json.load(sys.stdin)["devices"].items(), reverse=True) if ".iOS-" in k for d in v), ""))'
}
device=$(pick booted)
if [ -z "$device" ]; then
  device=$(pick available)
  [ -n "$device" ] || { echo "没有可用的 iOS 模拟器，先在 Xcode 里装一个"; exit 1; }
  xcrun simctl boot "$device"
  trap 'xcrun simctl shutdown "$device"' EXIT
  xcrun simctl bootstatus "$device" -b >/dev/null
fi
xcrun simctl spawn "$device" "$build/checks"
