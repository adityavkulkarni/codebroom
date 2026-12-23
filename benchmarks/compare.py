"""Accuracy benchmark: codebroom against other Python dead-code finders.

    python benchmarks/compare.py            # run every tool, write benchmarks/RESULTS.md
    python benchmarks/compare.py --setup    # first install the other tools (benchmarks/.venv-tools)
    python benchmarks/compare.py --corpus DIR --out FILE  # another corpus marked the same way

benchmarks/deletions.py scores the same tools on code real maintainers deleted.

Ground truth is marked inline in benchmarks/corpus. A line ending in `# expect: dead` is
where a dead item starts (the def/class line, the import, the first unreachable statement,
the assignment). `# expect: dead-arg NAME` on a def line marks an unused argument, and a
trailing `chain` marks code that only other dead code uses. Everything else is live.
"""
import argparse
import ast
import json
import os
import platform
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
CORPUS = HERE / "corpus"
ARGS = ""  # options worth repeating in the report's header
TOOLS_VENV = HERE / ".venv-tools"
PROJECT_VENV = HERE.parent / ".venv"
BIN = "Scripts" if os.name == "nt" else "bin"
# codebroom as it was before the fixes for the false alarms DELETIONS.md found, to compare
EARLIER = "e76436edde4d0b44ab9e2c9f6619ebb146415cce"
PINS = ["vulture==2.16", "deadcode==2.7.0", "skylos==5.13.0", "chokkin==0.7.14",
        f"codebroom @ git+https://github.com/adityavkulkarni/codebroom@{EARLIER}"]
CATEGORIES = ("import", "function", "class", "unreachable", "variable", "argument", "constant")
MARK = re.compile(r"#\s*expect:\s*dead(?:-arg\s+(\w+))?(\s+chain)?\s*$")
FUNC = (ast.FunctionDef, ast.AsyncFunctionDef)
DEFS = (*FUNC, ast.ClassDef)
ASSIGN = (ast.Assign, ast.AnnAssign, ast.AugAssign)
STOPS = (ast.Return, ast.Raise, ast.Break, ast.Continue)
# what a report claims, at the level tools agree on: a report only finds an item of its family
FAMILY = {"import": "import", "function": "def", "class": "def", "definition": "def",
          "unreachable": "unreachable", "variable": "name", "argument": "name",
          "constant": "name", "attribute": "name"}
# Skylos checks its candidates against the code with grep. By default it stops after 120 s and
# leaves out every candidate it hasn't checked, so what it reports would depend on how busy the
# machine is. It gets time to finish here, and parse_skylos fails any run that still didn't.
ENV = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1", NO_COLOR="1",
           PYTHONDONTWRITEBYTECODE="1", SKYLOS_GREP_BUDGET="3600")


class Incomplete(ValueError):
    """The tool stopped before it finished, so its report is partial: don't score it."""


# -- ground truth ---------------------------------------------------------------
@dataclass(frozen=True)
class Item:
    file: str
    line: int
    category: str
    source: str
    match: range   # lines a tool may report it on: decorators to def, or the whole dead block
    span: range    # a dead function, class or block: other reports inside it are redundant
    chain: bool


def first_line(node):
    return min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])


def arg_names(fn):
    a = fn.args
    return {x.arg for x in [*a.posonlyargs, *a.args, *a.kwonlyargs, a.vararg, a.kwarg] if x}


def signature(fn):
    return range(fn.lineno, max(fn.body[0].lineno, fn.lineno + 1))


def assigned(node):
    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
    return [n.id for t in targets for n in ast.walk(t) if isinstance(n, ast.Name)]


def has_break(node):
    for c in ast.iter_child_nodes(node):
        if isinstance(c, ast.Break):
            return True
        if not isinstance(c, (ast.For, ast.AsyncFor, ast.While, *DEFS)) and has_break(c):
            return True
    return False


def falls_through(stmt):
    """False if nothing after `stmt` in its block can run."""
    if isinstance(stmt, STOPS):
        return False
    endless = isinstance(stmt, ast.While) and isinstance(stmt.test, ast.Constant) \
        and stmt.test.value and not has_break(stmt)
    return not endless


def parse(path):
    tree = ast.parse(path.read_text("utf-8"))
    where = {}  # id(statement) -> (parent, block, index)
    for parent in ast.walk(tree):
        for name in ("body", "orelse", "finalbody", "handlers"):
            block = getattr(parent, name, None)
            if isinstance(block, list):
                for i, n in enumerate(block):
                    where[id(n)] = (parent, block, i)
    return tree, where


