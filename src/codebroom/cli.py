import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

from . import __version__
from . import clean as cleaning
from . import config as settings
from . import output
from .scan import NOT_DEAD, PUBLIC, SLOW, Project, check_dependencies, is_library, load, load_text


def _project(args):
    root = Path(args.path)
    if not root.exists():
        sys.exit(f"{root} doesn't exist.")
    if root.is_file():
        sys.exit(f"Give a folder, not a file: codebroom looks across a whole project "
                 f"(try `codebroom {args.cmd} {root.parent or '.'}`).")
    config = settings.load(root)
    config.exclude = [*config.exclude, *getattr(args, "exclude", [])]
    sources, skipped = load(root, config)
    if not sources:
        sys.exit(f"No Python files found in {root}")
    return config, sources, skipped


def cmd_scan(args):
    config, sources, skipped = _project(args)
    project = Project(sources, load_text(args.path, config, skipped), is_library(args.path, config),
                      config)
    found = project.scan()
    fmt = "json" if args.json else args.format
    if args.only:
        wanted = {Path(p).resolve() for p in args.only}
        found = [f for f in found if (Path(args.path) / f.file).resolve() in wanted]
    baseline_path = args.baseline or config.baseline
    if args.update_baseline:
        path = baseline_path or ".codebroom-baseline.json"
        output.write_baseline(Path(args.path) / path if not Path(path).is_absolute() else path,
                              found)
        print(f"Saved {len(found)} findings to {path}. Later scans only report new ones.")
        return 0
    hidden = 0
    if baseline_path:
        full = Path(baseline_path) if Path(baseline_path).is_absolute() else \
            Path(args.path) / baseline_path
        base = output.load_baseline(full)
        if base is not None:
            kept = output.new_only(found, base)
            hidden, found = len(found) - len(kept), kept
    fail_on = args.fail_on or config.fail_on
    code = 1 if output.fails(found, fail_on) else 0
    if fmt == "sarif":
        print(output.sarif(found, args.path))
        return code
    if fmt == "github":
        if found:
            print(output.github(found, args.path))
        return code
    unused_deps, unknown = check_dependencies(args.path, project)
    total = sum(map(len, project.lines.values()))
    dead = {(f.file, i) for f in found if f.kind not in NOT_DEAD
            for i in range(f.line, f.end + 1)}
    share = len(dead) / total if total else 0
    if fmt == "json":
        print(json.dumps({"version": __version__, "lines": total, "flagged_lines": len(dead),
                          "unused_dependencies": unused_deps, "hidden_by_baseline": hidden,
                          "findings": [output.as_dict(f, project.lines.get(f.file))
                                       for f in found]}, indent=2))
        return code
    print(f"\n  {share:.1%} of this project can probably be swept away")
    print(f"  {len(dead):,} of {total:,} lines, in {len(sources):,} files\n")
    groups = defaultdict(list)
    for f in found:
        groups[f.kind].append(f)
    order = sorted(groups.items(), key=lambda g: (g[0] in NOT_DEAD, -sum(f.lines for f in g[1])))
    for kind, items in order:
        safe = sum(f.safe for f in items)
        print(f"{kind} ({len(items)}" + (f", {safe} safe to auto-fix)" if safe else ", review)"))
        for f in sorted(items, key=lambda f: (-f.lines, f.file, f.line))[
                :None if args.all else 5]:
            print(f"    {f.file}:{f.line}  {f.message}")
        if not args.all and len(items) > 5:
            print(f"    ... and {len(items) - 5} more (use --all)")
    if groups[PUBLIC]:
        print("  (public names are not counted above: other people's code may use them)")
    if groups[SLOW]:
        print("  (`codebroom complexity` estimates the time and space of every function)")
    if unused_deps:
        print(f"declared but never imported: {', '.join(unused_deps)}")
    if unknown:
        print(f"not installed here, so not checked: {', '.join(unknown)}")
    if skipped:
        print(f"skipped, could not be read: {', '.join(skipped)}")
    if hidden:
        print(f"{hidden} findings already in the baseline are not shown.")
    if not found:
        print("Nothing to sweep. Clean as a whistle.")
    elif any(f.safe for f in found):
        print("\nNext: `codebroom clean` previews the safe fixes.")
    return code


def cmd_clean(args):
    if args.aggressive and args.apply and not args.test:
        sys.exit("--aggressive --apply also needs --test, so a bad removal can be undone.")
    config, sources, skipped = _project(args)
    new, fixed = cleaning.plan(sources, load_text(args.path, config, skipped), args.aggressive,
                               is_library(args.path, config), config)
    if not new:
        print("Nothing to clean.")
        return 0
    saved = sum(sources[f].count("\n") - new[f].count("\n") for f in new)
    summary = f"{len(fixed)} fixes in {len(new)} files, {saved:,} fewer lines"
    if not args.apply:
        print(cleaning.diff(sources, new))
        print(f"\nPreview only: {summary}. Add --apply to write the changes.")
        return 0
    dirty = cleaning.uncommitted(args.path, list(new))
    if dirty is None and not args.force:
        sys.exit("Not a git repository, so changes can't be undone. Use --force to go ahead.")
    if dirty and not args.force:
        sys.exit("Commit or stash these files first (or use --force): " + ", ".join(dirty))
    if args.test and not cleaning.passes(args.path, args.test):
        sys.exit("The tests already fail before cleaning. Nothing was changed.")
    ok = False
    try:
        cleaning.write(args.path, new)
        ok = not args.test or cleaning.passes(args.path, args.test)
    finally:
        if not ok:
            cleaning.write(args.path, {f: sources[f] for f in new})
    print(f"Done: {summary}." if ok else "Tests failed, so every change was undone.")
    return 0 if ok else 1


