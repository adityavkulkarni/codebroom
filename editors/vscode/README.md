# codebroom for VS Code

Shows what [codebroom](https://github.com/adityavkulkarni/codebroom) finds in your Python
code, as you work:

- **Dead code fades out**: unused imports, functions, classes, constants, variables and
  arguments, and code that can never run. codebroom reads the whole workspace, so a function
  used only from another file isn't flagged.
- **Quick fixes** remove what `codebroom clean` would remove, with the same edit. Use
  *Apply the safe fixes in this file* to do them all at once.
- **Big-O above each function**: its estimated time and space. Click it to see why: the loops
  and calls it rests on, and any assumption behind it.
- **The HTML report** is one click away, on the status bar, with a call graph that shows
  what calls what.

## Setup

Install codebroom in the project's environment:

```
pip install codebroom
```

The extension runs `codebroom` from the PATH, or `python -m codebroom` with the interpreter
the Python extension has selected. To use something else, set `codebroom.command`, for
example `["uv", "run", "codebroom"]`.

## Settings

| Setting | Default | What it does |
|---|---|---|
| `codebroom.command` | `[]` | How to start codebroom |
| `codebroom.scanOnSave` | `true` | Check again when a Python file is saved, added or deleted |
| `codebroom.severity` | `hint` | `hint` only fades dead code; `information` or `warning` also list it under Problems |
| `codebroom.complexityLenses` | `nonConstant` | Big-O above functions: `nonConstant`, `all` or `off` |
| `codebroom.showPublic` | `false` | In a library, also show public names nothing in the project uses |

A quick fix is only offered while the file is saved and unchanged since codebroom read it,
so it can't remove the wrong lines.
