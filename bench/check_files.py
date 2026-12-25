#!/usr/bin/env python3
"""Check the Files.* library: rejected programs, answers on generated trees
compared with Python (including the parallel paths), every error ID, errors
raised on worker threads, and no descriptor leaks after repeated failures."""
import os
from pathlib import Path
import platform
import random
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

ROOT = Path(__file__).resolve().parents[1]
FIREC = ROOT / '.fire-build/firec'
MISSING, DENIED, INVALID, FAILURE = 1_000_005, 1_000_006, 1_000_007, 1_000_008
MIXED = 8  # directories with two kinds of fault
ERRORS = [('Missing', MISSING), ('Denied', DENIED), ('Invalid', INVALID), ('Failure', FAILURE)]

REJECTED = [
    ('no effect',
     'def f() : u64 throws [Files.Missing, Files.Denied, Files.Invalid, Files.Failure] :=\n'
     '  let p := bytes("a"); let w := bytes("b"); try Files.countLines(borrow(p), borrow(w))',
     'operation requires uses [Files.Read]'),
    ('unhandled errors',
     'def f() : u64 uses [Files.Read] := let p := bytes("a"); Files.fileBytes(borrow(p))',
     'unhandled error Files.Missing'),
    ('catch an impossible error',
     'def f() : u64 uses [Files.Read] := let p := bytes("a");\n'
     '  try Files.fileBytes(borrow(p)) catch Files.Missing then 0 catch Files.Denied then 0\n'
     '  catch Files.Invalid then 0 catch Files.Failure then 0',
     'this call does not throw `Files.Invalid`'),
    ('declare an impossible error',
     'def f() : u64 uses [Files.Read] throws [Files.Missing, Files.Denied, Files.Invalid, Files.Failure] :=\n'
     '  let p := bytes("a"); try Files.fileBytes(borrow(p))',
     'is never raised or propagated'),
    ('unproved column',
     'def f(c: u64) : u64 uses [Files.Read] throws [Files.Missing, Files.Denied, Files.Invalid, Files.Failure] :=\n'
     '  let p := bytes("a"); try Files.sumColumn(borrow(p), c)',
     'cannot prove column >= 1'),
    ('owner instead of a view',
     'def f() : u64 uses [Files.Read] throws [Files.Missing, Files.Denied, Files.Failure] :=\n'
     '  let p := bytes("a"); try Files.fileBytes(p)',
     'expected View; use borrow(owner)'),
    ('wrong arity',
     'def f() : u64 uses [Files.Read] throws [Files.Missing, Files.Denied, Files.Failure] :=\n'
     '  let p := bytes("a"); try Files.fileBytes(borrow(p), borrow(p))',
     'wrong number of file arguments'),
    ('reserved name',
     'def Files.countLines(x: u64) : u64 := x',
     'reserved service operation'),
    ('partial definition that leaves an error',
     'partial def f() : u64 uses [Files.Read] := let p := bytes("a");\n'
     '  try Files.fileBytes(borrow(p)) catch Files.Missing then 0 catch Files.Denied then 0',
     'unhandled error Files.Failure'),
    ('parFor worker uses Files.Read without caller effect',
     'def w(i: u64, c: Atomics) : u64 uses [Atomic, Files.Read] requires len(c) = 1 :=\n'
     '  let p := bytes("a");\n'
     '  let n := try Files.fileBytes(borrow(p)) catch Files.Missing then return 0 catch Files.Denied then return 0 catch Files.Failure then return 0;\n'
     '  atomicAdd(c, 0, n)\n'
     'def h(n: u64) : Buffer uses [Atomic] := parFor(buffer(1), n, w)',
     'operation requires uses [Files.Read]'),
    ('parFor worker cannot propagate throws',
     'def w(i: u64, c: Atomics) : u64 uses [Files.Read] throws [Files.Missing, Files.Denied, Files.Failure] requires len(c) = 1 :=\n'
     '  let p := bytes("a"); try Files.fileBytes(borrow(p))\n'
     'def h(n: u64) : Buffer uses [Atomic, Files.Read] := parFor(buffer(1), n, w)',
     'a parallel worker takes (u64, Atomics) for parFor'),
    ('jsonCount missing effect',
     'def f() : u64 throws [Files.Missing, Files.Denied, Files.Invalid, Files.Failure] :=\n'
     '  let p := bytes("a"); let w := bytes("."); try Files.jsonCount(borrow(p), borrow(w))',
     'operation requires uses [Files.Read]'),
    ('jsonSum unhandled error',
     'def f() : u64 uses [Files.Read] :=\n'
     '  let p := bytes("a"); let w := bytes(".");\n'
     '  try Files.jsonSum(borrow(p), borrow(w)) catch Files.Missing then 0 catch Files.Denied then 0 catch Files.Failure then 0',
     'unhandled error Files.Invalid'),
]

