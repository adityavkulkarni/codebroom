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
.cg{--cg-accent:#257de0;--cg-bad:#dc3c3d;--cg-ink:var(--mute)}
@media (prefers-color-scheme:dark){.cg{--cg-accent:#338ced}}
.cg-bar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:12px}
.cg-bar input{flex:1 1 220px;width:auto;margin:0}
.cg-bar button{min-height:34px;padding:6px 12px;border:1px solid var(--line);border-radius:8px;
background:var(--card);color:var(--fg);font:inherit;font-size:14px;cursor:pointer}
.cg-bar button[aria-pressed=true]{border-color:var(--cg-accent);box-shadow:inset 0 0 0 1px var(--cg-accent)}
.cg-bar button:disabled{opacity:.45;cursor:default}
.cg-view{position:relative;background:var(--card);border:1px solid var(--line);border-radius:10px;
padding:12px;margin-bottom:12px}.cg-view svg{display:block;width:100%;height:auto}
.cg-node{cursor:pointer}.cg-node rect.box{fill:var(--card);stroke:var(--line)}
.cg-node:hover rect.box{stroke:var(--cg-ink)}.cg-node:focus{outline:none}
.cg-node:focus-visible rect.box{stroke:var(--cg-accent);stroke-width:2}
.cg-node.here{cursor:default}.cg-node.here rect.box{stroke:var(--cg-accent);stroke-width:2}
.cg-name{fill:var(--fg);font:13px ui-monospace,SFMono-Regular,Consolas,monospace}
.cg-meta{fill:var(--mute);font-size:11.5px}.cg-bad{fill:var(--cg-bad)}
.cg-head{fill:var(--mute);font-size:11px;letter-spacing:.06em;text-transform:uppercase}
.cg-edge{fill:none;stroke:var(--cg-ink);stroke-width:1}
.cg-tip{position:absolute;z-index:2;pointer-events:none;background:var(--card);color:var(--fg);
border:1px solid var(--line);border-radius:8px;padding:8px 10px;font-size:13px;line-height:1.4;
box-shadow:0 4px 14px rgba(0,0,0,.12);max-width:340px}.cg-tip b{font-family:ui-monospace,Consolas,monospace}
.cg-tip div{color:var(--mute)}.cg-note{color:var(--mute);font-size:13px;margin:8px 0 0}
.cg-wrap{max-height:420px;overflow:auto;border-radius:10px}
#cg-list tbody tr{cursor:pointer}#cg-list tbody tr:hover,#cg-list tbody tr[aria-selected=true]{background:var(--chip)}
#cg-list td{padding:6px 12px}.cg-x{color:var(--cg-bad)}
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


GRAPH_SCRIPT = r"""
(() => {
  const data = document.getElementById('cg-data');
  if (!data) return;
  const G = JSON.parse(data.textContent), STATUS = G.status, NS = 'http://www.w3.org/2000/svg';
  const nodes = G.nodes.map(([name, file, line, time, status], i) =>
    ({i, name, file, line, time, status, out: [], in: []}));
  for (const [a, b, guessed] of G.calls) {
    nodes[a].out.push({n: nodes[b], guessed});
    if (a !== b) nodes[b].in.push({n: nodes[a], guessed});
  }
  const $ = id => document.getElementById(id);
  const svg = $('cg-svg'), tip = $('cg-tip'), note = $('cg-note'), back = $('cg-back');
  const find = $('cg-find'), body = document.querySelector('#cg-list tbody');
  const W = 760, BOX = 40, PITCH = 50, TOP = 30, SIDE = 220, MID = 240, CAP = 15;
  const X = [0, SIDE + (W - 2 * SIDE - MID) / 2, W - SIDE];
  let here = null, show = 'all', open = {in: false, out: false};
  const trail = [];

  function el(tag, attrs, parent, text) {
    const e = document.createElementNS(NS, tag);
    for (const k in attrs) e.setAttribute(k, attrs[k]);
    if (text !== undefined) e.textContent = text;
    if (parent) parent.appendChild(e);
    return e;
  }
  const cut = (s, n) => s.length > n ? s.slice(0, n - 1) + '\u2026' : s;
  const label = n => n.status ? STATUS[n.status] : n.time;

  function tipFor(g, n, guessed) {
    const show = () => {
      tip.replaceChildren();
      const b = document.createElement('b'); b.textContent = n.name; tip.appendChild(b);
      const lines = [n.file + ':' + n.line, 'time ' + n.time,
                     'called by ' + n.in.length + ', calls ' + n.out.filter(c => c.n !== n).length];
      if (n.status) lines.unshift('\u2298 ' + STATUS[n.status]);
      if (guessed) lines.push('matched by name only, so maybe a different function');
      for (const t of lines) { const d = document.createElement('div'); d.textContent = t; tip.appendChild(d); }
      const box = g.getBoundingClientRect(), wrap = svg.parentNode.getBoundingClientRect();
      tip.hidden = false;
      let left = box.left - wrap.left, top = box.bottom - wrap.top + 6;
      left = Math.max(4, Math.min(left, wrap.width - tip.offsetWidth - 4));
      if (top + tip.offsetHeight > wrap.height) top = box.top - wrap.top - tip.offsetHeight - 6;
      tip.style.left = left + 'px'; tip.style.top = top + 'px';
    };
    const hide = () => { tip.hidden = true; };
    g.addEventListener('mouseenter', show); g.addEventListener('focus', show);
    g.addEventListener('mouseleave', hide); g.addEventListener('blur', hide);
  }

  function box(n, x, y, w, guessed, centre) {
    const g = el('g', {class: 'cg-node' + (centre ? ' here' : ''), transform: `translate(${x},${y})`}, svg);
    el('rect', {class: 'box', width: w, height: BOX, rx: 6}, g);
    if (n.status === 1 || n.status === 2) el('rect', {class: 'cg-bad', x: 1, y: 1, width: 4, height: BOX - 2, rx: 2}, g);
    el('text', {class: 'cg-name', x: 12, y: 17}, g, cut(n.name, centre ? 28 : 25));
    const meta = el('text', {class: 'cg-meta', x: 12, y: 32}, g);
    if (n.status === 1 || n.status === 2) el('tspan', {class: 'cg-bad'}, meta, '\u2298 ');
    el('tspan', {}, meta, label(n));
    if (guessed) el('tspan', {}, meta, ' \u00b7 by name');
    tipFor(g, n, guessed);
    if (!centre) {
      g.setAttribute('tabindex', '0'); g.setAttribute('role', 'button');
      g.setAttribute('aria-label', `${n.name}, ${label(n)}. Show its calls`);
      const go = () => { tip.hidden = true; pick(n); };
      g.addEventListener('click', go);
      g.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); go(); } });
    }
    return g;
  }

  function column(list, side, x, top) {
    el('text', {class: 'cg-head', x, y: 14}, svg, side === 'in' ? 'Called by' : 'Calls');
    if (!list.length) {
      el('text', {class: 'cg-meta', x, y: top + 24}, svg, side === 'in' ? 'no function here' : 'nothing in this project');
      return [];
    }
    const shown = open[side] ? list : list.slice(0, CAP), spots = [];
    shown.forEach((c, k) => { const y = top + k * PITCH; box(c.n, x, y, SIDE, c.guessed); spots.push([y + BOX / 2, c.guessed]); });
    if (shown.length < list.length) {
      const g = el('g', {class: 'cg-node', tabindex: 0, role: 'button', transform: `translate(${x},${top + shown.length * PITCH})`}, svg);
      el('rect', {class: 'box', width: SIDE, height: 30, rx: 6}, g);
      el('text', {class: 'cg-meta', x: 12, y: 19}, g, `+${list.length - shown.length} more`);
      const more = () => { open[side] = true; draw(); };
      g.addEventListener('click', more);
      g.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); more(); } });
    }
    return spots;
  }

  function draw() {
    const n = here; svg.replaceChildren(); tip.hidden = true;
    const ins = n.in.slice().sort((a, b) => a.guessed - b.guessed || a.n.name.localeCompare(b.n.name));
    const outs = n.out.filter(c => c.n !== n).sort((a, b) => a.guessed - b.guessed || a.n.name.localeCompare(b.n.name));
    const rows = (list, side) => !list.length ? 1 : open[side] || list.length <= CAP ? list.length : CAP + 1;
    const rin = rows(ins, 'in'), rout = rows(outs, 'out'), most = Math.max(rin, rout);
    svg.setAttribute('viewBox', `0 0 ${W} ${TOP + most * PITCH}`);
    svg.setAttribute('aria-label', `Calls to and from ${n.name}`);
    const cy = TOP + (most - 1) * PITCH / 2, top = r => TOP + (most - r) * PITCH / 2;  // shorter columns sit centred
    const left = column(ins, 'in', X[0], top(rin)), right = column(outs, 'out', X[2], top(rout));
    const edges = el('g', {}, svg); svg.insertBefore(edges, svg.firstChild);
    const curve = (x1, y1, x2, y2, guessed) => {
      const dx = (x2 - x1) / 2;
      el('path', {class: 'cg-edge', d: `M${x1},${y1} C${x1 + dx},${y1} ${x2 - dx},${y2} ${x2},${y2}`,
                  opacity: guessed ? 0.35 : 0.85}, edges);
    };
    for (const [y, guessed] of left) curve(X[0] + SIDE, y, X[1], cy + BOX / 2, guessed);
    for (const [y, guessed] of right) curve(X[1] + MID, cy + BOX / 2, X[2], y, guessed);
    box(n, X[1], cy, MID, false, true);
    if (n.out.some(c => c.n === n)) el('text', {class: 'cg-meta', x: X[1] + 12, y: cy + BOX + 16}, svg, '\u21bb calls itself');
    const words = [];
    if (!n.in.length) words.push(`No function in this project calls ${n.name}. Module-level code, other projects, a framework, or a reference passed around as a value may still use it.`);
    if (n.status === 2) words.push(`Only dead code calls it, so it goes when they do.`);
    note.textContent = words.join(' ');
    for (const row of body.children) row.setAttribute('aria-selected', row.node === n);
  }

  function pick(n, remember = true) {
    if (here && remember && here !== n) trail.push(here);
    here = n; open = {in: false, out: false}; back.disabled = !trail.length; draw();
  }
  back.addEventListener('click', () => { if (trail.length) pick(trail.pop(), false); back.disabled = !trail.length; });

  const order = nodes.slice().sort((a, b) =>
    ((b.status === 1 || b.status === 2) - (a.status === 1 || a.status === 2))
    || (b.in.length + b.out.length) - (a.in.length + a.out.length) || a.name.localeCompare(b.name));
  for (const n of order) {
    const tr = document.createElement('tr');
    tr.node = n; tr.tabIndex = 0;
    const cells = [n.name, n.status ? STATUS[n.status] : '', n.in.length,
                   n.out.filter(c => c.n !== n).length, n.time];
    cells.forEach((text, k) => {
      const td = document.createElement('td');
      if (k === 0) {
        const code = document.createElement('code'); code.textContent = text; td.appendChild(code);
        const where = document.createElement('div'); where.className = 'why'; where.textContent = n.file + ':' + n.line;
        td.appendChild(where);
      } else if (k === 1 && text) {
        const icon = document.createElement('span'); icon.textContent = '\u2298 ';
        if (n.status === 1 || n.status === 2) icon.className = 'cg-x';
        td.append(icon, text);  // the icon carries the colour; the words stay in text ink
      } else td.textContent = text;
      tr.appendChild(td);
    });
    const go = () => { pick(n); svg.parentNode.scrollIntoView({block: 'nearest'}); };
    tr.addEventListener('click', go);
    tr.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); go(); } });
    body.appendChild(tr);
  }
  const filter = () => {
    const q = find.value.toLowerCase();
    for (const row of body.children) {
      const n = row.node;
      row.hidden = (show !== 'all' && String(n.status) !== show)
        || (q && !(n.name + ' ' + n.file).toLowerCase().includes(q));
    }
  };
  for (const b of document.querySelectorAll('.cg-bar [data-show]'))
    b.addEventListener('click', () => {
      show = b.dataset.show; filter();
      for (const o of document.querySelectorAll('.cg-bar [data-show]')) o.setAttribute('aria-pressed', o === b);
    });
  find.addEventListener('input', filter);
  pick(order.find(n => n.status === 2) || order[0], false);
})();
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


def _json(data):
    """JSON that is safe inside a <script> element."""
    return json.dumps(data, separators=(",", ":")).replace("<", "\\u003c")


DEAD = {"unused function", "unused class"}
STATUS = ("", "unused", "dead chain", "public, no callers here")


def _graph(results, found):
    """Who calls whom, from the complexity pass, with the dead code marked."""
    spans = {}
    for f in found:
        if f.kind in DEAD:
            spans.setdefault(f.file, []).append((f.line, f.end))
    public = {(f.file, f.line) for f in found if f.kind == PUBLIC}
    where = {(r.file, r.line): i for i, r in enumerate(results)}
    calls, callers = [], [[] for _ in results]
    for i, r in enumerate(results):
        for c in r.calls:
            j = where.get((c["file"], c["line"]))
            if j is not None:
                calls.append([i, j, int(c["guessed"])])
                if j != i:
                    callers[j].append(i)
    dead = [any(a <= r.line <= b for a, b in spans.get(r.file, ())) for r in results]
    nodes = []
    for i, r in enumerate(results):
        status = (2 if any(dead[c] for c in callers[i]) else 1) if dead[i] else (
            3 if (r.file, r.line) in public else 0)
        time = r.time + ("~" if r.confidence != "high" else "")
        nodes.append([r.name, r.file, r.line, time, status])
    return {"nodes": nodes, "calls": calls, "status": STATUS}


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
    graph = _graph(results, found)
    marked = Counter(n[4] for n in graph["nodes"])
    callgraph = f"""<h2 id=callgraph>Call graph ({len(results)} functions, {len(graph['calls'])} calls)</h2>
<p class=sub>Pick a function to see what calls it and what it calls. <span class=cg-x>&#8856;</span>
marks code nothing live calls. A fainter line is a call matched by name only, so it may
belong to another function with the same name.</p>
<section class=cg aria-label="Call graph">
<div class=cg-bar role=group aria-label="Show">
<button type=button data-show=all aria-pressed=true>All {len(results)}</button>
<button type=button data-show=1 aria-pressed=false>Unused {marked[1]}</button>
<button type=button data-show=2 aria-pressed=false>Dead chains {marked[2]}</button>
<input id=cg-find placeholder="Find a function" aria-label="Find a function">
<button type=button id=cg-back disabled>&larr; Back</button></div>
<div class=cg-view><svg id=cg-svg role=group></svg><div id=cg-tip class=cg-tip hidden></div>
<p id=cg-note class=cg-note></p></div>
<div class=cg-wrap><table id=cg-list><thead><tr><th>Function</th><th>Status</th>
<th>Called by</th><th>Calls</th><th>Time</th></tr></thead><tbody></tbody></table></div>
</section><script type="application/json" id=cg-data>{_json(graph)}</script>""" if results else ""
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
{callgraph}
<footer>Made by codebroom. Findings are suggestions: review them, and use
<code>codebroom clean --test</code> so a bad removal is undone.</footer>
</main><script type="application/json" id=data>{data}</script><script>{SCRIPT}{GRAPH_SCRIPT}</script>
</body></html>
"""
