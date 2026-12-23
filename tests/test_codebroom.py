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


# -- new checks --------------------------------------------------------------

def found(files, **kw):
    return {(f.kind, f.name) for f in Project(files, **kw).scan()}


def test_unused_variable_found_and_pure_ones_removed():
    src = "def f():\n    x = 1\n    y = compute()\n    return 2\nf()\n"
    assert {("unused variable", "x"), ("unused variable", "y")} <= found({"a.py": src})
    assert cleaned(src) == "def f():\n    y = compute()\n    return 2\nf()\n"


def test_variables_read_later_or_dynamically_are_kept():
    for src in ("def f():\n    x = 1\n    def g():\n        return x\n    return g\nf()\n",
                "def f():\n    x = 1\n    return locals()\nf()\n",
                "def f():\n    _x = 1\nf()\n",
                "def f():\n    global X\n    X = 1\nf()\n"):
        assert not {k for k, _ in found({"a.py": src})} & {"unused variable"}, src


def test_unused_argument_but_not_callbacks_methods_or_stubs():
    src = ("def f(a, b):\n    return a\n"
           "def cb(event, ctx):\n    return 1\n"
           "def stub(x):\n    raise NotImplementedError\n"
           "class C:\n    def m(self, y):\n        return 1\n"
           "f(1, 2)\nregister(cb)\nstub(1)\nC().m(1)\n")
    assert {n for k, n in found({"a.py": src}) if k == "unused argument"} == {"b"}


def test_unused_constant_and_dead_chains_through_constants():
    src = "RATE = 0.07\nUSED = 1\ndef _tax(x):\n    return x * RATE\nprint(USED)\n"
    got = found({"a.py": src})
    assert ("unused function", "_tax") in got and ("unused constant", "RATE") in got
    assert ("unused constant", "USED") not in got
    assert "RATE" not in clean.plan({"a.py": src}, (), aggressive=True)[0]["a.py"]


def test_dunder_all_counts_as_use():
    files = {"pkg/__init__.py": "", "pkg/a.py": "__all__ = ['helper', 'LIMIT']\n"
             "LIMIT = 3\ndef helper():\n    pass\n"}
    assert not {n for _, n in found(files)} & {"helper", "LIMIT"}


def test_library_names_outside_all_or_in_examples_are_not_public():
    files = {"pkg/a.py": "__all__ = ['api']\ndef api():\n    pass\ndef inner():\n    pass\n",
             "examples/demo.py": "def show():\n    pass\n"}
    got = found(files, library=True)
    assert ("unused function", "inner") in got and ("unused function", "show") in got
    assert ("public, unused inside this project", "api") not in got  # it's in __all__


def test_suppression_comments():
    src = ("import os  # codebroom: ignore\n"
           "def _a():  # noqa\n    pass\n"
           "# codebroom: ignore\ndef _b():\n    pass\n"
           "@decorated\n# nothing here\ndef _c():\n    pass\n"
           "def _d():  # noqa: E501\n    pass\n")
    names = {n for _, n in found({"a.py": src})}
    assert "os" not in names and "_a" not in names and "_b" not in names
    assert "_d" in names


def test_config_ignore_disable_and_exclude(tmp_path):
    from codebroom.config import load
    (tmp_path / "pyproject.toml").write_text(
        '[tool.codebroom]\nignore-names = ["handle_*"]\ndisable = ["commented-out code"]\n'
        'exclude = ["legacy"]\n')
    (tmp_path / "legacy").mkdir()
    (tmp_path / "legacy" / "old.py").write_text("import os\n")
    (tmp_path / "a.py").write_text("def handle_x():\n    pass\n# x = 1\n# y = 2\n")
    config = load(tmp_path)
    from codebroom.scan import load as load_files
    sources, _ = load_files(tmp_path, config)
    assert list(sources) == ["a.py"]
    assert not Project(sources, config=config).scan()


def test_django_conventions_are_not_orphans():
    files = {"shop/__init__.py": "", "shop/admin.py": "from django.contrib import admin\n",
             "shop/models.py": "x = 1\n", "shop/migrations/__init__.py": "",
             "shop/migrations/0001_initial.py": "LIMIT = 3\n"}
    assert not {k for k, _ in found(files)} & {"file never imported", "unused constant"}


def test_blank_lines_left_by_removals_are_tidied():
    src = "import os\n\n\ndef f():\n    return 1\n\n\ndef _g():\n    pass\n\n\nf()\n"
    out = clean.plan({"a.py": src}, (), aggressive=True)[0]["a.py"]
    assert out == "def f():\n    return 1\n\n\nf()\n"


# -- output ------------------------------------------------------------------

def test_sarif_and_github_formats(tmp_path, capsys):
    import json
    (tmp_path / "a.py").write_text("import os\nprint(1)\n")
    assert main(["scan", str(tmp_path), "--format", "sarif"]) == 0
    sarif = json.loads(capsys.readouterr().out)
    result = sarif["runs"][0]["results"][0]
    assert result["ruleId"] == "unused-import" and sarif["version"] == "2.1.0"
    assert result["locations"][0]["physicalLocation"]["region"]["startLine"] == 1
    main(["scan", str(tmp_path), "--format", "github"])
    assert capsys.readouterr().out.startswith("::warning file=")


def test_fail_on_and_baseline(tmp_path, capsys):
    (tmp_path / "a.py").write_text("import os\nprint(1)\n")
    assert main(["scan", str(tmp_path), "--fail-on", "safe"]) == 1
    assert main(["scan", str(tmp_path), "--update-baseline"]) == 0
    assert (tmp_path / ".codebroom-baseline.json").is_file()
    assert main(["scan", str(tmp_path), "--fail-on", "any",
                 "--baseline", ".codebroom-baseline.json"]) == 0
    (tmp_path / "b.py").write_text("import json\nprint(2)\n")
    capsys.readouterr()
    assert main(["scan", str(tmp_path), "--fail-on", "any",
                 "--baseline", ".codebroom-baseline.json"]) == 1
    out = capsys.readouterr().out
    assert "b.py" in out and "a.py:1" not in out


def test_only_limits_the_report_to_some_files(tmp_path, capsys):
    (tmp_path / "a.py").write_text("import os\n")
    (tmp_path / "b.py").write_text("import json\n")
    main(["scan", str(tmp_path), "--json", "--only", str(tmp_path / "b.py")])
    import json
    files = {f["file"] for f in json.loads(capsys.readouterr().out)["findings"]}
    assert files == {"b.py"}


def test_html_report(tmp_path):
    (tmp_path / "a.py").write_text("import os\ndef f(xs):\n    return sorted(xs)[0]\nf([1])\n")
    out = tmp_path / "r.html"
    assert main(["report", str(tmp_path), "-o", str(out)]) == 0
    page = out.read_text("utf-8")
    assert "<table id=findings>" in page and "O(n log n)" in page and "min()" in page
