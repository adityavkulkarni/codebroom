import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

from . import clean as cleaning
from .scan import PUBLIC, Project, check_dependencies, is_library, load, load_text


def cmd_scan(args):
    sources, skipped = load(args.path)
    if not sources:
        sys.exit(f"No Python files found in {args.path}")
    project = Project(sources, load_text(args.path), is_library(args.path))
    found = project.scan()
    unused_deps, unknown = check_dependencies(args.path, project)
    total = sum(map(len, project.lines.values()))
    dead = {(f.file, i) for f in found if f.kind != PUBLIC
            for i in range(f.line, f.end + 1)}
    share = len(dead) / total if total else 0
    if args.json:
        print(json.dumps({"lines": total, "flagged_lines": len(dead),
                          "unused_dependencies": unused_deps,
                          "findings": [{"kind": f.kind, "file": f.file, "line": f.line,
                                        "end": f.end, "message": f.message, "safe": f.safe}
                                       for f in found]}, indent=2))
        return 0
    print(f"\n  {share:.1%} of this project can probably be swept away")
    print(f"  {len(dead):,} of {total:,} lines, in {len(sources):,} files\n")
    groups = defaultdict(list)
    for f in found:
        groups[f.kind].append(f)
    for kind, items in sorted(groups.items(), key=lambda g: -sum(f.lines for f in g[1])):
        safe = sum(f.safe for f in items)
        print(f"{kind} ({len(items)}" + (f", {safe} safe to auto-fix)" if safe else ", review)"))
        for f in sorted(items, key=lambda f: -f.lines)[:None if args.all else 5]:
            print(f"    {f.file}:{f.line}  {f.message}")
        if not args.all and len(items) > 5:
            print(f"    ... and {len(items) - 5} more (use --all)")
    if groups[PUBLIC]:
        print("  (not counted above: other people's code may use these)")
    if unused_deps:
        print(f"declared but never imported: {', '.join(unused_deps)}")
    if unknown:
        print(f"not installed here, so not checked: {', '.join(unknown)}")
    if skipped:
        print(f"skipped, could not be read: {', '.join(skipped)}")
    if any(f.safe for f in found):
        print("\nNext: `codebroom clean` previews the safe fixes.")
    return 0


def cmd_clean(args):
    if args.aggressive and args.apply and not args.test:
        sys.exit("--aggressive --apply also needs --test, so a bad removal can be undone.")
    sources, _ = load(args.path)
    new, fixed = cleaning.plan(sources, load_text(args.path), args.aggressive,
                              is_library(args.path))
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


def cmd_run(args):
    from . import measure
    return measure.main([args.script, *args.args])


def cmd_slim(args):
    from . import slim
    return slim.main(args.script, args.output)


def main(argv=None):
    p = argparse.ArgumentParser(prog="codebroom", description="Find and remove code you don't need.")
    sub = p.add_subparsers(required=True)
    s = sub.add_parser("scan", help="report code you may not need")
    s.add_argument("path", nargs="?", default=".", type=Path)
    s.add_argument("--all", action="store_true", help="list every finding")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_scan)
    c = sub.add_parser("clean", help="preview or apply fixes")
    c.add_argument("path", nargs="?", default=".", type=Path)
    c.add_argument("--apply", action="store_true", help="write the changes")
    c.add_argument("--aggressive", action="store_true", help="also remove unused functions and classes")
    c.add_argument("--test", metavar="CMD", help="undo everything if this command fails")
    c.add_argument("--force", action="store_true", help="skip the git safety check")
    c.set_defaults(func=cmd_clean)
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
