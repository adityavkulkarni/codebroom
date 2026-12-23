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


def mine_commit(repo, package, sha, parent, subject, date):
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
            items, reason = mine_commit(repo, package, sha, parents.split()[0], subject, date)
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
    findings: list = field(default_factory=list)  # [file, line, family, name]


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
        except (ValueError, KeyError) as e:
            tail = (p.stderr or p.stdout).strip().splitlines()[-1:] or [repr(e)]
            r.error = f"failed (exit {p.returncode}): {tail[0]}"
            return r
        for path, line, kind, _label, name in raw:
            path = Path(path)
            if path.is_absolute() and path.resolve().is_relative_to(wd):
                path = path.resolve().relative_to(wd)
            words = NAME.findall(name or "")
            r.findings.append([path.as_posix(), int(line), compare.FAMILY.get(kind, kind),
                               words[-1] if words else None])
    return r


def found_by(item, findings):
    """Reported on one of the item's lines, under the item's name. Tools disagree on what to
    call a module-level variable (variable, constant, "public definition"), so the kind of
    finding doesn't matter, only which name and where."""
    lines = set(item["match"])
    return any(f[0] == item["file"] and f[1] in lines and f[3] == item["name"]
               for f in findings)


def run(repos, labels_path, out, names, workers, timeout, cache):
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
    versions = {t.name: compare.version_of(t, compare.executable(t.exe)) for t in tools
                if compare.executable(t.exe)}
    Path(out).write_text(report(labels, tools, done, versions), "utf-8")
    print(f"wrote {out}", file=sys.stderr)


def report(labels, tools, done, versions):
    rows = [(repo, c, i) for repo, data in labels["repos"].items() for c in data["commits"]
            for i in c["items"] if not i["excluded"]]
    hits = {}
    for t in tools:
        for repo, c, i in rows:
            r = done.get(f"{t.name}|{repo}|{c['parent']}")
            hits[t.name, id(i)] = bool(r and not r["error"] and found_by(i, r["findings"]))
    return render(labels, tools, done, versions, rows, hits)


def render(labels, tools, done, versions, rows, hits):
    n = len(rows)
    runs = {t.name: [r for k, r in done.items() if k.startswith(t.name + "|")] for t in tools}
    shown = []
    for t in tools:  # a variant gets its own row only if it finds something different
        base = next((b for b in shown if b.name == t.base), None)
        if base is None or any(hits[t.name, id(i)] != hits[base.name, id(i)] for *_, i in rows):
            shown.append(t)
    out = ["# Dead code that maintainers deleted", "",
           "*Written by `benchmarks/deletions.py`; rerun it to reproduce.*", "",
           f"The maintainers of {', '.join(labels['repos'])} deleted these {n} functions, "
           "classes, methods, variables, constants, imports and arguments in commits that say "
           "they were unused. Each tool ran on the code as it was just before each deletion. "
           "The question is how many of the deleted items each tool reported.", "",
           "Unlike `RESULTS.md`, nobody chose these examples with codebroom's rules in mind, "
           "and codebroom wasn't changed after seeing them. How the items were picked is under "
           "[Method](#method).", "",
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
    hidden = [t.name for t in tools if t not in shown]
    if hidden:
        out += [f"{', '.join(f'`{h}`' for h in hidden)} found exactly what the tool without "
                "the option found, so it has no row of its own.", ""]
    out += method(labels, rows, tools)
    out += ["## Every deleted item", "",
            "| Repository | Commit | Where | What | " + " | ".join(t.name for t in shown) + " |",
            "|---|---|---|---|" + "---|" * len(shown)]
    for repo, c, i in rows:
        url = f"https://github.com/{URLS.get(repo, repo)}/commit/{c['commit']}"
        notes = [w for w, on in (("public", i["public"]), ("chain", i["chain"]),
                                 ("used by tests", i["tests_used_it"])) if on]
        what = f"{i['kind']} `{i['key']}`" + (f" ({', '.join(notes)})" if notes else "")
        marks = " | ".join("✓" if hits[t.name, id(i)] else "·" for t in shown)
        out.append(f"| {repo} | [{c['commit'][:9]}]({url}) {c['date']} | "
                   f"`{i['file']}:{i['line']}` | {what} | {marks} |")
    return "\n".join(out) + "\n"


def method(labels, rows, tools):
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
           "assignment, or the argument.", "",
           "Dropped as not clearly unused before the commit: "
           + ", ".join(f"{v} ({k})" for k, v in dropped.most_common()) + ". Commits skipped: "
           + ", ".join(f"{v} ({k})" for k, v in skipped.most_common()) + ".", "",
           "What this doesn't measure: false alarms. The tools also reported many other things "
           "at those commits, and those aren't necessarily wrong, because maintainers don't "
           "delete all their dead code at once. The false-alarm rates in `RESULTS.md` come from "
           "a corpus where every item is labelled.", ""]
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
    args = ap.parse_args()
    if args.cmd == "mine":
        mine(args.repos, args.out)
    else:
        run(args.repos, args.labels, args.out, args.tool, args.workers, args.timeout, args.cache)


if __name__ == "__main__":
    main()
