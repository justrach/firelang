#!/usr/bin/env python3
"""Stack slots that are used again (bootstrap/frame.fire: cgPlan; proofs/SlotReuse.lean).

The proof needs two facts about the code generators: the planner sees every expression at one place only, and its code
is generated once, at that place. This builds a compiler that counts both and stops at two, and compiles the
examples, the benchmarks and random programs with it, for x86-64 and ARM64. Then it breaks the rules one by one: each
of these compilers must be caught, by the counters or by a wrong result.
"""
import argparse
import platform
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIREC = ROOT / '.fire-build/firec'
RUNTIME = [ROOT / 'runtime' / f'{n}.c' for n in ('os', 'heap', 'float')]
SYSTEM = 'macos' if platform.system() == 'Darwin' else 'linux'
HOST = f'--{SYSTEM}-' + ('arm64' if platform.machine() in ('arm64', 'aarch64') else 'x64')

COUNT = [   # one more word per node, for the counters
    ('alloc(14)', 'alloc(15)', 5),
    ('def cgPlan(e):=if e=0 then 0 else let a:=ce(e);',
     'def cgPlan(e):=if e=0 then 0 else let a:=ce(e);let zz:=if a>5&&put(e+14,ce(e+14)+1)>1 then aC(a,"planned twice")else 0;', 1),
    ('def xExpr(e,v:bool):=', 'def xExpr(e,v:bool):=let zz:=if ce(e)>5&&put(e+14,ce(e+14)+65536)>=131072 then aC(ce(e),"generated twice")else 0;', 1),
    ('def cgInto(e,p:bool,n):=', 'def cgInto(e,p:bool,n):=let zz:=if ce(e)>5&&put(e+14,ce(e+14)+65536)>=131072 then aC(ce(e),"generated twice")else 0;', 1),
]
BROKEN = [
    ('an address computed from the parts of a named offset', 'if b!=0&&ce(b)=5 then b else 0', 'b'),
    ('back behind the left operand', 'let a:=cgPlan(e);cgPlanArgs(', 'let u:=ce(200);let a:=cgPlan(e)+put(200,u);cgPlanArgs('),
    ('the slot of the value is not kept', 'cgBack(s+7)', 'cgBack(s-1)'),
    ('the frame ends at the last slot in use', '+cgPlan(e);let b:=Cl(341);cgBack(stMax(ce(342),ce(200)))', '+cgPlan(e);put(341,0)'),
]


def build(work, name, changes):
    parts = sorted((ROOT / 'bootstrap').glob('*.fire'), key=lambda p: p.name.encode())
    text = ''.join(l for p in parts for l in p.read_text().splitlines(True) if not l.lstrip(' \t').startswith('--'))
    for old, new, count in changes:
        assert text.count(old) == count, f'{name}: {old!r} is there {text.count(old)} times instead of {count}'
        text = text.replace(old, new)
    (work / 'c.fire').write_text(text)
    with open(work / 'c.fire') as i, open(work / 'c.o', 'wb') as o:
        subprocess.run([FIREC, '--system'], stdin=i, stdout=o, check=True)
    subprocess.run(['/bin/sh', ROOT / 'bootstrap/link.sh', 'compiler', work / 'c.o', work / name], check=True, cwd=ROOT)
    return work / name


def programs():
    std = '\n#std\n' + (ROOT / 'std/std.fire').read_text()
    out = {}
    for pattern in ('examples/*.fire', 'examples/cookbook/*.fire', 'bench/hbench/*.fire', 'bench/1brc/*.fire', 'bench/miscompiled/*.fire'):
        for p in sorted(ROOT.glob(pattern)):
            out[str(p.relative_to(ROOT))] = p.read_text() + std
    return out


def counted(firec, sources):
    """The first program that the counters stop, or None."""
    def one(job):
        name, text, target = job
        r = subprocess.run([firec, target], input=text.encode(), capture_output=True)
        said = r.stderr.decode(errors='replace')
        return f'{name} {target}: {said.strip()[:200]}' if ' twice' in said else None
    with ThreadPoolExecutor() as pool:
        jobs = [(n, t, target) for n, t in sources.items() for target in ('--linux-x64', '--linux-arm64')]
        return next((x for x in pool.map(one, jobs) if x), None)


