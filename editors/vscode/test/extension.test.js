'use strict';
// Runs extension.js against fake-vscode.js and the real codebroom.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const os = require('os');
const path = require('path');
const Module = require('module');

const python = process.env.CODEBROOM_PYTHON; // a Python that has codebroom installed

const resolve = Module._resolveFilename;
Module._resolveFilename = function (request, ...rest) {
  return request === 'vscode' ? require.resolve('./fake-vscode') : resolve.call(this, request, ...rest);
};
const vscode = require('./fake-vscode');

async function until(check, ms = 90000) {
  const start = Date.now();
  while (!check()) {
    if (Date.now() - start > ms) throw new Error(`timed out; log:\n${vscode.state.log.join('\n')}`);
    await new Promise(r => setTimeout(r, 100));
  }
}

const SOURCE = [
  'import os',
  '',
  '',
  'def total(rows):',
  '    return sum(sorted(r["price"] for r in rows))',
  '',
  '',
  'def old_export(rows):',
  '    return ",".join(map(str, rows))',
  '',
  '',
  'print(total([]))',
  '',
].join('\n');

test('the extension shows what codebroom finds and fixes only text it has read',
  {skip: !python && 'set CODEBROOM_PYTHON to a Python that has codebroom installed'}, async () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'codebroom-ext-'));
    const file = path.join(dir, 'shop.py');
    fs.writeFileSync(file, SOURCE);
    vscode.state.config.command = [python, '-m', 'codebroom'];
    vscode.workspace.workspaceFolders = [{uri: vscode.Uri.file(dir), name: 'shop', index: 0}];
    vscode.workspace.textDocuments = [vscode.document(file, {version: 3})];
    const extension = require('../extension');
    extension.activate({subscriptions: []});
    try {
      await until(() => /^\$\((trash|warning)\)/.test(vscode.state.status.text));
      assert.equal(vscode.state.status.text, '$(trash) 2', vscode.state.log.join('\n'));

      const diagnostics = vscode.state.diagnostics.get(vscode.Uri.file(file).toString());
      assert.deepEqual(diagnostics.map(d => [d.range.start.line, d.range.end.line, d.message, d.severity, d.tags]), [
        [0, 0, 'Unused import: os', vscode.DiagnosticSeverity.Hint, [vscode.DiagnosticTag.Unnecessary]],
        [7, 8, 'Unused function: old_export', vscode.DiagnosticSeverity.Hint, [vscode.DiagnosticTag.Unnecessary]],
      ]);

      const saved = vscode.document(file, {version: 3});
      const lenses = vscode.state.lenses[0].provideCodeLenses(saved);
      assert.deepEqual(lenses.map(l => [l.range.start.line, l.command.title]), [
        [3, 'O(n log n) time \u00b7 O(n) space'],
        [7, 'O(n) time \u00b7 O(n) space'],
      ]);

      const fixer = vscode.state.actions[0];
      const at = line => ({start: {line}, end: {line}});
      const actions = fixer.provideCodeActions(saved, at(0), {diagnostics});
      assert.deepEqual(actions.map(a => a.title),
                       ['Remove unused import `os`', 'Apply all 1 safe codebroom fixes in this file']);
      assert.equal(vscode.applied(saved, actions[0].edit), SOURCE.split('\n').slice(3).join('\n'));
      const removeFunction = fixer.provideCodeActions(saved, at(8), {diagnostics})[0];
      assert.equal(removeFunction.title, 'Remove unused function `old_export`');
      assert.equal(vscode.applied(saved, removeFunction.edit),
                   SOURCE.split('\n').slice(0, 7).concat(SOURCE.split('\n').slice(11)).join('\n'));

      // edited since codebroom read it: no fixes until it has looked again
      assert.deepEqual(fixer.provideCodeActions(vscode.document(file, {version: 4}), at(0), {diagnostics}), []);
      assert.deepEqual(fixer.provideCodeActions(vscode.document(file, {version: 3, isDirty: true}), at(0), {diagnostics}), []);

      vscode.window.activeTextEditor = {document: saved};
      await vscode.state.commands.get('codebroom.fixFile')();
      assert.equal(vscode.applied(saved, vscode.state.applied[0]), SOURCE.split('\n').slice(3).join('\n'));

      await vscode.state.commands.get('codebroom.report')();
      assert.equal(vscode.state.opened.length, 1);
      assert.match(fs.readFileSync(vscode.state.opened[0].fsPath, 'utf8'), /id=cg-data/);
    } finally {
      extension.deactivate();
      fs.rmSync(dir, {recursive: true, force: true});
    }
  });
