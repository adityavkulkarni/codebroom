import json
import re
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


def test_unused_argument_but_not_callbacks_shared_methods_or_stubs():
    src = ("def f(a, b, **extra):\n    return a\n"
           "def cb(event, ctx):\n    return 1\n"
           "def stub(x):\n    raise NotImplementedError\n"
           "def row(a, b):\n    print(a)\n"
           "class C:\n    def m(self, y):\n        print(1)\n    def shared(self, z):\n"
           "        print(2)\n"
           "class D:\n    def shared(self, z):\n        print(z)\n"
           "class E(Base):\n    def own(self, w):\n        print(3)\n"
           "f(1, 2)\nregister(cb)\nstub(1)\nrow(*pair)\nC().m(1)\nC().shared(1)\nD().shared(1)\n"
           "E().own(1)\n")
    # m is C's alone, so nothing else decides its signature; `shared` may be duck typing,
    # E.own may implement something Base calls, and row(*pair) gets whatever pair holds
    got = {n for k, n in found({"a.py": src}) if k == "unused argument"}
    assert got == {"b", "extra", "y"}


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


def test_html_report_call_graph_marks_dead_code_and_chains(tmp_path):
    (tmp_path / "a.py").write_text("def old():\n    return helper()\n\n\n"
                                   "def helper():\n    return 1\n\n\n"
                                   "def live():\n    return 2\n\n\nprint(live())\n")
    out = tmp_path / "r.html"
    assert main(["report", str(tmp_path), "-o", str(out)]) == 0
    page = out.read_text("utf-8")
    graph = json.loads(re.search(r"<script type=\"application/json\" id=cg-data>(.*?)</script>",
                                 page, re.S)[1])
    names = [n[0] for n in graph["nodes"]]
    assert {n[0]: graph["status"][n[4]] for n in graph["nodes"]} == {
        "old": "unused", "helper": "dead chain", "live": ""}
    assert [(names[a], names[b], guessed) for a, b, guessed in graph["calls"]] == [
        ("old", "helper", 0)]


def test_json_fix_is_the_edit_clean_makes(tmp_path, capsys):
    src = ("import os\nimport sys\n\n\ndef old():\n    return 1\n\n\n"
           "def live():\n    return 2\n\n\nprint(sys.argv, live())\n")
    (tmp_path / "a.py").write_text(src)
    assert main(["scan", str(tmp_path), "--json"]) == 0
    found = {f["name"]: f for f in json.loads(capsys.readouterr().out)["findings"]}
    lines = src.splitlines(keepends=True)

    def apply(fix):
        return "".join(lines[:fix["line"] - 1]) + fix["text"] + "".join(lines[fix["end"]:])

    assert found["os"]["safe"] and apply(found["os"]["fix"]) == clean.plan({"a.py": src})[0]["a.py"]
    assert not found["old"]["safe"]  # offered one at a time, never by `clean` without --aggressive
    assert apply(found["old"]["fix"]) == src.replace("def old():\n    return 1\n\n\n", "")
    assert "fix" not in found.get("live", {})


def test_report_data_cannot_close_its_script_element():
    from codebroom.report import _json
    assert "</" not in _json({"name": "</script><script>alert(1)</script>"})


# -- accuracy: cases from the benchmark corpus and real projects -------------------------

def kinds_of(files, path, **kw):
    return {(f.kind, f.message) for f in Project(files, **kw).scan() if f.file == path}


def test_own_module_imported_for_side_effects_is_never_auto_removed():
    files = {"app/__init__.py": "", "app/signals.py": "print('connected')\n",
             "app/apps.py": "class Config:\n    def ready(self):\n        from . import signals\n",
             "app/b.py": "from . import signals\n"}
    got = {f.file: f for f in Project(files).scan() if f.kind == "unused import"}
    assert "app/apps.py" not in got            # inside a function: on purpose
    assert not got["app/b.py"].safe            # at the top: reported, never removed by clean


def test_names_looked_up_by_prefix_are_kept():
    src = ("class Shell:\n    def run(self, verb):\n        return getattr(self, f'_cmd_{verb}')()\n"
           "    def _cmd_add(self):\n        return 1\n"
           "def visit(node):\n    return globals()['visit_' + node]()\n"
           "def visit_leaf():\n    pass\n"
           "Shell().run('add')\nvisit('leaf')\n")
    assert not kinds(src)


