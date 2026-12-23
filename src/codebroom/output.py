"""Ways to report findings: JSON, SARIF (GitHub code scanning), GitHub annotations,
and a baseline file so existing findings can be set aside."""
import json
from collections import Counter
from pathlib import Path

from . import __version__
from .clean import fix_for
from .config import slug
from .scan import NOT_DEAD, PUBLIC

RULES = {
    "unused-import": "Imported, never used in that file",
    "unreachable-code": "Code after return, raise, break or continue",
    "unused-function": "Nothing in the project uses this function",
    "unused-class": "Nothing in the project uses this class",
    "unused-constant": "Nothing in the project uses this constant",
    "unused-variable": "A local variable that is set but never read",
    "unused-argument": "A parameter the function never reads",
    "commented-out-code": "Comment lines that are really code",
    "duplicate-function": "Same arguments and body as another function",
    "file-never-imported": "A module in a package that nothing refers to",
    "public-unused": "Unused inside this library; its users may still need it",
    "slow-code": "A pattern with a faster, simple alternative",
}


def fingerprint(f):
    """Identifies a finding without its line number, which moves as code changes."""
    return f"{slug(f.kind)}|{f.file}|{f.name or f.message}"


def load_baseline(path):
    try:
        data = json.loads(Path(path).read_text("utf-8"))
    except FileNotFoundError:
        return None
    return Counter(data.get("findings", []))


def write_baseline(path, findings):
    data = {"tool": "codebroom", "version": 1,
            "findings": sorted(fingerprint(f) for f in findings)}
    Path(path).write_text(json.dumps(data, indent=1) + "\n", "utf-8")


def new_only(findings, baseline):
    """Findings not already in the baseline (each baseline entry excuses one finding)."""
    left, out = Counter(baseline), []
    for f in findings:
        key = fingerprint(f)
        if left[key] > 0:
            left[key] -= 1
        else:
            out.append(f)
    return out


def as_dict(f, lines=None):
    """A finding as JSON. Given its file's lines, `fix` is the change that removes it."""
    found = {"kind": f.kind, "rule": slug(f.kind), "file": f.file, "line": f.line, "end": f.end,
             "name": f.name, "message": f.message, "safe": f.safe}
    fix = fix_for(f.edit, lines) if f.edit and lines is not None else None
    if fix:
        found["fix"] = fix
    return found


def _uri(root, file):
    return (Path(root) / file).as_posix().removeprefix("./")


def sarif(findings, root):
    used = sorted({slug(f.kind) for f in findings})
    rules = [{"id": r, "name": r.replace("-", " "),
              "shortDescription": {"text": RULES.get(r, r)},
              "defaultConfiguration": {"level": "note" if r in ("public-unused",
                                                                "slow-code") else "warning"}}
             for r in used]
    results = [{
        "ruleId": slug(f.kind),
        "level": "note" if f.kind in NOT_DEAD else "warning",
        "message": {"text": f"{f.kind}: {f.message}"},
        "locations": [{"physicalLocation": {
            "artifactLocation": {"uri": _uri(root, f.file)},
            "region": {"startLine": f.line, "endLine": max(f.line, f.end)}}}],
        "partialFingerprints": {"codebroom/v1": fingerprint(f)},
    } for f in findings]
    return json.dumps({
        "version": "2.1.0",
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "runs": [{"tool": {"driver": {"name": "codebroom", "version": __version__,
                                      "rules": rules}},
                  "results": results}],
    }, indent=2)


def _escape(text, prop=False):
    text = text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return text.replace(":", "%3A").replace(",", "%2C") if prop else text


def github(findings, root):
    """Workflow commands that GitHub Actions shows as annotations on the diff."""
    out = []
    for f in findings:
        level = "notice" if f.kind in NOT_DEAD else "warning"
        props = (f"file={_escape(_uri(root, f.file), True)},line={f.line},"
                 f"endLine={max(f.line, f.end)},title={_escape(f.kind, True)}")
        out.append(f"::{level} {props}::{_escape(f.message)}")
    return "\n".join(out)


def fails(findings, fail_on):
    if fail_on == "any":
        return any(f.kind != PUBLIC for f in findings)
    if fail_on == "safe":
        return any(f.safe for f in findings)
    return False
