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
