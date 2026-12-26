#!/usr/bin/env python3
"""Check that proving on several cores never changes a result.

With FIRE_JOBS=N the compiler starts N workers that answer proof queries early
(bootstrap/workers.fire). The main process still builds every query itself and
takes an answer only for the same text. So the exit status, messages and object
must be the same for every N. This check compares them on

  tools     the bundled command-line tools, which are large and valid;
  random    programs of many functions, some false, at random places.

It also breaks the workers on purpose. A broken worker must cost time only. Then
it removes the guard that caught it, to show that this check would see the damage.
Run it after bootstrap/build.sh. For a longer search use --count 500 --seed N.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import random
import re
import signal
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ['fdu', 'ffd', 'fgrep', 'fjq', 'fawk']

MAX = 2**64 - 1
EDGES = [0, 1, 2, 3, 5, 7, 8, 16, 31, 32, 63, 64, 100, 255, 256, 65535, 2**31, 2**32 - 1, 2**32, 2**33 + 5,
         2**62, 2**63 - 1, 2**63, 2**63 + 1, 2**64 - 256, 2**64 - 3, 2**64 - 2, MAX]


def law(claim, params='a: u64, b: u64'):
    return f'theorem claim({params}): {claim} := by decide\n'


def expression(r, names, depth):
    if depth <= 0 or r.random() < .15:
        return r.choice(names) if r.random() < .65 else str(r.choice(EDGES))
    kind, sub = r.random(), lambda: expression(r, names, depth - 1)
    if kind < .30:
        return f'({sub()} {r.choice("+-*+-")} {sub()})'
    if kind < .42:
        return f'({sub()} {r.choice("/%")} {r.choice([str(r.choice(EDGES[1:])), sub()])})'
    if kind < .62:
        return f'(if {condition(r, names, depth - 1)} then {sub()} else {sub()})'
    if kind < .80:
        return f'Bit.{r.choice(["add", "sub", "mul", "and", "or", "xor"])}({sub()}, {sub()})'
    if kind < .88:
        return f'Bit.{r.choice(["shl", "shr"])}({sub()}, {r.choice([0, 1, 3, 8, 31, 32, 63])})'
    name = f'q{r.randrange(10**6)}'
    return f'(let {name} := {sub()}; {expression(r, names + [name], depth - 1)})'


def condition(r, names, depth):
    if depth <= 0 or r.random() < .75:
        return f'{expression(r, names, depth - 1)} {r.choice(["<", "<=", ">", ">=", "=", "!="])} {expression(r, names, depth - 1)}'
    return f'({condition(r, names, depth - 1)} {r.choice(["&&", "||"])} {condition(r, names, depth - 1)})'


def random_program(r):
    names = ['a', 'b']
    text = ''.join(f'  requires {condition(r, names, 1)}\n' for _ in range(r.randrange(3)))
    if r.random() < .7:
        text += f'  requires a <= {r.choice(EDGES)} && b <= {r.choice(EDGES)}\n'
    if r.random() < .5:
        text += f'  ensures {condition(r, names + ["result"], 1)}\n'
    text = f'def f(a: u64, b: u64) : u64\n{text}:= {expression(r, names, r.randrange(1, 4))}\n'
    if r.random() < .4:
        text += law(f'{condition(r, names, 1)} -> {condition(r, names, 1)}')
    if r.random() < .3:
        text += f'def g(a: u64) : u64 := if {condition(r, ["a"], 1)} then f(a, {r.choice(EDGES)}) else {expression(r, ["a"], 1)}\n'
    return text


def compile_fire(compiler, source, *mode):
    r = subprocess.run([str(compiler), *mode], input=source.encode(), capture_output=True, timeout=120)
    return r.returncode, r.stdout, r.stderr.decode('utf-8', 'replace').strip()


def build(job):
    """Compile the bootstrap source with one replacement and link it."""
    compiler, source, work, name, old, new = job
    if source.count(old) != 1:
        raise SystemExit(f'{name}: expected one {old!r} in bootstrap, found {source.count(old)}')
    code, obj, error = compile_fire(compiler, source.replace(old, new), '--system')
    if code:
        raise SystemExit(f'{name}: {error}')
    path = work / re.sub(r'\W+', '-', name)
    path.with_suffix('.o').write_bytes(obj)
    subprocess.run(['sh', str(ROOT / 'bootstrap/link.sh'), 'compiler', str(path.with_suffix('.o')), str(path)], check=True)
    return path


FALSE = 'def f(a: u64) : u64\n  ensures result < 100\n:= a / 2\n'
HIDDEN = 'def p(a: u64) : bool := a >= 5\ntheorem claim(a: u64): p(a) := by decide\n'
TRUE = 'def f(a: u64, b: u64) : u64\n  requires a <= 1000 && b <= 1000\n  ensures result <= 1001000\n:= a * b + a\n'
# With this the main process cannot ask the solver, only take answers.
NO_SOLVER = ('let d:=if r!=0 then r-1 else ', 'let d:=if r!=0 then r-1 else if ce(304)=3 then 0 else ')
# (what a broken worker does, [replacements], [guard to remove], program, exit status of the right verdict)
FAULTS = [
    ('dies with its answers', [('def wDone():=', 'def wDone():=if ce(306)>40 then sys__exit(1)else ')], None, TRUE, 0),
    ('has no room for its answers', [('+n+514>16777216', '+n+514>8389000')], None, TRUE, 0),
    ('asks an easier question', [('let b:=bE();let c:=aD(e);bD(b,e,a)', 'let b:=bE();let c:=if ce(304)=1 then a2("true")else aD(e);bD(b,e,a)')],
     ('p=0||qK(p+1,s)!=0', 'p=0||byte(p,0)=0'), FALSE, 1),
    ('has another definition', [('smN(aA(t));a2(" 64)")', 'smN(if ce(304)%3!=0&&aA(t)=5 then 0 else aA(t));a2(" 64)")')],
     ('sys_memcmp(ce(150)+v,r+v,b-v)!=0', 'b<v'), HIDDEN, 1),
    ('cannot decide anything', [('let d:=solve(ce(150)+ce(161));', 'let d:=if ce(304)=1 then 0 else solve(ce(150)+ce(161));')], ('if q=1&&m=154 then 0 else q', 'q'), TRUE, 0),
]


def run(compiler, text, jobs, *mode):
    r = subprocess.run([str(compiler), *mode], input=text.encode(), capture_output=True, timeout=300, env={**os.environ, 'FIRE_JOBS': str(jobs)})
    return r.returncode, r.stdout, r.stderr


def renamed(text, i):
    """Several random programs fit in one file if their top-level names differ."""
    return re.sub(r'\b(f|g|claim)(?=\()', rf'\g<1>_{i}', text)


def many(r, good, bad):
    """Up to 40 functions. Most files hold a false one or two, at any place."""
    parts = r.choices(good, k=r.randrange(4, 25))
    for _ in range(r.choice([0, 0, 1, 1, 2])):
        parts.insert(r.randrange(len(parts) + 1), r.choice(bad))
    return ''.join(renamed(p, i) for i, p in enumerate(parts))


def same(compiler, text, name, jobs, failed):
    """Compare every mode and count of workers with one process."""
    for mode in ([], ['--check'], ['--editor']):
        want = run(compiler, text, 1, *mode)
        for n in jobs:
            got = run(compiler, text, n, *mode)
            if got != want:
                failed.append(f'{name} {mode} with {n} workers: {got[0]} {got[2][:200]!r}, alone: {want[0]} {want[2][:200]!r}')
    return want[0]


def survivors(compiler, text):
    """Kill the main process in the middle. Its workers must notice and stop."""
    p = subprocess.Popen([str(compiler), '--check'], stdin=subprocess.PIPE, stderr=subprocess.DEVNULL, env={**os.environ, 'FIRE_JOBS': '4'})
    p.stdin.write(text.encode())
    p.stdin.close()

    def alive():
        return sum(str(compiler) in line for line in subprocess.run(['ps', '-Aww', '-o', 'command='], capture_output=True, text=True).stdout.splitlines())
    started = 0
    for _ in range(400):
        started = max(started, alive())
        if started == 5 or p.poll() is not None:
            break
        time.sleep(.01)
    p.send_signal(signal.SIGKILL)
    p.wait()
    for _ in range(100):
        if not alive():
            return started, 0
        time.sleep(.1)
    return started, alive()


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--compiler', type=Path, default=ROOT / '.fire-build/firec')
    parser.add_argument('--count', type=int, default=60, help='random files of many functions')
    parser.add_argument('--seed', type=int, default=1)
    parser.add_argument('--jobs', type=int, default=min(4, os.cpu_count() or 1), help='files to check at the same time')
    opts = parser.parse_args()
    if os.name == 'nt':
        print('SKIP: Windows proves in one process')
        return
    source = ''.join(line for f in sorted((ROOT / 'bootstrap').glob('*.fire'))
                     for line in f.read_text().splitlines(True) if not re.match(r'[ \t]*--', line))
    tools = {t: (ROOT / f'examples/tools/pure/{t}.fire').read_text() for t in TOOLS}
    failed = []
    with tempfile.TemporaryDirectory(prefix='fire-workers-') as tmp, ThreadPoolExecutor(opts.jobs) as pool:
        tmp = Path(tmp)
        for t in TOOLS:
            if same(opts.compiler, tools[t], t, (4,), failed):
                failed.append(f'{t} is not accepted')
        print(f'{len(TOOLS)} tools: same objects and messages', flush=True)

        copy = tmp / 'firec-to-kill'
        copy.write_bytes(opts.compiler.read_bytes())
        copy.chmod(0o755)
        started, left = survivors(copy, tools['fawk'])
        print(f'{started} processes started, {left} left after the main process was killed', flush=True)
        if started != 5 or left:
            failed.append(f'{started} processes started and {left} outlived the main process')
        for n in ('0', '', 'x', '-1', '99999'):
            if run(opts.compiler, TRUE, n)[:2] != run(opts.compiler, TRUE, 1)[:2]:
                failed.append(f'FIRE_JOBS={n!r} changes the result')

        r = random.Random(f'workers{opts.seed}')
        texts = [random_program(r) for _ in range(300)]
        verdicts = list(pool.map(lambda t: run(opts.compiler, t, 1, '--check')[0], texts))
        good, bad = [t for t, v in zip(texts, verdicts) if v == 0], [t for t, v in zip(texts, verdicts) if v]
        files = [many(r, good, bad) for _ in range(opts.count)]
        codes = list(pool.map(lambda job: same(opts.compiler, job[1], f'random-{opts.seed}-{job[0]}:\n{job[1]}\n', (2, 5), failed), enumerate(files)))
        print(f'{len(files)} random files: {codes.count(0)} accepted and {len(codes) - codes.count(0)} rejected, same as with one process', flush=True)
        if min(codes.count(0), len(codes) - codes.count(0)) < len(codes) // 10:
            failed.append('too few useful random files')

        taker = build((opts.compiler, source, tmp, 'no solver', *NO_SOLVER))
        # test_worker_claims checks the wire format. Exercise the final
        # group through real pipes with the parent solver disabled too.
        full = 'def main() : u64 := 0\n' + ''.join(renamed(TRUE, i) for i in range(256))
        serial = run(opts.compiler, full, 1)
        if serial[0] or not serial[1] or run(taker, full, 16) != serial:
            failed.append('16 workers failed to match a serial build through group 256')
        answered = 0
        for t in TOOLS:
            got = run(taker, tools[t], 3)
            want = run(opts.compiler, tools[t], 1)
            if got != want:
                failed.append(f'worker-only proof mismatch for {t}, objects equal={got[1] == want[1]}, '
                              f'workers exited {got[0]} with {got[2][:500]!r}, '
                              f'serial exited {want[0]} with {want[2][:500]!r}')
            else:
                answered += 1
        print(f'workers answered all queries for {answered}/{len(TOOLS)} tools', flush=True)

        def planted(job):
            i, (name, worker, guard, text, right) = job
            broken = source
            for old, new in worker[1:]:
                broken = broken.replace(old, new)
            tolerant = build((opts.compiler, broken, tmp, f'worker {i}', *worker[0]))
            problems = [f'a worker that {name} changes {t}' for t, body in [('a program', text), ('fdu', tools['fdu'])]
                        if run(tolerant, body, 3) != run(opts.compiler, body, 1)]
            if guard:
                exposed = build((opts.compiler, broken.replace(*worker[0]), tmp, f'unguarded {i}', *guard))
                if (run(exposed, text, 3, '--check')[0] != 0) == (right != 0):
                    problems.append(f'this check cannot see a worker that {name}')
            return problems
        for problems in pool.map(planted, enumerate(FAULTS)):
            failed += problems
        print(f'{len(FAULTS)} broken workers change nothing; {sum(bool(f[2]) for f in FAULTS)} would without their guard', flush=True)
    for f in failed[:4]:
        print('FAIL:', f)
    if failed:
        raise SystemExit(f'FAIL: {len(failed)} problems')
    print('PASS: proofs on several cores give the results of one')


if __name__ == '__main__':
    main()
