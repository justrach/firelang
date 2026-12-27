'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawn } = require('node:child_process');
const { createHash } = require('node:crypto');
const { createProtocolConnection, StreamMessageReader, StreamMessageWriter } = require('vscode-languageserver/node');
const { URI } = require('vscode-uri');

const repo = path.resolve(__dirname, '../..');
const server = path.join(process.env.FIRE_EXTENSION_DIR || path.join(repo, 'editor'), 'fire-lsp.js');
const compilerPath = path.join(repo, '.fire-build', process.platform === 'win32' ? 'firec.exe' : 'firec');
const fixture = name => fs.readFileSync(path.join(repo, 'examples', name + '.fire'), 'utf8');
function position(text, index) {
  assert.ok(index >= 0);
  const lines = text.slice(0, index).split('\n');
  return { line: lines.length - 1, character: lines.at(-1).length };
}

async function start(t, options = {}) {
  const child = spawn(process.execPath, [server, '--stdio'], { stdio: ['pipe', 'pipe', 'inherit'] });
  const rpc = createProtocolConnection(new StreamMessageReader(child.stdout), new StreamMessageWriter(child.stdin));
  t.after(async () => {
    try {
      if (child.exitCode === null) {
        await rpc.sendRequest('shutdown');
        await rpc.sendNotification('exit');
      }
    } finally {
      rpc.dispose();
      child.kill();
    }
  });
  rpc.listen();
  const { capabilities } = await rpc.sendRequest('initialize', {
    processId: process.pid, rootUri: null, capabilities: {}, initializationOptions: { compilerPath, ...options },
  });
  assert.equal(capabilities.hoverProvider, true);
  await rpc.sendNotification('initialized', {});
  function diagnostics(uri, version, predicate = () => true) {
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('No diagnostics for ' + uri)), 10000);
      const sub = rpc.onNotification('textDocument/publishDiagnostics', event => {
        if (event.uri === uri && event.version === version && predicate(event.diagnostics)) {
          clearTimeout(timer);
          sub.dispose();
          resolve(event.diagnostics);
        }
      });
    });
  }
  async function open(uri, text) {
    const ready = diagnostics(uri, 1);
    await rpc.sendNotification('textDocument/didOpen', { textDocument: { uri, text, languageId: 'fire', version: 1 } });
    return ready;
  }
  const request = (method, uri, text, index) => rpc.sendRequest('textDocument/' + method, {
    textDocument: { uri }, position: position(text, index),
  });
  const change = (uri, version, text, range) => rpc.sendNotification('textDocument/didChange', {
    textDocument: { uri, version }, contentChanges: [{ text, range }],
  });
  return { open, rpc, diagnostics, change, request };
}

test('unsaved edits: compiler evidence, contracts, names and UTF-16 diagnostics', async t => {
  const { open, request, change, diagnostics } = await start(t);
  const uri = 'untitled:ring.fire';
  const source = '-- 🔥 def phantom() : u64 := 0\r\n' + fixture('ring').replaceAll('\n', '\r\n');
  assert.deepEqual(await open(uri, source), []);
  const plus = source.indexOf('+');
  const call = source.lastIndexOf('next');
  const hover = at => request('hover', uri, source, at);
  assert.match((await hover(plus)).contents.value, /Arithmetic fits u64/);
  assert.match((await hover(call)).contents.value, /requires i < n[\s\S]*ensures result < n[\s\S]*Call requirements proved/);
  assert.match((await hover(source.indexOf('wraps'))).contents.value, /Theorem proved/);
  assert.equal(await hover(source.indexOf('phantom')), null);
  assert.deepEqual((await request('definition', uri, source, call)).range.start, position(source, source.indexOf('next')));
  const items = await request('completion', uri, source, plus);
  for (const label of ['requires', 'parMap', 'next', 'i']) assert.ok(items.some(i => i.label === label));
  assert.ok(!items.some(i => i.label === 'phantom'));
  const bad = diagnostics(uri, 2, ds => ds.length > 0);
  const digit = source.lastIndexOf('7');
  await change(uri, 2, '8', { start: position(source, digit), end: position(source, digit + 1) });
  assert.equal(await hover(plus), null);
  const [failure] = await bad;
  assert.match(failure.message, /cannot prove call requirement/);
  assert.deepEqual(failure.range.start, position(source, call));
  assert.equal(await hover(plus), null, 'a later failure invalidates earlier proof notes');
  const broken = fixture('broken');
  const rejected = diagnostics(uri, 3, ds => ds.length > 0);
  await change(uri, 3, broken);
  const [error] = await rejected;
  assert.match(error.message, /cannot prove addition fits u64/);
  assert.deepEqual(error.range.start, position(broken, broken.indexOf('+')));
});

test('ownership transfers and overlapping loans are compiler diagnostics', async t => {
  const { open, request, change, diagnostics } = await start(t);
  const text = fixture('buffer_contracts');
  const uri = 'untitled:buffer.fire';
  assert.deepEqual(await open(uri, text), []);
  const map = await request('hover', uri, text, text.indexOf('parMapInPlace'));
  assert.match(map.contents.value, /Callback requirements proved[\s\S]*disjoint parallel writes/);
  const moved = 'def f(n: u64): u64 := let a := buffer(n); let b := drop(a); len(a)\n';
  const failure = diagnostics(uri, 2, ds => ds.length > 0);
  await change(uri, 2, moved);
  const [error] = await failure;
  assert.match(error.message, /use of moved Buffer/);
  assert.deepEqual(error.range.start, position(moved, moved.lastIndexOf('a')));
  const loan = diagnostics(uri, 3, ds => ds.length > 0);
  await change(uri, 3, 'def f(n: u64): u64 := let a := buffer(n); let v := borrow(a); let b := drop(a); len(v)\n');
  assert.match((await loan)[0].message, /shared reads are live/);
});