CATCH4 = ''.join(f'\n  catch Files.{name} then {value}' for name, value in ERRORS)
CATCH3 = ''.join(f'\n  catch Files.{name} then {value}' for name, value in ERRORS if name != 'Invalid')


def view(text, edits=()):
    """A Fire expression for an owned byte buffer, with optional raw words."""
    expr = f'bytes("{text}")'
    for index, word in edits:
        expr = f'set({expr}, {index}, {word})'
    return expr


def case(name, op, path, arg=None):
    """op is countLines, sumColumn, sumCsv, fileBytes, countFiles, jsonCount or jsonSum."""
    lets = f'  let p := {view(*path) if isinstance(path, tuple) else view(path)};\n'
    if op in ('countLines', 'countFiles', 'jsonCount', 'jsonSum'):
        lets += f'  let w := {view(*arg) if isinstance(arg, tuple) else view(arg)};\n'
        call = f'Files.{op}(borrow(p), borrow(w))'
    elif op == 'fileBytes':
        call = 'Files.fileBytes(borrow(p))'
    else:
        call = f'Files.{op}(borrow(p), {arg})'
    catches = CATCH3 if op == 'fileBytes' else CATCH4
    return f'def {name}() : u64 uses [Files.Read] :=\n{lets}  try {call}{catches}\n'


def compile_text(src, *flags):
    return subprocess.run([str(FIREC), *flags], input=src.encode(), capture_output=True)


def check_rejections():
    for name, src, message in REJECTED:
        result = compile_text(src + '\n')
        err = result.stderr.decode()
        if result.returncode == 0 or message not in err:
            raise AssertionError(f'{name}: expected {message!r}, got {err.strip()!r}')
    src = case('f', 'fileBytes', 'a') + '#eval f()\n'
    for target in ('macos-x64', 'windows-x64', 'windows-arm64'):
        err = compile_text(src, f'--{target}').stderr.decode()
        if 'Files operations require macOS arm64 or Linux (x64/arm64)' not in err:
            raise AssertionError(f'{target}: {err.strip()!r}')
    for target in ('linux-x64', 'linux-arm64', 'macos-arm64'):
        res = compile_text(src, f'--{target}')
        if res.returncode != 0:
            raise AssertionError(f'{target}: {res.stderr.decode().strip()!r}')


