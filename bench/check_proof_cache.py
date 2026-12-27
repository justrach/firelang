#!/usr/bin/env python3
"""Check that incremental checking, testing and building preserve verdicts.

The cache keeps answers of the solver. A wrong key would give the answer to one
question to another, so this check looks for programs that would show it:

  edits     programs of every kind, edited one place at a time;
  random    many small programs that share one store, and whose functions,
            contracts and constants are easy to mistake for each other;
  protocol  a stand-in compiler that sends contexts that the real one never
            does, compared with a second implementation of the key;
  faults    a helper or a compiler that is broken on purpose must be noticed.

Every verdict and message is compared with an ordinary check. All stores are
temporary. Run it after bootstrap/build.sh. For a longer search use --count.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import random
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time

from check_parallel_proofs import build

ROOT = Path(__file__).resolve().parents[1]
PROGRAM = '''def leaf() : u64 := 1
def spare() : u64 := 42
def step(x: u64, y: u64) : u64 := if x = 0 then y else 0
def mid() : u64 := let v := step(0, leaf()); v
theorem small() : mid() < 4 := by decide
#eval mid()
'''


def edits(folder):
    # One trusted driver, an unrelated project and no inherited database.
    for filename in ('fire', 'firec', 'bootstrap/project.sh', 'bootstrap/proofcache.c', '.fire-build/firec',
                     'bootstrap/link.sh', 'bootstrap/build-cache.sh', 'bootstrap/console.tbd', 'bootstrap/linux_rt.py'):
        dest = folder / filename
        dest.parent.mkdir(mode=0o700, exist_ok=True)
        shutil.copy2(ROOT / filename, dest)
    shutil.copytree(ROOT / 'std', folder / 'std')
    compiler = folder / '.fire-build/firec'
    database = compiler.parent / 'proof-cache/checks.sqlite3'
    project = folder / 'a project' / 'example'
    fire = folder / 'fire'
    subprocess.run([fire, 'init', project], check=True, capture_output=True)
    source = project / 'src/main.fire'
    other = project / '.fire-build/proof-cache/checks.sqlite3'
    other.parent.mkdir(parents=True)
    other.write_bytes(b'never use this project-local cache')

    def run(*args):
        return subprocess.run([fire, '-C', project, *args], text=True, capture_output=True, timeout=30)

    def check(text, new=None, error=None):
        """new: False if every question must be known, True if one must not be."""
        source.write_text(text)
        result = run('check', '--json', '--incremental')
        report = json.loads(result.stdout)
        assert report['command'] == 'check' and report['ok'] == (error is None), report
        assert new is None or (report['cache']['misses'] > 0) == new, (report, text)
        if error:
            assert result.returncode != 0 and error in report['diagnostic'], report
            regular = run('check', '--json')
            assert regular.returncode == result.returncode, regular
            assert json.loads(regular.stdout)['diagnostic'] == report['diagnostic'], report
        else:
            assert result.returncode == 0 and 'checked src/main.fire' in report['output'], report
        return report

    source.write_text(PROGRAM)
    plain = run('check', '--json')
    assert plain.returncode == 0 and 'cache' not in json.loads(plain.stdout), plain
    for action in ('run', 'explain'):
        assert run(action, '--incremental').returncode == 2
    assert run('build', '--incremental', '--system', '--lib', 'x', 'src/main.fire', '-o', 'x.o').returncode == 2
    assert run('check', '--incremental', '--axioms').returncode == 2
    assert not database.exists()
    cold = run('check', '--incremental', 'src/main.fire')
    assert cold.returncode == 0 and 'hits=0 ' in cold.stderr and 'misses=0' not in cold.stderr, cold
    assert database.is_file() and other.read_bytes() == b'never use this project-local cache'
    # Checking, building and testing share answers. A hit must still produce
    # fresh code and run every example, including examples in separate files.
    # The first build also asks about optional rewrites skipped by --check.
    for warm in (False, True):
        built = run('build', '--incremental', '-o', 'demo')
        assert built.returncode == 0 and re.search(r'hits=[1-9]\d* ', built.stderr), built
        if warm:
            assert 'misses=0' in built.stderr, built
    demo = project / 'demo'
    previous = demo.read_bytes()
    assert subprocess.check_output([demo], text=True) == 'mid() = 1\n'
    (project / 'tests/main.fire').write_text('theorem same() : mid() = 1 := by decide\n')
    second = project / 'tests/more.fire'
    second.write_text('#eval spare()\n')
    plain = run('test', '--json')
    expected = json.loads(plain.stdout)
    assert plain.returncode == 0 and 'spare() = 42' in expected['output'], plain
    for warm in (False, True):
        tested = run('test', '--json', '--incremental')
        report = json.loads(tested.stdout)
        stats = report.pop('cache')
        assert tested.returncode == 0 and report == expected and stats['hits'] >= 3, tested
        if warm:
            assert stats['misses'] == 0, tested
    second.write_text('theorem falseClaim() : mid() = 0 := by decide\n')
    failed = run('test', '--json', '--incremental')
    failure = json.loads(failed.stdout)
    assert failed.returncode and 'tests/more.fire' in failure['diagnostic'] and failure['cache']['misses'], failed
    source.write_text(PROGRAM.replace(':= 1', ':= 42'))
    rejected = run('build', '--incremental', '-o', 'demo')
    assert rejected.returncode and 'cannot prove theorem' in rejected.stderr and demo.read_bytes() == previous, rejected
    source.write_text(PROGRAM.split('#eval')[0] + 'def main() : u64 := mid()\n')
    for target in ('linux-x64', 'macos-arm64'):
        args = ('build', '--target', target, '--lib', 'example')
        for name, flags in (('plain.o', ()), ('warm.o', ('--incremental',))):
            compiled = run(*args, *flags, '-o', name)
            assert compiled.returncode == 0, compiled
        assert (project / 'plain.o').read_bytes() == (project / 'warm.o').read_bytes()
        # Output larger than the socket buffer must be drained before waitpid.
        large = ''.join(f'#eval {i}\n' for i in range(12000)).encode()
        normal = subprocess.check_output([compiler, '--' + target], input=large, timeout=30)
        cached = subprocess.run([compiler.with_name('fireproof'), compiler.parent, '--emit', '--' + target],
                                input=large, capture_output=True, check=True, timeout=30)
        assert len(normal) > 131072 and normal == cached.stdout
    check('-- moved declaration offsets\n' + PROGRAM, False)
    check(PROGRAM.replace(':= 1', ':= 2'))
    # An unrelated declaration moves every later name.
    check('def before() : bool := true\n' + PROGRAM, False)
    invalid = PROGRAM.replace(':= 1', ':= 4')
    check(invalid, None, 'cannot prove theorem')
    check(invalid, False, 'cannot prove theorem')  # the counterexample is known, and still an error
    check(PROGRAM + 'def leaf() : u64 := 1', None, 'duplicate declaration')
    check(PROGRAM + 'def', None, 'expected an identifier')

    # Both implicit refinement edges and explicit second clauses must count.
    cases = [
        ('type Small := u64 where self < 4\ndef bound(x: Small) : u64 := x\n'
         'theorem legal() : bound(3) = 3 := by decide', 'cannot prove call requirement'),
        ('type Tiny := u64 where self < 4\ndef produce() : Tiny := 3', 'cannot prove postcondition'),
        ('def cap() : u64 := 4\ndef accept(x: u64) : u64 requires x < 10 requires x < cap() := x\n'
         'theorem ok() : accept(3) = 3 := by decide', 'cannot prove call requirement'),
        ('def maxVal() : u64 := 4\ndef value() : u64 ensures result >= 1 ensures result < maxVal() := 3', 'cannot prove postcondition'),
    ]
    for program, error in cases:
        check(program)
        check(program, False)
        check(program.replace(' 4\n', ' 3\n'), None, error)
    check(cases[2][0] + '\n#eval accept(4)', None, 'cannot prove call requirement')
    check(PROGRAM.replace('mid() < 4', 'mid() = 0'), None, 'cannot prove theorem')

    def warm(program):
        check(program)
        check(program, False)

    arrays = '''def item() : u64 := 1
        def upper() : u64 := 2
        def arr() : u64 := let a := [0,item()]; let b := slice(a,1,upper()); get(b,0)
        def ind() : u64 := arr()
        theorem arrProof() : ind() = 1 := by decide'''
    warm(arrays)
    check(arrays.replace(':= 1\n', ':= 2\n'), None, 'cannot prove theorem')
    check(arrays.replace(':= 2\n', ':= 3\n'), None, 'cannot prove slice bounds')
    check(arrays.replace('ind() = 1', 'ind() = 2'), None, 'cannot prove theorem')

    # parMap, parMapInPlace and all have hidden callback edges, not ordinary args.
    heap = '''def limit() : u64 := 2
        def valid(x: u64) : bool := x < limit()
        def transform(x: u64) : u64 requires x < 2 := x
        def mapping(x: Buffer) : Buffer requires all(x, valid) := parMapInPlace(x, transform)
        def head(v: View) : u64 requires len(v) > 0 := get(v, 0)
        def runMap() : u64 := let src := set(buffer(1), 0, 1);
          let dst := parMap(buffer(1), src, transform); let out := mapping(dst); head(borrow(out))
        theorem mapProof() : runMap() = 1 := by decide'''
    warm(heap)
    check(heap.replace(':= 2\n', ':= 3\n'), None, 'cannot prove callback requirement')
    check(heap.replace('x < 2 := x', 'x < 2 := 0'), None, 'cannot prove theorem')
    check(heap.replace('buffer(1), src', 'buffer(2), src'), None, 'cannot prove equal parMap lengths')
    check(heap.replace('> 0 := get', '> 1 := get'), None, 'cannot prove call requirement')
    check(heap + '\n#eval let a := buffer(1); let v := borrow(a); let d := drop(a); len(v)', None, 'while shared reads are live')

    words = '''def offset() : u64 := 0
        def readAt(src: Words) : u64 requires wordLen(src) > 0 := wordGet(src, offset())
        def copyWord(src: Words, dst: MutWords) : u64 requires wordLen(src) > 0 && wordLen(dst) > 0
          := wordSet(dst, 0, readAt(src))'''
    warm(words)
    check(words.replace(':= 0\n', ':= 1\n'), None, 'cannot prove word slice index')
    check(words.replace('wordSet(dst, 0', 'wordSet(dst, 1'), None, 'cannot prove word slice index')

    errors = '''def guard(x: u64) : u64 throws [Bad] ensures result = x := if x = 0 then throw Bad else x
        def propagate(x: u64) : u64 throws [Bad] := let y := try guard(x); y
        def substitute() : u64 := 5
        def handled(x: u64) : u64 := try propagate(x) catch Bad then substitute()
        theorem recovery() : handled(0) = 5 := by decide
        def safe() : u64 := propagate(2)
        #eval guard(2)'''
    warm(errors)
    # An unrelated declaration moves the interned tag used in the lowered terms.
    # An offset-only edit leaves the tag alone. An edit in a handler is transitive.
    check('-- shifted bytes\n' + errors, False)
    check('def pad() : u64 := 7\n' + errors)
    check(errors.replace(':= 5\n', ':= 6\n'), None, 'cannot prove theorem')
    check(errors.replace('x = 0 then', 'x <= 2 then'), None, 'unhandled error Bad')
    check(errors.replace('propagate(2)', 'propagate(0)'), None, 'unhandled error Bad')
    check(errors.replace('#eval guard(2)', '#eval guard(0)'), None, 'unhandled error Bad')

    payloads = '''def flag(x: u64) : bool throws [Absent] ensures result := if x = 0 then throw Absent else true
        def pred(n: nat) : nat throws [Underflow] ensures result + 1 = n := if n = 0 then throw Underflow else n - 1
        def make(n: u64) : Buffer throws [Empty] ensures len(result) = n := if n = 0 then throw Empty else buffer(n)
        def read(n: u64) : u64 := let buf := try make(n) catch Empty then return 7; get(buf, 0)
        theorem payload(n: nat) : flag(1) && pred(n + 1) = n && read(0) = 7 := by decide'''
    warm(payloads)
    check(payloads.replace('read(0) = 7', 'read(0) = 8'), None, 'cannot prove theorem')
    check(payloads.replace('pred(n + 1)', 'pred(n)'), None, 'unhandled error Underflow')
    check(payloads.replace('then return 7;', 'then return 8;'), None, 'cannot prove theorem')

    # Each service result, even through a cached wrapper, is independently opaque.
    effects = '''def slot() : u64 := 1
        def load() : u64 uses [Disk.Read] := Disk.read(slot())
        def locked() : u64 uses [Disk.Read, Console.Write, Lock] := with lock(slot()) do defer printWord(0); load()
        def compare() : bool uses [Disk.Read, Console.Write, Lock] := locked() = locked()'''
    warm(effects)
    check(effects.replace(':= 1\n', ':= 2\n'))
    check(effects.replace(':= locked()', 'ensures result := locked()'), None, 'cannot prove postcondition')
    check(effects.replace('[Disk.Read]', '[]'), None, 'requires uses')
    files = '''def fetch(path: View) : Buffer uses [Disk.Read] throws [Disk.Missing, Disk.Interrupted, Disk.Failure]
          := try Disk.load(path)
        def save(path: View, data: View) : u64 uses [Disk.Write] throws [Disk.Full, Disk.Interrupted, Disk.Failure]
          := try Disk.write(path, data)
        def remove(path: View) : u64 uses [Disk.Write] throws [Disk.Missing, Disk.Interrupted, Disk.Failure]
          := try Disk.remove(path)
        def size(path: View) : u64 uses [Disk.Read] := let buf := try fetch(path)
          catch Disk.Missing then return 0 catch Disk.Interrupted then return 1 catch Disk.Failure then return 2; len(buf)'''
    warm(files)
    check(files.replace('catch Disk.Missing then return 0 ', ''), None, 'unhandled error Disk.Missing')
    check(files + '\ndef readSize() : u64 uses [Disk.Read] := let p := bytes("test"); size(borrow(p))')

    # A mixed program changes the solver prelude once, not on each service call.
    mixed = PROGRAM + '''def saveWord(x: u64) : u64 uses [Disk.Write, Lock]
        throws [Disk.Full, Disk.Interrupted, Disk.Failure] := with lock(0) do try Disk.save(0, x)'''
    warm(mixed)
    check(mixed + '\n#eval saveWord(1)', None, 'unhandled error Disk.Failure')

    # A partial function contributes its postcondition to the caller's query.
    # Editing just that promise must invalidate the caller, and a change to
    # the implementation must still be checked against the original promise.
    division = '''partial def denom(n: u64) : u64 ensures result > 0 := if n = 0 then 1 else n
        partial def divide(n: u64) : u64 := n / denom(n)'''
    warm(division)
    check(division.replace('result > 0', 'result >= 0'), True, 'cannot prove divisor is nonzero')
    check(division.replace('then 1', 'then 0'), True, 'cannot prove postcondition')
    check(division, False)

    # Kinds of code that no cache of whole functions could cover.
    others = '''partial def count(n: u64) : u64 requires n < 100 := if n = 0 then 0 else count(n - 1)
        partial def scan(s: Bytes, i: u64) : u64 requires i <= byteLen(s) := if i = byteLen(s) then 0 else byteGet(s, i) + 0 * scan(s, i + 1)
        def tally(i: u64, c: Atomics) : u64 uses [Atomic] requires len(c) = 4 := atomicAdd(c, i % 4, 1)
        def spread() : Buffer uses [Atomic] ensures len(result) = 4 := parFor(buffer(4), 100, tally)
        @parallel def par(x: u64) : u64 := x
        def indirect(x: u64) : u64 := par(x)
        theorem id() : indirect(10) = 10 := by decide'''
    warm(others)
    check(others.replace('i <= byteLen(s) :=', 'i <= byteLen(s) + 1 :='), None, 'cannot prove')
    check(others.replace('i % 4', 'i % 5'), None, 'cannot prove')
    warm('def big() : u64 := ' + ' ' * (262144 - 60) + '1\ndef use() : u64 := big()')
    # A source of up to 1 MiB has room for this many declarations.
    warm(''.join(f'def f{i}() : u64 := 1\n' for i in range(40000)) + 'theorem last() : f39999() + f0() = 2 := by decide')

    # A damaged receipt, a busy DB, or a symlink cannot bless an obligation.
    with sqlite3.connect(database) as db:
        db.execute('UPDATE answers SET receipt = zeroblob(33)')
    check(PROGRAM, True)
    with sqlite3.connect(database) as db:  # turn every answer around
        for key, receipt in db.execute('SELECT digest, receipt FROM answers').fetchall():
            db.execute('UPDATE answers SET receipt = ? WHERE digest = ?', (bytes([5 - receipt[0]]) + receipt[1:], key))
    check(PROGRAM, True)
    with db:
        db.execute('BEGIN EXCLUSIVE')
        assert 'cache disabled' in check(PROGRAM, True)['output']
    db.close()
    check(PROGRAM, False)
    database.rename(database.with_suffix('.saved'))
    database.symlink_to(other)
    assert 'cache disabled' in check(PROGRAM, True)['output']
    assert other.read_bytes() == b'never use this project-local cache'
    database.unlink()
    database.with_suffix('.saved').rename(database)

    # Even a wrapper that runs exactly the same binary has a different key.
    compiler.rename(compiler.with_suffix('.real'))
    compiler.write_text('#!/bin/sh\nexec "$0.real" "$@"\n')
    compiler.chmod(0o700)
    check(PROGRAM, True)
    source.write_text(PROGRAM.replace(':= 1', ':= 3'))
    with ThreadPoolExecutor(max_workers=4) as pool:
        for result in pool.map(lambda _: run('check', '--incremental', '--json'), range(4)):
            assert result.returncode == 0 and json.loads(result.stdout)['ok'], result
    check(source.read_text(), False)
    compiler.write_text('#!/bin/sh\nexit 0\n')
    broken = run('check', '--json', '--incremental')
    assert broken.returncode != 0 and 'incomplete proof cache protocol' in json.loads(broken.stdout)['diagnostic']
    # A valid end frame without an object, or a failed compiler after writing
    # part of one, must never replace a checked library.
    lib = project / 'warm.o'
    keep = lib.read_bytes()
    for size, status in ((40, 0), (64, 1)):
        compiler.write_text(f'#!/bin/sh\nhead -c {size} /dev/zero\nexit {status}\n')
        broken = run('build', '--incremental', '--lib', 'example', '-o', 'warm.o')
        assert broken.returncode and lib.read_bytes() == keep, broken
    # A worker that is still busy after a failure must not hold up the report.
    compiler.write_text('#!/bin/sh\nsleep 25 < /dev/null > /dev/null 2>&1 &\nexit 1\n')
    start = time.monotonic()
    assert run('check', '--json', '--incremental').returncode != 0
    assert time.monotonic() - start < 15, 'the report waits for a worker'


def helper(folder, compiler, replace=None):
    """A private store with its own helper. replace: one change to its source."""
    store = folder / '.fire-build'
    store.mkdir(mode=0o700, parents=True)
    source = (ROOT / 'bootstrap/proofcache.c').read_text()
    if replace:
        assert source.count(replace[0]) == 1, f'the planted fault no longer applies: {replace[0]}'
        source = source.replace(*replace)
    (folder / 'proofcache.c').write_text(source)
    libraries = ['-lsqlite3'] + ([] if os.uname().sysname == 'Darwin' else ['-lcrypto'])
    subprocess.run([os.environ.get('CC') or 'cc', '-std=c11', '-O1', '-Wall', '-Wextra', '-Werror', str(folder / 'proofcache.c'),
                    '-o', str(store / 'fireproof'), *libraries], check=True)
    if isinstance(compiler, str):
        (store / 'firec').write_text(compiler)
        (store / 'firec').chmod(0o700)
    else:
        shutil.copy2(compiler, store / 'firec')
    return store


def verdict(command, text, jobs):
    r = subprocess.run(command, input=text, text=True, capture_output=True, timeout=120, env={**os.environ, 'FIRE_JOBS': str(jobs)})
    counts = re.search(r'proof cache: hits=(\d+) misses=(\d+)\n', r.stderr)
    return (r.returncode, re.sub(r'proof cache: .*\n', '', r.stderr)), counts and (int(counts[1]), int(counts[2]))


def concurrent_store(folder, compiler):
    """A first writer can hold the store longer than the old busy timeout."""
    store = helper(folder, compiler)
    db_path = store / 'proof-cache/checks.sqlite3'
    db_path.parent.mkdir(mode=0o700)
    db_path.touch(mode=0o600)
    command = [store / 'fireproof', store]
    db = sqlite3.connect(db_path)
    try:
        db.execute('BEGIN EXCLUSIVE')
        with subprocess.Popen(command, text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as process:
            try:
                out, error = process.communicate(PROGRAM, timeout=.6)
            except subprocess.TimeoutExpired:
                pass
            else:
                raise AssertionError((process.returncode, out, error))
            finally:
                db.commit()
            out, error = process.communicate(timeout=10)
            assert process.returncode == 0 and re.search(r'hits=0 misses=[1-9]', error), (out, error)
            assert 'disabled' not in error, error

        db.execute('BEGIN EXCLUSIVE')
        try:
            result, counts = verdict(command, PROGRAM, 1)
            assert result == (0, 'fire: proof cache disabled for this run: SQLite store is busy or locked\n'), result
            assert counts and counts[0] == 0, counts
        finally:
            db.commit()
        result, counts = verdict(command, PROGRAM, 1)
        assert result == (0, '') and counts and counts[0] > 0 and counts[1] == 0, (result, counts)
        # A check that only reads its answers does not wait for one that writes.
        db.execute('BEGIN IMMEDIATE')
        try:
            result, counts = verdict(command, PROGRAM, 1)
            assert result == (0, '') and counts and counts[0] > 0 and counts[1] == 0, (result, counts)
        finally:
            db.commit()
    finally:
        db.close()

    # Start with no store at all. Every helper should get the same verdict
    # and leave a usable cache even when several try to create it together.
    shutil.rmtree(db_path.parent)
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda _: verdict(command, PROGRAM, 1), range(8)))
    assert all(result == (0, '') and counts for result, counts in results), results
    result, counts = verdict(command, PROGRAM, 1)
    assert result == (0, '') and counts and counts[0] > 0 and counts[1] == 0, (result, counts)
    print('PASS: a busy cache waits, reports an expired lock accurately, and is usable after parallel creation', flush=True)


SMALL = [1, 2, 3, 4, 7, 8]


def program(r):
    """Functions with the same types and few constants. Most claims are true."""
    text, contracts, texts, partial = [], [], [], set()
    k = lambda: r.choice(SMALL)
    slip = lambda n: max(n + (r.choice([-1, 1]) if r.random() < .04 else 0), 0)
    for i in range(r.randrange(3, 11)):
        kind = r.randrange(9)
        if kind == 0:
            contracts.append((f't{i}', 99, 9))
            text.append(f'def t{i}(a: u64) : u64 := if a < {k()} then {k()} else {k()}\n')
        elif kind == 1:
            low, high = k(), k()
            contracts.append((f'p{i}', high, max(low, high) + 1))
            text.append(f'def p{i}(a: u64) : u64\n  requires a < {high}\n  ensures result < {slip(max(low, high) + 1)}\n:= if a < {k()} then {low} else {high}\n')
        elif kind in (2, 3) and contracts:
            name, need, bound = r.choice(contracts)
            total = name not in partial and r.random() < .7
            partial.update([] if total else [f'c{i}'])
            contracts.append((f'c{i}', min(need, 5), bound + 1 if total else 99))
            text.append(f'{"" if total else "partial "}def c{i}(a: u64) : u64\n  requires a < {slip(min(need, 5))}\n'
                        + f'  ensures result <= {slip(bound)}\n' * total + f':= {name}(a)\n')
        elif kind == 4:
            need = k()
            texts.append((f'y{i}', need))
            text.append(f'partial def y{i}(s: Bytes) : u64\n  requires byteLen(s) >= {need}\n:= byteGet(s, {slip(need - 1)})\n')
        elif kind == 5 and texts and r.random() < .7:
            name, need = r.choice(texts)
            text.append(f'partial def l{i}() : u64 := {name}(lit("{"x" * slip(max(need, k()))}")) + 0 * {name}(lit("{"y" * need}"))\n')
        elif kind == 5:
            n = k()
            text.append(f'def b{i}() : u64 := let b := bytes("{"x" * n}"); let c := bytes("{"y" * k()}"); get(b, {slip(n - 1)}) + 0 * len(c)\n')
        elif kind == 6 and len(contracts) > 1 + len(partial):
            (f, a, x), (g, b, y) = r.sample([c for c in contracts if c[0] not in partial], 2)
            text.append(f'def d{i}(a: u64) : bool\n  requires a < {min(a, b)}\n  ensures result\n:= {f}(a) + {g}(a) <= {x + y}\n'
                        f'theorem e{i}(a: u64): a < {min(a, b)} -> {f}(a) = {r.choice([f, f, f, f, f, g])}(a) := by decide\n')
        elif kind == 7:
            text.append(f'def r{i}() : bool uses [Disk.Read]{"" if r.random() < .8 else " ensures result"} := '
                        f'let a := Disk.read({k()}); let b := Disk.read({k()}); a = b || {"b" if r.random() < .9 else "a"} != a\n')
        elif kind == 8:
            n = k()
            text.append(f'def z{i}(n: u64) : u64\n  requires n < {n}\n:= let b := buffer({slip(n)}); let c := set(b, n, {k()}); get(c, n)\n')
    return ''.join(text)


def edited(r, text):
    """One constant or one called name, or the order of two functions."""
    if r.random() < .3:
        parts = re.split(r'(?m)^(?=def|partial def|theorem)', text)
        a, b = r.randrange(len(parts)), r.randrange(len(parts))
        parts[a], parts[b] = parts[b], parts[a]
        return ''.join(parts)
    if r.random() < .3:
        names = re.findall(r'(?m)^(?:partial )?def ([tpc]\d+)', text)
        uses = [m for m in re.finditer(r'(?<=[ (>])[tpc]\d+(?=\()', text) if not text[:m.start()].endswith('def ')]
        if len(names) > 1 and uses:
            m = r.choice(uses)
            return text[:m.start()] + r.choice(names) + text[m.end():]
    m = r.choice(list(re.finditer(r'\b\d+\b(?!\()', text)) or [None])
    return text if m is None else text[:m.start()] + str(r.choice(SMALL)) + text[m.end():]


def differential(folder, compiler, plain, count, seed, replace=None):
    """Many programs, one store. Return the first wrong verdict, and statistics."""
    store = helper(folder, compiler, replace)
    # Keep small regression pairs ahead of the random search. Each edit
    # changes one dependency, one literal length or one use of a name.
    literal = '''partial def want(s: Bytes) : u64 requires byteLen(s) >= 2 := byteGet(s, 1)
partial def invoke() : u64 := want(lit("ab"))'''
    same = 'theorem same(a:u64,b:u64) : a = a := by decide'
    for good, bad in ((PROGRAM, PROGRAM.replace(':= 1', ':= 4')),
                      (literal, literal.replace('"ab"', '"a"')),
                      (same, same.replace('a = a', 'a = b'))):
        for text in (good, bad, bad, good):
            want, _ = verdict([str(plain), '--check'], text, 1)
            assert want[0] == int(text == bad), (text, want)
            got, _ = verdict([str(store / 'fireproof'), str(store)], text, 1)
            if got != want:
                return f'edit: {got}, without the cache {want}\n{text}', None
    r = random.Random(f'cache{seed}')
    accepted = checks = hits = asked = 0
    for n in range(count):
        text = program(r)
        for step in range(4):
            jobs = r.choice([1, 1, 3])
            want, _ = verdict([str(plain), '--check'], text, 1)
            got, counts = verdict([str(store / 'fireproof'), str(store)], text, jobs)
            if got != want:
                return f'program {n}, step {step}: {got}, without the cache {want}\n{text}', None
            checks, accepted = checks + 1, accepted + (want[0] == 0)
            hits, asked = hits + counts[0], asked + sum(counts)
            if step == 0:
                again, counts = verdict([str(store / 'fireproof'), str(store)], text, jobs)
                if again != want or counts[1]:
                    return f'program {n}, unchanged: {again} {counts}, without the cache {want}\n{text}', None
            text = edited(r, text)
    return None, (checks, accepted, hits, asked)


def long_program(r):
    """Enough new questions to start the workers (64). Often one late claim is false."""
    n = r.randint(110, 160)
    wrong = r.choice([None, r.randint(n * 3 // 4, n - 1)])
    # The helper distinguishes the integer image and the bit-vector query.
    out = ['partial def first(s: Bytes) : u64 requires byteLen(s) >= 1 := byteGet(s, 0)'][:r.randint(0, 1)]
    for i in range(n):
        k = r.randint(1, 10 ** 6)
        bound = k + (0 if i == wrong else r.randint(1, 9))
        out.append(f'def f{i}(a: u64) : u64\n  requires a < {k}\n  ensures result < {bound}\n:= a + 1')
        if r.random() < .05:  # refuted by integers alone, proved on 64-bit words
            out.append(f'theorem t{i}(a: u64) : Bit.xor(a, a) = 0 := by decide')
    return '\n'.join(out) + '\n'


def workers(folder, compiler, plain, count, seed):
    """Answers that come from other processes are kept as well. Return the first wrong verdict."""
    store = helper(folder, compiler)
    r = random.Random(f'workers{seed}')
    for n in range(count):
        text = long_program(r)
        want, _ = verdict([str(plain), '--check'], text, 1)
        for step in 'new', 'unchanged':
            got, counts = verdict([str(store / 'fireproof'), str(store)], text, 3)
            if got != want or step == 'unchanged' and counts[1]:
                return f'long program {n}, {step}: {got} {counts}, without the cache {want}\n{text}'
    return None


# Reads the questions from stdin: context added, question, logic, answer to give.
STAND_IN = """#!/usr/bin/env python3
import json, os, struct, sys
def read(n):
    b = b''
    while len(b) < n: b += os.read(1, n - len(b)) or sys.exit(3)
    return b
