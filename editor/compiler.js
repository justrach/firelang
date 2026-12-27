'use strict';

const { execFile } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const { URI } = require('vscode-uri');

const suffix = process.platform === 'win32' ? '.exe' : '';
const limit = 1024 * 1024; // what the compiler accepts

// Never search relative to the document or run a project's launcher.
function compilerPath(configured) {
  const setting = configured || process.env.FIRE_COMPILER;
  if (setting) {
    if (!path.isAbsolute(setting)) throw new Error('fire.compilerPath must be absolute.');
    if (fs.existsSync(setting)) return fs.realpathSync(setting);
  } else {
    for (const dir of (process.env.PATH || '').split(path.delimiter)) {
      if (!path.isAbsolute(dir)) continue;
      const launcher = path.join(dir, suffix ? 'fire.cmd' : 'fire');
      if (!fs.existsSync(launcher)) continue;
      const root = path.dirname(fs.realpathSync(launcher));
      const kit = suffix ? path.resolve(root, '../lib/fire') : root;
      for (const base of new Set([kit, root])) {
        const binary = path.join(base, '.fire-build', 'firec' + suffix);
        if (fs.existsSync(binary)) return fs.realpathSync(binary);
      }
    }
  }
  throw new Error('Fire compiler not found. Set fire.compilerPath to the native .fire-build/firec' + suffix + '.');
}

function run(binary, arg, input, cwd, signal) {
  const env = {};
  for (const key of ['SystemRoot', 'WINDIR', 'TEMP', 'TMP', 'TMPDIR']) {
    if (process.env[key]) env[key] = process.env[key];
  }
  return new Promise((resolve, reject) => {
    const child = execFile(binary, [arg], {
      cwd, env, signal, timeout: 15000, windowsHide: true, maxBuffer: 8 * 1024 * 1024,
    }, (error, stdout, stderr) => {
      if (error && typeof error.code !== 'number') {
        reject(new Error(`${path.basename(binary)}: ${error.killed ? 'check timed out' : error.code || error.signal}`));
      } else resolve({ failed: !!error, stdout, stderr });
    });
    // A rejected input or cancelled check may close the pipe early.
    child.stdin.on('error', error => { if (error.code !== 'EPIPE') reject(error); });
    child.stdin.end(input);
  });
}

function projectFile(uri) {
  const file = URI.parse(uri);
  if (file.scheme !== 'file') return;
  const dir = path.dirname(file.fsPath);
  const root = path.dirname(dir);
  const main = path.join(root, 'src', 'main.fire');
  if (file.fsPath === main || path.basename(dir) === 'tests') {
    return { root, main, test: file.fsPath !== main };
  }
}

async function projectPrefix(binary, project, documents, signal) {
  if (!project || !fs.existsSync(path.join(project.root, 'fire.toml'))) return { prefix: '', lockBytes: 0 };
  const { root, main, test } = project;
  let prefix = '';
  if (fs.lstatSync(path.join(root, 'fire.lock'), { throwIfNoEntry: false })) {
    const helper = path.join(path.dirname(binary), 'firepkg' + suffix);
    if (!fs.existsSync(helper)) throw new Error('fire.lock needs firepkg next to firec. Install the current Fire kit.');
    const result = await run(helper, 'editor-prefix', '', root, signal);
    if (result.failed) throw new Error(`fire.lock: ${result.stderr.trim() || 'could not validate libraries'}`);
    prefix = result.stdout;
  }
  const lockBytes = Buffer.byteLength(prefix);
  if (test) {
    const open = documents.all().find(d => URI.parse(d.uri).scheme === 'file' && URI.parse(d.uri).fsPath === main);
    if (open) prefix += open.getText();
    else {
      const stat = await fs.promises.lstat(main);
      if (!stat.isFile() || stat.size > limit) throw new Error('Expected a regular src/main.fire of at most 1 MiB.');
      prefix += await fs.promises.readFile(main, { encoding: 'utf8', signal });
    }
    prefix += '\n';
  }
  return { prefix, lockBytes };
}

// Proof events are not emitted in source order. Translate UTF-8 byte positions
// to UTF-16 offsets in a single pass over the document after sorting them.
function proofNotes(stderr, bytes, base) {
  const events = [...stderr.matchAll(/^fire-proof (\d+) ([^\r\n]+)$/gm)];
  const notes = new Map();
  let previous = 0, offset = 0;
  for (const [, at, message] of events.sort((a, b) => a[1] - b[1])) {
    const byte = Number(at) - base;
    if (byte < 0 || byte >= bytes.length) continue;
    offset += bytes.toString('utf8', previous, byte).length;
    previous = byte;
    if (!notes.has(offset)) notes.set(offset, new Set());
    notes.get(offset).add(message);
  }
  return notes;
}

async function check(state, configured, documents) {
  const signal = state.controller.signal;
  const binary = compilerPath(configured);
  const { prefix, lockBytes } = await projectPrefix(binary, state.project, documents, signal);
  const base = Buffer.byteLength(prefix);
  const bytes = Buffer.from(state.text);
  if (base + bytes.length > limit || bytes.includes(0) || prefix.includes('\0')) {
    throw new Error('Fire expects at most 1 MiB of source, including dependencies, with no NUL bytes.');
  }
  const std = await fs.promises.readFile(path.resolve(path.dirname(binary), '../std/std.fire'), { encoding: 'utf8', signal });
  signal.throwIfAborted();
  // Like the launcher, keep the standard library after the user's source.
  const { failed, stderr, stdout } = await run(binary, '--editor', prefix + state.text + '\n#std\n' + std,
    path.dirname(binary), signal);
  if (failed) {
    const error = /^firec: byte (\d+): ([^\r\n]+)/m.exec(stderr);
    if (!error) throw new Error(stderr.replace(/^fire-proof .*$/gm, '').trim() || 'Fire check failed.');
    if (error[2].startsWith('expected --check,')) throw new Error('Update firec: this version lacks --editor support.');
    const at = Number(error[1]);
    if (at < base) throw new Error(`${at < lockBytes ? 'fire.lock' : 'src/main.fire'}: ${error[2]}`);
    // Behind the buffer the compiler quotes the mark of the library. Say what the launcher says.
    const message = at < base + bytes.length ? error[2]
      : error[2].replace(/ \(line \d+, column \d+\): .*/, '') + ', at the end of the file';
    return { prefix, error: { offset: bytes.toString('utf8', 0, at - base).length, message } };
  }
  if (stdout) throw new Error('Unexpected compiler output. Check fire.compilerPath.');
  return { prefix, notes: proofNotes(stderr, bytes, base) };
}

module.exports = { check, projectFile };