def ground_truth():
    items = []
    for path in sorted(CORPUS.rglob("*.py")):
        rel, (tree, where) = path.relative_to(CORPUS).as_posix(), parse(path)
        heads = {}
        for n in ast.walk(tree):  # breadth first, so the outermost statement on a line wins
            if isinstance(n, (ast.stmt, ast.excepthandler)):
                heads.setdefault(n.lineno, n)
        for no, text in enumerate(path.read_text("utf-8").splitlines(), 1):
            m = MARK.search(text)
            if not m:
                continue
            node, arg, source = heads.get(no), m[1], MARK.sub("", text).strip()
            if node is None:
                sys.exit(f"{rel}:{no}: marker on a line where no statement starts")
            if arg:
                if not isinstance(node, FUNC) or arg not in arg_names(node):
                    sys.exit(f"{rel}:{no}: `{arg}` is not an argument of a function defined here")
                cat, match, span = "argument", signature(node), range(0)
            elif isinstance(node, ast.excepthandler):
                cat, match, span = "variable", range(no, no + 1), range(0)
            else:
                parent, block, i = where[id(node)]
                if i and not falls_through(block[i - 1]):
                    cat, match = "unreachable", range(first_line(node), block[-1].end_lineno + 1)
                    span = match
                elif isinstance(node, (ast.Import, ast.ImportFrom)):
                    cat, match, span = "import", range(no, node.end_lineno + 1), range(0)
                elif isinstance(node, DEFS):
                    cat = "class" if isinstance(node, ast.ClassDef) else "function"
                    match = range(first_line(node), node.lineno + 1)
                    span = range(first_line(node), node.end_lineno + 1)
                elif isinstance(node, ASSIGN):
                    upper = all(n.lstrip("_").isupper() for n in assigned(node))
                    cat = "constant" if isinstance(parent, ast.Module) and upper else "variable"
                    match, span = range(no, node.end_lineno + 1), range(0)
                else:
                    sys.exit(f"{rel}:{no}: can't tell what kind of dead code this marks")
            items.append(Item(rel, no, cat, source, match, span, bool(m[2])))
    return items


class Corpus:
    """Looks up what sits on a line, to sort tools' vaguer findings into categories."""

    def __init__(self):
        self.files = sorted(CORPUS.rglob("*.py"))
        self.trees = {p.relative_to(CORPUS).as_posix(): parse(p)[0] for p in self.files}
        self.lines = {p.relative_to(CORPUS).as_posix(): p.read_text("utf-8").splitlines()
                      for p in self.files}

    def source(self, file, line):
        lines = self.lines.get(file, [])
        return MARK.sub("", lines[line - 1]).strip() if 0 < line <= len(lines) else ""

    def refine(self, file, line, category, name):
        """Split "variable" into argument / constant / class attribute / local variable,
        and "definition" into function / class."""
        tree = self.trees.get(file)
        if tree is None or category not in ("variable", "definition"):
            return category
        if category == "definition":
            hit = any(isinstance(n, ast.ClassDef) and first_line(n) <= line <= n.lineno
                      for n in ast.walk(tree))
            return "class" if hit else "function"
        for n in ast.walk(tree):
            if isinstance(n, FUNC) and line in signature(n) and name in arg_names(n):
                return "argument"
        for scope, kind in [(tree, "module"), *((c, "class") for c in ast.walk(tree)
                                                  if isinstance(c, ast.ClassDef))]:
            for n in scope.body:
                if isinstance(n, ASSIGN) and n.lineno <= line <= n.end_lineno:
                    if kind == "class":
                        return "attribute"
                    names = assigned(n)
                    return "constant" if names and all(x.lstrip("_").isupper() for x in names) \
                        else "variable"
        return "variable"


# -- tools ----------------------------------------------------------------------
@dataclass(frozen=True)
class Finding:
    file: str
    line: int
    category: str
    label: str


CODEBROOM_KINDS = {"unused import": "import", "unused function": "function",
                   "unused class": "class", "unreachable code": "unreachable",
                   "unused variable": "variable", "unused argument": "argument",
                   "unused constant": "constant",
                   "public, unused inside this project": "definition"}
CODEBROOM_IGNORED = {"commented-out code", "duplicate function", "file never imported",
                     "slow code"}  # complexity notes, not dead code


