'use strict';
// codebroom in VS Code: dead code faded out with quick fixes, Big-O above each function,
// and the HTML report one click away. All the analysis is codebroom's own command line.

const vscode = require('vscode');
const cp = require('child_process');
const crypto = require('crypto');
const os = require('os');
const path = require('path');
const lib = require('./lib');

const SEVERITY = {
  hint: vscode.DiagnosticSeverity.Hint,
  information: vscode.DiagnosticSeverity.Information,
  warning: vscode.DiagnosticSeverity.Warning,
};
const FAR = 1e6; // past the end of any line; VS Code clamps it

let output, collection, status;
const lensItems = new Map(); // document uri -> lens data
const fixes = new Map();     // document uri -> {version, items}
const running = new Map();   // folder + command -> child process
const timers = new Map();    // folder -> pending scan
const counts = new Map();    // folder -> {dead, slow}
const lensChanged = new vscode.EventEmitter();
let warnedMissing = false;

function settings(folder) {
  return vscode.workspace.getConfiguration('codebroom', folder && folder.uri);
}

function folderOf(uri) {
  return vscode.workspace.getWorkspaceFolder(uri);
}

function inside(uri, folder) {
  const root = folder.uri.toString().replace(/\/?$/, '/');
  return uri.toString().startsWith(root);
}

/** The ways to start codebroom, in order: the setting, the PATH, the Python extension's interpreter. */
async function commands(folder) {
  const set = settings(folder).get('command');
  if (Array.isArray(set) && set.length) return [set];
  const found = [['codebroom']];
  const python = vscode.extensions.getExtension('ms-python.python');
  if (python) {
    try {
      const api = python.isActive ? python.exports : await python.activate();
      const env = api && api.environments && api.environments.getActiveEnvironmentPath(folder.uri);
      if (env && env.path) found.push([env.path, '-m', 'codebroom']);
    } catch (e) {
      output.appendLine(`Couldn't ask the Python extension for its interpreter: ${e.message}`);
    }
  }
  return found;
}

