'use strict';

const { CompletionItemKind: Kind } = require('vscode-languageserver/node');

const builtins = new Map();
function words(kind, names) {
  for (const name of names.split(' ')) builtins.set(name, { kind });
}
words(Kind.Keyword, 'def theorem type partial let if then else where self uses requires ensures checks decreases result by decide true false for from through do #eval @parallel @grid');
words(Kind.Class, 'u64 nat bool Buffer View Atomics bytes');
words(Kind.Constant, 'Console.Write Atomic Files.Read Files.Missing Files.Denied Files.Invalid Files.Failure');
for (const [name, help] of Object.entries({
  buffer: 'buffer(n) creates an owned buffer of n zeroed words.',
  borrow: 'borrow(owner) lends a read-only View. The owner cannot move or change during a live loan.',
  drop: 'drop(owner) consumes the buffer. It cannot be used again.',
  get: 'get(values, i) reads an element. Fire requires i < len(values).',
  set: 'set(owner, i, x) consumes the buffer and returns the updated owner.',
  slice: 'slice(values, start, end) borrows the half-open range [start, end).',
  len: 'len(values) returns the element count.',
  all: 'all(values, T) requires every element to satisfy refinement T.',
  parMap: 'parMap(destination, source, f) needs distinct storage and equal lengths.',
  parMapInPlace: 'parMapInPlace(owner, f) consumes and returns the owner, updating disjoint elements.',
  parFor: 'parFor(owner, n, worker) runs worker(i, counters) for every i < n on native threads and returns the owner. A fourth argument sets the number of threads. Requires Atomic.',
  atomicLoad: 'atomicLoad(counters, i) atomically reads word i. Requires Atomic and i < len(counters).',
  atomicStore: 'atomicStore(counters, i, x) atomically stores x at word i and returns x. Requires Atomic.',
  atomicSwap: 'atomicSwap(counters, i, x) atomically replaces word i with x and returns the previous value. Requires Atomic.',
  atomicAdd: 'atomicAdd(counters, i, x) atomically adds x (wrapping) and returns the previous value. Requires Atomic.',
  atomicSub: 'atomicSub(counters, i, x) atomically subtracts x (wrapping) and returns the previous value. Requires Atomic.',
  atomicAnd: 'atomicAnd(counters, i, x) atomically bitwise-ANDs word i with x and returns the previous value. Requires Atomic.',
  atomicOr: 'atomicOr(counters, i, x) atomically bitwise-ORs word i with x and returns the previous value. Requires Atomic.',
  atomicWait: 'atomicWait(counters, i, seen) sleeps until word i differs from seen and returns the word it saw. Only in a partial def. Requires Atomic.',
  atomicWake: 'atomicWake(counters, i) wakes the workers that sleep on a word after it changed. Requires Atomic.',
  atomicXor: 'atomicXor(counters, i, x) atomically bitwise-XORs word i with x and returns the previous value. Requires Atomic.',
  atomicMax: 'atomicMax(counters, i, x) atomically keeps the larger value and returns the previous one. Requires Atomic.',
  atomicMin: 'atomicMin(counters, i, x) atomically keeps the smaller value and returns the previous one. Requires Atomic.',
  atomicCas: 'atomicCas(counters, i, expected, desired) stores desired only if the word equals expected; returns the previous value. Requires Atomic.',
  byteEqMask: 'byteEqMask(bytes, i, c) compares 64 bytes at once: bit j is set when bytes[i + j] = c. Requires i <= byteLen(bytes) - 64.',
  byteLtMask: 'byteLtMask(bytes, i, c) compares 64 bytes at once: bit j is set when bytes[i + j] < c. Requires i <= byteLen(bytes) - 64.',
  byteCount: 'byteCount(bytes, i, stop, c) is the number of bytes of bytes[i .. stop) that equal c. Requires i <= stop and stop <= byteLen(bytes).',
  'Files.countLines': 'Files.countLines(path, literal) counts lines containing the literal. Requires Files.Read and try.',
  'Files.sumColumn': 'Files.sumColumn(path, column) sums a whitespace-separated decimal column (column >= 1). Requires Files.Read and try.',
  'Files.sumCsv': 'Files.sumCsv(path, column) sums a comma-separated decimal column (column >= 1). Requires Files.Read and try.',
  'Files.fileBytes': 'Files.fileBytes(dir) totals logical bytes of regular files below dir. Requires Files.Read and try.',
  'Files.countFiles': 'Files.countFiles(dir, substring) counts regular files whose name contains substring. Requires Files.Read and try.',
  'Files.jsonCount': 'Files.jsonCount(path, filter) counts JSON values matching filter. Requires Files.Read and try.',
  'Files.jsonSum': 'Files.jsonSum(path, filter) sums unsigned integer JSON values matching filter. Requires Files.Read and try.',
  printWord: 'printWord(x) prints x and returns it. Requires Console.Write.',
  range: 'range(n) supplies indices from zero up to, but not including, n.',
  matrix: 'matrix creates storage for a checked grid recurrence.',
})) builtins.set(name, { kind: Kind.Function, help });

