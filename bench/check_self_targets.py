#!/usr/bin/env python3
"""The compiler must compile itself for every target, not only for the machine that builds it.

A function of the compiler can fit on x86-64 and need too much stack on ARM64, where every
expression has a slot of its own. bootstrap/build.sh only notices that on an ARM64 machine.
"""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIREC = ROOT / '.fire-build/firec'
MAGIC = {'linux': b'\x7fELF', 'macos': b'\xcf\xfa\xed\xfe'}


def main():
    parts = sorted((ROOT / 'bootstrap').glob('*.fire'), key=lambda p: p.name.encode())
    source = re.sub(rb'(?m)^[ \t]*--.*\n', b'', b''.join(p.read_bytes() for p in parts))
    for target in ('linux-x64', 'linux-arm64', 'macos-x64', 'macos-arm64', 'windows-x64', 'windows-arm64'):
        r = subprocess.run([FIREC, f'--{target}', '--system'], input=source, capture_output=True)
        assert r.returncode == 0, f'{target}: {r.stderr.decode(errors="replace")[:300]}'
        assert len(r.stdout) > 400_000 and r.stdout.startswith(MAGIC.get(target.split('-')[0], b'')), f'{target}: not an object file'
        print(f'{target} OK, {len(r.stdout)} bytes')


if __name__ == '__main__':
    main()