def test_wrapping_decorators_dont_hide_dead_code():
    src = ("import functools\nfrom dataclasses import dataclass\n"
           "@dataclass\nclass Quote:\n    price: int\n"
           "@functools.lru_cache(maxsize=None)\ndef band(p):\n    return p\n"
           "@app.route('/')\ndef home():\n    pass\n"
           "@overload\ndef f(x: int) -> int: ...\n@overload\ndef f(x: str) -> str: ...\n"
           "def f(x):\n    return x\n")
    assert kinds(src) == {("unused class", "Quote"), ("unused function", "band"),
                          ("unused function", "f")}  # f once, not once per overload


def test_self_call_means_the_own_class_method():
    src = ("class Catalog:\n    def reset(self):\n        print(1)\n"
           "class Cart:\n    def reset(self):\n        print(2)\n"
           "    def checkout(self):\n        self.reset()\n"
           "Catalog()\nCart().checkout()\n")
    assert kinds(src) == {("unused function", "reset")}
    dead = [f for f in Project({"pkg/a.py": src}).scan() if f.kind == "unused function"]
    assert [f.line for f in dead] == [2]  # Catalog's, not Cart's


def test_class_whose_method_shares_its_name_is_still_used():
    src = ("class _patch:\n    def _patch(self):\n        return 1\n"
           "    def __enter__(self):\n        return self._patch()\n"
           "def _clear():\n    pass\n"
           "class _user:\n    def go(self):\n        _clear()\n"
           "patch = _patch\n_user().go()\n")
    assert not kinds(src)


def test_methods_in_project_hierarchies_are_checked():
    src = ("import abc\n"
           "class Exporter(abc.ABC):\n    @abc.abstractmethod\n    def write(self, rows):\n"
           "        pass\n    def render(self, rows):\n        return self.write(rows)\n"
           "class Csv(Exporter):\n    def write(self, rows):\n        return rows\n"
           "    def _quote_legacy(self, v):\n        return v\n"
           "class Thread(threading.Thread):\n    def _private_hook(self):\n        pass\n"
           "from typing import Protocol\n"
           "class Gateway(Protocol):\n    def void(self, ref: str) -> None: ...\n"
           "print(Csv().render([]), Thread, Gateway)\n")
    assert kinds(src) == {("unused function", "_quote_legacy")}


def test_private_constants_docstrings_and_doctests():
    src = ('_STEP = 5\n_USED = 1\n'
           'def _legacy_round(x):\n    return x\n'
           'def _doctested(x):\n    return x\n'
           'def api():\n    """Use this, not _legacy_round()."""\n    return _USED\n'
           'def double(x):\n    """\n    >>> _doctested(1)\n    1\n    """\n    return 2 * x\n'
           'api()\ndouble(1)\n')
    assert kinds(src) == {("unused constant", "_STEP"), ("unused function", "_legacy_round")}


def test_code_after_an_endless_loop_is_unreachable():
    endless = "def f(q):\n    while True:\n        x = q.get()\n        if x:\n            return x\n    return None\nf(1)\n"
    assert cleaned(endless) == endless.replace("    return None\n", "")
    for src in ("def f(q):\n    while True:\n        if q.get():\n            break\n    return 1\nf(1)\n",
                "def f(q):\n    while True:\n        for x in q:\n            pass\n        else:\n"
                "            break\n    return 1\nf(1)\n"):
        assert cleaned(src) == src  # a break, even in a for loop's else, gets out


def test_nested_functions_and_test_helpers():
    files = {"pkg/__init__.py": "",
             "pkg/text.py": ("def wrap(text):\n    def _split(w):\n        return w\n"
                             "    def _keep(w):\n        return w\n    return [_keep(t) for t in text]\n"
                             "def dyn():\n    def hidden():\n        pass\n    return locals()\n"
                             "def app():\n    @route('/')\n    def page():\n        pass\n"
                             "print(wrap('a'), dyn(), app())\n"),
             "tests/conftest.py": "import pytest\n@pytest.fixture\ndef db():\n    pass\n"
                                  "def pytest_configure(config):\n    pass\n",
             "tests/test_text.py": ("from pkg.text import wrap, dyn, app\n"
                                    "def _legacy():\n    return 1\n"
                                    "def _used():\n    return 2\n"
                                    "class Fake:\n    pass\n"
                                    "class TestWrap:\n    def test_it(self, db):\n"
                                    "        assert wrap(_used()) and dyn() and app()\n"),
             "tests/data/sample.py": "def never_called():\n    pass\n"}
    got = {(f.kind, f.file, f.message) for f in Project(files).scan()
           if f.kind.startswith("unused")}
    assert got == {("unused function", "pkg/text.py", "_split in wrap()"),
                   ("unused function", "tests/test_text.py", "_legacy"),
                   ("unused class", "tests/test_text.py", "Fake")}