os.write(1, struct.pack('<QQ', *VERSION))
got = []
for added, question, logic, answer, *probe in json.load(sys.stdin):
    added, question = added.encode('latin-1'), question.encode('latin-1')
    os.write(1, struct.pack('<QQQ', len(added), len(question), logic) + added + question)
    got.append(read(1)[0])
    if probe:
        # At a batch boundary or before solving a miss, let a writer in.
        import sqlite3
        db = sqlite3.connect('proof-cache/checks.sqlite3', timeout=0)
        db.execute('BEGIN EXCLUSIVE')
        db.commit()
        db.close()
    if not got[-1]: os.write(1, bytes([answer]))
os.write(1, bytes(24))
sys.stderr.write(json.dumps(got) + '\\n')
"""


def ask(store, items):
    r = subprocess.run([str(store / 'fireproof'), str(store)], input=json.dumps(items), text=True, capture_output=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stderr.split('\n')[0])


def batches(folder):
    """Exercise collisions and resizing, then mix database hits and new questions."""
    store = helper(folder, STAND_IN.replace('VERSION', '(4, 0)'))
    items = [('', f'(assert (= v1 {i}))', 154, 2 + i % 2) for i in range(2051)]
    answers = [item[-1] for item in items]
    assert ask(store, items + items[::-1]) == [0] * len(items) + answers[::-1]
    assert ask(store, items) == answers
    new = ('', '(assert (= v1 5000))', 154, 3)
    # Release a batch at 128 hits, as well as at a miss in a shorter batch.
    mixed = items[:127] + [(*items[127], 'probe')] + items[:3] + [(*new, 'probe'), new]
    assert ask(store, mixed) == answers[:128] + answers[:3] + [0, 3]
    assert ask(store, [new]) == [3]


NAME = re.compile(r'(?<![\w~!@$%^&*+=<>.?/-])(v|f|io|lit)(0|[1-9]\d{0,8})(?![\w~!@$%^&*+=<>.?/-])')
FACT = re.compile(r'\(assert \((?:(=) \(wlen (\w+)\) \(_ bv(\d+) 64\)|bvule \((?:wlen|bblen) (\w+)\) \(_ bv17592186044416 64\))\)\)')


def reference(commands, text, logic):
    """The key as text: the plain rule, without any of the helper's machinery."""
    definition, facts, rest, sized = {}, {}, [], set()
    for command in commands:
        m = re.match(r'\((declare-const|declare-fun|define-fun) (\S+) ', command)
        f = FACT.fullmatch(command)
        name = f and (f[2] or f[4])
        if m and NAME.fullmatch(m[2]):
            definition[m[2]] = command
        elif f and definition.get(name, '').startswith('(declare-const') and not (f[1] and (name in sized or int(f[3]) >= 2**32)):
            facts.setdefault(name, []).append(command)
            if f[1]:
                sized.add(name)
        else:
            rest.append(command)
    fixed, todo = set(), list(rest)
    while todo:
        for m in NAME.finditer(todo.pop()):
            if m[0] not in fixed:
                fixed.add(m[0])
                todo += [definition.get(m[0], '')] + facts.get(m[0], [])
    number = {}

    def spell(part):
        return NAME.sub(lambda m: m[0] if m[0] in fixed else f'<{number.setdefault(m[0], len(number))}>', part)
    key = [str(logic), '\n'.join(rest), spell(text)]
    key += sorted(definition.get(n, '') + ''.join(facts.get(n, [])) for n in fixed)
    done = 0
    while done < len(number):
        n = list(number)[done]
        key.append(spell(definition.get(n, '')) + '|' + '|'.join(map(spell, facts.get(n, []))))
        done += 1
    return '\n'.join(key)


