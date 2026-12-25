#!/usr/bin/env python3
"""Results, output and trust of the four programs in bench/languages. Needs no clone, times nothing.

The expected values come from the short Python versions below, which share nothing with the
Fire programs. bench/languages/run.py compares them with upstream's own answers and times them.
"""
from pathlib import Path
import os
import platform
import random
import re
import subprocess
import sys
import tempfile

from check_audit_policy import ALLOWED_NEEDED, fire_symbols, parse_needed

ROOT = Path(__file__).resolve().parents[1]
SHIMS = ('fire_os_', 'fire_heap_', 'fire_f64_')
CLOCK = 'fire_os_clock_ns'


def fibonacci(n):
    a, b = 0, 1
    for _ in range(n):
        a, b = b, a + b
    return a


def distance(s, t):
    """The full matrix, with the longer word across: the Fire program does neither."""
    table = [[i + j if i == 0 or j == 0 else 0 for j in range(len(t) + 1)] for i in range(len(s) + 1)]
    for i in range(1, len(s) + 1):
        for j in range(1, len(t) + 1):
            table[i][j] = min(table[i - 1][j] + 1, table[i][j - 1] + 1, table[i - 1][j - 1] + (s[i - 1] != t[j - 1]))
    return table[-1][-1]


def firec(*args):
    r = subprocess.run([str(ROOT / 'firec'), *args], cwd=ROOT, capture_output=True, text=True)
    if r.returncode:
        raise AssertionError(f'firec {" ".join(args)}\n{r.stderr or r.stdout}')
    return r.stdout


def row(exe, run_ms, warmup_ms, value, before=None):
    """Runs a program and returns its result. The five numbers before it have to agree."""
    r = subprocess.run([str(exe), str(run_ms), str(warmup_ms), str(value)], capture_output=True, text=True, timeout=120,
                       preexec_fn=before)
    assert r.returncode == 0 and r.stderr == '', (exe.name, value, r.returncode, r.stderr)
    m = re.fullmatch(r'(\d+\.\d{6}),(\d+\.\d{6}),(\d+\.\d{6}),(\d+\.\d{6}),([1-9]\d*),(\d+)\n', r.stdout)
    assert m, (exe.name, value, r.stdout)
    mean, deviation, low, high = map(float, m.groups()[:4])
    times = int(m.group(5))
    assert low <= mean <= high and deviation <= high - low, r.stdout
    assert (mean + 1e-6) * times >= run_ms > mean * times - high, ('it stops after the call that reaches run_ms', r.stdout)
    return int(m.group(6))


def main():
    if os.name == 'nt':
        print('SKIP: these tests use POSIX resource limits and binary tools')
        return 0
    rng = random.Random(20250123)
    with tempfile.TemporaryDirectory(prefix='fire-languages-') as tmp:
        tmp = Path(tmp)
        exe = {}
        for name in ('fibonacci', 'loops', 'levenshtein', 'hello-world'):
            source = f'bench/languages/{name}.fire'
            text = firec('--axioms', source)
            used = set(re.findall(r'^  (\S+) \[', text, re.M))
            outside = {s for s in used if not s.startswith(SHIMS)}
            assert 'mode: checked\nproof: verified' in text and 'non_standard_symbols: none' in text, text
            assert not outside, (name, outside)
            assert (CLOCK in used) == (name != 'hello-world'), (name, used)
            exe[name] = tmp / name
            firec('build', source, '-o', str(exe[name]))
            libs, problem = parse_needed(exe[name])
            strange = [x for x in libs or [] if x not in ALLOWED_NEEDED and Path(x).name not in ALLOWED_NEEDED and not x.startswith('ld-linux')]
            assert libs is not None and not strange, (name, strange, problem)
            linked = [s for s in fire_symbols(exe[name])[0] if 'fire_tools_' in s]
            assert not linked, (name, linked)

        for n in (0, 1, 2, 3, 10, 21, 25):
            assert row(exe['fibonacci'], 1, 0, n) == fibonacci(n), n
        assert row(exe['fibonacci'], 20, 10, 22) == fibonacci(22)

        for u in (1, 2, 40, 9999, 10000, 123457, 4294967295):
            least = sum(j % u for j in range(10000))
            got = {row(exe['loops'], 1, 0, u) - least for _ in range(4)}
            assert all(0 <= r < 10000 for r in got), (u, got)
            assert len(got) > 1, 'the random number is always the same'

        files = [
            b'kitten\nsitting', b'kitten\nsitting\n', b'same\nsame\nsame\n', b'\nabc\nabcd', b'one', b'a\nb\nc\n',
            b'\n'.join(bytes(rng.choices(b'abcd', k=rng.randrange(1, 60))) for _ in range(14)),
            b'\n'.join(bytes(rng.choices(range(128, 256), k=rng.choice((1, 7, 300)))) for _ in range(6)),
        ]
        for i, data in enumerate(files):
            words = data.split(b'\n')
            if words[-1] == b'':
                words.pop()
            want = sum(distance(a, b) for k, a in enumerate(words) for b in words[k + 1:])
            path = tmp / f'words{i}'
            path.write_bytes(data)
            assert row(exe['levenshtein'], 1, 0, path) == want, (i, want)
        assert row(exe['levenshtein'], 15, 5, tmp / 'words6') > 0

        # Many calls of a short function: the loop around it must not take more stack for each.
        import resource  # not on Windows
        def small_stack():
            resource.setrlimit(resource.RLIMIT_STACK, (1 << 18, resource.getrlimit(resource.RLIMIT_STACK)[1]))
        assert row(exe['levenshtein'], 60, 10, tmp / 'words0', small_stack) == 3
        assert row(exe['fibonacci'], 60, 10, 1, small_stack) == 1

        r = subprocess.run([str(exe['hello-world'])], capture_output=True)
        assert (r.returncode, r.stdout, r.stderr) == (0, b'Hello, World!\n', b''), r
        if Path('/dev/full').exists():
            with open('/dev/full', 'w') as full:
                assert subprocess.run([str(exe['hello-world'])], stdout=full).returncode == 1
        for name, bad in (('fibonacci', ['1', '0']), ('fibonacci', ['1', '0', '91']), ('fibonacci', ['0', '0', '5']),
                          ('fibonacci', ['1', 'x', '5']), ('loops', ['1', '0', '0']), ('loops', ['1', '0', '-1']),
                          ('levenshtein', ['1', '0'])):
            r = subprocess.run([str(exe[name]), *bad], capture_output=True, text=True)
            assert r.returncode == 2 and r.stdout.startswith('usage: '), (name, bad, r)
        assert subprocess.run([str(exe['levenshtein']), '1', '0', str(tmp / 'none')]).returncode == 1
    print(f'languages: 4 programs right on {platform.system()} {platform.machine()} with imports limited to os.c, heap.c and float.c')
    return 0


if __name__ == '__main__':
    sys.exit(main())
