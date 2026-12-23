"""Apply fixes in memory, then write them, with a way back if tests fail."""
import ast
import difflib
import subprocess
from pathlib import Path

from .scan import Project

AGGRESSIVE = ("unused function", "unused class", "unused constant")


def _blank(line):
    return not line.strip()


def splice(lines, start, end, new):
    """Replace lines start..end (1-based) and tidy the blank lines a removal leaves."""
    lines[start - 1:end] = [new] if new else []
    if new:
        return
    i = start - 1  # first line after the removed block
    above = 0
    while i - above - 1 >= 0 and _blank(lines[i - above - 1]):
        above += 1
    below = 0
    while i + below < len(lines) and _blank(lines[i + below]):
        below += 1
    if i - above == 0:          # removed from the top of the file: no blank lines there
        drop = above + below
    elif i + below == len(lines):  # removed from the end: no trailing blank lines
        drop = above + below
    else:
        drop = min(above, below)
    del lines[i - above:i - above + drop]


def fix_for(edit, lines):
    """One finding's edit as the smallest change to its file, for an editor to make:
    replace lines `line` to `end` (1-based, inclusive) with `text`. None if nothing changes."""
    start, end, new = edit
    lo, hi = start - 1, end  # splice changes nothing outside these and the blank lines next to them
    while lo > 0 and _blank(lines[lo - 1]):
        lo -= 1
    while hi < len(lines) and _blank(lines[hi]):
        hi += 1
    after = list(lines)
    splice(after, start, end, new)
    n, m = len(lines), len(after)
    a, b = lo, n - hi
    while a < min(n, m) - b and lines[a] == after[a]:
        a += 1
    while a + b < min(n, m) and lines[n - 1 - b] == after[m - 1 - b]:
        b += 1
    if n == m == a + b:
        return None
    return {"line": a + 1, "end": n - b, "text": "".join(after[a:m - b])}


def plan(sources, words=(), aggressive=False, library=False, config=None):
    """Return {file: new source}. Repeats, since one removal can expose another."""
    now, fixed = dict(sources), []
    for _ in range(10):
        project, edits = Project(now, words, library, config), {}
        for f in project.scan():
            wanted = f.safe or (aggressive and f.kind in AGGRESSIVE)
            if f.edit and wanted:
                edits.setdefault(f.file, []).append(f)
        changed = False
        for file, findings in edits.items():
            lines, floor = list(project.lines[file]), float("inf")
            applied = []
            for f in sorted(findings, key=lambda f: (-f.edit[1], f.edit[0])):
                start, end, new = f.edit
                if end >= floor:
                    continue  # overlaps an edit already made; next pass gets it
                splice(lines, start, end, new)
                floor = start
                applied.append(f)
            text = "".join(lines)
            try:
                ast.parse(text)
            except SyntaxError:
                continue  # never write a file that doesn't parse
            if applied and text != now[file]:
                now[file], changed = text, True
                fixed += applied
        if not changed:
            break
    return {f: s for f, s in now.items() if s != sources[f]}, fixed


def diff(sources, new):
    out = []
    for f, text in new.items():
        out += difflib.unified_diff(sources[f].splitlines(), text.splitlines(),
                                    f"a/{f}", f"b/{f}", lineterm="")
    return "\n".join(out)


def uncommitted(root, files):
    """Files with uncommitted changes, or None if this isn't a git repo."""
    try:
        r = subprocess.run(["git", "status", "--porcelain", "--", *files], cwd=root,
                           capture_output=True, text=True)
    except FileNotFoundError:
        return None
    return None if r.returncode else [ln[3:] for ln in r.stdout.splitlines()]


def write(root, sources):
    for f, text in sources.items():
        (Path(root) / f).write_bytes(text.encode("utf-8"))


def passes(root, command):
    return subprocess.run(command, shell=True, cwd=root).returncode == 0
