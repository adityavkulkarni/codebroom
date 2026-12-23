import subprocess
import sys

from codebroom import clean
from codebroom.cli import main
from codebroom.scan import Project


def kinds(src, **more):
    files = {"pkg/__init__.py": "", "pkg/a.py": src, **more}
    return {(f.kind, f.message.split(";")[0]) for f in Project(files).scan() if f.file == "pkg/a.py"
            and f.kind != "file never imported"}


def cleaned(src, **kw):
    return clean.plan({"a.py": src}, (), **kw)[0].get("a.py", src)


def test_unused_import_is_trimmed():
    assert cleaned("import os\nfrom x import b, c\nprint(b)\n") == "from x import b\nprint(b)\n"


def test_import_kept_when_used_in_string_annotation_try_or_noqa():
    for src in ("from x import T\ndef f(a: 'T'): return a\nf(1)\n",
                "try:\n    import fast\nexcept ImportError:\n    pass\n",
                "import x  # noqa\n", "from __future__ import annotations\n"):
        assert cleaned(src) == src


def test_reexported_import_is_kept():
    assert not kinds("from x import thing\n", **{"pkg/b.py": "from .a import thing\nthing()\n"})


def test_unreachable_code_removed_but_generators_kept():
    assert cleaned("def f():\n    return 1\n    g()\nf()\n") == "def f():\n    return 1\nf()\n"
    gen = "def f():\n    return\n    yield\nf()\n"
    assert cleaned(gen) == gen


def test_dead_chain_is_found():
    src = "def _a():\n    _b()\ndef _b():\n    pass\ndef c():\n    pass\nc()\n"
    assert kinds(src) == {("unused function", "_a"), ("unused function", "_b")}


def test_dynamic_and_decorated_functions_are_kept():
    src = "def go():\n    pass\ngetattr(x, 'go')()\n@app.route('/')\ndef home():\n    pass\n"
    assert not kinds(src)


def test_empty_block_gets_pass():
    assert cleaned("def f():\n    import os\nf()\n") == "def f():\n    pass\nf()\n"


def test_windows_line_endings_survive():
    assert cleaned("import os\r\nfrom x import b, c\r\nb()\r\n") == "from x import b\r\nb()\r\n"


def repo(tmp_path, src):
    (tmp_path / "a.py").write_bytes(src.encode())
    for cmd in (["init", "-q"], ["add", "."],
                ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"]):
        subprocess.run(["git", *cmd], cwd=tmp_path, check=True)
    return tmp_path / "a.py"


def test_failed_tests_undo_everything(tmp_path):
    src = "import os\nprint(1)\n"
    f = repo(tmp_path, src)
    check = f'"{sys.executable}" -c "assert \'os\' in open(\'a.py\').read()"'
    assert main(["clean", str(tmp_path), "--apply", "--test", check]) == 1
    assert f.read_text() == src


def test_apply_and_preview(tmp_path):
    f = repo(tmp_path, "import os\nprint(1)\n")
    main(["clean", str(tmp_path)])
    assert "import os" in f.read_text()
    assert main(["clean", str(tmp_path), "--apply"]) == 0
    assert f.read_text() == "print(1)\n"


def test_shim_imports_are_not_auto_removed():
    files = {"compat.py": "from x import a\nfrom y import b\n", "m.py": "from compat import a\na()\n"}
    assert not clean.plan(files)[0]


def test_library_public_names_are_reported_separately():
    files = {"pkg/a.py": "def hello():\n    pass\ndef _bye():\n    pass\n"}
    found = {f.message: f for f in Project(files, library=True).scan()}
    assert found["hello"].kind.startswith("public") and not found["hello"].edit
    assert found["_bye"].kind == "unused function"
