#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p .build
swiftc -parse-as-library macos/Sources/Core/*.swift macos/Tests/Checks.swift -o .build/mac-checks
"${PYTHON:-python3}" - <<'PY' | .build/mac-checks
import json
from pathlib import Path
fixtures = json.loads(Path("tests/presets.json").read_text())
for item in fixtures["cases"] + [{"fields": case} for case in fixtures["invalid"]]:
    task = dict(id="run", title="Example", **item["fields"])
    snapshot = json.dumps(dict(version=1, tasks=[task]))
    print(json.dumps(dict(snapshot=snapshot, expected=item if "headline" in item else None)))
PY
"${PYTHON:-python3}" macos/Tests/HTTP.py .build/mac-checks
if [[ "${1:-}" == "--integration" ]]; then
    "${PYTHON:-python3}" windows/tests/integration.py --reader .build/mac-checks
fi
