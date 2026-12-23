'use strict';
// Just enough of the VS Code API to run extension.js in plain Node.
const fs = require('fs');
const path = require('path');
const url = require('url');

const pkg = require('../package.json');
const defaults = Object.fromEntries(Object.entries(pkg.contributes.configuration.properties)
  .map(([key, spec]) => [key.replace(/^codebroom\./, ''), spec.default]));

const state = {
  config: {}, diagnostics: new Map(), commands: new Map(), actions: [], lenses: [],
  messages: [], opened: [], applied: [], log: [], status: null,
};

class Position {
  constructor(line, character) { this.line = line; this.character = character; }
}

class Range {
  constructor(a, b, c, d) {
    if (a instanceof Position) { this.start = a; this.end = b; } else {
      this.start = new Position(a, b); this.end = new Position(c, d);
    }
  }
}

class Uri {
  constructor(fsPath) { this.fsPath = fsPath; }
  static file(p) { return new Uri(path.resolve(p)); }
  static parse(text) { return new Uri(url.fileURLToPath(text)); }
  static joinPath(base, ...parts) { return new Uri(path.join(base.fsPath, ...parts)); }
  toString() { return url.pathToFileURL(this.fsPath).href; }
}

class CodeActionKind {
  constructor(value) { this.value = value; }
  append(part) { return new CodeActionKind(`${this.value}.${part}`); }
}
CodeActionKind.QuickFix = new CodeActionKind('quickfix');
CodeActionKind.SourceFixAll = new CodeActionKind('source.fixAll');

class EventEmitter {
  constructor() { this.listeners = []; this.event = l => { this.listeners.push(l); return {dispose() {}}; }; }
  fire(e) { for (const l of this.listeners) l(e); }
  dispose() {}
}

class WorkspaceEdit {
  constructor() { this.edits = []; }
  replace(uri, range, text) { this.edits.push({uri, range, text}); }
}

const disposable = {dispose() {}};
const event = () => disposable;

/** A saved document, as VS Code would hand it to a provider. */
function document(file, {version = 1, isDirty = false} = {}) {
  const text = fs.readFileSync(file, 'utf8');
  const lines = text.split('\n');
  return {
    uri: Uri.file(file), version, isDirty, lineCount: lines.length, text,
    validateRange(r) {
      const last = lines.length - 1;
      const clamp = p => (p.line > last ? new Position(last, lines[last].length)
        : new Position(p.line, Math.min(p.character, lines[p.line].length)));
      return new Range(clamp(r.start), clamp(r.end));
    },
  };
}

/** The text after applying a WorkspaceEdit's replacements to a document. */
function applied(doc, edit) {
  const lines = doc.text.split('\n');
  const offset = p => lines.slice(0, p.line).reduce((n, l) => n + l.length + 1, 0) + p.character;
  let text = doc.text;
  for (const e of edit.edits.slice().sort((a, b) => offset(b.range.start) - offset(a.range.start))) {
    text = text.slice(0, offset(e.range.start)) + e.text + text.slice(offset(e.range.end));
  }
  return text;
}

module.exports = {
  state, document, applied, Position, Range, Uri, CodeActionKind, EventEmitter, WorkspaceEdit,
  Diagnostic: class { constructor(range, message, severity) { Object.assign(this, {range, message, severity}); } },
  DiagnosticSeverity: {Error: 0, Warning: 1, Information: 2, Hint: 3},
  DiagnosticTag: {Unnecessary: 1, Deprecated: 2},
  CodeAction: class { constructor(title, kind) { this.title = title; this.kind = kind; } },
  CodeLens: class { constructor(range, command) { this.range = range; this.command = command; } },
  StatusBarAlignment: {Left: 1, Right: 2},
  ProgressLocation: {Notification: 15},
  languages: {
    createDiagnosticCollection: () => ({
      set: (uri, list) => state.diagnostics.set(uri.toString(), list),
      delete: uri => state.diagnostics.delete(uri.toString()),
      forEach: cb => { for (const [key, list] of [...state.diagnostics]) cb(Uri.parse(key), list); },
      dispose() {},
    }),
    registerCodeActionsProvider: (selector, provider) => { state.actions.push(provider); return disposable; },
    registerCodeLensProvider: (selector, provider) => { state.lenses.push(provider); return disposable; },
  },
  window: {
    createOutputChannel: () => ({appendLine: line => state.log.push(line), show() {}, dispose() {}}),
    createStatusBarItem: () => (state.status = {text: '', show() {}, dispose() {}}),
    showWarningMessage: async message => { state.messages.push(message); },
    showInformationMessage: async message => { state.messages.push(message); },
    showErrorMessage: async message => { state.messages.push(message); },
    withProgress: (options, task) => task(),
    activeTextEditor: undefined,
  },
  workspace: {
    workspaceFolders: [],
    textDocuments: [],
    getConfiguration: () => ({get: key => (key in state.config ? state.config[key] : defaults[key])}),
    getWorkspaceFolder(uri) {
      return this.workspaceFolders.find(f => uri.fsPath.startsWith(f.uri.fsPath + path.sep));
    },
    createFileSystemWatcher: () => ({onDidCreate: event, onDidDelete: event, onDidChange: event, dispose() {}}),
    onDidSaveTextDocument: event,
    onDidChangeConfiguration: event,
    onDidChangeWorkspaceFolders: event,
    applyEdit: async edit => { state.applied.push(edit); return true; },
  },
  commands: {
    registerCommand: (name, fn) => { state.commands.set(name, fn); return disposable; },
    executeCommand: async () => {},
  },
  extensions: {getExtension: () => undefined},
  env: {openExternal: async uri => { state.opened.push(uri); return true; }},
};
