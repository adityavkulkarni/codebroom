"""Measure how much installed code a script really uses (Python 3.12+).

Counts Python functions that ran at least once, per installed
package. Compiled (C/Rust) code and packages' own test folders aren't counted.
"""
import ast
import importlib.metadata as md
import os
import runpy
import sys

ran = set()


def _on_start(code, offset):
    ran.add((code.co_filename, code.co_firstlineno, code.co_name))
    return sys.monitoring.DISABLE  # one hit per function is enough


def _functions(path):
    try:
        with open(path, "rb") as f:
            tree = ast.parse(f.read())
    except (SyntaxError, ValueError, OSError):
        return set()
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            first = min([n.lineno] + [d.lineno for d in n.decorator_list])
            out.add((path, first, n.name))
    return out


def report(used):
    rows = []
    for dist in md.distributions():
        name = dist.metadata["Name"]
        if name in ("pip", "setuptools", "wheel"):
            continue
        size, funcs = 0, set()
        for f in dist.files or ():
            path = os.path.realpath(f.locate())
            if not os.path.isfile(path) or path.endswith(".pyc"):
                continue
            size += os.path.getsize(path)
            if path.endswith(".py") and not {"tests", "test"} & set(f.parts):
                funcs |= _functions(path)
        rows.append((size, name, len(funcs & used), len(funcs)))
    rows.sort(reverse=True)
    total_used, total = sum(r[2] for r in rows), sum(r[3] for r in rows)
    if not total:
        return print("No installed packages found.")
    print(f"\nYou installed {sum(r[0] for r in rows) / 1e6:.0f} MB and "
          f"{total:,} Python functions.\nYou used {total_used:,} of them "
          f"({total_used / total:.1%}).\n", file=sys.stderr)
    for size, name, u, t in rows:
        pct = f"{u / t:6.1%}" if t else "   n/a"
        print(f"  {name:<20}{size / 1e6:7.1f} MB  {u:>5,} / {t:<7,}{pct}", file=sys.stderr)


def main(argv):
    if sys.version_info < (3, 12):
        sys.exit("`codebroom run` needs Python 3.12 or newer.")
    sys.argv = argv
    sys.path.insert(0, os.path.dirname(os.path.abspath(argv[0])))
    mon = sys.monitoring
    mon.use_tool_id(mon.PROFILER_ID, "codebroom")
    mon.register_callback(mon.PROFILER_ID, mon.events.PY_START, _on_start)
    mon.set_events(mon.PROFILER_ID, mon.events.PY_START)
    try:
        runpy.run_path(argv[0], run_name="__main__")
    finally:
        mon.set_events(mon.PROFILER_ID, 0)
        mon.free_tool_id(mon.PROFILER_ID)
        report({(os.path.realpath(p), line, n) for p, line, n in list(ran)})
    return 0