def _complexity_results(path, args):
    from .complexity import analyze
    import ast
    import warnings
    path = Path(path)
    if path.is_file():
        config = settings.load(path.parent)
        root, files = path.parent, {path.name: path.read_text("utf-8")}
    else:
        config = settings.load(path)
        config.exclude = [*config.exclude, *getattr(args, "exclude", [])]
        root, (files, _) = path, load(path, config)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        trees = {f: ast.parse(s) for f, s in files.items()}
    return root, config, analyze(trees)


def cmd_complexity(args):
    from .complexity import rank_of
    root, config, results = _complexity_results(args.path, args)
    if not results:
        sys.exit(f"No functions found in {args.path}")
    if args.function:
        results = [r for r in results if r.name == args.function
                   or r.name.rsplit(".", 1)[-1] == args.function]
        if not results:
            sys.exit(f"No function called {args.function}")
    limit = args.max or config.max_complexity
    try:
        limit_rank = rank_of(limit) if limit else None
    except ValueError as e:
        sys.exit(str(e))
    results.sort(key=lambda r: (r.rank, r.cyclomatic), reverse=True)
    over = [r for r in results if limit_rank and r.rank > limit_rank]
    if args.json:
        print(json.dumps([{**r.__dict__, "rank": [float(x) for x in r.rank],
                           "notes": [{"line": a, "end": b, "message": m} for a, b, m in r.notes]}
                          for r in results], indent=2))
        return 1 if args.check and over else 0
    linear = rank_of("O(n)")
    guesses = [r for r in results if r.rank > linear and r.confidence == "low"]
    shown = results if args.all or args.function else [
        r for r in results if r.rank > linear and r.confidence != "low"]
    if not shown:
        shown = results[:10]
    tw = max(len(r.time) + (r.confidence != "high") for r in shown) + 2
    sw = max(len(r.space) for r in shown) + 2
    nw = min(36, max(len(r.name) for r in shown) + 2)
    print("\n  Estimated from the code alone; nothing was run. ~ marks a guess.\n")
    print(f"  {'time':<{tw}}{'space':<{sw}}{'cc':>3}  {'function':<{nw}}where")
    for r in shown:
        mark = "~" if r.confidence != "high" else ""
        legend = ", ".join(f"{k} = {v}" for k, v in r.legend.items())
        print(f"  {r.time + mark:<{tw}}{r.space:<{sw}}{r.cyclomatic:>3}  {r.name:<{nw}}"
              f"{r.file}:{r.line}" + (f"   ({legend})" if legend else ""))
        if r.why and (args.why or args.function or r.rank > linear):
            print(f"  {'':<{tw + sw + 5}}" + " > ".join(r.why[:4]))
        if args.function or args.why:
            for a in r.assumptions:
                print(f"  {'':<{tw + sw + 5}}assumes {a}")
            if r.recursion:
                print(f"  {'':<{tw + sw + 5}}recursion: {r.recursion}")
            for line, _, message in r.notes:
                print(f"  {'':<{tw + sw + 5}}line {line}: {message}")
    rest = len(results) - len(shown)
    if rest and not (args.all or args.function):
        unsure = (f"{rest - len(guesses)} at O(n) or less, {len(guesses)} too unsure to rank"
                  if guesses else "at O(n) or less")
        print(f"\n  ... and {rest} more, {unsure} (use --all)")
    notes = [(r, n) for r in results for n in r.notes]
    if notes and not (args.function or args.why):
        print("\nslow spots, with a faster way to write them")
        for r, (line, _, message) in sorted(notes, key=lambda x: (x[0].file, x[1][0])):
            print(f"    {r.file}:{line}  {message}")
    high_cc = [r for r in results if r.cyclomatic > 10]
    if high_cc and not args.function:
        print(f"\n  {len(high_cc)} functions have more than 10 branches (cc); "
              "they are hard to test and to change.")
    if limit_rank:
        if over:
            print(f"\n{len(over)} functions are slower than the limit, {limit}.")
        else:
            print(f"\nEvery function is within the limit, {limit}.")
    return 1 if args.check and over else 0


