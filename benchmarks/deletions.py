"""Score dead-code finders on code that real maintainers deleted because it was unused.

    python benchmarks/deletions.py mine REPO... --out benchmarks/deletions/labels.json
    python benchmarks/deletions.py run REPO... --labels benchmarks/deletions/labels.json \
        --out benchmarks/DELETIONS.md

`mine` reads each repository's history (a full clone, not shallow). It looks for commits
whose message says code was unused or dead, then compares each changed file's syntax tree
before and after the commit and keeps the functions, classes, methods, constants,
variables, imports and arguments the commit removed. It drops anything moved, anything
still used just before the commit, and anything in tests, and writes labels.json.
`run` checks out the parent of every labelled commit, runs each tool on that copy, and
counts how many of the deleted items each tool had reported.

The labels are written before any tool runs, and nothing in them depends on what a tool
reports, so they are as fair to codebroom as to the others.
"""

import argparse
import ast
import io
import json
import random
import re
import subprocess
import sys
import tarfile
import tempfile
import time
import tokenize
import warnings
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import compare  # noqa: E402  (the same tools, options and output parsers as RESULTS.md)

MESSAGE = r"unused|dead.?code|no longer used|not used|never used|unreferenced"
CONSTANT = re.compile(r"_*[A-Z][A-Z0-9_]*[A-Z0-9]\Z")
KINDS = [("import", "imports"), ("function", "functions and methods"), ("class", "classes"),
         ("variable", "variables"), ("constant", "constants"), ("argument", "arguments")]
URLS = {"flask": "pallets/flask", "requests": "psf/requests", "click": "pallets/click",
        "httpx": "encode/httpx", "rich": "Textualize/rich"}
NAME = re.compile(r"[A-Za-z_]\w*")


def git(repo, *args, data=None):
    p = subprocess.run(["git", "-C", str(repo), *args], input=data, capture_output=True,
                       check=True)
    return p.stdout


def blobs(repo, specs):
    """{"rev:path": text} for every spec that exists, in one `git cat-file --batch`."""
    specs = list(specs)
    if not specs:
        return {}
    out, at, found = git(repo, "cat-file", "--batch", data="\n".join(specs).encode() + b"\n"), 0, {}
    for spec in specs:
        end = out.index(b"\n", at)
        header, at = out[at:end].decode(), end + 1
        if header.endswith(" missing"):
            continue
        size = int(header.split()[2])
        found[spec] = out[at:at + size].decode("utf-8", "replace")
        at += size + 1
    return found


def parse(text):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            return ast.parse(text)
        except (SyntaxError, ValueError):
            return None


def is_test(path):
    parts = path.split("/")
    return ("tests" in parts or "test" in parts or "testing" in parts
            or parts[-1].startswith("test_") or parts[-1].endswith("_test.py")
            or parts[-1] == "conftest.py")


# -- definitions in one file ------------------------------------------------------------
@dataclass
class Def:
    key: str           # qualified, e.g. "Class.method", "func(arg)", "import:os"
    name: str
    kind: str          # import function class constant variable argument
    where: str         # module, class or function: the scope it is defined in
    first: int         # decorators or statement start
    line: int          # the def, alias or target
    end: int
    match: list        # lines a tool may report it on
    scope: tuple = ()  # the enclosing function's lines, for locals and arguments


def definitions(tree):
    found = {}

    def add(d):
        found.setdefault(d.key, d)

    def block(stmts, prefix, where, scope):
        for s in stmts:
            statement(s, prefix, where, scope)

    def statement(s, prefix, where, scope):
        if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            first = min([s.lineno] + [d.lineno for d in s.decorator_list])
            heads = list(range(first, s.lineno + 1))
            key = prefix + s.name
            if isinstance(s, ast.ClassDef):
                add(Def(key, s.name, "class", where, first, s.lineno, s.end_lineno, heads, scope))
                block(s.body, key + ".", "class", scope)
                return
            add(Def(key, s.name, "function", where, first, s.lineno, s.end_lineno, heads, scope))
            a, inner = s.args, (first, s.end_lineno)
            for arg in [*a.posonlyargs, *a.args, a.vararg, *a.kwonlyargs, a.kwarg]:
                if arg is not None:
                    lines = sorted({*heads, *range(arg.lineno, arg.end_lineno + 1)})
                    add(Def(f"{key}({arg.arg})", arg.arg, "argument", "function", arg.lineno,
                            arg.lineno, arg.end_lineno, lines, inner))
            block(s.body, key + ".", "function", inner)
            return
        if isinstance(s, (ast.Import, ast.ImportFrom)):
            for alias in s.names:
                if alias.name != "*":
                    bound = alias.asname or alias.name.split(".")[0]
                    add(Def(f"{prefix}import:{bound}", bound, "import", where, s.lineno,
                            getattr(alias, "lineno", s.lineno), s.end_lineno,
                            list(range(s.lineno, s.end_lineno + 1)), scope))
            return
        if isinstance(s, (ast.Assign, ast.AnnAssign)):
            for target in s.targets if isinstance(s, ast.Assign) else [s.target]:
                for n in ast.walk(target):
                    if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
                        kind = ("constant" if where != "function" and CONSTANT.match(n.id)
                                else "variable")
                        key = prefix + ("<local>" if where == "function" else "") + n.id
                        add(Def(key, n.id, kind, where, s.lineno, n.lineno, s.end_lineno,
                                list(range(s.lineno, s.end_lineno + 1)), scope))
            return
        for name in ("body", "orelse", "finalbody"):
            if isinstance(getattr(s, name, None), list):
                block(getattr(s, name), prefix, where, scope)
        for handler in getattr(s, "handlers", []):
            block(handler.body, prefix, where, scope)
        for case in getattr(s, "cases", []):
            block(case.body, prefix, where, scope)

    block(tree.body, "", "module", ())
    return found


