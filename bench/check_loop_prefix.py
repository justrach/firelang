"""An owner needed only after a loop keeps the final arguments and one cleanup.

Check #163 on native ARM64 and SysV x86-64. On Apple Silicon, add --x64
to exercise the x86-64 generator under Rosetta as well.
"""
import argparse
from pathlib import Path
import re
import subprocess as sp
import tempfile

from check_inline import FIREC, ROOT, RUNTIME, disassemble, variants

WORK = '''
def work(n: u64): u64 := {
  let out := byteBuf(0);
  let a := 1;
  let b := 2;
  let x := 88172645463325252;
  for i in 0..n {
    x := x ^ (x << 13);
    x := x ^ (x >> 7);
    x := x ^ (x << 17);
    if x & 1 = 0 { a += x; } else { b := b ^ i; }
  }
  push(out, 1);
  a += len(out);
  a ^ b ^ x
}
'''
COUNTS = (0, 1, 2, 3, 16, 257, 4093)
MASK = (1 << 64) - 1


def result(n, *, early=False, grow=False):
    a, b, x = 1, 2, 88172645463325252
    for i in range(n):
        if early and i == 3:
            return b ^ x
        x ^= (x << 13) & MASK
        x ^= x >> 7
        x ^= (x << 17) & MASK
        if x & 1:
            b ^= i
        else:
            a = (a + x) & MASK
    return ((a + 1 + (n if grow else 0)) & MASK) ^ b ^ x


def run(tmp, compiler, way, program):
    _, flag, link, runner = way
    obj, exe = tmp / 'case.o', tmp / 'case'
    body = program + ''.join(f'#eval work({n})\n' for n in COUNTS)
    obj.write_bytes(sp.check_output([compiler, flag], input=body.encode(), timeout=60))
    sp.run([*link, obj, *RUNTIME, '-pthread', '-lm', '-o', exe], check=True)
    out = sp.check_output([*runner, exe], timeout=30)
    return out, disassemble(obj)


def register_loop(text):
    """A back edge spanning the shifts, with no stack loads/stores or calls."""
    insns = {}
    for at, op, args in re.findall(r'(?m)^\s*([0-9a-f]+):?[ \t]+([a-z]+)[ \t]*(.*)$', text):
        pc = int(at, 16)
        insns[pc] = op, args
        jump = re.match(r'0x([0-9a-f]+)', args) if op.startswith('j') else None
        if jump and int(jump[1], 16) < pc:
            body = [(o, a) for k, (o, a) in insns.items() if k >= int(jump[1], 16)]
            if any(o.startswith('shr') for o, _ in body):
                return not any('%rsp' in a or o.startswith(('push', 'pop', 'call'))
                               for o, a in body)
    return False


def expected(limit=None, **options):
    return ''.join(f'work({n}) = {result(n if limit is None else min(n, limit), **options)}\n'
                   for n in COUNTS).encode()


def broken_compiler(tmp):
    # End every register prefix after its first iteration.
    old = 'au(ce(237),p);let b:=Xs(ce(q),e1(q))'
    new = old.replace('237),p)', '237),pc())')
    source = ''.join(line for path in sorted((ROOT / 'bootstrap').glob('*.fire'))
                     for line in path.read_text().splitlines(True)
                     if not line.lstrip(' \t').startswith('--'))
    assert source.count(old) == 1, 'missing register-prefix back edge'
    obj, exe = tmp / 'compiler.o', tmp / 'firec'
    obj.write_bytes(sp.check_output([FIREC, '--system'], input=source.replace(old, new).encode(), timeout=60))
    sp.run(['sh', ROOT / 'bootstrap/link.sh', 'compiler', obj, exe], check=True, cwd=ROOT)
    return exe


def check(tmp, way):
    arch = way[0]
    plain = WORK.replace('let out := byteBuf(0);', '').replace('push(out, 1);', '').replace('len(out)', '1')
    # Exercise two fallbacks, a second exit and an owner that changes on each round.
    early = WORK.replace('0..n {', '0..n { if i = 3 { return b ^ x; }')
    grow = WORK.replace('0..n {', '0..n { push(out, i & 255);')
    for program, want in ((plain, expected()), (WORK, expected()),
                          (early, expected(early=True)), (grow, expected(grow=True))):
        out, text = run(tmp, FIREC, way, program)
        assert out == want, (arch, program, out, want)
        if arch == 'x64' and program in (plain, WORK):
            assert register_loop(text), f'{arch} loop failed to stay in registers:\n{text}'
    # Source mutation of the continuation on both targets.
    out, _ = run(tmp, FIREC, way, WORK.replace('push(out, 1);', ''))
    assert out != expected(), 'missing final owner update went unnoticed'
    print(f'{arch}: {4 * len(COUNTS)} results match, missing final update detected')
    if arch == 'x64':
        out, _ = run(tmp, broken_compiler(tmp), way, WORK)
        assert out == expected(limit=1) and out != expected(), 'broken back edge went unnoticed'
        print(f'{arch}: register loop with and without owner, broken back edge detected')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--x64', action='store_true', help='run x86-64 under Rosetta on Apple Silicon')
    with tempfile.TemporaryDirectory(prefix='fire-prefix-') as work:
        for variant in variants(parser.parse_args().x64):
            check(Path(work), variant)