def test_public_code_keeps_what_it_uses_alive():
    files = {"lib/__init__.py": "from .core import Engine, start\n__all__ = ['Engine', 'start']\n",
             "lib/core.py": ("__all__ = ['Engine', 'start']\n"
                             "def _helper():\n    return 1\n"
                             "def start():\n    return _helper()\n"
                             "class _Base:\n    def shared(self):\n        return 2\n"
                             "class Engine(_Base):\n    pass\n")}
    got = kinds_of(files, "lib/core.py", library=True)
    assert ("unused function", "_helper") not in got   # start() is public API, so it's used
    assert {k for k, m in got if m == "shared"} == {"public, unused inside this project"}


def test_a_dead_method_is_not_counted_twice_when_its_class_dies_later():
    src = ("def helper():\n    return 1\n"
           "class C:\n    def m(self):\n        return helper()\n"
           "def g():\n    return C()\n"
           "print(helper())\n")
    got = kinds(src)
    assert ("unused function", "helper") not in got
    assert {("unused function", "g"), ("unused class", "C")} <= got


def test_a_package_scanned_on_its_own_is_a_library(tmp_path):
    from codebroom.scan import is_library
    (tmp_path / "__init__.py").write_text("")
    assert is_library(tmp_path)


# -- framework rules ----------------------------------------------------------------------

def test_config_modules_loaded_by_name_keep_their_constants():
    files = {"app/__init__.py": "", "app/config.py": "DEBUG = False\nSECRET_KEY = 'x'\n",
             "app/celeryconfig.py": "BROKER_URL = 'redis://'\n",
             "app/web.py": "from flask import Flask\napp = Flask(__name__)\n"
                           "app.config.from_object('app.config.Production')\n"
                           "TIMEOUT = 5\napp.config.from_object(__name__)\n",
             "app/other.py": "UNUSED = 1\n"}
    got = {(f.kind, f.name) for f in Project(files).scan() if f.kind == "unused constant"}
    assert got == {("unused constant", "UNUSED")}


def test_files_tools_load_by_path_or_by_name():
    files = {"gunicorn.conf.py": "def post_fork(server, worker):\n    pass\nWORKERS = 4\n",
             "alembic/env.py": "def run_migrations_online():\n    pass\nrun_migrations_online()\n",
             "alembic/versions/1a2b_add_users.py": "def upgrade():\n    pass\n"
                                                  "def downgrade():\n    pass\n",
             "proj/__init__.py": "from .celery import app as celery_app\n__all__ = ['celery_app']\n",
             "proj/celery.py": "app = Celery('proj')\napp.autodiscover_tasks()\n",
             "proj/orders/__init__.py": "", "proj/orders/tasks.py": "@app.task\ndef ship():\n    pass\n"}
    got = {(f.kind, f.file) for f in Project(files).scan()}
    assert not {k for k in got if k[0] in ("unused function", "unused constant",
                                           "file never imported")}, got


def test_extensionless_files_name_code(tmp_path):
    from codebroom.scan import load_text
    (tmp_path / "Procfile").write_text("web: gunicorn shop.wsgi:serve_app\n")
    (tmp_path / ".flaskenv").write_text("FLASK_APP=shop:make_app\n")
    assert {"serve_app", "make_app"} <= load_text(tmp_path)


def test_attrs_classes_are_checked_like_dataclasses():
    src = "import attrs\n@attrs.define\nclass Point:\n    x: int\n@attrs.frozen\nclass Used:\n    y: int\nUsed(1)\n"
    assert kinds(src) == {("unused class", "Point")}


def test_a_class_copying_a_standard_interface_keeps_its_methods():
    # the standard library calls these by name: socket file objects call recv(), PyPy's call
    # _reuse() and _drop(), and the import system calls a finder's find_module()
    sock = ("class WrappedSocket(object):\n"
            "    def __init__(self, conn):\n        self.conn = conn\n"
            "    def recv(self, bufsize, flags=0):\n        return self.conn.read(bufsize)\n"
            "    def sendall(self, data):\n        self.conn.write(data)\n"
            "    def _reuse(self):\n        self.refs = 1\n"
            "    def _drop(self):\n        self.refs = 0\n"
            "    def _helper(self):\n        return 1\n"
            "def _wrap(conn):\n    return WrappedSocket(conn)\n_wrap(1)\n")
    assert kinds(sock) == {("unused function", "_helper")}
    finder = ("import sys\n"
              "class _Importer(object):\n"
              "    def find_module(self, fullname, path=None):\n        return self\n"
              "    def load_module(self, fullname):\n        return sys.modules[fullname]\n"
              "    def is_package(self, fullname):\n        return False\n"
              "sys.meta_path.append(_Importer())\n"
              "class _Finder:\n"
              "    def find_spec(self, name, path, target=None):\n        return None\n"
              "sys.meta_path.append(_Finder())\n")
    assert not kinds(finder)
    # one socket-like name isn't enough to copy the interface
    one = "class Client:\n    def recv(self):\n        return 1\n    def run(self):\n        return 2\nClient().run()\n"
    assert kinds(one) == {("unused function", "recv")}


