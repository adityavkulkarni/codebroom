# codebroom

Find and safely sweep out code your Python project doesn't need, and find code
that's slower than it has to be.

New here? Start with [What codebroom does](WHAT_IT_DOES.md).

```
codebroom scan                 # what can go? changes nothing
codebroom clean                # preview the safe fixes as a diff
codebroom clean --apply        # write them
codebroom clean --aggressive --apply --test "pytest -q"
                               # also remove unused functions, classes and constants,
                               # and undo everything if the tests fail
codebroom complexity           # Big-O time and space of every function, with reasons
codebroom bench algos.py:fib   # time a function on growing inputs and fit its Big-O
codebroom report               # all of it as one HTML page, with a call graph
```

No dependencies. Python 3.11+ on Windows, macOS and Linux. Nothing is imported or
run, except by `bench`, `run` and `clean --test`.

## Install

Until 0.2.0 is on PyPI, install it from GitHub:

```
pip install git+https://github.com/adityavkulkarni/codebroom
```

From a checkout (Windows PowerShell shown; use `.venv/bin/` elsewhere):

```powershell
python -m venv .venv
.venv\Scripts\pip install -e . pytest
.venv\Scripts\codebroom scan examples\messy
.venv\Scripts\codebroom complexity examples\slow
.venv\Scripts\pytest
```

## What `scan` finds

| Check | Fixed by |
|---|---|
| Unused imports | `clean` |
| Unreachable code, after `return`, `raise`, `break`, `continue` or a `while True:` with no `break` | `clean` |
| Unused local variables | `clean` when the value has no side effects, otherwise review |
| Unused functions, methods, classes and constants, including nested functions, test helpers no test calls, and chains of dead code | `clean --aggressive` |
| Unused arguments, including `**kwargs`, and method arguments when no other class has the method | review |
| Commented-out code | review |
| Duplicate functions | review |
| Files never imported | review |
| Declared dependencies never imported | review |
| Slow code with a simple faster version (`x in list` in a loop, `list.pop(0)`, `sorted(x)[0]`, `sum(lists, [])`, exponential recursion...) | review |
| Public names a library doesn't use itself | review, not counted in the score |

## Time and space complexity

`codebroom complexity` reads every function and estimates its Big-O time and
space, then explains the estimate line by line:

```
  time        space   cc  function         where
  O(2^n)      O(n)     2  fib              algos.py:57
                          line 60: calls itself twice, each on a slightly smaller input
  O(n^2)      O(n)     3  has_duplicates   algos.py:17   (n = size of items)
                          line 19: loop over items > line 20: `x in seen` scans seen
  O(n log n)  O(n)     2  merge_sort       algos.py:82   (n = len(xs))
                          line 86: calls itself twice, each time on about half of the input

slow spots, with a faster way to write them
    algos.py:20  `x in seen` scans the list seen each time: O(n) per check inside a loop.
                 A set makes each check O(1).
    algos.py:60  `fib` calls itself twice with only a slightly smaller input, so the work
                 doubles with each step: O(2^n). Caching results (@functools.cache) makes it O(n).
```

It follows calls between your functions, solves recursion (divide and conquer,
memoization, backtracking), knows the cost of built-ins like `sorted`, `in`,
`list.insert` and `heapq`, and reports several input sizes separately (`O(n*m)`).
`cc` is cyclomatic complexity. Estimates marked `~` rest on an assumption; add
`--function NAME` or `--why` to see it.

Check an estimate by measuring:

```
codebroom bench examples/slow/algos.py:has_duplicates
```

`bench` runs the function on growing inputs (built from its type hints, or from
`--gen "lambda n: ..."`), fits the timings to O(1) ... O(2^n), and puts the
measured curve next to the estimate.

Keep a limit in CI: `codebroom complexity --max "O(n^2)" --check`.

## In CI and pre-commit

```yaml
# GitHub Actions
- uses: adityavkulkarni/codebroom@v0.2.0
  with:
    fail-on: safe              # never | safe | any
    max-complexity: "O(n^2)"   # optional
```

```yaml
# .pre-commit-config.yaml
- repo: https://github.com/adityavkulkarni/codebroom
  rev: v0.2.0
  hooks:
    - id: codebroom
```

- `--format github` prints annotations for pull requests; `--format sarif` feeds
  GitHub code scanning; `--format json` feeds anything else.
- `--fail-on safe|any` sets the exit code.
- On an existing codebase, `codebroom scan --update-baseline` records today's
  findings, and `--baseline .codebroom-baseline.json` then reports only new ones.

## In VS Code

The extension in [editors/vscode](editors/vscode) shows findings as you work: dead code fades
out, a quick fix removes it with the same edit `clean` makes, and each function shows its
Big-O above it. It isn't on the Marketplace yet. To install it from a checkout:

```
cd editors/vscode
npx @vscode/vsce package
code --install-extension codebroom-0.2.0.vsix
```

## Configuration

In `pyproject.toml` (or `.codebroom.toml`):