def write_fixtures(top):
    top.mkdir()
    rng = random.Random(7)
    words = ['ring', 'stride', 'ab', 'fire', 'blood', 'x', 'climb']
    # Over 2 MiB so narrow literals take the parallel pread path.
    lines = [' '.join(rng.choice(words) for _ in range(rng.randint(0, 6))) for _ in range(260_000)]
    (top / 'big.txt').write_text('\n'.join(lines))  # no final LF
    (top / 'small.txt').write_text('ring a\nnone\nringring\n\nab ring\n')
    rows = [f'{rng.randint(0, 999)} {rng.randint(0, 10**12)} z' for _ in range(150_000)]
    rows += ['7', '  8   9  ', '\t10\t11\r', '']
    (top / 'cols.txt').write_text('\n'.join(rows) + '\n')
    (top / 'data.csv').write_text(''.join(f'k{i},{i * 3},,{i}\n' for i in range(20_000)) + 'tail,4\n')
    (top / 'bad.txt').write_text('1 2\n3 abc\n')
    (top / 'nul.csv').write_bytes(b'1,2\n3,\x004\n')
    (top / 'over.txt').write_text('18446744073709551615\n1\n')
    (top / 'tiny.csv').write_text('a,5\nb,7\n')
    (top / 'good.json').write_text('{"items":[{"id":1,"v":10,"name":"a"},{"id":2,"v":25,"name":"\\uD83D\\uDE00"},{"id":3,"v":0,"name":"c"}],"empty":[]}')
    (top / 'empty_arr.json').write_text('[]')
    (top / 'deep_ok.json').write_text('[' * 64 + '1' + ']' * 64)
    (top / 'deep_bad.json').write_text('[' * 65 + '1' + ']' * 65)
    (top / 'bad.json').write_text('{')
    (top / 'nul.json').write_text('{"a":"\\u0000"}')
    (top / 'surr.json').write_text('{"a":"\\uD800"}')
    (top / 'huge.json').write_text('{"a":1e500}')
    (top / 'neg.json').write_text('{"a":-1}')
    (top / 'flt.json').write_text('{"a":1.5}')
    (top / 'str_num.json').write_text('{"a":"12"}')
    (top / 'u64max.json').write_text('[18446744073709551615]')
    (top / 'u64over_elem.json').write_text('[18446744073709551616]')
    (top / 'u64over_sum.json').write_text('[18446744073709551615,1]')
    tree = top / 'tree'
    for d in range(6):  # at least four subdirectories use three worker lanes
        sub = tree / f'd{d}' / 'inner'
        sub.mkdir(parents=True)
        for f in range(40):
            (tree / f'd{d}' / f'sample.{f}.txt').write_bytes(b'x' * rng.randint(0, 5000))
            (sub / f'other{f}.dat').write_bytes(b'y' * rng.randint(0, 3000))
    (tree / '.hidden').mkdir()
    (tree / '.hidden' / 'sample.secret').write_bytes(b'z' * 999)
    (tree / '.dot.sample.txt').write_bytes(b'q' * 7)
    (tree / 'link.sample').symlink_to(top / 'big.txt')
    (tree / 'dirlink').symlink_to(tree / 'd0', target_is_directory=True)
    (top / 'filelink.txt').symlink_to(top / 'small.txt')
    (top / '.secret').mkdir()
    (top / '.secret' / 'a.txt').write_text('ring\n')
    (top / 'locked.txt').write_text('ring\n')
    os.chmod(top / 'locked.txt', 0)
    # One unreadable directory beside five readable ones: a worker lane fails.
    lanes = top / 'lanes'
    for d in range(5):
        (lanes / f'ok{d}').mkdir(parents=True)
        (lanes / f'ok{d}' / 'f.txt').write_bytes(b'1' * 10)
    (lanes / 'shut').mkdir()
    (lanes / 'shut' / 'f.txt').write_bytes(b'1')
    os.chmod(lanes / 'shut', 0)
    seq = top / 'seq'  # fewer than four subdirectories: the caller's thread
    (seq / 'open').mkdir(parents=True)
    (seq / 'shut').mkdir()
    os.chmod(seq / 'shut', 0)
    # Two kinds of fault side by side: closed directories fail at once, deep ones
    # after 64 levels. Names differ, so either kind comes first in some of them.
    for m in range(MIXED):
        for k in range(4):
            d = top / 'mixed' / f'm{m}' / f'{"deep" if k % 2 else "shut"}{m * 7 + k}'
            d.mkdir(parents=True)
            if k % 2:
                d.joinpath(*'d' * 65).mkdir(parents=True)
            else:
                d.chmod(0)
    deep = top / 'deep'
    path = deep
    for _ in range(70):
        path = path / 'd'
    path.mkdir(parents=True)
    (path / 'f.txt').write_text('1')
    return top


def count_lines(path, literal):
    data = path.read_bytes()
    lines = data.split(b'\n')
    if lines and lines[-1] == b'':
        lines.pop()
    return sum(literal in line for line in lines)


def sum_column(path, column, sep):
    total = 0
    for line in path.read_bytes().split(b'\n'):
        line = line[:-1] if line.endswith(b'\r') else line
        fields = line.split(sep) if sep else line.split()
        if column <= len(fields) and fields[column - 1]:
            total += int(fields[column - 1])
    return total


