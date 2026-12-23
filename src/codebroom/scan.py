"""Static analysis of a project. Nothing is imported or executed."""
import ast
import importlib.metadata as md
import re
import tomllib
import warnings
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

SKIP_DIRS = {".git", ".venv", "venv", "env", "node_modules", "__pycache__", "build",
             "dist", ".tox", ".nox", ".eggs", "site-packages", ".mypy_cache"}
TEXT_TYPES = {".toml", ".cfg", ".ini", ".yaml", ".yml", ".html", ".jinja", ".j2", ".json"}
FUNC = (ast.FunctionDef, ast.AsyncFunctionDef)
DEFS = (*FUNC, ast.ClassDef)
PLAIN = {"staticmethod", "classmethod", "property"}
WORD = re.compile(r"[A-Za-z_]\w*")
PUBLIC = "public, unused inside this project"
STOPS = (ast.Return, ast.Raise, ast.Continue, ast.Break)


@dataclass
class Finding:
    kind: str
    file: str
    line: int
    end: int
    message: str
    safe: bool = False         # can `clean` fix this without review?
    edit: tuple | None = None  # (first line, last line, replacement text)

    @property
    def lines(self):
        return self.end - self.line + 1


def load(root):
    """Read every Python file, keeping original line endings."""
    sources, skipped = {}, []
    for path in sorted(Path(root).rglob("*.py")):
        rel = path.relative_to(root)
        if SKIP_DIRS & set(rel.parts):
            continue
        try:
            text = path.read_bytes().decode("utf-8")
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                ast.parse(text)
            sources[rel.as_posix()] = text
        except (UnicodeDecodeError, SyntaxError, ValueError):
            skipped.append(rel.as_posix())
    return sources, skipped


def load_text(root):
    """Words in config and template files count as references."""
    words = set()
    for path in Path(root).rglob("*"):
        rel = path.relative_to(root)
        if path.suffix in TEXT_TYPES and not SKIP_DIRS & set(rel.parts) and path.is_file():
            if path.stat().st_size < 1_000_000:
                words |= set(WORD.findall(path.read_text("utf-8", "ignore")))
    return words


def is_library(root):
    """Installable projects can have users we can't see."""
    root = Path(root)
    if (root / "setup.py").is_file() or (root / "setup.cfg").is_file():
        return True
    toml = root / "pyproject.toml"
    return toml.is_file() and "build-system" in tomllib.loads(toml.read_text("utf-8"))


def is_test(file):
    parts = file.split("/")
    return ("tests" in parts or "test" in parts or parts[-1].startswith("test_")
            or parts[-1].endswith("_test.py") or parts[-1] == "conftest.py")


def references(tree):
    """Count every name a piece of code mentions, including inside strings."""
    out = Counter()
    for n in ast.walk(tree):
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


def blocks(tree):
    """Yield (parent, list of statements) for every block of code."""
    for n in ast.walk(tree):
        for field in ("body", "orelse", "finalbody"):
            block = getattr(n, field, None)
            if isinstance(block, list) and block:
                yield n, block


def first_line(node):
    return min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])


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