def context(r):
    """A few definitions and facts, sometimes of a kind that Fire never writes."""
    names = r.sample(range(1, 60), 8)
    out, consts, functions = [], [], []
    for n in names:
        x, y = r.choice(consts or ['a']), r.choice(functions or ['g'])
        kind = r.randrange(8)
        if kind < 3:
            consts.append(f'{r.choice(["io", "lit"])}{n}')
            out.append(f'(declare-const {consts[-1]} W)')
            for _ in range(r.randrange(3)):
                out.append(r.choice(['(assert (bvule (bblen {}) (_ bv17592186044416 64)))', '(assert (bvule (wlen {}) (_ bv17592186044416 64)))', '(assert (= (wlen {}) (_ bv1 64)))', '(assert (= (wlen {}) (_ bv2 64)))']).format(consts[-1]))
        elif kind == 3:
            functions.append(f'f{n}')
            out.append(f'(declare-fun f{n} ( W) W)')
        elif kind == 4:
            functions.append(f'f{n}')
            out.append(f'(define-fun f{n} ((v{n + 60} W)) W ({y} {r.choice([f"v{n + 60}", x])}))')
        elif kind == 5:
            consts.append(f'v{n}')
            out.append(f'(define-fun v{n} () W {x})')
            out.append(f'(assert (rng v{n}))')
        elif kind == 6 and r.random() < .3:
            out.append(f'(assert (= ({y} {x}) {r.choice(consts or ["a"])}))')
    return out