def walk(top):
    for root, dirs, files in os.walk(top):
        dirs[:] = [d for d in dirs if not d.startswith('.') and not os.path.islink(os.path.join(root, d))]
        for name in files:
            full = os.path.join(root, name)
            if not name.startswith('.') and not os.path.islink(full):
                yield name, os.path.getsize(full)


def program(cases):
    src = ''.join(case(f'c{i}', *spec[:-1]) for i, spec in enumerate(cases))
    return src + ''.join(f'#eval c{i}()\n' for i in range(len(cases)))


def build(work, name, src):
    path = work / f'{name}.fire'
    path.write_text(src)
    exe = work / name
    result = subprocess.run([str(ROOT / 'firec'), 'build', str(path), '-o', str(exe)],
                            capture_output=True, text=True)
    if result.returncode != 0:
        raise AssertionError(f'{name} failed to build: {result.stderr.strip()}')
    return exe


def check_runtime(work, top):
    t = top
    cases = [
        ('countLines', 'big.txt', 'ring', count_lines(t / 'big.txt', b'ring')),
        ('countLines', 'big.txt', 'ab', count_lines(t / 'big.txt', b'ab')),
        ('countLines', 'big.txt', 'x', count_lines(t / 'big.txt', b'x')),
        ('countLines', 'big.txt', 'ring fire', count_lines(t / 'big.txt', b'ring fire')),
        ('countLines', 'big.txt', '', count_lines(t / 'big.txt', b'')),
        ('countLines', 'small.txt', 'ring', 3),
        ('countLines', 'small.txt', ('aXb', [(1, 0)]), 0),  # a NUL byte is a valid literal
        ('sumColumn', 'cols.txt', 1, sum_column(t / 'cols.txt', 1, None)),
        ('sumColumn', 'cols.txt', 2, sum_column(t / 'cols.txt', 2, None)),
        ('sumColumn', 'cols.txt', 9, 0),
        ('sumCsv', 'data.csv', 2, sum_column(t / 'data.csv', 2, b',')),
        ('sumCsv', 'data.csv', 4, sum_column(t / 'data.csv', 4, b',')),
        ('countFiles', 'tree', 'sample.', sum('sample.' in n for n, _ in walk(t / 'tree'))),
        ('countFiles', 'tree', '', sum(1 for _ in walk(t / 'tree'))),
        ('fileBytes', 'tree', None, sum(s for _, s in walk(t / 'tree'))),
        ('fileBytes', 'tree/d3', None, sum(s for _, s in walk(t / 'tree/d3'))),
        ('fileBytes', 'lanes/ok1', None, 10),
        # Missing
        ('countLines', 'nope.txt', 'a', MISSING),
        ('fileBytes', 'tree/nope/deeper', None, MISSING),
        # Denied: links, hidden or absolute names, control bytes, wrong kinds, permissions
        ('countLines', 'filelink.txt', 'a', DENIED),
        ('countFiles', 'tree/dirlink', 'a', DENIED),
        ('countLines', '.secret/a.txt', 'a', DENIED),
        ('sumColumn', '/etc/hosts', 1, DENIED),
        ('countLines', ('smallXtxt', [(5, 7)]), 'a', DENIED),
        ('countLines', ('smallXtxt', [(5, 302)]), 'a', DENIED),
        ('countLines', 'tree', 'a', DENIED),
        ('fileBytes', 'small.txt', None, DENIED),
        ('countLines', 'locked.txt', 'ring', DENIED),
        ('fileBytes', 'lanes', None, DENIED),       # from a worker lane
        ('countFiles', 'lanes', 'f', DENIED),       # sequential walk
        ('fileBytes', 'seq', None, DENIED),         # caller's own lane
        ('fileBytes', '', None, DENIED),
        # Invalid
        ('countLines', 'small.txt', ('aXb', [(1, 10)]), INVALID),
        ('countLines', 'small.txt', ('aXb', [(1, 300)]), INVALID),
        ('countFiles', 'tree', ('aXb', [(1, 0)]), INVALID),
        ('sumColumn', 'bad.txt', 2, INVALID),
        ('sumCsv', 'nul.csv', 2, INVALID),
        ('sumColumn', 'over.txt', 1, INVALID),
        # Failure: deeper than 64 directories
        ('fileBytes', 'deep', None, FAILURE),
        ('countFiles', 'deep', '', FAILURE),
        # Files.jsonCount and Files.jsonSum
        ('jsonCount', 'good.json', '.items[]', 3),
        ('jsonCount', 'good.json', '.empty[]', 0),
        ('jsonCount', 'good.json', '.items[1].name', 1),
        ('jsonCount', 'deep_ok.json', '.', 1),
        ('jsonSum', 'good.json', '.items[].v', 35),
        ('jsonSum', 'empty_arr.json', '.[]', 0),
        ('jsonSum', 'u64max.json', '.[0]', 18446744073709551615),
        ('jsonCount', 'nope.json', '.', MISSING),
        ('jsonCount', 'filelink.txt', '.', DENIED),
        ('jsonCount', '.secret/a.txt', '.', DENIED),
        ('jsonCount', 'good.json', '', INVALID),
        ('jsonCount', 'good.json', 'items', INVALID),
        ('jsonCount', 'good.json', '.items[9999999999]', INVALID),
        ('jsonCount', 'good.json', '.missing', INVALID),
        ('jsonCount', 'good.json', '.items.name', INVALID),
        ('jsonCount', 'good.json', '.items[9]', INVALID),
        ('jsonCount', 'bad.json', '.', INVALID),
        ('jsonCount', 'nul.json', '.', INVALID),
        ('jsonCount', 'surr.json', '.', INVALID),
        ('jsonCount', 'huge.json', '.a', INVALID),
        ('jsonCount', 'deep_bad.json', '.', INVALID),
        ('jsonSum', 'neg.json', '.a', INVALID),
        ('jsonSum', 'flt.json', '.a', INVALID),
        ('jsonSum', 'str_num.json', '.a', INVALID),
        ('jsonSum', 'u64over_elem.json', '.[0]', INVALID),
        ('jsonSum', 'u64over_sum.json', '.[]', INVALID),
        # The program keeps running after every failure above.
        ('countLines', 'small.txt', 'ring', 3),
    ]
    exe = build(work, 'files', program(cases))
    got = subprocess.run([str(exe)], cwd=top, capture_output=True, text=True)
    if got.returncode != 0 or got.stderr:
        raise AssertionError(f'exit {got.returncode}, stderr {got.stderr!r}')
    lines = got.stdout.splitlines()
    want = [f'c{i}() = {spec[-1]}' for i, spec in enumerate(cases)]
    for i, (g, w) in enumerate(zip(lines, want)):
        if g != w:
            raise AssertionError(f'case {i} {cases[i][:3]}: got {g!r}, want {w!r}')
    if len(lines) != len(want):
        raise AssertionError(f'{len(lines)} results, expected {len(want)}')
    # The working directory itself, from inside the tree.
    here = [('countFiles', '.', 'sample.', sum('sample.' in n for n, _ in walk(t / 'tree'))),
            ('fileBytes', '.', None, sum(s for _, s in walk(t / 'tree')))]
    exe = build(work, 'here', program(here))
    got = subprocess.run([str(exe)], cwd=top / 'tree', capture_output=True, text=True).stdout.splitlines()
    if got != [f'c{i}() = {spec[-1]}' for i, spec in enumerate(here)]:
        raise AssertionError(f'working directory: {got}')
    return len(cases) + len(here)


