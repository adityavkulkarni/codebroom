# What codebroom does

codebroom does two jobs for a Python project:

1. It finds code the project doesn't need and removes it safely. If removing
   something breaks your tests, it puts everything back.
2. It estimates how the time and memory of every function grow with the size of
   its input (its Big-O complexity), points at the lines that make it slow, and
   says what to write instead.

## The problem

Projects collect leftovers: imports nobody uses, functions nothing calls,
commented-out blocks, the same helper written twice. They also collect slow
spots that are easy to miss in review, like checking `x in some_list` inside a
loop. Both make a project harder to work on, and fixing them by hand is slow and
risky.

## Example: leftovers

`examples/messy/shop.py` starts like this:

```python
import os
import json
from datetime import date, timedelta


def total(items):
    return sum(price * qty for price, qty in items)
    print("done")


def old_total(items):
    return _apply_discount(total(items))


def _apply_discount(amount):
    return amount * 0.9
```

`codebroom scan examples/messy` reports:

```
  44.0% of this project can probably be swept away
  11 of 25 lines, in 1 files

unused function (2, review)
    shop.py:11  old_total
    shop.py:15  _apply_discount
unused import (3, 3 safe to auto-fix)
    shop.py:1  os
    shop.py:2  json
    shop.py:3  timedelta
commented-out code (1, review)
    shop.py:19  def tax(amount):
unreachable code (1, 1 safe to auto-fix)
    shop.py:8  after `return` on line 7
```

`_apply_discount` is called, but only by `old_total`, which nothing calls.
codebroom follows chains like this, so it reports both.

## Example: slow code

`examples/slow/algos.py` has textbook algorithms, some written slowly on purpose:

```python
def has_duplicates(items):
    seen = []
    for x in items:
        if x in seen:
            return True
        seen.append(x)
    return False
```

`codebroom complexity examples/slow` reports, among others:

```
  time        space   cc  function         where
  O(n^2)      O(n)     3  has_duplicates   algos.py:17   (n = size of items)
                          line 19: loop over items > line 20: `x in seen` scans seen
```

and, under "slow spots": `x in seen` scans the list each time; a set makes each
check O(1). With `seen = set()` the same function is O(n).

## What it looks for

| Finding | Meaning | Who removes it |
|---|---|---|
| Unused import | Imported, never used in that file | `clean` |
| Unreachable code | Sits after a `return`, `raise`, `break` or `continue`, or after a `while True:` loop with no `break` | `clean` |
| Unused variable | A local variable that is set but never read | `clean` if its value has no side effects, otherwise you |
| Unused function, class or constant | Nothing in the project uses it. This covers methods, functions nested in other functions, private constants like `_LIMIT`, and helpers in test files that no test calls | `clean --aggressive` |
| Unused argument | A parameter the function never reads. For a method, only when no other class has a method of that name, since the two may have to match | You |
| Commented-out code | Two or more comment lines that are really code | You |
| Duplicate function | Same arguments and body as another function | You |
| File never imported | A module in a package that nothing refers to | You |
| Unused dependency | Listed in your requirements, never imported | You |
| Slow code | A pattern with a simple, faster alternative | You |
| Public name | Unused inside a library, but its users may need it | You |

A few unused imports and unreachable blocks are also left for you, when removing
them could change how the program behaves.

## How it works

1. **Read.** It parses every Python file into a syntax tree. `scan`,
   `clean` and `complexity` never import or run your code.
2. **Collect mentions.** It records every name used in code, strings, `# type:`
   comments, config files and templates. Code it can't parse counts as words:
   type stubs, Cython, notebooks' code cells, and Python files it can't read
   (Python 2, say). Docstrings describe code rather than use it, so they don't
   count, unless they hold doctests.
3. **Compare.** A function whose name appears nowhere else is reported. Its own
   mentions are then ignored, and the check repeats to find dead chains.
   `self.reset()` inside a class that has its own `reset` method counts for
   that class only, so an unused `reset` in another class is still found.
4. **Clean.** Edits are made in memory first. It re-scans after each pass,
   because removing a function can leave an import unused. An edit that would
   leave a file with invalid syntax is dropped, and the blank lines a removal
   leaves behind are tidied.
5. **Prove it.** With `--test`, your test command runs before and after. If it
   fails afterwards, every file is restored.

## How the complexity estimate works

Each function gets a cost, built up from its code:

- A loop multiplies the cost of its body by how many times it runs. That's
  worked out from what it loops over: `for x in items` runs once per item,
  `range(i, n)` up to n times, `while lo <= hi` with `mid = (lo + hi) // 2` about
  log n times.
- Built-ins have known costs: `sorted` is O(n log n), `x in a_list` is O(n) but
  `x in a_set` is O(1), `list.insert(0, x)` is O(n), `heapq.heappush` is
  O(log n).
- A call to another function in your project adds that function's cost, with
  its sizes replaced by the caller's.
- A function that calls itself is solved like a textbook recurrence: once on
  `n - 1` is O(n) levels deep, twice on `n - 1` is O(2^n), twice on half the
  input is O(n log n) (the master theorem). With `@functools.cache`, or a
  "visited" set, each input is solved once.
- Each different input size gets its own letter, so a loop over `orders` inside
  a loop over `customers` is O(n*m), not O(n^2).

Space is estimated the same way: what the function builds (lists, sets, copies,
slices) plus how deep its recursion goes.