# Values that must survive others: operands of nested sums, names, arms of an `if`, a long row of names whose values
# need many slots, more than the last expression does, and in `many` more names than either processor has registers for.
WANT = '''def f(a: u64, b: u64, c: u64) : u64 :=
  let x := Bit.add(Bit.mul(a, 3), g(b, c));
  let y := if Bit.mul(x, 2) < Bit.add(Bit.mul(b, 5), g(a, b)) then Bit.add(g(x, a), g(b, x)) else Bit.sub(g(x, c), g(c, x));
  let z := Bit.add(Bit.mul(g(x, y), g(y, x)), Bit.mul(g(a, y), Bit.add(g(x, b), g(y, c))));
  Bit.xor(h(x, z), Bit.add(Bit.mul(x, 7), Bit.add(Bit.mul(y, 11), Bit.mul(z, 13))))
def h(a: u64, b: u64) : u64 :=
  let x := Bit.add(Bit.mul(g(a, b), 3), Bit.add(Bit.mul(g(b, a), 5), Bit.add(Bit.mul(g(a, a), 7), Bit.mul(g(b, b), g(b, 1)))));
  Bit.xor(x, Bit.shr(x, 7))
def many(a: u64, b: u64, c: u64) : u64 :=
  let v0 := Bit.add(g(a, b), 1);
  let v1 := Bit.add(g(b, c), 2);
  let v2 := Bit.add(g(c, a), 3);
  let v3 := Bit.add(g(a, v2), 4);
  let v4 := Bit.add(g(b, v3), 5);
  let v5 := Bit.add(g(c, v4), 6);
  let v6 := Bit.add(g(a, v5), 7);
  let v7 := Bit.add(g(b, v6), 8);
  let v8 := Bit.add(g(c, v7), 9);
  let v9 := Bit.add(g(a, v8), 10);
  let v10 := Bit.add(g(b, v9), 11);
  let v11 := Bit.add(g(c, v10), 12);
  let v12 := Bit.add(g(a, v11), 13);
  let v13 := Bit.add(g(b, v12), 14);
  let s := Bit.add(Bit.mul(v13, 29), Bit.add(Bit.mul(v12, 27), Bit.add(Bit.mul(v11, 25), Bit.add(Bit.mul(v10, 23), Bit.add(Bit.mul(v9, 21), Bit.add(Bit.mul(v8, 19), Bit.add(Bit.mul(v7, 17), Bit.add(Bit.mul(v6, 15), Bit.add(Bit.mul(v5, 13), Bit.add(Bit.mul(v4, 11), Bit.add(Bit.mul(v3, 9), Bit.add(Bit.mul(v2, 7), Bit.add(Bit.mul(v1, 5), Bit.add(Bit.mul(v0, 3), g(v13, v12)))))))))))))));
  Bit.xor(g(s, v0), Bit.add(Bit.mul(v13, 3), Bit.mul(g(v5, v9), s)))
partial def g(a: u64, b: u64) : u64 := if a % 5 = 0 then Bit.add(b, a) else Bit.add(Bit.mul(g(a - 1, b), 3), Bit.xor(a, b))
'''
CALLS = [(1, 2, 3), (9, 4, 7), (12, 30, 5), (3, 3, 3), (100, 7, 41)]
M = (1 << 64) - 1


def g(a, b):
    r = b + a - a % 5
    for k in range(a - a % 5 + 1, a + 1):
        r = r * 3 + (k ^ b)
    return r & M


def f(a, b, c):
    x = (a * 3 + g(b, c)) & M
    # g walks at most four steps, whatever its first argument is
    y = (g(x, a) + g(b, x) if x * 2 & M < (b * 5 + g(a, b)) & M else g(x, c) - g(c, x)) & M
    z = (g(x, y) * g(y, x) + g(a, y) * (g(x, b) + g(y, c))) & M
    v = (g(x, z) * 3 + g(z, x) * 5 + g(x, x) * 7 + g(z, z) * g(z, 1)) & M
    return (x * 7 + y * 11 + z * 13) & M ^ v ^ v >> 7


def many(a, b, c):
    v = []
    for i in range(14):
        v.append(g((a, b, c)[i % 3], (b, c, a)[i] if i < 3 else v[-1]) + i + 1 & M)
    s = sum(x * (2 * i + 3) for i, x in enumerate(v)) + g(v[13], v[12]) & M
    return g(s, v[0]) ^ v[13] * 3 + g(v[5], v[9]) * s & M


def values(firec, work, target):
    text = WANT + ''.join(f'#eval {n}({a}, {b}, {c})\n' for n in ('f', 'many') for a, b, c in CALLS)
    r = subprocess.run([firec, target], input=text.encode(), capture_output=True)
    if r.returncode:
        return 'rejected: ' + r.stderr.decode(errors='replace')[:200]
    (work / 'v.o').write_bytes(r.stdout)
    cc, run = (['cc'], []) if target == HOST else (['aarch64-linux-gnu-gcc', '-static'], ['qemu-aarch64'])
    subprocess.run([*cc, work / 'v.o', *RUNTIME, '-lm', '-pthread', '-o', work / 'v'], check=True, capture_output=True)
    r = subprocess.run([*run, work / 'v'], capture_output=True, text=True, timeout=60)
    got = [line.rsplit(' = ', 1)[-1] for line in r.stdout.splitlines()]
    want = [str(p(*c)) for p in (f, many) for c in CALLS]
    return '' if got == want else f'exit status {r.returncode}, {got[:2]} instead of {want[:2]}'


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--arm64', action='store_true', help='on x86-64: run the ARM64 code with qemu-aarch64')
    target = f'--{SYSTEM}-arm64' if ap.parse_args().arm64 else HOST
    with tempfile.TemporaryDirectory(prefix='fire-slots-') as d:
        work = Path(d)
        sources = programs()
        found = counted(build(work, 'counting', COUNT), sources)
        assert not found, found
        wrong = values(FIREC, work, target)
        assert not wrong, wrong
        print(f'{len(sources)} programs for two processors: every expression planned once and generated once')
        for name, old, new in BROKEN:
            wrong = values(build(work, 'broken', [(old, new, 1)]), work, target)
            wrong = wrong or counted(build(work, 'broken', [(old, new, 1), *COUNT]), sources)
            assert wrong, f'{name}: not noticed'
            print(f'  noticed: {name} ({wrong[:110]})')
    print('slots OK')


if __name__ == '__main__':
    main()
