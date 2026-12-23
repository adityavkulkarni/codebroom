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
- `codebroom report`: one self-contained HTML page with every finding, the
  complexity table, and a call graph: pick a function to see what calls it and
  what it calls, with unused functions and dead chains marked.
- New checks: unused local variables, unused arguments, unused module
  constants (including dead chains through them).
- Dead-code checks now also cover methods of classes whose ancestors are all
  in the project, nested functions, private constants (`_LIMIT`), helpers in
  test files that no test calls, unused `*args` / `**kwargs`, and method
  arguments when no other class defines the method.
- Code after a `while True:` loop with no `break` is reported as unreachable.
- Framework rules: UPPERCASE settings in modules loaded with Flask's
  `from_object` / `from_pyfile` or Celery's `config_from_object` are kept;
  Alembic migrations, `gunicorn.conf.py` hooks and Celery's autodiscovered
  `tasks.py` aren't reported; names in `Procfile`, `Dockerfile`, `Makefile`,
  `.flaskenv` and `.env` count as uses; attrs' `@define` classes are checked
  like dataclasses.
- Configuration in `[tool.codebroom]` or `.codebroom.toml`: `exclude`,
  `ignore-names`, `disable`, `library`, `fail-on`, `max-complexity`, `baseline`.
- `# codebroom: ignore` comments.
- `--format json|sarif|github`, `--fail-on never|safe|any`, `--baseline` /
  `--update-baseline`, and `--only FILE...` for pre-commit. In JSON, each finding
  that can be removed has a `fix`: the lines to replace and their new text.
- A VS Code extension in `editors/vscode`: dead code shown faded, slow code
  marked, quick fixes, Big-O above each function, and the HTML report a click away.
- GitHub Action (`action.yml`), pre-commit hooks (`.pre-commit-hooks.yaml`) and
  a CI workflow for Linux, macOS and Windows on Python 3.11 to 3.14.
- An accuracy benchmark against other dead-code tools in `benchmarks/`: a labelled
  corpus (`RESULTS.md`), and code that the maintainers of Flask, requests, Click,
  HTTPX and Rich deleted as unused (`DELETIONS.md`), with a blind sample of each
  tool's other reports, and every dead-code claim codebroom makes there, judged
  by hand.

### Changed
- `clean` tidies the blank lines a removal leaves behind.
- `clean --aggressive` also removes unused constants.
- Fewer false positives: names in `__all__`, methods of classes a library
  re-exports from a private module, protocol methods (`read`, `keys`...),
  Django, pytest, IPython and asv conventions, modules loaded by name at run
  time, and `raise` followed by `yield` (a deliberate generator).
- Fewer false positives of the kinds the benchmark on deleted code found:
  methods of a class that copies a socket, an SSL context or an import finder or
  loader; imports with a comment saying why they're there; variables in a file
  that shows its locals (`show_locals=True`, `log_locals=True`); and names in
  `# type:` comments, type stubs, Cython, notebooks and Python files that don't
  parse. On that benchmark this took away 17 false alarms and no dead code.
- Files in `examples/`, `docs/`, `scripts/` and similar folders are no longer
  treated as a library's public API.
- `self.reset()` inside a class that defines `reset` counts only for that
  class, so an unused `reset` elsewhere is found.
- Decorators that only wrap (`@dataclass`, `@lru_cache`, `@cache`,
  `@cached_property`, `@contextmanager`...) no longer hide dead code.
  Decorators that register a function (routes, fixtures, tasks) still do.
- Names mentioned only in docstrings no longer count as used. Doctests still do.
- Names the code finds by prefix at run time (`getattr(self, f"cmd_{verb}")`,
  `"visit_" + kind`) are kept.
- A project module imported for its side effects (`from . import signals`) is
  never removed automatically, and isn't reported at all inside a function.
- In a library, code its public API uses is never reported, a method is public
  when a public subclass inherits it or it overrides a public method, and a
  package folder scanned on its own counts as a library.
- Faster: the whole standard library scans in 47 s instead of 63 s.
- Tested on Windows.

### Fixed
- When a dead method was found before its class, the method's references
  could be subtracted twice, making a live helper look dead.

## 0.1.0

First version: `scan`, `clean`, `run` and `slim`.
