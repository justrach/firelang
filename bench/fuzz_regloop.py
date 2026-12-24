#!/usr/bin/env python3
"""Differential oracle for the register-loop backends.

Generates random checked self-tail loops over MutBytes, builds each batch twice
from the same source (default = register loops, --reference = frame path) and
compares both with an independent Python evaluation of the same tree.
No compiler change is needed. usage: fuzz_regloop.py [--seed N] [--batches N] [--loops N]
"""
import argparse, os, random, re, subprocess, sys, tempfile, time
from collections import Counter
from pathlib import Path
M = (1 << 64) - 1
PRE = '''partial def fill(b: MutBytes, i: u64, s: u64) : u64 :=
  if i >= byteLen(b) then 0 else
  let s2 := Bit.add(Bit.mul(s, 6364136223846793005), 1442695040888963407);
  let w := byteSet(b, i, Bit.shr(s2, 33));
  fill(b, i + 1, s2)
partial def hash(b: Bytes, i: u64, h: u64) : u64 :=
  if i >= byteLen(b) then h else
  hash(b, i + 1, Bit.mul(Bit.xor(h, byteGet(b, i)), 1099511628211))
'''
WIDE = True
PAD = 256          # slack after the proved region: a stray write is visible, not fatal

class Loop:
    """if G0(v0) then acc else [if Gk(vk) then self(rollover)] else lets; self(step)"""
    def __init__(s, r, n, wide=True):
        s.n = n; s.r = r; s.wide = wide
        s.iv = 'ijk'[:r.choice([2, 2, 2, 3])]
        s.B = {v: r.choice([2, 3, 4, 5, 7]) for v in s.iv}
        s.S = [r.choice([8, 16, 24, 32, 40, 48, 56, 64, 72, 12, 7, 1]) for _ in range(r.choice([1, 1, 2]))]
        s.C = r.choice([0, 0, 8, 16, 24])
        s.need = 1 + max(s.B.values()) * max(s.S) + 8 + s.C + 8
        s.known = set(); s.body = []
        s.exit = (s.iv[0], s.B[s.iv[0]])
        s.roll = [(v, s.B[v], None) for v in s.iv[1:]]
        s.known = {s.iv[0]}
        for q, (v, b, _) in enumerate(s.roll):
            s.roll[q] = (v, b, s.tail()); s.known.add(v)
        for q in range(r.choice([1, 2, 2, 3])): s.body.append(s.stmt(q))
        s.step = s.tail()
    def tail(s):
        out = []
        for v in s.iv:
            b = s.r.choice([*s.iv, v, v, None]); c = s.r.choice([0, 0, 1, 1, 1, 2, 3])
            out.append((b, c))
        a = s.r.choice([('acc', 0), ('acc', 0), ('acc', 1), (s.r.choice(s.iv), 0)])
        return out + [a]
    def addr(s):
        v = s.r.choice(s.iv); return (v, s.r.choice(s.S), s.r.choice([0, 0, 0, s.C, 8]))
    def stmt(s, q):
        k = s.r.choice(['rmw', 'rmw', 'copy', 'load', 'frmw'])
        w = s.r.choice([64, 64, 64, 32]) if k in ('rmw', 'copy') else 64
        g = (s.r.choice(s.iv), s.r.choice([1, 2, 3])) if s.wide and s.r.random() < .3 else None
        return (k, s.addr(), s.addr(), s.r.choice([1, 3, 0x9E3779B97F4A7C15]), s.r.choice(['add', 'xor']), w if s.wide else 64, g)
    # ---- Fire text
    def ft(s, a):
        b, c = a
        if b is None: return str(c)
        if c == 0: return b
        return f'{b} + {c}' if b in s.known else f'Bit.add({b}, {c})'
    def call(s, t, kn):
        s.known = kn; return f"L{s.n}(m, {', '.join(s.ft(a) for a in t)})"
    def fa(s, a): return f'{a[0]} * {a[1]}' + (f' + {a[2]}' if a[2] else '')
    def fire(s):
        o = f"partial def L{s.n}(m: MutBytes, {', '.join(v + ': u64' for v in s.iv)}, acc: u64) : u64\n"
        o += f'  requires byteLen(m) >= {s.need}\n:=\n'
        v, b = s.exit; o += f'  if {v} >= {b} then acc else\n'; kn = {v}
        for v, b, t in s.roll:
            o += f'  if {v} >= {b} then {s.call(t, set(kn))} else\n'; kn.add(v)
        for q, (k, a, c, z, op, w, g) in enumerate(s.body):
            if k == 'rmw': e = f'byteSet{w}(m, {s.fa(a)}, Bit.{op}(byteGet{w}(m, {s.fa(a)}), {z}))'
            elif k == 'frmw': e = f'byteSet64(m, {s.fa(a)}, Float.add(byteGet64(m, {s.fa(a)}), 4607182418800017408))'
            elif k == 'copy': e = f'byteSet{w}(m, {s.fa(a)}, Bit.{op}(byteGet{w}(m, {s.fa(c)}), acc))'
            else: e = f'byteGet64(m, {s.fa(a)})'
            if g: e = f'if {g[0]} < {g[1]} then {e} else 0'
            o += f'  let s{q} := {e};\n'
        o += '  ' + s.call(s.step, set(kn)) + '\n'
        o += (f"partial def W{s.n}(seed: u64, {', '.join(v + ': u64' for v in s.iv)}) : u64 :=\n"
              f'  let b := byteBuf({s.need + PAD});\n  let f := fill(byteBufMutBytes(b), 0, seed);\n'
              f"  let r := L{s.n}(byteBufMutBytes(b), {', '.join(s.iv)}, seed);\n"
              f'  let h := hash(byteBufBytes(b), 0, r);\n  let d := byteBufDrop(b);\n  h\n')
        return o
    # ---- independent evaluation
    def run(s, seed, start, fuel=600):
        import struct
        n = s.need + PAD; b = bytearray(n); x = seed
        for i in range(n):
            x = (x * 6364136223846793005 + 1442695040888963407) & M; b[i] = (x >> 33) & 255
        e = dict(zip(s.iv, start)); e['acc'] = seed
        g = lambda a, n=8: int.from_bytes(b[a:a + n], 'little')
        def p(a, v, n=8): b[a:a + n] = (v & ((1 << 8 * n) - 1)).to_bytes(n, 'little')
        A = lambda a: e[a[0]] * a[1] + a[2]
        T = lambda t: dict(zip([*s.iv, 'acc'], [((0 if q is None else e[q]) + c) & M for q, c in t]))
        while True:
            fuel -= 1
            if fuel < 0: return None
            if e[s.exit[0]] >= s.exit[1]: break
            for v, lim, t in s.roll:
                if e[v] >= lim: e = T(t); break
            else:
                for k, a, c, z, op, w, gd in s.body:
                    if gd and e[gd[0]] >= gd[1]: continue
                    w //= 8
                    F = (lambda u, w: (u + w) & M) if op == 'add' else (lambda u, w: u ^ w)
                    if k == 'rmw': p(A(a), F(g(A(a), w), z), w)
                    elif k == 'frmw':
                        f = struct.unpack('<d', g(A(a)).to_bytes(8, 'little'))[0] + 1.0
                        if f != f: return None                      # NaN payloads: out of scope
                        p(A(a), int.from_bytes(struct.pack('<d', f), 'little'))
                    elif k == 'copy': p(A(a), F(g(A(c), w), e['acc']), w)
                e = T(s.step)
        h = e['acc']
        for v in b: h = ((h ^ v) * 1099511628211) & M
        return h