def reads(tree, name, lines):
    """Lines in `lines` where `name` is read (not just assigned)."""
    return [n.lineno for n in ast.walk(tree)
            if isinstance(n, ast.Name) and n.id == name and not isinstance(n.ctx, ast.Store)
            and lines[0] <= n.lineno <= lines[1]]


def mentions(text, names):
    """{name: [line, ...]} for every token that is one of `names`, or a string equal to one."""
    found = {}
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            value = tok.string
            if tok.type == tokenize.STRING:
                value = value.strip("rbuRBU").strip("\"'")
            if tok.type in (tokenize.NAME, tokenize.STRING) and value in names:
                found.setdefault(value, []).append(tok.start[0])
    except (tokenize.TokenError, SyntaxError):
        for i, line in enumerate(text.splitlines(), 1):
            for word in set(NAME.findall(line)) & names:
                found.setdefault(word, []).append(i)
    return found


# -- one commit -------------------------------------------------------------------------
def diff(repo, parent, sha):
    """Deleted line numbers per parent path, added lines per child path, renames."""
    deleted, added, renamed, path, new = {}, {}, {}, None, None
    raw = git(repo, "diff", "-U0", "-M", "--no-color", "--no-ext-diff", parent, sha, "--", "*.py")
    for line in raw.decode("utf-8", "replace").splitlines():
        if line.startswith("diff --git"):
            path = new = None
        elif line.startswith("--- "):
            path = None if line == "--- /dev/null" else line[6:]
        elif line.startswith("+++ "):
            new = None if line == "+++ /dev/null" else line[6:]
            if path and new and path != new:
                renamed[path] = new
        elif line.startswith("@@") and path:
            m = re.match(r"@@ -(\d+)(?:,(\d+))? ", line)
            start, count = int(m[1]), int(m[2] if m[2] is not None else 1)
            deleted.setdefault(path, set()).update(range(start, start + count))
        elif line.startswith("+") and not line.startswith("+++") and new:
            added.setdefault(new, []).append(line[1:])
    return deleted, added, renamed


def defined_again(name, kind, lines):
    """Does an added line define `name` (so it moved, or was renamed into place)?"""
    n = re.escape(name)
    if kind == "import":
        pattern = rf"^\s*(from\s+\S+\s+)?import\b.*\b{n}\b"
    else:
        pattern = rf"^\s*((async\s+)?def|class)\s+{n}\b|^\s*{n}\s*(:|=[^=])"
    return any(re.search(pattern, line) for line in lines)


