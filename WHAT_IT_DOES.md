# What codebroom does

codebroom finds code your Python project doesn't need and removes it safely.
If removing something breaks your tests, it puts everything back.

## The problem

Projects collect leftovers: imports nobody uses, functions nothing calls,
commented-out blocks, the same helper written twice. They make a project harder
to read, but deleting them by hand is slow and risky.

codebroom does it in two steps: **scan** shows what can go, and **clean**
removes it.

## Example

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

## What it looks for

| Finding | Meaning | Who removes it |
|---|---|---|
| Unused import | Imported, never used in that file | `clean` |
| Unreachable code | Sits after a `return`, `raise`, `break` or `continue` | `clean` |
| Unused function or class | Nothing in the project mentions its name | `clean --aggressive` |
| Commented-out code | Two or more comment lines that are really code | You |
| Duplicate function | Same arguments and body as another function | You |
| File never imported | A module in a package that nothing refers to | You |
| Unused dependency | Listed in your requirements, never imported | You |
| Public name | Unused inside a library, but its users may need it | You |

A few unused imports and unreachable blocks are also left for you, when removing
them could change how the program behaves.

## How it works

1. **Read.** It parses every Python file into a syntax tree. `scan` never
   imports or runs your code.
2. **Collect mentions.** It records every name used in code, strings, config
   files and templates.
3. **Compare.** A function whose name appears nowhere else is reported. Its own
   mentions are then ignored, and the check repeats to find dead chains.
4. **Clean.** Edits are made in memory first. It re-scans after each pass,
   because removing a function can leave an import unused. An edit that would
   leave a file with invalid syntax is dropped.
5. **Prove it.** With `--test`, your test command runs before and after. If it
   fails afterwards, every file is restored.

## How it avoids breaking things

- `clean` shows a preview unless you add `--apply`.
- It refuses to write outside a git repository, or over uncommitted changes in
  the files it would edit, unless you add `--force`.
- Removing functions and classes for real requires `--test`.
- When unsure, it keeps the code. It doesn't report most decorated functions
  (such as web routes), or methods of classes that inherit from another class.

The undo is only as good as your tests. If they don't cover something,
codebroom can't tell that it broke.

## Commands

| Command | Use it to |
|---|---|
| `codebroom scan` | See what can go |
| `codebroom scan --all` | List every finding |
| `codebroom scan --json` | Feed results to another tool |
| `codebroom clean` | Preview the safe fixes |
| `codebroom clean --apply` | Write the safe fixes |
| `codebroom clean --aggressive --apply --test "pytest -q"` | Also remove unused functions and classes, with undo |
| `codebroom run app.py` | See how much installed package code a script really runs |
| `codebroom slim app.py out` | Experimental: copy only the package code a script can reach |

Add a folder after `scan` or `clean` to check somewhere other than the current
one, for example `codebroom scan path/to/project`.

## Results so far

- **Flask:** removed one unused helper and some unreachable code. All 494 of
  Flask's tests still passed.
- **requests:** nothing it considered safe to remove.
- **HTTPie:** one unused import found.

These are well-kept projects, so small numbers are expected.

## What it can't do yet

- **Python is dynamic.** Code that builds names while running can fool any tool
  like this. Review the findings and use `--test`.
- Name matching is cautious: an unused `save()` is missed if anything else in
  the project mentions `save`.
- It has no special rules for Django, FastAPI or Celery.
- It doesn't check unused variables, arguments or constants.
- It can leave extra blank lines. Run your formatter afterwards.
- It needs Python 3.11+ (3.12+ for `run`) and hasn't been run on Windows yet.

Setup steps are in [README.md](README.md).
