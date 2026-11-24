# add-tests plan

Survey of the working copy at original commit `d88148dcffc3` (simple mode).

| stack | root | framework | source files | test files | test cases | untested source files |
|---|---|---|---|---|---|---|
| node  | js | node-test | 1 | 1 | 1 | 0 |
| python  | py | unittest | 1 | 2 | 1 | 0 |

## node at `js`

- Dependencies are not installed; `run --install` will run the project's own install before testing.

## python at `py`


## Test types to add

1. Unit tests for the largest untested modules: real inputs, real outputs, edge cases and error paths.
2. Integration tests across module boundaries (storage, parsing, network handlers with local fakes).
3. For games: deterministic gameplay or simulation tests (fixed seed, fixed timestep, assert end state) and server room or matchmaking tests.
4. Regression tests for bugs visible in the history (fix commits without a test).

Never weaken or delete an existing test. Record every new test in `.add-tests/new_tests.json`.
