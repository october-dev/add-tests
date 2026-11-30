#!/usr/bin/env bash
# End-to-end check on a tiny synthetic JS + Python repo:
# the original stays untouched, tests are added and run in the copy, logs and TESTS.md are written.
# Needs git, node 20+ and python3. Usage: bash tests/selftest.sh   (PY=/path/to/python3 to pick an interpreter)
set -euo pipefail
PY="${PY:-python3}"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
T="$HERE/scripts/add_tests.py"
WORK="$(mktemp -d)"
[ -n "${KEEP:-}" ] || trap 'rm -rf "$WORK"' EXIT; echo "workdir $WORK"
ORIG="$WORK/original"
mkdir -p "$ORIG/js/src" "$ORIG/js/test" "$ORIG/py/tests"
cat > "$ORIG/js/package.json" <<'EOF'
{"name": "demo-js", "version": "1.0.0", "scripts": {"test": "node --test"}}
EOF
cat > "$ORIG/js/src/score.js" <<'EOF'
// Combo scoring for a tiny arcade game.
function comboScore(hits) {
  if (!Array.isArray(hits)) throw new TypeError("hits must be an array");
  let score = 0, streak = 0;
  for (const h of hits) {
    if (h) { streak += 1; score += 10 * streak; } else { streak = 0; }
  }
  return score;
}
module.exports = { comboScore };
EOF
cat > "$ORIG/js/test/score.test.js" <<'EOF'
const test = require("node:test");
const assert = require("node:assert");
const { comboScore } = require("../src/score");
test("single hit scores ten", () => { assert.strictEqual(comboScore([true]), 10); });
EOF
cat > "$ORIG/py/inventory.py" <<'EOF'
"""A tiny inventory with stack limits."""


class Inventory:
    def __init__(self, stack_limit=99):
        self.stack_limit = stack_limit
        self.items = {}

    def add(self, item, qty=1):
        if qty <= 0:
            raise ValueError("qty must be positive")
        have = self.items.get(item, 0)
        accepted = min(qty, self.stack_limit - have)
        self.items[item] = have + accepted
        return qty - accepted
EOF
touch "$ORIG/py/tests/__init__.py"
cat > "$ORIG/py/tests/test_inventory.py" <<'EOF'
import unittest
from inventory import Inventory


class InventoryTest(unittest.TestCase):
    def test_add_one(self):
        inv = Inventory()
        self.assertEqual(inv.add("gem"), 0)
EOF
printf 'requirements placeholder\n' > "$ORIG/py/requirements.txt"
git -C "$ORIG" init -q
git -C "$ORIG" add -A
git -C "$ORIG" -c user.name="Synthetic" -c user.email="synthetic@example.com" commit -qm "synthetic original"
ORIG_HEAD=$(git -C "$ORIG" rev-parse HEAD)

COPY="$WORK/copy"
# refusals: the copy may not be the original, nor live inside it
if "$PY" "$T" prepare "$ORIG" --work "$ORIG/inner" 2>/dev/null; then echo "should refuse a copy inside the original"; exit 1; fi
"$PY" "$T" prepare "$ORIG" --work "$COPY"
test "$(git -C "$COPY" remote get-url --push origin)" = "DISABLED-by-add-tests"
"$PY" "$T" survey --work "$COPY" --mode simple
grep -q "node" "$COPY/.add-tests/PLAN.md" && grep -q "python" "$COPY/.add-tests/PLAN.md"
(cd "$COPY/py" && "$PY" -c "pass")   # python stack runs from its root
"$PY" "$T" run --work "$COPY" --label before --coverage

# --- what the coding agent does: add tests in the project's own style and record them ---
cat >> "$COPY/js/test/score.test.js" <<'EOF'
test("streak multiplies and a miss resets it", () => {
  assert.strictEqual(comboScore([true, true, false, true]), 10 + 20 + 10);
});
test("rejects non-array input", () => { assert.throws(() => comboScore("x"), TypeError); });
EOF
cat >> "$COPY/py/tests/test_inventory.py" <<'EOF'


class InventoryLimitTest(unittest.TestCase):
    def test_overflow_is_returned(self):
        inv = Inventory(stack_limit=5)
        self.assertEqual(inv.add("ore", 8), 3)
        self.assertEqual(inv.items["ore"], 5)

    def test_rejects_non_positive(self):
        with self.assertRaises(ValueError):
            Inventory().add("ore", 0)