```toml
[tool.codebroom]
exclude = ["examples", "legacy/"]     # paths to leave out
ignore-names = ["handle_*"]           # names never reported
disable = ["commented-out code"]      # kinds of finding to turn off
library = true                        # others import this code
fail-on = "safe"
max-complexity = "O(n^2)"
baseline = ".codebroom-baseline.json"
```

Put `# codebroom: ignore` on a line, or on the line above, to keep it.

## Safety

- `clean` only previews unless you add `--apply`.
- It won't write outside a git repository, or over uncommitted changes in the
  files it would edit, unless you add `--force`.
- `--aggressive --apply` requires `--test`. Tests run before and after; if they
  fail after, every file is put back.
- A name counts as used if it appears anywhere: code, strings, `# type:`
  comments, config files, templates, type stubs, Cython, notebooks' code cells,
  and Python files it can't parse. Docstrings don't count, unless they hold
  doctests. `self.save()` inside a class with its own `save` counts for that
  class only.
- Left alone: functions with decorators that register them (routes, fixtures,
  tasks), methods that a class from another package could call, protocol
  methods (`read`, `keys`, `__len__`...), `Protocol` interfaces and abstract
  methods, names in `__all__`, names the code finds by prefix
  (`getattr(self, f"cmd_{verb}")`), and names frameworks find by convention
  (Django, pytest, IPython, asv). Decorators that only wrap, like `@dataclass`
  and `@lru_cache`, don't hide dead code.
- Also left alone, because something outside the project's code uses them:
  methods of a class that copies a socket, an SSL context or an import finder,
  which the standard library calls by name, or of a class that only a type
  stub or a config file names; an import with a comment saying why it's there;
  and local variables in a file that shows them, with Rich's `show_locals=True`
  or `log_locals=True`.
- A project module imported for its side effects, like Django's
  `from . import signals`, is never removed automatically.

## Installed packages

```
codebroom run app.py         # how much installed code really ran (3.12+)
codebroom slim app.py out    # experimental: copy only reachable package code
```

## How accurate it is

The maintainers of Flask, requests, Click, HTTPX and Rich deleted 93 functions, classes,
constants, variables, imports and arguments in commits that say they were unused. Each
tool ran on the code as it was just before each deletion
([benchmarks/DELETIONS.md](benchmarks/DELETIONS.md)):

| Tool | Found | Found in private code | Reports judged | Dead | Used by something |
|---|---|---|---|---|---|
| Skylos 5.13 | 59 (63%) | 47 of 61 (77%) | 10 | 5 | 1 |
| Skylos 5.13, `--no-grep-verify` | 59 (63%) | 47 (77%) | 10 | 3 | 5 |
| codebroom 0.2.0 | 55 (59%) | 49 (80%) | 20 (every claim) | 11 | 2 |
| codebroom, before the fixes below | 55 (59%) | 49 (80%) | 40 (every claim) | 11 | 19 |
| deadcode 2.7 | 52 (56%) | 27 (44%) | 10 | 0 | 7 |
| Vulture 2.16 | 40 (43%) | 15 (25%) | 10 | 0 | 10 |
| chokkin 0.7 | 22 (24%) | 5 (8%) | 10 | 4 | 1 |

Reports were judged at the newest of these commits in each repository, without knowing which
tool made them. Each other tool's 10 were picked at random from its other reports. codebroom
lists unused public names separately and doesn't call them dead, so every report it does call
dead was judged instead. The rest of each set were public API that nothing in the repository
uses.

What that means:

- **Skylos found the most deleted items**, and only 1 of its 10 sampled reports was a false
  alarm, because it searches the code for each name before reporting it. It is also the
  slowest: 85 seconds a run here without ripgrep, against about 2 for codebroom.
- **codebroom finds the most dead private code**, the kind that is safe to delete: 49 of 61,
  two more than Skylos. It misses public names in libraries on purpose, because other
  people's code may use them. It lists those separately, as *public, unused inside this
  project*, and doesn't count them as dead.
- **This benchmark showed codebroom was wrong too often, so it was fixed.** Before the fixes,
  19 of its 40 dead-code claims here were code that something used. 17 were of three kinds,
  which codebroom now leaves alone:
  - socket and import methods that Python calls by name, and what they use, in the copies
    of urllib3 and six that requests used to bundle
  - an import kept for its side effect, as the comment above it says
  - variables that examples and demos display with `show_locals=True` and the like

  The fixes took away those 17 false alarms and 3 public names, but no dead code, and
  codebroom still finds the same 55 deleted items. On Python's standard library and 30 other
  projects, they took away 45 reports, each checked by hand, and added none.
- **It is still wrong sometimes.** 2 of the 20 claims left are code that something uses, and
  7 are public names. The fixes were made from these same commits, so expect more false
  alarms on other code. Review findings before deleting, and use `clean --test` so the tests
  catch a bad removal.
- On the labelled corpus in [benchmarks/RESULTS.md](benchmarks/RESULTS.md), codebroom finds
  42 of 42 with no false alarms, but its rules were tuned there, so that score is optimistic.

It also runs cleanly on HTTPie and on Python 3.14's whole standard library, tests included:
60,736 functions in 2,232 files analysed for complexity, with no errors.

## Licence

MIT