def check_first_fault(work, top):
    """With several faults the threads must report the one a single thread meets
    first, however they are scheduled. A limit of 32 descriptors gives one thread."""
    dirs = ['.'] + [f'mixed/m{m}' for m in range(MIXED)]
    cases = [(op, d, arg) for d in dirs for op, arg in (('countFiles', 'cols'), ('fileBytes', None))]
    src = ''.join(case(f'c{i}', *spec) for i, spec in enumerate(cases))
    exe = build(work, 'faults', src + ''.join(f'#eval c{i}()\n' for i in range(len(cases))))
    one = subprocess.run(['/bin/sh', '-c', 'ulimit -n 32 && exec "$0"', str(exe)], cwd=top, capture_output=True, text=True)
    want = one.stdout.splitlines()
    kinds = {line.split(' = ')[1] for line in want}
    if one.returncode != 0 or len(want) != len(cases) or kinds - {str(DENIED), str(FAILURE)}:
        raise AssertionError(f'one thread: exit {one.returncode}, {want}, {one.stderr!r}')

    def run(_):
        return subprocess.run([str(exe)], cwd=top, capture_output=True, text=True).stdout.splitlines()

    with ThreadPoolExecutor(8) as pool:
        for got in pool.map(run, range(64)):
            for i, w in enumerate(want):
                if got[i:i + 1] != [w]:
                    raise AssertionError(f'{cases[i]}: {got[i:i + 1]} from several threads, {w!r} from one')
    return len(cases)


