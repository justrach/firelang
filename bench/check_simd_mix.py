#!/usr/bin/env python3
"""Check simdMix8 proofs, cross-target code generation and every output byte."""
from __future__ import annotations

import argparse
from pathlib import Path
import platform
import random
import re
import shutil
import subprocess
import tempfile

from check_cross_os_simd import (
    DEFAULT_FIREC, ROOT, TARGETS, XMM_NONVOL_RE, compile_obj, disassemble, find_disassembler,
)


HEADER = 'def main(d: MutBytes, a: Bytes, b: Bytes, i: u64) : u64'
REQUIRES = ' requires ' + ' && '.join(
    f'len({s}) >= 64 && i <= len({s}) - 64' for s in 'dab')
CALL = 'simdMix8(d, i, 1, 7, a, i, 2, b, i, 3)'
GOOD = HEADER + REQUIRES + ' := ' + CALL


def check_proofs(firec: Path) -> None:
    def check(name, source, error=None):
        p = subprocess.run([str(firec), '--check'], input=source + '\n', text=True,
                           capture_output=True, timeout=60)
        if p.returncode != int(error is not None) or (error and error not in p.stderr):
            raise AssertionError(f'{name}: expected {error or "success"}, exit {p.returncode}: {p.stderr}')

    check('exact fit', GOOD)
    # Change one bound at a time, with the original body unchanged.
    for s in 'dab':
        check(f'{s} one byte short', GOOD.replace(f'len({s}) - 64', f'len({s}) - 63'),
              'cannot prove')
    check('wrapping offset', GOOD.replace('b, i, 3', 'b, 0xffffffffffffffff, 3'), 'cannot prove')
    check('invalid nested read', GOOD.replace('b, i, 3', 'b, i, byteGet64(a, len(a))'),
          'cannot prove')
    check('weight type', GOOD.replace('b, i, 3', 'b, i, true'), 'invalid simdMix8 operand')
    for name, old, new in (
        ('read-only destination', 'd: MutBytes', 'd: Bytes'),
        ('invalid source', 'b, i, 3', 'i, i, 3'),
        ('unnamed source', 'b, i, 3', 'b[0..], i, 3'),
        ('nonliteral shift', '1, 7', '1, i'),
        ('oversized shift', '1, 7', '1, 16'),
        ('missing terms', ', a, i, 2, b, i, 3', ''),
        ('missing weight', 'b, i, 3', 'b, i'),
        ('33 terms', 'b, i, 3', ', '.join(['b, i, 3'] * 32)),
    ):
        check(name, GOOD.replace(old, new), 'simdMix8')
    check('contract', HEADER + REQUIRES + ' ensures result = ' + CALL + ' := 0', 'contract')
    print('PASS simdMix8 bounds, nested operands, arity, types, shift and contract checks')


def check_objects(firec: Path, work: Path) -> None:
    # Four arguments fit the Windows x64 calling convention without stack arguments.
    cmd = find_disassembler()
    for target in TARGETS:
        obj, _ = compile_obj(firec, work, 'mix', GOOD + '\n', target, ['--lib', 'mix'])
        # GNU objdump usually accepts just the native CPU and object format.
        if '--no-show-raw-insn' not in cmd and target != native_target():
            print(f'{target}: object checked, skipping cross disassembly with {cmd[0]}')
            continue
        asm = disassemble(cmd, obj).lower()
        mul = r'\bpmullw\b' if target.endswith('x64') else r'\b(?:umull|umlal|mul|mla)\b.*\bv\d+'
        if not re.search(mul, asm):
            raise AssertionError(f'{target}: missing vector multiply\n{asm}')
        if target == 'windows-x64' and XMM_NONVOL_RE.search(asm):
            raise AssertionError(f'{target}: used nonvolatile XMM register\n{asm}')
    print('PASS simdMix8 cross-target objects and SIMD instructions')


# Exercise the entire shift range, including shifts either side of a byte.
COUNTS = (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 15, 16, 31, 32)
WEIGHTS = (1, 256, 65535, 0, 257, 2**64 - 1, 32768, None)