def question(r, commands):
    defined = re.findall(r'\((?:declare-const|declare-fun|define-fun) (\w+) \(?(.)', ' '.join(commands))
    functions = [n for n, _ in defined if n[0] == 'f'] or ['g']
    consts = [n for n, _ in defined if n[0] != 'f'] or ['a']

    def term():
        return r.choice([f'({r.choice(functions)} {r.choice(consts)})', r.choice(consts), f'v{r.randrange(900, 903)}', '(_ bv1 64)', '(_ bv2 64)'])
    return f'(push 1) (assert (= {term()} {term()})) (assert (not (= {term()} {term()}))) (check-sat)'


ONE = '(declare-fun f1 ( W) W) (declare-fun f2 ( W) W) '
LENGTH = '(declare-const lit5 W) (assert (= (wlen lit5) (_ bv1 64))) '
# Pairs of a context and a question. The answer to the first must not be used for the second.
DIFFERENT = [
    (('(define-fun f1 () W (_ bv1 64)) ', '(= f1 (_ bv1 64))'),
     ('(define-fun f1 () W (_ bv2 64)) ', '(= f1 (_ bv1 64))')),
    ((ONE + '(assert (= (f1 a) a)) ', '(= (f1 a) a)'), (ONE + '(assert (= (f1 a) a)) ', '(= (f2 a) a)')),
    ((ONE + '(define-fun f3 ((v9 W)) W (f1 v9)) ', '(= (f3 a) (f1 a))'), (ONE + '(define-fun f3 ((v9 W)) W (f1 v9)) ', '(= (f3 a) (f2 a))')),
    ((ONE + '(define-fun f3 ((v9 W)) W (f1 v9)) (assert (= (f3 a) b)) ', '(= (f1 a) b)'),
     (ONE + '(define-fun f3 ((v9 W)) W (f1 v9)) (assert (= (f3 a) b)) ', '(= (f2 a) b)')),
    ((ONE + '(assert (= (f1 a) a)) ', '(= (f1 a) a)'), (ONE + '(assert (= (f2 a) a)) ', '(= (f1 a) a)')),
    ((LENGTH + '(assert (= (wlen lit5) (_ bv2 64))) ', 'false'), (LENGTH, 'false')),
    ((LENGTH + '(assert (= (wlen lit5) (_ bv99999999999 64))) ', 'false'), (LENGTH, 'false')),
    ((LENGTH, '(= (wlen lit5) (_ bv1 64))'), (LENGTH.replace('(_ bv1 64)', '(_ bv2 64)'), '(= (wlen lit5) (_ bv1 64))')),
    (('(define-fun v5 () W (_ bv3 64)) (assert (bvule (wlen v5) (_ bv17592186044416 64))) ', 'false'), ('(define-fun v5 () W (_ bv3 64)) ', 'false')),
    (('(declare-const io1 W) (declare-const io2 W) (assert (bvule (bblen io1) (_ bv17592186044416 64))) ', '(rng io1)'), ('(declare-const io1 W) (declare-const io2 W) (assert (bvule (bblen io1) (_ bv17592186044416 64))) ', '(rng io2)')),
    (('', '(g v1 v2 v1)'), ('', '(g v1 v2 v2)')), (('', '(= (_ bv10 64) v1)'), ('', '(= (_ bv11 64) v1)')), (('', '(= v01 v1)'), ('', '(= v1 v1)')),
    (('', '(let ((x1 v1)) x1)'), ('', '(let ((x1 v1)) x2)')), (('(assert false) ', 'false'), ('', 'false')),
]