EOF
cat > "$COPY/.add-tests/new_tests.json" <<'EOF'
[
 {"name": "streak multiplies and a miss resets it", "file": "js/test/score.test.js", "kind": "unit",
  "checks": "Combo streak scoring across a miss", "expected": "40 points for hit, hit, miss, hit"},
 {"name": "rejects non-array input", "file": "js/test/score.test.js", "kind": "unit",
  "checks": "Input validation", "expected": "TypeError"},
 {"name": "test_overflow_is_returned", "file": "py/tests/test_inventory.py", "kind": "unit",
  "checks": "Stack limit overflow", "expected": "3 items returned, stack capped at 5"},
 {"name": "test_rejects_non_positive", "file": "py/tests/test_inventory.py", "kind": "unit",
  "checks": "Quantity validation", "expected": "ValueError"}
]
EOF
"$PY" "$T" run --work "$COPY" --label after --coverage
"$PY" "$T" catalog --work "$COPY"
git -C "$COPY" add -A
git -C "$COPY" -c user.name="Synthetic" -c user.email="synthetic@example.com" commit -qm "Add combo and inventory limit tests"
"$PY" "$T" catalog --work "$COPY"
"$PY" "$T" evidence --work "$COPY" --out "$WORK/evidence"
"$PY" "$T" verify --work "$COPY"
if "$PY" "$T" publish --work "$COPY" --remote origin 2>/dev/null; then echo "publish to the original must be refused"; exit 1; fi

"$PY" - "$COPY" "$WORK/evidence" <<'EOF'
import json, sys, pathlib
copy, ev = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
b = json.loads((copy / ".add-tests/runs/before/results.json").read_text())["totals"]
a = json.loads((copy / ".add-tests/runs/after/results.json").read_text())["totals"]
assert b["tests"] == 2 and b["passed"] == 2, b
assert a["tests"] == 6 and a["passed"] == 6 and a["failed"] == 0, a
tests_md = (copy / "TESTS.md").read_text()
assert tests_md.count("| PASS |") == 4, tests_md
assert "Add combo and inventory limit tests" in tests_md
assert "regression" not in tests_md.lower().split("safety checks")[1].split("\n")[1]
assert (copy / "add-tests-evidence/after/junit.xml").read_text().count("<testcase") == 6
assert (copy / "run_tests.sh").exists() and (copy / "run_tests.ps1").exists()
for f in ("TESTS.md", "metrics.json", "run_tests.sh", "logs/after/results.md"):
    assert (ev / f).exists(), f
print("selftest: checks OK")
EOF
test "$(git -C "$ORIG" rev-parse HEAD)" = "$ORIG_HEAD"
test -z "$(git -C "$ORIG" status --porcelain)"
bash "$COPY/run_tests.sh" >/dev/null 2>&1 && echo "selftest: run_tests.sh reproduces the run"
# 0.2.0: a rerun whose runner crashes must not report the previous run's results as a pass
printf 'process.kill(process.ppid, "SIGKILL");\n' > "$COPY/js/test/zz_crash.test.js"
printf 'raise SystemExit(3)\n' > "$COPY/py/tests/test_zz_crash.py"
"$PY" "$T" run --work "$COPY" --label after --force || true
"$PY" - "$COPY" <<'EOF'
import json, sys, pathlib
d = json.loads((pathlib.Path(sys.argv[1]) / ".add-tests/runs/after/results.json").read_text())
for s in d["stacks"]:
    rcs = [st["rc"] for st in s["steps"]]
    assert any(rc not in (0, None) for rc in rcs), (s["stack"], rcs)
    assert any(t["status"] == "FAIL" for t in s["tests"]), ("a crashed run reported no failure", s["stack"], s["tests"])
assert d["totals"]["failed"] >= 2, d["totals"]
print("selftest: crashed reruns are failures, stale results ignored")
EOF
rm -f "$COPY/js/test/zz_crash.test.js" "$COPY/py/tests/test_zz_crash.py"
# 0.2.1: cached runs keyed on the code; strict test matching (no phantom tests); verify sees edits to dirty files
"$PY" "$T" run --work "$COPY" --label after >/dev/null 2>&1 || true
printf '\n# changed\n' >> "$COPY/py/inventory.py"
"$PY" "$T" run --work "$COPY" --label after 2> "$WORK/rerun.log" >/dev/null || true
grep -q "changed since the cached run" "$WORK/rerun.log" || { echo "a stale cached run was reused"; exit 1; }
git -C "$COPY" checkout -q -- py/inventory.py
"$PY" - "$T" "$COPY" <<'EOF'
import importlib.util, sys, pathlib
spec = importlib.util.spec_from_file_location("at", sys.argv[1]); at = importlib.util.module_from_spec(spec); spec.loader.exec_module(at)
after = {"stacks": [{"tests": [{"suite": "tests.test_inv", "name": "test_bad_add", "status": "PASS", "seconds": 0.1},
                               {"suite": "a", "name": "test_x", "status": "PASS", "seconds": 0.1},
                               {"suite": "b", "name": "test_x", "status": "FAIL", "seconds": 0.1}]}]}
