#!/usr/bin/env python3
"""Checks when the program runs, compared with a small interpreter.

Takes the programs of fuzz_bounds.py, most of them with changed tokens, so that many leave the bounds, overflow or divide
by 0 for some inputs. `--checked` builds them. For each input the program has to give the result of the interpreter, or
stop with status 101 and a message exactly if the interpreter meets such an operation.

  python3 bench/fuzz_checks.py --seed 1 --count 300 [--arm64] [--first]
"""
import argparse
import random
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import fuzz_bounds as fb

fb.WRAP = ''
ROOT = Path(__file__).resolve().parent.parent
MAIN = '''
def main(): u64 uses [Io, Cli] := {
  if Cli.argc() < 4 { return 9; }
  let p := number(Cli.arg(2), 0);
  let q := number(Cli.arg(3), 0);
  print(f"{f(Cli.arg(1), p, q)}\\n")
}
'''


# Lists of numbers and the other functions of the library that need a place inside.
LISTS = [x for x in '''
def f(s: Bytes, p: u64, q: u64): u64 := { let a := byteBuf(0); for x in bytes(s) { push64(a, x); } let t := 0; for i in 0..count(a) { t = t *% 31 +% item(a, i); } t +% item(a, p) }
def f(s: Bytes, p: u64, q: u64): u64 := { let a := byteBuf(q % 9 * 8); let b := byteBuf(24); for i in 0..len(s) { setItem(a, i, item(b, i % 3) + s[i]); setItem(b, i % 3, item(a, i) + 1); } last(a) }
def f(s: Bytes, p: u64, q: u64): u64 := { let a := byteBuf(64); let b := byteBuf(64); let t := 0; for i in 0..len(s) { let j := s[i] % 8; byteSet32(a, i * 4, byteGet32(b, j * 4)); byteSet32(b, j * 4, i + 1); t += byteGet32(a, i * 4); } t }
def f(s: Bytes, p: u64, q: u64): u64 := { let a := byteBuf(0); let t := 0; for x in bytes(s) { if x = p && count(a) > 0 { t += last(a); pop(a); } else { push64(a, x); } } t *% 100 +% count(a) }
def f(s: Bytes, p: u64, q: u64): u64 := { let b := byteBuf(5); setAt(b, p, 7); let t := 0; for i in 0..5 { t = t *% 9 +% at(b, i); } t +% atOr(s, q, 3) }
def f(s: Bytes, p: u64, q: u64): u64 := { let a := byteBuf(0); push64(a, p); while count(a) < 6 { push64(a, item(a, count(a) - 1) + q); } itemOr(a, 5, 1) }
def f(s: Bytes, p: u64, q: u64): u64 := { let a := byteBuf(40); let b := byteBuf(0); push64(b, q); for i in 0..5 { setItem(a, i, max(item(b, i / 4), i) * 2); } t0(item(a, p), item(a, 0)) }
def f(s: Bytes, p: u64, q: u64): u64 := { let a := byteBuf(32); let k := 0; for x in bytes(s) { setItem(a, k, item(a, k) *% 5 +% x); k += 1; if k = 4 { k = 0; } } item(a, 0) +% item(a, setAt(a, 3, 1)[p % 8]) }
def f(s: Bytes, p: u64, q: u64): u64 := { let a := byteBuf(8); let b := byteBuf(8); for i in 0..len(s) { if i < 8 { setAt(a, i, s[i]); } } byteBufCopy(b, p, a, q, 3); let t := 0; for i in 0..8 { t = t *% 7 +% at(b, i); } t }
def f(s: Bytes, p: u64, q: u64): u64 := { let a := byteBuf(12); for i in 0..len(s) { setAt(a, i, s[i]); } byteBufCopy(a, p, a, p + 2, q % 9); let t := 1; for i in 0..12 { t = t *% 7 +% at(a, i); } t }
def f(s: Bytes, p: u64, q: u64): u64 := { let a := byteBuf(6); let i := 0; while i < 4 { byteBufCopy(a, i, s, i, p); i += 1; } at(a, 0) *% 256 +% at(a, q) }
def f(s: Bytes, p: u64, q: u64): u64 := { let b := buffer(5); for x in bytes(s) { set(b, x % 7, get(b, x % 7) + x); } set(b, p, q); let t := 0; for i in 0..5 { t = t *% 9 +% get(b, i); } t +% get(b, q % 6) }
'''.split('\n') if x]
LIB = '''
def t0(a: u64, b: u64): u64 requires b <= a := a - b
'''


