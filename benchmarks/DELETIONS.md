# Dead code that maintainers deleted

*Written by `benchmarks/deletions.py`; rerun it to reproduce.*

The maintainers of flask, requests, click, httpx, rich deleted these 93 functions, classes, methods, variables, constants, imports and arguments in commits that say they were unused. Each tool ran on the code as it was just before each deletion. The question is how many of the deleted items each tool reported.

Unlike `RESULTS.md`, nobody chose these examples with codebroom's rules in mind. codebroom was changed after this benchmark to fix false alarms it found, not to find more of these items, and the version before those fixes has a row of its own. How the items were picked is under [Method](#method).

| Tool | Found | Imports | Functions and methods | Classes | Variables | Constants | Arguments | Private | Public | Seconds per run |
|---|---|---|---|---|---|---|---|---|---|---|
| codebroom 0.2.0 | **55 / 93** (59%) | 36 / 44 | 13 / 15 | 2 / 4 | 0 / 20 | 3 / 6 | 1 / 4 | 49 / 61 | 6 / 32 | 1.4 |
| codebroom before the fixes 0.2.0 at e76436e | **55 / 93** (59%) | 36 / 44 | 13 / 15 | 2 / 4 | 0 / 20 | 3 / 6 | 1 / 4 | 49 / 61 | 6 / 32 | 1.5 |
| vulture 2.16 | **40 / 93** (43%) | 4 / 44 | 12 / 15 | 1 / 4 | 17 / 20 | 6 / 6 | 0 / 4 | 15 / 61 | 25 / 32 | 1.1 |
| deadcode 2.7.0 | **52 / 93** (56%) | 15 / 44 | 12 / 15 | 2 / 4 | 17 / 20 | 6 / 6 | 0 / 4 | 27 / 61 | 25 / 32 | 1.5 |
| skylos 5.13.0 | **59 / 93** (63%) | 36 / 44 | 8 / 15 | 1 / 4 | 8 / 20 | 6 / 6 | 0 / 4 | 47 / 61 | 12 / 32 | 85.0 |
| skylos --no-grep-verify 5.13.0 | **59 / 93** (63%) | 36 / 44 | 8 / 15 | 1 / 4 | 8 / 20 | 6 / 6 | 0 / 4 | 47 / 61 | 12 / 32 | 24.8 |
| chokkin 0.7.14 | **22 / 93** (24%) | 0 / 44 | 2 / 15 | 1 / 4 | 16 / 20 | 3 / 6 | 0 / 4 | 5 / 61 | 17 / 32 | 0.4 |

*Public* means a name a library's users could import: no leading underscore anywhere in its path, and for imports, only those in an `__init__.py`. Tools that know a project is a library stay quiet about these on purpose, because deleting public code can break other people's programs.

`vulture --min-confidence 60` reported exactly what the tool without the option reported, so it has no row of its own.

## Method

1. Commits whose message matches `unused|dead.?code|no longer used|not used|never used|unreferenced` (any case), not merges or reverts, in the full history of flask at `49943b5a9`, requests at `76dfda3db`, click at `656c391b6`, httpx at `e347fb5e9`, rich at `7d1483398`.
2. For each changed `.py` file in the library itself (not tests), the syntax trees before and after the commit are compared. An item counts as deleted if it was there before and gone after. If a function went, its arguments and local variables went with it and aren't counted again. Files deleted whole are left out: only codebroom reports unused modules, so they would only add to its score.
3. An item is dropped from the labels if anything still used it just before the commit. That means the commit rewrote a line that used it, or the name is still used somewhere the commit didn't touch. A use counts only if it is in other code the same commit deleted, or in a test the commit deleted. Locals and arguments are checked by reading the function. This also drops some genuinely dead items whose name happens to be used elsewhere, the hardest case for every tool here.
4. That left **93 items from 41 commits**. 18 of them were used only by other code the same commit deleted (*chain* in the list below). The labels are in `deletions/labels.json`, with every dropped item and the reason.
5. Each tool ran on a fresh copy of the whole repository at the commit's parent, with the options used in `RESULTS.md`. An item is found if the tool reported its name on one of its lines: the `def` line or a decorator, the import statement, the assignment, or the argument. *Seconds per run* is the median time of one run, with other runs going on at the same time, so read it as rough. Skylos checks what it finds by searching the code, and by default stops after 120 seconds and leaves out whatever it hasn't checked; here it got an hour (`SKYLOS_GREP_BUDGET=3600`), so its results don't depend on how busy the machine was. It ran without ripgrep, which Skylos says makes that search much faster.

