#!/usr/bin/env python3
"""Compare incremental and clean native objects across edits and targets."""
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import tempfile

from check_proof_cache import helper

COMPILER = Path(__file__).resolve().parents[1] / '.fire-build/firec'
TARGETS = ('macos-arm64', 'macos-x64', 'linux-x64', 'linux-x64-v3', 'windows-x64', 'linux-arm64', 'windows-arm64')
FUNCTIONS = re.compile(rb'function cache: hits=(\d+) misses=(\d+) skipped=(\d+)\n')
PROOFS = re.compile(rb'proof cache: hits=(\d+) misses=(\d+)\n')

# Both calls inline. Computing dependencies after folding would lose the edges.
CHAIN = '''def spare() : u64 := 41
def below(x: u64) : bool := x < 13
def capped(x: u64) : u64 := if below(x) then x else 12
def outer(x: u64) : u64 := capped(x) / 2
theorem valid() : spare() < 100 := by decide
#eval outer(22)
'''
EDIT = CHAIN.replace('x < 13', 'x < 311')
# A call in a precondition can determine which arm survives lowering.
# The body and the entire declaration of choose stay byte-identical.
GUARD = '''def guard(x: u64) : bool := x = 1
def choose(x: u64) : u64 requires guard(x) := if x = 1 then 11 else 22
#eval choose(1)
'''
GUARD_VALUES = '''def guardValues(x: u64) : bool := x = 1
def choose(x: u64, a: u64, b: u64) : u64 requires guardValues(x) := if x = 1 then a else b
#eval choose(1, 11, 22)
'''
BORROWED = '''def first(w: Words) : u64 := if wordLen(w) = 0 then 7 else wordGet(w, 0)
def readBytes(b: Bytes) : u64 := if byteLen(b) >= 8 then byteGet64(b, 0)
  else if byteLen(b) >= 4 then byteGet32(b, 0)
  else if byteLen(b) > 0 then byteGet(b, 0) else 7
def viaBytes(b: Bytes) : u64 := readBytes(b) / 2
#eval viaBytes(lit("foo"))
'''
# A failed speculative emission can leave nonzero bytes beyond the text.
# Mach-O's trailing alignment bytes must be deterministic with or without it.
PAD = '''partial def main(i: u64, n: u64, k: u64) : u64 :=
  if i >= n then k else if k > 1000 then 7 else
  if i = 4 then main(Bit.add(i, 1), n, 5000) else main(Bit.add(i, 1), n, k)
'''
TAIL = '''partial def climb(n: u64) : u64 := if n = 0 then 7 else climb(n - 1)
#eval climb(3)
'''
# Over the inlining budget, as in check_inline.py. Move and resize the
# intervening function so both call displacements must be patched again.
LARGE = 'def halves(a: u64, b: u64) : u64 := a' + ' / 2' * 16 + ' + b / 2\n'
SPACE = 'def between(x: u64) : u64 := if x < 77 then x / 3 else x / 5\n'
CALLS = '''def twice(a: u64, b: u64) : u64 := halves(a, b) / 2 + halves(b, a) / 2
#eval twice(339, 45)
'''
WIDE = 'def wide(' + ', '.join(f'p{i}: u64' for i in range(13)) + ') : u64 := p12\n'
UNSUPPORTED = '''def natFlag(x: nat) : u64 := if x > 0 then 1 else 0
def flag(x: u64) : u64 := if x = 0 then natFlag(2) else x
def nextFlag(x: u64) : u64 := flag(x)
#eval nextFlag(0)
'''


def compare(store, target, source, *, rejected=False, mutant=False, library=False):
    data = source.encode()
    options = ['--' + target] + (['--lib', 'use_words'] if library else [])
    env = {**os.environ, 'FIRE_JOBS': '1', 'FIRE_CACHE_STATS': '1'}
    clean = subprocess.run([COMPILER, *options], input=data, capture_output=True, env=env, timeout=30)
    cached = subprocess.run([store / 'fireproof', store, '--emit', *options],
                            input=data, capture_output=True, env=env, timeout=30)
    info = (target, source, clean.stderr, cached.stderr)
    assert clean.returncode == int(rejected) == cached.returncode, info
    assert len(PROOFS.findall(cached.stderr)) == 1, info
    # The helper reports counters on stderr. Compiler diagnostics and object
    # bytes must agree exactly, including failures after a successful build.
    assert FUNCTIONS.sub(b'', PROOFS.sub(b'', cached.stderr)) == clean.stderr, info
    if rejected:
        assert b'cannot prove theorem' in clean.stderr and not clean.stdout and not cached.stdout, info
        return
    stats = FUNCTIONS.findall(cached.stderr)
    assert len(stats) == 1 and clean.stdout and cached.stdout, info
    assert (clean.stdout != cached.stdout) == mutant, info
    return tuple(map(int, stats[0]))


