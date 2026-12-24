#!/usr/bin/env python3
"""Exercise a freshly built POSIX compiler without touching its real cache."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PROGRAM = '''def leaf() : u64 := 1
def spare() : u64 := 42
def step(x: u64, y: u64) : u64 := if x = 0 then y else 0
def mid() : u64 := let v := step(0, leaf()); v
theorem small() : mid() < 4 := by decide
#eval mid()
'''


def test(folder):
    # One trusted driver, an unrelated project and no inherited database.
    for filename in ('fire', 'firec', 'bootstrap/project.sh', 'bootstrap/proofcache.c', '.fire-build/firec'):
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

    def check(text, hits, misses, error=None):
        source.write_text(text)
        result = run('check', '--json', '--incremental')
        report = json.loads(result.stdout)
        assert report['command'] == 'check' and report['ok'] == (error is None), report
        assert report['cache'] == dict(hits=hits, misses=misses), report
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
    for action in ('build', 'run', 'test', 'explain'):
        assert run(action, '--incremental').returncode == 2
    assert not database.exists()
    cold = run('check', '--incremental', 'src/main.fire')
    assert cold.returncode == 0 and 'hits=0 misses=5' in cold.stderr, cold
    assert database.is_file() and other.read_bytes() == b'never use this project-local cache'
    check('-- moved declaration offsets\n' + PROGRAM, 5, 0)
    check(PROGRAM.replace(':= 1', ':= 2'), 2, 3)
    # Insert an unrelated declaration: arena ids change but digests do not.
    check('def before() : bool := true\n' + PROGRAM, 5, 1)
    invalid = PROGRAM.replace(':= 1', ':= 4')
    for _ in range(2):  # not even the valid prefix of a failed run is published
        check(invalid, 2, 3, 'cannot prove theorem')
    check(PROGRAM + 'def leaf() : u64 := 1', 0, 0, 'duplicate declaration')
    check(PROGRAM + 'def', 0, 0, 'expected an identifier')

    # Both implicit refinement edges and explicit second clauses must count.
    cases = [
        ('type Small := u64 where self < 4\ndef bound(x: Small) : u64 := x\n'
         'theorem legal() : bound(3) = 3 := by decide', 3, 'cannot prove call requirement'),
        ('type Tiny := u64 where self < 4\ndef produce() : Tiny := 3', 2, 'cannot prove postcondition'),
        ('def cap() : u64 := 4\ndef accept(x: u64) : u64 requires x < 10 requires x < cap() := x\n'
         'theorem ok() : accept(3) = 3 := by decide', 3, 'cannot prove call requirement'),
        ('def maxVal() : u64 := 4\ndef value() : u64 ensures result >= 1 ensures result < maxVal() := 3',
         2, 'cannot prove postcondition'),
    ]
    for program, total, error in cases:
        check(program, 0, total)
        check(program, total, 0)
        check(program.replace(' 4\n', ' 3\n'), 0, total, error)
    check(cases[2][0] + '\n#eval accept(4)', 3, 0, 'cannot prove call requirement')
    check(PROGRAM.replace('mid() < 4', 'mid() = 0'), 4, 1, 'cannot prove theorem')

    def warm(program, count):
        check(program, 0, count)
        check(program, count, 0)

    arrays = '''def item() : u64 := 1
        def upper() : u64 := 2
        def arr() : u64 := let a := [0,item()]; let b := slice(a,1,upper()); get(b,0)
        def ind() : u64 := arr()
        theorem arrProof() : ind() = 1 := by decide'''
    warm(arrays, 5)
    check(arrays.replace(':= 1\n', ':= 2\n'), 1, 4, 'cannot prove theorem')
    check(arrays.replace(':= 2\n', ':= 3\n'), 1, 2, 'cannot prove slice bounds')
    check(arrays.replace('ind() = 1', 'ind() = 2'), 4, 1, 'cannot prove theorem')

    # parMap, parMapInPlace and all have hidden callback edges, not ordinary args.
    heap = '''def limit() : u64 := 2
        def valid(x: u64) : bool := x < limit()
        def transform(x: u64) : u64 requires x < 2 := x
        def mapping(x: Buffer) : Buffer requires all(x, valid) := parMapInPlace(x, transform)
        def head(v: View) : u64 requires len(v) > 0 := get(v, 0)
        def runMap() : u64 := let src := set(buffer(1), 0, 1);
          let dst := parMap(buffer(1), src, transform); let out := mapping(dst); head(borrow(out))
        theorem mapProof() : runMap() = 1 := by decide'''
    warm(heap, 7)
    check(heap.replace(':= 2\n', ':= 3\n'), 1, 3, 'cannot prove callback requirement')
    check(heap.replace('x < 2 := x', 'x < 2 := 0'), 3, 4, 'cannot prove theorem')
    check(heap.replace('buffer(1), src', 'buffer(2), src'), 5, 1, 'cannot prove equal parMap lengths')
    check(heap.replace('> 0 := get', '> 1 := get'), 4, 2, 'cannot prove call requirement')
    check(heap + '\n#eval let a := buffer(1); let v := borrow(a); let d := drop(a); len(v)', 0, 0, 'while shared reads are live')

    words = '''def offset() : u64 := 0
        def readAt(src: Words) : u64 requires wordLen(src) > 0 := wordGet(src, offset())
        def copyWord(src: Words, dst: MutWords) : u64 requires wordLen(src) > 0 && wordLen(dst) > 0
          := wordSet(dst, 0, readAt(src))'''
    warm(words, 3)
    check(words.replace(':= 0\n', ':= 1\n'), 0, 2, 'cannot prove word slice index')
    check(words.replace('wordSet(dst, 0', 'wordSet(dst, 1'), 2, 1, 'cannot prove word slice index')

    errors = '''def guard(x: u64) : u64 throws [Bad] ensures result = x := if x = 0 then throw Bad else x
        def propagate(x: u64) : u64 throws [Bad] := let y := try guard(x); y
        def substitute() : u64 := 5
        def handled(x: u64) : u64 := try propagate(x) catch Bad then substitute()
        theorem recovery() : handled(0) = 5 := by decide
        def safe() : u64 := propagate(2)
        #eval guard(2)'''
    warm(errors, 6)
    # An unrelated declaration moves the interned tag used in the lowered terms.
    # An offset-only edit leaves the tag alone. An edit in a handler is transitive.
    check('-- shifted bytes\n' + errors, 6, 0)
    check('def pad() : u64 := 7\n' + errors, 1, 6)
    check(errors.replace(':= 5\n', ':= 6\n'), 2, 3, 'cannot prove theorem')
    check(errors.replace('x = 0 then', 'x <= 2 then'), 1, 5, 'unhandled error Bad')
    check(errors.replace('propagate(2)', 'propagate(0)'), 5, 1, 'unhandled error Bad')
    check(errors.replace('#eval guard(2)', '#eval guard(0)'), 6, 0, 'unhandled error Bad')

    payloads = '''def flag(x: u64) : bool throws [Absent] ensures result := if x = 0 then throw Absent else true
        def pred(n: nat) : nat throws [Underflow] ensures result + 1 = n := if n = 0 then throw Underflow else n - 1
        def make(n: u64) : Buffer throws [Empty] ensures len(result) = n := if n = 0 then throw Empty else buffer(n)
        def read(n: u64) : u64 := let buf := try make(n) catch Empty then return 7; get(buf, 0)
        theorem payload(n: nat) : flag(1) && pred(n + 1) = n && read(0) = 7 := by decide'''
    warm(payloads, 5)
    check(payloads.replace('read(0) = 7', 'read(0) = 8'), 4, 1, 'cannot prove theorem')
    check(payloads.replace('pred(n + 1)', 'pred(n)'), 4, 1, 'unhandled error Underflow')
    check(payloads.replace('return 7;', 'return 8;'), 3, 2, 'cannot prove theorem')

    # Each service result, even through a cached wrapper, is independently opaque.
    effects = '''def slot() : u64 := 1
        def load() : u64 uses [Disk.Read] := Disk.read(slot())
        def locked() : u64 uses [Disk.Read, Console.Write, Lock] := with lock(slot()) do defer printWord(0); load()
        def compare() : bool uses [Disk.Read, Console.Write, Lock] := locked() = locked()'''
    warm(effects, 4)
    check(effects.replace(':= 1\n', ':= 2\n'), 0, 4)
    check(effects.replace(':= locked()', 'ensures result := locked()'), 3, 1, 'cannot prove postcondition')
    check(effects.replace('[Disk.Read]', '[]'), 0, 0, 'requires uses')
    files = '''def fetch(path: View) : Buffer uses [Disk.Read] throws [Disk.Missing, Disk.Interrupted, Disk.Failure]
          := try Disk.load(path)
        def save(path: View, data: View) : u64 uses [Disk.Write] throws [Disk.Full, Disk.Interrupted, Disk.Failure]
          := try Disk.write(path, data)
        def remove(path: View) : u64 uses [Disk.Write] throws [Disk.Missing, Disk.Interrupted, Disk.Failure]
          := try Disk.remove(path)
        def size(path: View) : u64 uses [Disk.Read] := let buf := try fetch(path)
          catch Disk.Missing then return 0 catch Disk.Interrupted then return 1 catch Disk.Failure then return 2; len(buf)'''
    warm(files, 4)
    check(files.replace('catch Disk.Missing then return 0 ', ''), 3, 1, 'unhandled error Disk.Missing')
    check(files + '\ndef readSize() : u64 uses [Disk.Read] := let p := bytes("test"); size(borrow(p))', 4, 1)

    # A mixed program changes the solver prelude once, not on each service call.
    mixed = PROGRAM + '''def saveWord(x: u64) : u64 uses [Disk.Write, Lock]
        throws [Disk.Full, Disk.Interrupted, Disk.Failure] := with lock(0) do try Disk.save(0, x)'''
    warm(mixed, 6)
    check(mixed + '\n#eval saveWord(1)', 6, 0, 'unhandled error Disk.Failure')

    # Unsupported and over-budget dependencies taint all callers, including callbacks.
    check('@parallel def par(x:u64) : u64 := x\ndef indirect(x:u64) : u64 := par(x)\n'
          'theorem id() : indirect(10) = 10 := by decide\n'
          'def apply(a: Buffer) : Buffer := parMapInPlace(a, par)', 0, 0)
    huge = 'def big() : u64 := ' + ' ' * (262144 - 60) + '1\ndef use() : u64 := big()'
    check(huge, 0, 0)
    check(huge, 0, 0)
    # A source of up to 1 MiB has room for this many declarations.
    many = ''.join(f'def f{i}() : u64 := 1\n' for i in range(40000))
    check(many, 0, 40000)
    check(many, 40000, 0)

    # A damaged receipt, a busy DB, or a symlink cannot bless an obligation.
    with sqlite3.connect(database) as db:
        db.execute('UPDATE proofs SET receipt = zeroblob(32)')
    check(PROGRAM, 0, 5)
    with db:
        db.execute('BEGIN EXCLUSIVE')
        assert 'cache disabled' in check(PROGRAM, 0, 5)['output']
    db.close()
    check(PROGRAM, 5, 0)
    database.rename(database.with_suffix('.saved'))
    database.symlink_to(other)
    assert 'cache disabled' in check(PROGRAM, 0, 5)['output']
    assert other.read_bytes() == b'never use this project-local cache'
    database.unlink()
    database.with_suffix('.saved').rename(database)

    # Even a wrapper that runs exactly the same binary has a different key.
    compiler.rename(compiler.with_suffix('.real'))
    compiler.write_text('#!/bin/sh\nexec "$0.real" "$@"\n')
    compiler.chmod(0o700)
    check(PROGRAM, 0, 5)
    source.write_text(PROGRAM.replace(':= 1', ':= 3'))
    with ThreadPoolExecutor(max_workers=4) as pool:
        for result in pool.map(lambda _: run('check', '--incremental', '--json'), range(4)):
            assert result.returncode == 0 and json.loads(result.stdout)['ok'], result
    check(source.read_text(), 5, 0)
    compiler.write_text('#!/bin/sh\nexit 0\n')
    broken = run('check', '--json', '--incremental')
    assert broken.returncode != 0 and 'incomplete proof cache protocol' in json.loads(broken.stdout)['diagnostic']


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(dir=ROOT / '.fire-build', prefix='check-proof-') as directory:
        test(Path(directory))
    print('PASS: native incremental proof reuse, invalidation, isolation and failure handling')