Dropped as not clearly unused before the commit: 26 (read), 25 (its use), 9 (still used), 7 (defined again by the same commit), 3 (renamed), 1 (self or cls: no tool reports those). Commits skipped: 11 (code before the commit isn't Python 3).

Each tool also reported many things nobody deleted. Those aren't necessarily wrong, because maintainers don't delete all their dead code at once, so a sample of them was judged by hand (below).

## False alarms, from a sample

Finding deleted code is half the job; the other half is not crying wolf. From the newest labelled commit in each repository, up to 10 of each tool's other reports were drawn at random (seed 2026). They went into one shuffled list without tool names, and codebroom's maintainer judged each by reading the code and searching the whole repository for the name, without knowing which tool had made it. `deletions/verdicts.json` has every verdict with its reason.

The draw for skylos was redone with seed 2030, from runs that had time to finish checking; its first ten came from runs that ran out of time. Its new reports were shuffled among two reports nobody had judged yet from each other tool, and judged the same way.

| Tool | Dead code | Used (a false alarm) | Public API nothing here uses | Can't tell |
|---|---|---|---|---|
| codebroom | 2 / 10 | 0 / 10 | 8 / 10 | 0 / 10 |
| codebroom before the fixes | 1 / 10 | 1 / 10 | 8 / 10 | 0 / 10 |
| vulture | 0 / 10 | 10 / 10 | 0 / 10 | 0 / 10 |
| deadcode | 0 / 10 | 7 / 10 | 3 / 10 | 0 / 10 |
| skylos | 5 / 10 | 1 / 10 | 4 / 10 | 0 / 10 |
| skylos --no-grep-verify | 3 / 10 | 5 / 10 | 2 / 10 | 0 / 10 |
| chokkin | 4 / 10 | 1 / 10 | 5 / 10 | 0 / 10 |
| *codebroom before the fixes: every dead-code claim* | 11 / 40 | 19 / 40 | 10 / 40 | 0 / 40 |
| *codebroom: every dead-code claim* | 11 / 20 | 2 / 20 | 7 / 20 | 0 / 20 |
| *the claims codebroom's fixes took away* | 0 / 20 | 17 / 20 | 3 / 20 | 0 / 20 |

codebroom lists public names that nothing in the project uses on their own, as *public, unused inside this project*, and never counts them as dead code: 9 of its first 10 came from that list. So its other reports, its dead-code claims, were judged on their own. A first sample of 10 of them, drawn after seeing the table above, found 3 dead, 5 used and 2 public API. codebroom was then changed to stop the kinds of false alarm that sample found (see *Where codebroom went wrong*), which took away half its claims at these commits and added none. Every claim of both versions was then judged: the ones the fixes took away and the ones that remained went into one list, with two fresh reports from each other tool, so it didn't show which claims the current codebroom still makes. Its row of 10 reports is a new draw, made like the others. These five commits are the ones that sample came from, so the current codebroom's figures here may be kinder than on other code.

*Public API* reports are right that nothing in the repository uses the name, but these are libraries: deleting a public name breaks their users. With samples this small, read the table as a rough guide; the false-alarm rates in `RESULTS.md` come from a corpus where every item is labelled.

## Where codebroom went wrong

*Written by hand from the results above (`deletions/notes.md`).*

### Its false alarms, before the fixes

In the first sample of its dead-code claims, 5 of 10 were code that something used:

- `find_module` in the copy of six that requests used to bundle, and `recv` and `_reuse` in
  its copy of urllib3. Nothing in the project calls them, but Python's import system calls
  `find_module` on import finders, Python 2's socket file objects call `recv`, and PyPy's
  call `_reuse`.
- `import encodings.idna` in requests, imported for its side effect, as the comment above
  it explains.
- `movies` in a Rich example. Nothing reads the variable, but the example logs with
  `log_locals=True` to show it. `zed`, codebroom's one false alarm in the first draw, was the
  same case in the demo at the end of `rich/traceback.py`, with `show_locals=True`.

Two more were public names that nothing in the project uses: `set_default_verify_paths`,
part of an interface that copies `ssl.SSLContext`, and `quote_plus`, which `requests.compat`
re-exports for its users.

### What changed

codebroom now leaves these alone:

- methods of a class that copies a standard interface without inheriting from it: a socket,
  an SSL context, or an import finder or loader. Python and its standard library call those
  methods by name.
- an import with a comment saying why it's there.
- local variables in a file that shows them, with `show_locals=True`, `log_locals=True` or
  the like.

It also reads, as words, code it didn't read before: `# type:` comments, type stubs,
Cython, notebooks and Python files it can't parse.

It doesn't search the repository for each name before reporting it, as Skylos does.
codebroom already counts a name as used wherever code, strings or config files mention it.
A search also finds the name in tests, comments, docs and other functions of the same name.
On Python's standard library it would keep 524 of the 649 functions codebroom reports as
unused, 432 of them functions only tests call, which codebroom already marks *only tests
use it*. Of the six false alarms above, it would have kept four, three of them by chance:
tests call `recv` on real sockets, `encodings` is an English word in the docs and comments,
and the READMEs show the code that sets `movies`. Only `_reuse` is named for a reason, in
its class's docstring, which says it's needed.

### What the fixes did

At these five commits, the fixes took away 20 of codebroom's 40 dead-code claims and added
none. Every claim of both versions was judged blind, in one list. Of the 20 taken away, 17
were code that something used and 3 were public API; none was dead code. codebroom still
finds the same 55 deleted items. On Python's standard library and 30 other projects
(urllib3, pip, cryptography, pydantic, Textual and others), the same fixes took away 45
reports, each checked by hand, and added none.

### What is still wrong

Of the 20 claims left, 11 are dead code, 2 are code that something uses, and 7 are public
API:

- `info()` on HTTPX's cookie-compatible response: `http.cookiejar` calls it. That is one
  more standard interface, the response a cookie jar reads.
- `from requests.packages import webbrowser` inside `pytest.raises(ImportError)`: the import
  is the test.
- Six imports in `requests/compat.py` (three names, in its Python 2 and Python 3 branches)
  that it imports for its users. codebroom reports them as unused imports, where it should
  list them with the public names nothing uses. The seventh is an argument of a public
  function in the copy of idna, which the function ignores.

They were found while the fixes were being measured. They stay unfixed until codebroom can
be measured on other code, since fixing them now would only make these figures look better.

codebroom's two rows in the first table were run later than the other tools. The same code
took 1.7 seconds a run on average this time and 2.7 the first time, so compare those two
rows' times with each other rather than with the other tools.

### What it missed

Of the 38 deleted items codebroom doesn't report:

- **26 are public names in a library**, which codebroom doesn't call dead on purpose:
  - 18 module-level variables in `requests/compat.py`
  - 4 public class attributes in Click and Rich
  - 4 public functions and classes in HTTPX, used only by other code the same commit
    deleted
- **1 is a gap:** `GetCommandLineW`, a private module-level variable in Click. codebroom
  checks module constants (`UPPER_CASE` names) but not other module-level variables, and
  every other tool found it.
- **11 are private imports and arguments.** No other tool found them either, except one
  that deadcode found. Six were used only by other code that the same commit deleted, and
  codebroom saw that code as live, mostly because it was public.

### What would fix more

- Treat a cookie jar's request and response as a standard interface too, keep an import
  inside `pytest.raises(...)`, and list the unused imports of a re-export module like
  `requests/compat.py` with the public names.
- Check module-level variables and class attributes, not only constants. Public ones would
  go in the *public, unused inside this project* list.

A later codebroom that makes these changes will be measured on code these fixes weren't
made from, and its results will be reported next to these.

## Every deleted item

| Repository | Commit | Where | What | codebroom | codebroom before the fixes | vulture | deadcode | skylos | skylos --no-grep-verify | chokkin |
|---|---|---|---|---|---|---|---|---|---|---|
| flask | [41aaaf7fa](https://github.com/pallets/flask/commit/41aaaf7fa07f28ef15fd1d343142e96440889a8b) 2022-03-25 | `src/flask/config.py:10` | function `_json_loads` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | · |
| flask | [cd14adbc1](https://github.com/pallets/flask/commit/cd14adbc1e834b0accc3b593a77d60d3cadddc8b) 2019-05-31 | `flask/helpers.py:26` | import `Range` | ✓ | ✓ | · | · | ✓ | ✓ | · |
| flask | [ac78da0bb](https://github.com/pallets/flask/commit/ac78da0bb02fc5c07c896a77d3fc2b32e7924407) 2019-04-26 | `flask/blueprints.py:13` | import `url_join` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | · |
| flask | [12c45f06a](https://github.com/pallets/flask/commit/12c45f06a5e0c2303977ce91abc3614b4b00556f) 2017-06-04 | `flask/cli.py:25` | import `PY2` | ✓ | ✓ | · | · | ✓ | ✓ | · |
| flask | [160999e88](https://github.com/pallets/flask/commit/160999e88241137c73aaa49e352dcbf2829fad5a) 2017-05-10 | `flask/json.py:16` | import `has_request_context` | ✓ | ✓ | · | · | ✓ | ✓ | · |
| flask | [09fec941f](https://github.com/pallets/flask/commit/09fec941f4a1a69d6e1ad793a6a9c0e3df17d8d1) 2016-09-18 | `flask/helpers.py:42` | import `PY2` | ✓ | ✓ | · | ✓ | ✓ | ✓ | · |
| flask | [a6c6cc18f](https://github.com/pallets/flask/commit/a6c6cc18f5eab148cb15a65fe6543fb5f1272765) 2014-12-25 | `flask/app.py:68` | function `get_http_code` (public) | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| flask | [7b080355f](https://github.com/pallets/flask/commit/7b080355f561333e4eea01f656f0e4b32dcc688c) 2015-03-05 | `flask/wrappers.py:16` | import `current_app` | ✓ | ✓ | · | · | ✓ | ✓ | · |
| flask | [801918603](https://github.com/pallets/flask/commit/801918603cb075f96ff6c08a6fc6fb165f1eecda) 2010-07-29 | `flask/helpers.py:36` | import `is_resource_modified` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | · |
| flask | [a993a314f](https://github.com/pallets/flask/commit/a993a314fe7be148747cf804167d45f2ea8bf18e) 2010-07-25 | `flask/templating.py:11` | import `FileSystemLoader` | ✓ | ✓ | · | · | ✓ | ✓ | · |
| requests | [19ba9f109](https://github.com/psf/requests/commit/19ba9f10979a6621d7329c8b60f57055ae37b132) 2017-04-25 | `requests/adapters.py:22` | import `to_native_string` | ✓ | ✓ | · | ✓ | ✓ | ✓ | · |
| requests | [19ba9f109](https://github.com/psf/requests/commit/19ba9f10979a6621d7329c8b60f57055ae37b132) 2017-04-25 | `requests/auth.py:23` | import `codes` | ✓ | ✓ | · | · | ✓ | ✓ | · |
| requests | [19ba9f109](https://github.com/psf/requests/commit/19ba9f10979a6621d7329c8b60f57055ae37b132) 2017-04-25 | `requests/models.py:19` | import `BytesIO` | ✓ | ✓ | · | · | ✓ | ✓ | · |
| requests | [19ba9f109](https://github.com/psf/requests/commit/19ba9f10979a6621d7329c8b60f57055ae37b132) 2017-04-25 | `requests/models.py:39` | import `StringIO` | ✓ | ✓ | · | · | ✓ | ✓ | · |
| requests | [19ba9f109](https://github.com/psf/requests/commit/19ba9f10979a6621d7329c8b60f57055ae37b132) 2017-04-25 | `requests/utils.py:30` | import `RequestsCookieJar` | ✓ | ✓ | · | · | ✓ | ✓ | · |
| requests | [19ba9f109](https://github.com/psf/requests/commit/19ba9f10979a6621d7329c8b60f57055ae37b132) 2017-04-25 | `requests/utils.py:31` | import `TimedCache` | ✓ | ✓ | · | ✓ | ✓ | ✓ | · |
| requests | [649aeaa48](https://github.com/psf/requests/commit/649aeaa489d66807a30b9e7ea508589f036ba883) 2015-09-13 | `requests/hooks.py:15` | import `defaultdict` | ✓ | ✓ | · | ✓ | ✓ | ✓ | · |
| requests | [f37fe551b](https://github.com/psf/requests/commit/f37fe551bbbf6ac8d07c35c64888b4ab289c967d) 2015-01-18 | `requests/compat.py:25` | variable `is_py30` (public) | · | · | ✓ | ✓ | · | · | ✓ |
| requests | [f37fe551b](https://github.com/psf/requests/commit/f37fe551bbbf6ac8d07c35c64888b4ab289c967d) 2015-01-18 | `requests/compat.py:28` | variable `is_py31` (public) | · | · | ✓ | ✓ | · | · | ✓ |
| requests | [f37fe551b](https://github.com/psf/requests/commit/f37fe551bbbf6ac8d07c35c64888b4ab289c967d) 2015-01-18 | `requests/compat.py:31` | variable `is_py32` (public) | · | · | ✓ | ✓ | · | · | ✓ |
| requests | [f37fe551b](https://github.com/psf/requests/commit/f37fe551bbbf6ac8d07c35c64888b4ab289c967d) 2015-01-18 | `requests/compat.py:34` | variable `is_py33` (public) | · | · | ✓ | ✓ | · | · | ✓ |
| requests | [f37fe551b](https://github.com/psf/requests/commit/f37fe551bbbf6ac8d07c35c64888b4ab289c967d) 2015-01-18 | `requests/compat.py:37` | variable `is_py34` (public) | · | · | ✓ | ✓ | · | · | ✓ |
| requests | [f37fe551b](https://github.com/psf/requests/commit/f37fe551bbbf6ac8d07c35c64888b4ab289c967d) 2015-01-18 | `requests/compat.py:40` | variable `is_py27` (public) | · | · | ✓ | ✓ | · | · | ✓ |
| requests | [f37fe551b](https://github.com/psf/requests/commit/f37fe551bbbf6ac8d07c35c64888b4ab289c967d) 2015-01-18 | `requests/compat.py:43` | variable `is_py26` (public) | · | · | ✓ | ✓ | · | · | ✓ |
| requests | [f37fe551b](https://github.com/psf/requests/commit/f37fe551bbbf6ac8d07c35c64888b4ab289c967d) 2015-01-18 | `requests/compat.py:46` | variable `is_py25` (public) | · | · | ✓ | ✓ | · | · | ✓ |
| requests | [f37fe551b](https://github.com/psf/requests/commit/f37fe551bbbf6ac8d07c35c64888b4ab289c967d) 2015-01-18 | `requests/compat.py:49` | variable `is_py24` (public) | · | · | ✓ | ✓ | · | · | ✓ |
| requests | [f37fe551b](https://github.com/psf/requests/commit/f37fe551bbbf6ac8d07c35c64888b4ab289c967d) 2015-01-18 | `requests/compat.py:60` | variable `is_pypy` (public, chain) | · | · | · | · | · | · | · |
| requests | [f37fe551b](https://github.com/psf/requests/commit/f37fe551bbbf6ac8d07c35c64888b4ab289c967d) 2015-01-18 | `requests/compat.py:61` | variable `is_jython` (public, chain) | · | · | · | · | · | · | · |
| requests | [f37fe551b](https://github.com/psf/requests/commit/f37fe551bbbf6ac8d07c35c64888b4ab289c967d) 2015-01-18 | `requests/compat.py:62` | variable `is_ironpython` (public, chain) | · | · | · | · | · | · | · |
| requests | [f37fe551b](https://github.com/psf/requests/commit/f37fe551bbbf6ac8d07c35c64888b4ab289c967d) 2015-01-18 | `requests/compat.py:65` | variable `is_cpython` (public) | · | · | ✓ | ✓ | ✓ | ✓ | ✓ |
| requests | [f37fe551b](https://github.com/psf/requests/commit/f37fe551bbbf6ac8d07c35c64888b4ab289c967d) 2015-01-18 | `requests/compat.py:68` | variable `is_windows` (public) | · | · | ✓ | ✓ | ✓ | ✓ | ✓ |
| requests | [f37fe551b](https://github.com/psf/requests/commit/f37fe551bbbf6ac8d07c35c64888b4ab289c967d) 2015-01-18 | `requests/compat.py:71` | variable `is_linux` (public) | · | · | ✓ | ✓ | ✓ | ✓ | ✓ |
| requests | [f37fe551b](https://github.com/psf/requests/commit/f37fe551bbbf6ac8d07c35c64888b4ab289c967d) 2015-01-18 | `requests/compat.py:72` | variable `is_osx` (public) | · | · | ✓ | ✓ | ✓ | ✓ | ✓ |
| requests | [f37fe551b](https://github.com/psf/requests/commit/f37fe551bbbf6ac8d07c35c64888b4ab289c967d) 2015-01-18 | `requests/compat.py:73` | variable `is_hpux` (public) | · | · | ✓ | ✓ | ✓ | ✓ | ✓ |
| requests | [f37fe551b](https://github.com/psf/requests/commit/f37fe551bbbf6ac8d07c35c64888b4ab289c967d) 2015-01-18 | `requests/compat.py:74` | variable `is_solaris` (public) | · | · | ✓ | ✓ | ✓ | ✓ | ✓ |
| requests | [cd5eb6296](https://github.com/psf/requests/commit/cd5eb629616012fcfa2835a633e04cdc47c33ec9) 2014-09-26 | `requests/adapters.py:18` | import `urldefrag` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | · |
| requests | [7815953cb](https://github.com/psf/requests/commit/7815953cb41450992e487aa300080064999c4e99) 2014-05-23 | `requests/structures.py:11` | import `os` (chain) | · | · | · | · | · | · | · |
| requests | [7815953cb](https://github.com/psf/requests/commit/7815953cb41450992e487aa300080064999c4e99) 2014-05-23 | `requests/structures.py:13` | import `islice` (chain) | · | · | · | · | · | · | · |
| requests | [7815953cb](https://github.com/psf/requests/commit/7815953cb41450992e487aa300080064999c4e99) 2014-05-23 | `requests/structures.py:16` | class `IteratorProxy` (public) | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| requests | [c26a6c310](https://github.com/psf/requests/commit/c26a6c310cf8489bb55be5b4b9899d06a2bddda9) 2013-11-26 | `requests/sessions.py:15` | import `urlunparse` | ✓ | ✓ | · | · | ✓ | ✓ | · |
| requests | [4f64938ff](https://github.com/psf/requests/commit/4f64938ff02438bf6b1e379371f5182d48397c32) 2013-07-22 | `requests/models.py:28` | import `urlparse` | ✓ | ✓ | · | · | ✓ | ✓ | · |
| click | [94f17e276](https://github.com/pallets/click/commit/94f17e276fbdd7348b88b05170923ecacb7b32bf) 2026-08-31 | `src/click/_winconsole.py:48` | variable `GetCommandLineW` | · | · | ✓ | ✓ | ✓ | ✓ | ✓ |
| click | [94f17e276](https://github.com/pallets/click/commit/94f17e276fbdd7348b88b05170923ecacb7b32bf) 2026-08-31 | `src/click/_winconsole.py:65` | constant `STDIN_FILENO` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| click | [94f17e276](https://github.com/pallets/click/commit/94f17e276fbdd7348b88b05170923ecacb7b32bf) 2026-08-31 | `src/click/_winconsole.py:66` | constant `STDOUT_FILENO` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| click | [94f17e276](https://github.com/pallets/click/commit/94f17e276fbdd7348b88b05170923ecacb7b32bf) 2026-08-31 | `src/click/_winconsole.py:67` | constant `STDERR_FILENO` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| click | [8a661423f](https://github.com/pallets/click/commit/8a661423fec41df239bb0bc50b9f188ea32d3c92) 2019-12-11 | `click/testing.py:281` | argument `CliRunner.invoke(mix_stderr)` | · | · | · | · | · | · | · |
| click | [1e7331f34](https://github.com/pallets/click/commit/1e7331f3463a75962171067681021ccefeacfb73) 2019-05-23 | `click/_termui_impl.py:19` | import `PY2` | ✓ | ✓ | · | ✓ | ✓ | ✓ | · |
| click | [73a3eba57](https://github.com/pallets/click/commit/73a3eba573d19265820b3184137fecde1e3afc77) 2014-06-08 | `click/exceptions.py:1` | import `sys` | ✓ | ✓ | · | · | ✓ | ✓ | · |
| click | [bf3930d59](https://github.com/pallets/click/commit/bf3930d594af4101fd25304f64b934f2533dd023) 2014-05-02 | `click/helpers.py:177` | function `_isatty` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | · |
| click | [052ee213c](https://github.com/pallets/click/commit/052ee213ca182a0780903d37fcde9f6ab8a6f1ad) 2014-05-02 | `click/parser.py:23` | constant `Option.ACTIONS` (public) | · | · | ✓ | ✓ | ✓ | ✓ | · |
| click | [052ee213c](https://github.com/pallets/click/commit/052ee213ca182a0780903d37fcde9f6ab8a6f1ad) 2014-05-02 | `click/parser.py:24` | constant `Option.STORE_ACTIONS` (public) | · | · | ✓ | ✓ | ✓ | ✓ | · |
| click | [052ee213c](https://github.com/pallets/click/commit/052ee213ca182a0780903d37fcde9f6ab8a6f1ad) 2014-05-02 | `click/parser.py:27` | constant `Option.CONST_ACTIONS` (public) | · | · | ✓ | ✓ | ✓ | ✓ | · |
| click | [141a6921e](https://github.com/pallets/click/commit/141a6921eb44bbd4836b2e8e5ee007dc6fada0c8) 2014-05-01 | `click/_optparse.py:296` | function `OptionContainer._share_option_mappings` (chain) | ✓ | ✓ | · | · | · | · | · |
| click | [141a6921e](https://github.com/pallets/click/commit/141a6921eb44bbd4836b2e8e5ee007dc6fada0c8) 2014-05-01 | `click/_optparse.py:367` | class `OptionGroup` (chain) | ✓ | ✓ | · | ✓ | · | · | · |
| click | [141a6921e](https://github.com/pallets/click/commit/141a6921eb44bbd4836b2e8e5ee007dc6fada0c8) 2014-05-01 | `click/_optparse.py:430` | function `OptionParser._get_all_options` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | · |
| click | [141a6921e](https://github.com/pallets/click/commit/141a6921eb44bbd4836b2e8e5ee007dc6fada0c8) 2014-05-01 | `click/_optparse.py:436` | function `OptionParser.add_option_group` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | · |
| click | [141a6921e](https://github.com/pallets/click/commit/141a6921eb44bbd4836b2e8e5ee007dc6fada0c8) 2014-05-01 | `click/_optparse.py:451` | function `OptionParser.get_option_group` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | · |
| httpx | [2e60e145d](https://github.com/encode/httpx/commit/2e60e145d772371b3148b63939b829141e2cbe7f) 2020-07-26 | `httpx/_transports/urllib3.py:6` | import `Proxy` (chain) | · | · | · | · | · | · | · |
| httpx | [2e60e145d](https://github.com/encode/httpx/commit/2e60e145d772371b3148b63939b829141e2cbe7f) 2020-07-26 | `httpx/_transports/urllib3.py:22` | argument `URLLib3Transport.__init__(proxy)` | · | · | · | · | · | · | · |
| httpx | [89a8100b6](https://github.com/encode/httpx/commit/89a8100b6c1f2cf97f16bd7d3594211be88fbc93) 2020-05-30 | `httpx/_models.py:58` | import `AsyncDispatcher` | · | · | · | · | · | · | · |
| httpx | [fe86c0c4b](https://github.com/encode/httpx/commit/fe86c0c4b4c642f5638806a92229c634235521cd) 2019-12-31 | `httpx/config.py:87` | function `SSLConfig.with_overrides` (public) | ✓ | ✓ | ✓ | ✓ | · | · | · |
| httpx | [869714fbf](https://github.com/encode/httpx/commit/869714fbf5f2a1bfda8d6f906930f49032507d7a) 2019-12-11 | `httpx/concurrency/base.py:65` | function `BaseEvent.is_set` (public, chain) | · | · | · | · | · | · | · |
| httpx | [869714fbf](https://github.com/encode/httpx/commit/869714fbf5f2a1bfda8d6f906930f49032507d7a) 2019-12-11 | `httpx/concurrency/trio.py:173` | function `Event.is_set` (public, chain) | ✓ | ✓ | · | · | · | · | · |
| httpx | [5fccc04da](https://github.com/encode/httpx/commit/5fccc04da4b9490d2d1ff99600f374aa8800176b) 2019-11-29 | `httpx/concurrency/asyncio.py:14` | import `BaseQueue` (chain) | · | · | · | ✓ | · | · | · |
| httpx | [5fccc04da](https://github.com/encode/httpx/commit/5fccc04da4b9490d2d1ff99600f374aa8800176b) 2019-11-29 | `httpx/concurrency/asyncio.py:328` | function `AsyncioBackend.create_queue` (public, chain) | ✓ | ✓ | ✓ | ✓ | · | · | · |
| httpx | [5fccc04da](https://github.com/encode/httpx/commit/5fccc04da4b9490d2d1ff99600f374aa8800176b) 2019-11-29 | `httpx/concurrency/base.py:73` | class `BaseQueue` (public, chain) | · | · | · | · | · | · | · |
| httpx | [5fccc04da](https://github.com/encode/httpx/commit/5fccc04da4b9490d2d1ff99600f374aa8800176b) 2019-11-29 | `httpx/concurrency/base.py:172` | function `ConcurrencyBackend.create_queue` (public, chain) | ✓ | ✓ | ✓ | ✓ | · | · | · |
| httpx | [5fccc04da](https://github.com/encode/httpx/commit/5fccc04da4b9490d2d1ff99600f374aa8800176b) 2019-11-29 | `httpx/concurrency/trio.py:2` | import `math` (chain) | · | · | · | · | · | · | · |
| httpx | [5fccc04da](https://github.com/encode/httpx/commit/5fccc04da4b9490d2d1ff99600f374aa8800176b) 2019-11-29 | `httpx/concurrency/trio.py:15` | import `BaseQueue` (chain) | · | · | · | · | · | · | · |
| httpx | [5fccc04da](https://github.com/encode/httpx/commit/5fccc04da4b9490d2d1ff99600f374aa8800176b) 2019-11-29 | `httpx/concurrency/trio.py:233` | function `TrioBackend.create_queue` (public, chain) | · | · | ✓ | ✓ | · | · | · |
| httpx | [5fccc04da](https://github.com/encode/httpx/commit/5fccc04da4b9490d2d1ff99600f374aa8800176b) 2019-11-29 | `httpx/concurrency/trio.py:245` | class `Queue` (public, chain) | · | · | · | · | · | · | · |
| httpx | [7408c443f](https://github.com/encode/httpx/commit/7408c443f5985ce0b15b71fc27f36e1f1f88ac16) 2019-08-20 | `httpx/interfaces.py:1` | import `enum` | ✓ | ✓ | · | ✓ | ✓ | ✓ | · |
| rich | [38f9aacdf](https://github.com/Textualize/rich/commit/38f9aacdf47c945a75a5e41a4a0ee37365e04457) 2026-04-09 | `rich/console.py:2623` | function `_svg_hash` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | · |
| rich | [7dc5f95f6](https://github.com/Textualize/rich/commit/7dc5f95f684cc42a70516b91c4c22863919c75e0) 2022-10-28 | `rich/progress.py:7` | import `Sized` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | · |
| rich | [640c8902a](https://github.com/Textualize/rich/commit/640c8902abfd791ec82c104e903ca6c7351e8336) 2022-08-02 | `rich/markdown.py:22` | variable `MarkdownElement.hidden` (public) | · | · | ✓ | ✓ | ✓ | ✓ | · |
| rich | [2e7730273](https://github.com/Textualize/rich/commit/2e77302738c217fd9abf3284ca3f049536fdc367) 2022-03-21 | `rich/progress.py:302` | argument `wrap_file(update_period)` | ✓ | ✓ | · | · | · | · | · |
| rich | [2e7730273](https://github.com/Textualize/rich/commit/2e77302738c217fd9abf3284ca3f049536fdc367) 2022-03-21 | `rich/progress.py:374` | argument `open(update_period)` | · | · | · | · | · | · | · |
| rich | [465777c42](https://github.com/Textualize/rich/commit/465777c429ce89f86f9180ed0b853fffe9eebb20) 2022-03-14 | `rich/_win32_console.py:316` | function `WriteConsole` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| rich | [3008780fc](https://github.com/Textualize/rich/commit/3008780fc663a4eb689fab19a3b2823e126950ee) 2021-12-18 | `rich/progress.py:4` | import `contextmanager` | ✓ | ✓ | · | · | ✓ | ✓ | · |
| rich | [5a93a6e08](https://github.com/Textualize/rich/commit/5a93a6e08702ae0de2968a5cb704e8701f5df2d5) 2022-03-12 | `rich/_windows.py:17` | import `wintypes` | · | · | · | · | · | · | · |
| rich | [37f366fb9](https://github.com/Textualize/rich/commit/37f366fb92f6fb92cfbeb58747ce8afee68e3f6e) 2022-03-11 | `rich/_win32_console.py:7` | import `IO` | ✓ | ✓ | · | · | ✓ | ✓ | · |
| rich | [37f366fb9](https://github.com/Textualize/rich/commit/37f366fb92f6fb92cfbeb58747ce8afee68e3f6e) 2022-03-11 | `rich/highlighter.py:2` | import `string` | ✓ | ✓ | · | ✓ | ✓ | ✓ | · |
| rich | [17ba9574a](https://github.com/Textualize/rich/commit/17ba9574a4c34f936b36150182ee4a8a2c0e1bc5) 2021-12-11 | `rich/syntax.py:6` | import `cast` | ✓ | ✓ | · | · | ✓ | ✓ | · |
| rich | [72c384233](https://github.com/Textualize/rich/commit/72c384233cd7a66e1cc71fd0025f08a8df8df482) 2021-09-03 | `rich/__main__.py:4` | import `Any` | ✓ | ✓ | · | · | ✓ | ✓ | · |
| rich | [72c384233](https://github.com/Textualize/rich/commit/72c384233cd7a66e1cc71fd0025f08a8df8df482) 2021-09-03 | `rich/__main__.py:11` | import `ConsoleRenderable` | ✓ | ✓ | · | ✓ | ✓ | ✓ | · |
| rich | [72c384233](https://github.com/Textualize/rich/commit/72c384233cd7a66e1cc71fd0025f08a8df8df482) 2021-09-03 | `rich/color.py:560` | import `box` | ✓ | ✓ | · | · | ✓ | ✓ | · |
| rich | [72c384233](https://github.com/Textualize/rich/commit/72c384233cd7a66e1cc71fd0025f08a8df8df482) 2021-09-03 | `rich/columns.py:179` | import `Panel` | ✓ | ✓ | · | · | ✓ | ✓ | · |
| rich | [72c384233](https://github.com/Textualize/rich/commit/72c384233cd7a66e1cc71fd0025f08a8df8df482) 2021-09-03 | `rich/containers.py:8` | import `cast` | ✓ | ✓ | · | · | ✓ | ✓ | · |
| rich | [72c384233](https://github.com/Textualize/rich/commit/72c384233cd7a66e1cc71fd0025f08a8df8df482) 2021-09-03 | `rich/progress.py:1` | import `sys` | ✓ | ✓ | · | · | ✓ | ✓ | · |
| rich | [72c384233](https://github.com/Textualize/rich/commit/72c384233cd7a66e1cc71fd0025f08a8df8df482) 2021-09-03 | `rich/protocol.py:3` | import `RichRenderable` | ✓ | ✓ | · | ✓ | ✓ | ✓ | · |
| rich | [72c384233](https://github.com/Textualize/rich/commit/72c384233cd7a66e1cc71fd0025f08a8df8df482) 2021-09-03 | `rich/screen.py:3` | import `Measurement` | ✓ | ✓ | · | ✓ | ✓ | ✓ | · |
| rich | [b0b596caa](https://github.com/Textualize/rich/commit/b0b596caa7e45e48ef8c4f734bd943dbaeee9bb7) 2020-10-07 | `rich/traceback.py:12` | import `Comment` | ✓ | ✓ | · | · | ✓ | ✓ | · |
| rich | [b0b596caa](https://github.com/Textualize/rich/commit/b0b596caa7e45e48ef8c4f734bd943dbaeee9bb7) 2020-10-07 | `rich/traceback.py:13` | import `Generic` | ✓ | ✓ | · | · | ✓ | ✓ | · |
