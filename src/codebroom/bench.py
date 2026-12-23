"""Measure how a function's running time grows with the size of its input.

The function runs in a child process, so a slow or stuck call can be stopped.
Times are fitted to common growth curves: O(1), O(log n), O(n), ... O(2^n).
"""
import ast
import copy
import gc
import importlib
import importlib.machinery
import importlib.util
import inspect
import json
import math
import os
import queue
import random
import re
import string
import subprocess
import sys
import threading
import time
from collections import deque

LABELS = ["O(1)", "O(log n)", "O(n)", "O(n log n)", "O(n^2)", "O(n^2 log n)", "O(n^3)", "O(2^n)"]
MIN_SIZES = 5
LARGEST = 1 << 20  # biggest n tried unless --max-n says otherwise
SLOW = 0.25  # a call this slow is timed once
_NAME = re.compile(r"[A-Za-z_]\w*(\.[A-Za-z_]\w*)*")


class Problem(Exception):
    """Something the user has to fix; the message says what."""


def _why(e):
    text = f"{type(e).__name__}: {e}".strip().rstrip(":").splitlines()[0]
    return text if len(text) < 200 else text[:197] + "..."


# ---- fitting ----------------------------------------------------------------

def _ln(n):
    return math.log(n) if n > 1 else 0.0


_SHAPES = [lambda n: 1.0, _ln, lambda n: n, lambda n: n * _ln(n), lambda n: n * n,
           lambda n: n * n * _ln(n), lambda n: n ** 3]


def _nnls(z, u, v):
    """Best a, b >= 0 for z ~ a*u + b*v (least squares)."""
    suu, svv, suv = sum(x * x for x in u), sum(x * x for x in v), sum(x * y for x, y in zip(u, v))
    szu, szv = sum(x * y for x, y in zip(z, u)), sum(x * y for x, y in zip(z, v))
    det = suu * svv - suv * suv
    if det > 1e-9 * suu * svv:
        a, b = (szu * svv - szv * suv) / det, (szv * suu - szu * suv) / det
        if a >= 0 and b >= 0:
            return a, b
    tries = [(max(0.0, szu / suu), 0.0), (0.0, max(0.0, szv / svv) if svv else 0.0)]
    return min(tries, key=lambda ab: sum((c - ab[0] * x - ab[1] * y) ** 2
                                         for c, x, y in zip(z, u, v)))


def _fit(fs, y):
    """a, b >= 0 so that a + b*f follows y, judged in log terms; returns a, b and
    the RMS log error. Weighting by sqrt(y * fitted) makes least squares act like
    a log fit, so a curve 3x too high counts as much as one 3x too low."""
    p = y
    for _ in range(3):
        s = [math.sqrt(yi * max(pi, yi / 100)) for yi, pi in zip(y, p)]
        a, b = _nnls([yi / si for yi, si in zip(y, s)], [1 / si for si in s],
                     [fi / si for fi, si in zip(fs, s)])
        p = [a + b * fi for fi in fs]
    err = math.sqrt(sum(min(abs(math.log(yi / max(pi, 1e-300))), 4.6) ** 2
                        for yi, pi in zip(y, p)) / len(y))
    return a, b, err


def _fit_shape(f, ns, y):
    fs = [f(n) for n in ns]
    big = max(fs) or 1.0
    a, b, err = _fit([x / big for x in fs], y)
    return err, lambda n: a + b * f(n) / big


def _fit_exp(ns, y):
    """a + b*e^(c*n) with the base searched, so 1.6^n (fib) counts as O(2^n) too."""
    span, last = (ns[-1] - ns[0]) or 1, ns[-1]

    def attempt(c):
        return (*_fit([math.exp(c * (n - last)) for n in ns], y), c)
    grid = [0.3 / span * 400 ** (i / 80) for i in range(81)]
    tried = [attempt(c) for c in grid]
    i = min(range(len(grid)), key=lambda i: tried[i][2])
    lo, hi = math.log(grid[max(i - 1, 0)]), math.log(grid[min(i + 1, len(grid) - 1)])
    best = tried[i]
    for _ in range(40):  # golden-section search between the neighbours
        m1, m2 = hi - (hi - lo) * 0.618, lo + (hi - lo) * 0.618
        r1, r2 = attempt(math.exp(m1)), attempt(math.exp(m2))
        best = min(best, r1, r2, key=lambda r: r[2])
        lo, hi = (lo, m2) if r1[2] < r2[2] else (m1, hi)
    a, b, err, c = best
    return err, lambda n: a + b * math.exp(c * (n - last))


