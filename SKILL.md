---
name: add-tests
description: Add real, runnable tests to a COPY of a repository (local clone or GitHub fork, on a new branch) without ever touching the original, then run everything and produce an evidence pack - TESTS.md catalogue, per-test PASS/FAIL/SKIP logs (JUnit XML, JSON, Markdown), environment, commands, durations, coverage before and after, and a run_tests.sh / run_tests.ps1 that reproduces the run. Covers Node/TypeScript (Jest, Vitest, Mocha, node --test), Python (pytest, unittest), Go, Rust, Java (Gradle, Maven), PHP (PHPUnit), Dart/Flutter, .NET, Unity Test Framework (EditMode/PlayMode), Cocos Creator and Colyseus servers. Use when the user asks to "add tests to this repo", "raise test coverage", "make this repo more valuable as training or eval data", or "produce a test log for a buyer". Start with --mode simple to survey and plan only.
---

# add-tests

You (the coding agent) write the tests. `scripts/add_tests.py` keeps the work safe and the evidence honest: it makes the copy, detects stacks, runs suites with machine-readable reporters, logs every test, and builds the catalogue. `<skill-dir>` below is the folder holding this SKILL.md.

## Non-negotiables

- **Never modify the original.** All edits happen in the working copy that `prepare` creates. `prepare` refuses a working directory inside the original. Every later step refuses to run if a remote can push to the original, unless the user explicitly asked for `--allow-push-to-origin` at prepare time.
- **Never weaken or delete existing tests.** `catalog` flags any test that passed before and does not pass after, and any line removed from a pre-existing test file. If it flags anything, fix it before you finish.
- **Real behaviour over trivial asserts.** Every new test exercises real inputs and checks a specific outcome. No `assert true`, no snapshot of whatever the code happens to return, no mocking of the unit under test.
- **No network** beyond installing the project's own dependencies (`run --install`), the optional fork, and the optional push. **Never print secrets**: logs are scrubbed of common token formats, and you must not echo env files or credentials.
- **Push only to the fork, and only if the user asked.**

## Modes

| mode | what happens | time |
|---|---|---|
| **simple** (recommended first) | `prepare` plus `survey --mode simple`. Detects stacks, frameworks and existing tests, lists the largest untested files, and writes `.add-tests/PLAN.md`. Nothing is run and nothing is written to the repo. | minutes |
| **full** | the survey, a baseline run, writing tests, an after run, the catalogue, commits on the branch, and the evidence pack | as long as the suites take; each run is time-boxed |

## Steps

1. **Prepare the copy.** Ask whether to fork: if the user names a GitHub owner, fork into it, otherwise make a local clone.
   ```bash
   python3 <skill-dir>/scripts/add_tests.py prepare <original-path-or-url> --work <dir-outside-original> [--fork-owner <org-or-user>] [--branch add-tests/<date>]
   ```
   This records the original commit and working-tree state, creates the branch, and disables pushing to the original.
2. **Survey and plan:**
   ```bash
   python3 <skill-dir>/scripts/add_tests.py survey --work <dir> --mode simple   # or full
   ```
   Read `.add-tests/PLAN.md` with the user. In simple mode, stop here and hand over the plan.
3. **Baseline run** (full mode):
   ```bash
   python3 <skill-dir>/scripts/add_tests.py run --work <dir> --label before --coverage [--install] [--unity-editor <path>] [--timeout 1800] [--budget 7200]
   ```
   `--install` runs the project's own install (`npm ci`, `composer install`, `pub get`) and is the only network use. If a suite cannot run (toolchain missing, Unity editor path not given), the log says why. Record that in the summary, and never invent results.