def mine_commit(repo, package, sha, parent):
    deleted, added, renamed = diff(repo, parent, sha)
    py = [p for p in git(repo, "ls-tree", "-r", "--name-only", parent).decode().splitlines()
          if p.endswith(".py")]
    src = re.compile(rf"(src/)?{re.escape(package)}/")
    texts = blobs(repo, (f"{parent}:{p}" for p in py))
    texts = {spec.split(":", 1)[1]: text for spec, text in texts.items()}
    ours = [p for p in py if src.match(p) and not is_test(p)]
    trees = {p: parse(texts.get(p, "")) for p in ours}
    if any(t is None for t in trees.values()):
        return [], "code before the commit isn't Python 3"
    changed = [p for p in deleted if p in trees and texts.get(p) is not None]
    after = blobs(repo, (f"{sha}:{renamed.get(p, p)}" for p in changed))
    gone = []
    renames = {}  # (path, key) -> why an argument only looks deleted
    for path in changed:
        text = after.get(f"{sha}:{renamed.get(path, path)}")
        if text is None:
            continue  # the whole file went: only codebroom reports unused modules, so skip it
        child = parse(text)
        if child is None:
            continue
        now, before = definitions(child), definitions(trees[path])
        for key, d in before.items():
            if key in now:
                continue
            gone.append((path, d))
            if d.kind == "argument":
                func = key[:key.index("(")] + "("
                new = {k for k in now if k.startswith(func)} - set(before)
                if d.name in ("self", "cls"):
                    renames[path, key] = "self or cls: no tool reports those"
                elif new:
                    renames[path, key] = "renamed: the function gained " + ", ".join(
                        sorted(now[k].name for k in new))
    # keep the outermost: a deleted function's arguments and locals went with it
    keys = {(p, d.key) for p, d in gone}
    gone = [(p, d) for p, d in gone
            if not any((p, d.key[:i]) in keys for i, ch in enumerate(d.key) if ch in ".(")]
    every_add = [line for lines in added.values() for line in lines]
    wanted = {d.name for _, d in gone}
    index = {}
    for path, text in texts.items():
        if any(name in text for name in wanted):
            for name, lines in mentions(text, wanted).items():
                index.setdefault(name, []).extend((path, line) for line in lines)
    verdict, uses = {}, {}
    for path, d in gone:
        tag = (path, d.key)
        if tag in renames:
            verdict[tag] = renames[tag]
            continue
        if d.kind in ("argument", "variable", "import") and d.where == "function":
            read = reads(trees[path], d.name, d.scope)
            verdict[tag] = f"read on line {read[0]}" if read else None
            continue
        again = added.get(renamed.get(path, path), []) if d.kind == "import" else every_add
        if defined_again(d.name, d.kind, again):
            verdict[tag] = "defined again by the same commit (moved or renamed)"
            continue
        verdict[tag] = None
        own = set(d.match) | {d.line}
        local = d.kind == "import" or d.where == "function"  # only this file (or function) sees it
        uses[tag] = [(p, ln) for p, ln in index.get(d.name, [])
                     if not (p == path and ln in own)
                     and (not local or p == path)
                     and (d.where != "function" or d.scope[0] <= ln <= d.scope[1])]
    spans = {(p, d.key): (d.first, d.end) for p, d in gone}
    while True:  # a use only inside other deleted (and dead) code doesn't keep it alive
        changed_any = False
        for tag, found in uses.items():
            if verdict[tag] is not None:
                continue
            for p, ln in found:
                if ln not in deleted.get(p, ()):
                    verdict[tag] = f"still used at {p}:{ln}"
                elif is_test(p):
                    continue
                elif not any(q == p and a <= ln <= b and verdict[other] is None
                             for other, (a, b) in spans.items() for q in [other[0]]):
                    verdict[tag] = f"its use at {p}:{ln} was rewritten, not deleted"
                if verdict[tag] is not None:
                    changed_any = True
                    break
        if not changed_any:
            break
    items = []
    for path, d in gone:
        private = (d.name.startswith("_") or any(part.startswith("_") and part != "__init__.py"
                                                 for part in path.split("/"))
                   or any(q.startswith("_") for q in d.key.split(".")[:-1]))
        found = uses.get((path, d.key), [])
        test_only = any(is_test(p) for p, _ in found)
        chain = any(not is_test(p) and not (p == path and d.first <= ln <= d.end)
                    for p, ln in found)  # only used by other code the commit deleted
        items.append(dict(file=path, name=d.name, key=d.key, kind=d.kind, where=d.where,
                          line=d.line, match=d.match, end=d.end,
                          public=not private and d.where != "function"
                          and (d.kind != "import" or path.endswith("__init__.py")),
                          tests_used_it=test_only, chain=chain,
                          excluded=verdict[(path, d.key)]))
    return items, None


def mine(repos, out):
    labels = {"message": MESSAGE, "repos": {}}
    for repo in repos:
        repo = Path(repo)
        package = repo.name
        log = git(repo, "log", "--no-merges", "-i", "-E", f"--grep={MESSAGE}",
                  "--format=%H%x00%P%x00%ad%x00%s", "--date=short").decode()
        commits, skipped = [], []
        for row in log.splitlines():
            sha, parents, date, subject = row.split("\0")
            if not parents or subject.lower().startswith("revert"):
                skipped.append(dict(commit=sha, subject=subject, reason="a revert"))
                continue
            items, reason = mine_commit(repo, package, sha, parents.split()[0])
            if reason:
                skipped.append(dict(commit=sha, subject=subject, reason=reason))
            elif items:
                commits.append(dict(commit=sha, parent=parents.split()[0], date=date,
                                    subject=subject, items=items))
        head = git(repo, "rev-parse", "HEAD").decode().strip()
        labels["repos"][package] = dict(head=head, commits=commits, skipped=skipped)
        kept = sum(1 for c in commits for i in c["items"] if not i["excluded"])
        print(f"{package}: {len(commits)} commits deleted definitions, {kept} kept as labels",
              file=sys.stderr)
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text(json.dumps(labels, indent=1) + "\n", "utf-8")


# -- running the tools --------------------------------------------------------------------
@dataclass
class Run:
    tool: str
    repo: str
    parent: str
    seconds: float = 0.0
    error: str = ""
    findings: list = field(default_factory=list)  # [file, line, family, name, what it said]


def checkout(repo, rev, into):
    data = git(repo, "archive", "--format=tar", rev)
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        tar.extractall(into, filter="data")


def run_one(tool, repo, parent, timeout):
    r = Run(tool.name, Path(repo).name, parent)
    exe = compare.executable(tool.exe)
    if exe is None:
        r.error = "not installed"
        return r
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        wd = Path(tmp).resolve() / Path(repo).name
        checkout(repo, parent, wd)
        start = time.perf_counter()
        try:
            p = subprocess.run([exe, *tool.args], cwd=wd, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", env=compare.ENV,
                               timeout=timeout)
        except subprocess.TimeoutExpired:
            r.error = f"timed out after {timeout} s"
            return r
        r.seconds = time.perf_counter() - start
        try:
            raw = list(tool.parse(p.stdout))
        except compare.Incomplete as e:
            r.error = str(e)
            return r
        except (ValueError, KeyError) as e:
            tail = (p.stderr or p.stdout).strip().splitlines()[-1:] or [repr(e)]
            r.error = f"failed (exit {p.returncode}): {tail[0]}"
            return r
        for path, line, kind, label, name in raw:
            path = Path(path)
            if path.is_absolute() and path.resolve().is_relative_to(wd):
                path = path.resolve().relative_to(wd)
            names = [name or ""]
            if tool.parse is compare.parse_codebroom and kind == "import":
                # one finding per import statement, naming every unused alias: "a, b as c"
                names = label.split(": ", 1)[-1].split(", ")
            for each in names:
                if kind == "import":  # the name bound: `x` for "a as x", `a` for "a.b"
                    each = each.split(" as ")[-1] if " as " in each else each.split(".")[0]
                words = NAME.findall(each)
                r.findings.append([path.as_posix(), int(line), compare.FAMILY.get(kind, kind),
                                   words[-1] if words else None, label])
    return r