def _slope(xs, ys):
    """Least-squares slope of ys against xs, and its standard error."""
    k = len(xs)
    mx, my = sum(xs) / k, sum(ys) / k
    sxx = sum((x - mx) ** 2 for x in xs)
    if not sxx:
        return 0.0, 0.0
    s = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    rest = sum((y - my - s * (x - mx)) ** 2 for x, y in zip(xs, ys))
    return s, math.sqrt(rest / max(k - 2, 1) / sxx)


def _outliers(ns, ts):
    """Sizes that took over 1.4x what their two neighbours suggest (a busy
    machine or an allocator hiccup), when they are few and isolated."""
    if len(ns) < 7:
        return set()
    lx, ly = [math.log(max(n, 0.5)) for n in ns], [math.log(t) for t in ts]
    def excess(i):  # how far point i sits above the line through its neighbours
        share = (lx[i] - lx[i - 1]) / (lx[i + 1] - lx[i - 1])
        return ly[i] - ly[i - 1] - (ly[i + 1] - ly[i - 1]) * share
    odd = {ns[i] for i in range(1, len(ns) - 1) if excess(i) > math.log(1.4)}
    return odd if len(odd) <= len(ns) // 5 else set()


def _analyse(sizes, times):
    best_t = {}
    for n, t in zip(sizes, times):
        if t > 0:
            best_t[n] = min(t, best_t.get(n, math.inf))
    ns = sorted(best_t)
    if len(ns) < 3:
        raise ValueError("need times for at least 3 different sizes")
    ignored = _outliers(ns, [best_t[n] for n in ns])
    ns = [n for n in ns if n not in ignored]
    ts = [best_t[n] for n in ns]
    top = max(ts)
    y = [t / top for t in ts]
    models = {label: _fit_shape(f, ns, y) for label, f in zip(LABELS, _SHAPES)}
    models["O(2^n)"] = _fit_exp(ns, y)
    # Local log-log slope over the larger sizes: separates n from n^2 from n^3
    # even when start-up overhead and noise at small n blur the whole-range fit.
    k = max(3, len(ns) // 2)
    lx = [math.log(max(n, 0.5)) for n in ns[-k:]]
    slope, se = _slope(lx, [math.log(t) for t in y[-k:]])
    score = {}
    for label, (err, curve) in models.items():
        own, _ = _slope(lx, [math.log(max(curve(n), 1e-300)) for n in ns[-k:]])
        score[label] = err + 0.25 * max(0.0, abs(own - slope) - 0.1 - 2 * se)
    floor = min(score.values())
    best = next(label for label in LABELS if score[label] <= floor * 1.25 + 0.01)  # Occam
    flat = {label for label, (_, c) in models.items()
            if label != "O(1)" and c(ns[-1]) - c(ns[0]) < 0.1 * c(ns[-1])}
    ranked = [best] + sorted((x for x in LABELS if x != best), key=lambda x: (x in flat, score[x]))
    runner = ranked[1]
    ratio = math.inf if best == "O(1)" and runner in flat else score[runner] / max(score[best], 0.02)
    if score[best] > 0.3 or len(ns) < MIN_SIZES or ratio < 1.3:
        confidence = "low"
    elif ratio >= 2 and len(ns) >= 8 and score[best] <= 0.15:
        confidence = "high"
    else:
        confidence = "medium"
    curve = models[best][1]
    return {"ns": ns, "ts": ts, "best": best, "confidence": confidence,
            "curve": lambda n: top * curve(n), "ignored": sorted(ignored),
            "fit": [(x, round(max(0.0, 1 - score[x]), 3)) for x in ranked]}


def fit(sizes, times):
    """Growth models for these timings, most likely first, as (label, score) pairs.

    The score runs from 0 to 1: 1 minus the typical relative gap between curve
    and times (measured in log terms), less a penalty when the curve is too steep
    or too flat at the larger sizes. The first entry is
    the simplest model that fits nearly as well as the best one, so scores are
    not always in decreasing order. A few isolated sizes that took far longer
    than their neighbours are left out.
    """
    return _analyse(sizes, times)["fit"]


# ---- inputs -------------------------------------------------------------------

def _ints(n):
    # Distinct, so code that stops at the first repeat still sees all n items.
    # A range over 12n makes sample() create each int as it picks it, so they sit
    # in memory in list order at every n (a smaller one scatters them at some n,
    # and the times jump with the cache misses).
    return random.sample(range(16 * n + 32), n)


def _strs(n):
    s = "".join(random.choices(string.ascii_lowercase, k=5 * n))
    return [s[i:i + 5] for i in range(0, 5 * n, 5)]


KINDS = {
    "int": (lambda n: n, "n"),
    "float": (float, "float(n)"),
    "str": (lambda n: "".join(random.choices(string.ascii_lowercase, k=n)),
            "random string of n letters"),
    "bytes": (lambda n: random.randbytes(n), "n random bytes"),
    "bytearray": (lambda n: bytearray(random.randbytes(n)), "n random bytes"),
    "ints": (_ints, "list of n distinct random ints"),
    "floats": (lambda n: [random.random() for _ in range(n)], "list of n random floats"),
    "strs": (_strs, "list of n random 5-letter strings"),
    "tuple": (lambda n: tuple(_ints(n)), "tuple of n distinct random ints"),
    "set": (lambda n: set(_ints(n)), "set of n random ints"),
    "dict": (lambda n: dict(zip(_ints(n), random.choices(range(10 * n + 10), k=n))),
             "dict of n random int keys and values"),
    "sdict": (lambda n: dict(zip(map(str, _ints(n)), random.choices(range(10 * n + 10), k=n))),
              "dict of n random string keys and int values"),
}
_SEQS = {"list", "sequence", "iterable", "collection", "mutablesequence", "iterator", "reversible"}
_INT_NAMES = {"n", "k", "m", "num", "count", "size", "length", "number", "limit", "steps"}
_STR_NAMES = {"s", "text", "string", "word", "sentence", "line"}
_LIST_NAMES = {"items", "arr", "array", "nums", "numbers", "xs", "lst", "list", "values", "vals",
               "data", "seq", "sequence", "elements", "iterable", "heap", "queue", "stack", "a", "b"}


def _kind(annotation, name):
    """Which KINDS entry suits a parameter, from its type hint or else its name."""
    if annotation is not inspect.Parameter.empty:
        if isinstance(annotation, str):
            text = annotation
        elif isinstance(annotation, type) and not hasattr(annotation, "__origin__"):
            text = annotation.__qualname__
        else:
            text = repr(annotation)
        text = re.sub(r"\b(typing|typing_extensions|collections\.abc|builtins)\.", "", text)
        text = text.replace(" ", "").replace("'", "").replace('"', "").lower()
        text = re.sub(r"^optional\[(.*)\]$", r"\1", text)
        text = re.sub(r"^none\||\|none$", "", text)
        m = re.fullmatch(r"(\w+)(?:\[(.*)\])?", text)
        if not m:
            return None
        outer, inner = m.group(1), m.group(2) or ""
        if outer in ("any", "object") and not inner:
            return _kind(inspect.Parameter.empty, name)
        if not inner and outer in ("int", "float", "str", "bytes", "bytearray"):
            return outer
        if outer in _SEQS:
            return {"": "ints", "int": "ints", "float": "floats", "str": "strs"}.get(inner)
        if outer == "tuple":
            return "tuple" if inner in ("", "int,...") else None
        if outer in ("set", "frozenset", "abstractset", "mutableset"):
            return "set" if inner in ("", "int") else None
        if outer in ("dict", "mapping", "mutablemapping"):
            return {"": "dict", "int,int": "dict", "str,int": "sdict"}.get(inner)
        return None
    base = re.sub(r"_?\d+$", "", name.lower())
    return ("int" if base in _INT_NAMES else "str" if base in _STR_NAMES
            else "ints" if base in _LIST_NAMES else None)


def _signature(func):
    try:
        return inspect.signature(func)
    except NameError:  # Python 3.14+: a type hint names something undefined
        import annotationlib
        return inspect.signature(func, annotation_format=annotationlib.Format.STRING)


def infer(func):
    """Build inputs from type hints or parameter names.

    Returns (make, description); make(n) gives (args, kwargs).
    Parameters with defaults keep them.
    """
    name = getattr(func, "__qualname__", getattr(func, "__name__", "the function"))
    try:
        sig = _signature(func)
    except (TypeError, ValueError):
        raise Problem(f"Can't read the parameters of {name}. Describe its inputs with --gen.")
    makers, said = [], []
    for p in sig.parameters.values():
        if p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD) or p.default is not p.empty:
            continue
        kind = _kind(p.annotation, p.name)
        if kind is None:
            raise Problem(f"Can't tell what to pass {name} for `{p.name}`. Add a type hint "
                          f"(such as `{p.name}: int` or `{p.name}: list[int]`), or give --gen a "
                          "function of n that returns the arguments, e.g. "
                          '--gen "lambda n: (list(range(n)), 7)"')
        makers.append((p.name, p.kind == p.KEYWORD_ONLY, KINDS[kind][0]))
        said.append(f"{p.name} = {KINDS[kind][1]}")
    if not makers:
        raise Problem(f"{name} needs no arguments, so there is no input to grow. "
                      "Pass inputs with --gen.")

    def make(n):
        args, kwargs = [], {}
        for pname, keyword, build in makers:
            if keyword:
                kwargs[pname] = build(n)
            else:
                args.append(build(n))
        return tuple(args), kwargs
    return make, ", ".join(said)


