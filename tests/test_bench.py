import json
import math
import random
import sys
import time

import pytest

from codebroom import bench

LN = lambda n: math.log(n) if n > 1 else 0.0  # noqa: E731
SHAPES = {
    "O(1)": lambda n: 1.0,
    "O(log n)": LN,
    "O(n)": lambda n: n,
    "O(n log n)": lambda n: n * LN(n),
    "O(n^2)": lambda n: n * n,
    "O(n^2 log n)": lambda n: n * n * LN(n),
    "O(n^3)": lambda n: n ** 3,
    "O(2^n)": lambda n: 2.0 ** n,
}


def timings(label, overhead=0.0, noise=0.0, seed=0):
    sizes = list(range(1, 25)) if label == "O(2^n)" else [2 ** k for k in range(1, 15)]
    f = SHAPES[label]
    a = overhead * f(sizes[len(sizes) // 2])
    rng = random.Random(seed)
    return sizes, [1e-7 * (a + f(n)) * rng.uniform(1 - noise, 1 + noise) for n in sizes]


def test_labels_are_the_shared_notation():
    assert bench.LABELS == list(SHAPES)


@pytest.mark.parametrize("label", list(SHAPES))
@pytest.mark.parametrize("overhead", [0.0, 0.5])
def test_fit_names_every_model_on_clean_data(label, overhead):
    ranked = bench.fit(*timings(label, overhead))
    assert ranked[0][0] == label
    assert sorted(x for x, _ in ranked) == sorted(bench.LABELS)
    assert all(0 <= score <= 1 for _, score in ranked)


@pytest.mark.parametrize("label", ["O(1)", "O(n)", "O(n log n)", "O(n^2)", "O(2^n)"])
@pytest.mark.parametrize("overhead", [0.0, 0.2])
def test_fit_survives_ten_percent_noise(label, overhead):
    for seed in range(10):
        assert bench.fit(*timings(label, overhead, noise=0.1, seed=seed))[0][0] == label, seed


def test_confidence_and_hiccups():
    sizes, times = timings("O(1)")
    assert bench._analyse(sizes, times)["confidence"] == "high"
    sizes, times = timings("O(n)", overhead=0.1)
    times[7] *= 3  # one size hit a busy moment
    est = bench._analyse(sizes, times)
    assert est["best"] == "O(n)" and est["ignored"] == [sizes[7]]
    with pytest.raises(ValueError):
        bench.fit([1, 2], [1.0, 2.0])


def test_inputs_from_type_hints():
    def f(items: list[int], k: int, s: str, words: list[str], d: dict[str, int], st: set[int],
          tup: tuple[int, ...], raw: bytes, x: float, flag=True):
        pass
    make, said = bench.infer(f)
    (items, k, s, words, d, st, tup, raw, x), kwargs = make(8)
    assert len(set(items)) == 8 and all(type(i) is int for i in items)
    assert (k, x, kwargs) == (8, 8.0, {})
    assert len(s) == 8 and s.isalpha() and s.islower()
    assert len(words) == 8 and all(type(w) is str for w in words)
    assert len(d) == 8 and all(type(key) is str and type(v) is int for key, v in d.items())
    assert len(st) == len(tup) == len(raw) == 8
    assert said.startswith("items = list of n distinct random ints, k = n, s = random string")
    assert "flag" not in said


def test_inputs_from_typing_aliases_and_string_hints():
    space = {}
    exec("from __future__ import annotations\n"
         "from typing import List, Optional, Sequence\n"
         "def f(a: List[int], b: Optional[Sequence[float]], c: 'int | None', *, d: Iterable[str]):\n"
         "    pass\n", space)
    (a, b, c), kwargs = bench.infer(space["f"])[0](4)
    assert len(a) == len(b) == 4 and type(b[0]) is float and c == 4
    assert len(kwargs["d"]) == 4 and type(kwargs["d"][0]) is str


def test_inputs_from_parameter_names():
    def f(nums, s, count, arr2, text, size=10):
        pass
    make, said = bench.infer(f)
    (nums, s, count, arr2, text), _ = make(6)
    assert len(nums) == len(arr2) == len(s) == len(text) == 6 and count == 6
    assert "size" not in said


def test_unknown_inputs_ask_for_gen():
    def walk(graph):
        pass

    def area(shape: "Polygon"):
        pass

    def nothing():
        pass
    for f in (walk, area, nothing):
        with pytest.raises(bench.Problem, match="--gen"):
            bench.infer(f)


def test_gen_expressions():
    make, said = bench.parse_gen("lambda n: (sorted(random.sample(range(10 * n), n)), 7)")
    (xs, k), kwargs = make(5)
    assert xs == sorted(xs) and len(xs) == 5 and k == 7 and kwargs == {}
    assert said == "--gen lambda n: (sorted(random.sample(range(10 * n), n)), 7)"
    assert bench.parse_gen("lambda n: list(range(n))")[0](3) == (([0, 1, 2],), {})
    assert bench.parse_gen("lambda n: (tuple(range(n)),)")[0](2) == (((0, 1),), {})
    make = bench.parse_gen("lambda n: string.ascii_lowercase[:n] * math.floor(2.5)")[0]
    assert make(2) == (("abab",), {})
    assert bench.parse_gen("lambda n: Node(n)", {"Node": str})[0](4) == (("4",), {})
    with pytest.raises(bench.Problem, match="valid Python"):
        bench.parse_gen("lambda n: (")
    with pytest.raises(bench.Problem, match="function of n"):
        bench.parse_gen("42")
    with pytest.raises(bench.Problem, match="NameError"):
        bench.parse_gen("no_such_name")


@pytest.fixture
def module_file(tmp_path, monkeypatch):
    """Write a module; anything resolve() imports from it is forgotten afterwards."""
    monkeypatch.setattr(sys, "path", list(sys.path))
    before = set(sys.modules)

    def write(name, src):
        path = tmp_path / name
        path.write_text(src)
        return str(path)
    yield write
    for name in set(sys.modules) - before:
        if str(tmp_path) in (getattr(sys.modules[name], "__file__", "") or ""):
            del sys.modules[name]


SHAPES_PY = """\
class Box:
    def __init__(self):
        self.k = 3
    def count(self, items: list[int]):
        return sum(1 for x in items if x > self.k)
    @staticmethod
    def total(n: int):
        return sum(range(n))
class Needs:
    def __init__(self, x):
        pass
    def go(self, items):
        pass
def doubled(items):
    for x in items:
        yield 2 * x
async def later(n):
    pass
"""


def test_targets_resolve_to_callables(module_file):
    path = module_file("bench_shapes.py", SHAPES_PY)
    assert bench.resolve(f"{path}:Box.count")[0]([1, 5, 7]) == 2
    assert bench.resolve(f"{path}:Box.total")[0](4) == 6
    doubled = bench.resolve(f"{path}:doubled")[0]
    assert not list(doubled([1, 2]))  # ran to the end instead of returning a generator
    assert bench.infer(doubled)[1] == "items = list of n distinct random ints"
    assert bench.resolve("json:dumps")[0]([1]) == "[1]"
    for name, why in (("Needs.go", "needs an instance"), ("later", "async"),
                      ("nope", "has no nope")):
        with pytest.raises(bench.Problem, match=why):
            bench.resolve(f"{path}:{name}")


def test_bad_arguments_are_refused_early(module_file, capsys):
    path = module_file("bench_args.py", SHAPES_PY)
    assert bench.main(path) == 2
    assert "doubled, later, Box.count" in capsys.readouterr().err
    assert bench.main(f"{path}:doubled", gen="lambda n: (") == 2
    assert bench.main(f"{path}:doubled", budget=0) == 2
    assert bench.main(f"{path}x:doubled") == 2
    assert bench.main(f"{path}:Needs.go") == 2
    assert "needs an instance" in capsys.readouterr().err


ALGOS_PY = """\
print("modules that print on import don't confuse the measurement")


def total(items: list[int]) -> int:
    s = 0
    for x in items:
        s += x
    return s


def pairs(items: list[int]) -> int:
    c = 0
    for x in items:
        for y in items:
            if x < y:
                c += 1
    return c


def width(items):
    return len(items[0])


def fib(n: int) -> int:
    return n if n < 2 else fib(n - 1) + fib(n - 2)


def stuck(n: int) -> int:
    while n >= 64:
        pass
    return n
"""


def test_linear_function_measured_end_to_end(module_file, capsys):
    path = module_file("bench_algos.py", ALGOS_PY)
    assert bench.main(f"{path}:total", budget=2.5, max_n=1 << 16, as_json=True) == 0
    out = json.loads(capsys.readouterr().out)
    # real timings: the synthetic tests above check the fit itself, these check the whole
    # pipeline, so a shared CI machine's cache effects may move it one label up
    assert out["best"] in ("O(n)", "O(n log n)")
    assert out["sizes"][-1] == 1 << 16 and len(out["sizes"]) == len(out["times"]) >= 10
    assert out["inputs"] == "items = list of n distinct random ints"


def test_quadratic_function_measured_end_to_end(module_file, capsys):
    path = module_file("bench_algos.py", ALGOS_PY)
    start = time.monotonic()
    assert bench.main(f"{path}:pairs", budget=2.5) == 0
    assert time.monotonic() - start < 2.5 + 3  # budget, plus starting Python on a slow machine
    out = capsys.readouterr().out
    assert out.isascii()
    assert "best fit:  O(n^2) " in out or "best fit:  O(n^2 log n) " in out
    assert "inputs: items = list of n distinct random ints" in out
    assert "#" in out and "n = " in out


def test_exponential_function_is_cut_off_within_budget(module_file, capsys):
    path = module_file("bench_algos.py", ALGOS_PY)
    start = time.monotonic()
    assert bench.main(f"{path}:fib", budget=2, as_json=True) == 0
    assert time.monotonic() - start < 2 + 3
    out = json.loads(capsys.readouterr().out)
    assert out["best"] == "O(2^n)"
    assert 20 < max(out["sizes"]) < 40


def test_stuck_call_is_killed(module_file):
    path = module_file("bench_algos.py", ALGOS_PY)
    start = time.monotonic()
    res = bench.measure(f"{path}:stuck", budget=3)
    assert time.monotonic() - start < 3 + 1.5
    assert res["sizes"] == [1, 2, 4, 8, 16, 32]
    assert res["stopped"] == "n = 64 took longer than 1.5 s, so it was stopped"


def test_function_that_always_raises_is_reported(module_file, capsys):
    path = module_file("bench_algos.py", ALGOS_PY)
    assert bench.main(f"{path}:width", budget=2) == 1
    out = capsys.readouterr().out
    assert "at n = 16 it raised TypeError" in out and "No size was measured" in out
    assert "describe them with --gen" in out
    assert bench.main(f"{path}:total", gen="lambda n: 1 // 0", budget=2) == 1
    assert "--gen raised ZeroDivisionError" in capsys.readouterr().out