def found_by(item, findings):
    """Reported on one of the item's lines, under the item's name. Tools disagree on what to
    call a module-level variable (variable, constant, "public definition"), so the kind of
    finding doesn't matter, only which name and where."""
    lines = set(item["match"])
    return any(f[0] == item["file"] and f[1] in lines and f[3] == item["name"]
               for f in findings)


def run(repos, labels_path, out, names, workers, timeout, cache, verdicts=None):
    labels = json.loads(Path(labels_path).read_text("utf-8"))
    by_name = {Path(r).name: r for r in repos}
    tools = [t for t in compare.tools() if not names or t.name in names]
    jobs = [(t, by_name[repo], c["parent"]) for repo, data in labels["repos"].items()
            for c in data["commits"] if any(not i["excluded"] for i in c["items"])
            for t in tools]
    done = json.loads(Path(cache).read_text("utf-8")) if cache and Path(cache).is_file() else {}

    def job(args):
        tool, repo, parent = args
        key = f"{tool.name}|{Path(repo).name}|{parent}"
        if key in done:
            return key, done[key]
        r = asdict(run_one(tool, repo, parent, timeout))
        print(f"{key}: {len(r['findings'])} findings, {r['seconds']:.1f} s {r['error']}",
              file=sys.stderr, flush=True)
        return key, r

    with ThreadPoolExecutor(workers) as pool:
        for key, r in pool.map(job, jobs):
            done[key] = r
            if cache:
                Path(cache).write_text(json.dumps(done), "utf-8")
    # the report covers every tool with results for all the commits, not only the ones just run
    parents = [(repo, c["parent"]) for repo, data in labels["repos"].items()
               for c in data["commits"] if any(not i["excluded"] for i in c["items"])]
    tools = [t for t in compare.tools()
             if all(f"{t.name}|{repo}|{parent}" in done for repo, parent in parents)]
    versions = {t.name: compare.version_of(t, compare.executable(t.exe)) for t in tools
                if compare.executable(t.exe)}
    alarms = judged(labels, done, verdicts) if verdicts else None
    Path(out).write_text(report(labels, tools, done, versions, alarms), "utf-8")
    print(f"wrote {out}", file=sys.stderr)


def report(labels, tools, done, versions, alarms=None):
    rows = [(repo, c, i) for repo, data in labels["repos"].items() for c in data["commits"]
            for i in c["items"] if not i["excluded"]]
    hits = {}
    for t in tools:
        for repo, c, i in rows:
            r = done.get(f"{t.name}|{repo}|{c['parent']}")
            hits[t.name, id(i)] = bool(r and not r["error"] and found_by(i, r["findings"]))
    return render(labels, tools, done, versions, rows, hits, alarms)