test('tests use unsaved main, verified library signatures and watched lock changes', async t => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'fire-lsp-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  for (const sub of ['src', 'tests']) fs.mkdirSync(path.join(root, sub));
  const uri = file => URI.file(path.join(root, file)).toString();
  fs.writeFileSync(path.join(root, 'fire.toml'), 'name = "demo"\n');
  const source = 'def halfkit.half(x: u64) : u64 := x / 2\n\ntheorem halfkit.bounded(x: u64) : halfkit.half(x) <= x := by decide\n';
  const lib = { name: 'halfkit', version: '0.1.0', description: 'Halve', example: '#eval halfkit.half(84)', source,
    sha256: createHash('sha256').update(source).digest('hex') };
  const writeLock = () => fs.writeFileSync(path.join(root, 'fire.lock'), JSON.stringify({ format: 1, libraries: [lib] }));
  writeLock();
  const { open, rpc, request, diagnostics } = await start(t);
  const main = uri('src/main.fire'), spec = uri('tests/main.fire');
  const text = '-- 🔥\ndef main() : u64 := halfkit.half(84)\n';
  assert.deepEqual(await open(main, text), []);
  const items = await request('completion', main, text, text.indexOf('.half') + 1);
  assert.ok(items.some(i => i.label === 'half' && i.textEdit.newText === 'half'));
  assert.match((await request('hover', main, text, text.indexOf('halfkit'))).contents.value, /def halfkit.half\(x: u64\)/);
  const proof = 'theorem answer() : main() = 42 := by decide\n';
  assert.deepEqual(await open(spec, proof), []);
  assert.match((await request('hover', spec, proof, proof.indexOf('answer'))).contents.value, /Theorem proved/);
  const failure = diagnostics(spec, 1, ds => ds.length > 0);
  lib.source = source.replace(' / 2', ' / 3');
  writeLock();
  await rpc.sendNotification('workspace/didChangeWatchedFiles', { changes: [{ uri: uri('fire.lock'), type: 2 }] });
  assert.match((await failure)[0].message, /SHA-256 mismatch/);
  assert.doesNotMatch((await request('hover', spec, proof, proof.indexOf('answer'))).contents.value, /Theorem proved/);
});

test('sources up to 1 MiB, as in the compiler', async t => {
  const { open, change, diagnostics } = await start(t);
  const uri = 'untitled:large.fire', code = 'def f(x: u64) : u64 := x / 2\n';
  const sized = size => '-- ' + '.'.repeat(size - code.length - 4) + '\n' + code;
  assert.deepEqual(await open(uri, sized(1 << 20)), []);
  const refused = diagnostics(uri, 2, ds => ds.length > 0);
  await change(uri, 2, sized((1 << 20) + 1));
  assert.match((await refused)[0].message, /at most 1 MiB of source/);
});

test('a test and its saved main share the 1 MiB UTF-8 byte limit', async t => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'fire-lsp-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  for (const sub of ['src', 'tests']) fs.mkdirSync(path.join(root, sub));
  fs.writeFileSync(path.join(root, 'fire.toml'), '[package]\nname = "demo"\n');
  const main = 'def f() : u64 := 42\n-- 🔥';
  const proof = 'theorem answer() : f() = 42 := by decide\n';
  const pad = (1 << 20) - Buffer.byteLength(main + '\n' + proof);
  fs.writeFileSync(path.join(root, 'src/main.fire'), main + '.'.repeat(pad));

  const { open, change, diagnostics } = await start(t);
  const uri = URI.file(path.join(root, 'tests/answer.fire')).toString();
  assert.deepEqual(await open(uri, proof), []);
  const refused = diagnostics(uri, 2, ds => ds.length > 0);
  await change(uri, 2, proof + ' ');
  assert.match((await refused)[0].message, /at most 1 MiB of source/);
});

test('restricted mode only indexes local source', async t => {
  const { open, request } = await start(t, { trusted: false, compilerPath: 'invalid' });
  const uri = 'untitled:restricted.fire', text = fixture('ring');
  assert.deepEqual(await open(uri, text), []);
  assert.equal(await request('hover', uri, text, text.indexOf('+')), null);
  assert.match((await request('hover', uri, text, text.lastIndexOf('next'))).contents.value, /requires i < n/);
});

test('an initialized project can use the standard library', async t => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'fire-lsp-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  fs.mkdirSync(path.join(root, 'src'));
  fs.writeFileSync(path.join(root, 'fire.toml'), 'name = "demo"\n');
  const main = URI.file(path.join(root, 'src/main.fire')).toString();
  const starter = fs.readFileSync(path.join(repo, 'std/new/main.fire'), 'utf8');
  const { open } = await start(t);
  assert.deepEqual(await open(main, starter), []);
  const [unfinished] = await open('untitled:unfinished.fire', 'def f() : u64 := 1 +');
  assert.equal(unfinished.message, 'expected an expression, at the end of the file');
});
