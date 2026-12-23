"""Estimate each function's time and space complexity without running it.

Loops multiply the cost of their body, calls add the cost of the function they
call, and recursion is solved with the usual recurrences (including the master
theorem). These are estimates: a container is assumed to be a list unless the
code says otherwise, and calls into other packages count as O(1).
"""
import ast
import io
import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from fractions import Fraction

FUNC = (ast.FunctionDef, ast.AsyncFunctionDef)
SCOPES = (*FUNC, ast.ClassDef, ast.Lambda)
NOP = (0, Fraction(0), Fraction(0))
LETTERS = "nmkpqrstuvwxyz"
HASHED = {"set", "dict", "frozenset"}
SEQUENCE = {"list", "tuple", "str", "deque"}
MEMO_DECORATORS = {"cache", "lru_cache", "cached", "memoize", "memoized", "cached_property"}
CONTAINER_HINT = re.compile(r"(^|_)(seen|visited|lookup|index|cache|memo|map|mapping|dict|"
                            r"table|counts?|freq|graph|adj|registry|set)($|_)")
INT_NAMES = {"n", "m", "k", "num", "count", "size", "length", "limit", "steps", "depth",
             "height", "width", "target", "amount", "total", "number"}
ANNOTATION_KINDS = {
    "list": "list", "List": "list", "Sequence": "list", "MutableSequence": "list",
    "tuple": "tuple", "Tuple": "tuple", "str": "str", "bytes": "str",
    "set": "set", "Set": "set", "frozenset": "set", "FrozenSet": "set", "AbstractSet": "set",
    "MutableSet": "set", "dict": "dict", "Dict": "dict", "Mapping": "dict",
    "MutableMapping": "dict", "defaultdict": "dict", "OrderedDict": "dict", "Counter": "dict",
    "deque": "deque", "int": "int", "float": "int",
}
CONSTRUCTOR_KINDS = {
    "list": "list", "sorted": "list", "tuple": "tuple", "set": "set", "frozenset": "set",
    "dict": "dict", "defaultdict": "dict", "OrderedDict": "dict", "Counter": "dict",
    "deque": "deque", "str": "str", "len": "int", "int": "int", "sum": "int",
}
ALLOCATORS = {"list", "tuple", "set", "frozenset", "dict", "Counter", "deque", "bytearray",
              "OrderedDict", "sorted"}
# methods every container has, too common to guess which project class is meant
COMMON_METHODS = {name for t in (list, dict, set, str, bytes, int, object, io.IOBase,
                                  io.BufferedIOBase, io.TextIOBase) for name in dir(t)} | {
    "run", "send", "open", "start", "stop", "put", "set", "next", "visit", "accept", "process",
    "handle", "execute", "call", "apply", "emit", "parse", "load", "dump", "save", "reset",
    "wait", "connect", "acquire", "release", "render", "build", "validate", "compile", "get"}


# -- cost algebra -------------------------------------------------------------
# A term is a product of factors, one per size symbol: (symbol, exp, power, log).
# exp 0 is polynomial, 1 is 2^s and 2 is s!.

def _factors(term):
    return {s: (e, p, l) for s, e, p, l in term}


def _term(factors):
    return tuple(sorted((s, *v) for s, v in factors.items() if v != NOP))


def _tmul(a, b):
    d = _factors(a)
    for s, e, p, l in b:
        e0, p0, l0 = d.get(s, NOP)
        d[s] = (max(e0, e), p0 + p, l0 + l)
    return _term(d)


def _below(a, b):
    """True if term a grows no faster than term b."""
    fb = _factors(b)
    return all(v <= fb.get(s, NOP) for s, v in _factors(a).items())


def _weight(t):
    return (max((f[1] for f in t), default=0), sum(f[2] for f in t), sum(f[3] for f in t))


def _prune(terms):
    keep = {t: w for t, w in terms.items() if not any(u != t and _below(t, u) for u in terms)}
    if len(keep) > 4:
        keep = dict(sorted(keep.items(), key=lambda kv: _weight(kv[0]), reverse=True)[:4])
    return keep


class Cost:
    """A sum of terms. Each term keeps the lines that explain where it came from."""
    __slots__ = ("terms",)

    def __init__(self, terms=None):
        self.terms = {(): ()} if terms is None else terms

    @classmethod
    def of(cls, sym, exp=0, power=1, log=0):
        return cls({_term({sym: (exp, Fraction(power), Fraction(log))}): ()})

    def __add__(self, other):
        terms = dict(self.terms)
        for t, w in other.terms.items():
            if t not in terms or (w and not terms[t]):
                terms[t] = w
        return Cost(_prune(terms))

    def __mul__(self, other):
        terms = {}
        for a, wa in self.terms.items():
            for b, wb in other.terms.items():
                terms.setdefault(_tmul(a, b), (wa + wb)[:6])
        return Cost(_prune(terms))

    def because(self, line, text):
        return Cost({t: ((line, text), *w)[:6] if t else w for t, w in self.terms.items()})

    @property
    def constant(self):
        return all(not t for t in self.terms)

    def symbols(self):
        return [s for t in self.terms for s, *_ in t]

    def log(self):
        out = {}
        for t, w in self.terms.items():
            if t:
                s, e, p, _ = max(t, key=lambda f: (f[1], f[2]))
                out.setdefault(_term({s: (0, Fraction(1), Fraction(0)) if e else
                                      (0, Fraction(0), Fraction(1))}), w)
        return Cost(_prune(out)) if out else Cost()

    def power(self, k):
        k = Fraction(k)
        return Cost(_prune({_term({s: (e, p * k, l * k) for s, e, p, l in t}): w
                            for t, w in self.terms.items()}))

    def grow(self, kind):
        """2^self (kind 1) or self! (kind 2)."""
        out = {}
        for t, w in self.terms.items():
            if t:
                out.setdefault(_term({s: (max(e, kind), Fraction(0), Fraction(0))
                                      for s, e, *_ in t}), w)
        return Cost(_prune(out)) if out else Cost()

    def degree(self, sym):
        """Highest (power, log) of `sym` among the terms."""
        return max(((p, l) for t in self.terms for s, e, p, l in t if s == sym and not e),
                   default=(Fraction(0), Fraction(0)))

    def dominant(self):
        return max(self.terms.items(), key=lambda kv: _weight(kv[0]), default=((), ()))

    def rank(self):
        return _weight(self.dominant()[0])


def subst(cost, mapping):
    """Replace size symbols (a callee's parameters) with the caller's sizes."""
    out = None
    for t, w in cost.terms.items():
        c = Cost({(): w})
        for s, e, p, l in t:
            if s not in mapping:
                c = c * Cost({((s, e, p, l),): ()})
                continue
            m, part = mapping[s], Cost()
            if e:
                part = part * m.grow(e)
            if p:
                part = part * m.power(p)
            if l:
                part = part * m.log().power(l)
            c = c * part
        out = c if out is None else out + c
    return out or Cost()


def _num(x):
    return str(x.numerator) if x.denominator == 1 else f"{float(x):.2g}"


def _order(name):
    return (LETTERS.find(name) if name in LETTERS else 99, name)


def _show_term(t, names):
    if not t:
        return "1"
    poly, grow, logs = [], [], []
    for s, e, p, l in sorted(t, key=lambda f: _order(names.get(f[0], f[0]))):
        n = names.get(s, s)
        if e:
            grow.append(f"{n}!" if e == 2 else f"2^{n}")
        if p == 1:
            poly.append(n)
        elif p == Fraction(1, 2):
            poly.append(f"sqrt({n})")
        elif p:
            poly.append(f"{n}^{_num(p)}")
        if l:
            logs.append(f"log {n}" if l == 1 else f"log^{_num(l)} {n}")
    head = "*".join(poly + grow)
    return " ".join(([head] if head else []) + logs)


def show(cost, names=None):
    names = names or {}
    terms = sorted(cost.terms, key=lambda t: (tuple(-x for x in _weight(t)),
                                              sorted(_order(names.get(f[0], f[0])) for f in t)))
    text = " + ".join(_show_term(t, names) for t in terms[:2])
    return f"O({text}{' + ...' if len(terms) > 2 else ''})"


# -- small AST helpers ----------------------------------------------------------

def _text(node, width=40):
    try:
        s = ast.unparse(node)
    except Exception:  # noqa: BLE001 - unparse can fail on odd nodes
        s = type(node).__name__
    return s if len(s) <= width else s[:width - 3] + "..."