def parse_codebroom(out):
    for f in json.loads(out)["findings"]:
        if f["kind"] not in CODEBROOM_IGNORED:
            yield (f["file"], f["line"], CODEBROOM_KINDS.get(f["kind"], "unmapped:" + f["kind"]),
                   f"{f['kind']}: {f['message']}", f.get("name"))


VULTURE = re.compile(r"^(.+?):(\d+): (.+?) \(\d+% confidence")
VULTURE_KINDS = {"unused import": "import", "unused function": "function",
                 "unused method": "function", "unused property": "function",
                 "unused class": "class", "unused variable": "variable",
                 "unused attribute": "attribute"}


def parse_vulture(out):
    for line in out.splitlines():
        if m := VULTURE.match(line):
            name = re.search(r"'(.+?)'", m[3])
            unreachable = m[3].startswith(("unreachable", "unsatisfiable", "redundant"))
            kind = VULTURE_KINDS.get(m[3].split(" '")[0], "unreachable" if unreachable else "other")
            yield m[1], int(m[2]), kind, m[3], name and name[1]


DEADCODE = re.compile(r"^(.+?):(\d+):\d+: (DC\d+) (.*)$")
# DC11 (unused file) and DC12 (commented-out code) are out of scope
DEADCODE_KINDS = {"DC01": "variable", "DC02": "function", "DC03": "class", "DC04": "function",
                  "DC05": "attribute", "DC06": "variable", "DC07": "import", "DC08": "function",
                  "DC09": "unreachable", "DC13": "unreachable"}


def parse_deadcode(out):
    for line in out.splitlines():
        if (m := DEADCODE.match(line.strip())) and m[3] in DEADCODE_KINDS:
            name = re.search(r"`(.+?)`", m[4])
            yield m[1], int(m[2]), DEADCODE_KINDS[m[3]], f"{m[3]} {m[4]}", name and name[1]


def parse_skylos(out):
    data = json.loads(out[out.index("{"):])
    for error in data.get("analysis_errors") or []:
        if str(error.get("kind", "")).startswith("grep_"):
            raise Incomplete(f"skylos stopped checking early ({error['kind']})")
    for key, kind in [("unused_imports", "import"), ("unused_functions", "function"),
                      ("unused_classes", "class"), ("unused_variables", "variable"),
                      ("unused_parameters", "argument")]:
        for f in data.get(key, []):
            name = f.get("simple_name") or f["name"]
            what = key.removeprefix("unused_")[:-1]
            yield (f["file"], f["line"], kind,
                   f"{what} `{name}` ({f.get('confidence')}% confidence)", name)
    for f in data.get("quality", []):
        if f.get("rule_id") == "SKY-UC001":
            yield f["file"], f["line"], "unreachable", f"SKY-UC001 {f['message']}", None


def parse_chokkin(out):
    for f in json.loads(out)["issues"]:
        if f["code"] == "CHK006":
            kind = re.search(r"public (\w+)", f["message"])
            kind = {"function": "function", "method": "function", "class": "class",
                    "constant": "constant", "variable": "variable"}.get(kind and kind[1], "other")
        elif f["code"] == "CHK007":
            kind = "import"
        else:
            continue  # files and dependencies: out of scope
        if f.get("file") and f.get("line"):
            yield (f["file"], f["line"], kind, f"{f['code']} {f['message']}",
                   (f.get("symbol") or "").split(":")[-1])


@dataclass
class Tool:
    name: str
    exe: Path
    args: list
    parse: object
    options: str
    base: str = ""  # a variant of this tool: only gets its own row if its results differ
    version: str = ""
    error: str = ""
    seconds: float = 0.0
    findings: list = field(default_factory=list)


