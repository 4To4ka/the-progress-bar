#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p .build/mac-preview
swiftc -D DEBUG -parse-as-library macos/Sources/Core/*.swift \
    macos/Sources/{Monitor,Keychain,SourcesPage,Chart,Views}.swift \
    macos/Tests/Render.swift -o .build/mac-preview/render
.build/mac-preview/render
if [[ "${1:-}" == "--readme" ]]; then
    mkdir -p macos/screenshots
    cp -X .build/mac-preview/{menu-pinned,widget,tasks}-{light,dark}.png macos/screenshots/
fi