def parse_gen(text, names=None):
    """Turn a --gen expression into make(n) -> (args, kwargs).

    The expression must give a function of n returning one argument, or a tuple
    of positional arguments. `random`, `string` and `math` are available, as are
    `names` (the target module's globals).
    """
    space = dict(names or {})
    space.update(random=random, string=string, math=math)
    try:
        gen = eval(compile(text, "--gen", "eval"), space)
    except SyntaxError as e:
        raise Problem(f"--gen is not a valid Python expression: {e.msg}")
    except Exception as e:
        raise Problem(f"--gen failed: {_why(e)}")
    if not callable(gen):
        raise Problem('--gen must be a function of n, e.g. --gen "lambda n: list(range(n))"')

    def make(n):
        try:
            value = gen(n)
        except Exception as e:
            raise Problem(f"--gen raised {_why(e)}") from e
        return (value if isinstance(value, tuple) else (value,)), {}
    return make, f"--gen {text}"


# ---- finding the target (in the child) ----------------------------------------

def _split(target):
    where, colon, name = target.rpartition(":")
    if not colon or not where or not _NAME.fullmatch(name):
        hint = ""
        if target.endswith(".py") and os.path.isfile(target):
            try:
                with open(target, "rb") as f:
                    tree = ast.parse(f.read())
                funcs = (ast.FunctionDef, ast.AsyncFunctionDef)
                found = [n.name for n in tree.body if isinstance(n, funcs)] + [
                    f"{c.name}.{m.name}" for c in tree.body if isinstance(c, ast.ClassDef)
                    for m in c.body if isinstance(m, funcs) and not m.name.startswith("_")]
                hint = f" Functions in {target}: {', '.join(found[:12])}" if found else ""
            except (SyntaxError, ValueError, OSError):
                pass
        raise Problem("Say which function to measure, as file.py:function or "
                      f"module:function.{hint}")
    is_file = where.endswith(".py") or "/" in where or "\\" in where
    if is_file and not os.path.isfile(where):
        raise Problem(f"File not found: {where}")
    if not is_file and not _NAME.fullmatch(where):
        raise Problem(f"Not a file or module name: {where}")
    return where, name, is_file


