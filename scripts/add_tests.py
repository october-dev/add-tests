#!/usr/bin/env python3
"""add-tests: helper for a coding agent that adds real, runnable tests to a COPY of a repository.

The original repository is never modified. All work happens in a separate
working copy (a local clone, or a clone of a GitHub fork) on a new branch.

Subcommands:
  prepare  <original> --work DIR [--fork-owner OWNER] [--branch NAME] [--allow-push-to-origin]
           Make the working copy, create the branch, record the original commit.
  survey   --work DIR [--mode simple|full]
           Detect stacks, test frameworks, existing tests and gaps. Writes PLAN.md.
           Simple mode stops here: nothing is run or written into the repository.
  run      --work DIR --label before|after [--timeout S] [--install] [--coverage] [--unity-editor PATH] [--force]
           Run every detected suite, time-boxed, and log each test: JUnit XML, JSON, Markdown,
           raw logs, environment, commands and durations. Writes run_tests.sh / run_tests.ps1.
  catalog  --work DIR
           Build TESTS.md from .add-tests/new_tests.json (written by the agent) and the runs:
           test catalogue, before/after metrics, guard against weakened tests, commits made.
  evidence --work DIR --out DIR
           Copy the evidence pack (TESTS.md, logs, run script, metrics, commits) to a folder.
  verify   --work DIR
           Prove the original checkout is untouched (same HEAD, same working-tree status).
  publish  --work DIR --remote NAME
           Push the branch to a fork remote. Refuses the original unless allowed at prepare time.

Network: none, except installing the project's own dependencies (run --install), the optional
`gh repo fork`, and the optional publish. Secrets are never printed: logs are scrubbed of
common token formats. Python 3.9+ standard library only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

TOOL = "add-tests"
VERSION = "0.2.3"
STATE_DIR = ".add-tests"
SKIP_DIRS = {".git", "node_modules", "vendor", ".venv", "venv", "__pycache__", "Library", "Temp", "Logs", "obj", "bin",
             "build", "dist", "target", ".dart_tool", ".gradle", "Pods", STATE_DIR, "add-tests-evidence", "temp", "local"}
SECRET_RX = re.compile(r"(gh[pousr]_[A-Za-z0-9]{20,}|xox[abprs]-[A-Za-z0-9-]{10,}|sk-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}|"
                       r"AIza[0-9A-Za-z_-]{30,}|eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{10,}|"
                       r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----|"
                       r"(?i:(?:password|passwd|secret|token|api[_-]?key)\s*[=:]\s*)\S+)")


ANSI_RX = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def log(msg: str) -> None:
    print(f"[{TOOL}] {msg}", file=sys.stderr, flush=True)


def scrub(text: str) -> str:
    return SECRET_RX.sub("[redacted]", text)


def sh(cmd, cwd=None, timeout=600, env=None) -> dict:
    t0 = time.time()
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, timeout=timeout, check=False,
                           env={**os.environ, **(env or {})}, shell=isinstance(cmd, str))
        out = ANSI_RX.sub("", (p.stdout + p.stderr).decode("utf-8", "replace"))
        return {"rc": p.returncode, "out": out, "seconds": round(time.time() - t0, 2), "timed_out": False}
    except subprocess.TimeoutExpired as e:
        out = ((e.stdout or b"") + (e.stderr or b"")).decode("utf-8", "replace")
        return {"rc": None, "out": out, "seconds": round(time.time() - t0, 2), "timed_out": True}
    except OSError as e:
        return {"rc": None, "out": str(e), "seconds": 0.0, "timed_out": False}


def git(repo, *args, check=True) -> str:
    r = sh(["git", "-C", str(repo), *args], timeout=300)
    if check and r["rc"] != 0:
        raise SystemExit(f"[{TOOL}] git {' '.join(args[:2])} failed: {scrub(r['out'].strip())[:300]}")
    return r["out"].strip()


def status_hash(repo, method: int = 2, exclude: tuple = ()) -> str:
    """A fingerprint of the checkout's state. Method 1 (older states): the porcelain status only, which misses further
    edits to an already-modified file. Method 2: the status, the full diff against HEAD, the content of every untracked
    file and every ref (branches, tags, stash), so any write to the original changes it."""
    spec = (["--", "."] + [f":(exclude){x}" for x in exclude]) if exclude else []
    st = git(repo, "status", "--porcelain=v1", "--untracked-files=all", *spec)
    if method == 1:
        return hashlib.sha256(st.encode()).hexdigest()[:16]
    hh = hashlib.sha256(st.encode())
    hh.update(sh(["git", "-C", str(repo), "diff", "--binary", "HEAD", *spec], timeout=600)["out"].encode("utf-8", "replace"))
    hh.update(git(repo, "for-each-ref", "--format=%(refname) %(objectname)", check=False).encode())
    untracked = [ln[3:] for ln in st.splitlines() if ln.startswith("?? ")]
    for rel in sorted(untracked):
        f = Path(repo) / rel
        try:
            hh.update(rel.encode() + b"\0" + hashlib.sha256(f.read_bytes()).digest() if f.is_file() else rel.encode())
        except OSError:
            hh.update(rel.encode())
    return hh.hexdigest()[:16]


def state_path(work: Path) -> Path:
    return work / STATE_DIR / "state.json"


def load_state(work: Path) -> dict:
    p = state_path(work)
    if not p.exists():
        raise SystemExit(f"[{TOOL}] no {STATE_DIR}/state.json in the working copy; run `prepare` first")
    return json.loads(p.read_text("utf-8"))


def save_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def same_place(a: str, b: str) -> bool:
    try:
        return Path(a).expanduser().resolve() == Path(b).expanduser().resolve()
    except OSError:
        return a.rstrip("/").removesuffix(".git") == b.rstrip("/").removesuffix(".git")


def check_safe(work: Path, st: dict) -> None:
    """Refuse to work in the original, or in a copy that can push to the original, unless allowed."""
    if st.get("original_path") and same_place(str(work), st["original_path"]):
        raise SystemExit(f"[{TOOL}] the working copy is the original checkout; refusing")
    if st.get("allow_push_to_origin"):
        return
    for name in git(work, "remote").split():
        push = git(work, "remote", "get-url", "--push", name, check=False)
        target = st.get("original_path") or st.get("original_url") or ""
        if target and push and not push.startswith("DISABLED") and (same_place(push, target) or push.rstrip("/").removesuffix(".git") == target.rstrip("/").removesuffix(".git")):
            raise SystemExit(f"[{TOOL}] remote '{name}' can push to the original; refusing (pass --allow-push-to-origin at prepare time to override)")


# --------------------------------------------------------------------------
# prepare
# --------------------------------------------------------------------------


def cmd_prepare(a) -> int:
    work = a.work.expanduser().resolve()
    orig = a.original
    is_local = Path(orig).expanduser().exists()
    if is_local:
        orig_path = Path(orig).expanduser().resolve()
        if work == orig_path or orig_path in work.parents or work in orig_path.parents:
            raise SystemExit(f"[{TOOL}] --work must be outside the original checkout (and not contain it)")
        original_sha = git(orig_path, "rev-parse", "HEAD")
        original_status = status_hash(orig_path)
        source = str(orig_path)
    else:
        orig_path = None
        original_sha = sh(["git", "ls-remote", orig, "HEAD"], timeout=120)["out"].split()[:1]
        original_sha = original_sha[0] if original_sha else None
        original_status = None
        source = orig
    if state_path(work).exists():
        log("working copy already prepared; resuming")
        return 0
    if work.exists() and any(work.iterdir()):
        raise SystemExit(f"[{TOOL}] {work} exists and is not empty")
    fork_url = None
    if a.fork_owner:
        if not shutil.which("gh"):
            raise SystemExit(f"[{TOOL}] --fork-owner needs the GitHub CLI (gh)")
        slug = a.repo_slug or (re.search(r"github\.com[:/]([^/]+/[^/.]+)", git(orig_path, "remote", "get-url", "origin", check=False) if is_local else orig) or [None, None])[1]
        if not slug:
            raise SystemExit(f"[{TOOL}] cannot tell the GitHub repo to fork; pass --repo-slug owner/name")
        me = sh(["gh", "api", "user", "--jq", ".login"])["out"].strip()
        args = ["gh", "repo", "fork", slug, "--clone=false"] + ([] if a.fork_owner == me else ["--org", a.fork_owner])
        r = sh(args, timeout=300)
        if r["rc"] != 0 and "already exists" not in r["out"]:
            raise SystemExit(f"[{TOOL}] fork failed: {scrub(r['out'])[:300]}")
        fork_url = f"https://github.com/{a.fork_owner}/{slug.split('/')[1]}.git"
        source = fork_url
    r = sh(["git", "clone", "--no-hardlinks", "--quiet", source, str(work)], timeout=3600)
    if r["rc"] != 0:
        raise SystemExit(f"[{TOOL}] clone failed: {scrub(r['out'])[:300]}")
    if fork_url:
        git(work, "remote", "rename", "origin", "fork")
        git(work, "remote", "add", "upstream", str(orig_path) if is_local else orig)
        git(work, "remote", "set-url", "--push", "upstream", "DISABLED-by-add-tests")
    elif not a.allow_push_to_origin:
        git(work, "remote", "set-url", "--push", "origin", "DISABLED-by-add-tests")
    if original_sha and git(work, "rev-parse", "HEAD") != original_sha:
        git(work, "checkout", "--quiet", original_sha)
    branch = a.branch or f"add-tests/{dt.date.today().isoformat()}"
    git(work, "switch", "--quiet", "-c", branch)
    excl = work / ".git" / "info" / "exclude"
    excl.parent.mkdir(parents=True, exist_ok=True)
    with excl.open("a", encoding="utf-8") as f:
        f.write(f"\n{STATE_DIR}/\n")
    st = {"tool": TOOL, "version": VERSION, "created_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
          "original_path": str(orig_path) if orig_path else None, "original_url": None if is_local else orig,
          "original_sha": original_sha, "original_status_hash": original_status, "status_method": 2, "fork_url": fork_url,
          "branch": branch, "allow_push_to_origin": bool(a.allow_push_to_origin)}
    save_json(state_path(work), st)
    log(f"working copy ready at {work} on branch {branch} (original commit {original_sha[:12] if original_sha else 'unknown'})")
    return 0


# --------------------------------------------------------------------------
# survey
# --------------------------------------------------------------------------

TEST_PATH_RX = re.compile(r"(^|/)(tests?|__tests__|spec|specs|e2e|EditMode|PlayMode|test_integration)(/|$)|"
                          r"(^|/)test_[^/]+\.py$|_test\.(py|go|dart)$|\.(test|spec)\.[cm]?[jt]sx?$|"
                          r"(Test|Tests|Spec)\.(java|kt|cs|php|swift)$|_spec\.rb$", re.I)
SRC_EXT = {".js": "node", ".mjs": "node", ".cjs": "node", ".ts": "node", ".tsx": "node", ".jsx": "node", ".py": "python",
           ".go": "go", ".rs": "rust", ".java": "jvm", ".kt": "jvm", ".cs": "dotnet", ".php": "php", ".dart": "dart"}


def walk(root: Path):
    for r, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
        for f in sorted(files):
            yield Path(r, f).relative_to(root).as_posix()


def read(p: Path, limit=400_000) -> str:
    try:
        return p.read_text("utf-8", "replace")[:limit]
    except OSError:
        return ""


def detect_stacks(work: Path) -> list:
    files = list(walk(work))
    names = set(files)
    stacks = []

    def add(**kw):
        kw.setdefault("root", ".")
        kw["id"] = f"{kw['kind']}:{kw['root']}"
        if kw["id"] not in {s["id"] for s in stacks}:
            stacks.append(kw)

    for f in files:
        d = str(Path(f).parent) if "/" in f else "."
        base = Path(f).name
        if f.count("/") > 3:
            continue
        if base == "package.json":
            try:
                pkg = json.loads(read(work / f))
            except ValueError:
                continue
            deps = {**(pkg.get("dependencies") or {}), **(pkg.get("devDependencies") or {})}
            script = (pkg.get("scripts") or {}).get("test", "")
            fw = next((x for x in ("vitest", "jest", "mocha", "ava") if x in deps or x in script), None)
            if fw is None and "node --test" in script:
                fw = "node-test"
            flags = []
            if "colyseus" in deps or "@colyseus/core" in deps:
                flags.append("colyseus")
            if pkg.get("creator") or (work / d / "settings" / "project.json").exists() or any(k.startswith("cc") and k in deps for k in deps):
                flags.append("cocos-creator")
            if "typescript" in deps or (work / d / "tsconfig.json").exists():
                flags.append("typescript")
            add(kind="node", root=d, framework=fw or "node-test", declared_framework=fw, flags=flags,
                deps_installed=(work / d / "node_modules").is_dir())
        elif base in ("pyproject.toml", "setup.py", "requirements.txt", "setup.cfg", "pytest.ini", "tox.ini"):
            text = read(work / f)
            add(kind="python", root=d, framework="pytest" if ("pytest" in text or base == "pytest.ini") else None)
        elif base == "go.mod":
            add(kind="go", root=d, framework="go-test")
        elif base == "Cargo.toml":
            add(kind="rust", root=d, framework="cargo-test")
        elif base in ("build.gradle", "build.gradle.kts"):
            add(kind="gradle", root=d, framework="junit")
        elif base == "pom.xml":
            add(kind="maven", root=d, framework="junit")
        elif base == "composer.json":
            add(kind="php", root=d, framework="phpunit")
        elif base == "pubspec.yaml":
            text = read(work / f)
            add(kind="dart", root=d, framework="flutter-test" if "flutter:" in text else "dart-test")
        elif base.endswith(".csproj") and "Assets/" not in f:
            add(kind="dotnet", root=d, framework="dotnet-test")
        elif f.endswith("ProjectSettings/ProjectVersion.txt"):
            root = str(Path(f).parent.parent) if f.count("/") > 1 else "."
            ver = (re.search(r"m_EditorVersion:\s*(\S+)", read(work / f)) or [None, None])[1]
            manifest = read(work / root / "Packages" / "manifest.json")
            add(kind="unity", root=root, framework="unity-test-framework", editor_version=ver,
                test_framework_installed="com.unity.test-framework" in manifest)
    py_files = [f for f in files if f.endswith(".py")]
    if py_files and not any(s["kind"] == "python" for s in stacks):
        add(kind="python", root=".", framework=None)
    for s in stacks:
        if s["kind"] == "python" and s["framework"] is None:
            s["framework"] = "pytest" if has_pytest() else "unittest"
    return stacks


def has_pytest() -> bool:
    return sh([sys.executable, "-c", "import pytest"], timeout=60)["rc"] == 0


def stack_files(work: Path, stack: dict, files: list) -> tuple:
    exts = {e for e, k in SRC_EXT.items() if k == {"gradle": "jvm", "maven": "jvm", "unity": "dotnet"}.get(stack["kind"], stack["kind"])}
    root = "" if stack["root"] == "." else stack["root"] + "/"
    mine = [f for f in files if f.startswith(root) and Path(f).suffix in exts]
    if stack["kind"] == "unity":
        mine = [f for f in mine if "/Assets/" in "/" + f or f.startswith(root + "Assets/")]
    tests = [f for f in mine if TEST_PATH_RX.search(f)]
    src = [f for f in mine if f not in tests and not f.endswith((".d.ts", ".config.js", ".config.ts"))]
    return src, tests


def cmd_survey(a) -> int:
    work = a.work.expanduser().resolve()
    st = load_state(work)
    check_safe(work, st)
    files = list(walk(work))
    stacks = detect_stacks(work)
    plan = []
    for s in stacks:
        src, tests = stack_files(work, s, files)
        tested = {re.sub(r"(^test_|_test$|\.test$|\.spec$|Tests?$|Spec$)", "", Path(t).stem, flags=re.I).lower() for t in tests}
        sizes = []
        for f in src:
            n = len([x for x in read(work / f).splitlines() if x.strip()])
            sizes.append((n, f, Path(f).stem.lower() in tested))
        sizes.sort(reverse=True)
        gaps = [{"file": f, "lines": n} for n, f, t in sizes if not t][:30]
        s.update(source_files=len(src), test_files=len(tests), untested_source_files=sum(1 for _, _, t in sizes if not t),
                 largest_gaps=gaps, test_cases_declared=sum(len(re.findall(
                     r"^\s*(?:async\s+)?def\s+test_\w+|^\s*(?:it|test)\s*\(|^func\s+Test\w+|#\[test\]|\[(?:Test|UnityTest)\]|@Test\b",
                     read(work / t), re.M)) for t in tests))
        plan.append(s)
    survey = {"tool": TOOL, "version": VERSION, "mode": a.mode, "surveyed_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
              "original_sha": st["original_sha"], "stacks": plan}
    save_json(work / STATE_DIR / "survey.json", survey)
    (work / STATE_DIR / "PLAN.md").write_text(render_plan(survey), encoding="utf-8")
    log(f"{len(stacks)} stack(s): " + ", ".join(f"{s['kind']} ({s['framework']}) at {s['root']}" for s in stacks))
    log(f"plan written to {work / STATE_DIR / 'PLAN.md'}")
    return 0


GAME_HINTS = {
    "unity": "EditMode tests for pure logic (damage, inventory, save data); PlayMode tests for scene behaviour with a fixed seed and fixed timestep.",
    "cocos-creator": "Move game rules into plain TypeScript modules and test them with the project's Jest/Vitest under Node; seed every random source.",
    "colyseus": "Boot the server in-process (for example with @colyseus/testing), connect simulated clients, and assert room state, join/leave and matchmaking rules.",
    "dart": "Widget tests for UI flows and plain Dart tests for game rules; use fake async for timers.",
}


def render_plan(sv: dict) -> str:
    L = ["# add-tests plan", "", f"Survey of the working copy at original commit `{(sv['original_sha'] or 'unknown')[:12]}` ({sv['mode']} mode).", "",
         "| stack | root | framework | source files | test files | test cases | untested source files |", "|---|---|---|---|---|---|---|"]
    for s in sv["stacks"]:
        L.append(f"| {s['kind']} {' '.join(s.get('flags', []))} | {s['root']} | {s['framework']} | {s['source_files']} | {s['test_files']} | "
                 f"{s['test_cases_declared']} | {s['untested_source_files']} |")
    for s in sv["stacks"]:
        L += ["", f"## {s['kind']} at `{s['root']}`", ""]
        if s["kind"] == "node" and not s.get("deps_installed") and s.get("declared_framework"):
            L.append(f"- Dependencies are not installed; `run --install` will run the project's own install before testing.")
        if s["kind"] == "unity":
            L.append(f"- Unity {s.get('editor_version')}; Unity Test Framework {'present' if s.get('test_framework_installed') else 'missing: add com.unity.test-framework to Packages/manifest.json'}. "
                     "Running needs `--unity-editor <path to the matching editor>`.")
        for flag in s.get("flags", []) + [s["kind"]]:
            if flag in GAME_HINTS:
                L.append(f"- Game testing: {GAME_HINTS[flag]}")
        if s["largest_gaps"]:
            L += ["- Largest source files with no matching test (start here):", ""]
            L += [f"  - `{g['file']}` ({g['lines']} lines)" for g in s["largest_gaps"][:15]]
    L += ["", "## Test types to add", "",
          "1. Unit tests for the largest untested modules: real inputs, real outputs, edge cases and error paths.",
          "2. Integration tests across module boundaries (storage, parsing, network handlers with local fakes).",
          "3. For games: deterministic gameplay or simulation tests (fixed seed, fixed timestep, assert end state) and server room or matchmaking tests.",
          "4. Regression tests for bugs visible in the history (fix commits without a test).",
          "", "Never weaken or delete an existing test. Record every new test in `.add-tests/new_tests.json`.", ""]
    return "\n".join(L)


# --------------------------------------------------------------------------
# run
# --------------------------------------------------------------------------


def xml_attr(tag: str, name: str) -> str | None:
    m = re.search(rf'\b{name}="([^"]*)"', tag)
    return unescape(m.group(1)) if m else None


def unescape(s: str) -> str:
    return s.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"').replace("&apos;", "'").replace("&amp;", "&")


def esc(s) -> str:
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def parse_junit(text: str) -> list:
    out = []
    for m in re.finditer(r"<testcase\b([^>]*?)(?:/>|>(.*?)</testcase>)", text, re.S):
        attrs, body = m.group(1), m.group(2) or ""
        status = "FAIL" if re.search(r"<(failure|error)\b", body) else "SKIP" if re.search(r"<skipped\b", body) else "PASS"
        msg = re.search(r'<(?:failure|error)\b[^>]*message="([^"]*)"', body)
        out.append({"suite": xml_attr(attrs, "classname") or "", "name": xml_attr(attrs, "name") or "",
                    "status": status, "seconds": float(xml_attr(attrs, "time") or 0), "message": unescape(msg.group(1))[:300] if msg else None})
    return out


def parse_nunit(text: str) -> list:
    out = []
    for m in re.finditer(r"<test-case\b([^>]*)>", text):
        a = m.group(1)
        res = (xml_attr(a, "result") or "").lower()
        out.append({"suite": xml_attr(a, "classname") or "", "name": xml_attr(a, "fullname") or xml_attr(a, "name") or "",
                    "status": "PASS" if res == "passed" else "FAIL" if res == "failed" else "SKIP",
                    "seconds": float(xml_attr(a, "duration") or 0), "message": None})
    return out


def parse_trx(text: str) -> list:
    out = []
    for m in re.finditer(r"<UnitTestResult\b([^>]*)>", text):
        a = m.group(1)
        oc = (xml_attr(a, "outcome") or "").lower()
        d = xml_attr(a, "duration") or "0:0:0"
        hh, mm, ss = (d.split(":") + ["0", "0"])[:3]
        out.append({"suite": "", "name": xml_attr(a, "testName") or "", "status": "PASS" if oc == "passed" else "FAIL" if oc == "failed" else "SKIP",
                    "seconds": int(hh) * 3600 + int(mm) * 60 + float(ss), "message": None})
    return out


def parse_unittest(text: str) -> list:
    out = []
    for m in re.finditer(r"^(\w+) \(([\w.]+)\)(?:\n.*?)? \.\.\. (ok|FAIL|ERROR|skipped.*|expected failure|unexpected success)$", text, re.M):
        res = m.group(3)
        out.append({"suite": m.group(2), "name": m.group(1),
                    "status": "PASS" if res in ("ok", "expected failure") else "SKIP" if res.startswith("skipped") else "FAIL",
                    "seconds": 0.0, "message": None})
    return out


def parse_go(text: str) -> list:
    out = []
    for line in text.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("Test") and ev.get("Action") in ("pass", "fail", "skip"):
            out.append({"suite": ev.get("Package", ""), "name": ev["Test"], "status": {"pass": "PASS", "fail": "FAIL", "skip": "SKIP"}[ev["Action"]],
                        "seconds": float(ev.get("Elapsed") or 0), "message": None})
    return out


def parse_dart(text: str) -> list:
    names, out = {}, []
    for line in text.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("type") == "testStart":
            names[ev["test"]["id"]] = ev["test"]["name"]
        elif ev.get("type") == "testDone" and not ev.get("hidden"):
            st = "SKIP" if ev.get("skipped") else "PASS" if ev.get("result") == "success" else "FAIL"
            out.append({"suite": "", "name": names.get(ev["testID"], str(ev["testID"])), "status": st, "seconds": 0.0, "message": None})
    return out


def parse_cargo(text: str) -> list:
    return [{"suite": "", "name": m.group(1), "status": {"ok": "PASS", "FAILED": "FAIL", "ignored": "SKIP"}[m.group(2)], "seconds": 0.0, "message": None}
            for m in re.finditer(r"^test (\S+) \.\.\. (ok|FAILED|ignored)$", text, re.M)]


def parse_jest(path: Path) -> list:
    try:
        d = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    for f in d.get("testResults", []):
        for r in f.get("assertionResults", []):
            out.append({"suite": " ".join(r.get("ancestorTitles") or []), "name": r.get("title") or r.get("fullName"),
                        "status": {"passed": "PASS", "failed": "FAIL"}.get(r.get("status"), "SKIP"),
                        "seconds": (r.get("duration") or 0) / 1000, "message": (r.get("failureMessages") or [None])[0]})
    return out


def plan_command(s: dict, rdir: Path, coverage: bool, unity_editor: str | None) -> list:
    """Returns [(label, argv, parser, results_file)] for one stack. argv runs with cwd = stack root."""
    k, fw = s["kind"], s["framework"]
    rid = re.sub(r"[^A-Za-z0-9]+", "_", s["id"]).strip("_")
    res = rdir / f"{rid}.results"
    if k == "node":
        if fw == "jest":
            cmd = ["npx", "--no-install", "jest", "--ci", "--json", f"--outputFile={res}.json"] + (
                ["--coverage", "--coverageReporters=json-summary", f"--coverageDirectory={rdir / (rid + '_cov')}"] if coverage else [])
            return [("jest", cmd, "jest", f"{res}.json")]
        if fw == "vitest":
            cmd = ["npx", "--no-install", "vitest", "run", "--reporter=junit", f"--outputFile={res}.xml"] + (
                ["--coverage.enabled", "--coverage.reporter=json-summary", f"--coverage.reportsDirectory={rdir / (rid + '_cov')}"] if coverage else [])
            return [("vitest", cmd, "junit", f"{res}.xml")]
        if fw == "mocha":
            return [("mocha", ["npx", "--no-install", "mocha", "--recursive", "--reporter", "xunit", "--reporter-option", f"output={res}.xml"], "junit", f"{res}.xml")]
        cmd = ["node", "--test", "--test-reporter=junit", f"--test-reporter-destination={res}.xml",
               "--test-reporter=spec", "--test-reporter-destination=stdout"] + (["--experimental-test-coverage"] if coverage else [])
        return [("node --test", cmd, "junit", f"{res}.xml")]
    if k == "python":
        if fw == "pytest":
            return [("pytest", [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={res}.xml"] +
                     ([f"--cov=.", f"--cov-report=json:{rdir / (rid + '_cov.json')}"] if coverage else []), "junit", f"{res}.xml")]
        return [("unittest", [sys.executable, "-m", "unittest", "discover", "-v"], "unittest", None)]
    if k == "go":
        return [("go test", ["go", "test", "-json", "./..."] + ([f"-coverprofile={rdir / (rid + '.cover')}"] if coverage else []), "go", None)]
    if k == "rust":
        return [("cargo test", ["cargo", "test", "--", "--test-threads=1"], "cargo", None)]
    if k == "gradle":
        g = "./gradlew" if Path(s["abs_root"], "gradlew").exists() else "gradle"
        return [("gradle test", [g, "test"], "junit-dir", "build/test-results")]
    if k == "maven":
        return [("mvn test", ["mvn", "-q", "test"], "junit-dir", "target/surefire-reports")]
    if k == "php":
        return [("phpunit", ["vendor/bin/phpunit", f"--log-junit={res}.xml"] + ([f"--coverage-text"] if coverage else []), "junit", f"{res}.xml")]
    if k == "dart":
        tool = ["flutter", "test", "--machine"] if fw == "flutter-test" else ["dart", "test", "--reporter", "json"]
        return [(fw, tool, "dart", None)]
    if k == "dotnet":
        return [("dotnet test", ["dotnet", "test", "--logger", f"trx;LogFileName={res}.trx"], "trx-dir", "TestResults")]
    if k == "unity":
        if not unity_editor:
            return []
        return [(f"unity {p}", [unity_editor, "-batchmode", "-projectPath", ".", "-runTests", "-testPlatform", p,
                                "-testResults", f"{res}_{p}.xml", "-logFile", str(rdir / f"{rid}_{p}.unity.log")] + (["-nographics"] if p == "EditMode" else []),
                 "nunit", f"{res}_{p}.xml") for p in ("EditMode", "PlayMode")]
    return []


def install_command(s: dict) -> list | None:
    k = s["kind"]
    if k == "node" and not s.get("deps_installed") and s.get("declared_framework"):
        root = Path(s["abs_root"])
        if (root / "pnpm-lock.yaml").exists():
            return ["pnpm", "install", "--frozen-lockfile"]
        if (root / "yarn.lock").exists():
            return ["yarn", "install", "--frozen-lockfile"]
        return ["npm", "ci"] if (root / "package-lock.json").exists() else ["npm", "install"]
    if k == "php" and not Path(s["abs_root"], "vendor").exists():
        return ["composer", "install", "--no-interaction"]
    if k == "dart":
        return ["flutter" if s["framework"] == "flutter-test" else "dart", "pub", "get"]
    return None


def coverage_of(s: dict, rdir: Path, out: str) -> float | None:
    rid = re.sub(r"[^A-Za-z0-9]+", "_", s["id"]).strip("_")
    for p in (rdir / (rid + "_cov") / "coverage-summary.json",):
        if p.exists():
            try:
                return round(json.loads(p.read_text(encoding="utf-8"))["total"]["lines"]["pct"], 1)
            except (ValueError, KeyError):
                pass
    p = rdir / (rid + "_cov.json")
    if p.exists():
        try:
            return round(json.loads(p.read_text(encoding="utf-8"))["totals"]["percent_covered"], 1)
        except (ValueError, KeyError):
            pass
    p = rdir / (rid + ".cover")
    if p.exists():
        r = sh(["go", "tool", "cover", f"-func={p}"], cwd=s["abs_root"], timeout=120)
        m = re.search(r"total:\s+\(statements\)\s+([\d.]+)%", r["out"])
        if m:
            return float(m.group(1))
    m = re.search(r"all files[^\n]*?\|\s*([\d.]+)", out)  # node --test coverage table
    if m:
        return float(m.group(1))
    m = re.search(r"Lines:\s+([\d.]+)%", out)  # phpunit text
    return float(m.group(1)) if m else None


def environment(stacks: list) -> dict:
    env = {"os": f"{platform.system()} {platform.release()}", "machine": platform.machine(), "python": platform.python_version()}
    probes = {"node": ["node", "--version"], "go": ["go", "version"], "rust": ["cargo", "--version"], "gradle": ["java", "-version"],
              "maven": ["mvn", "-v"], "php": ["php", "-v"], "dotnet": ["dotnet", "--version"], "dart": ["dart", "--version"]}
    for s in stacks:
        if s["kind"] in probes and s["kind"] not in env:
            r = sh(probes[s["kind"]], timeout=60)
            env[s["kind"]] = (r["out"].strip().splitlines() or ["not installed"])[0][:120] if r["rc"] == 0 else "not installed"
        if s["kind"] == "unity":
            env["unity"] = s.get("editor_version")
    return env


def cmd_run(a) -> int:
    work = a.work.expanduser().resolve()
    st = load_state(work)
    check_safe(work, st)
    survey_p = work / STATE_DIR / "survey.json"
    stacks = json.loads(survey_p.read_text(encoding="utf-8"))["stacks"] if survey_p.exists() and a.label == "before" else detect_stacks(work)
    rdir = work / STATE_DIR / "runs" / a.label
    rdir.mkdir(parents=True, exist_ok=True)
    script_lines = []
    records = []
    deadline = time.time() + a.budget
    # a cached result is reused only for the same commit, the same working-tree changes and the same options
    run_key = hashlib.sha256("|".join([git(work, "rev-parse", "HEAD"), status_hash(work, exclude=(STATE_DIR, "run_tests.sh", "run_tests.ps1")), a.label,
                                       str(a.coverage), str(a.install), str(a.unity_editor or ""), str(a.timeout),
                                       json.dumps(stacks, sort_keys=True, default=str), VERSION]).encode()).hexdigest()[:16]
    for s in stacks:
        s["abs_root"] = str(work / s["root"])
        rid = re.sub(r"[^A-Za-z0-9]+", "_", s["id"]).strip("_")
        cache = rdir / f"{rid}.json"
        if cache.exists() and not a.force:
            old = json.loads(cache.read_text(encoding="utf-8"))
            if old.get("input_key") == run_key:
                log(f"{s['id']}: cached ({a.label}); use --force to rerun")
                records.append(old)
                continue
            log(f"{s['id']}: code or options changed since the cached run; running again")
        rec = {"stack": s["id"], "kind": s["kind"], "framework": s["framework"], "root": s["root"], "steps": [], "tests": [],
               "coverage_pct": None, "note": None}
        inst = install_command(s) if a.install else None
        if inst:
            r = sh(inst, cwd=s["abs_root"], timeout=a.timeout)
            rec["steps"].append({"what": "install", "command": " ".join(inst), "rc": r["rc"], "seconds": r["seconds"], "timed_out": r["timed_out"]})
            script_lines.append((s["root"], inst))
        cmds = plan_command(s, rdir, a.coverage, a.unity_editor)
        if not cmds:
            rec["note"] = "no runner for this stack on this machine" + (" (pass --unity-editor)" if s["kind"] == "unity" else "")
        for label, argv, parser, resfile in cmds:
            if time.time() > deadline:
                rec["note"] = "run budget exhausted; rerun to resume"
                break
            if shutil.which(argv[0]) is None and not argv[0].startswith(("./", "vendor/", "/")):
                rec["steps"].append({"what": label, "command": " ".join(argv), "rc": None, "seconds": 0, "timed_out": False,
                                     "error": "toolchain not installed"})
                continue
            # results from an earlier run must never be read as this run's: remove our own result files first, and in
            # folders the build tool owns, read only files written after this run started
            for old in ([Path(resfile)] if parser in ("junit", "nunit", "jest") and resfile else []):
                if old.exists():
                    old.unlink()
            t_run = time.time() - 1
            r = sh(argv, cwd=s["abs_root"], timeout=min(a.timeout, max(10, int(deadline - time.time()))), env={"CI": "1", "FORCE_COLOR": "0", "NO_COLOR": "1", "PYTHON_COLORS": "0"})
            fresh = lambda x: x.stat().st_mtime >= t_run  # noqa: E731
            (rdir / f"{rid}.{re.sub(r'[^a-z]+', '_', label.lower())}.log").write_text(scrub(r["out"]), encoding="utf-8")
            rec["steps"].append({"what": label, "command": " ".join(argv), "rc": r["rc"], "seconds": r["seconds"], "timed_out": r["timed_out"]})
            script_lines.append((s["root"], argv))
            tests = []
            if parser == "junit" and resfile and Path(resfile).exists():
                tests = parse_junit(Path(resfile).read_text("utf-8", "replace"))
            elif parser == "nunit" and resfile and Path(resfile).exists():
                tests = parse_nunit(Path(resfile).read_text("utf-8", "replace"))
            elif parser == "jest" and resfile:
                tests = parse_jest(Path(resfile))
            elif parser == "junit-dir":
                for x in Path(s["abs_root"], resfile).rglob("*.xml"):
                    if fresh(x):
                        tests += parse_junit(x.read_text("utf-8", "replace"))
            elif parser == "trx-dir":
                for x in Path(s["abs_root"]).rglob("*.trx"):
                    if fresh(x):
                        tests += parse_trx(x.read_text("utf-8", "replace"))
            else:
                tests = {"unittest": parse_unittest, "go": parse_go, "cargo": parse_cargo, "dart": parse_dart}.get(parser, lambda t: [])(r["out"])
            # a suite with no tests yet is a baseline of 0, not a failure: pytest exits 5, jest and others say so
            no_tests = not tests and not r["timed_out"] and (
                (label == "pytest" and r["rc"] == 5) or re.search(r"(?i)\bno tests? (were )?found\b|\bno test files\b|"
                                                                   r"\bcollected 0 items\b|\bran 0 tests\b|\bno tests ran\b", r["out"] or ""))
            if no_tests:
                rec["note"] = (rec["note"] + "; " if rec["note"] else "") + f"{label}: no tests yet (baseline 0)"
                rec["no_tests"] = True
            # the exit code is the truth: a run that failed or timed out is never reported as all-pass
            if not no_tests and (r["timed_out"] or (r["rc"] not in (0, None))) and not any(t["status"] == "FAIL" for t in tests):
                why = "timed out" if r["timed_out"] else f"exited with code {r['rc']}"
                tests.append({"suite": label, "name": f"{label} run", "status": "FAIL", "seconds": r["seconds"],
                              "message": f"the test command {why} but reported no failing test (build error, crash or "
                                         "a runner failure); see the log"})
            for t in tests:
                t["message"] = scrub(t["message"])[:300] if t.get("message") else None
            rec["tests"] += tests
            cov = coverage_of(s, rdir, r["out"]) if a.coverage else None
            rec["coverage_pct"] = cov if cov is not None else rec["coverage_pct"]
        rec["input_key"] = run_key
        save_json(cache, rec)
        n = len(rec["tests"])
        log(f"{s['id']} ({a.label}): {n} tests, {sum(t['status'] == 'PASS' for t in rec['tests'])} passed, "
            f"{sum(t['status'] == 'FAIL' for t in rec['tests'])} failed")
        records.append(rec)
    summary = {"label": a.label, "ran_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
               "head": git(work, "rev-parse", "HEAD"), "environment": environment(stacks), "stacks": records,
               "totals": totals(records)}
    save_json(rdir / "results.json", summary)
    (rdir / "junit.xml").write_text(to_junit(records), encoding="utf-8")
    (rdir / "results.md").write_text(results_md(summary), encoding="utf-8")
    if script_lines:
        write_run_scripts(work, script_lines)
    t = summary["totals"]
    log(f"{a.label}: {t['tests']} tests, {t['passed']} passed, {t['failed']} failed, {t['skipped']} skipped -> {rdir}")
    return 0


def totals(records: list) -> dict:
    tests = [t for r in records for t in r["tests"]]
    p = sum(t["status"] == "PASS" for t in tests)
    f = sum(t["status"] == "FAIL" for t in tests)
    covs = [r["coverage_pct"] for r in records if r.get("coverage_pct") is not None]
    return {"tests": len(tests), "passed": p, "failed": f, "skipped": len(tests) - p - f,
            "pass_rate": round(p / (p + f), 3) if p + f else None, "coverage_pct": round(sum(covs) / len(covs), 1) if covs else None,
            "seconds": round(sum(s["seconds"] for r in records for s in r["steps"]), 1)}


def to_junit(records: list) -> str:
    out = ['<?xml version="1.0" encoding="UTF-8"?>', "<testsuites>"]
    for r in records:
        f = sum(t["status"] == "FAIL" for t in r["tests"])
        s = sum(t["status"] == "SKIP" for t in r["tests"])
        out.append(f'  <testsuite name="{esc(r["stack"])}" tests="{len(r["tests"])}" failures="{f}" skipped="{s}">')
        for t in r["tests"]:
            body = ""
            if t["status"] == "FAIL":
                body = f'<failure message="{esc(t.get("message") or "failed")}"/>'
            elif t["status"] == "SKIP":
                body = "<skipped/>"
            out.append(f'    <testcase classname="{esc(t["suite"])}" name="{esc(t["name"])}" time="{t["seconds"]:.3f}">{body}</testcase>')
        out.append("  </testsuite>")
    out.append("</testsuites>")
    return "\n".join(out) + "\n"


def results_md(sm: dict) -> str:
    t = sm["totals"]
    L = [f"# Test run: {sm['label']}", "", f"Run at {sm['ran_at']} on commit `{sm['head'][:12]}`.", "",
         f"**{t['tests']} tests: {t['passed']} PASS, {t['failed']} FAIL, {t['skipped']} SKIP** (pass rate {fmt_pct(t['pass_rate'])}, "
         f"coverage {fmt_cov(t['coverage_pct'])}, {t['seconds']} s)", "", "## Environment", ""]
    L += [f"- {k}: {v}" for k, v in sm["environment"].items()]
    L += ["", "## Commands", ""]
    for r in sm["stacks"]:
        for s in r["steps"]:
            L.append(f"- `{r['root']}`: `{s['command']}` → exit {s['rc']}, {s['seconds']} s" + (" (timed out)" if s.get("timed_out") else "")
                     + (f" ({s['error']})" if s.get("error") else ""))
        if r.get("note"):
            L.append(f"- `{r['root']}`: {r['note']}")
    L += ["", "## Per-test results", "", "| stack | suite | test | status | seconds |", "|---|---|---|---|---|"]
    for r in sm["stacks"]:
        for t in r["tests"]:
            L.append(f"| {r['stack']} | {t['suite']} | {t['name']} | {t['status']} | {t['seconds']:.3f} |")
    return "\n".join(L) + "\n"


def fmt_pct(x):
    return "n/a" if x is None else f"{x:.1%}"


def fmt_cov(x):
    return "n/a" if x is None else f"{x}%"


def write_run_scripts(work: Path, lines: list) -> None:
    seen, sh_lines, ps_lines = set(), ["#!/usr/bin/env bash", "# Reproduces the add-tests run. Generated; safe to edit.", "set -uo pipefail",
                                       'ROOT="$(cd "$(dirname "$0")" && pwd)"', "mkdir -p \"$ROOT/test-results\"", "status=0"], \
        ["# Reproduces the add-tests run. Generated; safe to edit.", "$Root = Split-Path -Parent $MyInvocation.MyCommand.Path",
         "New-Item -ItemType Directory -Force -Path \"$Root/test-results\" | Out-Null", "$status = 0"]
    for root, argv in lines:
        key = (root, tuple(argv))
        if key in seen:
            continue
        seen.add(key)
        rel = [re.sub(r"[^=\s]*/\.add-tests/runs/[^/]+/", "test-results/", x.replace(sys.executable, "python3")) for x in argv]
        quoted = " ".join(q(x) for x in rel).replace("test-results/", '"$ROOT/test-results/"')
        sh_lines.append(f'(cd "$ROOT/{root}" && {quoted}) || status=1')
        ps_lines.append(f"Push-Location \"$Root/{root}\"; {' '.join(rel).replace('test-results/', '$Root/test-results/')}; if ($LASTEXITCODE -ne 0) {{ $status = 1 }}; Pop-Location")
    sh_lines.append("exit $status")
    ps_lines.append("exit $status")
    p = work / "run_tests.sh"
    p.write_text("\n".join(sh_lines) + "\n", encoding="utf-8")
    p.chmod(0o755)
    (work / "run_tests.ps1").write_text("\r\n".join(ps_lines) + "\r\n", encoding="utf-8")


def q(x: str) -> str:
    return x if re.fullmatch(r"[A-Za-z0-9_./=:+,-]+", x) else "'" + x.replace("'", "'\\''") + "'"


# --------------------------------------------------------------------------
# catalog, evidence, verify, publish
# --------------------------------------------------------------------------


def latest(work: Path, label: str) -> dict | None:
    p = work / STATE_DIR / "runs" / label / "results.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


SEPS = ("::", ".", "/", "#", " ", ">")


def find_result(after: dict, name: str):
    """The run result for one manifest test. Matching is exact on the name, or on suite + separator + name, or on a name
    that ends with a full separator-bounded segment; a loose suffix match ("add" matching "test_bad_add") never counts.
    Returns None when nothing matches and {"status": "AMBIGUOUS"} when several different tests match."""
    name = (name or "").strip()
    hits = []
    for r in after["stacks"]:
        for t in r["tests"]:
            tn, su = t["name"].strip(), (t.get("suite") or "").strip()
            forms = {tn} | {su + sep + tn for sep in SEPS if su}
            if name in forms:
                hits.append((0, t))
            elif any(name.endswith(sep + f) for f in forms for sep in SEPS) or any(f.endswith(sep + name) for f in forms for sep in SEPS):
                hits.append((1, t))
    best = min((r for r, _ in hits), default=None)
    hits = [t for r, t in hits if r == best]
    distinct = {(t.get("suite"), t["name"]) for t in hits}
    if len(distinct) > 1:
        return {"status": "AMBIGUOUS", "seconds": None}
    return hits[0] if hits else None


def test_in_file(work: Path, m: dict) -> str | None:
    """None when the manifest's file holds the test; otherwise why not (a test in the manifest that isn't in the code
    must never be reported, even if a test of a similar name ran)."""
    rel = m.get("file")
    if not rel:
        return "NO FILE GIVEN"  # a manifest test must say where it lives, or it can't be checked
    f = work / rel
    if not f.is_file():
        return "MISSING FILE"
    leaf = re.split(r"::|\.|/|#|\s|>", m["name"].strip())[-1]
    if not leaf:
        return "NOT IN FILE"
    # the whole name, not part of a longer one: "test_add" must not match "test_add_missing"
    rx = re.compile(r"(?<![A-Za-z0-9_$])" + re.escape(leaf) + r"(?![A-Za-z0-9_$])")
    return None if rx.search(read(f)) else "NOT IN FILE"


def cmd_catalog(a) -> int:
    work = a.work.expanduser().resolve()
    st = load_state(work)
    check_safe(work, st)
    before, after = latest(work, "before"), latest(work, "after")
    if not after:
        raise SystemExit(f"[{TOOL}] run `run --label after` first")
    man_p = work / STATE_DIR / "new_tests.json"
    manifest = json.loads(man_p.read_text(encoding="utf-8")) if man_p.exists() else []
    rows = []
    for m in manifest:
        missing = test_in_file(work, m)
        t = None if missing else find_result(after, m["name"])
        rows.append(dict(m, status=missing or (t["status"] if t else "NOT RUN"), seconds=t.get("seconds") if t else None))
    regressions = []
    if before:
        after_idx = {(r["stack"], t["suite"], t["name"]): t["status"] for r in after["stacks"] for t in r["tests"]}
        for r in before["stacks"]:
            for t in r["tests"]:
                now = after_idx.get((r["stack"], t["suite"], t["name"]))
                if t["status"] == "PASS" and now != "PASS":
                    regressions.append(f"{r['stack']} :: {t['suite']} {t['name']}: was PASS, now {now or 'MISSING'}")
    base = st["original_sha"]
    changed = git(work, "diff", "--numstat", f"{base}..HEAD", check=False).splitlines() if base else []
    existing_tests_touched = []
    for line in changed:
        parts = line.split("\t")
        if len(parts) == 3 and TEST_PATH_RX.search(parts[2]) and parts[1] not in ("0", "-"):
            if git(work, "cat-file", "-e", f"{base}:{parts[2]}", check=False) == "":
                existing_tests_touched.append(f"{parts[2]}: {parts[1]} line(s) removed")
    commits = git(work, "log", "--format=%h %s", f"{base}..HEAD", check=False).splitlines() if base else []
    tb, ta = (before or {}).get("totals", {}), after["totals"]
    L = ["# TESTS.md: tests added by add-tests", "",
         f"Original commit `{(base or 'unknown')[:12]}`; branch `{st['branch']}`; generated {dt.date.today().isoformat()}.", "",
         "## Before and after", "", "| metric | before | after |", "|---|---|---|"]
    for k, label in (("tests", "tests"), ("passed", "passing"), ("failed", "failing"), ("skipped", "skipped"),
                     ("pass_rate", "pass rate"), ("coverage_pct", "line coverage")):
        f = fmt_pct if k == "pass_rate" else fmt_cov if k == "coverage_pct" else (lambda x: "n/a" if x is None else str(x))
        L.append(f"| {label} | {f(tb.get(k)) if before else 'n/a'} | {f(ta.get(k))} |")
    L += ["", f"## New tests ({len(rows)})", "", "| test | kind | file | what it checks | expected outcome | status |", "|---|---|---|---|---|---|"]
    for r in rows:
        L.append(f"| {r['name']} | {r.get('kind', 'unit')} | `{r.get('file', '')}` | {r.get('checks', '')} | {r.get('expected', '')} | {r['status']} |")
    L += ["", "## Safety checks", ""]
    L.append("- Existing tests that passed before and still pass: " + ("all" if not regressions else f"**{len(regressions)} regression(s)**"))
    L += [f"  - {x}" for x in regressions]
    L.append("- Lines removed from pre-existing test files: " + ("none" if not existing_tests_touched else "**review**"))
    L += [f"  - {x}" for x in existing_tests_touched]
    L.append("- The original checkout was never written to (see `add_tests.py verify`).")
    L += ["", "## Commits on this branch", ""] + [f"- {c}" for c in commits] + (["- (none yet)"] if not commits else [])
    L += ["", "## Reproduce", "", "```bash", "./run_tests.sh      # or run_tests.ps1 on Windows", "```", "",
          "Per-test logs: `add-tests-evidence/after/results.md`, `junit.xml`, `results.json`.", ""]
    (work / "TESTS.md").write_text("\n".join(L), encoding="utf-8")
    save_json(work / STATE_DIR / "catalog.json", {"new_tests": rows, "regressions": regressions,
                                                  "existing_tests_touched": existing_tests_touched, "before": tb, "after": ta, "commits": commits})
    ev = work / "add-tests-evidence"
    for label in ("before", "after"):
        src = work / STATE_DIR / "runs" / label
        if src.exists():
            dst = ev / label
            dst.mkdir(parents=True, exist_ok=True)
            for f in ("results.json", "results.md", "junit.xml"):
                if (src / f).exists():
                    shutil.copy2(src / f, dst / f)
            for f in src.glob("*.log"):
                shutil.copy2(f, dst / f.name)
    log(f"TESTS.md written: {len(rows)} new tests, {len(regressions)} regressions, {len(existing_tests_touched)} existing test files with removals")
    return 1 if regressions or existing_tests_touched else 0


def cmd_evidence(a) -> int:
    work = a.work.expanduser().resolve()
    st = load_state(work)
    out = a.out.expanduser().resolve()
    if st.get("original_path") and (same_place(str(out), st["original_path"]) or Path(st["original_path"]) in out.parents):
        raise SystemExit(f"[{TOOL}] --out must be outside the original checkout")
    out.mkdir(parents=True, exist_ok=True)
    for f in ("TESTS.md", "run_tests.sh", "run_tests.ps1"):
        if (work / f).exists():
            shutil.copy2(work / f, out / f)
    if (work / "add-tests-evidence").exists():
        shutil.copytree(work / "add-tests-evidence", out / "logs", dirs_exist_ok=True)
    for f in ("survey.json", "PLAN.md", "catalog.json", "new_tests.json"):
        if (work / STATE_DIR / f).exists():
            shutil.copy2(work / STATE_DIR / f, out / f)
    cat = json.loads((work / STATE_DIR / "catalog.json").read_text(encoding="utf-8")) if (work / STATE_DIR / "catalog.json").exists() else {}
    save_json(out / "metrics.json", {"original_sha": st["original_sha"], "branch": st["branch"], "before": cat.get("before"),
                                     "after": cat.get("after"), "new_tests": len(cat.get("new_tests", [])), "commits": cat.get("commits", [])})
    log(f"evidence pack written to {out}")
    return 0


def cmd_verify(a) -> int:
    work = a.work.expanduser().resolve()
    st = load_state(work)
    if not st.get("original_path"):
        log("original is remote; nothing local to verify (the fork workflow never writes to it)")
        return 0
    o = Path(st["original_path"])
    if not o.is_dir() or sh(["git", "-C", str(o), "rev-parse", "--git-dir"], timeout=60)["rc"] != 0:
        log("original checkout is missing or no longer a git repository: CANNOT VERIFY")
        return 3
    method = st.get("status_method", 1)
    if method == 1:
        log("this working copy was prepared by an older add-tests: only the file list is compared, not file contents")
    head, sh_ = git(o, "rev-parse", "HEAD"), status_hash(o, method)
    ok = head == st["original_sha"] and sh_ == st["original_status_hash"]
    log(f"original HEAD {'unchanged' if head == st['original_sha'] else 'CHANGED'}; working tree {'unchanged' if sh_ == st['original_status_hash'] else 'CHANGED'}")
    return 0 if ok else 3


def cmd_publish(a) -> int:
    work = a.work.expanduser().resolve()
    st = load_state(work)
    check_safe(work, st)
    url = git(work, "remote", "get-url", "--push", a.remote)
    target = st.get("original_path") or st.get("original_url") or ""
    if (same_place(url, target) or url.rstrip("/").removesuffix(".git") == target.rstrip("/").removesuffix(".git")) and not st.get("allow_push_to_origin"):
        raise SystemExit(f"[{TOOL}] remote '{a.remote}' is the original; refusing")
    r = sh(["git", "-C", str(work), "push", "-u", a.remote, st["branch"]], timeout=600)
    log(scrub(r["out"].strip())[-300:])
    return 0 if r["rc"] == 0 else 1


def main(argv=None) -> int:
    for _stream in (sys.stdout, sys.stderr):  # a Windows console in cp1252 must never crash a run on a character
        try:
            _stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="Add real, runnable tests to a copy of a repository.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("original")
    p.add_argument("--work", type=Path, required=True)
    p.add_argument("--fork-owner")
    p.add_argument("--repo-slug", help="owner/name of the GitHub repo to fork, when it cannot be read from origin")
    p.add_argument("--branch")
    p.add_argument("--allow-push-to-origin", action="store_true")
    p = sub.add_parser("survey")
    p.add_argument("--work", type=Path, required=True)
    p.add_argument("--mode", choices=["simple", "full"], default="full")
    p = sub.add_parser("run")
    p.add_argument("--work", type=Path, required=True)
    p.add_argument("--label", choices=["before", "after"], required=True)
    p.add_argument("--timeout", type=int, default=1800, help="seconds per command")
    p.add_argument("--budget", type=int, default=7200, help="seconds for the whole run")
    p.add_argument("--install", action="store_true", help="install the project's own dependencies first (network)")
    p.add_argument("--coverage", action="store_true")
    p.add_argument("--unity-editor")
    p.add_argument("--force", action="store_true")
    p = sub.add_parser("catalog")
    p.add_argument("--work", type=Path, required=True)
    p = sub.add_parser("evidence")
    p.add_argument("--work", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p = sub.add_parser("verify")
    p.add_argument("--work", type=Path, required=True)
    p = sub.add_parser("publish")
    p.add_argument("--work", type=Path, required=True)
    p.add_argument("--remote", required=True)
    a = ap.parse_args(argv)
    return {"prepare": cmd_prepare, "survey": cmd_survey, "run": cmd_run, "catalog": cmd_catalog,
            "evidence": cmd_evidence, "verify": cmd_verify, "publish": cmd_publish}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
