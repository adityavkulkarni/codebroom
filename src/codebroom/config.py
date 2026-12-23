"""Settings from [tool.codebroom] in pyproject.toml, or from .codebroom.toml.

    [tool.codebroom]
    exclude = ["examples/*", "legacy/"]     # paths to leave out (globs)
    ignore-names = ["handle_*", "Meta"]     # names never reported (globs)
    disable = ["commented-out code"]        # kinds of finding to turn off
    library = true                          # others import this code
    fail-on = "safe"                        # scan exits 1 on: never, safe, any
    max-complexity = "O(n^2)"               # complexity --check limit
    baseline = ".codebroom-baseline.json"   # only report findings not in here
"""
import fnmatch
import sys
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

FAIL_ON = ("never", "safe", "any")


@dataclass
class Config:
    exclude: list = field(default_factory=list)
    ignore_names: list = field(default_factory=list)
    disable: list = field(default_factory=list)
    library: bool | None = None
    fail_on: str = "never"
    max_complexity: str | None = None
    baseline: str | None = None
    source: str | None = None  # where the settings came from

    def excluded(self, rel):
        """True if the relative posix path `rel` matches an exclude pattern."""
        return any(_match(rel, p) for p in self.exclude)

    def ignored_name(self, name):
        return bool(name) and any(fnmatch.fnmatchcase(name, p) for p in self.ignore_names)

    def disabled(self, kind):
        return slug(kind) in {slug(k) for k in self.disable}


def _match(rel, pattern):
    """A pattern matches a file, or any folder it is in: `examples` covers examples/a/b.py."""
    p = pattern.strip().replace("\\", "/").removeprefix("./").rstrip("/")
    while p.endswith(("/*", "/**")):
        p = p.rsplit("/", 1)[0]
    parts = rel.split("/")
    return any(fnmatch.fnmatchcase("/".join(parts[:i]), p) for i in range(1, len(parts) + 1))


def slug(kind):
    """'unused import' -> 'unused-import'; also accepts slugs."""
    if kind.startswith("public"):
        return "public-unused"
    return kind.strip().lower().replace(" ", "-").replace("_", "-")


def load(root):
    root = Path(root)
    data, source = {}, None
    for name in (".codebroom.toml", "pyproject.toml"):
        path = root / name
        if not path.is_file():
            continue
        try:
            raw = tomllib.loads(path.read_text("utf-8"))
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
            print(f"codebroom: ignoring {name}: {e}", file=sys.stderr)
            continue
        data = raw.get("tool", {}).get("codebroom", {}) if name == "pyproject.toml" else raw
        source = name
        if data or name == ".codebroom.toml":
            break
    known = {f.name for f in fields(Config)} - {"source"}
    config = Config(source=source if data else None)
    for key, value in data.items():
        attr = key.replace("-", "_")
        if attr not in known:
            print(f"codebroom: unknown setting `{key}` in {source}", file=sys.stderr)
            continue
        if attr in ("exclude", "ignore_names", "disable") and isinstance(value, str):
            value = [value]
        setattr(config, attr, value)
    if config.fail_on not in FAIL_ON:
        print(f"codebroom: fail-on must be one of {', '.join(FAIL_ON)}", file=sys.stderr)
        config.fail_on = "never"
    return config