class Project:
    def __init__(self, sources, text_words=(), library=False):
        self.sources = sources
        self.library = library  # others may import its public names
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            self.trees = {f: ast.parse(s) for f, s in sources.items()}
        self.lines = {f: s.splitlines(True) if "\x0c" not in s
                      else re.findall(r"[^\n]*\n|[^\n]+", s) for f, s in sources.items()}
        self.text_words = set(text_words)

    def scan(self):
        found = []
        for f in self.trees:
            found += self.unused_imports(f) + self.unreachable(f) + self.commented(f)
        return found + self.unused_definitions() + self.duplicates() + self.orphans()

    # -- checks -----------------------------------------------------------
    def unused_imports(self, file):
        if file.endswith("__init__.py"):
            return []
        tree, lines, out = self.trees[file], self.lines[file], []
        stem = Path(file).stem
        used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        for n in ast.walk(tree):
            if isinstance(n, ast.Constant) and isinstance(n.value, str):
                used |= set(WORD.findall(n.value))
        in_try = {id(c) for n in ast.walk(tree) if isinstance(n, ast.Try) for c in ast.walk(n)}
        # a file importing names only so other files can use them is a re-export
        # shim (like compat.py); its other unused imports may be deliberate too
        shim = any(self.reexported(stem, a.asname or a.name)
                   and (a.asname or a.name) not in used
                   for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names)
        for _, block in blocks(tree):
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
                keep = [a for a in n.names if a not in dead]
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
                                   bool(edit) and not own and not shim, edit))
        return out

    def is_own(self, module):
        top = module.split(".")[0]
        return any(top in f[:-3].split("/") for f in self.sources)

    def reexported(self, stem, name):
        if not hasattr(self, "_reexports"):
            self._reexports = set()
            for tree in self.trees.values():
                for n in ast.walk(tree):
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
        for _, block in blocks(self.trees[file]):
            for i, n in enumerate(block[:-1]):
                if isinstance(n, STOPS):
                    dead = block[i + 1:]
                    # a `yield` after `return` still turns the function into a generator
                    risky = any(isinstance(c, (ast.Yield, ast.YieldFrom, ast.Global, ast.Nonlocal))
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
        in_string = {i for n in ast.walk(self.trees[file])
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

    def unused_definitions(self):
        """Names nothing refers to. Repeats, so chains of dead code are found."""
        refs, test_refs, cands = Counter(), Counter(), []
        for f, tree in self.trees.items():
            (test_refs if is_test(f) else refs).update(references(tree))
            if is_test(f):
                continue
            for parent, block in blocks(tree):
                for n in block:
                    if not isinstance(n, DEFS) or isinstance(parent, FUNC):
                        continue
                    deco = {getattr(d, "id", None) for d in n.decorator_list}
                    if n.name.startswith("__") or deco - PLAIN or n.name in self.text_words:
                        continue
                    if isinstance(parent, ast.ClassDef) and (parent.bases or parent.keywords):
                        continue  # may override or be called by a base class
                    if n.name == "main" or n.name.startswith(("test", "visit_")):
                        continue
                    if isinstance(n, ast.ClassDef) and (n.keywords or n.bases) and any(
                            isinstance(c, ast.Assign) for c in n.body):
                        continue  # often registered by a framework
                    cands.append((f, block, n, references(n)))
        out, removed = [], []
        while True:
            dead = [c for c in cands if refs[c[2].name] - c[3][c[2].name] <= 0]
            dead = [c for c in dead if not any(c[0] == r[0] and r[2].lineno <= c[2].lineno
                                               <= r[2].end_lineno for r in [*removed, *dead]
                                               if r[2] is not c[2])]
            if not dead:
                break
            for c in dead:
                refs.subtract(c[3])
                cands.remove(c)
            removed += dead
            for f, block, n, _ in dead:
                kind = "class" if isinstance(n, ast.ClassDef) else "function"
                note = " (only tests use it)" if test_refs[n.name] else ""
                public = self.library and not n.name.startswith("_") \
                    and not any(part.startswith("_") for part in Path(f).with_suffix("").parts)
                label = PUBLIC if public else f"unused {kind}"
                out.append(Finding(label, f, first_line(n), n.end_lineno,
                                   f"{n.name}{note}", False,
                                   None if note or public else removal(block, [n], self.lines[f])))
        return out

    def duplicates(self):
        seen, out = defaultdict(list), []
        for f, tree in self.trees.items():
            if is_test(f):
                continue
            for n in ast.walk(tree):
                if isinstance(n, FUNC):
                    body = n.body[1:] if ast.get_docstring(n, False) is not None else n.body
                    if body and body[-1].end_lineno - body[0].lineno >= 4:
                        key = ast.dump(n.args) + "".join(map(ast.dump, body))
                        seen[key].append((f, n))
        for group in seen.values():
            f0, n0 = group[0]
            for f, n in group[1:]:
                out.append(Finding("duplicate function", f, first_line(n), n.end_lineno,
                                   f"{n.name} is the same as {n0.name} in {f0}:{n0.lineno}"))
        return out

    def orphans(self):
        mentioned = set(self.text_words)
        for tree in self.trees.values():
            for n in ast.walk(tree):
                if isinstance(n, ast.alias):
                    mentioned |= set(n.name.split("."))
                elif isinstance(n, ast.ImportFrom) and n.module:
                    mentioned |= set(n.module.split("."))
                elif isinstance(n, ast.Constant) and isinstance(n.value, str) and len(n.value) < 200:
                    mentioned |= set(WORD.findall(n.value))
        out = []
        for f, src in self.sources.items():
            stem = Path(f).stem
            package = str(Path(f).parent.as_posix()) + "/__init__.py"
            if (stem.startswith("__") or stem in mentioned or is_test(f) or "__main__" in src
                    or package.removeprefix("./") not in self.sources):
                continue  # loose scripts are meant to be run directly
            out.append(Finding("file never imported", f, 1, len(self.lines[f]), stem))
        return out

    def imports(self):
        out = defaultdict(set)
        for f, tree in self.trees.items():
            for n in ast.walk(tree):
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
        data = tomllib.loads((root / "pyproject.toml").read_text("utf-8"))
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
