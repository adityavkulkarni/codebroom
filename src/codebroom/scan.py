"""Static analysis of a project. Nothing is imported or executed."""
import ast
import collections.abc as abc
from bisect import bisect_left, bisect_right
import importlib.metadata as md
import io
import json
import re
import tomllib
import warnings
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from .config import Config

SKIP_DIRS = {".git", ".venv", "venv", "env", "node_modules", "__pycache__", "build",
             "dist", ".tox", ".nox", ".eggs", "site-packages", ".mypy_cache", ".ruff_cache",
             ".pytest_cache", ".hg", ".svn"}
TEXT_TYPES = {".toml", ".cfg", ".ini", ".yaml", ".yml", ".html", ".jinja", ".jinja2", ".j2",
              ".json", ".env", ".conf"}
# code codebroom reads only as words: type stubs and Cython (notebooks are read cell by cell)
CODE_TYPES = {".pyi", ".pyx", ".pxd", ".pxi"}
# `x = []  # type: List[Item]`: type checkers read these comments as code
TYPE_COMMENT = re.compile(r"#\s*type:([^\n]*)")
# files without an extension that name code: `web: gunicorn app:app`, FLASK_APP=app:create
TEXT_NAMES = {"Procfile", "Dockerfile", "Containerfile", "Makefile", "justfile", "Jenkinsfile",
              ".flaskenv", ".env"}
# calls that load a module or class as configuration, reading its UPPERCASE names
CONFIG_LOADERS = {"from_object", "config_from_object", "from_pyfile"}
FUNC = (ast.FunctionDef, ast.AsyncFunctionDef)
DEFS = (*FUNC, ast.ClassDef)
SCOPES = (*DEFS, ast.Lambda)
PLAIN = {"staticmethod", "classmethod", "property"}
# decorators that wrap a function without registering it anywhere
WRAPPERS = PLAIN | {"dataclass", "cache", "lru_cache", "cached_property", "wraps",
                    "total_ordering", "contextmanager", "asynccontextmanager", "final",
                    "override", "unique", "setter", "getter", "deleter", "runtime_checkable",
                    "define", "frozen", "mutable"}  # the last three are attrs' class decorators
WORD = re.compile(r"[A-Za-z_]\w*")
CONSTANT = re.compile(r"_*[A-Z][A-Z0-9_]*[A-Z0-9]\Z")
PUBLIC = "public, unused inside this project"
SLOW = "slow code"
NOT_DEAD = {PUBLIC, SLOW}  # reported, but not counted as code that can go
STOPS = (ast.Return, ast.Raise, ast.Continue, ast.Break)
# folders that hold code a library doesn't ship to its users
NOT_SHIPPED = {"examples", "example", "docs", "doc", "scripts", "benchmarks", "bench", "tools",
               "tests", "test", "demo", "demos", "samples"}
# names frameworks and tools call by convention
CONVENTIONAL = {"main", "setup", "teardown", "setup_module", "teardown_module", "setup_function",
                "teardown_function", "load_tests", "lambda_handler", "handler", "application",
                "create_app", "app", "Command", "Meta", "load_ipython_extension",
                "unload_ipython_extension", "setUpModule", "tearDownModule"}
CONVENTIONAL_PREFIXES = ("test", "visit_", "pytest_", "time_", "mem_", "peakmem_", "track_",
                         "_repr_", "_ipython_")
# methods that other code calls because of what they're named: files, mappings, numbers...
PROTOCOL = {name for t in (io.IOBase, io.RawIOBase, io.BufferedIOBase, io.TextIOBase, dict, list,
                           set, str, bytes, int, float, object, abc.Mapping,
                           abc.MutableMapping, abc.MutableSequence, abc.MutableSet, abc.Iterator,
                           abc.Generator, abc.AsyncGenerator)
            for name in dir(t)}
# the import system calls these on any finder or loader in sys.meta_path or sys.path_hooks
IMPORT_HOOKS = {"find_spec", "find_module", "find_loader", "create_module", "exec_module",
                "load_module"}
PROTOCOL |= IMPORT_HOOKS
# Interfaces the standard library calls by name on any object that copies them, without the
# object inheriting anything: sockets (Python 2's socket file objects call recv(), PyPy's call
# _reuse() and _drop()), SSL contexts, and import finders and loaders. A class copies one when it
# defines two of the methods that set it apart (the first set of each pair). Then all its
# methods named in either set count as used, even if nothing in the project calls them.
INTERFACES = (
    ({"recv", "recv_into", "recvfrom", "recvfrom_into", "recvmsg", "recvmsg_into", "sendall",
      "sendto", "sendmsg", "sendfile", "makefile", "settimeout", "gettimeout", "setblocking",
      "getblocking", "setsockopt", "getsockopt", "getpeername", "getsockname", "connect_ex",
      "get_inheritable", "set_inheritable", "ioctl", "do_handshake", "getpeercert", "unwrap",
      "selected_alpn_protocol", "selected_npn_protocol", "shared_ciphers", "get_channel_binding",
      "verify_client_post_handshake", "get_verified_chain", "get_unverified_chain",
      "session_reused", "server_hostname", "server_side", "_decref_socketios", "_reuse",
      "_drop"},
     {"accept", "bind", "close", "connect", "detach", "dup", "family", "fileno", "listen",
      "proto", "send", "share", "shutdown", "timeout", "type", "cipher", "compression",
      "context", "pending", "read", "session", "version", "write"}),
    ({"load_cert_chain", "load_default_certs", "load_dh_params", "load_verify_locations",
      "set_alpn_protocols", "set_ciphers", "set_default_verify_paths", "set_ecdh_curve",
      "set_npn_protocols", "set_servername_callback", "set_psk_client_callback",
      "set_psk_server_callback", "wrap_socket", "wrap_bio", "get_ca_certs", "get_ciphers",
      "cert_store_stats", "session_stats", "check_hostname", "verify_mode", "verify_flags",
      "sni_callback", "hostname_checks_common_name", "keylog_filename", "post_handshake_auth",
      "sslsocket_class", "sslobject_class", "minimum_version", "maximum_version", "num_tickets",
      "security_level"},
     {"options", "protocol"}),
    ({"find_spec", "find_module", "find_loader", "load_module", "module_repr", "create_module",
      "exec_module", "is_package", "get_code", "get_source", "get_filename",
      "get_resource_reader", "invalidate_caches", "path_mtime", "path_stats", "source_to_code",
      "find_distributions"},
     {"get_data", "set_data"}),
)
# keyword arguments that show a function's local variables: Rich's print_exception(), install()
# and RichHandler, console.log(log_locals=True), and the traceback module's capture_locals
LOCALS_SHOWN = {"show_locals", "log_locals", "tracebacks_show_locals", "capture_locals"}
# comments that are instructions to a tool, not a reason for an import
DIRECTIVES = ("type:", "fmt:", "pyright:", "mypy:")
# modules Django (and similar frameworks) find by name, without an import
DISCOVERED = {"models", "admin", "apps", "urls", "views", "signals", "tasks", "forms",
              "serializers", "receivers", "handlers", "wsgi", "asgi", "manage", "settings",
              "celery", "conftest", "context_processors", "middleware", "checks", "fixtures",
              "routers", "schema", "translation"}