function exec(cmd, args, cwd, key) {
  return new Promise((resolve, reject) => {
    const env = {...process.env, PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1', NO_COLOR: '1'};
    const child = cp.execFile(cmd[0], [...cmd.slice(1), ...args],
      {cwd, env, maxBuffer: 512 * 1024 * 1024, windowsHide: true},
      (error, stdout, stderr) => {
        if (running.get(key) === child) running.delete(key);
        if (error && error.code === 'ENOENT') return reject(Object.assign(new Error('not found'), {missing: true}));
        if (error && (error.killed || error.signal)) return reject(Object.assign(new Error('stopped'), {stopped: true}));
        if (error) return reject(new Error((stderr || stdout || String(error)).trim().split('\n').slice(-4).join('\n')));
        resolve(stdout);
      });
    const previous = running.get(key);
    if (previous) previous.kill();
    running.set(key, child);
  });
}

async function codebroom(folder, args, what) {
  const key = `${folder.uri.toString()}|${what}`;
  for (const cmd of await commands(folder)) {
    try {
      return await exec(cmd, args, folder.uri.fsPath, key);
    } catch (e) {
      if (!e.missing) throw e;
    }
  }
  if (!warnedMissing) {
    warnedMissing = true;
    vscode.window.showWarningMessage(
      'codebroom isn\'t installed where VS Code can find it. Install it with `pip install codebroom` ' +
      'in this project\'s environment, or set `codebroom.command`.', 'Open settings')
      .then(choice => choice && vscode.commands.executeCommand('workbench.action.openSettings', 'codebroom.command'));
  }
  throw Object.assign(new Error('codebroom not found'), {stopped: true});
}

function json(text) {
  try {
    return JSON.parse(text);
  } catch {
    throw new Error(`codebroom printed something that isn't JSON: ${text.slice(0, 200)}`);
  }
}

async function scan(folder) {
  // Fixes are only offered on the exact text codebroom read: remember each open file's version.
  const versions = new Map();
  for (const doc of vscode.workspace.textDocuments) {
    if (inside(doc.uri, folder)) versions.set(doc.uri.toString(), doc.isDirty ? -1 : doc.version);
  }
  status.text = '$(sync~spin) codebroom';
  status.show();
  const lensMode = settings(folder).get('complexityLenses');
  try {
    const [report, results] = await Promise.all([
      codebroom(folder, ['scan', '.', '--json'], 'scan').then(json),
      lensMode === 'off' ? [] : codebroom(folder, ['complexity', '.', '--json'], 'complexity').then(json),
    ]);
    show(folder, report, results, versions, lensMode);
  } catch (e) {
    if (e.stopped) return;
    output.appendLine(`codebroom failed in ${folder.uri.fsPath}:\n${e.message}`);
    status.text = '$(warning) codebroom';
    status.tooltip = 'codebroom failed: see the codebroom output';
    status.command = 'codebroom.showOutput';
  }
}

function show(folder, report, results, versions, lensMode) {
  const stale = [];
  collection.forEach(uri => { if (inside(uri, folder)) stale.push(uri); });
  for (const uri of stale) collection.delete(uri);
  for (const key of [...fixes.keys(), ...lensItems.keys()]) {
    if (inside(vscode.Uri.parse(key), folder)) { fixes.delete(key); lensItems.delete(key); }
  }
  const uriOf = file => vscode.Uri.joinPath(folder.uri, ...file.split('/'));
  const severity = SEVERITY[settings(folder).get('severity')] ?? SEVERITY.hint;
  for (const [file, items] of lib.diagnostics(report, {showPublic: settings(folder).get('showPublic')})) {
    const uri = uriOf(file);
    collection.set(uri, items.map(item => {
      const d = new vscode.Diagnostic(new vscode.Range(item.line, 0, item.end, FAR), item.message,
                                      item.slow ? SEVERITY.information : severity);
      d.source = 'codebroom';
      d.code = item.code;
      if (item.dead) d.tags = [vscode.DiagnosticTag.Unnecessary];
      return d;
    }));
    const fixable = items.filter(i => i.fix);
    if (fixable.length) fixes.set(uri.toString(), {version: versions.get(uri.toString()), items: fixable});
  }
  for (const lens of lib.lenses(results, lensMode)) {
    const key = uriOf(lens.file).toString();
    if (!lensItems.has(key)) lensItems.set(key, []);
    lensItems.get(key).push(lens);
  }
  lensChanged.fire();
  counts.set(folder.uri.toString(), lib.summary(report));
  let dead = 0, slow = 0;
  for (const c of counts.values()) { dead += c.dead; slow += c.slow; }
  status.text = `$(trash) ${dead}`;
  status.tooltip = `codebroom: ${dead} finding${dead === 1 ? '' : 's'} that can go, ${slow} slow spot${slow === 1 ? '' : 's'}. Click for the HTML report.`;
  status.command = 'codebroom.report';
}

function later(folder, delay = 1200) {
  const key = folder.uri.toString();
  clearTimeout(timers.get(key));
  timers.set(key, setTimeout(() => { timers.delete(key); scan(folder); }, delay));
}

function scanAll() {
  for (const folder of vscode.workspace.workspaceFolders || []) scan(folder);
}

/** Fixes for this document, if it still holds the text codebroom read. */
function current(document) {
  const entry = fixes.get(document.uri.toString());
  if (!entry || document.isDirty) return [];
  return entry.version === undefined || entry.version === document.version ? entry.items : [];
}

function replace(edit, document, item) {
  const range = new vscode.Range(item.fix.line, 0, item.fix.end, 0);
  edit.replace(document.uri, document.validateRange(range), item.fix.text);
}

function fixAll(document, items) {
  const edit = new vscode.WorkspaceEdit();
  const {applied} = lib.applyFixes(Array(document.lineCount).fill(''), items.map(i => i.fix));
  for (const fix of applied) replace(edit, document, {fix});
  return edit;
}

const fixer = {
  provideCodeActions(document, range, context) {
    const items = current(document);
    const actions = [];
    for (const item of items) {
      if (item.end < range.start.line || item.line > range.end.line) continue;
      const action = new vscode.CodeAction(item.title, vscode.CodeActionKind.QuickFix);
      action.edit = new vscode.WorkspaceEdit();
      replace(action.edit, document, item);
      action.diagnostics = context.diagnostics.filter(
        d => d.source === 'codebroom' && d.range.start.line === item.line);
      action.isPreferred = true;
      actions.push(action);
    }
    const safe = items.filter(i => i.safe);
    if (safe.length && (actions.length || context.only)) {
      const all = new vscode.CodeAction(`Apply all ${safe.length} safe codebroom fixes in this file`,
                                        vscode.CodeActionKind.SourceFixAll.append('codebroom'));
      all.edit = fixAll(document, safe);
      actions.push(all);
    }
    return actions;
  },
};

const lenses = {
  onDidChangeCodeLenses: lensChanged.event,
  provideCodeLenses(document) {
    return (lensItems.get(document.uri.toString()) || [])
      .filter(item => item.line < document.lineCount)
      .map(item => new vscode.CodeLens(new vscode.Range(item.line, 0, item.line, 0),
                                       {title: item.title, command: 'codebroom.explain', arguments: [item]}));
  },
};

async function report() {
  const folders = vscode.workspace.workspaceFolders || [];
  const editor = vscode.window.activeTextEditor;
  const folder = (editor && folderOf(editor.document.uri)) || folders[0];
  if (!folder) return vscode.window.showInformationMessage('Open a folder to get a codebroom report.');
  const id = crypto.createHash('sha1').update(folder.uri.toString()).digest('hex').slice(0, 10);
  const file = path.join(os.tmpdir(), `codebroom-report-${id}.html`);
  await vscode.window.withProgress(
    {location: vscode.ProgressLocation.Notification, title: 'codebroom: writing the report'},
    () => codebroom(folder, ['report', '.', '-o', file], 'report'));
  await vscode.env.openExternal(vscode.Uri.file(file));
}

function activate(context) {
  output = vscode.window.createOutputChannel('codebroom');
  collection = vscode.languages.createDiagnosticCollection('codebroom');
  status = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 50);
  status.name = 'codebroom';
  const watcher = vscode.workspace.createFileSystemWatcher('**/*.py');
  const touched = uri => {
    const folder = folderOf(uri);
    if (folder && settings(folder).get('scanOnSave')) later(folder);
  };
  context.subscriptions.push(
    output, collection, status, watcher, lensChanged,
    watcher.onDidCreate(touched), watcher.onDidDelete(touched), watcher.onDidChange(touched),
    vscode.workspace.onDidSaveTextDocument(doc => touched(doc.uri)),
    vscode.workspace.onDidChangeConfiguration(e => { if (e.affectsConfiguration('codebroom')) scanAll(); }),
    vscode.workspace.onDidChangeWorkspaceFolders(scanAll),
    vscode.languages.registerCodeActionsProvider({language: 'python'}, fixer, {
      providedCodeActionKinds: [vscode.CodeActionKind.QuickFix, vscode.CodeActionKind.SourceFixAll.append('codebroom')],
    }),
    vscode.languages.registerCodeLensProvider({language: 'python'}, lenses),
    vscode.commands.registerCommand('codebroom.scan', scanAll),
    vscode.commands.registerCommand('codebroom.showOutput', () => output.show()),
    vscode.commands.registerCommand('codebroom.report', () => report().catch(e => {
      if (!e.stopped) vscode.window.showErrorMessage(`codebroom report failed: ${e.message}`);
    })),
    vscode.commands.registerCommand('codebroom.fixFile', async () => {
      const editor = vscode.window.activeTextEditor;
      const items = editor ? current(editor.document).filter(i => i.safe) : [];
      if (!items.length) {
        return vscode.window.showInformationMessage(editor && editor.document.isDirty
          ? 'Save the file first, so codebroom can check it again.'
          : 'codebroom has no safe fixes for this file.');
      }
      await vscode.workspace.applyEdit(fixAll(editor.document, items));
    }),
    vscode.commands.registerCommand('codebroom.explain', item => vscode.window.showInformationMessage(
      `${item.name}: ${item.title}`, {modal: true, detail: item.detail.join('\n') || 'No loops or calls that grow.'})),
  );
  scanAll();
}

function deactivate() {
  for (const child of running.values()) child.kill();
  for (const timer of timers.values()) clearTimeout(timer);
}

module.exports = {activate, deactivate};