def render(labels, tools, done, versions, rows, hits, alarms=None):
    n = len(rows)
    runs = {t.name: [r for k, r in done.items() if k.startswith(t.name + "|")] for t in tools}
    def reports(name):
        return {k.split("|", 1)[1]: sorted({tuple(f[:4]) for f in r["findings"]})
                for k, r in done.items() if k.startswith(name + "|")}

    shown = []
    for t in tools:  # a variant gets its own rows unless it reports exactly what its base does
        base = next((b for b in shown if b.name == t.base), None)
        if base is None or reports(t.name) != reports(base.name):
            shown.append(t)
    out = ["# Dead code that maintainers deleted", "",
           "*Written by `benchmarks/deletions.py`; rerun it to reproduce.*", "",
           f"The maintainers of {', '.join(labels['repos'])} deleted these {n} functions, "
           "classes, methods, variables, constants, imports and arguments in commits that say "
           "they were unused. Each tool ran on the code as it was just before each deletion. "
           "The question is how many of the deleted items each tool reported.", "",
           "Unlike `RESULTS.md`, nobody chose these examples with codebroom's rules in mind. "
           "codebroom was changed after this benchmark to fix false alarms it found, not "
           "to find more of these items, and the version before those fixes has a row of its "
           "own. How the items were picked is under [Method](#method).", "",
           "| Tool | Found | " + " | ".join(label.capitalize() for _, label in KINDS)
           + " | Private | Public | Seconds per run |",
           "|---|---|" + "---|" * len(KINDS) + "---|---|---|"]
    for t in shown:
        got = [i for *_, i in rows if hits[t.name, id(i)]]
        errors = [r["error"] for r in runs[t.name] if r["error"]]
        cells = []
        for kind, _ in KINDS:
            total = sum(1 for *_, i in rows if i["kind"] == kind)
            cells.append(f"{sum(1 for i in got if i['kind'] == kind)} / {total}")
        for public in (False, True):
            total = sum(1 for *_, i in rows if i["public"] == public)
            cells.append(f"{sum(1 for i in got if i['public'] == public)} / {total}")
        secs = sorted(r["seconds"] for r in runs[t.name] if not r["error"])
        median = f"{secs[len(secs) // 2]:.1f}" if secs else "—"
        name = f"{t.name} {versions.get(t.name, '')}".strip()
        if errors:
            name += f" ({len(errors)} of {len(runs[t.name])} runs failed: {errors[0]})"
        out.append(f"| {name} | **{len(got)} / {n}** ({len(got) / n:.0%}) | "
                   + " | ".join(cells) + f" | {median} |")
    out += ["", "*Public* means a name a library's users could import: no leading underscore "
            "anywhere in its path, and for imports, only those in an `__init__.py`. Tools that "
            "know a project is a library stay quiet about these on purpose, because deleting "
            "public code can break other people's programs.", ""]
    named = {t.name for t in shown}
    hidden = [t.name for t in tools if t.name not in named]
    if hidden:
        out += [f"{' and '.join(f'`{h}`' for h in hidden)} reported exactly what the tool "
                "without the option reported, so "
                + ("it has no row of its own." if len(hidden) == 1 else
                   "they have no rows of their own."), ""]
    out += method(labels, rows, tools, alarms)
    if alarms:
        out += false_alarms(alarms, shown)
    notes = HERE / "deletions" / "notes.md"  # written by hand, from the tables above
    if notes.is_file():
        out += [notes.read_text("utf-8").strip(), ""]
    out += ["## Every deleted item", "",
            "| Repository | Commit | Where | What | " + " | ".join(t.name for t in shown) + " |",
            "|---|---|---|---|" + "---|" * len(shown)]
    for repo, c, i in rows:
        url = f"https://github.com/{URLS.get(repo, repo)}/commit/{c['commit']}"
        notes = [w for w, on in (("public", i["public"]), ("chain", i["chain"]),
                                 ("used by tests", i["tests_used_it"])) if on]
        what = f"{i['kind']} `{i['key'].replace('import:', '')}`" + (
            f" ({', '.join(notes)})" if notes else "")
        marks = " | ".join("✓" if hits[t.name, id(i)] else "·" for t in shown)
        out.append(f"| {repo} | [{c['commit'][:9]}]({url}) {c['date']} | "
                   f"`{i['file']}:{i['line']}` | {what} | {marks} |")
    return "\n".join(out) + "\n"


def false_alarms(alarms, shown):
    alarms = dict(alarms)
    public_first = alarms.pop("public in codebroom's first draw", None)
    sample = alarms.pop("first claims sample", None)
    again = alarms.pop("redrawn", {})
    per = max(sum(alarms[t.name].values()) for t in shown if t.name in alarms)
    out = ["## False alarms, from a sample", "",
           f"Finding deleted code is half the job; the other half is not crying wolf. From the "
           f"newest labelled commit in each repository, up to {per} of each tool's other "
           "reports were drawn at random (seed 2026). They went into one shuffled list without "
           "tool names, and codebroom's maintainer judged each by reading the code and searching "
           "the whole repository for the name, without knowing which tool had made it. "
           "`deletions/verdicts.json` has every verdict with its reason.", ""]
    for tool, why in again.items():
        out += [f"The draw for {tool} was redone {why}. Its new reports were shuffled among two "
                "reports nobody had judged yet from each other tool, and judged the same way.", ""]
    out += ["| Tool | Dead code | Used (a false alarm) | Public API nothing here uses | Can't tell |",
            "|---|---|---|---|---|"]

    def row(label, c):
        n = sum(c.values())
        return (f"| {label} | {c['dead']} / {n} | {c['used']} / {n} | {c['api']} / {n} "
                f"| {c['unsure']} / {n} |")
    for t in shown:
        if t.name in alarms:
            out.append(row(t.name, alarms[t.name]))
    for name in (EARLIER, "codebroom"):
        if claims_of(name) in alarms:
            out.append(row(f"*{name}: every dead-code claim*", alarms[claims_of(name)]))
    if REMOVED in alarms:
        out.append(row("*the claims codebroom's fixes took away*", alarms[REMOVED]))
    if public_first is not None:
        first = (f" A first sample of 10 of them, drawn after seeing the table above, found "
                 f"{sample['dead']} dead, {sample['used']} used and {sample['api']} public API."
                 if sample else "")
        out += ["", f"codebroom lists public names that nothing in the project uses on their own, "
                f"as *{PUBLIC_KIND}*, and never counts them as dead code: {public_first} of its "
                "first 10 came from that list. So its other reports, its dead-code claims, were "
                f"judged on their own.{first} codebroom was then changed to stop the kinds of false "
                "alarm that sample found (see *Where codebroom went wrong*), which took away half "
                "its claims at these commits and added none. Every claim of both versions was "
                "then judged: the ones the fixes took away and the ones that remained went into "
                "one list, with two fresh reports from each other tool, so it didn't show which "
                "claims the current codebroom still makes. Its row of 10 reports is a new draw, "
                "made like the others. These five commits are the ones that sample came from, so "
                "the current codebroom's figures here may be kinder than on other code."]
    out += ["", "*Public API* reports are right that nothing in the repository uses the name, "
            "but these are libraries: deleting a public name breaks their users. With samples "
            "this small, read the table as a rough guide; the false-alarm rates in `RESULTS.md` "
            "come from a corpus where every item is labelled.", ""]
    return out