class Words(bytearray):
    """A Buffer: `get` and `set` take 8 bytes, those of a ByteBuf 1."""


class Machine(fb.Machine):
    """With the library."""
    def value(self, e):
        k = e[1]
        if e[0] != 'call' or k not in ('item', 'itemOr', 'setItem', 'at', 'atOr', 'setAt', 'push64', 'count', 'last', 'pop', 'byteGet32', 'byteSet32', 't0', 'byteBufCopy', 'buffer', 'get', 'set'):
            return super().value(e)
        x = [self.value(a) for a in e[2]]
        if k == 't0':
            if x[0] < x[1]:
                raise fb.Bad
            return x[0] - x[1]
        if k == 'buffer':
            if x[0] > 4096:
                raise fb.Long
            return Words(8 * x[0])
        b, n = x[0], len(x[0])
        if k == 'byteBufCopy':
            if x[1] + x[4] > n or x[3] + x[4] > len(x[2]):
                raise fb.Bad
            b[x[1]:x[1] + x[4]] = bytes(x[2][x[3]:x[3] + x[4]])
            return b
        if k == 'count':
            return n // 8
        if k == 'push64':
            b.extend(x[1].to_bytes(8, 'little'))
            return b
        if k in ('last', 'pop'):
            if n < 8:
                raise fb.Bad
            v = int.from_bytes(b[n // 8 * 8 - 8:n // 8 * 8], 'little')
            if k == 'pop':
                del b[n - 8:]
            return b if k == 'pop' else v
        i, w = x[1], 1 if k in ('at', 'atOr', 'setAt') or k in ('get', 'set') and not isinstance(b, Words) else 4 if '32' in k else 8
        at = i * w if w == 8 else i
        if at + w > n:
            if k in ('itemOr', 'atOr'):
                return x[2]
            raise fb.Bad
        if 'et' in k and k not in ('byteGet32', 'get'):
            b[at:at + w] = (x[2] & (1 << 8 * w) - 1).to_bytes(w, 'little')
            return b
        return int.from_bytes(b[at:at + w], 'little')


SEEDS = LISTS + fb.SEEDS


def judge(rng, program, count):
    """Expected result by input, 'stop' where the program has to stop. None: not a program."""
    try:
        body = fb.Parser(program[program.index('{'):] + ['']).block()
        needs = fb.Parser(program[program.index('requires') + 1:program.index(':=')] + ['']).value() if 'requires' in program else None
        out = {}
        for n in range(count):
            s = bytes(rng.choice(b'abc') for _ in range(rng.choice((0, 1, 2, 3, 4, 5, 6, 9))))
            p, q = (rng.choice((0, 1, 2, 3, 4, 5, len(s), len(s) + 1, 97, 98, 196, fb.M - 1, fb.M)) for _ in 'pq')
            m = Machine(s=s, p=p, q=q)
            try:
                if needs and not m.value(needs):
                    out[s, p, q] = 'stop'
                    continue
                v = m.block(body)
            except fb.Return as r:
                v = r.args[0]
            except fb.Bad:
                out[s, p, q] = 'stop'
                continue
            except (fb.Long, fb.Stop):
                continue
            if isinstance(v, (bool, bytes, bytearray)):
                return None
            out[s, p, q] = v
        return out
    except (SyntaxError, IndexError, TypeError, ValueError, KeyError, AttributeError, fb.Break, fb.Continue):
        return None


def main():
    a = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    a.add_argument('--seed', type=int, default=1)
    a.add_argument('--count', type=int, default=300)
    a.add_argument('--inputs', type=int, default=40)
    a.add_argument('--arm64', action='store_true')
    a.add_argument('--lists', action='store_true', help='only the programs with lists')
    a.add_argument('--first', action='store_true', help='end at the first failure')
    a.add_argument('--firec', default=str(ROOT / '.fire-build/firec'))
    a = a.parse_args()
    if a.lists:
        SEEDS[:] = LISTS
    std = '\n#std\n' + (ROOT / 'std/std.fire').read_text()
    folder = Path(tempfile.mkdtemp(prefix='fire-checks-'))
    cc = ['aarch64-linux-gnu-gcc', '-static'] if a.arm64 else ['cc']
    rt = []
    for n in ('os', 'heap', 'float'):
        subprocess.run([*cc, '-O1', '-c', ROOT / f'runtime/{n}.c', '-o', folder / f'{n}.o'], check=True)
        rt.append(folder / f'{n}.o')

    def one(k):
        rng = random.Random(f'{a.seed}/{k}')
        seed = fb.TOKEN.findall(SEEDS[k % len(SEEDS)])
        tokens = seed if k < len(SEEDS) else fb.change(rng, seed)
        want = judge(rng, tokens, a.inputs)
        if not want:
            return None
        text = fb.WANT + LIB + ' '.join(tokens).replace('. .', '..') + MAIN
        for mode in ('--checked', '--tested'):              # --tested assumes nothing about the loops
            r = subprocess.run([a.firec, '--linux-arm64' if a.arm64 else '--linux-x64', mode], input=(text + std).encode(), capture_output=True)
            if k % 5 and b'cannot prove' not in r.stderr.split(b'firec: ')[-1]:
                break
        err = r.stderr.decode(errors='replace')
        if r.returncode:
            kind = re.sub(r'firec: byte \d+: | \(line.*', '', [x for x in err.split('\n') if not x.startswith('note:')][0])
            return k, text, 'refused', kind, 0, 0
        o = folder / f'p{k}'
        o.with_suffix('.o').write_bytes(r.stdout)
        subprocess.run([*cc, o.with_suffix('.o'), *rt, '-lm', '-pthread', '-o', o], check=True, capture_output=True)
        wrong, stops = [], 0
        for (s, p, q), v in want.items():
            cmd = [*(['qemu-aarch64'] if a.arm64 else []), str(o), s.decode(), str(p), str(q)]
            try:
                x = subprocess.run(cmd, capture_output=True, timeout=20)
                got = 'stop' if x.returncode == 101 and x.stderr.startswith(b'stopped at line') else x.stdout.decode().strip() or f'status {x.returncode}'
            except subprocess.TimeoutExpired:
                got = 'no end'
            stops += v == 'stop'
            if got != str(v):
                wrong.append((s.decode(), p, q, 'expected', v, 'got', got))
        o.unlink()
        o.with_suffix('.o').unlink()
        return k, text, 'wrong' if wrong else 'right', wrong[:3], len(want), stops

    count, runs, stopped, kinds, bad = {}, 0, 0, {}, 0
    with ThreadPoolExecutor(4) as pool:
        for x in pool.map(one, range(a.count)):
            if x is None:
                continue
            k, text, what, more, n, s = x
            count[what] = count.get(what, 0) + 1
            runs, stopped = runs + n, stopped + s
            if what == 'refused':
                kinds[more] = kinds.get(more, 0) + 1
                if re.search('cannot prove|inconclusive|status|mistake in Fire|slab|arena', more):
                    bad += 1
                    print(f'program {k} is refused: {more}\n{text.split(chr(10))[-9]}')
            if what == 'wrong':
                bad += 1
                print(f'program {k}: {more}\n{text[len(fb.WANT + LIB):].split(chr(10))[0]}')
            if bad and a.first:
                break
    shutil.rmtree(folder, ignore_errors=True)
    print(f'{"FAIL" if bad else "OK"}: {count}, {runs} runs, {stopped} of them have to stop; refused: {kinds}; {bad} failures')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