def check_leaks(work, top):
    """Repeated failures under a 32-descriptor limit, then a success. Each
    failure kind repeats 50 times, so one leaked descriptor per call fails."""
    failing = [('countLines', 'tree', 'a', DENIED),
               ('countLines', 'tree/d0/inner/nope.txt', 'a', MISSING),
               ('fileBytes', 'seq', None, DENIED),
               ('fileBytes', 'lanes', None, DENIED),
               ('countFiles', 'lanes', 'f', DENIED),
               ('sumColumn', 'bad.txt', 2, INVALID),
               ('jsonCount', 'deep_bad.json', '.', INVALID),
               ('jsonCount', 'good.json', '.missing', INVALID),
               ('jsonSum', 'bad.json', '.', INVALID)]
    cases = [failing[i % len(failing)] for i in range(300)] + [('countLines', 'small.txt', 'ring', 3)]
    exe = build(work, 'leaks', program(cases))
    got = subprocess.run(['/bin/sh', '-c', 'ulimit -n 32 && exec "$0"', str(exe)], cwd=top,
                         capture_output=True, text=True)
    want = [f'c{i}() = {spec[-1]}' for i, spec in enumerate(cases)]
    if got.returncode != 0 or got.stdout.splitlines() != want:
        bad = next((i for i, (g, w) in enumerate(zip(got.stdout.splitlines(), want)) if g != w), None)
        raise AssertionError(f'descriptor leak or failure at case {bad}: {got.stdout.splitlines()[bad:bad + 2]} '
                             f'{got.stderr!r}')


