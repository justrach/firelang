#!/usr/bin/env python3
"""printWord returns the word that it printed, wherever the program keeps the result.

    python3 -B bench/check_print_word.py
"""
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PROGRAM = '''def say(x: u64) : u64 uses [Console.Write] := printWord(x)
def print() : u64 uses [Console.Write]
  ensures result = 3
:= say(3)
def two(x: u64) : u64 uses [Console.Write]
  requires x < 1000
:= let a := printWord(x); let b := printWord(x + 1); a * 1000 + b
def pick(x: u64) : u64 uses [Console.Write] := if printWord(x) = x then 1 else 0
def pass(x: u64, y: u64) : u64 uses [Console.Write]
  requires x < 1000 && y < 1000
:= printWord(printWord(x) + printWord(y))
def drops(x: u64) : u64 uses [Console.Write] := let a := printWord(x); x
partial def loop(i: u64, a: u64) : u64 uses [Console.Write]
:= if i = 0 then a else loop(i - 1, (a % 1000) * 7 + printWord(i) % 10)
#eval print()
#eval two(7)
#eval pick(5)
#eval pass(40, 2)
#eval drops(9)
#eval loop(3, 1)
'''
OUTPUT = '3\nprint() = 3\n7\n8\ntwo(7) = 7008\n5\npick(5) = 1\n40\n2\n42\npass(40, 2) = 42\n9\ndrops(9) = 9\n3\n2\n1\nloop(3, 1) = 505\n'


def main():
    system, machine = platform.system(), platform.machine().replace('aarch64', 'arm64')
    targets = [('', [])]  # this machine
    if system == 'Darwin' and machine == 'arm64' and shutil.which('zig'):
        targets.append(('macos-x64', []))
    if system == 'Linux' and machine == 'x86_64' and shutil.which('zig') and shutil.which('qemu-aarch64-static'):
        targets.append(('linux-arm64', ['qemu-aarch64-static']))
    with tempfile.TemporaryDirectory(dir=ROOT / '.fire-build', prefix='print-word-') as tmp:
        source, program = Path(tmp) / 'p.fire', Path(tmp) / 'p'
        source.write_text(PROGRAM)
        for target, run in targets:
            subprocess.run([ROOT / 'firec', 'build', source, '-o', program, *(['--target', target] if target else [])],
                           check=True, capture_output=True)
            got = subprocess.run([*run, program], capture_output=True, text=True).stdout
            assert got == OUTPUT, f'{target or "native"}: {got!r}'
    print('PASS: printWord returns its argument on', ', '.join(t or f'{system} {machine}' for t, _ in targets))


if __name__ == '__main__':
    main()
