"""Experimental: copy installed packages, keeping only reachable code.

Static analysis: nothing is executed, so every if/else branch of
reachable code counts as reachable. Your real environment is never modified.

A function is kept if its name appears anywhere in reachable code, as a name,
attribute, or string, or inside a reachable compiled module. That keeps too
much on purpose. Removed functions become stubs that raise a clear error.
"""
import ast
import os
import re
import shutil
import sys
import sysconfig

SITE = os.path.realpath(sysconfig.get_paths()["purelib"])
IDENT = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*\Z")
BIN_STR = re.compile(rb"[A-Za-z_][A-Za-z0-9_.]{2,}")
PLAIN_DECORATORS = {"property", "staticmethod", "classmethod", "setter", "getter",
                    "deleter", "overload", "abstractmethod"}
BINARY = (".so", ".pyd")
FUNC = (ast.FunctionDef, ast.AsyncFunctionDef)


class Slimmer:
    def __init__(self):
        self.modules = {}          # dotted name -> file
        for root, dirs, files in os.walk(SITE):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            rel = os.path.relpath(root, SITE)
            pkg = [] if rel == "." else rel.split(os.sep)
            for f in files:
                if f.endswith(".py"):
                    parts = pkg + ([] if f == "__init__.py" else [f[:-3]])
                elif f.endswith(BINARY):
                    parts = pkg + [f.split(".")[0]]
                else:
                    continue
                self.modules.setdefault(".".join(parts), os.path.join(root, f))
        self.reached, self.todo = set(), []
        self.names, self.patterns = set(), set()
        self.waiting = {}          # function name -> [(module, node)]
        self.kept, self.all_funcs = set(), {}
        self.unknown = 0           # getattr calls we can't resolve at all

    # -- reachability -----------------------------------------------------
    def need_module(self, name):
        parts = name.split(".")
        for i in range(1, len(parts) + 1):
            mod = ".".join(parts[:i])
            if mod in self.modules and mod not in self.reached:
                self.reached.add(mod)
                self.todo.append(("module", mod, None))

    def need_name(self, name):
        if name not in self.names:
            self.names.add(name)
            for item in self.waiting.pop(name, ()):
                self.todo.append(("func", *item))

    def need_text(self, text, mod):
        if len(text) < 200 and IDENT.match(text):
            for part in text.split("."):
                self.need_name(part)
            if "." in text or text in self.modules:
                self.need_module(text)
            self.need_module(f"{mod}.{text}")
            self.need_module(f"{mod.rpartition('.')[0]}.{text}")

    def need_pattern(self, node):
        """getattr(x, f"_do_{y}") keeps every function matching _do_*"""
        parts = node.values if isinstance(node, ast.JoinedStr) else (
            [node.left, node.right] if isinstance(node, ast.BinOp) else [])
        consts = [p.value for p in parts if isinstance(p, ast.Constant)
                  and isinstance(p.value, str)]
        if sum(map(len, consts)) < 2:
            self.unknown += 1
            return
        rx = re.compile("".join(re.escape(p.value) if isinstance(p, ast.Constant)
                                and isinstance(p.value, str) else ".*" for p in parts) + r"\Z")
        if rx not in self.patterns:
            self.patterns.add(rx)
            for name in [n for n in self.waiting if rx.match(n)]:
                self.need_name(name)

    def scan(self, nodes, mod, is_pkg):
        stack = list(nodes)
        while stack:
            n = stack.pop()
            if isinstance(n, ast.Name):
                self.need_name(n.id)
            elif isinstance(n, ast.Attribute):
                self.need_name(n.attr)
            elif isinstance(n, ast.keyword) and n.arg:
                self.need_name(n.arg)
            elif isinstance(n, ast.Constant) and isinstance(n.value, str):
                self.need_text(n.value, mod)
            elif isinstance(n, ast.Import):
                for a in n.names:
                    self.need_module(a.name)
                    for part in a.name.split("."):
                        self.need_name(part)
            elif isinstance(n, ast.ImportFrom):
                base = n.module or ""
                if n.level:
                    up = mod.split(".")
                    up = up[:len(up) - n.level + (1 if is_pkg else 0)]
                    base = ".".join(up + ([n.module] if n.module else []))
                self.need_module(base)
                for a in n.names:
                    self.need_name(a.name)
                    self.need_module(f"{base}.{a.name}")
            elif isinstance(n, ast.Call) and len(n.args) > 1 and (
                    isinstance(n.func, ast.Name) and n.func.id in ("getattr", "hasattr")):
                if not isinstance(n.args[1], ast.Constant):
                    self.need_pattern(n.args[1])
            stack.extend(ast.iter_child_nodes(n))

    def add_function(self, mod, node):
        self.all_funcs.setdefault(mod, []).append(node)
        name = node.name
        deco = [d.func if isinstance(d, ast.Call) else d for d in node.decorator_list]
        deco = {d.attr if isinstance(d, ast.Attribute) else getattr(d, "id", "") for d in deco}
        if (name.startswith("__") and name.endswith("__")) or deco - PLAIN_DECORATORS \
                or name in self.names or any(p.match(name) for p in self.patterns):
            self.todo.append(("func", mod, node))
        else:
            self.waiting.setdefault(name, []).append((mod, node))

    def outside_functions(self, body, mod):
        """Code that runs at import time; functions are queued separately."""
        out, stack = [], list(body)
        while stack:
            n = stack.pop()
            if isinstance(n, FUNC):
                self.add_function(mod, n)
                out += n.decorator_list + [n.args] + ([n.returns] if n.returns else [])
            elif isinstance(n, ast.ClassDef):
                out += n.decorator_list + n.bases + n.keywords
                stack += n.body
            elif isinstance(n, (ast.If, ast.Try, ast.With, ast.For, ast.While)):
                for c in ast.iter_child_nodes(n):
                    if isinstance(c, ast.ExceptHandler):
                        out += [c.type] if c.type else []
                        stack += c.body
                    else:
                        (stack if isinstance(c, ast.stmt) else out).append(c)
            else:
                out.append(n)
        return out

    def run(self, script):
        with open(script, "rb") as f:
            self.scan([ast.parse(f.read())], "__main__", False)
        while self.todo:
            kind, mod, node = self.todo.pop()
            path = self.modules[mod]
            is_pkg = path.endswith("__init__.py")
            if kind == "func":
                if (mod, node.lineno) not in self.kept:
                    self.kept.add((mod, node.lineno))
                    self.scan(node.body, mod, is_pkg)
            elif path.endswith(BINARY):
                with open(path, "rb") as f:
                    for s in set(BIN_STR.findall(f.read())):
                        s = s.decode().strip(".")
                        for part in s.split("."):
                            self.need_name(part)
                        if "." in s:
                            self.need_module(s)
            else:
                with open(path, "rb") as f:
                    tree = ast.parse(f.read())
                self.scan(self.outside_functions(tree.body, mod), mod, is_pkg)

    # -- output -----------------------------------------------------------
    def stub(self, mod, path):
        with open(path, encoding="utf-8") as f:
            lines = f.read().split("\n")
        dead = [n for n in self.all_funcs.get(mod, ()) if (mod, n.lineno) not in self.kept]
        cut = 0
        for n in sorted(dead, key=lambda n: -n.lineno):
            body = n.body[1:] if ast.get_docstring(n, False) is not None else n.body
            if not body or body[0].lineno <= n.lineno:
                continue
            first, last = body[0], n.end_lineno
            start = min([first.lineno] + [d.lineno for d in getattr(first, "decorator_list", [])])
            if lines[start - 1][:first.col_offset].strip():
                continue
            lines[start - 1:last] = [" " * first.col_offset + "raise RuntimeError("
                                     f"'codebroom removed {mod}.{n.name}')"]
            cut += 1
        return "\n".join(lines), cut

    def write(self, out):
        if os.path.exists(out):
            sys.exit(f"{out} already exists; choose a new folder.")
        used_top = {m.split(".")[0] for m in self.reached}
        by_path = {p: m for m, p in self.modules.items()}
        before, after, funcs, cut_total, table = 0, 0, 0, 0, {}
        for root, dirs, files in os.walk(SITE):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            rel = os.path.relpath(root, SITE)
            top = rel.split(os.sep)[0]
            if top.split("-")[0] in ("pip", "setuptools"):
                continue
            base = re.split(r"[-.]", top)[0]
            for f in files:
                src = os.path.join(root, f)
                size = os.path.getsize(src)
                row = table.setdefault(base if top != "." else f.split(".")[0], [0, 0])
                before += size
                row[0] += size
                mod = by_path.get(src)
                if top.endswith(".libs"):   # shared libraries bundled by wheels
                    mod = None
                if mod is not None and mod not in self.reached:
                    continue
                if mod is None and (f.endswith((".py", ".pyi")) or base not in used_top
                                    or "tests" in rel.split(os.sep)):
                    continue
                dst = os.path.join(out, rel, f)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                if f.endswith(".py"):
                    text, cut = self.stub(mod, src)
                    cut_total += cut
                    with open(dst, "w", encoding="utf-8", newline="\n") as h:
                        h.write(text)
                else:
                    shutil.copy2(src, dst)
                new = os.path.getsize(dst)
                after += new
                row[1] += new
        print(f"{before / 1e6:.1f} MB -> {after / 1e6:.1f} MB "
              f"({1 - after / before:.0%} smaller)")
        print(f"modules kept: {len(self.reached)} of {len(self.modules)}; "
              f"functions stubbed inside kept modules: {cut_total}; "
              f"dynamic lookups it can't resolve: {self.unknown}")
        for name, (b, a) in sorted(table.items(), key=lambda r: -r[1][0]):
            if b > 5e4:
                print(f"  {name:<20}{b / 1e6:7.2f} -> {a / 1e6:6.2f} MB")


def main(script, output):
    s = Slimmer()
    s.run(script)
    s.write(output)
    return 0