def _walk(nodes):
    """ast.walk over statements, not entering nested functions or classes."""
    stack = list(nodes)
    while stack:
        n = stack.pop()
        yield n
        if not isinstance(n, SCOPES):
            stack.extend(ast.iter_child_nodes(n))


def _whole(node):
    """The value of a literal whole number like `2`, or None for anything else."""
    if isinstance(node, ast.Constant) and type(node.value) is int and node.value >= 0:
        return node.value
    return None


def _name(node):
    return node.id if isinstance(node, ast.Name) else node.attr if isinstance(
        node, ast.Attribute) else None


def _deco_names(node):
    out = set()
    for d in node.decorator_list:
        d = d.func if isinstance(d, ast.Call) else d
        out.add(_name(d))
    return out


def _annotation_kind(a):
    if a is None:
        return None
    if isinstance(a, ast.Constant) and isinstance(a.value, str):
        try:
            a = ast.parse(a.value, mode="eval").body
        except SyntaxError:
            return None
    if isinstance(a, ast.BinOp):  # list[int] | None
        return _annotation_kind(a.left) or _annotation_kind(a.right)
    if isinstance(a, ast.Subscript):
        if _name(a.value) == "Optional":
            return _annotation_kind(a.slice)
        a = a.value
    return ANNOTATION_KINDS.get(_name(a))


def _name_kind(name):
    if name in INT_NAMES or re.fullmatch(r"(n|num|max|min)_\w+|\w+_(count|size|len|num)", name):
        return "int"
    if CONTAINER_HINT.search(name):
        return "dict"
    return None


def _ends(body):
    return bool(body) and isinstance(body[-1], (ast.Return, ast.Raise, ast.Continue, ast.Break))


def _is_midpoint(v):
    """(lo + hi) // 2, lo + (hi - lo) // 2, (lo + hi) >> 1"""
    if isinstance(v, ast.BinOp) and isinstance(v.op, (ast.FloorDiv, ast.RShift, ast.Div)):
        return isinstance(v.left, ast.BinOp) and isinstance(v.left.op, (ast.Add, ast.Sub))
    if isinstance(v, ast.BinOp) and isinstance(v.op, ast.Add):
        return _is_midpoint(v.right) or _is_midpoint(v.left)
    return isinstance(v, ast.Call) and _name(v.func) == "int" and v.args and \
        isinstance(v.args[0], ast.BinOp) and isinstance(v.args[0].op, ast.Div)


def cyclomatic(node):
    """McCabe complexity: 1 + the number of places the code can branch."""
    n = 1
    for c in _walk(node.body):
        if isinstance(c, (ast.If, ast.IfExp, ast.For, ast.AsyncFor, ast.While,
                          ast.ExceptHandler, ast.Assert, ast.match_case)):
            n += 1
        elif isinstance(c, ast.BoolOp):
            n += len(c.values) - 1
        elif isinstance(c, ast.comprehension):
            n += 1 + len(c.ifs)
    return n


def nesting(node):
    def depth(stmts):
        best = 0
        for s in stmts:
            inner = [getattr(s, f, []) for f in ("body", "orelse", "finalbody")]
            inner += [h.body for h in getattr(s, "handlers", [])]
            inner += [c.body for c in getattr(s, "cases", [])]
            if isinstance(s, SCOPES):
                continue
            nested = max((depth(b) for b in inner if b), default=0)
            best = max(best, nested + (1 if isinstance(s, (
                ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Try,
                ast.Match)) else 0))
        return best
    return depth(node.body)


# -- functions and how to find them -----------------------------------------------

@dataclass
class Func:
    name: str
    file: str
    module: str
    node: ast.AST
    cls: str | None = None
    parent: "Func | None" = None
    params: list = field(default_factory=list)
    self_name: str | None = None
    nested: dict = field(default_factory=dict)
    outer: dict = field(default_factory=dict)  # enclosing function's variables
    time: Cost | None = None
    space: Cost | None = None
    desc: dict = field(default_factory=dict)
    assumptions: list = field(default_factory=list)
    notes: list = field(default_factory=list)  # (line, end, message)
    recursion: str = ""
    amortized: bool = False
    state: int = 0  # 0 not analysed, 1 in progress, 2 done
    failed: str = ""  # why the analysis couldn't follow it, if it couldn't
    calls: dict = field(default_factory=dict)  # id(callee) -> (callee, only guessed by name)

    @property
    def line(self):
        return min([self.node.lineno] + [d.lineno for d in self.node.decorator_list])

    @property
    def confidence(self):
        n = len(self.assumptions)
        return "high" if n == 0 else "medium" if n <= 2 else "low"


def _module(file):
    parts = file[:-3].split("/")
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


class Analyzer:
    def __init__(self, trees):
        self.funcs, self.top, self.classes = [], {}, {}
        self.imports, self.modules = {}, {}
        self.by_method = defaultdict(list)
        for file, tree in trees.items():
            mod = _module(file)
            self.modules[mod] = file
            self.top[mod], self.classes[mod] = {}, {}
            self.imports[file] = self._imports(file, mod, tree)
            for n in tree.body:
                if isinstance(n, FUNC):
                    self.top[mod][n.name] = self._add(file, mod, n)
                elif isinstance(n, ast.ClassDef):
                    self._class(file, mod, n)

    def _class(self, file, mod, node, outer=""):
        name = f"{outer}{node.name}"
        methods = {}
        self.classes[mod][name] = {"methods": methods, "bases": [_name(b) for b in node.bases]}
        for n in node.body:
            if isinstance(n, FUNC):
                methods[n.name] = f = self._add(file, mod, n, name)
                self.by_method[n.name].append(f)
            elif isinstance(n, ast.ClassDef):
                self._class(file, mod, n, f"{name}.")

    def _add(self, file, mod, node, cls=None, parent=None):
        prefix = f"{parent.name}." if parent else f"{cls}." if cls else ""
        fn = Func(prefix + node.name, file, mod, node, cls, parent)
        a = node.args
        params = [x.arg for x in a.posonlyargs + a.args]
        if cls and not parent and params and "staticmethod" not in _deco_names(node):
            fn.self_name = params.pop(0)
        fn.params = params + [x.arg for x in a.kwonlyargs]
        self.funcs.append(fn)
        for n in _walk(node.body):
            if isinstance(n, FUNC):
                fn.nested[n.name] = self._add(file, mod, n, cls, fn)
        return fn

    def _imports(self, file, mod, tree):
        out = {}
        package = mod if file.endswith("__init__.py") else mod.rpartition(".")[0]
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                for a in n.names:
                    out[a.asname or a.name.split(".")[0]] = (a.name if a.asname else
                                                             a.name.split(".")[0], None)
            elif isinstance(n, ast.ImportFrom):
                base = n.module or ""
                if n.level:
                    up = package.split(".") if package else []
                    up = up[:len(up) - n.level + 1] if n.level > 1 else up
                    base = ".".join(up + ([n.module] if n.module else []))
                for a in n.names:
                    out[a.asname or a.name] = (base, a.name)
        return out

    def _find_module(self, name):
        if name in self.top:
            return name
        hits = [m for m in self.top if m.endswith("." + name)]
        return min(hits, key=len) if hits else None

    def _lookup(self, module, name):
        """A function, or a class's __init__, called `name` in `module`."""
        mod = self._find_module(module) if module else None
        if mod is None:
            return None
        if name in self.top[mod]:
            return self.top[mod][name]
        if name in self.classes[mod]:
            return self._method(mod, name, "__init__")
        return None

    def _method(self, mod, cls, name, seen=()):
        info = self.classes.get(mod, {}).get(cls)
        if not info or cls in seen:
            return None
        if name in info["methods"]:
            return info["methods"][name]
        for base in info["bases"]:
            if base in self.classes[mod]:
                hit = self._method(mod, base, name, (*seen, cls))
                if hit:
                    return hit
        return None

    def resolve(self, fn, call):
        """The project function a call runs, if it can be told; (Func, guessed)."""
        f, mod = call.func, fn.module
        if isinstance(f, ast.Name):
            scope = fn
            while scope:
                if f.id in scope.nested:
                    return scope.nested[f.id], False
                scope = scope.parent
            if f.id in self.top[mod]:
                return self.top[mod][f.id], False
            if f.id in self.classes[mod]:
                return self._method(mod, f.id, "__init__"), False
            imp = self.imports[fn.file].get(f.id)
            return (self._lookup(*imp) if imp and imp[1] else None), False
        if not isinstance(f, ast.Attribute):
            return None, False
        base = f.value
        if isinstance(base, ast.Name):
            if fn.cls and base.id == fn.self_name:
                return self._method(mod, fn.cls, f.attr), False
            if base.id in self.classes[mod]:
                return self._method(mod, base.id, f.attr), False
            imp = self.imports[fn.file].get(base.id)
            if imp:
                module, name = imp
                target = f"{module}.{name}" if name else module
                if self._find_module(target):
                    return self._lookup(target, f.attr), False
                found = self._find_module(module) if name else None
                if found and name in self.classes[found]:
                    return self._method(found, name, f.attr), False
                return None, False
        if isinstance(base, ast.Call) and _name(base.func) == "super" and fn.cls:
            for b in self.classes[mod].get(fn.cls, {}).get("bases", []):
                hit = self._method(mod, b, f.attr) if b else None
                if hit:
                    return hit, False
            return None, False
        hits = self.by_method.get(f.attr, [])
        if len(hits) == 1 and f.attr not in COMMON_METHODS and not f.attr.startswith("__"):
            return hits[0], True
        return None, False

    def summary(self, fn):
        if fn.state == 1:
            return None  # calls back into a function still being analysed
        if fn.state == 0:
            fn.state = 1
            try:
                Walk(self, fn).run()
            except Exception as e:  # noqa: BLE001 - one odd function shouldn't stop the rest
                fn.failed = f"{type(e).__name__}: {e}"
                fn.time, fn.space, fn.notes, fn.calls = Cost(), Cost(), [], {}
                fn.assumptions = [f"codebroom couldn't follow this function ({fn.failed})"]
            fn.state = 2
        return fn

    def run(self):
        for fn in self.funcs:
            self.summary(fn)
        return self.funcs


