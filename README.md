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
- A name counts as used if it appears anywhere: code, strings, config files or
  templates. Docstrings don't count, unless they hold doctests. `self.save()`
  inside a class with its own `save` counts for that class only.
- Left alone: functions with decorators that register them (routes, fixtures,
  tasks), methods that a class from another package could call, protocol
  methods (`read`, `keys`, `__len__`...), `Protocol` interfaces and abstract
  methods, names in `__all__`, names the code finds by prefix
  (`getattr(self, f"cmd_{verb}")`), and names frameworks find by convention
  (Django, pytest, IPython, asv). Decorators that only wrap, like `@dataclass`
  and `@lru_cache`, don't hide dead code.
- A project module imported for its side effects, like Django's
  `from . import signals`, is never removed automatically.

## Installed packages

```
codebroom run app.py         # how much installed code really ran (3.12+)
codebroom slim app.py out    # experimental: copy only reachable package code
```

## Tested on

Flask, requests, HTTPie, Rich, Click, HTTPX and the standard library (593 files,
14,311 functions analysed for complexity with no errors). See
[benchmarks/RESULTS.md](benchmarks/RESULTS.md) for a side-by-side accuracy test
against Vulture, deadcode and Skylos.

## Licence

MIT
