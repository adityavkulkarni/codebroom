"""Static analysis of a project. Nothing is imported or executed."""
import ast
import collections.abc as abc
import importlib.metadata as md
import io
import re
import tomllib
import warnings
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from .config import Config

SKIP_DIRS = {".git", ".venv", "venv", "env", "node_modules", "__pycache__", "build",
             "dist", ".tox", ".nox", ".eggs", "site-packages", ".mypy_cache", ".ruff_cache",
             ".pytest_cache", ".hg", ".svn"}
TEXT_TYPES = {".toml", ".cfg", ".ini", ".yaml", ".yml", ".html", ".jinja", ".jinja2", ".j2",
              ".json", ".env", ".conf"}
FUNC = (ast.FunctionDef, ast.AsyncFunctionDef)
DEFS = (*FUNC, ast.ClassDef)
SCOPES = (*DEFS, ast.Lambda)
PLAIN = {"staticmethod", "classmethod", "property"}
WORD = re.compile(r"[A-Za-z_]\w*")
CONSTANT = re.compile(r"[A-Z][A-Z0-9_]*[A-Z0-9]\Z")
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
                "unload_ipython_extension"}
CONVENTIONAL_PREFIXES = ("test", "visit_", "pytest_", "time_", "mem_", "peakmem_", "track_",
                         "_repr_", "_ipython_")
# methods that other code calls because of what they're named: files, mappings, numbers...
PROTOCOL = {name for t in (io.IOBase, io.RawIOBase, io.BufferedIOBase, io.TextIOBase, dict, list,
                           set, str, bytes, int, float, object, abc.Mapping,
                           abc.MutableMapping, abc.MutableSequence, abc.MutableSet, abc.Iterator,
                           abc.Generator, abc.AsyncGenerator)
            for name in dir(t)}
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


def load_text(root, config=None):
    """Words in config, template and doc files count as references."""
    words = set()
    root = Path(root)
    for path in root.rglob("*"):
        rel = path.relative_to(root)
        if path.suffix in TEXT_TYPES and not _skipped(rel, config) and path.is_file():
            if path.stat().st_size < 1_000_000:
                words |= set(WORD.findall(path.read_text("utf-8", "ignore")))
    return words


def is_library(root, config=None):
    """Installable projects can have users we can't see."""
    if config is not None and config.library is not None:
        return bool(config.library)
    root = Path(root)
    if (root / "setup.py").is_file() or (root / "setup.cfg").is_file():
        return True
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