def check_parallel_files(work, top):
    """Run Files.* concurrently from 8 parFor threads with atomicAdd,
    covering successes and concurrent Missing/Denied/Invalid error unwinding."""
    src = '''def safeCountLines(p: View, w: View, onMissing: u64, onDenied: u64) : u64 uses [Files.Read] :=
  try Files.countLines(p, w)
  catch Files.Missing then onMissing
  catch Files.Denied then onDenied
  catch Files.Invalid then 0
  catch Files.Failure then 0

def safeJsonCount(p: View, flt: View, onInvalid: u64) : u64 uses [Files.Read] :=
  try Files.jsonCount(p, flt)
  catch Files.Missing then 0
  catch Files.Denied then 0
  catch Files.Invalid then onInvalid
  catch Files.Failure then 0

def scanWorker(i: u64, totals: Atomics) : u64 uses [Atomic, Files.Read]
  requires len(totals) = 5
:= let lane := i % 4;
   if lane = 0 then (
     let p := bytes("small.txt");
     let w := bytes("ring");
     let v := safeCountLines(borrow(p), borrow(w), 0, 0);
     atomicAdd(totals, 0, v)
   ) else if lane = 1 then (
     let p := bytes("tiny.csv");
     let v := try Files.sumCsv(borrow(p), 2)
       catch Files.Missing then return 0 catch Files.Denied then return 0 catch Files.Invalid then return 0 catch Files.Failure then return 0;
     let j := bytes("good.json");
     let flt := bytes(".items[].v");
     let js := try Files.jsonSum(borrow(j), borrow(flt))
       catch Files.Missing then return 0 catch Files.Denied then return 0 catch Files.Invalid then return 0 catch Files.Failure then return 0;
     let s0 := atomicAdd(totals, 1, v);
     atomicAdd(totals, 4, js)
   ) else if lane = 2 then (
     let p := bytes("lanes/ok1");
     let v := try Files.fileBytes(borrow(p))
       catch Files.Missing then return 0 catch Files.Denied then return 0 catch Files.Failure then return 0;
     atomicAdd(totals, 2, v)
   ) else (
     let p1 := bytes("lanes/ok1");
     let w1 := bytes("f.");
     let a := try Files.countFiles(borrow(p1), borrow(w1))
       catch Files.Missing then return 0 catch Files.Denied then return 0 catch Files.Invalid then return 0 catch Files.Failure then return 0;
     let p2 := bytes("nope.txt");
     let w2 := bytes("a");
     let b := safeCountLines(borrow(p2), borrow(w2), 100, 0);
     let p3 := bytes("locked.txt");
     let c := safeCountLines(borrow(p3), borrow(w2), 0, 200);
     let pj := bytes("deep_bad.json");
     let fj := bytes(".");
     let d := safeJsonCount(borrow(pj), borrow(fj), 7);
     let s0 := atomicAdd(totals, 3, a);
     let s1 := atomicAdd(totals, 3, b);
     let s2 := atomicAdd(totals, 3, c);
     atomicAdd(totals, 4, d)
   )

def runConcurrent(n: u64, slot: u64) : u64 uses [Atomic, Files.Read] :=
  let totals := parFor(buffer(5), n, scanWorker);
  if slot < len(totals) then get(totals, slot) else 0

def okBytes() : u64 uses [Files.Read] :=
  let p := bytes("lanes/ok1");
  try Files.fileBytes(borrow(p)) catch Files.Missing then 0 catch Files.Denied then 0 catch Files.Failure then 0

-- A partial loop may own buffers and call Files.* too.
partial def again(n: u64, acc: Buffer) : u64 uses [Files.Read] :=
  if n = 0 || len(acc) != 1 then (let r := if len(acc) = 1 then get(acc, 0) else 0; let d := drop(acc); r) else
  let total := Bit.add(get(acc, 0), okBytes());
  again(n - 1, set(acc, 0, total))

#eval again(100, buffer(1))
#eval runConcurrent(4096, 0)
#eval runConcurrent(4096, 1)
#eval runConcurrent(4096, 2)
#eval runConcurrent(4096, 3)
#eval runConcurrent(4096, 4)
'''
    exe = build(work, 'par_files', src)
    got = subprocess.run(['/bin/sh', '-c', 'ulimit -n 32 && exec "$0"', str(exe)], cwd=top,
                         capture_output=True, text=True)
    want = [
        'again(100, buffer(1)) = 1000',
        'runConcurrent(4096, 0) = 3072',
        'runConcurrent(4096, 1) = 12288',
        'runConcurrent(4096, 2) = 10240',
        'runConcurrent(4096, 3) = 308224',
        f'runConcurrent(4096, 4) = {1024 * 35 + 1024 * 7}',
    ]
    if got.returncode != 0 or got.stderr or got.stdout.splitlines() != want:
        raise AssertionError(f'concurrent Files.* failed: rc={got.returncode}, out={got.stdout!r}, err={got.stderr!r}')


def main():
    if not ((platform.system() == 'Darwin' and platform.machine() == 'arm64')
            or (platform.system() == 'Linux' and platform.machine() in ('x86_64', 'amd64', 'aarch64', 'arm64'))):
        print('SKIP: Files.* requires macOS arm64 or Linux (x64/arm64)')
        return 0
    if os.geteuid() == 0:
        print('SKIP: permission cases need a non-root user')
        return 0
    check_rejections()
    with tempfile.TemporaryDirectory(prefix='fire-files-') as td:
        work = Path(td)
        top = write_fixtures(work / 'top')
        try:
            n = check_runtime(work, top)
            check_first_fault(work, top)
            check_leaks(work, top)
            check_parallel_files(work, top)
        finally:
            for locked in ('locked.txt', 'lanes/shut', 'seq/shut'):
                os.chmod(top / locked, 0o700)
            for shut in top.glob('mixed/*/shut*'):
                shut.chmod(0o700)
    print(f'PASS: Files.* rejections, {n} answers and errors (including worker lanes and parFor concurrency), no descriptor leaks')
    return 0


if __name__ == '__main__':
    sys.exit(main())
