## Where codebroom went wrong

*Written by hand from the results above (`deletions/notes.md`).*

### Its false alarms

In the second draw, 5 of codebroom's 10 dead-code claims were code that something used:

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

### What it missed

Of the 38 deleted items codebroom didn't report:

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

### What would fix them

- Check each report against the rest of the code before making it, as Skylos does. Skylos
  searches the repository for every name it is about to report, and in its sample above that
  search took its false alarms from 5 in 10 (`--no-grep-verify`) to 1 in 10, without losing
  any deleted item. That costs time: about a minute a run here, without ripgrep.
- Treat methods as used when their class copies a standard interface, such as a socket, a
  file or an import finder, since the standard library calls those methods by name.
- Keep an import that has a comment explaining it.
- Treat `log_locals=True` and `show_locals=True` like a call to `locals()`, which already
  counts every local variable as used.
- Check module-level variables and class attributes, not only constants. Public ones
  would go in the *public, unused inside this project* list.

A later codebroom may make these changes. If it does, it will report its new results next
to these, not in place of them, because they were made after seeing this data.