4. **Write tests** in the project's own framework, folder layout and style. Work in this order: largest untested modules, then module boundaries (integration), then regressions for bugs seen in the history. For games:
   - **Simulation and gameplay:** seed every random source, step with a fixed timestep, and assert the end state, for example "after 600 ticks with seed 7 the wave spawner has produced 12 enemies".
   - **Unity:** EditMode tests for pure logic; PlayMode tests for scenes, using `[UnityTest]` coroutines with a fixed `Time.captureDeltaTime`.
   - **Cocos Creator:** move rules into plain TypeScript modules where needed and test them under Node with the project's Jest or Vitest. Do not change runtime behaviour.
   - **Colyseus and other game servers:** boot the server in-process (for example with `@colyseus/testing`), connect simulated clients, and assert room state, join and leave, reconnection and matchmaking rules.
   Record **every** new test in `.add-tests/new_tests.json`:
   ```json
   [{"name": "<test name as the runner reports it>", "file": "<path>", "kind": "unit|integration|simulation|server",
     "checks": "<what it checks, one line>", "expected": "<expected outcome>"}]
   ```
   If a new test exposes a real defect, keep it, mark it with the framework's expected-failure mechanism, and say so in `checks`. Never change product code to make a test pass unless the user asked.
5. **After run, catalogue, commit:**
   ```bash
   python3 <skill-dir>/scripts/add_tests.py run --work <dir> --label after --coverage
   python3 <skill-dir>/scripts/add_tests.py catalog --work <dir>      # exits non-zero if an old test regressed or was weakened
   git -C <dir> add -A && git -C <dir> commit -m "Add tests for <area>: <what they cover>"
   python3 <skill-dir>/scripts/add_tests.py catalog --work <dir>      # again, so TESTS.md lists the commits
   ```
   Make focused commits with clear messages. Keep `TESTS.md`, `run_tests.sh`, `run_tests.ps1` and `add-tests-evidence/` in the branch.
6. **Evidence pack and proof the original is untouched:**
   ```bash
   python3 <skill-dir>/scripts/add_tests.py evidence --work <dir> --out <evidence-dir>
   python3 <skill-dir>/scripts/add_tests.py verify --work <dir>
   ```
7. **Optional push,** only when the user asks, and only to the fork: `python3 <skill-dir>/scripts/add_tests.py publish --work <dir> --remote fork`.
7b. **Results are this run's only (0.2.0).** Before each suite runs, its own result file from an earlier run is removed, and reports in build-tool folders (Gradle, Maven, .trx) are read only if written during this run. The exit code is the truth: a suite that exits non-zero or times out without a failing test in its report gets a FAIL entry ("exited with code N"), so a crash or build error never reads as a pass.
8. **Report:** the before and after metrics (tests, pass rate, coverage), the number of new tests by kind, any suites that could not run and why, the commits, and where the evidence pack is.

## Recording a run video (games, optional)

Buyers often ask for a video next to the per-test log. `run_tests.sh` is plain shell, so wrap it with a screen recorder, for example:
- macOS: `ffmpeg -f avfoundation -i "1:none" -r 30 run.mp4` in a second terminal while `./run_tests.sh` runs
- Linux (X11): `ffmpeg -f x11grab -i :0.0 -r 30 run.mp4`
- Windows: `ffmpeg -f gdigrab -i desktop -r 30 run.mp4`
- Unity PlayMode: run without `-nographics` so the game view renders while tests play.
Store the video next to the evidence pack and mention it in TESTS.md. The script never records on its own.

## Resuming

Each stack's run is cached per label in `.add-tests/runs/<label>/`, keyed on the commit, the working-tree changes and the options. Re-running `run` skips a finished stack only when none of those changed; `--force` reruns it anyway. In `TESTS.md`, a new test is PASS or FAIL only when the run produced exactly that test: `NOT IN FILE` or `MISSING FILE` means the manifest names a test the code doesn't hold, `AMBIGUOUS` means several tests share the name (give the suite too), and `NOT RUN` means the runner never reported it. `prepare` on an existing working copy resumes instead of re-cloning.

A repo with no tests yet records a baseline of 0 tests (`no tests yet` in the stack's note), not a failing run. The cache key ignores add-tests' own files (`.add-tests/`, `run_tests.sh`, `run_tests.ps1`), so a re-run with nothing else changed reuses it. In `new_tests.json`, give every test its `file`: a test counts only when its whole name appears in that file (`test_add` does not match `test_add_missing`); otherwise `TESTS.md` shows `NO FILE GIVEN`, `MISSING FILE` or `NOT IN FILE`.