@dataclass
class Finding:
    kind: str
    file: str
    line: int
    end: int
    message: str
    safe: bool = False         # can `clean` fix this without review?
    edit: tuple | None = None  # (first line, last line, replacement text)
    name: str = ""             # the name the finding is about, if any

    @property
    def lines(self):
        return self.end - self.line + 1


def _skipped(rel, config):
    return bool(SKIP_DIRS & set(rel.parts)) or any(
        p.startswith(".") and p not in (".", "..") for p in rel.parts[:-1]) or (
        config is not None and config.excluded(rel.as_posix()))


def load(root, config=None):
    """Read every Python file, keeping original line endings."""
    sources, skipped = {}, []
    root = Path(root)
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root)
        if _skipped(rel, config):
            continue
        try:
            raw = path.read_bytes()
            text = raw.decode("utf-8-sig" if raw[:3] == b"\xef\xbb\xbf" else "utf-8")
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                ast.parse(text)
            sources[rel.as_posix()] = text
        except (UnicodeDecodeError, SyntaxError, ValueError, OSError):
            skipped.append(rel.as_posix())
    return sources, skipped


def load_text(root, config=None, unparsed=()):
    """Words in config and template files count as references, and so do words in code that
    codebroom doesn't parse: type stubs, Cython, notebooks' code cells, and the Python files in
    `unparsed`, which load() couldn't read (Python 2, say)."""
    words = set()
    root = Path(root)
    for path in root.rglob("*"):
        rel = path.relative_to(root)
        if (path.suffix in TEXT_TYPES or path.suffix in CODE_TYPES or path.suffix == ".ipynb"
                or path.name in TEXT_NAMES) and not _skipped(rel, config) and path.is_file():
            if path.suffix == ".ipynb":
                words |= notebook_words(path)
            elif path.stat().st_size < 1_000_000:
                words |= set(WORD.findall(path.read_text("utf-8", "ignore")))
    for rel in unparsed:
        path = root / rel
        if path.is_file() and path.stat().st_size < 1_000_000:
            words |= set(WORD.findall(path.read_text("utf-8", "ignore")))
    return words


def notebook_words(path):
    """Words in a Jupyter notebook's code cells; not in its outputs, which aren't code."""
    if path.stat().st_size > 50_000_000:
        return set()
    try:
        cells = json.loads(path.read_text("utf-8", "ignore")).get("cells", [])
    except (ValueError, AttributeError):
        return set()
    words = set()
    for cell in cells if isinstance(cells, list) else ():
        if isinstance(cell, dict) and cell.get("cell_type") == "code":
            source = cell.get("source", "")
            words |= set(WORD.findall("".join(source) if isinstance(source, list) else str(source)))
    return words


def is_library(root, config=None):
    """Installable projects can have users we can't see."""
    if config is not None and config.library is not None:
        return bool(config.library)
    root = Path(root)
    if (root / "setup.py").is_file() or (root / "setup.cfg").is_file():
        return True
    if (root / "__init__.py").is_file():
        return True  # a package scanned on its own: other code imports it
    toml = root / "pyproject.toml"
    try:
        return toml.is_file() and "build-system" in tomllib.loads(toml.read_text("utf-8"))
    except tomllib.TOMLDecodeError:
        return False


def is_test(file):
    parts = file.split("/")
    return ("tests" in parts or "test" in parts or parts[-1].startswith("test_")
            or parts[-1].endswith("_test.py") or parts[-1] == "conftest.py")


def is_discovered(file):
    """Tests and benchmarks: tools find their code by name, not by import."""
    parts = file.split("/")
    return is_test(file) or bool({"benchmarks", "benchmark"} & set(parts[:-1]))


def decorator_names(node):
    """@app.route(...) -> {"route"}; @functools.lru_cache -> {"lru_cache"}"""
    out = set()
    for d in getattr(node, "decorator_list", []):
        d = d.func if isinstance(d, ast.Call) else d
        out.add(d.id if isinstance(d, ast.Name) else d.attr if isinstance(d, ast.Attribute)
                else None)
    return out


def docstrings(nodes):
    """ids of docstring nodes: words in them describe code, they don't use it. Docstrings
    with doctests (>>>) are code, so they are left out."""
    return {id(n.body[0].value) for n in nodes
            if isinstance(n, (ast.Module, *DEFS)) and n.body and isinstance(n.body[0], ast.Expr)
            and isinstance(n.body[0].value, ast.Constant)
            and isinstance(n.body[0].value.value, str) and ">>>" not in n.body[0].value.value}


# bases that never call a method by name (a Protocol's methods are an interface, so it's not here)
NEUTRAL = {"object", "ABC", "Generic"}


def base_name(node):
    """The class a base refers to: Base, module.Base, Generic[T] -> Generic."""
    if isinstance(node, ast.Subscript):
        node = node.value
    return node.id if isinstance(node, ast.Name) else node.attr if isinstance(
        node, ast.Attribute) else None


def plain_class(cls):
    """No metaclass but ABCMeta, which calls nothing by name."""
    return all(k.arg == "metaclass" and base_name(k.value) == "ABCMeta" for k in cls.keywords)


def methods_of(cls):
    """Functions defined in a class body, including under `if` and `try`."""
    stack, out = list(cls.body), []
    while stack:
        n = stack.pop()
        if isinstance(n, FUNC):
            out.append(n)
        elif not isinstance(n, SCOPES):
            stack.extend(ast.iter_child_nodes(n))
    return out


def self_references(nodes):
    """`self.helper` inside a class that has a method `helper` means that method, not any
    other `helper`. Returns (line, (id of the class, name)) for each, sorted by line."""
    out = []
    for c in nodes:
        if not isinstance(c, ast.ClassDef):
            continue
        ms = methods_of(c)
        mine = {m.name for m in ms}
        for fn in ms:
            args = fn.args.posonlyargs + fn.args.args
            if not args or "staticmethod" in decorator_names(fn):
                continue
            me, stack = args[0].arg, list(fn.body)
            while stack:
                n = stack.pop()
                if isinstance(n, ast.ClassDef):
                    continue  # a class inside has its own `self`
                if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and \
                        n.value.id == me and n.attr in mine:
                    out.append((n.lineno, (id(c), n.attr)))
                stack.extend(ast.iter_child_nodes(n))
    out.sort(key=lambda x: x[0])
    return out