def test_an_import_with_a_comment_saying_why_is_kept():
    for src in ("import os\n\n# Import the codec now: threads can't import it later.\n"
                "import encodings.idna\n\nprint(os)\n",
                "import readline  # line editing for input()\n",
                "import os\n# registers the plugins\nimport plugins\nimport sys\nprint(os, sys)\n",
                "from x import (\n    a,  # imported by b.py\n    c,\n)\nprint(c)\n"):
        assert not kinds(src), src
    reported = {
        "import os  # type: ignore\n": "os",
        "import os\n\n# Third-party\nimport requests\nimport yaml\nprint(os, yaml)\n": "requests",
        "# Copyright 2026. MIT licence.\nimport os\n\nx = 1\n": "os",
        "import sys\n\n# import json\nimport simplejson as json\n\nprint(sys)\n": "json",
        "from x import (\n    a,  # imported by b.py\n    c,\n)\nprint(a)\n": "c",
    }
    for src, name in reported.items():
        assert kinds(src) == {("unused import", name)}, src


def test_variables_a_file_shows_with_show_locals_are_not_unused():
    src = "def f(console):\n    movies = ['a', 'b']\n    console.log('hi', log_locals=True)\nf(None)\n"
    assert not kinds(src)
    demo = ("from rich.traceback import install\ninstall(show_locals=True)\n"
            "def foo(a):\n    zed = {'x': 1}\n    return 1 / a\nfoo(0)\n")
    assert not kinds(demo)
    plain = src.replace("log_locals=True", "log_locals=False")
    assert kinds(plain) == {("unused variable", "movies in f()")}


def test_names_in_type_comments_are_used():
    src = ("from typing import List\n"
           "class _Item:\n    pass\n"
           "def f():\n    xs = []  # type: List[_Item]\n    return xs\nf()\n")
    assert not kinds(src)
    assert kinds("import os  # type: ignore[import]\n") == {("unused import", "os")}


def test_code_codebroom_does_not_parse_still_counts(tmp_path):
    from codebroom.scan import load, load_text
    (tmp_path / "a.pyi").write_text("def from_stub() -> int: ...\n")
    (tmp_path / "b.pyx").write_text("cdef int from_cython = 1\n")
    notebook = {"cells": [{"cell_type": "code", "source": ["from_notebook()\n"],
                           "outputs": [{"text": "only_in_output"}]},
                          {"cell_type": "markdown", "source": "from_markdown"}]}
    (tmp_path / "c.ipynb").write_text(json.dumps(notebook))
    (tmp_path / "d.py").write_text("print from_python2\n")
    _, unparsed = load(tmp_path)
    assert unparsed == ["d.py"]
    words = load_text(tmp_path, None, unparsed)
    assert {"from_stub", "from_cython", "from_notebook", "from_python2"} <= words
    assert not {"only_in_output", "from_markdown"} & words
    # through the command line too: helper() is only called from the Python 2 file
    (tmp_path / "e.py").write_text("def helper():\n    return 1\n")
    (tmp_path / "d.py").write_text("print helper()\n")
    (tmp_path / "f.py").write_text("def other():\n    return 2\n")
    out = subprocess.run([sys.executable, "-m", "codebroom", "scan", str(tmp_path), "--json"],
                         capture_output=True, text=True, encoding="utf-8")
    names = {f["name"] for f in json.loads(out.stdout)["findings"] if f["kind"] == "unused function"}
    assert names == {"other"}


def test_methods_of_a_class_only_a_stub_or_config_file_names_are_kept():
    # a Rust extension makes Builder, as its stub says, and users call build() on it
    src = "class Builder:\n    def build(self):\n        return 1\n"
    files = {"pkg/__init__.py": "", "pkg/a.py": src}
    seen = {(f.kind, f.name) for f in Project(files, {"Builder"}).scan() if f.file == "pkg/a.py"}
    assert not seen - {("file never imported", "a")}, seen
    assert kinds(src) == {("unused class", "Builder")}
    # Python code makes one too, so a word in some file is no reason to keep its methods
    files["pkg/a.py"] = src + "Builder()\n"
    seen = {(f.kind, f.name) for f in Project(files, {"Builder"}).scan() if f.file == "pkg/a.py"}
    assert ("unused function", "build") in seen