def _load_file(path):
    path = os.path.abspath(path)
    folder, file = os.path.split(path)
    parts = [file[:-3] if file.endswith(".py") else file]
    while os.path.isfile(os.path.join(folder, "__init__.py")):  # import it as part of its package
        folder, package = os.path.split(folder)
        parts.append(package)
    parts.reverse()
    if parts[-1] == "__init__":
        parts.pop()
    sys.path.insert(0, folder)
    try:
        module = importlib.import_module(".".join(parts))
        if os.path.abspath(getattr(module, "__file__", "") or "") == path:
            return module
    except ImportError:
        pass
    loader = importlib.machinery.SourceFileLoader("_codebroom_target", path)  # works without .py too
    spec = importlib.util.spec_from_file_location("_codebroom_target", path, loader=loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def resolve(target):
    """The callable a target names, and the module it lives in."""
    where, name, is_file = _split(target)
    if is_file:
        module = _load_file(where)
    else:
        sys.path.insert(0, os.getcwd())
        module = importlib.import_module(where)
    owner, obj = None, module
    for part in name.split("."):
        if not hasattr(obj, part):
            raise Problem(f"{where} has no {name}")
        owner, obj = obj, getattr(obj, part)
    if inspect.isclass(owner) and inspect.isfunction(inspect.getattr_static(owner, part)):
        try:
            obj = getattr(owner(), part)
        except Exception as e:
            raise Problem(f"{name} needs an instance, but {owner.__name__}() failed ({_why(e)}). "
                          "Measure a function that builds the object and calls the method instead.")
    if not callable(obj):
        raise Problem(f"{name} is not a function")
    if inspect.iscoroutinefunction(obj):
        raise Problem(f"{name} is async. Measure a plain function that calls asyncio.run() on it.")
    if inspect.isgeneratorfunction(obj):  # time making every item, not just the generator
        gen_func = obj
        obj = lambda *a, **k: deque(gen_func(*a, **k), maxlen=0)  # noqa: E731
        obj.__signature__ = inspect.signature(gen_func)
        obj.__qualname__ = gen_func.__qualname__
    return obj, module


# ---- timing (in the child) ------------------------------------------------------

def _time_size(func, make, n, state):
    """Fastest seconds per call at size n, and the seconds spent building inputs."""
    random.seed(n)
    clear = state["clear"]
    b0 = time.perf_counter()
    args, kwargs = make(n)
    one = build = time.perf_counter() - b0
    check = not state["mutates"] and n <= 1 << 14
    if check:
        try:
            before = copy.deepcopy((args, kwargs))
        except Exception:
            state["mutates"], check = True, False
    was_on = gc.isenabled()
    gc.disable()
    try:
        if clear:
            clear()
        w0 = t0 = time.perf_counter()
        func(*args, **kwargs)
        first = spent = time.perf_counter() - t0
        best = first if first > 1e-4 else math.inf  # too short to trust on its own
        if check:
            try:
                state["mutates"] = not bool(before == (args, kwargs))
            except Exception:
                state["mutates"] = True
        samples = 1
        while first < SLOW and (samples < 2 or spent < 0.04 and time.perf_counter() - w0 < 0.1):
            per = max(1, int(0.005 / max(min(best, first), 1e-7)))
            if state["mutates"]:  # it changes its input, so every call gets a fresh one
                per = min(per, max(1, int(0.003 / max(one, 1e-7))), max(1, 2_000_000 // max(n, 1)))
                b0 = time.perf_counter()
                batch = [make(n) for _ in range(per)]
                build += time.perf_counter() - b0
                t0 = time.perf_counter()
                for a, k in batch:
                    if clear:
                        clear()
                    func(*a, **k)
            elif clear:
                t0 = time.perf_counter()
                for _ in range(per):
                    clear()
                    func(*args, **kwargs)
            else:
                t0 = time.perf_counter()
                for _ in range(per):
                    func(*args, **kwargs)
            dt = time.perf_counter() - t0
            batch = None
            spent, samples, best = spent + dt, samples + 1, min(best, dt / per)
    finally:
        if was_on:
            gc.enable()
    return best, build


def _guess(n, seen, additive):
    """Seconds that measuring size n will probably take, or None if unknown."""
    done = sorted(seen)
    above = [m for m in done if m > n]
    below = [m for m in done if m < n][-2:]
    if above:
        t, build = seen[above[0]]
    elif len(below) == 2:
        (n1, n2), (t1, _), (t2, build) = below, seen[below[0]], seen[below[1]]
        t1, t2 = max(t1, 1e-9), max(t2, 1e-9)
        if additive:
            grow = max(1.0, t2 / t1) ** ((n - n2) / (n2 - n1))
        else:
            grow = (n / n2) ** max(1.0, math.log(t2 / t1) / math.log(n2 / n1))
        t, build = t2 * grow, build * n / n2
    else:
        return None
    return build + (t if t >= SLOW else max(0.05, 2 * t))


def per_size_limit(budget):
    return max(1.0, budget / 2)


def _sweep(func, make, budget, max_n, send):
    start = time.perf_counter()
    cap = max_n or LARGEST
    state = {"mutates": False, "clear": getattr(func, "cache_clear", None)}
    seen = {}
    step = max(1, cap // 12) if cap < 128 else 0  # 0: keep doubling
    n, jump = 1, None
    while True:
        if n > cap:
            return send(stop=f"it reached --max-n ({cap:,})" if max_n else
                        f"it reached n = {cap:,} (use --max-n to go further)")
        left = budget - (time.perf_counter() - start)
        guess = _guess(n, seen, step > 0)
        if left <= 0 or guess is not None and guess > 0.8 * min(left, per_size_limit(budget)):
            return send(stop="the next size would take longer than the time left")
        send(at=n)
        try:
            seen[n] = _time_size(func, make, n, state)
        except BaseException as e:  # SystemExit from the function counts too
            if seen or n >= 16:
                return send(error=str(e) if isinstance(e, Problem) else f"it raised {_why(e)}", n=n)
            n = n + step if step else n * 2  # some functions need a few items to work at all
            continue
        send(n=n, t=float(f"{seen[n][0]:.4g}"))
        done = sorted(seen)
        if not step and len(done) >= 2:
            n1, n2 = done[-2:]
            t1 = max(max(seen[m][0] for m in done[:-1]), 1e-9)  # a dip at n1 is not a jump
            if seen[n2][0] > 2e-6 and math.log(seen[n2][0] / t1) / math.log(n2 / n1) > 4.5:
                # Far steeper than any polynomial: probably exponential. Fill in
                # between the last two sizes with small steps instead of doubling.
                step, jump, n = max(1, (n2 - n1) // 8), (n1, n2, t1), n1
        elif jump and n == jump[0] + 2 * step < jump[1]:
            n1, n2, t1 = jump
            if math.log(seen[n][0] / t1) / math.log(seen[n2][0] / t1) < 0.12:
                # A quarter of the way along, the time has barely moved: the jump was
                # one slow size, not exponential growth. Go back to doubling.
                step, jump, n = 0, None, n2
        elif jump and n >= 1.5 * jump[1]:
            n2 = jump[1]
            if math.log(seen[n][0] / seen[n2][0]) / math.log(n / n2) < 4.5:
                step, jump = 0, None  # growing like a polynomial after all
            else:
                jump = (n2, n, seen[n2][0])
        nxt = n + step if step else (n * 2 if seen[n][0] < 0.005 else max(n + 1, round(n * 1.41)))
        while nxt in seen:
            nxt += step or 1
        if n < cap and cap not in seen and (cap < nxt or not step and cap < nxt * 1.2):
            nxt = cap
        n = nxt


def child(raw):
    """Entry point of the measuring process; talks to the parent in JSON lines."""
    cfg = json.loads(raw)
    out = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)  # keep the function's own prints out of the JSON stream
    sys.stdout = sys.stderr
    sys.argv = [cfg["target"]]

    def send(**msg):
        out.write(json.dumps(msg) + "\n")
        out.flush()
    try:
        func, module = resolve(cfg["target"])
        make, said = parse_gen(cfg["gen"], vars(module)) if cfg["gen"] else infer(func)
        if getattr(func, "cache_clear", None):
            said += " (its cache is cleared before each call)"
    except Problem as e:
        return send(error=str(e), setup=True)
    except BaseException as e:
        return send(error=f"Couldn't load {cfg['target']}: {_why(e)}", setup=True)
    send(inputs=said)
    sys.setrecursionlimit(max(sys.getrecursionlimit(), 100_000))
    try:
        threading.stack_size(128 << 20)  # deep recursion needs a big stack
    except (ValueError, RuntimeError):
        pass

    def work():
        try:
            _sweep(func, make, cfg["budget"], cfg["max_n"], send)
        except BaseException as e:
            send(error=f"the measurement failed ({_why(e)})")
    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    worker.join()
    out.flush()


# ---- the parent side -------------------------------------------------------------

_CHILD = ("import importlib.util as u, sys\n"
          "s = u.spec_from_file_location('_codebroom_bench', sys.argv[1])\n"
          "m = u.module_from_spec(s)\n"
          "s.loader.exec_module(m)\n"
          "m.child(sys.argv[2])\n")


def _pump(stream, lines):
    try:
        for line in stream:
            try:
                msg = json.loads(line[line.find("{"):])
            except ValueError:
                continue
            if isinstance(msg, dict):
                lines.put(msg)
    except (OSError, ValueError):  # the pipe was closed under us
        pass
    lines.put(None)


def check(target, gen=None, budget=5.0, max_n=None):
    """Raise Problem for arguments that can't work, before starting anything."""
    _split(target)
    if gen:
        try:
            compile(gen, "--gen", "eval")
        except SyntaxError as e:
            raise Problem(f"--gen is not a valid Python expression: {e.msg}")
    if not budget > 0:
        raise Problem("--budget must be more than 0 seconds")
    if max_n is not None and max_n < MIN_SIZES:
        raise Problem(f"--max-n must be at least {MIN_SIZES}")


def measure(target, gen=None, budget=5.0, max_n=None):
    """Time target at growing sizes in a child process, stopping within budget seconds.

    Returns a dict: inputs (what was passed), sizes, times (seconds per call),
    stopped (why it ended), error and setup (a message and True if it couldn't
    start), raised (True if the function raised an exception partway).
    """
    cfg = json.dumps({"target": target, "gen": gen, "budget": budget, "max_n": max_n})
    proc = subprocess.Popen([sys.executable, "-P", "-c", _CHILD, os.path.abspath(__file__), cfg],
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL,
                            text=True, encoding="utf-8", errors="replace",
                            env={**os.environ, "PYTHONHASHSEED": "0"})
    lines = queue.Queue()
    pump = threading.Thread(target=_pump, args=(proc.stdout, lines), daemon=True)
    pump.start()
    res = {"target": target, "inputs": None, "sizes": [], "times": [], "stopped": None,
           "error": None, "setup": False, "raised": False}
    per = per_size_limit(budget)
    end = deadline = time.monotonic() + max(30.0, budget)  # time to start and import
    at = None
    try:
        while True:
            try:
                msg = lines.get(timeout=max(0.0, deadline - time.monotonic()))
            except queue.Empty:
                if res["inputs"] is None:
                    res["error"], res["setup"] = f"Loading {target} took too long.", True
                elif at is None:
                    res["stopped"] = "the time budget ran out"
                elif deadline < end:
                    res["stopped"] = f"n = {at:,} took longer than {per:g} s, so it was stopped"
                else:
                    res["stopped"] = f"the time budget ran out while measuring n = {at:,}"
                break
            now = time.monotonic()
            if msg is None:
                why = f"the measuring process ended unexpectedly (exit code {proc.wait()})"
                if res["inputs"] is None:
                    res["error"], res["setup"] = f"Couldn't load {target}: {why}", True
                else:
                    res["stopped"] = why
                break
            if "inputs" in msg:
                res["inputs"] = msg["inputs"]
                end = deadline = now + budget
            elif "at" in msg:
                at, deadline = msg["at"], min(end, now + per)
            elif "n" in msg and "t" in msg:
                res["sizes"].append(msg["n"])
                res["times"].append(msg["t"])
                at, deadline = None, end
            elif "stop" in msg:
                res["stopped"] = msg["stop"]
                break
            elif "error" in msg:
                if msg.get("setup"):
                    res["error"], res["setup"] = msg["error"], True
                elif "n" in msg:
                    res["stopped"] = f"at n = {msg['n']:,} {msg['error']}"
                    res["raised"] = True
                else:
                    res["stopped"] = msg["error"]
                break
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        pump.join(timeout=1)
        proc.stdout.close()
    return res


def _human(t):
    for unit, scale in (("s", 1.0), ("ms", 1e-3), ("us", 1e-6)):
        if t >= scale:
            return f"{t / scale:.3g} {unit}"
    return f"{t / 1e-9:.3g} ns"


def _chart(ns, ts, curve, width=50, rows=8):
    top, lo, hi = max(ts), ns[0], ns[-1]
    grid = [[" "] * width for _ in range(rows)]

    def place(n, t, mark):
        x = round((n - lo) / ((hi - lo) or 1) * (width - 1))
        level = min(rows - 1, max(0, round(t / top * (rows - 1))))
        if mark == "#" or grid[rows - 1 - level][x] == " ":
            grid[rows - 1 - level][x] = mark
    for x in range(width):
        n = lo + (hi - lo) * x / (width - 1)
        place(n, curve(n), ".")
    for n, t in zip(ns, ts):
        place(n, t, "#")
    label = _human(top)
    pad = len(label)
    out = ["  time per call ('#' measured, '.' fitted)"]
    for i, row in enumerate(grid):
        out.append(f"  {(label if i == 0 else '0' if i == rows - 1 else ''):>{pad}} |{''.join(row)}")
    out.append(f"  {'':>{pad}} +{'-' * width}")
    left, right = f"{lo:,}", f"n = {hi:,}"
    out.append(f"  {'':>{pad}}  {left}{right:>{width - len(left)}}")
    return "\n".join(out)


def main(target, gen=None, budget=5.0, max_n=None, as_json=False):
    """Measure and report; returns 0 on success, 1 if too little could be measured,
    2 if the target or its inputs are unusable."""
    try:
        check(target, gen, budget, max_n)
    except Problem as e:
        print(e, file=sys.stderr)
        return 2
    res = measure(target, gen, budget, max_n)
    if res["setup"]:
        print(res["error"] or res["stopped"], file=sys.stderr)
        return 2
    sizes, times = res["sizes"], res["times"]
    est = _analyse(sizes, times) if len(set(sizes)) >= MIN_SIZES else None
    if as_json:
        print(json.dumps({"target": target, "inputs": res["inputs"], "sizes": sizes, "times": times,
                          "fit": [list(x) for x in est["fit"]] if est else [],
                          "best": est and est["best"], "confidence": est and est["confidence"],
                          "ignored": est["ignored"] if est else [], "stopped": res["stopped"]},
                         indent=2))
        return 0 if est else 1
    hint = "" if gen else "; choose your own with --gen"
    print(f"\ninputs: {res['inputs']}  (results depend on these inputs{hint})")
    if sizes:
        print(f"\n  {'n':>11}  time per call")
        ignored = set(est["ignored"]) if est else set()
        for n, t in sorted(zip(sizes, times)):
            note = "  (much slower than its neighbours; left out of the fit)" if n in ignored else ""
            print(f"  {n:>11,}  {_human(t):>13}{note}")
    if res["stopped"]:
        print(f"\nStopped because {res['stopped']}.")
    if not est:
        advice = ("Try a larger --budget." if not res["raised"] else
                  "Check what --gen builds." if gen else
                  "If these inputs don't suit the function, describe them with --gen.")
        count = len(set(sizes))
        got = f"Only {count} sizes were" if count else "No size was"
        print(f"\n{got} measured; at least {MIN_SIZES} are needed to estimate the growth. {advice}")
        return 1
    (best, score), (second, second_score) = est["fit"][:2]
    print(f"\nbest fit:  {best:<13} (score {score:.2f}, confidence: {est['confidence']})")
    print(f"runner-up: {second:<13} (score {second_score:.2f})\n")
    print(_chart(est["ns"], est["ts"], est["curve"]))
    return 0