def method(labels, rows, tools, alarms=None):
    from collections import Counter
    dropped, skipped = Counter(), Counter()
    for data in labels["repos"].values():
        for c in data["commits"]:
            for i in c["items"]:
                if i["excluded"]:
                    dropped[re.sub(r" (at|on line) .*| \(.*|: the function gained .*", "",
                                   i["excluded"])] += 1
        for s in data["skipped"]:
            skipped[s["reason"]] += 1
    heads = ", ".join(f"{repo} at `{data['head'][:9]}`" for repo, data in labels["repos"].items())
    chain = sum(1 for *_, i in rows if i["chain"])
    out = ["## Method", "",
           f"1. Commits whose message matches `{labels['message']}` (any case), not merges or "
           f"reverts, in the full history of {heads}.",
           "2. For each changed `.py` file in the library itself (not tests), the syntax trees "
           "before and after the commit are compared. An item counts as deleted if it was "
           "there before and gone after. If a function went, its arguments and local variables "
           "went with it and aren't counted again. Files deleted whole are left out: only "
           "codebroom reports unused modules, so they would only add to its score.",
           "3. An item is dropped from the labels if anything still used it just before the "
           "commit. That means the commit rewrote a line that used it, or the name is still "
           "used somewhere the commit didn't touch. A use counts only if it is in other code "
           "the same commit deleted, or in a test the commit deleted. Locals and arguments are "
           "checked by reading the function. This also drops some genuinely dead items whose "
           "name happens to be used elsewhere, the hardest case for every tool here.",
           f"4. That left **{len(rows)} items from "
           f"{len({(r, c['commit']) for r, c, _ in rows})} commits**. {chain} of them were "
           "used only by other code the same commit deleted (*chain* in the list below). The "
           "labels are in `deletions/labels.json`, with every dropped item and the reason.",
           "5. Each tool ran on a fresh copy of the whole repository at the commit's parent, "
           "with the options used in `RESULTS.md`. An item is found if the tool reported its "
           "name on one of its lines: the `def` line or a decorator, the import statement, the "
           "assignment, or the argument. *Seconds per run* is the median time of one run, with "
           "other runs going on at the same time, so read it as rough. Skylos checks what it "
           "finds by searching the code, and by default stops after 120 seconds and leaves out "
           "whatever it hasn't checked; here it got an hour (`SKYLOS_GREP_BUDGET=3600`), so its "
           "results don't depend on how busy the machine was. It ran without ripgrep, which "
           "Skylos says makes that search much faster.", "",
           "Dropped as not clearly unused before the commit: "
           + ", ".join(f"{v} ({k})" for k, v in dropped.most_common()) + ". Commits skipped: "
           + ", ".join(f"{v} ({k})" for k, v in skipped.most_common()) + ".", "",
           "Each tool also reported many things nobody deleted. Those aren't necessarily wrong, "
           "because maintainers don't delete all their dead code at once"
           + (", so a sample of them was judged by hand (below)." if alarms else
              ". The false-alarm rates in `RESULTS.md` come from a corpus where every item is "
              "labelled."), ""]
    return out


# -- false alarms, judged blind ----------------------------------------------------------
VERDICTS = {"dead": "dead code", "used": "used: a false alarm",
            "api": "public API nothing here uses", "unsure": "can't tell"}


def newest(labels):
    """Per repository, the most recent labelled commit."""
    return {repo: max((c for c in data["commits"] if any(not i["excluded"] for i in c["items"])),
                      key=lambda c: c["date"]) for repo, data in labels["repos"].items()}


EARLIER = "codebroom before the fixes"
# The first three draws were made when "codebroom" meant the version now called EARLIER. To
# draw them again, read its results under that name, and leave the tool out that was added later.
THEN = {"codebroom": EARLIER}
CLAIMS = "codebroom, dead-code claims only"
PUBLIC_KIND = "public, unused inside this project"


def claims_of(tool):
    return f"{tool}, dead-code claims only"


def tools_then():
    return [t for t in compare.tools() if t.name != EARLIER]


def pool_of(name, labels, done, claims_only=False):
    """A tool's reports, in the newest labelled commit of each repository, that no label
    explains. With claims_only, not codebroom's list of public names nothing uses."""
    pool = set()
    for repo, c in newest(labels).items():
        r = done.get(f"{name}|{repo}|{c['parent']}")
        items = [i for i in c["items"] if not i["excluded"]]
        for f in (r["findings"] if r and not r["error"] else []):
            public = len(f) > 4 and f[4].startswith(PUBLIC_KIND)
            if f[3] and not (claims_only and public) and not any(found_by(i, [f]) for i in items):
                pool.add((repo, c["parent"], f[0], f[1], f[3]))
    return pool


def drawn(labels, done, per_tool, seed):
    """The first draw: {tool: [(repo, parent, file, line, name), ...]}, reports no label
    explains, at random."""
    rng, picks, pools = random.Random(seed), {}, {}
    for t in tools_then():
        pool = pool_of(THEN.get(t.name, t.name), labels, done)
        if t.base and pools.get(t.base) == pool:
            continue  # a variant that reports exactly what its base tool does
        pools[t.name] = pool
        picks[t.name] = rng.sample(sorted(pool), min(per_tool, len(pool)))
    return picks