def protocol(folder, count, seed, replace=None):
    """The helper must know a question exactly when the reference has seen its key."""
    store = helper(folder, STAND_IN.replace('VERSION', '(4, 0)'), replace)
    r = random.Random(f'protocol{seed}')
    seen, known = {}, 0
    # Check specific regressions before the random run so bad helpers fail fast.
    shifted = [('(declare-const io5 W) (assert (bvule (bblen io5) (_ bv17592186044416 64))) ', '(assert (g io5 v9))', 300000, 1)]
    for k, (first, second) in enumerate(DIFFERENT):
        for (before, claim), want in ((first, 0), (second, 0), (first, 1)):
            if ask(store, [(before, f'(push 1) (assert (not {claim})) (check-sat) {k}', 300000, 1)]) != [want]:
                return f'{before!r} {claim!r}: known is not {want}', known
    strange = ['(declare-const io5 W) (declare-const io5 W) ', '(assert "io5") ', '(assert |io5|) ', '(assert a) ; io5\n', '(assert (rng io5)', '(assert \x01) ', ') ', 'x ']
    ask(store, shifted)
    if ask(store, [(shifted[0][0].replace('io5', 'io77'), '(assert (g io77 v8))', 300000, 1)]) != [1]:
        return 'the same question at another place is not known', known
    for text in strange:  # not understood: never answered, and never kept
        for _ in range(2):
            if any(ask(store, [(text, '(assert (g io5 v9))', 300000, 1), ('', '(check-sat)', 300000, 1)])):
                return f'answers a question after {text!r}', known
    # A failed integer approximation must never supply the bit-vector answer
    # or cause a different integer budget to skip its own attempt.
    modes = [('', '(assert (modes v2))', mode, answer) for mode, answer in
             [(20000, 1), (20001, 2), (300000, 1), (154, 3)]]
    if ask(store, modes + modes) != [0, 0, 0, 0, 1, 2, 1, 3]:
        return 'confuses solver modes or integer budgets', known
    if any(ask(store, [('', '(assert (h v1))', 300000, 0)] * 2)):
        return 'keeps an answer that the solver did not give', known
    old = []
    for _ in range(count):
        commands, cut, texts = context(r), None, [None, None]
        if old and r.random() < .5:  # an old context at another place, sometimes with one more command
            commands, cut, texts = r.choice(old)
            to = r.sample(range(1, 1000), 999)
            commands, texts = [[NAME.sub(lambda m: m[1] + str(to[int(m[2]) - 1]), t) for t in part] for part in (commands, texts)]
            if r.random() < .3:
                commands.insert(0, r.choice(['(declare-const io5000 W)', '(assert (= (g a) a))']))
                cut += 1
        else:
            cut = r.randrange(len(commands) + 1)
            texts = [question(r, commands[:cut]), question(r, commands)]
            old.append((commands, cut, texts))
        items, want = [], []
        for part, before, text in ((commands[:cut], commands[:cut], texts[0]), (commands[cut:], commands, texts[1])):
            logic, answer = r.choice([(154, 2), (154, 3), (300000, 2), (300000, 1)])
            key = reference(before, text, logic)
            want.append(seen.get(key, 0))
            answer = seen.setdefault(key, answer)
            items.append((''.join(c + ' ' for c in part), text, logic, answer))
        got = ask(store, items)
        known += sum(map(bool, got))
        if got != want:
            return f'{items}: helper {got}, reference {want}', known
    return None, known


