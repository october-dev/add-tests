# TESTS.md: tests added by add-tests

Original commit `d88148dcffc3`; branch `add-tests/2026-11-24`; generated 2026-11-24.

## Before and after

| metric | before | after |
|---|---|---|
| tests | 2 | 6 |
| passing | 2 | 6 |
| failing | 0 | 0 |
| skipped | 0 | 0 |
| pass rate | 100.0% | 100.0% |
| line coverage | 100.0% | 100.0% |

## New tests (4)

| test | kind | file | what it checks | expected outcome | status |
|---|---|---|---|---|---|
| streak multiplies and a miss resets it | unit | `js/test/score.test.js` | Combo streak scoring across a miss | 40 points for hit, hit, miss, hit | PASS |
| rejects non-array input | unit | `js/test/score.test.js` | Input validation | TypeError | PASS |
| test_overflow_is_returned | unit | `py/tests/test_inventory.py` | Stack limit overflow | 3 items returned, stack capped at 5 | PASS |
| test_rejects_non_positive | unit | `py/tests/test_inventory.py` | Quantity validation | ValueError | PASS |

## Safety checks

- Existing tests that passed before and still pass: all
- Lines removed from pre-existing test files: none
- The original checkout was never written to (see `add_tests.py verify`).

## Commits on this branch

- de5a734 Add combo and inventory limit tests

## Reproduce

```bash
./run_tests.sh      # or run_tests.ps1 on Windows
```

Per-test logs: `add-tests-evidence/after/results.md`, `junit.xml`, `results.json`.