def batch(firec, rt, work, rng, loops, st):
    todo = []
    while len(todo) < loops:
        l = Loop(rng, len(todo), WIDE); cs = []
        for start in [(0,) * len(l.iv), *[tuple(rng.randrange(0, l.B[v] + 1) for v in l.iv) for _ in range(3)]]:
            sd = rng.getrandbits(62); w = l.run(sd, start)
            if w is not None: cs.append((sd, start, w))
        if cs: todo.append((l, cs))
    bad = []
    while todo:
        src = PRE; spans = []
        for l, _ in todo: spans.append((len(src), l)); src += l.fire()
        ev = [(l, sd, a, w) for l, cs in todo for sd, a, w in cs]
        body = src
        for l, sd, a, _ in ev: src += f"#eval W{l.n}({', '.join(map(str, (sd, *a)))})\n"
        got = {}
        for mode in ([], ['--reference']):
            t = time.time(); p = subprocess.run([firec, *mode], input=src.encode(), capture_output=True, timeout=300)
            st['compile_s'] += time.time() - t
            if p.returncode: break
            o = work / 'a.o'; o.write_bytes(p.stdout)
            t = time.time(); subprocess.run(['cc', o, *rt, '-lm', '-pthread', '-o', work / 'a'], check=True, capture_output=True)
            st['link_s'] += time.time() - t
            t = time.time()
            try: q = subprocess.run([work / 'a'], capture_output=True, text=True, errors='replace', timeout=20); rc = q.returncode; out = q.stdout
            except subprocess.TimeoutExpired as x: rc = 'timeout'; out = (x.stdout or b'').decode()
            st['run_s'] += time.time() - t
            got[len(mode)] = ([y.rsplit(' = ', 1)[-1] for y in out.splitlines()], rc)
        if p.returncode:                                        # drop the loop the checker rejects
            m = re.match(rb'firec: byte (\d+): (.*)', p.stderr)
            if not m: raise RuntimeError(p.stderr[:300])
            at = int(m[1]); hit = [l for z, l in spans if z <= at]
            st['rejected: ' + m[2].decode()[:60]] += 1
            v = hit[-1] if hit and at else todo[0][0]
            todo = [x for x in todo if x[0] is not v]; continue
        st['loops'] += len(todo); st['evals'] += len(ev)
        for i, (l, sd, a, w) in enumerate(ev):
            d = [g[0][i] if i < len(g[0]) else f'rc={g[1]}' for g in (got[0], got[1])]
            if d != [str(w)] * 2: bad.append((l, sd, a, w, *d))
        return bad, body
    return [], ''

