'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const lib = require('../lib');

const report = {
  flagged_lines: 9,
  findings: [
    {kind: 'unused import', rule: 'unused-import', file: 'pkg/a.py', line: 1, end: 1, name: 'os',
     message: 'os', safe: true, fix: {line: 1, end: 2, text: ''}},
    {kind: 'unused function', rule: 'unused-function', file: 'pkg/a.py', line: 5, end: 9,
     name: 'old', message: 'old', safe: false},
    {kind: 'unreachable code', rule: 'unreachable-code', file: 'pkg/b.py', line: 3, end: 3,
     name: '', message: 'after `return` on line 2', safe: true, fix: {line: 3, end: 3, text: ''}},
    {kind: 'slow code', rule: 'slow-code', file: 'pkg/b.py', line: 7, end: 7, name: 'f',
     message: '`x in items` scans the list each time: O(n*m).', safe: false},
    {kind: 'public, unused inside this project', rule: 'public-unused', file: 'pkg/b.py',
     line: 10, end: 12, name: 'api', message: 'api', safe: false},
  ],
};

test('findings become whole-line, 0-based diagnostics grouped by file', () => {
  const byFile = lib.diagnostics(report);
  assert.deepEqual([...byFile.keys()], ['pkg/a.py', 'pkg/b.py']);
  const [imp, fn] = byFile.get('pkg/a.py');
  assert.deepEqual([imp.line, imp.end, imp.message, imp.dead], [0, 0, 'Unused import: os', true]);
  assert.deepEqual(imp.fix, {line: 0, end: 2, text: ''});
  assert.equal(imp.safe, true);
  assert.equal(imp.title, 'Remove unused import `os`');
  assert.deepEqual([fn.line, fn.end, fn.fix, fn.title, fn.safe], [4, 8, null, null, false]);
});

test('slow code is not dead, and public names are hidden unless asked for', () => {
  const b = lib.diagnostics(report).get('pkg/b.py');
  assert.deepEqual(b.map(d => [d.code, d.dead, d.slow]),
                   [['unreachable-code', true, false], ['slow-code', false, true]]);
  assert.equal(b[0].title, 'Remove unreachable code');
  const all = lib.diagnostics(report, {showPublic: true}).get('pkg/b.py');
  assert.deepEqual(all.map(d => d.code), ['unreachable-code', 'slow-code', 'public-unused']);
  assert.equal(all[2].dead, false);
});

test('the status bar counts dead findings and slow spots', () => {
  assert.deepEqual(lib.summary(report), {dead: 3, slow: 1, lines: 9});
});

test('lenses skip O(1) functions by default and mark estimates', () => {
  const results = [
    {name: 'f', file: 'a.py', line: 3, time: 'O(n log n)', space: 'O(n)', confidence: 'high',
     why: ['line 4: sorted(xs)'], legend: {n: 'len(xs)'}, assumptions: []},
    {name: 'g', file: 'a.py', line: 9, time: 'O(1)', space: 'O(1)', confidence: 'high',
     why: [], legend: {}, assumptions: []},
    {name: 'h', file: 'a.py', line: 12, time: 'O(n)', space: 'O(1)', confidence: 'medium',
     why: [], legend: {}, assumptions: ['items is a list']},
  ];
  const shown = lib.lenses(results);
  assert.deepEqual(shown.map(l => [l.name, l.line, l.title]),
                   [['f', 2, 'O(n log n) time \u00b7 O(n) space'], ['h', 11, 'O(n)~ time \u00b7 O(1) space']]);
  assert.deepEqual(shown[0].detail, ['n = len(xs)', 'line 4: sorted(xs)']);
  assert.deepEqual(shown[1].detail, ['assumes items is a list']);
  assert.equal(lib.lenses(results, 'all').length, 3);
  assert.equal(lib.lenses(results, 'off').length, 0);
});

test('fixes apply from the bottom up and skip overlaps', () => {
  const lines = ['import os\n', 'import sys\n', '\n', 'x = 1\n', 'y = 2\n'];
  const {lines: out, applied} = lib.applyFixes(lines, [
    {line: 0, end: 1, text: ''},
    {line: 3, end: 5, text: 'pass\n'},
    {line: 4, end: 5, text: ''},
  ]);
  assert.deepEqual(out, ['import sys\n', '\n', 'pass\n']);
  assert.equal(applied.length, 2);
});