def program() -> str:
    functions, calls = [], []
    for shift, count in enumerate(COUNTS):
        terms = []
        for j in range(count):
            weight = WEIGHTS[j % len(WEIGHTS)]
            if weight is None:
                weight = f'byteGet64(c, {j}) +% i'
            terms.append(f'{"abc"[j % 3]}, (i + {5*j}) & 63, {weight}')
        functions.append(f'''
def mix{shift}(d: MutBytes, a: Bytes, b: Bytes, c: Bytes, i: u64) : u64 :=
  if len(d) < 127 || len(a) < 127 || len(b) < 127 || len(c) < 127 || i >= 64 then 2 else
  simdMix8(d, i, byteGet64(c, 3), {shift}, {", ".join(terms)})
''')
        calls.append(f'''    if mix{shift}(byteBufMut(d, 16, 143), a, b, c, i) != 0 {{ return 3; }}
    if print(d) != 0 {{ return 4; }}''')
    return ''.join(functions) + '''
-- The decimal trace checks that operand calls run once, left to right,
-- even when a call would overwrite the emitter's vector scratch registers.
def step(d: MutBytes, digit: u64): u64 requires len(d) > 64 := {
  byteSet(d, 64, d[64] *% 10 +% digit);
  digit
}

def testOrder(d: MutBytes, s: Bytes): u64 requires len(d) > 64 && len(s) >= 64 :=
  simdMix8(d, 0, step(d, 1), 0, s, 0, step(d, 2), s, 0, step(d, 3))

def runMix(input: Bytes) : u64 uses [Io] := {
  if len(input) != 540 { return 2; }
  let a := input[0..127];
  let b := input[127..254];
  let c := input[254..381];
  let d := append(byteBuf(0), input[381..540]);
  for i in 0..64 {
    if len(d) != 159 { return 2; }
''' + '\n'.join(calls) + '''
  }
  let trace := byteBuf(65);
  if len(trace) != 65 || len(a) < 64 { return 5; }
  if testOrder(byteBufMutBytes(trace), a) != 0 { return 6; }
  print(trace)
}
def main() : u64 uses [Io] := runMix(readStdin())
#std
''' + (ROOT / 'std/std.fire').read_text()


def oracle(data: bytes) -> bytes:
    sources = [data[k:k+127] for k in (0, 127, 254)]
    bias = int.from_bytes(sources[2][3:11], 'little')
    d = bytearray(data[381:])
    output = bytearray()
    for i in range(64):
        for shift, count in enumerate(COUNTS):
            sums = [bias] * 64
            for j in range(count):
                w = WEIGHTS[j % len(WEIGHTS)]
                if w is None:
                    w = int.from_bytes(sources[2][j:j+8], 'little') + i
                pos = (i + 5*j) % 64
                for lane, value in enumerate(sources[j % 3][pos:pos+64]):
                    sums[lane] += value * w
            d[16+i:80+i] = bytes(((s % 65536) >> shift) % 256 for s in sums)
            output.extend(d)  # Includes 16 guard bytes on both sides of the 127-byte slice.
    output.extend((1 + x * 5) & 255 for x in sources[0][:64])
    output.append(123)
    return bytes(output)


def native_target() -> str:
    os = {'Darwin': 'macos', 'Linux': 'linux'}[platform.system()]
    arch = {'arm64': 'arm64', 'aarch64': 'arm64', 'x86_64': 'x64'}[platform.machine()]
    return f'{os}-{arch}'


def runners():
    native = native_target()
    yield native, ['cc'], []
    if native == 'macos-arm64':
        arch = ['arch', '-x86_64']
        if subprocess.run(arch + ['/usr/bin/true'], capture_output=True).returncode == 0:
            yield 'macos-x64', ['cc', '-arch', 'x86_64'], arch
        else:
            print('SKIP macos-x64 execution (Rosetta unavailable)')
    elif native.startswith('linux-'):
        arch = 'aarch64' if native.endswith('x64') else 'x86_64'
        cc, qemu = f'{arch}-linux-gnu-gcc', f'qemu-{arch}'
        if shutil.which(cc) and shutil.which(qemu):
            target = 'linux-arm64' if arch == 'aarch64' else 'linux-x64'
            yield target, [cc, '-static'], [qemu]


def check_output(firec: Path, work: Path) -> None:
    data = [bytes(540), b'\xff'*540, (bytes(range(256))*3)[:540], random.Random(531).randbytes(540)]
    cases = [(x, oracle(x)) for x in data]
    src = program()
    runtime = [str(ROOT / 'runtime' / f'{x}.c') for x in ('os', 'heap', 'float')]
    for target, cc, runner in runners():
        for flags in ([], ['--reference']):
            label = target + ('-reference' if flags else '')
            obj, _ = compile_obj(firec, work, 'standalone', src, target, flags)
            exe = work / label
            subprocess.run([*cc, str(obj), *runtime, '-lm', '-pthread', '-o', str(exe)], check=True)
            for case, (x, expected) in enumerate(cases):
                p = subprocess.run([*runner, str(exe)], input=x, capture_output=True, timeout=30)
                if p.returncode or len(p.stdout) != len(expected):
                    raise AssertionError(f'{label} case {case}: exit {p.returncode}, '
                                         f'{len(p.stdout)} of {len(expected)} bytes, {p.stderr!r}')
                if p.stdout != expected:
                    k = next(k for k, v in enumerate(p.stdout) if expected[k] != v)
                    i, shift = divmod(k // 159, len(COUNTS))
                    raise AssertionError(f'{label} case {case}, offset {i}, shift {shift}, '
                                         f'byte {k % 159}: got {p.stdout[k]}, expected {expected[k]}')
            print(f'PASS {label} simdMix8 differential, all shifts and alignments')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--firec', type=Path, default=DEFAULT_FIREC)
    firec = parser.parse_args().firec.resolve()
    check_proofs(firec)
    with tempfile.TemporaryDirectory() as tmp:
        check_objects(firec, Path(tmp))
        check_output(firec, Path(tmp))
