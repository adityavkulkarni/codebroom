# codebroom

Find and sweep out code your Python project doesn't need.

New here? Start with [What codebroom does](WHAT_IT_DOES.md).

```
codebroom scan               # what can go? changes nothing
codebroom clean              # preview the safe fixes as a diff
codebroom clean --apply      # write them
codebroom clean --aggressive --apply --test "pytest -q"
                             # also remove unused functions and classes,
                             # and undo everything if the tests fail
```

Early version. The name was free on PyPI on 23 Dec 2026, but isn't reserved.

## Set up (Windows PowerShell, Python 3.11+)

```powershell
python -m venv .venv
.venv\Scripts\pip install -e . pytest
.venv\Scripts\codebroom scan examples\messy
.venv\Scripts\codebroom clean examples\messy --aggressive
.venv\Scripts\pytest
```

## What `scan` finds

| Check | Fixed by |
|---|---|
| Unused imports | `clean` |
| Unreachable code | `clean` |
| Unused functions and classes, including chains of dead code | `clean --aggressive` |
| Commented-out code | review |
| Duplicate functions | review |
| Files never imported | review |
| Declared dependencies never imported | review |
| Public names a library doesn't use itself | review, not counted in the score |

`scan` reads code without running it. Use `--all` for every finding and
`--json` for scripts. The dependency check reads `pyproject.toml` and
`requirements.txt`, and only covers packages installed next to codebroom.

## Safety

- `clean` only previews unless you add `--apply`.
- It won't write outside a git repository, or over uncommitted changes in the
  files it would edit, unless you add `--force`.
- `--aggressive --apply` requires `--test`.
- With `--test`, tests run before and after. If they fail after, every file is
  put back.
- A name counts as used if it appears anywhere: code, strings, config files or
  templates. Decorated functions and methods of subclasses are left alone.

## Installed packages

```
codebroom run app.py         # how much installed code really ran (3.12+)
codebroom slim app.py out    # experimental: copy only reachable package code
```

Examples are in `examples/packages`; both need pandas installed. First results
on Linux, with the pandas example:

- `run`: 582 of 11,584 installed Python functions ran (5.0%).
- `slim`: 99.2 MB down to 73.4 MB, with the same output for all 20 option sets
  tried. Code that builds names while running can still break it.

## Tested on

Flask, requests and HTTPie. After an `--aggressive` clean, Flask's own test
suite still passed. This has not been run on Windows yet.

## Next

- Framework rules (Django, FastAPI, Celery)
- Config file for things to ignore
- Unused variables, arguments and constants
- GitHub Action and pre-commit hook
- Side-by-side accuracy test against Vulture, deadcode, Skylos and chokkin
