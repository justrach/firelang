#!/usr/bin/env python3
"""Check comparisons of big numbers (nat) in compiled programs.

Each comparison is compiled as the condition of an `if` and as a value, for the
host and, on macOS, also for x64 under Rosetta. A small stand-in replaces the GMP
library, so the check needs only a C compiler. Run it after bootstrap/build.sh.
"""
import argparse
import operator
import os
from pathlib import Path
import platform
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
OPS = {'<': operator.lt, '<=': operator.le, '>': operator.gt, '>=': operator.ge, '=': operator.eq, '!=': operator.ne}
VALUES = [0, 1, 2, 7, 4096, 10**15]
GMP = r'''
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
typedef struct { int alloc, size; long long v; } Z; /* as large as mpz_t */
void __gmpz_init(Z *z) { z->v = 0; }
void __gmpz_clear(Z *z) { (void)z; }
void __gmpz_set(Z *a, const Z *b) { a->v = b->v; }
void __gmpz_set_ui(Z *a, unsigned long b) { a->v = (long long)b; }
int __gmpz_set_str(Z *a, const char *s, int base) { a->v = strtoll(s, 0, base); return 0; }
int __gmpz_cmp(const Z *a, const Z *b) { return (a->v > b->v) - (a->v < b->v); }
int __gmpz_cmp_ui(const Z *a, unsigned long b) { return (a->v > (long long)b) - (a->v < (long long)b); }
void __gmpz_add(Z *r, const Z *a, const Z *b) { r->v = a->v + b->v; }
void __gmpz_sub(Z *r, const Z *a, const Z *b) { r->v = a->v - b->v; }
void __gmpz_add_ui(Z *r, const Z *a, unsigned long b) { r->v = a->v + (long long)b; }
void __gmpz_sub_ui(Z *r, const Z *a, unsigned long b) { r->v = a->v - (long long)b; }
void __gmpz_mul_ui(Z *r, const Z *a, unsigned long b) { r->v = a->v * (long long)b; }
void __gmpz_mul(Z *r, const Z *a, const Z *b) { r->v = a->v * b->v; }
void __gmpz_fdiv_q(Z *r, const Z *a, const Z *b) { r->v = b->v ? a->v / b->v : 0; }
void __gmpz_mod(Z *r, const Z *a, const Z *b) { r->v = b->v ? a->v % b->v : 0; }
int __gmp_printf(const char *f, ...) {
    va_list l; va_start(l, f); const char *n = va_arg(l, const char *); const Z *z = va_arg(l, const Z *); va_end(l);
    return printf("%s = %lld", n, z->v);
}
'''


def program():
    """Return a source and the number that each evaluation must print."""
    lines, evals, want = [], [], []
    for i, (op, holds) in enumerate(OPS.items()):
        lines += [f'def cond{i}(a: nat, b: nat) : u64 := if a {op} b then 7 else 9', f'def lit{i}(a: nat) : u64 := if a {op} 7 then 7 else 9',
                  f'def both{i}(a: nat, b: nat) : nat := if a {op} b && b != 1 then a else b + 1',
                  f'def value{i}(a: nat, b: nat) : bool := a {op} b']
        for a in VALUES:
            evals.append(f'lit{i}({a})')
            want.append(7 if holds(a, 7) else 9)
            for b in VALUES:
                evals += [f'cond{i}({a}, {b})', f'both{i}({a}, {b})', f'value{i}({a}, {b})']
                want += [7 if holds(a, b) else 9, a if holds(a, b) and b != 1 else b + 1, 'true' if holds(a, b) else 'false']
    lines.append('partial def factorial(n: nat) : nat := if n = 0 then 1 else n * factorial(n - 1)')
    evals += ['factorial(5)', 'factorial(15)']
    want += [120, 1307674368000]
    return lines, evals, [str(w) for w in want]


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--compiler', type=Path, default=ROOT / '.fire-build/firec')
    opts = parser.parse_args()
    if os.name == 'nt':
        print('SKIP: needs a POSIX C compiler')
        return
    cc = os.environ.get('CC', 'cc')
    targets = [([], [])]
    with tempfile.TemporaryDirectory(prefix='fire-nat-') as tmp:
        tmp = Path(tmp)
        (tmp / 'gmp.c').write_text(GMP)
        if platform.system() == 'Darwin' and platform.machine() == 'arm64':
            (tmp / 'one.c').write_text('int main(void) { return 0; }\n')
            built = subprocess.run([cc, '-arch', 'x86_64', str(tmp / 'one.c'), '-o', str(tmp / 'one')], capture_output=True).returncode == 0
            if built and subprocess.run([str(tmp / 'one')], capture_output=True).returncode == 0:
                targets.append((['--macos-x64'], ['-arch', 'x86_64']))
        lines, evals, want = program()
        failed = 0
        for flags, arch in targets:
            name, wrong = ' '.join(flags) or f'{platform.system()} {platform.machine()}', 0
            # A frame holds few evaluations, so use several programs.
            for start in range(0, len(evals), 40):
                source = '\n'.join(lines + [f'#eval {e}' for e in evals[start:start + 40]]) + '\n'
                r = subprocess.run([str(opts.compiler), *flags], input=source.encode(), capture_output=True)
                if r.returncode:
                    raise SystemExit(f'FAIL: {name}: {r.stderr.decode()}')
                (tmp / 'p.o').write_bytes(r.stdout)
                subprocess.run([cc, *arch, '-w', str(tmp / 'p.o'), str(tmp / 'gmp.c'), '-o', str(tmp / 'p')], check=True)
                try:
                    r = subprocess.run([str(tmp / 'p')], capture_output=True, text=True, timeout=20)
                    code, got = r.returncode, [line.rpartition(' = ')[2] for line in r.stdout.splitlines()]
                except subprocess.TimeoutExpired:
                    code, got = 'timeout', []
                for i, w in enumerate(want[start:start + 40]):
                    g = got[i] if i < len(got) else f'nothing (exit {code})'
                    if g != w:
                        wrong += 1
                        if wrong <= 3:
                            print(f'{name}: {evals[start + i]} = {g}, want {w}')
            print(f'{name}: {len(evals)} results, {wrong} wrong', flush=True)
            failed += wrong
    if failed:
        raise SystemExit(f'FAIL: {failed} wrong results')
    print('PASS: nat comparisons are right')


if __name__ == '__main__':
    main()