assert at.find_result(after, "add") is None, "a loose suffix must not match"
assert at.find_result(after, "test_bad_add")["status"] == "PASS"
assert at.find_result(after, "tests.test_inv::test_bad_add")["status"] == "PASS"
assert at.find_result(after, "test_x")["status"] == "AMBIGUOUS"
assert at.find_result(after, "a.test_x")["status"] == "PASS"
copy = pathlib.Path(sys.argv[2])
assert at.test_in_file(copy, {"name": "test_never_written", "file": "py/tests/test_inventory.py"}) == "NOT IN FILE"
assert at.test_in_file(copy, {"name": "test_x", "file": "py/tests/nope.py"}) == "MISSING FILE"
print("selftest: strict test matching and phantom tests OK")
EOF
V="$WORK/vorig"; mkdir -p "$V" && cd "$V" && git init -q -b main && printf 'a\n' > f.txt && git add -A && git -c user.name=t -c user.email=t@example.com commit -qm i
printf 'dirty\n' >> f.txt; cd "$WORK"
"$PY" "$T" prepare "$V" --work "$WORK/vcopy" >/dev/null 2>&1
"$PY" "$T" verify --work "$WORK/vcopy" >/dev/null 2>&1 || { echo "verify failed on an untouched original"; exit 1; }
printf 'more\n' >> "$V/f.txt"
if "$PY" "$T" verify --work "$WORK/vcopy" >/dev/null 2>&1; then echo "verify missed an edit to an already-modified file"; exit 1; fi
git -C "$V" branch extra
mv "$V" "$WORK/vgone"
if "$PY" "$T" verify --work "$WORK/vcopy" >/dev/null 2>&1; then echo "verify passed with the original missing"; exit 1; fi
echo "selftest: verify detects content edits and a missing original"

# 0.2.2: a repo with no tests yet has a baseline of 0 (not a failure); a cached run is reused when only add-tests' own
# files changed; a manifest test must be the whole name in its file and name its file.
N="$WORK/notests"; mkdir -p "$N/pkg"
printf 'def area(w, h):\n    return w * h\n' > "$N/pkg/geo.py"
printf '[project]\nname = "geo"\nversion = "0.1"\n' > "$N/pyproject.toml"
git -C "$N" init -q && git -C "$N" add -A && git -C "$N" -c user.name=S -c user.email=s@example.com commit -qm init
"$PY" "$T" prepare "$N" --work "$WORK/ncopy" >/dev/null 2>&1
"$PY" "$T" survey --work "$WORK/ncopy" >/dev/null 2>&1 || true
"$PY" "$T" run --work "$WORK/ncopy" --label before >/dev/null 2>&1 || true
"$PY" "$T" run --work "$WORK/ncopy" --label before 2> "$WORK/nrerun.log" >/dev/null || true
"$PY" - "$WORK/ncopy" "$WORK/nrerun.log" "$T" "$COPY" <<'PYN'
import json, sys, pathlib, importlib.util
nc = pathlib.Path(sys.argv[1])
d = json.loads((nc / ".add-tests/runs/before/results.json").read_text())
assert d["totals"]["failed"] == 0 and d["totals"]["tests"] == 0, ("no tests yet is a baseline of 0", d["totals"])
if d["stacks"]:
    assert all(s.get("no_tests") or not s["steps"] for s in d["stacks"]), d["stacks"]
log = pathlib.Path(sys.argv[2]).read_text()
assert "cached" in log and d["stacks"], ("only add-tests' own files changed: the cache is reused", log)
spec = importlib.util.spec_from_file_location("at", sys.argv[3]); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
copy = pathlib.Path(sys.argv[4])
f = "py/tests/test_inventory.py"
assert m.test_in_file(copy, {"name": "test_overflow", "file": f}) == "NOT IN FILE", "part of a longer name is not the test"
assert m.test_in_file(copy, {"name": "test_overflow_is_returned", "file": f}) is None
assert m.test_in_file(copy, {"name": "test_overflow_is_returned"}) == "NO FILE GIVEN"
print("selftest: 0.2.2 no-tests baseline, cache, strict names OK")
PYN
# 0.2.3: every file is read and written as UTF-8 whatever the locale, and an ascii console never crashes
"$PY" - "$HERE/scripts/add_tests.py" <<'PYE'
import re, sys
src = open(sys.argv[1], encoding="utf-8").read()
bare = [m.group(0) for m in re.finditer(r"\.(read_text|write_text)\(([^()]|\([^()]*\))*\)", src) if "encoding" not in m.group(0) and "\"utf-8" not in m.group(0)]
assert not bare, bare
assert "reconfigure(errors" in src
print("selftest: 0.2.3 UTF-8 files and safe console OK")
PYE
echo "selftest: passed"
