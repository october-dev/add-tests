#!/usr/bin/env bash
# Reproduces the add-tests run. Generated; safe to edit.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$ROOT/test-results"
status=0
(cd "$ROOT/js" && node --test --test-reporter=junit --test-reporter-destination="$ROOT/test-results/"node_js.results.xml --test-reporter=spec --test-reporter-destination=stdout --experimental-test-coverage) || status=1
(cd "$ROOT/py" && python3 -m unittest discover -v) || status=1
exit $status