def within(items, lines, node):
    """Count the values of (line, value) items on the lines of a def, decorators included."""
    lo, hi = bisect_left(lines, first_line(node)), bisect_right(lines, node.end_lineno)
    return Counter(v for _, v in items[lo:hi])


def dynamic(fn):
    """Does a function reach its names through locals(), vars(), eval or exec?"""
    return any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and
               n.func.id in ("locals", "vars", "eval", "exec") for n in ast.walk(fn))


def test_module(file):
    """A file a test runner collects (test_x.py, x_test.py): not conftest, not test data."""
    parts = file.split("/")
    stem = parts[-1][:-3]
    return (stem.startswith("test_") or stem.endswith("_test")) and not {
        "data", "fixtures", "testdata", "test_data", "samples", "cases", "input", "inputs",
        "resources"} & set(parts[:-1])


@dataclass(eq=False)
class Candidate:
    """A definition that may be dead."""
    file: str
    block: list
    node: ast.AST
    name: str
    refs: Counter                                     # names it mentions itself
    scoped: Counter = field(default_factory=Counter)  # its `self.x` references
    cls: ast.ClassDef | None = None                   # its class, for a method
    outer: str = ""                                   # the function it is defined in
    test: bool = False                                # a helper in a test file
    others: bool = True                               # can't be another class's `self.x`


def mentions(nodes, skip=frozenset()):
    """(line, name) for every name some code mentions, including inside strings; by line."""
    out = []
    for n in nodes:
        if isinstance(n, ast.Name):
            out.append((n.lineno, n.id))
        elif isinstance(n, ast.Attribute):
            out.append((n.lineno, n.attr))
        elif isinstance(n, ast.keyword) and n.arg:
            out.append((n.lineno, n.arg))
        elif isinstance(n, ast.alias):
            out.append((n.lineno, n.name.split(".")[-1]))
        elif isinstance(n, ast.Constant) and isinstance(n.value, str) and len(n.value) < 200 \
                and id(n) not in skip:
            out += [(n.lineno, w) for w in set(WORD.findall(n.value))]
    out.sort(key=lambda x: x[0])
    return out


def references(tree, nodes=None, skip=frozenset()):
    """Count every name a piece of code mentions, including inside strings."""
    out = Counter()
    for n in nodes if nodes is not None else ast.walk(tree):
        if id(n) in skip:
            continue
        if isinstance(n, ast.Name):
            out[n.id] += 1
        elif isinstance(n, ast.Attribute):
            out[n.attr] += 1
        elif isinstance(n, ast.keyword) and n.arg:
            out[n.arg] += 1
        elif isinstance(n, ast.alias):
            out[n.name.split(".")[-1]] += 1
        elif isinstance(n, ast.Constant) and isinstance(n.value, str) and len(n.value) < 200:
            out.update(set(WORD.findall(n.value)))
    return out


def own_scope(fn):
    """Nodes in a function's own scope: nested functions and classes are not entered."""
    stack = list(fn.body)
    while stack:
        n = stack.pop()
        yield n
        if not isinstance(n, SCOPES):
            stack.extend(ast.iter_child_nodes(n))


def endless(n):
    """`while True:` with no `break` of its own: nothing after it runs."""
    if not (isinstance(n, ast.While) and isinstance(n.test, ast.Constant) and n.test.value):
        return False
    stack = list(n.body)
    while stack:
        c = stack.pop()
        if isinstance(c, ast.Break):
            return False
        if isinstance(c, (ast.For, ast.AsyncFor, ast.While)):
            stack.extend(c.orelse)  # a `break` in an inner loop's `else` leaves this loop
        elif not isinstance(c, SCOPES):
            stack.extend(ast.iter_child_nodes(c))
    return True


def first_line(node):
    return min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])


def pure(v):
    """An expression that can be dropped without changing what the program does."""
    if isinstance(v, (ast.Constant, ast.Name, ast.Lambda)):
        return True
    if isinstance(v, (ast.Tuple, ast.List, ast.Set)):
        return all(map(pure, v.elts))
    if isinstance(v, ast.Dict):
        return all(pure(x) for x in [*v.keys, *v.values] if x is not None)
    if isinstance(v, ast.UnaryOp):
        return pure(v.operand)
    if isinstance(v, ast.BinOp):
        return isinstance(v.left, ast.Constant) and isinstance(v.right, ast.Constant)
    return False


def removal(block, nodes, lines):
    """Build an edit deleting `nodes`, or None if they share a line with others."""
    start, end = first_line(nodes[0]), nodes[-1].end_lineno
    for other in block:
        if other not in nodes and first_line(other) <= end and other.end_lineno >= start:
            return None
    indent = lines[start - 1][:len(lines[start - 1]) - len(lines[start - 1].lstrip())]
    if len(lines[start - 1][:nodes[0].col_offset].strip()):
        return None
    tail = lines[end - 1].encode()[nodes[-1].end_col_offset:].decode().strip()
    if tail and not tail.startswith("#"):
        return None
    eol = "\r\n" if lines[start - 1].endswith("\r\n") else "\n"
    return start, end, f"{indent}pass{eol}" if len(nodes) == len(block) else ""


def _stub(fn):
    body = fn.body[1:] if ast.get_docstring(fn, False) is not None else fn.body
    if not body:
        return True
    if len(body) > 1:
        return False
    s = body[0]
    return (isinstance(s, ast.Pass) or isinstance(s, ast.Expr) and isinstance(
        s.value, ast.Constant) or isinstance(s, ast.Raise) or isinstance(s, ast.Return) and (
        s.value is None or isinstance(s.value, ast.Constant)))


def _suppressed(line):
    if "codebroom: ignore" in line or "codebroom:ignore" in line:
        return True
    m = re.search(r"#\s*noqa\b(:?)", line)
    return bool(m) and not m.group(1)


def _comment(line):
    """The text of a line's comment, or None. For lines without strings, such as imports."""
    i = line.find("#")
    return None if i < 0 else line[i + 1:].strip()


def _imports(line):
    return line.lstrip().startswith(("import ", "from "))


def explained(lines, node, alias):
    """Does a comment say why this import is there? A comment at the end of the line does,
    unless it is an instruction to a tool, like `# type: ignore`. So does a comment just above
    the import, unless it heads a group of imports (`# Third-party`), sits at the top of the
    file (a licence, say), or is itself a commented-out import."""
    note = _comment(lines[alias.lineno - 1])
    if note and not note.startswith(DIRECTIVES):
        return True
    i = node.lineno - 2  # the line above, counted from 0
    if i < 0 or not lines[i].lstrip().startswith("#"):
        return False
    top = i
    while top > 0 and lines[top - 1].lstrip().startswith("#"):
        top -= 1
    if top == 0 or any(_imports(lines[j].lstrip()[1:]) for j in range(top, i + 1)):
        return False
    if _imports(lines[top - 1]):
        return True  # between two imports, a comment is about the next one
    after = lines[node.end_lineno] if node.end_lineno < len(lines) else ""
    return not _imports(after)  # a heading has a group of imports under it, not just one


