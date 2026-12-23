'use strict';
// What the extension shows, worked out from codebroom's JSON. Nothing here touches the
// VS Code API, so `node --test` can check it.

const PUBLIC = 'public, unused inside this project';
const SLOW = 'slow code';
const NOT_DEAD = new Set([PUBLIC, SLOW, 'duplicate function']);

function capital(text) {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** One message per finding, e.g. "Unused import: os". */
function describe(f) {
  if (f.kind === SLOW) return f.message;
  return f.message ? `${capital(f.kind)}: ${f.message}` : capital(f.kind);
}

/**
 * Findings grouped by file, as plain data: 0-based whole-line ranges, whether the code is
 * dead (shown faded), and the edit `codebroom clean` would make, if it would make one.
 */
function diagnostics(report, {showPublic = false} = {}) {
  const byFile = new Map();
  for (const f of report.findings || []) {
    if (f.kind === PUBLIC && !showPublic) continue;
    const item = {
      line: f.line - 1,
      end: Math.max(f.line, f.end || f.line) - 1,
      message: describe(f),
      code: f.rule,
      dead: !NOT_DEAD.has(f.kind),
      slow: f.kind === SLOW,
      fix: f.fix ? {line: f.fix.line - 1, end: f.fix.end, text: f.fix.text} : null,
      safe: Boolean(f.safe && f.fix), // `clean` makes it without being asked to be aggressive
      title: f.fix ? fixTitle(f) : null,
    };
    if (!byFile.has(f.file)) byFile.set(f.file, []);
    byFile.get(f.file).push(item);
  }
  return byFile;
}

function fixTitle(f) {
  return f.name ? `Remove ${f.kind} \`${f.name}\`` : `Remove ${f.kind}`;
}

/** Which complexity results get a lens: "all", "nonConstant" (the default) or "off". */
function lenses(results, mode = 'nonConstant') {
  if (mode === 'off') return [];
  return (results || [])
    .filter(r => mode === 'all' || r.time !== 'O(1)' || r.space !== 'O(1)')
    .map(r => ({
      file: r.file,
      line: r.line - 1,
      title: `${r.time}${r.confidence === 'high' ? '' : '~'} time \u00b7 ${r.space} space`,
      name: r.name,
      detail: [
        ...Object.entries(r.legend || {}).map(([k, v]) => `${k} = ${v}`),
        ...(r.why || []),
        ...(r.assumptions || []).map(a => `assumes ${a}`),
      ],
    }));
}

/** Count for the status bar: dead findings and slow spots. */
function summary(report) {
  let dead = 0, slow = 0;
  for (const f of report.findings || []) {
    if (f.kind === SLOW) slow += 1;
    else if (!NOT_DEAD.has(f.kind)) dead += 1;
  }
  return {dead, slow, lines: report.flagged_lines || 0};
}

/**
 * Apply fixes (0-based line ranges against the same text) to a list of lines in the order
 * `codebroom clean` uses: the range ending last first, the earlier start on a tie, skipping
 * any range that overlaps one already applied.
 */
function applyFixes(lines, fixes) {
  const out = lines.slice();
  let floor = Infinity;
  const applied = [];
  for (const fix of fixes.slice().sort((a, b) => b.end - a.end || a.line - b.line)) {
    if (fix.end > floor) continue;
    out.splice(fix.line, fix.end - fix.line, ...(fix.text ? splitKeep(fix.text) : []));
    floor = fix.line;
    applied.push(fix);
  }
  return {lines: out, applied};
}

function splitKeep(text) {
  return text.match(/[^\n]*\n|[^\n]+$/g) || [];
}

module.exports = {describe, diagnostics, lenses, summary, applyFixes, splitKeep, PUBLIC, SLOW};
