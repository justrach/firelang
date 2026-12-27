#!/usr/bin/env python3
"""Check what docs/language.md says about the rounding of Floats: a product inside a sum or a difference is rounded by
itself on every target, whether a `let` names it or not. The prover takes both forms for the same number."""
from fractions import Fraction
from pathlib import Path
import platform
import random
import shutil
import struct
import subprocess
import sys
import tempfile

from dropin.pipe_run import run_with_input

ROOT = Path(__file__).resolve().parents[1]
FIREC = ROOT / '.fire-build/firec'

# name, body of main, the exact sum or difference of a product and a third number; loops do it n times to s
CASES = [
    ('add', 'def main(a: u64, b: u64, c: u64, n: u64) : u64 := {}', 'Float.add({}, c)', lambda p, c: p + c, 1),
    ('addRight', 'def main(a: u64, b: u64, c: u64, n: u64) : u64 := {}', 'Float.add(c, {})', lambda p, c: c + p, 1),
    ('sub', 'def main(a: u64, b: u64, c: u64, n: u64) : u64 := {}', 'Float.sub(c, {})', lambda p, c: c - p, 1),
    ('subRight', 'def main(a: u64, b: u64, c: u64, n: u64) : u64 := {}', 'Float.sub({}, c)', lambda p, c: p - c, 1),
    ('addLoop', 'partial def main(a: u64, b: u64, c: u64, n: u64) : u64 := if n = 0 then c else {}', 'Float.add(c, {})', lambda p, c: c + p, 9),
    ('subLoop', 'partial def main(a: u64, b: u64, c: u64, n: u64) : u64 := if n = 0 then c else {}', 'Float.sub(c, {})', lambda p, c: c - p, 9),
]
MAIN = '#include <stdint.h>\n#include <stdio.h>\n%s\nint main(void) { uint64_t a, b, c; while (scanf("%%lx %%lx %%lx", &a, &b, &c) == 3) printf(%s); return 0; }\n'


def bits(x):
    return struct.unpack('<Q', struct.pack('<d', x))[0]


def expected(exact, times, fused, a, b, c):
    for _ in range(times):  # float() of a Fraction rounds to nearest, ties to even
        product = Fraction(a) * Fraction(b)
        c = float(exact(product if fused else Fraction(float(product)), Fraction(c)))
    return bits(c)


def main():
    machine = {'x86_64': 'x64', 'amd64': 'x64', 'aarch64': 'arm64', 'arm64': 'arm64'}[platform.machine().lower()]
    if sys.platform == 'darwin':
        targets = [('macos-arm64', ['cc'], [])] if machine == 'arm64' else []
    else:
        targets = [(f'linux-{machine}', ['gcc'], [])]
        if machine == 'x64' and ' avx2 ' in Path('/proc/cpuinfo').read_text():
            targets.append(('linux-x64-v3', ['gcc'], []))
        if machine == 'x64' and shutil.which('aarch64-linux-gnu-gcc') and shutil.which('qemu-aarch64-static'):
            targets.append(('linux-arm64', ['aarch64-linux-gnu-gcc', '-static'], ['qemu-aarch64-static']))
    rng = random.Random(20261224)
    # c near -a*b, where the rounding of the product is all that is left, and c of any size
    data = [(0.1, 0.1, -0.01)]
    for _ in range(300):
        a, b = rng.uniform(-9, 9), rng.uniform(-9, 9)
        data.append((a, b, rng.choice((-a * b, a * b, rng.uniform(-99, 99), rng.uniform(-1, 1) * 2.0 ** rng.randrange(-60, 60)))))
    text = ''.join('%x %x %x\n' % tuple(map(bits, row)) for row in data)
    checked = 0
    with tempfile.TemporaryDirectory(prefix='fire-float-rounding-') as td:
        work = Path(td)
        for target, cc, prefix in targets:
            names, objects = [], []
            for name, frame, body, _, times in CASES:
                for form in ('inside', 'named'):
                    step = body.format('Float.mul(a, b)' if form == 'inside' else 'p')
                    code = f'main(a, b, {step}, n - 1)' if times > 1 else step
                    source = frame.format(code if form == 'inside' else f'let p := Float.mul(a, b); {code}') + '\n'
                    args = ([] if target == 'macos-arm64' else [f'--{target}']) + ['--lib', name + form]
                    r = subprocess.run([str(FIREC), *args], input=source.encode(), capture_output=True)
                    assert r.returncode == 0, (target, source, r.stderr)
                    objects.append(work / f'{name}{form}.o')
                    objects[-1].write_bytes(r.stdout)
                    names.append((name + form, times))
            driver = work / 'driver.c'
            driver.write_text(MAIN % ('\n'.join(f'uint64_t {n}(uint64_t, uint64_t, uint64_t, uint64_t);' for n, _ in names),
                                      '"' + '%lx ' * len(names) + '\\n", ' + ', '.join(f'(unsigned long){n}(a, b, c, {times})' for n, times in names)))
            exe = work / 'driver'
            subprocess.run([*cc, '-O1', '-w', str(driver), *map(str, objects), '-o', str(exe)], check=True)
            result = run_with_input([*prefix, str(exe)], input=text.encode('ascii'), capture_output=True, check=True)
            out = result.stdout.decode('ascii').splitlines()
            assert len(out) == len(data)
            both = 0
            for row, line in zip(data, out):
                got = [int(x, 16) for x in line.split()]
                want = [expected(exact, times, False, *row)
                        for _, _, _, exact, times in CASES for form in ('inside', 'named')]
                for (name, _), g, w in zip(names, got, want):
                    assert g == w, f'{target} {name}{row}: {g:#x} instead of {w:#x}'
                both += want[0] != expected(CASES[0][3], 1, True, *row)
                checked += len(got)
            assert both > 50, 'the numbers do not tell one rounding from two'
    print(f'PASS: rounding of a product in a sum and in a difference, {checked} results on {", ".join(t[0] for t in targets) or "no target of this host"}')


if __name__ == '__main__':
    main()
