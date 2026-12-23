"""A single self-contained HTML page with everything codebroom found."""
import datetime
import html
import json
import re
from collections import Counter

from . import __version__
from .complexity import rank_of
from .scan import NOT_DEAD, PUBLIC

CSS = """
:root{--bg:#fbfaf8;--fg:#1d1d1f;--mute:#6b6b70;--line:#e4e1dc;--card:#fff;--accent:#2f6f4f;
--warn:#a2561d;--bad:#a8323a;--chip:#f1eee9}
@media (prefers-color-scheme:dark){:root{--bg:#161616;--fg:#ececec;--mute:#9a9a9f;--line:#2c2c2e;
--card:#1e1e20;--accent:#6fbf93;--warn:#e0a060;--bad:#ef7a82;--chip:#2a2a2d}}
*{box-sizing:border-box}body{margin:0;font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif;
background:var(--bg);color:var(--fg)}main{max-width:1100px;margin:0 auto;padding:32px 20px 64px}
h1{font-size:26px;margin:0 0 4px}h2{font-size:19px;margin:40px 0 12px}
.sub{color:var(--mute);margin:0 0 24px}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px}
.tile{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px}
.tile b{display:block;font-size:24px}.tile span{color:var(--mute);font-size:13px}
input{width:100%;padding:9px 12px;border:1px solid var(--line);border-radius:8px;
background:var(--card);color:var(--fg);font:inherit;margin-bottom:12px}
table{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--line);
border-radius:10px;overflow:hidden}th,td{text-align:left;padding:8px 12px;
border-bottom:1px solid var(--line);vertical-align:top}th{font-size:12px;text-transform:uppercase;
letter-spacing:.04em;color:var(--mute);font-weight:600}tr:last-child td{border-bottom:0}
code,.mono{font:13px/1.45 ui-monospace,SFMono-Regular,Consolas,monospace}
.chip{display:inline-block;padding:1px 8px;border-radius:99px;background:var(--chip);
font-size:12px;white-space:nowrap}.safe{color:var(--accent)}.o-hot{color:var(--bad);font-weight:600}
.o-warm{color:var(--warn);font-weight:600}.why{color:var(--mute);font-size:13px}
footer{margin-top:48px;color:var(--mute);font-size:13px}
"""

SCRIPT = """
for (const box of document.querySelectorAll('input[data-for]')) {
  box.addEventListener('input', () => {
    const q = box.value.toLowerCase();
    for (const row of document.querySelectorAll('#' + box.dataset.for + ' tbody tr'))
      row.hidden = q && !row.textContent.toLowerCase().includes(q);
  });
}
"""


def _e(text):
    return html.escape(str(text))


def _md(text):
    """Escape, and show `code` as code."""
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", _e(text))


def _heat(rank):
    if rank > rank_of("O(n^2)") or rank[0]:
        return "o-hot"
    return "o-warm" if rank > rank_of("O(n log n)") else ""


def render(name, project, found, unused_deps=()):
    total = sum(map(len, project.lines.values()))
    dead = {(f.file, i) for f in found if f.kind not in NOT_DEAD for i in range(f.line, f.end + 1)}
    share = len(dead) / total if total else 0
    kinds = Counter(f.kind for f in found)
    results = sorted(project.complexity(), key=lambda r: (r.rank, r.cyclomatic), reverse=True)
    worst = results[0] if results else None
    tiles = [
        (f"{share:.1%}", "of the code can probably go"),
        (f"{len(dead):,}", f"of {total:,} lines flagged"),
        (f"{sum(f.safe for f in found)}", "fixes `clean` can make safely"),
        (f"{kinds.get('slow code', 0)}", "slow spots with a faster fix"),
    ]
    if worst:
        tiles.append((worst.time, f"slowest: {worst.name}"))
    rows = "".join(
        f"<tr><td><span class=chip>{_e(f.kind)}</span></td><td class=mono>{_e(f.file)}:{f.line}"
        f"</td><td>{_md(f.message)}</td><td>{'<span class=safe>auto-fix</span>' if f.safe else ''}"
        f"</td></tr>"
        for f in sorted(found, key=lambda f: (f.kind in NOT_DEAD, f.kind, f.file, f.line)))
    crow = "".join(
        f"<tr><td class='mono {_heat(r.rank)}'>{_e(r.time)}{'~' if r.confidence != 'high' else ''}"
        f"</td><td class=mono>{_e(r.space)}</td><td>{r.cyclomatic}</td>"
        f"<td class=mono>{_e(r.name)}<br><span class=why>{_e(r.file)}:{r.line}</span></td>"
        f"<td class=why>{_e(', '.join(f'{k} = {v}' for k, v in r.legend.items()))}"
        f"{'<br>' if r.legend and r.why else ''}{_md(' > '.join(r.why[:4]))}"
        + "".join(f"<br>assumes {_md(a)}" for a in r.assumptions) + "</td></tr>"
        for r in results)
    deps = (f"<p>Declared but never imported: <code>{_e(', '.join(unused_deps))}</code></p>"
            if unused_deps else "")
    public = (f"<p class=sub>{kinds[PUBLIC]} public names are unused inside the project but "
              "may be used by other people's code; they are not counted.</p>"
              if kinds.get(PUBLIC) else "")
    data = json.dumps({"version": __version__, "lines": total, "flagged": len(dead)})
    today = datetime.date.today().isoformat()
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>codebroom report: {_e(name)}</title><style>{CSS}</style></head>
<body><main>
<h1>codebroom report: {_e(name)}</h1>
<p class=sub>{today} &middot; codebroom {__version__} &middot; {len(project.sources):,} file{'s' if len(project.sources) != 1 else ''} read,
nothing was run</p>
<div class=tiles>{''.join(f'<div class=tile><b>{_e(a)}</b><span>{_md(b)}</span></div>'
                          for a, b in tiles)}</div>
<h2>What can go ({len(found)} findings)</h2>{public}{deps}
<input data-for=findings placeholder="Filter findings">
<table id=findings><thead><tr><th>Kind</th><th>Where</th><th>What</th><th></th></tr></thead>
<tbody>{rows or '<tr><td colspan=4>Nothing to sweep.</td></tr>'}</tbody></table>
<h2>Time and space complexity ({len(results)} functions)</h2>
<p class=sub>Estimated from the code alone. ~ marks an estimate that rests on an assumption;
cc is the number of paths through the function (cyclomatic complexity).</p>
<input data-for=complexity placeholder="Filter functions">
<table id=complexity><thead><tr><th>Time</th><th>Space</th><th>cc</th><th>Function</th>
<th>Why</th></tr></thead><tbody>{crow}</tbody></table>
<footer>Made by codebroom. Findings are suggestions: review them, and use
<code>codebroom clean --test</code> so a bad removal is undone.</footer>
</main><script type="application/json" id=data>{data}</script><script>{SCRIPT}</script>
</body></html>
"""