// Tolerate incomplete edits. This index supplies names and source signatures,
// never judgments about types, ownership or whether a proof succeeded.
function index(text) {
  const tokens = [], globals = new Map(), locals = [], ignored = [];
  const lexer = /--[^\r\n]*|"[^"\r\n]*"?|[@#]?[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)?|[0-9][0-9_]*|:=|->|[<>=!]=|&&|\|\||\S/gu;
  for (const match of text.matchAll(lexer)) {
    const word = match[0];
    const token = { word, start: match.index, end: match.index + word.length };
    if (word.startsWith('--') || word.startsWith('"')) ignored.push(token);
    else tokens.push(token);
  }
  const declarations = new Set(['def', 'theorem', 'type', '#eval']);
  const at = i => tokens[i]?.word;
  for (let i = 0; i < tokens.length; i++) {
    const keyword = at(i);
    if (!declarations.has(keyword) || keyword === '#eval' || !/^[A-Za-z_]/.test(at(i + 1) || '')) continue;
    const name = tokens[i + 1];
    let j = i + 2, end;
    const bindings = [];
    while (j < tokens.length && !declarations.has(at(j)) && !at(j).startsWith('@') && at(j) !== 'partial') {
      if (!end && at(j) === ':=' && (keyword === 'def' || (keyword === 'theorem' && at(j + 1) === 'by'))) end = tokens[j].start;
      if (/^[A-Za-z_]/.test(at(j))) {
        if (at(j - 1) === 'let' || at(j - 1) === 'for') {
          bindings.push({ token: tokens[j], signature: `${at(j - 1)} ${at(j)}` });
        } else if (at(j + 1) === ':' && at(j + 2) && ['(', ','].includes(at(j - 1))) {
          bindings.push({ token: tokens[j], signature: `${at(j)}: ${at(j + 2)}` });
        }
      }
      j++;
    }
    const start = at(i - 1) === 'partial' ? tokens[i - 1].start : tokens[i].start;
    const signature = text.slice(start, end ?? tokens[j - 1].end).trim();
    globals.set(name.word, { kind: keyword === 'type' ? Kind.Class : Kind.Function, signature, token: name });
    for (const binding of bindings) locals.push({ ...binding, kind: Kind.Variable, until: tokens[j]?.start ?? text.length + 1 });
    i = j - 1;
  }
  return { tokens, globals, locals, ignored };
}

function visible(state, offset) {
  const symbols = new Map([...builtins, ...state.imports, ...state.index.globals]);
  for (const item of state.index.locals) {
    if (item.token.start <= offset && offset < item.until) symbols.set(item.token.word, item);
  }
  return symbols;
}

function tokenAt(state, offset) {
  return state.index.tokens.find(t => t.start <= offset && offset < t.end);
}

function range(document, token) {
  return { start: document.positionAt(token.start), end: document.positionAt(token.end) };
}

function completion(state, offset) {
  if (state.index.ignored.some(t => t.start < offset && offset <= t.end)) return [];
  const before = state.text.slice(Math.max(0, offset - 256), offset);
  const member = /([A-Za-z_]\w*\.)(\w*)$/.exec(before);
  const prefix = member?.[1] ?? '';
  const items = [];
  for (const [name, entry] of visible(state, offset)) {
    if (!name.startsWith(prefix)) continue;
    const label = name.slice(prefix.length);
    const item = { label, kind: entry.kind, detail: entry.signature || entry.help };
    if (member) {
      const end = offset + /^\w*/.exec(state.text.slice(offset))[0].length;
      item.textEdit = { range: range(state.document, { start: offset - member[2].length, end }), newText: label };
    }
    items.push(item);
  }
  return items;
}

function hover(state, offset) {
  const token = tokenAt(state, offset);
  if (!token) return null;
  const entry = visible(state, offset).get(token.word);
  const notes = state.notes?.get(token.start);
  const parts = [];
  if (entry?.signature) parts.push('```fire\n' + entry.signature.replaceAll('`', 'ˋ') + '\n```');
  if (entry?.help) parts.push(entry.help);
  if (notes) parts.push('**Fire checked on reachable paths**\n\n' + [...notes].map(n => `- ${n}`).join('\n'));
  if (!parts.length) return null;
  return { range: range(state.document, token), contents: { kind: 'markdown', value: parts.join('\n\n') } };
}

function definition(state, offset) {
  const token = tokenAt(state, offset);
  if (!token) return null;
  const entry = visible(state, offset).get(token.word);
  if (!entry?.token || state.imports.get(token.word) === entry) return null;
  return { uri: state.document.uri, range: range(state.document, entry.token) };
}

function diagnostic(state, { offset = 0, message }) {
  const token = tokenAt(state, offset) ?? { start: offset, end: offset + 1 };
  return { range: range(state.document, token), source: 'Fire', severity: 1, message };
}

module.exports = { index, completion, hover, definition, diagnostic };