Every estimate lists the lines it came from. When it had to guess (a `while`
loop whose length it can't tell, a container it assumes is a list), it says so
and marks the estimate with `~`.

`codebroom bench file.py:function` checks an estimate by measuring. It runs the
function in a separate process on inputs of growing size, times each one, and
fits the times to O(1), O(log n), O(n), O(n log n), O(n^2), O(n^3) and O(2^n).

## How it avoids breaking things

- `clean` shows a preview unless you add `--apply`.
- It refuses to write outside a git repository, or over uncommitted changes in
  the files it would edit, unless you add `--force`.
- Removing functions, classes and constants for real requires `--test`.
- When unsure, it keeps the code. It doesn't report:
  - functions with a decorator that registers them, such as web routes, pytest
    fixtures and task-queue tasks. Decorators that only wrap a function, like
    `@dataclass` and `@lru_cache`, don't hide anything.
  - methods of classes that inherit from a class in another package, since
    that package may call them.
  - methods that are part of a protocol (`read`, `keys`, `__len__`), methods of
    `typing.Protocol` interfaces, and abstract methods.
  - methods of a class that copies a standard interface without inheriting it:
    a socket, an SSL context, or an import finder or loader. The standard
    library calls them by name (`recv`, `find_module`...), so nothing in the
    project has to.
  - methods of a class that only a type stub or a config file names: the code
    there makes the object and hands it on, so its methods are for others.
  - an import with a comment saying why it's there, like
    `import readline  # line editing for input()`. A comment that heads a group
    of imports (`# Third-party`) doesn't count.
  - local variables in a file that displays them, with `show_locals=True` or
    `log_locals=True` (Rich) or `capture_locals=True` (the `traceback` module).
  - names in `__all__`, and names your code finds by a prefix while running,
    like `getattr(self, f"cmd_{verb}")`.
  - files a framework finds by name (Django's `admin.py`, pytest's
    `conftest.py`).
- An import of one of your own modules may be there for its side effects
  (Django's `from . import signals`), so `clean` never removes one by itself.

The undo is only as good as your tests. If they don't cover something,
codebroom can't tell that it broke.

## Commands

| Command | Use it to |
|---|---|
| `codebroom scan` | See what can go |
| `codebroom scan --all` | List every finding |
| `codebroom scan --format json\|sarif\|github` | Feed results to another tool, code scanning or pull request annotations |
| `codebroom scan --update-baseline` | Accept today's findings; later scans with `--baseline` show only new ones |
| `codebroom clean` | Preview the safe fixes |
| `codebroom clean --apply` | Write the safe fixes |
| `codebroom clean --aggressive --apply --test "pytest -q"` | Also remove unused functions, classes and constants, with undo |
| `codebroom complexity` | Estimate the time and space of every function |
| `codebroom complexity --function NAME` | Explain one function's estimate |
| `codebroom complexity --max "O(n^2)" --check` | Fail if a function is slower than a limit |
| `codebroom bench file.py:function` | Measure a function's growth by running it |
| `codebroom report` | Write everything to one HTML page, with a call graph that marks dead code |
| `codebroom run app.py` | See how much installed package code a script really runs |
| `codebroom slim app.py out` | Experimental: copy only the package code a script can reach |

Add a folder after `scan`, `clean`, `complexity` or `report` to check somewhere
other than the current one, for example `codebroom scan path/to/project`.

## Results so far

- **Flask:** one unused private helper, `_path_is_ancestor`, and some
  unreachable code. An earlier `--aggressive` clean kept all 494 of Flask's
  tests passing.
- **requests, HTTPie, Rich, Click, HTTPX:** a handful of unused imports,
  arguments and constants each, and a few slow spots such as `x in list` inside
  a loop.
- **Python's standard library:** all of Python 3.14's, tests included: 60,736
  functions in 2,232 files analysed for complexity in about 75 seconds, with no
  errors, and the same result whatever Python's hash seed. A full `scan` of it
  takes 47 seconds. It found real leftovers, for example
  `tkinter`'s `BaseWidget._do` (marked "XXX Obsolete" and never called), and
  `_ascii_split` in `email.header`, which never reads its `splitchars`
  parameter because it uses `self._splitchars` instead.
- **Against code real maintainers deleted:** of 93 functions, classes,
  constants, variables, imports and arguments that the maintainers of those
  five projects removed as unused, codebroom reports 55 (59%), and 49 of the
  61 private ones (80%), more than any other tool tested. Its dead-code claims
  were less reliable: at first, 19 of its 40 claims there were code that
  something used, mostly socket and import methods that Python calls by name.
  After fixes for those, it makes 20 claims there: 11 are dead code, 2 are
  used by something, and 7 are public names. The fixes were made from these
  same commits, so expect more false alarms on other code. Skylos, which
  searches the code for each name before reporting it, found 59 of the 93 and
  was wrong once in a sample of 10 of its reports. See
  `benchmarks/DELETIONS.md`.

These are well-kept projects, so small numbers are expected.

## What it can't do yet

- **Python is dynamic.** Code that builds names while running can fool any tool
  like this. Review the findings and use `--test`.
- Name matching is cautious: an unused `save()` is missed if code elsewhere
  calls `.save()` on some other object, because codebroom can't tell which
  class that object belongs to.
- Complexity estimates can't see inside other packages (their calls count as
  O(1)), can't tell how long most `while True` loops run, and assume a
  container is a list unless the code shows otherwise. They describe the worst
  case of the code as written; amortised costs (like a "visited" set shared
  across calls) are only partly handled.
- It can't tell that a numeric loop like Newton's method converges quickly.

Setup steps are in [README.md](README.md).