# -- walking one function ----------------------------------------------------------

@dataclass
class Var:
    size: Cost
    kind: str | None = None
    elem: Cost | None = None
    shrink: tuple | None = None  # (how, param): how this value was cut from a parameter
    half: bool = False           # a midpoint, like (lo + hi) // 2
    loops: tuple = ()            # the loop statements it was last assigned inside


def zero():
    return Cost({})


def _three():
    return Cost(), Cost(), zero()


class Walk:
    def __init__(self, an, fn):
        self.an, self.fn = an, fn
        self.grown = {}

    # bookkeeping -------------------------------------------------------------
    def sym(self, key, desc):
        self.fn.desc.setdefault(key, desc)
        return Cost.of(key)

    def note(self, node, message):
        if self.final:
            item = (node.lineno, getattr(node, "end_lineno", node.lineno), message)
            if item not in self.fn.notes:
                self.fn.notes.append(item)

    def assume(self, text):
        if self.final and text not in self.fn.assumptions:
            self.fn.assumptions.append(text)

    def looped(self):
        c = Cost()
        for n in self.loops:
            c = c * n
        return c

    def grew(self, name, amount=None):
        if not self.final and name:
            amount = self.looped() * (amount or Cost())
            self.grown[name] = self.grown.get(name, Cost()) + amount

    def var(self, name):
        return self.env.get(name) or self.fn.outer.get(name)

    # entry point --------------------------------------------------------------
    def run(self):
        fn = self.fn
        fn.notes, fn.assumptions, fn.calls = [], [], {}
        for self.final in (False, True):
            self.learned = dict(self.grown) if self.final else {}
            self.env, self.loops, self.rec = {}, [], []
            self.inside = []  # the for and while statements being walked, outermost first
            self.once, self.loopvars, self.bounded = Cost(), set(), set()
            self.env = self.params()
            self.bounds()
            time, alloc, grow = self.block(fn.node.body)
        time, space = time + self.once, alloc + grow
        if self.rec:
            time, space = self.recursion(time, space)
        fn.time, fn.space = time, space

    def params(self):
        fn, env = self.fn, {}
        a = fn.node.args
        for x in a.posonlyargs + a.args + a.kwonlyargs:
            if x.arg == fn.self_name:
                continue
            kind = _annotation_kind(x.annotation) or _name_kind(x.arg)
            desc = x.arg if kind == "int" else f"len({x.arg})" if kind else f"size of {x.arg}"
            env[x.arg] = Var(self.sym(x.arg, desc) + self.learned.get(x.arg, Cost()), kind)
        for x in (a.vararg, a.kwarg):
            if x:
                env[x.arg] = Var(self.sym(x.arg, f"len({x.arg})"), "tuple")
        return env

    def bounds(self):
        """Index parameters run up to a limit set in the base case: `if i == len(xs)`."""
        for n in _walk(self.fn.node.body):
            if not (isinstance(n, ast.If) and _ends(n.body)):
                continue
            for c in ast.walk(n.test):
                if not isinstance(c, ast.Compare) or len(c.comparators) != 1:
                    continue
                for a, b in ((c.left, c.comparators[0]), (c.comparators[0], c.left)):
                    p = _name(a) if isinstance(a, ast.Name) else None
                    v = self.env.get(p)
                    if v is None or isinstance(b, ast.Name) and b.id in self.env:
                        continue
                    size = self.size(b)
                    if not size.constant and p not in {s for s in size.symbols()}:
                        v.size = size
                        self.bounded.add(p)
                        self.fn.desc.setdefault(p, p)

    # statements -----------------------------------------------------------------
    def block(self, body):
        t, a, g = _three()
        for s in body:
            t2, a2, g2 = self.stmt(s)
            t, a, g = t + t2, a + a2, g + g2
        return t, a, g

    def stmt(self, s):
        if isinstance(s, SCOPES):
            return _three()
        if isinstance(s, (ast.For, ast.AsyncFor)):
            t0, a0, _ = self.expr(s.iter)
            n = self.size(s.iter).because(s.lineno, f"loop over {_text(s.iter)}")
            self.bind(s.target, s.iter)
            self.loops.append(n)
            self.inside.append(s)
            t, a, g = self.block(s.body)
            self.inside.pop()
            self.loops.pop()
            te, ae, ge = self.block(s.orelse)
            return t0 + n * t + te, a0 + a + ae, n * g + ge
        if isinstance(s, ast.While):
            n = self.while_runs(s)
            tc, ac, _ = self.expr(s.test)
            self.loops.append(n)
            self.inside.append(s)
            t, a, g = self.block(s.body)
            tc2, _, _ = self.expr(s.test)
            self.inside.pop()
            self.loops.pop()
            te, ae, ge = self.block(s.orelse)
            return n * (t + tc2) + tc + te, a + ac + ae, n * g + ge
        if isinstance(s, ast.If):
            tc, ac, gc = self.expr(s.test)
            t1, a1, g1 = self.block(s.body)
            t2, a2, g2 = self.block(s.orelse)
            return tc + t1 + t2, ac + a1 + a2, gc + g1 + g2
        if isinstance(s, (ast.With, ast.AsyncWith)):
            t, a, g = _three()
            for item in s.items:
                t2, a2, g2 = self.expr(item.context_expr)
                t, a, g = t + t2, a + a2, g + g2
            t2, a2, g2 = self.block(s.body)
            return t + t2, a + a2, g + g2
        if isinstance(s, (ast.Try, getattr(ast, "TryStar", ast.Try))):
            parts = [s.body, s.orelse, s.finalbody] + [h.body for h in s.handlers]
            t, a, g = _three()
            for p in parts:
                t2, a2, g2 = self.block(p)
                t, a, g = t + t2, a + a2, g + g2
            return t, a, g
        if isinstance(s, ast.Match):
            t, a, g = self.expr(s.subject)
            for case in s.cases:
                t2, a2, g2 = self.block(case.body)
                t3, _, _ = self.expr(case.guard)
                t, a, g = t + t2 + t3, a + a2, g + g2
            return t, a, g
        if isinstance(s, ast.Assign):
            t, a, g = self.expr(s.value)
            for target in s.targets:
                self.assign(target, s.value)
            return t, a, g
        if isinstance(s, ast.AnnAssign):
            t, a, g = self.expr(s.value)
            if s.value is not None:
                self.assign(s.target, s.value, _annotation_kind(s.annotation))
            return t, a, g
        if isinstance(s, ast.AugAssign):
            return self.augassign(s)
        t, a, g = _three()
        for c in ast.iter_child_nodes(s):
            if isinstance(c, ast.expr):
                t2, a2, g2 = self.expr(c)
                t, a, g = t + t2, a + a2, g + g2
        return t, a, g

    def augassign(self, s):
        t, a, g = self.expr(s.value)
        name = _name(s.target) if isinstance(s.target, ast.Name) else None
        v = self.var(name) if name else None
        if isinstance(s.op, ast.Add) and v and v.kind in ("list", "str"):
            here = self.here()
            afresh = here and v.loops[:len(here)] == here  # set again each time round
            if v.kind == "str" and self.loops and name not in self.loopvars and not afresh:
                self.note(s, f"`{name} += ...` in a loop copies the string each time and can be "
                             f"O(n^2). Collect the parts in a list and `''.join()` them once.")
            add = self.size(s.value)
            self.grew(name, add)
            g = g + add
        if isinstance(s.target, ast.Subscript):
            self.grew(_name(s.target.value) if isinstance(s.target.value, ast.Name) else None)
        return t, a, g

    def assign(self, target, value, kind=None):
        if isinstance(target, (ast.Tuple, ast.List)):
            vals = value.elts if isinstance(value, (ast.Tuple, ast.List)) and \
                len(value.elts) == len(target.elts) else [None] * len(target.elts)
            for t, v in zip(target.elts, vals):
                if v is not None:
                    self.assign(t, v)
                elif isinstance(t, ast.Name):
                    self.env[t.id] = Var(self.sym(t.id, f"size of {t.id}"), loops=self.here())
            return
        if isinstance(target, ast.Subscript):
            base = target.value
            if isinstance(base, ast.Name):
                self.grew(base.id)
            return
        if not isinstance(target, ast.Name):
            return
        name = target.id
        if isinstance(value, ast.Name) and self.var(value.id):
            old = self.var(value.id)
            self.env[name] = Var(old.size, old.kind, old.elem, old.shrink, old.half, self.here())
            return
        size = self.size(value) + self.learned.get(name, Cost())
        half = _is_midpoint(value) or isinstance(value, ast.BinOp) and isinstance(
            value.op, (ast.FloorDiv, ast.RShift))
        self.env[name] = Var(size, kind or self.kind(value), self.elem(value),
                             self.cut(value), half, self.here())

    def here(self):
        return tuple(map(id, self.inside))

    def bind(self, target, it):
        """Variables set by `for target in it`."""
        if isinstance(target, ast.Name):
            if isinstance(it, ast.Call) and _name(it.func) == "range":
                self.env[target.id] = Var(self.size(it), "int")
            else:
                self.env[target.id] = Var(self.elem(it) or Cost(), None,
                                          shrink=self.cut_elem(it))
            self.loopvars.add(target.id)
            return
        if not isinstance(target, (ast.Tuple, ast.List)):
            return
        fname = _name(it.func) if isinstance(it, ast.Call) else None
        elts = target.elts
        if fname == "enumerate" and len(elts) == 2 and it.args:
            self.bind(elts[0], ast.Call(ast.Name("range"), [it.args[0]], []))
            self.bind(elts[1], it.args[0])
        elif fname == "zip":
            for t, a in zip(elts, it.args):
                self.bind(t, a)
        elif fname == "items" and len(elts) == 2:
            recv = it.func.value
            for t in elts:
                self.bind(t, recv)
        else:
            for t in elts:
                if isinstance(t, ast.Name):
                    self.env[t.id] = Var(self.elem(it) or Cost())
                    self.loopvars.add(t.id)

    # what values are -------------------------------------------------------------
    def kind(self, e):
        if isinstance(e, (ast.List, ast.ListComp)):
            return "list"
        if isinstance(e, (ast.Set, ast.SetComp)):
            return "set"
        if isinstance(e, (ast.Dict, ast.DictComp)):
            return "dict"
        if isinstance(e, ast.Tuple):
            return "tuple"
        if isinstance(e, ast.JoinedStr) or isinstance(e, ast.Constant) and isinstance(e.value, str):
            return "str"
        if isinstance(e, ast.Constant) and isinstance(e.value, (int, float)):
            return "int"
        if isinstance(e, ast.Call):
            f = _name(e.func)
            if f in CONSTRUCTOR_KINDS:
                return CONSTRUCTOR_KINDS[f]
            if f in ("split", "splitlines", "readlines", "findall"):
                return "list"
            if f in ("join", "lower", "upper", "strip", "replace", "format", "read"):
                return "str"
        if isinstance(e, ast.BinOp):
            left, right = self.kind(e.left), self.kind(e.right)
            if isinstance(e.op, ast.Mult) and "list" in (left, right):
                return "list"
            return left if left == right else left or right
        if isinstance(e, ast.Subscript) and isinstance(e.slice, ast.Slice):
            return self.kind(e.value)
        if isinstance(e, ast.Name):
            v = self.var(e.id)
            return v.kind if v else _name_kind(e.id)
        if isinstance(e, ast.Attribute):
            return _name_kind(e.attr)
        return None

    def elem(self, e):
        """Size of one item of the collection `e`."""
        if isinstance(e, ast.Name):
            v = self.var(e.id)
            if v and v.elem is not None:
                return v.elem
        if isinstance(e, ast.Call) and _name(e.func) in (
                "sorted", "list", "reversed", "set", "tuple", "iter") and e.args:
            return self.elem(e.args[0])
        if isinstance(e, ast.Call) and _name(e.func) in ("values", "keys") and \
                isinstance(e.func, ast.Attribute):
            return self.elem(e.func.value)
        if isinstance(e, ast.Subscript) and isinstance(e.slice, ast.Slice):
            return self.elem(e.value)
        if isinstance(e, (ast.ListComp, ast.SetComp, ast.GeneratorExp)):
            return self.size(e.elt) if isinstance(e.elt, (ast.List, ast.ListComp)) else None
        if isinstance(e, (ast.Constant, ast.List, ast.Tuple, ast.Set, ast.Dict)):
            return Cost()
        if isinstance(e, ast.Call) and _name(e.func) in ("range", "enumerate", "zip", "len"):
            return Cost()
        if isinstance(e, (ast.Name, ast.Attribute)) and _name(e).isupper():
            return Cost()  # items of a constant table
        key = f"{_text(e, 30)}[*]"
        return self.sym(key, f"size of an item of {_text(e, 30)}")

    def size(self, e):
        """How big a value is: its length, or its magnitude for numbers."""
        if e is None or isinstance(e, ast.Constant):
            return Cost()
        if isinstance(e, ast.Name):
            v = self.var(e.id)
            if v:
                return v.size
            if e.id.isupper() or e.id in ("True", "False", "None"):
                return Cost()
            return self.sym(e.id, f"size of {e.id}")
        if isinstance(e, ast.Attribute):
            if e.attr.isupper():
                return Cost()  # a constant, like self.MAX_SIZE
            t = _text(e, 30)
            return self.sym(t, t if _name_kind(e.attr) == "int" else f"len({t})")
        if isinstance(e, ast.Starred):
            return self.size(e.value)
        if isinstance(e, ast.Call):
            return self.call_size(e)
        if isinstance(e, ast.BinOp):
            left, right = self.size(e.left), self.size(e.right)
            op = e.op
            if isinstance(op, (ast.Add, ast.Sub, ast.BitOr, ast.BitAnd, ast.BitXor)):
                return left + right
            if isinstance(op, ast.Mult):
                return left * right
            if isinstance(op, ast.Pow):
                if isinstance(e.right, ast.Constant) and isinstance(e.right.value, (int, float)) \
                        and math.isfinite(e.right.value):
                    return left.power(Fraction(e.right.value).limit_denominator(8))
                return right.grow(1) if left.constant else left
            if isinstance(op, ast.LShift):
                return right.grow(1) if not right.constant else left
            if isinstance(op, ast.Mod):
                return right if not right.constant else left
            return left
        if isinstance(e, ast.UnaryOp):
            return self.size(e.operand)
        if isinstance(e, ast.Subscript):
            if isinstance(e.slice, ast.Slice):
                return self.size(e.value)
            return self.elem(e.value) or Cost()
        if isinstance(e, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            n = Cost()
            saved = dict(self.env)
            for g in e.generators:
                n = n * self.size(g.iter)
                self.bind(g.target, g.iter)
            self.env = saved
            return n
        if isinstance(e, (ast.List, ast.Tuple, ast.Set)):
            n = Cost()
            for x in e.elts:
                if isinstance(x, ast.Starred):
                    n = n + self.size(x.value)
            return n
        if isinstance(e, ast.IfExp):
            return self.size(e.body) + self.size(e.orelse)
        if isinstance(e, ast.BoolOp):
            n = Cost()
            for v in e.values:
                n = n + self.size(v)
            return n
        if isinstance(e, (ast.JoinedStr, ast.Dict, ast.Compare, ast.Lambda)):
            return Cost()
        t = _text(e, 30)
        return self.sym(t, f"size of {t}")

    def call_size(self, e):
        f, args = _name(e.func), e.args
        recv = e.func.value if isinstance(e.func, ast.Attribute) else None
        if f == "range" and args:
            return self.size(args[1] if len(args) > 1 else args[0])
        if f in ("bin", "hex", "oct") and args or f in ("str", "repr", "format") and args and \
                self.kind(args[0]) == "int":
            return self.size(args[0]).log()  # a number has as many digits as its log
        if f in ("len", "sorted", "list", "set", "tuple", "frozenset", "reversed", "enumerate",
                 "iter", "dict", "Counter", "deque", "abs", "int", "float", "zip", "str",
                 "bytearray", "OrderedDict") and args:
            return self.size(args[0])
        if f in ("map", "filter") and len(args) > 1:
            return self.size(args[1])
        if recv is not None and f in ("items", "keys", "values", "copy", "split", "splitlines",
                                      "lower", "upper", "strip", "replace", "encode", "decode"):
            return self.size(recv)
        if f == "combinations" and len(args) == 2 and _whole(args[1]) is not None:
            return self.size(args[0]).power(_whole(args[1]))
        if f == "permutations" and args:
            if len(args) == 2 and _whole(args[1]) is not None:
                return self.size(args[0]).power(_whole(args[1]))
            return self.size(args[0]).grow(2)
        if f == "product" and args:
            n = Cost()
            for a in args:
                n = n * self.size(a)
            for kw in e.keywords:
                if kw.arg == "repeat" and _whole(kw.value) is not None:
                    n = n.power(_whole(kw.value))
            return n
        if f == "chain":
            n = Cost()
            for a in args:
                n = n + self.size(a)
            return n
        if args or e.keywords:
            n = Cost()
            for a in [*args, *(k.value for k in e.keywords)]:
                n = n + self.size(a)
            return n
        t = _text(e, 30)
        return self.sym(t, f"size of {t}")

    def cut(self, e):
        """How `e` was cut from a parameter: ('sub', p), ('div', p), ('struct', p)."""
        params = set(self.fn.params)
        if isinstance(e, ast.Name):
            v = self.var(e.id)
            if e.id in params:
                return ("same", e.id)
            return v.shrink if v else None
        if isinstance(e, ast.BinOp) and isinstance(e.left, ast.Name):
            base = self.cut(e.left)
            left = self.var(e.left.id)
            if left and left.half and not base:
                return ("div", e.left.id)
            if base and base[0] == "same":
                if isinstance(e.op, (ast.FloorDiv, ast.Div, ast.RShift)):
                    return ("div", base[1])
                right = self.var(e.right.id) if isinstance(e.right, ast.Name) else None
                if isinstance(e.op, ast.Sub) and (right and right.half or isinstance(
                        e.right, ast.BinOp) and isinstance(e.right.op, (ast.FloorDiv,
                                                                         ast.RShift))):
                    return ("div", base[1])  # w - w // 2
                if isinstance(e.op, ast.Sub) and isinstance(e.right, ast.Constant):
                    return ("sub", base[1])
                if isinstance(e.op, ast.Add) and isinstance(e.right, ast.Constant):
                    return ("up", base[1])  # only shrinks the work if a base case bounds it
                return None  # n - k for some k we can't size: can't tell how much it shrinks
            return base and (base[0] if base[0] != "same" else "sub", base[1])
        if isinstance(e, ast.BinOp):  # xs[:i] + xs[i + 1:]
            return self.cut(e.left) or self.cut(e.right)
        if isinstance(e, ast.Subscript):
            base = self.cut(e.value)
            if not base:
                return None
            if isinstance(e.slice, ast.Slice):
                bounds = [b for b in (e.slice.lower, e.slice.upper) if b is not None]
                halves = any(_is_midpoint(b) or isinstance(b, ast.BinOp) and isinstance(
                    b.op, (ast.FloorDiv, ast.RShift)) or isinstance(b, ast.Name) and getattr(
                    self.var(b.id), "half", False) for b in bounds)
                return ("div" if halves else "sub", base[1])
            return ("struct", base[1])
        if isinstance(e, ast.Attribute):
            base = self.cut(e.value)
            return ("struct", base[1]) if base else None
        if isinstance(e, (ast.ListComp, ast.GeneratorExp)) and e.generators:
            g = e.generators[0]
            base = self.cut(g.iter)
            if base:
                return ("part" if g.ifs else "sub", base[1])
        if isinstance(e, ast.Call) and e.args and _name(e.func) in ("list", "sorted", "tuple"):
            return self.cut(e.args[0])
        return None

    def cut_elem(self, it):
        base = self.cut(it)
        return ("struct", base[1]) if base else None

    # expressions ------------------------------------------------------------------
    def expr(self, e):
        if e is None or isinstance(e, ast.Lambda):
            return _three()
        if isinstance(e, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            return self.comp(e)
        t, a, g = _three()
        for c in ast.iter_child_nodes(e):
            if isinstance(c, ast.keyword):
                c = c.value
            if isinstance(c, ast.expr):
                t2, a2, g2 = self.expr(c)
                t, a, g = t + t2, a + a2, g + g2
        if isinstance(e, ast.Call):
            t2, a2, g2 = self.call(e)
            t, a, g = t + t2, a + a2, g + g2
        elif isinstance(e, ast.Compare):
            for op, right in zip(e.ops, e.comparators):
                if isinstance(op, (ast.In, ast.NotIn)):
                    t = t + self.member(e, right)
        elif isinstance(e, ast.Subscript) and isinstance(e.value, ast.Call) and \
                _name(e.value.func) == "sorted" and len(e.value.args) == 1 and \
                _text(e.slice) in ("0", "-1"):
            better = "min" if _text(e.slice) == "0" else "max"
            self.note(e, f"`{_text(e, 50)}` sorts everything to get one item: O(n log n). "
                         f"`{better}()` finds it in O(n).")
        elif isinstance(e, ast.Subscript) and isinstance(e.slice, ast.Slice) and \
                isinstance(e.ctx, ast.Load):
            n = self.size(e.value).because(e.lineno, f"`{_text(e)}` copies a slice")
            t, a = t + n, a + n
        elif isinstance(e, ast.BinOp) and isinstance(e.op, ast.Mult):
            if self.kind(e.left) == "list" or self.kind(e.right) == "list":
                n = self.size(e).because(e.lineno, f"`{_text(e)}` builds a list")
                t, a = t + n, a + n
        elif isinstance(e, ast.BinOp) and isinstance(e.op, ast.Add):
            if self.kind(e.left) == "list" and self.kind(e.right) == "list":
                n = self.size(e).because(e.lineno, f"`{_text(e)}` copies both lists")
                t, a = t + n, a + n
        return t, a, g

    def comp(self, e):
        saved, saved_loops = dict(self.env), len(self.loops)
        n, t, a = Cost(), Cost(), Cost()
        for gen in e.generators:
            t2, a2, _ = self.expr(gen.iter)
            t, a = t + n * t2, a + a2
            size = self.size(gen.iter).because(e.lineno, f"loop over {_text(gen.iter)}")
            self.bind(gen.target, gen.iter)
            n = n * size
            self.loops.append(size)
            for cond in gen.ifs:
                t2, a2, _ = self.expr(cond)
                t, a = t + n * t2, a + a2
        for x in ([e.key, e.value] if isinstance(e, ast.DictComp) else [e.elt]):
            t2, a2, _ = self.expr(x)
            # items of a list/set/dict comprehension are kept, so their memory adds up
            t, a = t + n * t2, a + (a2 if isinstance(e, ast.GeneratorExp) else n * a2)
        del self.loops[saved_loops:]
        self.env = saved
        return t, a, zero()

    def member(self, compare, right):
        kind = self.kind(right)
        if kind in HASHED or kind == "dict":
            return Cost()
        n = self.size(right)
        if n.constant:
            return n
        what = _text(right, 30)
        if kind is None:
            self.assume(f"`in {what}` is O(n), assuming {what} is a list "
                        f"(O(1) if it is a set or dict)")
        elif self.loops and kind == "list" and isinstance(right, (ast.Name, ast.Attribute)):
            self.note(compare, f"`{_text(compare, 50)}` scans the list {what} each time: "
                               f"O(n) per check inside a loop. A set makes each check O(1).")
        return n.because(compare.lineno, f"`{_text(compare)}` scans {what}")

    def call(self, c):
        target, guessed = self.an.resolve(self.fn, c)
        if guessed and target is not None and (target is self.fn or target.cls == self.fn.cls):
            target = None  # obj.method() on some other object: not a call we can pin down
        if target is not None and self.final:
            known = self.fn.calls.get(id(target))
            self.fn.calls[id(target)] = (target, guessed and (known is None or known[1]))
        if target is self.fn:
            self.rec.append((c, bool(self.loops)))
            return _three()
        if target is not None:
            return self.apply(target, c, guessed)
        return self.builtin(c)

    def apply(self, target, c, guessed):
        if target.state == 0 and target.parent is not None:
            target.outer = {**self.fn.outer, **self.env}
            for k, v in self.fn.desc.items():
                target.desc.setdefault(k, v)
        done = self.an.summary(target)
        if done is not None and done.failed:
            self.assume(f"codebroom couldn't follow {target.name}, so its cost isn't counted")
            return _three()
        if done is None:
            self.assume(f"{self.fn.name} and {target.name} call each other; "
                        "the cycle is counted once")
            return _three()
        if guessed:
            self.assume(f"`{_text(c.func)}` is taken to be {target.name}")
        mapping = {}
        for p, arg in zip(target.params, c.args):
            if isinstance(arg, ast.Starred):
                break
            mapping[p] = self.size(arg)
        for kw in c.keywords:
            if kw.arg in target.params:
                mapping[kw.arg] = self.size(kw.value)
        for p in target.params:
            mapping.setdefault(p, Cost())
        for k, v in target.desc.items():
            if k not in target.params:
                self.fn.desc.setdefault(k, v)
        for text in target.assumptions:
            self.assume(text)
        time = subst(target.time, mapping)
        if not time.constant:
            time = time.because(c.lineno, f"calls {target.name}()")
        space = subst(target.space, mapping)
        if target.amortized:
            self.once = self.once + time
            time = Cost()
        return time, space, zero()

    def builtin(self, c):
        f, args = _name(c.func), c.args
        recv = c.func.value if isinstance(c.func, ast.Attribute) else None
        line, t, a, g = c.lineno, Cost(), Cost(), zero()

        def n(x, why):
            return self.size(x).because(line, why)

        if recv is None:
            if f == "sorted" and args:
                s = self.size(args[0])
                t = (s * s.log()).because(line, f"sorted() on {_text(args[0])}")
                a = s
            elif f == "sum" and len(args) == 2 and self.kind(args[1]) == "list":
                s = self.size(args[0])
                t = a = (s * s).because(line, "sum() of lists copies the total each step")
                self.note(c, f"`{_text(c, 50)}` re-copies the growing list at every step: "
                             "O(n^2). Use `list(itertools.chain.from_iterable(...))`.")
            elif f in ("sum", "min", "max", "any", "all", "list", "tuple", "set", "frozenset",
                       "dict", "Counter", "deque", "bytearray", "OrderedDict") and len(args) == 1:
                t = n(args[0], f"{f}() goes through {_text(args[0])}")
                if f in ALLOCATORS:
                    a = self.size(args[0])
            elif f in ("heappush", "heappop", "heappushpop", "heapreplace") and args:
                t = self.size(args[0]).log().because(line, f"{f}() on a heap")
                if f == "heappush" and isinstance(args[0], ast.Name):
                    self.grew(args[0].id)
                    g = Cost()
            elif f == "heapify" and args:
                t = n(args[0], "heapify()")
            elif f in ("nlargest", "nsmallest") and len(args) > 1:
                t = (self.size(args[1]) * self.size(args[0]).log()).because(line, f"{f}()")
            elif f in ("bisect", "bisect_left", "bisect_right") and args:
                t = self.size(args[0]).log().because(line, f"{f}() binary search")
            elif f in ("insort", "insort_left", "insort_right") and args:
                t = n(args[0], f"{f}() shifts the list")
                if isinstance(args[0], ast.Name):
                    self.grew(args[0].id)
                    g = Cost()
            elif f in ("deepcopy", "copy", "shuffle") and args:
                t = n(args[0], f"{f}()")
                a = self.size(args[0]) if f != "shuffle" else Cost()
            elif f in ("reduce", "accumulate") and len(args) > 1:
                t = n(args[1], f"{f}() goes through {_text(args[1])}")
            return t, a, g
        kind = self.kind(recv)
        name = _name(recv) if isinstance(recv, ast.Name) else None
        seq = kind in SEQUENCE or kind is None
        if f == "sort":
            s = self.size(recv)
            t = (s * s.log()).because(line, f"{_text(recv)}.sort()")
        elif f in ("count", "index") and seq and kind != "str":
            t = n(recv, f"{_text(recv)}.{f}() scans the list")
            if self.loops and kind == "list" and not self.size(recv).constant:
                self.note(c, f"`{_text(c, 50)}` scans the whole list on every pass of the loop. "
                             + ("A Counter built once gives each count in O(1)." if f == "count"
                                else "A dict from item to position finds it in O(1)."))
        elif f == "remove" and seq:
            t = n(recv, f"{_text(recv)}.remove() scans the list")
        elif f in ("insert", "pop") and seq and args:
            front = isinstance(args[0], ast.Constant) and args[0].value == 0
            if f == "insert" or front:
                t = n(recv, f"{_text(recv)}.{f}({_text(args[0])}) shifts every item")
                if front and self.loops and not self.size(recv).constant:
                    self.note(c, f"`{_text(c, 50)}` shifts every item of the list: O(n) each "
                                 "time. collections.deque does this in O(1) "
                                 "(popleft/appendleft).")
            if f == "insert":
                self.grew(name)
        elif f in ("extend", "update", "union", "intersection", "difference", "issubset",
                   "issuperset", "symmetric_difference", "intersection_update",
                   "difference_update") and args:
            t = n(args[0], f"{_text(recv)}.{f}() goes through {_text(args[0])}")
            if f in ("extend", "update"):
                self.grew(name, self.size(args[0]))
                g = self.size(args[0])
        elif f in ("copy", "reverse") and seq:
            t = n(recv, f"{_text(recv)}.{f}()")
            a = self.size(recv) if f == "copy" else Cost()
        elif f == "join" and args:
            t = a = n(args[0], f"join() over {_text(args[0])}")
        elif f in ("split", "splitlines", "replace", "strip", "lstrip", "rstrip", "lower",
                   "upper", "find", "rfind", "encode", "decode", "casefold", "translate",
                   "title") and kind in ("str", None) and not (
                isinstance(recv, ast.Constant)):
            if kind == "str" or args or f in ("split", "strip", "lower", "upper"):
                t = n(recv, f"{_text(recv)}.{f}() goes through the string")
                if f not in ("find", "rfind"):
                    a = self.size(recv)
        elif f == "most_common":
            s = self.size(recv)
            t = (s * s.log()).because(line, "most_common() sorts the counts")
        elif f in ("append", "add", "appendleft", "setdefault", "put", "push"):
            self.grew(name)
            g = Cost()
        elif isinstance(recv, ast.Name) and recv.id == "re" and len(args) > 1:
            t = n(args[1], f"re.{f}() reads the string")
        elif f in ("dumps", "loads") and args:
            t = n(args[0], f"{f}()")
        elif f in ("heappush", "heappop", "heappushpop", "heapreplace", "heapify", "nlargest",
                   "nsmallest", "bisect", "bisect_left", "bisect_right", "insort", "insort_left",
                   "insort_right", "deepcopy", "shuffle", "reduce"):
            return self.builtin(ast.Call(ast.Name(f), args, c.keywords, lineno=line,
                                         col_offset=c.col_offset, end_lineno=c.end_lineno,
                                         end_col_offset=c.end_col_offset))
        return t, a, g

    # loops whose length isn't written down --------------------------------------
    def while_runs(self, w):
        # their sizes are added up below in the order the names appear: a set's order would
        # change from run to run with Python's hash seed
        order = list(dict.fromkeys(n.id for n in ast.walk(w.test) if isinstance(n, ast.Name)))
        names = set(order)
        mids = {t.id for n in _walk(w.body) if isinstance(n, ast.Assign) and _is_midpoint(n.value)
                for t in n.targets if isinstance(t, ast.Name)}
        mids |= {k for k, v in self.env.items() if v.half}
        how = None
        for n in _walk(w.body):
            if isinstance(n, ast.AugAssign) and _name(n.target) in names:
                op = n.op
                if isinstance(op, (ast.FloorDiv, ast.Div, ast.RShift, ast.Mult, ast.LShift)):
                    how = "log"
                elif isinstance(op, (ast.Add, ast.Sub)) and how is None:
                    how = "step"
            elif isinstance(n, ast.Assign) and any(_name(t) in names for t in n.targets
                                                   if isinstance(t, ast.Name)):
                v = n.value
                target = next(t.id for t in n.targets if isinstance(t, ast.Name) and
                              t.id in names)
                used = {x.id for x in ast.walk(v) if isinstance(x, ast.Name)}
                if used & mids or isinstance(v, ast.BinOp) and isinstance(
                        v.op, (ast.FloorDiv, ast.RShift, ast.Div)) and _name(v.left) == target \
                        and isinstance(v.right, ast.Constant):
                    how = "log"
                elif how is None and (
                        # i = i + 1, node = node.next, x = parent[x], rest = rest[1:]
                        isinstance(v, ast.BinOp) and isinstance(v.op, (ast.Add, ast.Sub)) and
                        target in (_name(v.left), _name(v.right)) and
                        isinstance(v.right if _name(v.left) == target else v.left, ast.Constant)
                        or isinstance(v, (ast.Attribute, ast.Subscript)) and target in used):
                    how = "step"
                    if isinstance(v, ast.Subscript) and isinstance(v.slice, ast.Slice) and \
                            _name(v.value) in names:
                        self.note(n, f"`{_text(n, 50)}` copies what's left on every pass: "
                                     "O(n^2) in total. Keep an index into it instead.")
            elif isinstance(n, ast.Call) and _name(n.func) in ("pop", "popleft", "heappop",
                                                               "popitem", "get") and how is None:
                recv = n.func.value if isinstance(n.func, ast.Attribute) else (
                    n.args[0] if n.args else None)
                if _name(recv) in names:
                    how = "drain"
        if how == "drain":
            n = Cost()
            for name in order:
                n = n + self.size(ast.Name(name))
            roots = [self.size(x.iter) for x in _walk(w.body) if isinstance(x, ast.For)]
            if n.constant or len(self.grown) and any(nm in self.grown for nm in names):
                n = Cost()
                for x in ast.walk(w):
                    if isinstance(x, ast.Subscript) and isinstance(x.value, ast.Name) \
                            and x.value.id in self.fn.params:
                        n = n + self.size(x.value)
                if n.constant and roots:
                    n = roots[0]
            if n.constant:
                return self.unknown(w)
            self.assume(f"the loop on line {w.lineno} takes each item out of "
                        f"{' / '.join(sorted(names))} once")
            return n.because(w.lineno, f"while loop empties {' / '.join(sorted(names))}")
        sqrt = any(isinstance(c, ast.Compare) and isinstance(c.left, ast.BinOp) and (
            isinstance(c.left.op, ast.Mult) and _text(c.left.left) == _text(c.left.right)
            or isinstance(c.left.op, ast.Pow)) for c in ast.walk(w.test))
        base = Cost()
        for name in sorted(names):
            v = self.var(name)
            if v:
                base = base + v.size
        if how is None or base.constant:
            return self.unknown(w)
        stepped = {_name(n.target) for n in _walk(w.body) if isinstance(n, ast.AugAssign)}
        if how == "step" and any(
                isinstance(c, ast.BinOp) and isinstance(c.op, (ast.LShift, ast.RShift, ast.Pow))
                and {x.id for x in ast.walk(c.right) if isinstance(x, ast.Name)} & stepped
                for c in ast.walk(w.test)):
            how = "log"  # while (y << i) >= m: i += 1
        if sqrt:
            return base.power(Fraction(1, 2)).because(w.lineno, "while loop runs to sqrt(n)")
        if how == "log":
            return base.log().because(w.lineno, "while loop halves (or doubles) each pass")
        return base.because(w.lineno, "while loop steps through it")

    def unknown(self, w):
        self.assume(f"can't tell how many times the while loop on line {w.lineno} runs")
        return self.sym(f"while@{w.lineno}",
                        f"times the loop on line {w.lineno} runs").because(
            w.lineno, "while loop of unknown length")

    # recursion -----------------------------------------------------------------------
    def count(self, node):
        """Most recursive calls one run of the function can make."""
        own = 1 if any(node is c for c, _ in self.rec) else 0
        if isinstance(node, SCOPES):
            return 0
        if isinstance(node, ast.IfExp):
            return self.count(node.test) + max(self.count(node.body), self.count(node.orelse))
        if isinstance(node, ast.If):
            return self.count(node.test) + max(self.count_block(node.body),
                                               self.count_block(node.orelse))
        if isinstance(node, (ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith,
                             ast.Try)):
            n = sum(self.count(c) for c in ast.iter_child_nodes(node) if isinstance(c, ast.expr))
            for f in ("body", "orelse", "finalbody"):
                n += self.count_block(getattr(node, f, []))
            n += sum(self.count_block(h.body) for h in getattr(node, "handlers", []))
            return n
        return own + sum(self.count(c) for c in ast.iter_child_nodes(node))

    def count_block(self, stmts):
        total = 0
        for i, s in enumerate(stmts):
            if isinstance(s, ast.If) and _ends(s.body):
                rest = self.count_block(stmts[i + 1:])
                return total + self.count(s.test) + max(self.count_block(s.body),
                                                        rest + self.count_block(s.orelse))
            total += self.count(s)
            if isinstance(s, (ast.Return, ast.Raise)):
                break
        return total

    def shrinks(self, call):
        """How a recursive call shrinks its input: (kind, {param: size}, via loop variable)."""
        kinds, sizes, uses_loopvar = [], {}, False
        args = dict(zip(self.fn.params, call.args))
        args.update({k.arg: k.value for k in call.keywords if k.arg})
        for p, arg in args.items():
            cut = self.cut(arg)
            # go(i + 1) inside `for i in ...`: the loop variable becomes the next start
            top = arg.left if isinstance(arg, ast.BinOp) else arg
            loopvar = top.id if isinstance(top, ast.Name) and top.id in self.loopvars \
                and top.id not in self.fn.params and getattr(self.env.get(top.id), "kind",
                                                             None) == "int" else None
            if loopvar:
                uses_loopvar = True
                cut = ("sub", p)
                sizes[p] = self.env[loopvar].size if loopvar in self.env else Cost.of(p)
            if cut is not None and cut[0] == "up":
                cut = ("sub", cut[1]) if cut[1] in self.bounded else None  # depth + 1
            if cut is None or cut[0] == "same":
                continue
            kinds.append(cut[0])
            if p not in sizes:
                v = self.env.get(cut[1]) or self.env.get(p)
                sizes[p] = v.size if v else Cost.of(p)
        order = ["sub", "part", "struct", "div"]
        kind = min(kinds, key=order.index) if kinds else "other"
        return kind, sizes, uses_loopvar

    def memoized(self):
        fn = self.fn
        if _deco_names(fn.node) & MEMO_DECORATORS:
            return "cache"
        body = fn.node.body
        guards = set()
        for s in body[:6]:
            if isinstance(s, ast.If) and _ends(s.body):
                for c in ast.walk(s.test):
                    if isinstance(c, ast.Compare) and any(isinstance(o, (ast.In, ast.NotIn))
                                                          for o in c.ops):
                        guards |= {_name(x) for x in c.comparators if isinstance(x, ast.Name)}
                    elif isinstance(c, ast.Subscript):
                        root = c
                        while isinstance(root, ast.Subscript):
                            root = root.value
                        if isinstance(root, ast.Name):
                            guards.add(root.id)
        guards.discard(None)
        for n in _walk(body):
            target = None
            if isinstance(n, (ast.Assign, ast.AugAssign)):
                for t in getattr(n, "targets", [getattr(n, "target", None)]):
                    while isinstance(t, ast.Subscript):
                        t = t.value
                    if isinstance(t, ast.Name):
                        target = t.id
            elif isinstance(n, ast.Call) and _name(n.func) in ("add", "append", "update") \
                    and isinstance(n.func, ast.Attribute):
                target = _name(n.func.value)
            if target in guards:
                local = any(isinstance(x, ast.Assign) and any(_name(t) == target for t in x.targets
                                                              if isinstance(t, ast.Name))
                            for x in _walk(body))
                return "visited" if not local else None
        return None

    def recursion(self, time, space):
        fn = self.fn
        a = max(1, self.count_block(fn.node.body))
        in_loop = any(loop for _, loop in self.rec)
        shapes = [self.shrinks(c) for c, _ in self.rec]
        order = ["sub", "other", "part", "struct", "div"]
        kind = min((s[0] for s in shapes), key=order.index)
        sizes = {}
        for _, per_param, _ in shapes:
            for p, c in per_param.items():
                sizes[p] = sizes.get(p, Cost()) + c
        size, states = Cost(), Cost()
        for c in sizes.values():
            size, states = size + c, states * c
        if size.constant:
            states = None
            size = self.sym(f"depth:{fn.name}", f"how deep {fn.name} recurses")
            self.assume(f"can't tell how {fn.name}'s input shrinks when it calls itself")
        line = self.rec[0][0].lineno
        memo = self.memoized()
        name = fn.name.rsplit(".", 1)[-1]
        if memo:
            fn.amortized = True
            fn.recursion = "memoized" if memo == "cache" else "visits each state once"
            states = states or size
            t = (states * time).because(line, f"each distinct input is solved once ({memo})")
            return t, space + states
        if kind == "other" and in_loop:
            kind = "struct"  # for child in children(node): walk(child)
            self.assume(f"can't tell how {fn.name}'s input shrinks; taken to visit each "
                        "item once")
        elif kind == "other" and a > 1:
            kind = "part"
        elif kind == "other":
            self.assume(f"can't tell how {fn.name}'s input shrinks; taken to shrink by one")
        if kind == "struct":
            fn.recursion = "visits each part of the structure once"
            return (size * time).because(line, "recursion visits each node once"), space + size
        if kind == "div":
            return self.divide(a, time, space, size, line, kind, name)
        if kind == "part":
            return self.divide(a, time, space, size, line, kind, name)
        if in_loop:
            _, _, loopvar = next((s for s in shapes if s[0] == kind), shapes[0])
            grow = 1 if loopvar else 2
            fn.recursion = "backtracking: calls itself inside a loop"
            word = "subset" if grow == 1 else "ordering"
            t = size.grow(grow).because(line, f"calls itself inside a loop, once per {word}")
            self.assume(f"{name} explores every {'subset' if grow == 1 else 'ordering'} "
                        "(typical backtracking)")
            return t, space + size
        if a == 1:
            fn.recursion = "calls itself once, on a slightly smaller input"
            t = (size * time).because(line, "calls itself once per level, n levels deep")
            return t, size * space
        word = {2: "twice"}.get(a, f"{a} times")
        fn.recursion = f"calls itself {word} on a slightly smaller input"
        t = (size.grow(1) * time).because(line, f"calls itself {word}, each on a slightly "
                                               "smaller input")
        self.note(self.rec[0][0], f"`{name}` calls itself {word} with only a slightly smaller "
                                  f"input, so the work doubles with each step: O(2^n). Caching "
                                  f"results (@functools.cache) makes it "
                                  f"{show(size * time, {s: 'n' for s in size.symbols()})}.")
        return t, space + size

    def divide(self, a, time, space, size, line, kind, name):
        """Master theorem for T(n) = a T(n/2) + f(n)."""
        fn = self.fn
        b, sym = 2, (size.symbols() or [None])[0]
        d = time.degree(sym)[0] if sym else 0
        c = math.log(a, b) if a > 1 else 0.0
        depth = size.log()
        if abs(c - float(d)) < 1e-9:
            t = time * depth
        elif c > d:
            t = size.power(Fraction(c).limit_denominator(100))
        else:
            t = time
        word = {1: "once", 2: "twice"}.get(a, f"{a} times")
        fn.recursion = f"calls itself {word} on a part of the input"
        t = t.because(line, f"calls itself {word}, each time on about half of the input")
        if kind == "part":
            self.assume(f"{name} splits its input into parts of similar size "
                        "(average case; uneven splits make it O(n^2))")
        return t, space + depth


# -- results ---------------------------------------------------------------------

@dataclass
class Result:
    name: str
    file: str
    line: int
    end: int
    time: str
    space: str
    rank: tuple
    why: list
    legend: dict
    assumptions: list
    confidence: str
    recursion: str
    cyclomatic: int
    nesting: int
    notes: list
    calls: list = field(default_factory=list)  # {"file", "line", "name", "guessed"} per callee


def _names(fn):
    syms = list(dict.fromkeys(s for c in (fn.time, fn.space) for s in c.symbols()))
    order = sorted(syms, key=lambda s: (fn.params.index(s) if s in fn.params else 99,
                                        syms.index(s)))
    names, free = {}, list(LETTERS)
    for s in order:
        if len(s) == 1 and s in free:
            names[s] = s
            free.remove(s)
    for s in order:
        if s not in names:
            names[s] = free.pop(0) if free else s
    return names


def analyze(trees):
    """Estimate every function in {file: ast.Module}."""
    out = []
    for fn in Analyzer(trees).run():
        names = _names(fn)
        time, space = ("?", "?") if fn.failed else (show(fn.time, names), show(fn.space, names))
        letters = set(re.findall(r"\b[a-z]\b", re.sub(r"log|sqrt", " ", time + space)))
        legend = {names[s]: fn.desc.get(s, s) for s in names if names[s] in letters
                  and not (names[s] == s and fn.desc.get(s, s) == s)}
        _, why = fn.time.dominant()
        why = list(dict.fromkeys(why))
        out.append(Result(
            fn.name, fn.file, fn.line, fn.node.end_lineno, time, space, fn.time.rank(), [f"line {ln}: {txt}" for ln, txt in why],
            legend, list(fn.assumptions), fn.confidence, fn.recursion, cyclomatic(fn.node),
            nesting(fn.node), list(fn.notes),
            [{"file": t.file, "line": t.line, "name": t.name, "guessed": g}
             for t, g in fn.calls.values()]))
    return out


def rank_of(label):
    """'O(n^2 log n)' -> the sort key that Result.rank uses, for comparing with a limit."""
    inner = label.strip()
    if inner[:2].upper() == "O(" and inner.endswith(")"):
        inner = inner[2:-1]
    best = None
    for term in inner.split("+"):
        exp, power, log = 0, Fraction(0), Fraction(0)
        tokens = term.replace("*", " ").replace("·", " ").split()
        i = 0
        while i < len(tokens):
            tok = tokens[i]
            m = re.fullmatch(r"log(?:\^(\d+))?", tok)
            if m:
                log += int(m.group(1) or 1)
                i += 2 if i + 1 < len(tokens) and re.fullmatch(r"[a-zA-Z]", tokens[i + 1]) else 1
                continue
            if re.fullmatch(r"\d+\^[a-zA-Z]", tok):
                exp = max(exp, 1)
            elif re.fullmatch(r"[a-zA-Z]!", tok):
                exp = 2
            elif m := re.fullmatch(r"sqrt\([a-zA-Z]\)", tok):
                power += Fraction(1, 2)
            elif m := re.fullmatch(r"[a-zA-Z](?:\^(\d+(?:\.\d+)?))?", tok):
                power += Fraction(m.group(1) or 1).limit_denominator(100)
            elif tok != "1":
                raise ValueError(f"Can't read {label!r}; write it like O(n^2) or O(n log n).")
            i += 1
        rank = (exp, power, log)
        best = rank if best is None or rank > best else best
    if best is None:
        raise ValueError(f"Can't read {label!r}; write it like O(n^2) or O(n log n).")
    return best
