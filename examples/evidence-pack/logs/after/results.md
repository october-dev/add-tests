# Test run: after

Run at 2026-11-24T21:55:13+00:00 on commit `d88148dcffc3`.

**6 tests: 6 PASS, 0 FAIL, 0 SKIP** (pass rate 100.0%, coverage 100.0%, 1.0 s)

## Environment

- os: Darwin 25.2.0
- machine: arm64
- python: 3.14.7
- node: v26.4.0

## Commands

- `js`: `node --test --test-reporter=junit --test-reporter-destination=<workdir>/copy/.add-tests/runs/after/node_js.results.xml --test-reporter=spec --test-reporter-destination=stdout --experimental-test-coverage` → exit 0, 0.46 s
- `py`: `/opt/homebrew/opt/python@3.14/bin/python3.14 -m unittest discover -v` → exit 0, 0.54 s

## Per-test results

| stack | suite | test | status | seconds |
|---|---|---|---|---|
| node:js | test | single hit scores ten | PASS | 0.002 |
| node:js | test | streak multiplies and a miss resets it | PASS | 0.001 |
| node:js | test | rejects non-array input | PASS | 0.001 |
| python:py | tests.test_inventory.InventoryLimitTest.test_overflow_is_returned | test_overflow_is_returned | PASS | 0.000 |
| python:py | tests.test_inventory.InventoryLimitTest.test_rejects_non_positive | test_rejects_non_positive | PASS | 0.000 |
| python:py | tests.test_inventory.InventoryTest.test_add_one | test_add_one | PASS | 0.000 |
