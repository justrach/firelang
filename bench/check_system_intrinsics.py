#!/usr/bin/env python3
"""Differential test of the trusted system word and binary64 intrinsics.

Use the native compiler executable, not the firec shell wrapper. On Apple
Silicon, rerun under arch -x86_64 /usr/bin/python3 for x64 execution.
"""
import argparse
import ctypes
import math
from pathlib import Path
import platform
import struct
import subprocess
import tempfile

from check_cross_os_simd import DEFAULT_FIREC, TARGETS, compile_obj

MASK = (1 << 64) - 1
UNARY = ('rtNot', 'rtSext32', 'rtI2F', 'rtF2I')
BINARY = ('rtAnd', 'rtOr', 'rtXor', 'rtShl', 'rtShr', 'rtSar', 'rtSlt',
          'rtFAdd', 'rtFSub', 'rtFMul', 'rtFDiv', 'rtFLt', 'rtFLe', 'rtFEq')
MODES = ('--system', '--system-scalar')
HEADER = 'def main(i: u64, a: u64, b: u64) : u64 := '
EXPRESSIONS = {f: f + ('(a)' if f in UNARY else '(a, b)') for f in UNARY + BINARY}
# Keep one result live across the evaluation of a second intrinsic.
EXPRESSIONS['words'] = 'rtXor(rtSar(rtNot(a), b), rtSext32(rtOr(a, b)))'
EXPRESSIONS['floats'] = 'rtFSub(rtFMul(a, b), rtFAdd(a, b))'
SOURCE = HEADER + ''.join(f'if i = {i} then {expr} else\n'
                          for i, expr in enumerate(EXPRESSIONS.values())) + '0\n'


def check_diagnostics(compiler):
    for name in UNARY + BINARY:
        arity = 1 if name in UNARY else 2
        for mode, offset, error in [('--check', 0, b'unknown function'),
                                    ('--system', -1, b'too few arguments'),
                                    ('--system', 1, b'too many arguments')]:
            args = ', '.join(('a', 'b', 'i')[:arity + offset])
            src = f'{HEADER}{name}({args})\n'
            result = subprocess.run([compiler, mode], input=src.encode(), capture_output=True, timeout=20)
            if result.returncode <= 0 or error not in result.stderr or result.stdout:
                raise AssertionError(f'{mode} {src}expected {error!r}, got exit '
                                     f'{result.returncode}, stderr {result.stderr!r}')


def check_user_functions(compiler, work):
    # A three-argument definition must take priority over the one- or
    # two-argument primitive, including when the backend lowers the call.
    def program(names):
        declarations = ''.join(f'def {name}(x: u64, y: u64, z: u64) : u64 := z\n'
                               for name in names)
        calls = ''.join(f'if i = {i} then {name}(i, a, b) else\n'
                        for i, name in enumerate(names))
        return declarations + HEADER + calls + '0\n'

    names = UNARY + BINARY
    shadow = program(names)
    control = program(['fn' + name[2:] for name in names])
    subprocess.run([compiler, '--check'], input=shadow.encode(), check=True, timeout=20)
    for mode in MODES:
        for target in TARGETS:
            # These objects export main alone. Renaming private functions
            # must leave calls and argument placement unchanged.
            ref = compile_obj(compiler, work, 'ordinary', control, target, [mode])[0]
            got = compile_obj(compiler, work, 'shadow', shadow, target, [mode])[0]
            if got.read_bytes() != ref.read_bytes():
                raise AssertionError(f'{mode} {target}: user function shadowed by an intrinsic')
    print(f'PASS: all {len(names)} user-defined names take priority')


def bits(x):
    return struct.unpack('<Q', struct.pack('<d', x))[0]


def floating(word):
    return struct.unpack('<d', struct.pack('<Q', word))[0]