def tools():
    t = TOOLS_VENV / BIN
    return [
        Tool("codebroom", PROJECT_VENV / BIN / "codebroom", ["scan", ".", "--json"],
             parse_codebroom, "`scan --json`; editable install, so this is the current source"),
        Tool("codebroom before the fixes", t / "codebroom", ["scan", ".", "--json"],
             parse_codebroom, f"as above, at commit `{EARLIER[:7]}`, before the fixes for the "
             "false alarms that `DELETIONS.md` found", "codebroom"),
        Tool("vulture", t / "vulture", ["."], parse_vulture, "defaults (`--min-confidence 0`)"),
        Tool("vulture --min-confidence 60", t / "vulture", [".", "--min-confidence", "60"],
             parse_vulture, "`--min-confidence 60`", "vulture"),
        Tool("deadcode", t / "deadcode", [".", "--no-color"], parse_deadcode, "defaults"),
        Tool("skylos", t / "skylos", [".", "--quality", "--json"], parse_skylos,
             "default `--confidence 60`, plus `--quality` for its unreachable-code rule "
             "(SKY-UC001; its other quality rules are not scored)"),
        Tool("skylos --no-grep-verify", t / "skylos",
             [".", "--quality", "--json", "--no-grep-verify"], parse_skylos,
             "as above, without the grep pass Skylos runs by default to drop false positives",
             "skylos"),
        Tool("chokkin", t / "chokkin", [".", "--reporter", "json", "--no-cache", "--no-exit-code"],
             parse_chokkin, "defaults; scored: CHK006 unused export, CHK007 unused re-export"),
    ]


def executable(path):
    return next((p for p in (path, path.with_suffix(".exe")) if p.is_file()), None)


def version_of(tool, exe):
    if tool.name == "codebroom":
        py = executable(PROJECT_VENV / BIN / "python")
        cmd = [py, "-c", "import importlib.metadata as m; print(m.version('codebroom'))"]
    else:
        cmd = [exe, "--version"]
    out = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                         env=ENV)
    found = re.search(r"\d+\.\d+(\.\d+)?", out.stdout + out.stderr)
    version = found[0] if found else "?"
    return f"{version} at {EARLIER[:7]}" if tool.base == "codebroom" else version


def unlabel(root):
    """Take the `# expect:` labels out of a copy of the corpus, so that no tool can read them:
    one that reads comments would take a label for a comment of the code's own. Every line
    stays where it was."""
    for p in root.rglob("*.py"):
        out = []
        for line in p.read_bytes().decode("utf-8").splitlines(keepends=True):
            if m := MARK.search(line):
                line = line[:m.start()].rstrip() + line[len(line.rstrip("\r\n")):]
            out.append(line)
        p.write_bytes("".join(out).encode("utf-8"))


