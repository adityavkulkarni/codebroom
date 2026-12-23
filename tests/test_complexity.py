import ast
import textwrap
from pathlib import Path

import pytest

from codebroom.cli import main
from codebroom.complexity import Cost, analyze, rank_of, show

ALGOS = Path(__file__).parent.parent / "examples" / "slow" / "algos.py"


def results(src, file="m.py"):
    return {r.name: r for r in analyze({file: ast.parse(textwrap.dedent(src))})}


@pytest.fixture(scope="module")
def algos():
    return {r.name: r for r in analyze({"algos.py": ast.parse(ALGOS.read_text("utf-8"))})}


@pytest.mark.parametrize("name, time, space", [
    ("total", "O(n)", "O(1)"),
    ("has_duplicates", "O(n^2)", "O(n)"),
    ("has_duplicates_fast", "O(n)", "O(n)"),
    ("pairs_that_sum", "O(n^2)", "O(n^2)"),
    ("binary_search", "O(log n)", "O(1)"),
    ("fib", "O(2^n)", "O(n)"),
    ("fib_cached", "O(n)", "O(n)"),
    ("merge", "O(n + m)", "O(n + m)"),
    ("merge_sort", "O(n log n)", "O(n)"),
    ("matrix_multiply", "O(n*m*k)", "O(n*k)"),
    ("count_words", "O(n)", "O(n)"),
    ("queue_drain", "O(n^2)", "O(1)"),
    ("is_prime", "O(sqrt(n))", "O(1)"),
    ("subsets", "O(2^n)", "O(n)"),
    ("count_islands", "O(n*m)", "O(n*m)"),
    ("lcs", "O(n*m)", "O(n*m)"),
    ("tree_sum", "O(n)", "O(n)"),
    ("permutations", "O(n!)", "O(n*n!)"),
    ("flatten", "O(n^2)", "O(n^2)"),
    ("smallest", "O(n log n)", "O(n)"),
])
def test_textbook_algorithms(algos, name, time, space):
    r = algos[name]
    assert (r.time, r.space) == (time, space), r.why


def test_slow_spots_have_fixes(algos):
    notes = {r.name: " ".join(m for _, _, m in r.notes) for r in algos.values() if r.notes}
    assert "set" in notes["has_duplicates"]
    assert "functools.cache" in notes["fib"] and "O(n)" in notes["fib"]
    assert "deque" in notes["queue_drain"]
    assert "join" in notes["shout"]
    assert "chain" in notes["flatten"]
    assert "min()" in notes["smallest"]
    assert "fib_cached" not in notes and "has_duplicates_fast" not in notes


def test_reasons_point_at_lines(algos):
    why = " ".join(algos["has_duplicates"].why)
    assert "line 19" in why and "line 20" in why


def test_calls_carry_the_callee_cost():
    r = results("""
        def inner(xs):
            return sorted(xs)

        def outer(items):
            for x in items:
                inner(items)
    """)
    assert r["inner"].time == "O(n log n)"
    assert r["outer"].time == "O(n^2 log n)"


def test_methods_resolve_through_self():
    r = results("""
        class Box:
            def __init__(self):
                self.items = []

            def find(self, x):
                return self.items.index(x)

            def find_all(self, xs: list):
                return [self.find(x) for x in xs]
    """)
    assert r["Box.find"].time == "O(n)"
    assert r["Box.find_all"].time == "O(n*m)"


def test_constant_loops_are_constant():
    r = results("""
        def f(items):
            for i in range(10):
                print(i)
            for c in "abc":
                print(c)
    """)
    assert r["f"].time == "O(1)"


def test_unknown_while_loop_is_marked_as_a_guess():
    r = results("""
        def f():
            while True:
                if poll():
                    break
    """)
    assert r["f"].confidence != "high"
    assert any("while loop" in a for a in r["f"].assumptions)


def test_mutual_recursion_does_not_hang():
    r = results("""
        def even(n):
            return True if n == 0 else odd(n - 1)

        def odd(n):
            return False if n == 0 else even(n - 1)
    """)
    assert set(r) == {"even", "odd"}


def test_rank_of_orders_labels():
    order = ["O(1)", "O(log n)", "O(sqrt(n))", "O(n)", "O(n log n)", "O(n^2)", "O(n^2 log n)",
             "O(n^3)", "O(2^n)", "O(n!)"]
    ranks = [rank_of(x) for x in order]
    assert ranks == sorted(ranks)
    with pytest.raises(ValueError):
        rank_of("fast")


def test_cost_algebra():
    n, m = Cost.of("n"), Cost.of("m")
    assert show(n * n + n) == "O(n^2)"
    assert show(n * m + n, {"n": "n", "m": "m"}) == "O(n*m)"
    assert show(n * n.log()) == "O(n log n)"
    assert show(n.grow(1) + n * n * n) == "O(2^n)"
    assert show(Cost()) == "O(1)"


def test_complexity_command_check_fails_over_the_limit(capsys):
    assert main(["complexity", str(ALGOS), "--max", "O(n^2)", "--check"]) == 1
    out = capsys.readouterr().out
    assert "fib" in out and "slower than the limit" in out
    assert main(["complexity", str(ALGOS), "--function", "binary_search", "--max", "O(n)",
                 "--check"]) == 0


def test_complexity_json(capsys):
    import json
    main(["complexity", str(ALGOS), "--json"])
    data = {d["name"]: d for d in json.loads(capsys.readouterr().out)}
    assert data["merge_sort"]["time"] == "O(n log n)"
    assert data["fib"]["notes"]


def test_calls_are_recorded_once_and_name_matches_are_marked():
    got = results("""
        def g(x):
            return x

        def f(xs):
            return [g(x) for x in xs] + [g(1)]

        class Store:
            def stash_row(self, row):
                return self.check(row)

            def check(self, row):
                return row

        def keep(store, row):
            return store.stash_row(row)
    """)
    calls = {name: [(c["name"], c["guessed"]) for c in r.calls] for name, r in got.items()}
    assert calls["f"] == [("g", False)]                    # twice in the code, once here
    assert calls["Store.stash_row"] == [("Store.check", False)]
    assert calls["keep"] == [("Store.stash_row", True)]    # only matched by its name
    assert calls["g"] == [] and got["f"].calls[0]["line"] == 2