def cases():
    words = (0, 1, 2, 31, 32, 63, 64, 65, 127, 128, 0x7fffffff, 0x80000000,
             0xffffffff, 0x100000000, 0xfedcba9876543210, 2**53 + 1, 2**53 + 3,
             2**63 - 1, 2**63, 2**63 + 1, MASK - 1, MASK)
    for a in words:
        x = ctypes.c_int64(a).value
        yield 'rtNot', a, 0, ~a
        yield 'rtSext32', a, 0, ctypes.c_int32(a).value
        yield 'rtI2F', a, 0, bits(float(x))
        for b in words:
            shift = b & 63
            yield 'rtAnd', a, b, a & b
            yield 'rtOr', a, b, a | b
            yield 'rtXor', a, b, a ^ b
            yield 'rtShl', a, b, a << shift
            yield 'rtShr', a, b, a >> shift
            yield 'rtSar', a, b, x >> shift
            yield 'rtSlt', a, b, x < ctypes.c_int64(b).value
            yield 'words', a, b, (~x >> shift) ^ ctypes.c_int32(a | b).value

    numbers = (0.0, -0.0, 1.0, -1.0, -2.75, 3.125, floating(1), floating(1 << 52),
               floating(0x7fefffffffffffff), float(-(2**63)), float(2**63 - 1024),
               math.inf, -math.inf, floating(0x7ff8000000000123))
    for x in numbers:
        a = bits(x)
        # Conversion is defined here only for representable signed results.
        if -(2**63) <= x < 2**63:
            yield 'rtF2I', a, 0, int(x)
        for y in numbers:
            b = bits(y)
            yield 'rtFAdd', a, b, bits(x + y)
            yield 'rtFSub', a, b, bits(x - y)
            yield 'rtFMul', a, b, bits(x * y)
            if y != 0.0:
                quotient = x / y
            elif x == 0.0 or math.isnan(x):
                quotient = math.nan
            else:
                quotient = -math.inf if (a ^ b) >> 63 else math.inf
            yield 'rtFDiv', a, b, bits(quotient)
            yield 'rtFLt', a, b, x < y
            yield 'rtFLe', a, b, x <= y
            yield 'rtFEq', a, b, x == y
            yield 'floats', a, b, bits(x * y - (x + y))


def execute(obj, target):
    if target.startswith('macos-'):
        flags = ['-dynamiclib', '-arch', platform.machine()]
    elif target.startswith('windows-'):
        flags = ['-shared', '-Wl,--export-all-symbols']
    else:
        flags = ['-shared']
    lib = obj.with_suffix('.dll' if target.startswith('windows-') else '.so')
    subprocess.run(['cc', *flags, obj, '-o', lib], check=True, timeout=30)
    module = ctypes.CDLL(str(lib))
    try:
        return compare(module.main, obj)
    finally:
        # Windows locks a loaded DLL, which would prevent temporary cleanup.
        if target.startswith('windows-'):
            from _ctypes import FreeLibrary
            FreeLibrary(module._handle)


def compare(run, obj):
    run.argtypes = [ctypes.c_uint64] * 3
    run.restype = ctypes.c_uint64
    indexes = {name: i for i, name in enumerate(EXPRESSIONS)}
    for count, (name, a, b, want) in enumerate(cases(), 1):
        result = run(indexes[name], a, b)
        want &= MASK
        # Arithmetic NaN payloads and signs can differ across architectures.
        if name in ('rtFAdd', 'rtFSub', 'rtFMul', 'rtFDiv', 'floats') and math.isnan(floating(want)):
            if math.isnan(floating(result)):
                continue
        if result != want:
            raise AssertionError(f'{obj.name} {name}({a:#018x}, {b:#018x}) '
                                 f'expected {want:#018x}, got {result:#018x}')
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--compiler', type=Path, default=DEFAULT_FIREC)
    compiler = parser.parse_args().compiler.resolve()
    host = {'Darwin': 'macos', 'Linux': 'linux', 'Windows': 'windows'}[platform.system()]
    arch = {'x86_64': 'x64', 'amd64': 'x64', 'arm64': 'arm64', 'aarch64': 'arm64'}[platform.machine().lower()]
    native = f'{host}-{arch}'
    check_diagnostics(compiler)
    with tempfile.TemporaryDirectory(prefix='fire-intrinsics-') as tmp:
        check_user_functions(compiler, Path(tmp))
        for mode in MODES:
            objects = {t: compile_obj(compiler, Path(tmp), mode[2:], SOURCE, t, [mode])[0]
                       for t in TARGETS}
            count = execute(objects[native], native)
            print(f'{mode}: {len(objects)} object targets, {count} {native} cases passed')


if __name__ == '__main__':
    main()
