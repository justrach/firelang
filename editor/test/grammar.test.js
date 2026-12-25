'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const onig = require('vscode-oniguruma');
const { Registry } = require('vscode-textmate');

const dir = process.env.FIRE_EXTENSION_DIR || path.resolve(__dirname, '..');

test('VS Code TextMate: Fire contracts, qualified names, parallel operations and literals', async t => {
  const { contributes } = require(path.join(dir, 'package.json'));
  const language = contributes.languages.find(lang => lang.extensions.includes('.fire'));
  assert.equal(require(path.join(dir, language.configuration)).comments.lineComment, '--');
  const spec = contributes.grammars.find(g => g.language === language.id);
  await onig.loadWASM(fs.readFileSync(require.resolve('vscode-oniguruma/release/onig.wasm')));
  const registry = new Registry({ onigLib: Promise.resolve(onig), loadGrammar: async () => require(path.join(dir, spec.path)) });
  t.after(() => registry.dispose());
  const grammar = await registry.loadGrammar(spec.scopeName);
  function scopes(line, expected) {
    const { tokens } = grammar.tokenizeLine(line);
    for (const [word, scope] of Object.entries(expected)) {
      const token = tokens.find(tok => tok.startIndex <= line.indexOf(word) && line.indexOf(word) < tok.endIndex);
      assert.ok(token?.scopes.includes(scope + '.fire'), `${word}: ${token?.scopes}`);
    }
  }
  scopes('def pkg.get(x: pkg.Byte) : Buffer requires x ≤ 255', {
    def: 'keyword.declaration', pkg: 'entity.name.namespace', get: 'entity.name.function', x: 'variable.parameter',
    Byte: 'entity.name.type', Buffer: 'storage.type', requires: 'keyword.control.contract', '≤': 'keyword.operator.comparison',
  });
  scopes('decreases n', { decreases: 'keyword.control.contract' });
  scopes('ensures result ≠ 0 → true', { ensures: 'keyword.control.contract', result: 'variable.language', '→': 'keyword.operator.logical' });
  scopes('parMapInPlace(words, invert) -- def', { parMapInPlace: 'support.function.builtin', def: 'comment.line.double-dash' });
  scopes('"-- #eval"', { '#eval': 'string.quoted.double' });
  scopes('#eval range(10).map(score).sum()', { '#eval': 'keyword.control.directive', map: 'support.function.parallel', sum: 'support.function.parallel' });
});