def references(tree, nodes=None):
    """Count every name a piece of code mentions, including inside strings."""
    out = Counter()
    for n in nodes if nodes is not None else ast.walk(tree):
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
        if not self.library or name.startswith("_") or owner and owner.startswith("_"):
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
            if isinstance(n, ast.Constant) and isinstance(n.value, str):
                used |= set(WORD.findall(n.value))
        used |= self.exported[file] or set()
        in_try = {id(c) for n in self.all(tree) if isinstance(n, ast.Try) for c in ast.walk(n)}
        # a file importing names only so other files can use them is a re-export
        # shim (like compat.py); its other unused imports may be deliberate too
        shim = any(self.reexported(stem, a.asname or a.name)
                   and (a.asname or a.name) not in used
                   for n in self.all(tree) if isinstance(n, ast.ImportFrom) for a in n.names)
        for _, block in self.blocks(tree):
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
                        and not self.reexported(stem, a.asname or a.name)]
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
                # `import x` of your own module may be there for its side effects
                own = isinstance(n, ast.Import) and any(self.is_own(a.name) for a in dead)
                names = ", ".join(a.asname or a.name for a in dead)
                out.append(Finding("unused import", file, n.lineno, n.end_lineno, names,
                                   bool(edit) and not own and not shim, edit,
                                   dead[0].asname or dead[0].name))
        return out

    def is_own(self, module):
        top = module.split(".")[0]
        return any(top in f[:-3].split("/") for f in self.sources)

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
                if isinstance(n, STOPS):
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
                                       f"after `{type(n).__name__.lower()}` on line {n.lineno}",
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
        """Parameters a function never reads. Methods are left alone: they often have to
        match a signature that something else defines."""
        passed, out = set(), []
        for tree in self.trees.values():
            called = {id(n.func) for n in self.all(tree) if isinstance(n, ast.Call)}
            for n in self.all(tree):
                if isinstance(n, (ast.Name, ast.Attribute)) and id(n) not in called and \
                        isinstance(n.ctx, ast.Load):
                    passed.add(n.id if isinstance(n, ast.Name) else n.attr)
        for f, tree in self.trees.items():
            if is_test(f):
                continue
            methods = {id(n) for c in self.all(tree) if isinstance(c, ast.ClassDef)
                       for n in c.body}
            for fn in self.all(tree):
                if not isinstance(fn, FUNC) or id(fn) in methods or fn.decorator_list:
                    continue
                if fn.name.startswith("__") or fn.name in passed or _stub(fn) or \
                        fn.name.startswith(("pytest_", "test")) or fn.name in CONVENTIONAL:
                    continue
                if any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and
                       n.func.id in ("locals", "vars") for n in ast.walk(fn)):
                    continue
                loads = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name)}
                a = fn.args
                for p in a.posonlyargs + a.args + a.kwonlyargs:
                    if p.arg.startswith("_") or p.arg in ("self", "cls") or p.arg in loads:
                        continue
                    out.append(Finding("unused argument", f, fn.lineno, fn.lineno,
                                       f"{p.arg} in {fn.name}()", name=p.arg))
        return out

    def unused_definitions(self):
        """Names nothing refers to. Repeats, so chains of dead code are found."""
        refs, test_refs, cands = Counter(), Counter(), []
        for f, tree in self.trees.items():
            (test_refs if is_test(f) else refs).update(references(tree, self.all(tree)))
            for name in self.exported[f] or ():
                refs[name] += 1
            if is_discovered(f) or self.convention(f):
                continue
            for parent, block in self.blocks(tree):
                for n in block:
                    if isinstance(n, (ast.Assign, ast.AnnAssign)) and parent is tree:
                        targets = getattr(n, "targets", [getattr(n, "target", None)])
                        if len(targets) == 1 and isinstance(targets[0], ast.Name) and \
                                CONSTANT.match(targets[0].id) and n.value is not None:
                            cands.append((f, block, n, references(n), targets[0].id, None))
                        continue
                    if not isinstance(n, DEFS) or isinstance(parent, FUNC):
                        continue
                    deco = {getattr(d, "id", None) for d in n.decorator_list}
                    if n.name.startswith("__") or deco - PLAIN or n.name in self.text_words:
                        continue
                    if isinstance(parent, ast.ClassDef) and (parent.bases or parent.keywords):
                        continue  # may override or be called by a base class
                    if n.name in CONVENTIONAL or n.name.startswith(CONVENTIONAL_PREFIXES):
                        continue
                    if isinstance(parent, ast.ClassDef) and n.name in PROTOCOL:
                        continue  # file-like, dict-like...: called by whoever uses the object
                    if isinstance(n, ast.ClassDef) and (n.keywords or n.bases) and any(
                            isinstance(c, ast.Assign) for c in n.body):
                        continue  # often registered by a framework
                    owner = parent.name if isinstance(parent, ast.ClassDef) else None
                    cands.append((f, block, n, references(n), n.name, owner))
        out = []
        spans = defaultdict(list)
        while True:
            dead = [c for c in cands if refs[c[4]] - c[3][c[4]] <= 0]
            for c in dead:
                spans[c[0]].append((c[2].lineno, c[2].end_lineno, c[2]))
            dead = [c for c in dead if not any(lo <= c[2].lineno <= hi and r is not c[2]
                                               for lo, hi, r in spans[c[0]])]
            if not dead:
                break
            for c in dead:
                refs.subtract(c[3])
                cands.remove(c)
            for f, block, n, _, name, owner in dead:
                kind = ("class" if isinstance(n, ast.ClassDef) else "function"
                        if isinstance(n, DEFS) else "constant")
                note = " (only tests use it)" if test_refs[name] else ""
                public = self.public(f, name, owner)
                label = PUBLIC if public else f"unused {kind}"
                edit = None if note or public else removal(block, [n], self.lines[f])
                if kind == "constant" and not pure(n.value):
                    edit = None
                out.append(Finding(label, f, first_line(n), n.end_lineno, f"{name}{note}",
                                   False, edit, name))
        return out

    def convention(self, file):
        """Files a framework reads by itself, like Django's settings and migrations."""
        parts = file[:-3].split("/")
        return "migrations" in parts or self.django and (
            parts[-1] == "settings" or parts[-1].startswith("settings"))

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
        prefixes = {w for tree in self.trees.values() for n in self.all(tree)
                    if isinstance(n, ast.Constant) and isinstance(n.value, str)
                    and n.value.endswith("_") for w in WORD.findall(n.value[-40:])[-1:]
                    if len(w) >= 3 and w.strip("_")}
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