class Project:
    def __init__(self, sources, text_words=(), library=False, config=None):
        self.sources = sources
        self.library = library  # others may import its public names
        self.config = config or Config()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            self.trees = {f: ast.parse(s) for f, s in sources.items()}
        self.lines = {f: s.splitlines(True) if "\x0c" not in s
                      else re.findall(r"[^\n]*\n|[^\n]+", s) for f, s in sources.items()}
        self.text_words = set(text_words)
        self.exported = {f: self._all(t) for f, t in self.trees.items()}
        self.django = any("django" in s for s in sources.values()) or "INSTALLED_APPS" in \
            self.text_words
        self._complexity = None
        self._nodes, self._blocks = {}, {}
        self._scopes, self._prefixes, self._classes, self._docs = {}, None, None, None
        self._copied, self._typed = {}, {}

    def copied(self, cls):
        """Names of the methods a class keeps because it, or a class it inherits from in the
        project, copies a standard interface (see INTERFACES)."""
        if id(cls) not in self._copied:
            up, _ = self.family(cls.name)
            names = {m.name for c in [cls, *(c for _, c in up)] for m in methods_of(c)}
            self._copied[id(cls)] = set().union(*(marks | extra for marks, extra in INTERFACES
                                                  if len(names & marks) >= 2))
        return self._copied[id(cls)]

    def type_comments(self, file):
        """(line, name) for each name in the file's `# type:` comments, by line."""
        if file not in self._typed:
            src, out = self.sources[file], []
            if "type:" in src:
                ends = None
                for m in TYPE_COMMENT.finditer(src):
                    if m[1].strip().startswith("ignore"):
                        continue
                    if ends is None:
                        ends = [e.end() for e in re.finditer("\n", src)]
                    line = bisect_right(ends, m.start()) + 1
                    out += [(line, w) for w in WORD.findall(m[1])]
            self._typed[file] = out
        return self._typed[file]

    def shows_locals(self, file):
        """Does the file turn on a display of local variables, such as Rich's
        print_exception(show_locals=True)? Then a variable may be there only to be seen."""
        return any(isinstance(n, ast.keyword) and n.arg in LOCALS_SHOWN and isinstance(
            n.value, ast.Constant) and n.value.value is True for n in self.all(self.trees[file]))

    @property
    def docs(self):
        """ids of every docstring in the project."""
        if self._docs is None:
            self._docs = set()
            for t in self.trees.values():
                self._docs |= docstrings(self.all(t))
        return self._docs

    def all(self, tree):
        """Every node of a file's tree; walked once, since every check needs it."""
        key = id(tree)
        if key not in self._nodes:
            self._nodes[key] = list(ast.walk(tree))
        return self._nodes[key]

    def blocks(self, tree):
        """(parent, list of statements) for every block of code in a file."""
        key = id(tree)
        if key not in self._blocks:
            self._blocks[key] = [(n, b) for n in self.all(tree)
                                 for b in (getattr(n, f, None) for f in ("body", "orelse",
                                                                       "finalbody"))
                                 if isinstance(b, list) and b]
        return self._blocks[key]

    def scopes(self, tree):
        """id of each def -> the function, class or module it is defined in."""
        key = id(tree)
        if key not in self._scopes:
            out, stack = {}, [(tree, tree)]
            while stack:  # defs are statements, so only blocks of statements need a look
                node, scope = stack.pop()
                for field_ in ("body", "orelse", "finalbody", "handlers", "cases"):
                    for child in getattr(node, field_, None) or ():
                        if isinstance(child, DEFS):
                            out[id(child)] = scope
                            stack.append((child, child))
                        elif isinstance(child, (ast.stmt, ast.excepthandler, ast.match_case)):
                            stack.append((child, scope))
            self._scopes[key] = out
        return self._scopes[key]

    def prefixes(self):
        """Prefixes the code finds names by at run time: getattr(self, f"_cmd_{verb}"),
        "visit_" + kind, name.startswith("check_")."""
        if self._prefixes is None:
            self._prefixes = tuple(sorted({
                w for tree in self.trees.values() for n in self.all(tree)
                if isinstance(n, ast.Constant) and isinstance(n.value, str)
                and n.value.endswith("_") and id(n) not in self.docs
                for w in WORD.findall(n.value[-40:])[-1:] if len(w) >= 3 and w.strip("_")}))
        return self._prefixes

    def classes(self):
        """Project classes by name, the names classes inherit from, for each file the names
        it imports from outside the project, and each name's subclasses."""
        if self._classes is None:
            by_name, external, subs = defaultdict(list), {}, defaultdict(list)
            for f, tree in self.trees.items():
                ext = set()
                for n in self.all(tree):
                    if isinstance(n, ast.ClassDef):
                        by_name[n.name].append((f, n))
                        for b in n.bases:
                            subs[base_name(b)].append((f, n))
                    elif isinstance(n, ast.Import):
                        ext |= {a.asname or a.name.split(".")[0] for a in n.names
                                if not self.is_own(a.name)}
                    elif isinstance(n, ast.ImportFrom) and not (
                            n.level or n.module and self.is_own(n.module)):
                        ext |= {a.asname or a.name for a in n.names}
                external[f] = ext
            self._classes = by_name, set(subs), external, subs
        return self._classes

    def closed(self, cls, file, seen=()):
        """Is every ancestor of the class in the project (or object, ABC, Generic)? Then
        only project code can call its methods through inheritance."""
        by_name, _, external, _ = self.classes()
        if not plain_class(cls):
            return False
        for b in cls.bases:
            name = base_name(b)
            if name in NEUTRAL:
                continue
            root = b.value if isinstance(b, ast.Subscript) else b
            while isinstance(root, ast.Attribute):
                root = root.value
            if name is None or name in seen or name not in by_name or not isinstance(
                    root, ast.Name) or root.id in external[file]:
                return False
            if not all(self.closed(c, f, (*seen, name)) for f, c in by_name[name]):
                return False
        return True

    def standalone(self, cls):
        """A class that inherits nothing that matters and that nothing inherits from."""
        return plain_class(cls) and cls.name not in self.classes()[1] and all(
            base_name(b) in NEUTRAL for b in cls.bases)

    @staticmethod
    def _all(tree):
        """Names listed in a module's __all__, or None if it has none."""
        out = None
        for n in tree.body:
            targets = getattr(n, "targets", [getattr(n, "target", None)])
            if any(isinstance(t, ast.Name) and t.id == "__all__" for t in targets if t):
                value = getattr(n, "value", None)
                if isinstance(value, (ast.List, ast.Tuple)):
                    out = (out or set()) | {e.value for e in value.elts
                                            if isinstance(e, ast.Constant)}
        return out

    def scan(self):
        found = []
        for f in self.trees:
            found += self.unused_imports(f) + self.unreachable(f) + self.commented(f)
            found += self.unused_variables(f)
        found += self.unused_definitions() + self.unused_arguments() + self.duplicates()
        found += self.orphans() + self.slow()
        return [f for f in found if self.keep(f)]

    def keep(self, f):
        """Honour config and `# codebroom: ignore` on the line (or a decorator's def line)."""
        c = self.config
        if c.disabled(f.kind) or c.ignored_name(f.name):
            return False
        lines, i = self.lines[f.file], f.line
        if i > 1 and lines[i - 2].strip().startswith("#") and "codebroom: ignore" in lines[i - 2]:
            return False
        while i <= len(lines):
            if _suppressed(lines[i - 1]):
                return False
            if not lines[i - 1].lstrip().startswith("@") or i >= f.end:
                return True
            i += 1
        return True

    def public(self, file, name, owner=None):
        """Could code outside this project use `name` (a method of class `owner`) from `file`?"""
        if not self.library or name.startswith("_"):
            return False
        if owner is not None and self.through_family(owner, name):
            return True
        return self._public(file, name, owner)

    def through_family(self, owner, name):
        """A method of an unexported class is still public when a public subclass inherits
        it, or when it overrides a method of a public base class."""
        up, down = self.family(owner)
        return any(self._public(f, c.name) for f, c in down) or any(
            name in {m.name for m in methods_of(c)} and self._public(f, c.name) for f, c in up)

    def family(self, owner):
        """The project's ancestors and descendants of the classes named `owner`."""
        by_name, _, _, subs = self.classes()
        up, seen, stack = [], {owner}, [c for _, c in by_name.get(owner, [])]
        while stack:
            for b in stack.pop().bases:
                n = base_name(b)
                if n not in seen:
                    seen.add(n)
                    up += by_name.get(n, [])
                    stack += [c for _, c in by_name.get(n, [])]
        down, seen, stack = [], {owner}, [owner]
        while stack:
            for f, c in subs.get(stack.pop(), []):
                if c.name not in seen:
                    seen.add(c.name)
                    down.append((f, c))
                    stack.append(c.name)
        return up, down

    def _public(self, file, name, owner=None):
        if name.startswith("_") or owner and owner.startswith("_"):
            return False
        parts = Path(file).with_suffix("").parts
        if NOT_SHIPPED & set(parts):
            return False
        key = owner or name
        if any(p.startswith("_") and p != "__init__" for p in parts):
            return key in self.public_reexports()  # private module, public through __init__
        exported = self.exported.get(file)
        return exported is None or key in exported

    def public_reexports(self):
        """Names that public modules import from elsewhere, or list in __all__."""
        if not hasattr(self, "_public_reexports"):
            out = set()
            for f, tree in self.trees.items():
                parts = Path(f).with_suffix("").parts
                if any(p.startswith("_") and p != "__init__" for p in parts) or is_test(f):
                    continue
                out |= self.exported[f] or set()
                for n in tree.body:
                    if isinstance(n, ast.ImportFrom):
                        out |= {a.asname or a.name for a in n.names}
            self._public_reexports = out
        return self._public_reexports

    # -- checks -----------------------------------------------------------
    def unused_imports(self, file):
        if file.endswith("__init__.py"):
            return []
        tree, lines, out = self.trees[file], self.lines[file], []
        stem = Path(file).stem
        used = {n.id for n in self.all(tree) if isinstance(n, ast.Name)}
        for n in self.all(tree):
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in self.docs:
                used |= set(WORD.findall(n.value))
        used |= self.exported[file] or set()
        used |= {name for _, name in self.type_comments(file)}
        in_try = {id(c) for n in self.all(tree) if isinstance(n, ast.Try) for c in ast.walk(n)}
        # a file importing names only so other files can use them is a re-export
        # shim (like compat.py); its other unused imports may be deliberate too
        shim = any(self.reexported(stem, a.asname or a.name)
                   and (a.asname or a.name) not in used
                   for n in self.all(tree) if isinstance(n, ast.ImportFrom) for a in n.names)
        for parent, block in self.blocks(tree):
            for n in block:
                if not isinstance(n, (ast.Import, ast.ImportFrom)) or id(n) in in_try:
                    continue
                if isinstance(n, ast.ImportFrom) and n.module == "__future__":
                    continue
                text = "".join(lines[n.lineno - 1:n.end_lineno])
                if "noqa" in text or "pragma" in text or "isort" in text:
                    continue
                dead = [a for a in n.names if a.name != "*" and a.asname != a.name
                        and (a.asname or a.name.split(".")[0]) not in used
                        and not self.reexported(stem, a.asname or a.name)
                        and not explained(lines, n, a)]
                if not dead:
                    continue
                keep = [a for a in n.names if all(a is not d for d in dead)]
                edit = removal(block, [n], lines)
                if edit and keep:
                    if "#" in text:
                        edit = None
                    else:
                        new = (ast.Import(keep) if isinstance(n, ast.Import)
                               else ast.ImportFrom(n.module, keep, n.level))
                        flat = ast.unparse(new)
                        pad = " " * n.col_offset
                        eol = "\r\n" if lines[n.lineno - 1].endswith("\r\n") else "\n"
                        if len(pad + flat) > 88 and isinstance(n, ast.ImportFrom):
                            head, names = flat.split(" import ", 1)
                            flat = (f"{head} import ({eol}" + "".join(
                                f"{pad}    {x},{eol}" for x in names.split(", ")) + f"{pad})")
                        edit = (edit[0], edit[1], f"{pad}{flat}{eol}")
                # importing your own module may be done for its side effects, like
                # `from . import signals` in Django's AppConfig.ready()
                own = any(self.is_module(n, a) for a in dead)
                if own and isinstance(parent, FUNC):
                    continue  # imported inside a function and never used: on purpose
                names = ", ".join(a.asname or a.name for a in dead)
                out.append(Finding("unused import", file, n.lineno, n.end_lineno, names,
                                   bool(edit) and not own and not shim, edit,
                                   dead[0].asname or dead[0].name))
        return out

    def is_own(self, module):
        top = module.split(".")[0]
        return any(top in f[:-3].split("/") for f in self.sources)

    def is_module(self, node, alias):
        """Is this import of one of the project's own modules (not a name inside one)?"""
        if isinstance(node, ast.Import):
            return self.is_own(alias.name)
        if not (node.level or node.module and self.is_own(node.module)):
            return False
        name = alias.name
        return any(f[:-3].split("/")[-1] == name or f.endswith(f"{name}/__init__.py")
                   for f in self.sources)

    def reexported(self, stem, name):
        if not hasattr(self, "_reexports"):
            self._reexports = set()
            for tree in self.trees.values():
                for n in self.all(tree):
                    if isinstance(n, ast.ImportFrom):
                        mod = (n.module or "").split(".")[-1]
                        self._reexports |= {(mod, a.name) for a in n.names}
                    elif isinstance(n, ast.Attribute):
                        base = getattr(n.value, "id", getattr(n.value, "attr", ""))
                        self._reexports.add((base, n.attr))
                    elif isinstance(n, ast.Constant) and isinstance(n.value, str):
                        p = n.value.split(".")
                        self._reexports |= set(zip(p, p[1:])) if len(p) < 9 else set()
        return (stem, name) in self._reexports

    def unreachable(self, file):
        out = []
        for _, block in self.blocks(self.trees[file]):
            for i, n in enumerate(block[:-1]):
                if isinstance(n, STOPS) or endless(n):
                    dead = block[i + 1:]
                    # a `yield` after `return` still turns the function into a generator
                    if any(isinstance(c, (ast.Yield, ast.YieldFrom)) for d in dead
                           for c in ast.walk(d)):
                        break  # `raise; yield` is a deliberate way to make a generator
                    risky = any(isinstance(c, (ast.Global, ast.Nonlocal))
                                for d in dead for c in ast.walk(d))
                    edit = None if risky else removal(block, dead, self.lines[file])
                    out.append(Finding("unreachable code", file, first_line(dead[0]),
                                       dead[-1].end_lineno,
                                       f"after `{type(n).__name__.lower()}` on line {n.lineno}"
                                       if not endless(n) else
                                       f"after the endless `while True` on line {n.lineno}",
                                       bool(edit), edit))
                    break
        return out

    def commented(self, file):
        out, run = [], []
        lines = self.lines[file]
        in_string = {i for n in self.all(self.trees[file])
                     if isinstance(n, ast.Constant) and isinstance(n.value, str)
                     for i in range(n.lineno, n.end_lineno + 1) if n.end_lineno > n.lineno}
        for i, line in enumerate([*lines, ""], 1):
            if line.lstrip().startswith("#") and i not in in_string:
                run.append(i)
                continue
            if len(run) >= 2:
                text = [lines[j - 1].strip()[1:].rstrip() for j in run]
                pad = min((len(t) - len(t.lstrip()) for t in text if t.strip()), default=0)
                try:
                    with warnings.catch_warnings():
                        warnings.simplefilter("ignore")
                        body = ast.parse("\n".join(t[pad:] for t in text)).body
                except (SyntaxError, ValueError):
                    body = []
                real = [n for n in body if not isinstance(n, (ast.Expr, ast.AnnAssign))
                        or isinstance(getattr(n, "value", None), ast.Call)]
                if real and len(real) == len(body):
                    out.append(Finding("commented-out code", file, run[0], run[-1],
                                       next(t.strip() for t in text if t.strip())[:60]))
            run = []
        return out

    def unused_variables(self, file):
        """Local variables that are set but never read."""
        if is_discovered(file):
            return []  # tests often keep a result only to show the call works
        if self.shows_locals(file):
            return []
        tree, lines, out = self.trees[file], self.lines[file], []
        owner = {id(s): b for _, b in self.blocks(tree) for s in b}
        for fn in self.all(tree):
            if not isinstance(fn, FUNC):
                continue
            loads, declared, dynamic = set(), set(), False
            for n in ast.walk(fn):
                if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Store):
                    loads.add(n.id)
                elif isinstance(n, (ast.Global, ast.Nonlocal)):
                    declared |= set(n.names)
                elif isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and \
                        n.func.id in ("locals", "vars", "eval", "exec"):
                    dynamic = True
            if dynamic:
                continue
            params = {a.arg for a in ast.walk(fn.args) if isinstance(a, ast.arg)}
            stores = defaultdict(list)
            for n in own_scope(fn):
                if isinstance(n, ast.Assign) and all(isinstance(t, ast.Name) for t in n.targets):
                    for t in n.targets:
                        stores[t.id].append(n)
                elif isinstance(n, ast.AnnAssign) and n.value and isinstance(n.target, ast.Name):
                    stores[n.target.id].append(n)
                elif isinstance(n, ast.AugAssign) and isinstance(n.target, ast.Name):
                    stores[n.target.id].append(n)
                elif isinstance(n, ast.ExceptHandler) and n.name:
                    stores[n.name].append(n)
            for name, nodes in stores.items():
                if name in loads or name in declared or name in params or name.startswith("_"):
                    continue
                n = min(nodes, key=lambda x: x.lineno)
                edit = None
                if len(nodes) == 1 and isinstance(n, (ast.Assign, ast.AnnAssign)) and \
                        len(getattr(n, "targets", [n])) == 1 and pure(n.value) and id(n) in owner:
                    edit = removal(owner[id(n)], [n], lines)
                out.append(Finding("unused variable", file, n.lineno, n.lineno,
                                   f"{name} in {fn.name}()", bool(edit), edit, name))
        return out

    def unused_arguments(self):
        """Parameters a function never reads. A method counts only when nothing can make it
        match another signature: its class inherits nothing, nothing inherits from it, and
        no other function in the project has its name."""
        passed, defined, out = set(), Counter(), []
        for tree in self.trees.values():
            called = {id(n.func) for n in self.all(tree) if isinstance(n, ast.Call)}
            for n in self.all(tree):
                if isinstance(n, (ast.Name, ast.Attribute)) and id(n) not in called and \
                        isinstance(n.ctx, ast.Load):
                    passed.add(n.id if isinstance(n, ast.Name) else n.attr)
                elif isinstance(n, FUNC):
                    defined[n.name] += 1
                elif isinstance(n, ast.Call) and (any(isinstance(a, ast.Starred) for a in n.args)
                                                  or any(k.arg is None for k in n.keywords)):
                    # f(*row) or f(**options): the caller's data decides the parameters
                    passed.add(getattr(n.func, "id", getattr(n.func, "attr", None)))
        for f, tree in self.trees.items():
            if is_test(f):
                continue
            scope = self.scopes(tree)
            for fn in self.all(tree):
                if not isinstance(fn, FUNC):
                    continue
                cls, deco = scope[id(fn)], decorator_names(fn)
                if isinstance(cls, ast.ClassDef):
                    if deco - WRAPPERS or defined[fn.name] > 1 or fn.name in PROTOCOL or \
                            not self.standalone(cls) or fn.name in self.copied(cls):
                        continue
                elif fn.decorator_list:
                    continue
                if fn.name.startswith("__") or fn.name in passed or _stub(fn) or \
                        fn.name.startswith(CONVENTIONAL_PREFIXES) or fn.name in CONVENTIONAL \
                        or fn.name in self.text_words:
                    continue
                if any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and
                       n.func.id in ("locals", "vars") for n in ast.walk(fn)):
                    continue
                loads = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name)}
                a = fn.args
                params = a.posonlyargs + a.args
                if isinstance(cls, ast.ClassDef) and "staticmethod" not in deco:
                    params = params[1:]  # self, or cls
                for p in params + a.kwonlyargs + [x for x in (a.vararg, a.kwarg) if x]:
                    if p.arg.startswith("_") or p.arg in ("self", "cls") or p.arg in loads:
                        continue
                    out.append(Finding("unused argument", f, fn.lineno, fn.lineno,
                                       f"{p.arg} in {fn.name}()", name=p.arg))
        return out

    def unused_definitions(self):
        """Names nothing refers to. Repeats, so chains of dead code are found."""
        refs, test_refs, scoped, cands = Counter(), Counter(), Counter(), []
        own = {}  # id of a class named in text -> how often the class names itself
        for f, tree in self.trees.items():
            test = is_test(f)
            names = mentions(self.all(tree), self.docs)
            if self.type_comments(f):
                names = sorted(names + self.type_comments(f), key=lambda x: x[0])
            selfs = [] if test else self_references(self.all(tree))
            (test_refs if test else refs).update(name for _, name in names)
            scoped.update(key for _, key in selfs)
            for name in self.exported[f] or ():
                refs[name] += 1
            found = self.candidates(f, tree, names, selfs)
            for c in found:
                if c.cls is not None and c.cls.name in self.text_words and id(c.cls) not in own:
                    own[id(c.cls)] = within(names, [x[0] for x in names], c.cls)[c.cls.name]
            cands += found
        # A class that only code codebroom reads as words refers to (a type stub of a compiled
        # module, say) is made by that code, and handed to users: its methods are theirs to call
        cands = [c for c in cands if c.cls is None or id(c.cls) not in own
                 or refs[c.cls.name] > own[id(c.cls)]]
        total = Counter()  # `self.x` references, by name
        for (_, name), v in scoped.items():
            total[name] += v
        inside = {}  # id of a candidate -> the candidates around it
        by_file = defaultdict(list)
        for c in cands:
            by_file[c.file].append(c)
        for group in by_file.values():
            group.sort(key=lambda c: (first_line(c.node), -c.node.end_lineno))
            stack = []
            for c in group:
                while stack and stack[-1].node.end_lineno < first_line(c.node):
                    stack.pop()
                inside[id(c.node)] = list(stack)
                if isinstance(c.node, DEFS):
                    stack.append(c)

        def used(c):
            name = c.name
            n = refs[name] - c.refs[name] + (test_refs[name] if c.test else 0)
            if c.others:
                # `self.x` in a class with its own method x means that method. Drop those
                # references, except ones to c and ones inside c (already left out above).
                mine = id(c.cls) if c.cls is not None else None
                inner = sum(v for (k, x), v in c.scoped.items() if x == name and k != mine)
                n -= total[name] - (scoped[(mine, name)] if mine else 0) - inner
            return n > 0

        # gone: dead code. api: public names nothing here uses, which users of the library
        # may; they are reported, but what they use stays alive.
        out, gone, api = [], set(), set()
        while True:
            dead = [c for c in cands if not used(c)]
            if not dead:
                break
            public = {id(c.node) for c in dead if self.api(c)}
            gone |= {id(c.node) for c in dead} - public
            api |= public
            cands = [c for c in cands if id(c.node) not in gone | api]
            for c in dead:
                around = {id(y.node) for y in inside[id(c.node)]}
                if around & gone or id(c.node) in public and around & api:
                    continue  # it goes with the code around it
                if id(c.node) in public:
                    out.append(self.dead(c, test_refs, True))
                    continue
                (test_refs if c.test else refs).subtract(c.refs)
                scoped.subtract(c.scoped)
                for (_, name), v in c.scoped.items():
                    total[name] -= v
                for y in inside[id(c.node)]:  # still alive: don't count c twice
                    y.refs.subtract(c.refs)
                    y.scoped.subtract(c.scoped)
                out.append(self.dead(c, test_refs, False))
        return out

    def api(self, c):
        """Could code outside the project use this candidate?"""
        return not (c.outer or c.test) and self.public(
            c.file, c.name, c.cls.name if c.cls is not None else None)

    def candidates(self, f, tree, names, selfs):
        """Definitions in a file that may be dead. `names` and `selfs` are the file's
        mentions() and self_references()."""
        helpers = is_discovered(f)
        if self.convention(f) or helpers and not test_module(f):
            return []
        test, scope, prefixes, out = is_test(f), self.scopes(tree), self.prefixes(), []
        lines, self_lines, odd = [x[0] for x in names], [x[0] for x in selfs], {}
        for parent, block in self.blocks(tree):
            for n in block:
                if isinstance(n, (ast.Assign, ast.AnnAssign)):
                    targets = getattr(n, "targets", [getattr(n, "target", None)])
                    if parent is tree and not helpers and len(targets) == 1 and isinstance(
                            targets[0], ast.Name) and CONSTANT.match(targets[0].id) and \
                            n.value is not None and f not in self.config_files():
                        out.append(Candidate(f, block, n, targets[0].id,
                                             references(n, None, self.docs)))
                    continue
                if not isinstance(n, DEFS):
                    continue
                name, owner = n.name, scope[id(n)]
                cls = owner if isinstance(owner, ast.ClassDef) else None
                if name.startswith("__") or name in self.text_words or \
                        name.startswith(prefixes) or decorator_names(n) - WRAPPERS:
                    continue
                if name in CONVENTIONAL or name.startswith(CONVENTIONAL_PREFIXES):
                    continue
                if helpers and (owner is not tree or isinstance(n, ast.ClassDef) and (
                        n.bases or n.keywords or name.startswith("Test"))):
                    continue  # in tests, only plain helpers at the top of the file
                if cls is not None and (name in PROTOCOL or not self.closed(cls, f)
                                        or name in self.copied(cls)):
                    continue  # called by a base class, or by whatever uses the object
                if isinstance(n, ast.ClassDef) and (n.keywords or n.bases) and any(
                        isinstance(c, ast.Assign) for c in n.body):
                    continue  # often registered by a framework
                if isinstance(owner, FUNC) and odd.setdefault(id(owner), dynamic(owner)):
                    continue
                out.append(Candidate(
                    f, block, n, name, within(names, lines, n),
                    within(selfs, self_lines, n), cls,
                    owner.name if isinstance(owner, FUNC) else "", test,
                    cls is None or self.standalone(cls)))
        return out

    def dead(self, c, test_refs, public):
        """The finding for a candidate nothing uses."""
        n, name = c.node, c.name
        kind = ("class" if isinstance(n, ast.ClassDef) else "function"
                if isinstance(n, DEFS) else "constant")
        note = " (only tests use it)" if not c.test and test_refs[name] > 0 else ""
        label = PUBLIC if public else f"unused {kind}"
        edit = None if note or public else removal(c.block, [n], self.lines[c.file])
        if kind == "constant" and not pure(n.value):
            edit = None
        where = f" in {c.outer}()" if c.outer else ""
        return Finding(label, c.file, first_line(n), n.end_lineno, f"{name}{where}{note}",
                       False, edit, name)

    def convention(self, file):
        """Files a framework or tool reads by itself: Django's settings and migrations,
        Alembic's versions, config files loaded by path like gunicorn.conf.py."""
        parts = file[:-3].split("/")
        if "migrations" in parts or self.django and (
                parts[-1] == "settings" or parts[-1].startswith("settings")):
            return True
        if "versions" in parts[:-1] and "/".join(
                parts[:parts.index("versions")] + ["env.py"]) in self.sources:
            return True  # Alembic: alembic/versions/*.py next to alembic/env.py
        # gunicorn.conf.py can't be imported by name: a tool loads it by path and reads it
        return "." in parts[-1] or parts[-1].startswith("gunicorn")

    def autodiscovers(self):
        """Does the project call Celery's app.autodiscover_tasks(), which imports every
        tasks.py by name?"""
        if not hasattr(self, "_autodiscovers"):
            self._autodiscovers = any(
                isinstance(n, ast.Attribute) and n.attr == "autodiscover_tasks"
                for tree in self.trees.values() for n in self.all(tree))
        return self._autodiscovers

    def config_files(self):
        """Files loaded as configuration, so their UPPERCASE names are read by name:
        app.config.from_object("config.Prod"), app.config_from_object("celeryconfig")."""
        if not hasattr(self, "_config_files"):
            stems, files = {"celeryconfig"}, set()
            for f, tree in self.trees.items():
                for n in self.all(tree):
                    if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and
                            n.func.attr in CONFIG_LOADERS and n.args):
                        continue
                    arg = n.args[0]
                    if isinstance(arg, ast.Name) and arg.id == "__name__":
                        files.add(f)  # from_object(__name__): this module's own names
                    elif isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                        path = arg.value.replace("\\", "/").rsplit("/", 1)[-1]
                        path = path.removesuffix(".py").split(".")
                        if len(path) > 1 and path[-1][:1].isupper():
                            path.pop()  # "config.Production": the class is in config.py
                        stems.add(path[-1])
                    elif isinstance(arg, (ast.Name, ast.Attribute)):
                        stems.add(arg.id if isinstance(arg, ast.Name) else arg.attr)
            self._config_files = files | {f for f in self.sources if Path(f).stem in stems}
        return self._config_files

    def duplicates(self):
        seen, out = defaultdict(list), []
        for f, tree in self.trees.items():
            if is_test(f):
                continue
            for n in self.all(tree):
                if isinstance(n, FUNC):
                    body = n.body[1:] if ast.get_docstring(n, False) is not None else n.body
                    if body and body[-1].end_lineno - body[0].lineno >= 4:
                        key = ast.dump(n.args) + "".join(map(ast.dump, body))
                        seen[key].append((f, n))
        for group in seen.values():
            f0, n0 = group[0]
            for f, n in group[1:]:
                out.append(Finding("duplicate function", f, first_line(n), n.end_lineno,
                                   f"{n.name} is the same as {n0.name} in {f0}:{n0.lineno}",
                                   name=n.name))
        return out

    def orphans(self):
        mentioned = set(self.text_words)
        for tree in self.trees.values():
            for n in self.all(tree):
                if isinstance(n, ast.alias):
                    mentioned |= set(n.name.split("."))
                elif isinstance(n, ast.ImportFrom) and n.module:
                    mentioned |= set(n.module.split("."))
                elif isinstance(n, ast.Constant) and isinstance(n.value, str) and len(n.value) < 200:
                    mentioned |= set(WORD.findall(n.value))
        # modules found by name at run time: startswith("cmd_"), f"plugins.cmd_{name}"
        prefixes = self.prefixes()
        out = []
        for f, src in self.sources.items():
            stem = Path(f).stem
            if not stem.isidentifier() or any(stem.startswith(p) for p in prefixes):
                continue  # only importlib can load it, so it's loaded by name
            package = str(Path(f).parent.as_posix()) + "/__init__.py"
            parts = f.split("/")
            if (stem.startswith("__") or stem in mentioned or is_test(f) or "__main__" in src
                    or package.removeprefix("./") not in self.sources):
                continue  # loose scripts are meant to be run directly
            if self.django and (stem in DISCOVERED or {"migrations", "management",
                                                       "templatetags"} & set(parts)):
                continue
            if stem == "tasks" and self.autodiscovers() or self.convention(f):
                continue
            out.append(Finding("file never imported", f, 1, len(self.lines[f]), stem, name=stem))
        return out

    def complexity(self):
        """Complexity estimates for every function, computed once."""
        if self._complexity is None:
            from .complexity import analyze
            self._complexity = analyze({f: t for f, t in self.trees.items() if not is_test(f)})
        return self._complexity

    def slow(self):
        out = []
        for r in self.complexity():
            for line, end, message in r.notes:
                out.append(Finding(SLOW, r.file, line, end, message, name=r.name))
        return out

    def imports(self):
        out = defaultdict(set)
        for f, tree in self.trees.items():
            for n in self.all(tree):
                if isinstance(n, ast.Import):
                    for a in n.names:
                        out[a.name.split(".")[0]].add(f)
                elif isinstance(n, ast.ImportFrom) and n.module and not n.level:
                    out[n.module.split(".")[0]].add(f)
        return out


def _norm(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def declared_dependencies(root):
    specs, root = [], Path(root)
    if (root / "pyproject.toml").is_file():
        try:
            data = tomllib.loads((root / "pyproject.toml").read_text("utf-8"))
        except tomllib.TOMLDecodeError:
            data = {}
        specs += data.get("project", {}).get("dependencies", [])
    if (root / "requirements.txt").is_file():
        text = (root / "requirements.txt").read_text("utf-8", "ignore")
        specs += [ln for ln in text.splitlines() if ln.strip()[:1] not in ("", "#", "-")]
    names = (re.match(r"\s*([A-Za-z0-9][\w.-]*)", s) for s in specs)
    return sorted({_norm(m[1]) for m in names if m})


def check_dependencies(root, project):
    """Return (declared but never imported, not installed here so not checked)."""
    provides = defaultdict(set)
    for module, dists in md.packages_distributions().items():
        for d in dists:
            provides[_norm(d)].add(module)
    imported, unused, unknown = set(project.imports()), [], []
    for dep in declared_dependencies(root):
        guess = dep.replace("-", "_")
        if guess in imported or provides[dep] & imported:
            continue
        (unused if provides[dep] else unknown).append(dep)
    return unused, unknown