def main():
    ap = argparse.ArgumentParser(); root = Path(__file__).resolve().parents[1]
    ap.add_argument('--root', type=Path, default=root); ap.add_argument('--seed', type=int, default=1)
    ap.add_argument('--batches', type=int, default=20); ap.add_argument('--loops', type=int, default=20)
    ap.add_argument('--keep', type=Path); ap.add_argument('--stop', action='store_true')
    ap.add_argument('--narrow', action='store_true')
    o = ap.parse_args(); global WIDE; WIDE = not o.narrow; st = Counter(); firec = o.root / '.fire-build/firec'; t0 = time.time(); fails = 0; first = None
    with tempfile.TemporaryDirectory(prefix='regloop-') as td:
        work = Path(td); rt = []
        for n in ('os', 'heap', 'float'):
            rt.append(work / f'{n}.o'); subprocess.run(['cc', '-O1', '-c', o.root / f'runtime/{n}.c', '-o', rt[-1]], check=True)
        for b in range(o.batches):
            bad, src = batch(firec, rt, work, random.Random(o.seed * 100003 + b), o.loops, st)
            seen = set()
            for l, sd, a, w, d, r in bad:
                if l.n in seen: continue
                seen.add(l.n); fails += 1
                who = 'register-loop' if d != str(w) and r == str(w) else 'reference' if d == str(w) else 'both'
                st['wrong: ' + who] += 1
                if first is None: first = (st['loops'], round(time.time() - t0, 1))
                print(f'MISMATCH batch {b} L{l.n}{a}: model {w} default {d} reference {r} -> {who}')
                if o.keep:
                    o.keep.mkdir(parents=True, exist_ok=True)
                    (o.keep / f's{o.seed}b{b}L{l.n}.fire').write_text(PRE + l.fire() + f"#eval W{l.n}({', '.join(map(str, (sd, *a)))})\n-- want {w}\n")
            if bad and o.stop: break
    print(f'first mismatch after (loops, seconds): {first}')
    print(f'{fails} bad loops;', {k: round(v, 1) if isinstance(v, float) else v for k, v in st.items()}, f'{time.time() - t0:.1f}s')
    return 1 if fails else 0
if __name__ == '__main__': sys.exit(main())