def edits(store, target):
    def check(source, hits, misses):
        counts = compare(store, target, source)
        assert counts[:2] == (hits, misses), (target, counts, hits, misses, source)

    # A shared store must keep every target and ISA separate.
    check(CHAIN, 0, 4)
    check(CHAIN, 4, 0)
    check(EDIT, 1, 3)
    check(EDIT.replace(':= 41', ':= 98888 / 1000'), 3, 1)
    compare(store, target, EDIT.replace(':= 41', ':= 121'), rejected=True)
    check(EDIT, 4, 0)
    for source in (GUARD, GUARD_VALUES):
        changed = source.replace('x = 1', 'x = 2', 1).replace('choose(1', 'choose(2')
        check(source, 0, 2)
        check(changed, 0, 2)
        check(changed, 2, 0)
    changed = BORROWED.replace('byteGet(b, 0) else 7', 'byteGet(b, 0) else 8')
    check(BORROWED, 0, 3)
    check(changed, 1, 2)
    check(changed, 3, 0)
    check(TAIL, 0, 1)
    check(TAIL, 1, 0)
    check(LARGE + SPACE + CALLS, 0, 3)
    check(LARGE + SPACE.replace('if x < 77 then x / 3 else x / 5', 'x') + CALLS, 2, 1)
    check(SPACE + LARGE + CALLS, 3, 0)
    # ARM64 uses the largest declaration's arity to size outgoing frames.
    compare(store, target, LARGE + WIDE + CALLS)
    check(LARGE + WIDE + CALLS, 3, 0)
    # The library wrapper must use its own scratch register budget even
    # when the preceding (framed) function came entirely from the cache.
    params = ', '.join(f'x{i}: u64' for i in range(9))
    library = f'def main({params}) : u64 requires x0 < x1 := x0\n'
    for hits in (0, 1):
        assert compare(store, target, PAD, library=True)[:2] == (hits, 1 - hits)
        assert compare(store, target, library, library=True)[:2] == (hits, 1 - hits)
    # The last function uses only scalar operations but calls an unkeyed one.
    for _ in range(2):
        assert compare(store, target, UNSUPPORTED) == (0, 0, 3), target


def corruption(store):
    db = sqlite3.connect(store / 'proof-cache/checks.sqlite3')
    try:
        rows = db.execute('SELECT digest, receipt FROM functions').fetchall()
        assert rows
        for digest, receipt in rows:
            # Flip an instruction byte, preserving the checksum, length and
            # relocation records. A length-only check must fail this test.
            damaged = bytearray(receipt)
            damaged[40] ^= 1
            db.execute('UPDATE functions SET receipt = ? WHERE digest = ?', (damaged, digest))
        db.commit()
    finally:
        db.close()
    for target in ('linux-arm64', 'linux-x64'):
        assert compare(store, target, CHAIN)[:2] == (0, 4)
        assert compare(store, target, CHAIN)[:2] == (4, 0)


def native(folder):
    """A failed link entry must not prime native code. Run a real relocated call."""
    store = helper(folder, COMPILER)
    env = {**os.environ, 'FIRE_CACHE_STATS': '1'}
    command = [store / 'fireproof', store, '--emit']
    failed = subprocess.run(command, input=LARGE.encode(), capture_output=True, env=env, timeout=30)
    assert failed.returncode and b'add #eval or main' in failed.stderr and not failed.stdout, failed
    obj, exe = folder / 'prog.o', folder / 'prog'
    small = SPACE.replace('if x < 77 then x / 3 else x / 5', 'x')
    for middle, hits in [(SPACE, 0), (small, 2), (small, 3)]:
        data = (LARGE + middle + CALLS).encode()
        cached = subprocess.run(command, input=data, capture_output=True, env=env, check=True, timeout=30)
        assert cached.stdout == subprocess.check_output([COMPILER], input=data, timeout=30)
        assert FUNCTIONS.findall(cached.stderr) == [(str(hits).encode(), str(3 - hits).encode(), b'0')]
        obj.write_bytes(cached.stdout)
        subprocess.run([os.environ.get('CC') or 'cc', obj, '-o', exe], check=True, timeout=30)
        assert subprocess.check_output([exe], timeout=10) == b'twice(339, 45) = 95\n'
    print('Native relocated calls returned 95 before and after the edit.')


def mutation(folder):
    # Deliberately make keys independent of callees. Both backends must
    # demonstrate stale inlined code as well as two spurious cache hits.
    fault = ('put(&stream, callee->key, sizeof(Digest));', '(void)callee;')
    store = helper(folder, COMPILER, fault)
    for target in ('linux-arm64', 'linux-x64'):
        assert compare(store, target, CHAIN)[:2] == (0, 4)
        assert compare(store, target, EDIT, mutant=True)[:2] == (3, 1)


def main():
    with tempfile.TemporaryDirectory(prefix='functions-', dir=COMPILER.parent) as tmp:
        store = helper(Path(tmp) / 'good', COMPILER)
        for target in TARGETS:
            edits(store, target)
            print(f'{target} incremental objects match clean builds', flush=True)
        native(Path(tmp) / 'native')
        corruption(store)
        print('Damaged fragments were recompiled and replaced.')
        mutation(Path(tmp) / 'broken')
        print('Ignoring a callee produced stale objects on both architectures.')


if __name__ == '__main__':
    main()