def claims(labels, done, per_tool, seed):
    """The second draw. codebroom keeps public names nothing uses in a list of their own and
    never counts them as dead. This draws from its other reports only, avoiding the first draw,
    plus decoys: two more reports per other tool, so the list still doesn't say whose is whose."""
    first = drawn(labels, done, per_tool, seed)
    seen = {k for picks in first.values() for k in picks}
    rng, picks = random.Random(seed + 2), {}
    for t in tools_then():
        if t.name not in first:
            continue
        mine = t.name == "codebroom"
        pool = pool_of(THEN.get(t.name, t.name), labels, done, claims_only=mine) - seen
        name = CLAIMS if mine else t.name
        picks[name] = rng.sample(sorted(pool), min(per_tool if mine else 2, len(pool)))
        seen |= set(picks[name])
    return picks


def redrawn(labels, done, tool, per_tool, seed, judged_keys):
    """The third draw: one tool's reports again after its runs were redone (seed + 4), plus two
    reports nobody has judged yet from each other tool, so the list still doesn't say whose is
    whose."""
    rng = random.Random(seed + 4)
    pools = {t.name: pool_of(THEN.get(t.name, t.name), labels, done) for t in tools_then()}
    picks = {tool: rng.sample(sorted(pools[tool]), min(per_tool, len(pools[tool])))}
    seen = set(picks[tool]) | judged_keys
    for t in tools_then():
        if t.name == tool or (t.base and pools.get(t.base) == pools[t.name]):
            continue
        fresh = sorted(pools[t.name] - seen)
        picks[t.name] = rng.sample(fresh, min(2, len(fresh)))
        seen |= set(picks[t.name])
    return picks


REMOVED = "reports the fixes took away"


def after_fixes(labels, done, per_tool, seed, judged_keys):
    """The fourth draw, after codebroom's fixes for the false alarms found above (seed + 6):
    up to per_tool of its reports at random; every one of its dead-code claims, and every claim
    of EARLIER's that it no longer makes, so both versions' claims are judged in full; and two
    reports nobody has judged yet from each other tool. Shuffled together, the list doesn't say
    whose report is whose, or whether the current codebroom still makes it."""
    rng = random.Random(seed + 6)
    pools = {t.name: pool_of(t.name, labels, done) for t in compare.tools()}
    mine = pool_of("codebroom", labels, done, claims_only=True)
    picks = {"codebroom": rng.sample(sorted(pools["codebroom"]),
                                     min(per_tool, len(pools["codebroom"]))),
             CLAIMS: sorted(mine),
             REMOVED: sorted(pools[EARLIER] - pools["codebroom"])}
    seen = {k for ks in picks.values() for k in ks} | judged_keys
    for t in compare.tools():
        if t.name in ("codebroom", EARLIER) or (t.base and pools.get(t.base) == pools[t.name]):
            continue
        fresh = sorted(pools[t.name] - seen)
        picks[t.name] = rng.sample(fresh, min(2, len(fresh)))
        seen |= set(picks[t.name])
    return picks


def sample(repos, labels_path, cache, out, per_tool, seed, keep, second=False, redraw=None,
           verdicts_path=None, after=False):
    """Write the drawn reports as one shuffled list, without saying which tool made them."""
    labels = json.loads(Path(labels_path).read_text("utf-8"))
    done = json.loads(Path(cache).read_text("utf-8"))
    by_name = {Path(r).name: r for r in repos}
    if after:
        data = json.loads(Path(verdicts_path).read_text("utf-8"))
        old = {tuple(k): sid for sid, k in data["keys"].items()}
        picks = after_fixes(labels, done, per_tool, seed, set(old))
        keys = sorted({k for ks in picks.values() for k in ks if k not in old})
        random.Random(seed + 7).shuffle(keys)
        start = 1 + max(int(sid[1:]) for sid in data["keys"])
        Path(out).with_suffix(".draw.json").write_text(json.dumps(  # every pick, judged or not
            {name: [list(k) for k in ks] for name, ks in picks.items()}, indent=1) + "\n", "utf-8")
    elif redraw:
        data = json.loads(Path(verdicts_path).read_text("utf-8"))
        old = {tuple(k): sid for sid, k in data["keys"].items()}
        picks = redrawn(labels, done, redraw, per_tool, seed, set(old))
        keys = sorted({k for ks in picks.values() for k in ks if k not in old})
        random.Random(seed + 5).shuffle(keys)
        start = 1 + max(int(sid[1:]) for sid in data["keys"])
        draw = {sid: list(k) for k, sid in old.items() if k in set(picks[redraw])}
        Path(out).with_suffix(".draw.json").write_text(json.dumps(  # its picks judged before
            {"tool": redraw, "judged": draw, "new": [list(k) for k in picks[redraw]
                                                     if k not in old]}, indent=1) + "\n", "utf-8")
    else:
        draw = claims if second else drawn
        keys = sorted({k for picks in draw(labels, done, per_tool, seed).values() for k in picks})
        random.Random(seed + (3 if second else 1)).shuffle(keys)
        start = 1 + (len(json.loads(Path(out).with_name("sample.keys.json").read_text("utf-8")))
                     if second else 0)
    trees, lines = {}, ["# Reports to judge", "",
                        "Verdicts: " + ", ".join(f"`{k}` ({v})" for k, v in VERDICTS.items()), ""]
    for n, (repo, parent, file, line, name) in enumerate(keys, start):
        root = Path(keep) / f"{repo}-{parent[:9]}"
        if root not in trees:
            if not root.is_dir():
                checkout(by_name[repo], parent, root)
            trees[root] = {p.relative_to(root).as_posix(): p.read_text("utf-8", "replace")
                           for p in root.rglob("*")
                           if p.is_file() and p.suffix in (".py", ".pyi", ".rst", ".md", ".txt",
                                                           ".toml", ".cfg", ".ini")}
        text = trees[root].get(file, "").splitlines()
        lines += [f"## S{n:02} {repo} `{file}:{line}` `{name}`", "", "```"]
        lines += [f"{'>' if i == line else ' '}{i:5} | {text[i - 1]}"
                  for i in range(max(1, line - 2), min(len(text), line + 2) + 1)]
        word, hits = re.compile(rf"\b{re.escape(name)}\b"), []
        for path, body in sorted(trees[root].items()):
            for i, row in enumerate(body.splitlines(), 1):
                if word.search(row) and not (path == file and i == line):
                    hits.append(f"{path}:{i}: {row.strip()[:110]}")
        lines += ["```", "", f"`{name}` appears {len(hits)} other times"
                  + (":" if hits else "."), ""]
        lines += [f"    {h}" for h in hits[:14]] + (["    ..."] if len(hits) > 14 else []) + [""]
    Path(out).write_text("\n".join(lines) + "\n", "utf-8")
    Path(out).with_suffix(".keys.json").write_text(json.dumps(
        {f"S{n:02}": list(k) for n, k in enumerate(keys, start)}, indent=1) + "\n", "utf-8")
    print(f"wrote {out}: {len(keys)} reports", file=sys.stderr)


