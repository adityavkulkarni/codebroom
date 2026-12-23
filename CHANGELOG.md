# Changelog

## 0.2.0 (unreleased)

### Added
- `codebroom complexity`: estimates every function's Big-O time and space from
  its code, with the lines that explain each estimate. Follows calls between
  functions, solves recursion (master theorem, memoization, backtracking), and
  gives separate input sizes their own letters. Shows cyclomatic complexity.
  `--max "O(n^2)" --check` fails CI when a function is slower than a limit.
- Slow-code findings with a faster alternative: `x in list` inside a loop,
  `list.pop(0)` / `insert(0, x)`, `list.index` / `count` in a loop,
  `sorted(x)[0]`, `sum(lists, [])`, string `+=` in a loop, slicing a list down
  in a loop, and recursion that is exponential without a cache.
- `codebroom bench file.py:function`: runs a function on growing inputs in a
  separate process and fits the timings to a Big-O curve.
- `codebroom report`: one self-contained HTML page with every finding and the
  complexity table.
- New checks: unused local variables, unused arguments, unused module
  constants (including dead chains through them).
- Configuration in `[tool.codebroom]` or `.codebroom.toml`: `exclude`,
  `ignore-names`, `disable`, `library`, `fail-on`, `max-complexity`, `baseline`.
- `# codebroom: ignore` comments.
- `--format json|sarif|github`, `--fail-on never|safe|any`, `--baseline` /
  `--update-baseline`, and `--only FILE...` for pre-commit.
- GitHub Action (`action.yml`), pre-commit hooks (`.pre-commit-hooks.yaml`) and
  a CI workflow for Linux, macOS and Windows on Python 3.11 to 3.14.
- An accuracy benchmark against other dead-code tools in `benchmarks/`.

### Changed
- `clean` tidies the blank lines a removal leaves behind.
- `clean --aggressive` also removes unused constants.
- Fewer false positives: names in `__all__`, methods of classes a library
  re-exports from a private module, protocol methods (`read`, `keys`...),
  Django, pytest, IPython and asv conventions, modules loaded by name at run
  time, and `raise` followed by `yield` (a deliberate generator).
- Files in `examples/`, `docs/`, `scripts/` and similar folders are no longer
  treated as a library's public API.
- Tested on Windows.

## 0.1.0

First version: `scan`, `clean`, `run` and `slim`.