def run(tool, corpus, runs):
    exe = executable(tool.exe)
    if exe is None:
        tool.error = f"skipped: {tool.exe} not found (run `python benchmarks/compare.py --setup`)"
        return
    tool.version, times = version_of(tool, exe), []
    for i in range(runs):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            wd = Path(tmp).resolve() / "corpus"  # a fresh copy, so no tool sees another's caches
            shutil.copytree(CORPUS, wd, ignore=shutil.ignore_patterns("__pycache__"))
            unlabel(wd)
            start = time.perf_counter()
            p = subprocess.run([exe, *tool.args], cwd=wd, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", env=ENV)
            times.append(time.perf_counter() - start)
            if i:
                continue
            try:
                raw = list(tool.parse(p.stdout))
            except Incomplete as e:
                tool.error = str(e)
                return
            except (ValueError, KeyError) as e:
                tail = (p.stderr or p.stdout).strip().splitlines()[-1:] or [repr(e)]
                tool.error = f"failed (exit {p.returncode}): {tail[0]}"
                return
            for path, line, kind, label, name in raw:
                path, line = Path(path), int(line)
                if path.is_absolute() and path.resolve().is_relative_to(wd):
                    path = path.resolve().relative_to(wd)
                file = path.as_posix()
                tool.findings.append(Finding(file, line, corpus.refine(file, line, kind, name),
                                             label))
    tool.seconds = statistics.median(times)


# -- scoring ----------------------------------------------------------------------
@dataclass
class Score:
    tp: dict        # Item -> Finding
    fp: list        # Findings matching no dead item
    redundant: list  # Findings inside a dead item that are not themselves an item
    fn: list        # Items nobody reported


def score(items, findings):
    by_line = {}
    for f in findings:  # several reports of one kind on one line count once
        by_line.setdefault((f.file, f.line, FAMILY.get(f.category)), f)
    tp, used = {}, set()
    for it in items:
        for line in it.match:
            key = (it.file, line, FAMILY[it.category])
            if key in by_line and key not in used:
                tp[it] = by_line[key]
                used.add(key)
                break
    fp, redundant = [], []
    for key, f in by_line.items():
        if key not in used:
            inside = any(it.file == f.file and f.line in it.span for it in items)
            (redundant if inside else fp).append(f)
    return Score(tp, fp, redundant, [it for it in items if it not in tp])


def prf(tp, fp, fn):
    p = tp / (tp + fp) if tp + fp else None
    r = tp / (tp + fn) if tp + fn else None
    f1 = 2 * p * r / (p + r) if p and r else (0.0 if p is not None and r is not None else None)
    return p, r, f1


def pct(x):
    return "—" if x is None else f"{x:.0%}"


def by_category(s, items, cat):
    tp = sum(1 for it in s.tp if it.category == cat)
    fp = sum(1 for f in s.fp if f.category == cat)
    return tp, fp, sum(1 for it in items if it.category == cat) - tp


# -- report -----------------------------------------------------------------------
def report(items, corpus, done, notes):
    scores = {t.name: score(items, t.findings) for t in done if not t.error}
    ok = [t for t in done if not t.error]
    count = {c: sum(1 for it in items if it.category == c) for c in CATEGORIES}
    nlines = sum(len(v) for v in corpus.lines.values())
    out = [
        "# Dead-code finder accuracy: codebroom vs Vulture, deadcode, Skylos and chokkin",
        "",
        f"Generated by `python benchmarks/compare.py{ARGS}` on {date.today()} "
        f"({platform.system()} {platform.version()}, Python {platform.python_version()} for this "
        "script). Don't edit by hand: rerun the script.",
        "",
        "## Headline",
        "",
        "| Tool | Version | Reported | TP | FP | FN | Precision | Recall | F1 | Runtime |",
        "|---|---|--:|--:|--:|--:|--:|--:|--:|--:|",
    ]
    for t in ok:
        s = scores[t.name]
        p, r, f1 = prf(len(s.tp), len(s.fp), len(s.fn))
        reported = len(s.tp) + len(s.fp) + len(s.redundant)
        out.append(f"| {t.name} | {t.version} | {reported} | {len(s.tp)} | {len(s.fp)} | "
                   f"{len(s.fn)} | {pct(p)} | {pct(r)} | {pct(f1)} | {t.seconds:.2f} s |")
    for t in done:
        if t.error:
            out.append(f"| {t.name} | {t.version or '—'} | {t.error} |" + " |" * 7)
    out += ["", f"{len(items)} dead items in {len(corpus.files)} Python files ({nlines} lines). "
            "Reported = distinct (line, kind) reports, after dropping out-of-scope kinds. "
            "Runtime is the median wall-clock time of the timed runs, including interpreter "
            "start-up, which dominates on a corpus this small.", ""]
    out += [line for note in notes for line in (note, "")]  # a paragraph each

    out += ["## By category", "",
            "Dead items found, out of the number in the corpus:", "",
            "| Category | Items | " + " | ".join(t.name for t in ok) + " |",
            "|---|--:|" + "--:|" * len(ok)]
    for c in CATEGORIES:
        out.append(f"| {c} | {count[c]} | " + " | ".join(
            str(by_category(scores[t.name], items, c)[0]) for t in ok) + " |")
    chain = [it for it in items if it.chain]
    out.append(f"| (of which dead chains) | {len(chain)} | " + " | ".join(
        str(sum(1 for it in chain if it in scores[t.name].tp)) for t in ok) + " |")
    out += ["", "False positives, by what the tool called the live code it flagged "
            "(\"other\" is mostly class attributes, enum members and Django fields):", "",
            "| Category | " + " | ".join(t.name for t in ok) + " |", "|---|" + "--:|" * len(ok)]
    others = sorted({f.category for t in ok for f in scores[t.name].fp} - set(CATEGORIES))
    for c in [*CATEGORIES, "other"]:
        cats = others if c == "other" else [c]
        out.append(f"| {c} | " + " | ".join(
            str(sum(1 for f in scores[t.name].fp if f.category in cats)) for t in ok) + " |")
    out += ["", "Precision / recall / F1 per category. \"—\" means the tool reported nothing "
            "of that kind:", "",
            "| Category | " + " | ".join(t.name for t in ok) + " |", "|---|" + "---|" * len(ok)]
    for c in CATEGORIES:
        cells = []
        for t in ok:
            p, r, f1 = prf(*by_category(scores[t.name], items, c))
            cells.append("—" if p is None else f"{pct(p)} / {pct(r)} / {pct(f1)}")
        out.append(f"| {c} | " + " | ".join(cells) + " |")

    out += ["", "## Where codebroom stands", ""] + verdict(scores, items, ok)
    out += ["", "## Every miss, per tool", "",
            "FP = live code the tool reported. FN = dead code it missed. Line numbers are in "
            "`benchmarks/corpus`.", ""]
    for t in ok:
        s = scores[t.name]
        out += [f"### {t.name}", "", f"False positives ({len(s.fp)}):", ""]
        out += [f"- `{f.file}:{f.line}` {f.label} — `{corpus.source(f.file, f.line)}`"
                for f in sorted(s.fp, key=lambda f: (f.file, f.line))] or ["- none"]
        out += ["", f"False negatives ({len(s.fn)}):", ""]
        out += [f"- `{it.file}:{it.line}` {it.category}{' (chain)' if it.chain else ''} — "
                f"`{it.source}`" for it in s.fn] or ["- none"]
        if s.redundant:
            out += ["", f"Also reported {len(s.redundant)} lines inside dead functions, classes "
                    "or blocks (redundant, not counted either way)."]
        out.append("")
    out += methodology(done)
    return "\n".join(out) + "\n"


def verdict(scores, items, ok):
    if "codebroom" not in scores:
        return ["codebroom did not run."]

    def f1(t, c=None):
        s = scores[t.name]
        counts = by_category(s, items, c) if c else (len(s.tp), len(s.fp), len(s.fn))
        return prf(*counts)[2] or 0.0

    me = next(t for t in ok if t.name == "codebroom")
    others = [t for t in ok if t is not me]
    ranking = sorted(ok, key=lambda t: -f1(t))
    better = [t for t in others if f1(t) > f1(me) + 1e-9]
    lines = ["Overall F1, best first: " + ", ".join(f"{t.name} {pct(f1(t))}" for t in ranking)
             + f". codebroom ran in {me.seconds:.2f} s"
             + (": " + ", ".join(f"{t.name} took {t.seconds:.2f} s" for t in better) + "."
                if better else "."), ""]
    for c in (*CATEGORIES, None):
        best = max(others, key=lambda t: f1(t, c))
        what, mine, theirs = c or "overall", f1(me, c), f1(best, c)
        if mine + 1e-9 < theirs:
            lines.append(f"- **{what}: behind.** F1 {pct(mine)} vs {pct(theirs)} for {best.name}.")
        elif mine > theirs + 1e-9:
            lines.append(f"- {what}: ahead. F1 {pct(mine)} vs {pct(theirs)} for the next best, "
                         f"{best.name}.")
        else:
            lines.append(f"- {what}: level with {best.name} at F1 {pct(mine)}.")
    return lines


def methodology(done):
    return [
        "## Method", "",
        "- **Corpus.** `benchmarks/corpus` is a small shop backend (`shopkeeper`): a Django app, "
        "Flask/Celery/click-style handlers (with local stub decorators), plugins, reports and "
        "tests. Nothing in it is installed or run; the tools only read it. Its `pyproject.toml` "
        "has `[project.scripts]` and a hooks table but no `[build-system]`, so it is an "
        "application, not a library.",
        "- **Ground truth** is inline: `# expect: dead` where a dead item starts, "
        "`# expect: dead-arg NAME` for an unused argument, a trailing `chain` for code only "
        "other dead code uses. Each tool runs on a fresh copy with the labels taken out and "
        "every line where it was. Dead means it can be deleted without changing behaviour "
        "(arguments: together with what callers pass). The category is read from the code "
        "on that line. Everything unmarked is live, including traps that fool naive tools: "
        "`getattr` with literal and f-string names, `__getattr__` dispatch, names only in "
        "strings or `pyproject.toml`, route/task/command/fixture/receiver decorators, `__all__`, "
        "`TYPE_CHECKING` imports, `__init__.py` re-exports, overrides of base and stdlib "
        "methods, dunders, Django `models`/`admin`/`apps`/`migrations`/settings, pytest hooks, "
        "`__main__.py`, `singledispatch` registrations, abstract and Protocol methods, "
        "`__init_subclass__` registries, enum members, `**locals()`, required-but-unused "
        "callback arguments, `try: import x except ImportError` fallbacks, a side-effect "
        "import in `AppConfig.ready()`, and the `return; yield` empty-generator idiom.",
        "- **Matching.** A report matches a dead item when it is in the same file and on the "
        "item's line. Also accepted: a decorator line of a dead function or class (Vulture "
        "reports those), any line of an unreachable block, and any signature line for an "
        "argument. The report must also be the same kind of claim: an import; a definition "
        "(function, method or class); unreachable code; or a name (variable, argument, "
        "constant, attribute). So Vulture's \"unused variable\" for an argument counts, but "
        "calling a whole function unused does not count as finding its unused argument. Reports "
        "of one kind on one line count once, so `from x import a, b` with both unused is one "
        "report. A report that matches nothing but lies inside a dead function, class or "
        "unreachable block is redundant, not wrong, and is not counted.",
        "- **Categories** for false positives come from the tool, refined by looking at the "
        "flagged line: \"unused variable\" on a signature line is an argument, on a "
        "module-level UPPER_CASE assignment a constant, in a class body an attribute (\"other\").",
        "- **Out of scope:** commented-out code, duplicate functions, unused files and "
        "dependencies, and other tools' security and quality rules.",
        "- **Each run** copies the corpus to a fresh temporary folder, so no tool sees "
        "another's caches. Skylos spends most of its time re-checking candidates with a grep "
        "pass; the `--no-grep-verify` row shows what that buys.",
        "- **Caveats.** The corpus is small and synthetic, and it was written by people who "
        "know how codebroom works, so it may suit codebroom's heuristics (for example, a name "
        "that appears in any string counts as used). Treat it as a regression test and a map "
        "of each tool's blind spots, not a definitive ranking. All tools ran with default "
        "settings; most of them can be taught about decorators and frameworks with options "
        "or whitelists, which would cut their false positives.",
        "",
        "Commands (run in the corpus copy):",
        "",
        *[f"- {t.name}: `{Path(t.exe).name} {' '.join(t.args)}` — {t.options}" for t in done],
        "",
        "Install the other tools with `python benchmarks/compare.py --setup` (pins: "
        + ", ".join(f"`{p}`" for p in PINS) + "), into `benchmarks/.venv-tools`, "
        "separate from the project's `.venv`.",
    ]


def setup():
    if not executable(TOOLS_VENV / BIN / "python"):
        for py in (["py", "-3.14"], ["py", "-3.11"], [sys.executable]):
            try:
                if subprocess.run([*py, "-m", "venv", TOOLS_VENV]).returncode == 0:
                    break
            except FileNotFoundError:
                continue
    py = executable(TOOLS_VENV / BIN / "python")
    for pin in PINS:  # one at a time, so a tool that won't install doesn't block the rest
        if subprocess.run([py, "-m", "pip", "install", "-q", pin]).returncode:
            print(f"could not install {pin}; it will be reported as skipped", file=sys.stderr)


def main():
    global CORPUS, ARGS
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--setup", action="store_true", help="install the other tools first")
    ap.add_argument("--runs", type=int, default=3, help="timed runs per tool (default 3)")
    ap.add_argument("--out", type=Path, default=HERE / "RESULTS.md")
    ap.add_argument("--corpus", type=Path, default=CORPUS,
                    help="labelled project to score the tools on (default benchmarks/corpus)")
    args = ap.parse_args()
    if args.corpus.resolve() != CORPUS:
        CORPUS = args.corpus.resolve()
        ARGS = f" --corpus {CORPUS.relative_to(HERE.parent).as_posix()}"
    if args.setup:
        setup()
    items, corpus, done, notes = ground_truth(), Corpus(), [], []
    if not ARGS:
        notes.append("codebroom 0.2.0 fixed the misses this corpus showed in 0.1.0, so its "
                      "score here is optimistic. `DELETIONS.md` scores the tools on code that "
                      "real maintainers deleted as unused, which nobody chose with codebroom's "
                      "rules in mind.")
    for tool in tools():
        print(f"{tool.name} ...", file=sys.stderr, flush=True)
        run(tool, corpus, args.runs)
        base = next((t for t in done if t.name == tool.base and not t.error), None)
        if base and not tool.error and set(tool.findings) == set(base.findings):
            notes.append(f"`{tool.name}` reported exactly what `{base.name}` reports "
                         f"({tool.seconds:.2f} s), so it has no row of its own.")
            continue
        done.append(tool)
        unmapped = sorted({f.category for f in tool.findings if f.category.startswith("unmapped:")})
        if unmapped:
            notes.append(f"{tool.name} reported kinds this script doesn't know, scored as "
                         f"\"other\": {', '.join(u[9:] for u in unmapped)}.")
    args.out.write_text(report(items, corpus, done, notes), "utf-8")
    print(f"wrote {args.out}", file=sys.stderr)


if __name__ == "__main__":
    main()