def judged(labels, done, verdicts_path):
    """{draw: Counter(verdict)} over the reports drawn for each tool. The draws are kept with
    the verdicts, so rerunning one tool can't change which reports count for another."""
    from collections import Counter
    data = json.loads(Path(verdicts_path).read_text("utf-8"))
    out = {tool: Counter(data["verdicts"][sid][0] for sid in sids)
           for tool, sids in data["draws"].items()}
    said = {}
    for repo, c in newest(labels).items():
        r = done.get(f"{EARLIER}|{repo}|{c['parent']}") or {"findings": []}
        for f in r["findings"]:
            said[(repo, c["parent"], f[0], f[1], f[3])] = f[4] if len(f) > 4 else ""
    out["public in codebroom's first draw"] = sum(
        1 for sid in data["draws"][EARLIER]
        if said.get(tuple(data["keys"][sid]), "").startswith(PUBLIC_KIND))
    out["first claims sample"] = Counter(
        data["verdicts"][sid][0] for sid in data["replaced draws"].get(claims_of(EARLIER), []))
    out["redrawn"] = data.get("redrawn", {})
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("mine")
    m.add_argument("repos", nargs="+")
    m.add_argument("--out", default=HERE / "deletions" / "labels.json")
    r = sub.add_parser("run")
    r.add_argument("repos", nargs="+")
    r.add_argument("--labels", default=HERE / "deletions" / "labels.json")
    r.add_argument("--out", default=HERE / "DELETIONS.md")
    r.add_argument("--tool", action="append", help="only this tool (repeatable)")
    r.add_argument("--workers", type=int, default=6)
    r.add_argument("--timeout", type=int, default=900)
    r.add_argument("--cache", help="keep raw results in this JSON file and reuse them")
    r.add_argument("--verdicts", help="judged reports, from `sample`, to score false alarms")
    sp = sub.add_parser("sample", help="draw reports per tool and list them, blind, to judge")
    sp.add_argument("repos", nargs="+")
    sp.add_argument("--labels", default=HERE / "deletions" / "labels.json")
    sp.add_argument("--cache", required=True)
    sp.add_argument("--out", required=True)
    sp.add_argument("--keep", required=True, help="folder for the checked-out copies")
    sp.add_argument("--second", action="store_true",
                    help="draw codebroom's dead-code claims only, among decoys")
    sp.add_argument("--redraw", metavar="TOOL",
                    help="draw this tool's reports again, after its runs were redone")
    sp.add_argument("--after-fixes", action="store_true",
                    help="draw codebroom's reports and claims after its false-alarm fixes, with "
                         "the reports the fixes took away, among decoys")
    sp.add_argument("--verdicts", default=HERE / "deletions" / "verdicts.json")
    for p in (r, sp):
        p.add_argument("--per-tool", type=int, default=10)
        p.add_argument("--seed", type=int, default=2026)
    args = ap.parse_args()
    if args.cmd == "mine":
        mine(args.repos, args.out)
    elif args.cmd == "sample":
        sample(args.repos, args.labels, args.cache, args.out, args.per_tool, args.seed, args.keep,
               args.second, args.redraw, args.verdicts, args.after_fixes)
    else:
        run(args.repos, args.labels, args.out, args.tool, args.workers, args.timeout, args.cache,
            args.verdicts)


if __name__ == "__main__":
    main()
