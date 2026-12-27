#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
swift build --package-path macos -c release
bin="$(swift build --package-path macos -c release --show-bin-path)"
mkdir -p .build dist
work="$(mktemp -d .build/mac.XXXXXX)"
trap 'rm -rf "$work"' EXIT
app="$work/The Progress Bar.app"
resources="$app/Contents/Resources"
mkdir -p "$resources" "$app/Contents/MacOS" "$work/Icon.iconset"
cp "$bin/ProgressBar" "$app/Contents/MacOS/"
cp macos/Info.plist "$app/Contents/"
cp windows/tests/desktop.json "$resources/demo.json"
cp LICENSE "$resources/"
swiftc macos/Sources/Brand.swift macos/Tools/Icon.swift -o "$work/icon"
"$work/icon" "$work/Icon.iconset"
iconutil -c icns "$work/Icon.iconset" -o "$resources/ProgressBar.icns"
plutil -lint "$app/Contents/Info.plist"
codesign --force --sign - "$app"
codesign --verify --strict "$app"
target="dist/The Progress Bar.app"
if [[ -e "$target" ]]; then
    mv "$target" "$work/previous.app"
fi
mv "$app" "$target"
ditto -c -k --keepParent "$target" "dist/The-Progress-Bar-macOS-$(uname -m).zip"
echo "Готово: $target"