def bounded(folder, compiler):
    """A store that has grown past its limit starts over, and stays right."""
    store = helper(folder, compiler, ('#define STORE_LIMIT (128 * 1024 * 1024)', '#define STORE_LIMIT 40000'))
    command = [str(store / 'fireproof'), str(store)]
    sizes = []
    for i in range(12):
        text = ''.join(f'def f{j}(a: u64) : u64\n  requires a < {i * 100 + j + 1}\n  ensures result < {i * 100 + j + 2}\n:= a\n' for j in range(40))
        (code, error), first = verdict(command, text, 1)
        sizes.append((store / 'proof-cache/checks.sqlite3').stat().st_size)
        (again, _), second = verdict(command, text, 1)
        if code or again or error or not first[1] or (second[1] and sizes[-1] <= 40000):
            return f'{code} {again} {error} {first} {second} {sizes}'
    return None if max(sizes) < 120000 and min(sizes) < max(sizes) else f'the store grows without limit: {sizes}'


HELPER_FAULTS = [
    ('forgets the definitions', ('if (name->def) number(', 'if (0) number('), 'both'),
    ('forgets the facts', ('for (size_t f = name->facts; f; f = texts[f - 1].next) {\n            put(', 'for (size_t f = 0; f; f = texts[f - 1].next) {\n            put('), 'both'),
    ('gives every name the same number', ('names[i].number = (uint32_t)queue_count;', 'names[i].number = 0;'), 'both'),
    ('numbers names in fixed commands', ('if (names[i].pinned) {\n            put', 'if (0) {\n            put'), 'protocol'),
    ('leaves out fixed commands', ('    pin(from, context.n);\n    return 1;', '    return 1;'), 'protocol'),
    ('lets two lengths contradict', ('if (k == 0 && names[i].sized++) break;', ''), 'protocol'),
    ('ignores the logic', ('put(&stream, &mode, sizeof mode);', '(void)mode;'), 'protocol'),
    ('accepts text that it does not understand', ('usable = usable && commands(text, added);', 'commands(text, added);'), 'protocol'),
    ('confuses proved and refuted', ('remember(key, answer);', 'remember(key, PROVED);'), 'both'),
]
# Each with the test that must notice it.
COMPILER_FAULTS = [
    ('sends half of a question', 'proofAsk(s,ce(151)-ce(160),m)', 'proofAsk(s,(ce(151)-ce(160))/2,m)', 'random'),
    ('keeps every answer of a worker as proved', 'proofTell(m,r-1)', 'proofTell(m,1)', 'workers'),
    ('does not say which logic it asks in', 'rtStore(h+16,m)', 'rtStore(h+16,300000)', 'workers'),
]


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--count', type=int, default=150, help='random programs, each checked with three edits')
    parser.add_argument('--seed', type=int, default=1)
    parser.add_argument('--jobs', type=int, default=min(4, os.cpu_count() or 1))
    opts = parser.parse_args()
    # Join the path before sharing it. Concurrent first use of a multipart
    # Path on free-threaded Python 3.14.0 can yield "." instead of firec.
    compiler = Path(os.fspath(ROOT / '.fire-build/firec'))
    failed = []
    with tempfile.TemporaryDirectory(dir=ROOT / '.fire-build', prefix='check-proof-') as tmp, ThreadPoolExecutor(opts.jobs) as pool:
        tmp = Path(tmp)
        concurrent_store(tmp / 'concurrent', compiler)
        first = pool.submit(edits, tmp / 'edits')
        share = -(-opts.count // opts.jobs)
        parts = list(pool.map(lambda i: differential(tmp / f'random{i}', compiler, compiler, share, f'{opts.seed}-{i}'), range(opts.jobs)))
        first.result()
        print('every edit gives the verdict of an ordinary check', flush=True)
        failed += [p for p, _ in parts if p]
        checks, accepted, hits, asked = [sum(x) for x in zip(*(s for _, s in parts if s))] or [0] * 4
        print(f'{checks} random checks, {accepted} accepted: same verdicts; {hits} of {asked} answers were known', flush=True)
        if not failed and (not checks // 5 < accepted < checks * 4 // 5 or hits < asked // 2):
            failed.append('too few useful random programs')
        failed += filter(None, [bounded(tmp / 'bounded', compiler)])
        batches(tmp / 'batches')
        long = max(8, opts.count // 10)
        failed += filter(None, [workers(tmp / 'workers', compiler, compiler, long, opts.seed)])
        print(f'{long} long programs: the answers of other processes are kept and right', flush=True)
        wrong, known = protocol(tmp / 'protocol', 400, opts.seed)
        failed += [wrong] * bool(wrong)
        print(f'800 made-up questions: same keys as the reference; {known} were known', flush=True)
        if not wrong and known < 40:
            failed.append('too few made-up questions repeat')

        source = ''.join(line for f in sorted((ROOT / 'bootstrap').glob('*.fire'))
                         for line in f.read_text().splitlines(True) if not re.match(r'[ \t]*--', line))
        broken = list(pool.map(lambda i: build((compiler, source, tmp, f'compiler{i}', *COMPILER_FAULTS[i][1:3])), range(len(COMPILER_FAULTS))))

        def plant(job):
            i, (name, change, where) = job
            missed = []
            if where != 'random' and not protocol(tmp / f'fault{i}p', 400, opts.seed, change)[0]:
                missed.append(f'a helper that {name} passes the protocol test')
            if where != 'protocol' and not differential(tmp / f'fault{i}r', compiler, compiler, 400, opts.seed, change)[0]:
                missed.append(f'a helper that {name} passes the random test')
            return missed
        for missed in pool.map(plant, enumerate(HELPER_FAULTS)):
            failed += missed
        for i, (name, _, _, where) in enumerate(COMPILER_FAULTS):
            run = tmp / f'compiler-run{i}'
            if not (workers(run, broken[i], compiler, 8, opts.seed) if where == 'workers' else
                    differential(run, broken[i], compiler, 100, opts.seed)[0]):
                failed.append(f'a compiler that {name} passes')
        print(f'{len(HELPER_FAULTS)} broken helpers and {len(COMPILER_FAULTS)} broken compilers are noticed', flush=True)
    for f in failed[:4]:
        print('FAIL:', f)
    if failed:
        raise SystemExit(f'FAIL: {len(failed)} problems')
    print('PASS: remembered answers never change a verdict')


if __name__ == '__main__':
    main()