def cmd_bench(args):
    from . import bench
    code = bench.main(args.target, gen=args.gen, budget=args.budget, max_n=args.max_n,
                      as_json=args.json)
    if args.json:
        return code
    file, _, func = args.target.partition(":")
    if file.endswith(".py") and Path(file).is_file():
        try:
            _, _, results = _complexity_results(file, args)
        except SyntaxError:
            return code
        hit = [r for r in results if r.name == func]
        if hit:
            r = hit[0]
            legend = ", ".join(f"{k} = {v}" for k, v in r.legend.items())
            print(f"\nReading the code, codebroom estimates {r.time}"
                  + (f" ({legend})" if legend else "") + ".")
    return code


def cmd_report(args):
    from . import report
    config, sources, skipped = _project(args)
    project = Project(sources, load_text(args.path, config, skipped), is_library(args.path, config),
                      config)
    found = project.scan()
    unused_deps, _ = check_dependencies(args.path, project)
    html = report.render(Path(args.path).resolve().name, project, found, unused_deps)
    Path(args.output).write_text(html, "utf-8")
    print(f"Wrote {args.output}. Open it in a browser.")
    return 0


def cmd_run(args):
    from . import measure
    return measure.main([args.script, *args.args])


def cmd_slim(args):
    from . import slim
    return slim.main(args.script, args.output)


def main(argv=None):
    p = argparse.ArgumentParser(prog="codebroom",
                                description="Find and remove code you don't need, "
                                            "and find code that's slower than it has to be.")
    p.add_argument("--version", action="version", version=f"codebroom {__version__}")
    sub = p.add_subparsers(required=True, dest="cmd")

    s = sub.add_parser("scan", help="report code you may not need")
    s.add_argument("path", nargs="?", default=".", type=Path)
    s.add_argument("--all", action="store_true", help="list every finding")
    s.add_argument("--json", action="store_true", help="same as --format json")
    s.add_argument("--format", choices=("text", "json", "sarif", "github"), default="text")
    s.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                   help="leave out matching paths (repeatable)")
    s.add_argument("--baseline", metavar="FILE", help="only report findings not in FILE")
    s.add_argument("--update-baseline", action="store_true",
                   help="save today's findings to the baseline file")
    s.add_argument("--fail-on", choices=settings.FAIL_ON,
                   help="exit 1 if there are findings of this kind (for CI)")
    s.add_argument("--only", nargs="*", metavar="FILE",
                   help="report only on these files (the whole project is still read)")
    s.set_defaults(func=cmd_scan)

    c = sub.add_parser("clean", help="preview or apply fixes")
    c.add_argument("path", nargs="?", default=".", type=Path)
    c.add_argument("--apply", action="store_true", help="write the changes")
    c.add_argument("--aggressive", action="store_true",
                   help="also remove unused functions, classes and constants")
    c.add_argument("--test", metavar="CMD", help="undo everything if this command fails")
    c.add_argument("--force", action="store_true", help="skip the git safety check")
    c.add_argument("--exclude", action="append", default=[], metavar="GLOB")
    c.set_defaults(func=cmd_clean)

    x = sub.add_parser("complexity", help="estimate each function's time and space complexity")
    x.add_argument("path", nargs="?", default=".", help="a folder or a .py file")
    x.add_argument("--all", action="store_true", help="list every function")
    x.add_argument("--why", action="store_true", help="show the reasoning for every function")
    x.add_argument("--function", metavar="NAME", help="explain one function")
    x.add_argument("--json", action="store_true")
    x.add_argument("--max", metavar="O(...)", help='a limit, like "O(n^2)"')
    x.add_argument("--check", action="store_true",
                   help="exit 1 if any function is slower than the limit (for CI)")
    x.add_argument("--exclude", action="append", default=[], metavar="GLOB")
    x.set_defaults(func=cmd_complexity)

    b = sub.add_parser("bench", help="time a function on growing inputs and fit its Big-O")
    b.add_argument("target", help="file.py:function, file.py:Class.method or module:function")
    b.add_argument("--gen", metavar="EXPR",
                   help='inputs for size n, like "lambda n: (list(range(n)), 7)"')
    b.add_argument("--budget", type=float, default=5.0, metavar="SECONDS",
                   help="time to spend measuring (default 5)")
    b.add_argument("--max-n", type=int, metavar="N", help="largest input size to try")
    b.add_argument("--json", action="store_true")
    b.set_defaults(func=cmd_bench)

    h = sub.add_parser("report", help="write an HTML report of everything codebroom finds")
    h.add_argument("path", nargs="?", default=".", type=Path)
    h.add_argument("-o", "--output", default="codebroom-report.html", metavar="FILE")
    h.add_argument("--exclude", action="append", default=[], metavar="GLOB")
    h.set_defaults(func=cmd_report)

    r = sub.add_parser("run", help="measure how much installed code a script uses")
    r.add_argument("script")
    r.add_argument("args", nargs=argparse.REMAINDER)
    r.set_defaults(func=cmd_run)
    m = sub.add_parser("slim", help="experimental: copy only reachable dependency code")
    m.add_argument("script")
    m.add_argument("output")
    m.set_defaults(func=cmd_slim)
    args = p.parse_args(argv)
    return args.func(args)
