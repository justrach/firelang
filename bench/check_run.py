#!/usr/bin/env python3
"""Check `fire run`, which starts small programs from memory (macOS ARM64).

`fire run --release` always links an executable, so each program runs both ways
and has to match: output, errors, exit status and signals. Programs that need
more than the standard runtimes must be declined and still work, and without a
helper every program must link. A damaged object must be declined, or run as
before if the loader has no use for the damaged field. Each planted fault in
the loader must fail, which shows that these checks can.
"""
from __future__ import annotations

import os
import platform
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

OUT = '''def out(s: Bytes) : u64 uses [Io] :=
  let w := try Io.write(Io.stdout, s) catch Io.Denied then 0 catch Io.Invalid then 0 catch Io.Failure then 0;
  0
'''
DEEP = '''partial def sum(n: u64) : u64 := if n = 0 then 0 else Bit.add(1, sum(n - 1))
'''
# Name, source, started from memory?
PROGRAMS = [
    ('constant', 'def f(x: u64) : u64 := if x < 9 then x * x else 0\n#eval f(7)\n#eval f(8) = 64\n', True),
    ('standard library', '#eval std.max(7, 42)\n', True),
    ('long output', 'def f(x: u64) : u64 := if x < 9999 then x * 3 else 0\n' + ''.join(f'#eval f({i})\n' for i in range(400)), True),
    ('buffers', (ROOT / 'examples/ownership.fire').read_text(), True),
    ('threads', (ROOT / 'examples/atomics.fire').read_text(), True),
    ('failed allocation', 'def f(n: u64) : u64 := let b := buffer(n); len(b)\n#eval f(2_000_000_000_000_000_000)\n#eval f(9_000_000_000_000_000_000)\n', True),
    ('arguments', OUT + 'def main() : u64 uses [Cli, Io] :=\n  let a := out(lit("one\\n"));\n  if Cli.argc() = 1 then 41 else 9\n', True),
    ('exit status', OUT + 'def main() : u64 uses [Cli, Io] :=\n  let a := out(lit("bye\\n"));\n  Cli.exit(7)\n', True),
    ('deep recursion', DEEP + '#eval sum(100000)\n', True),
    ('stack overflow', DEEP + '#eval sum(1000000000)\n', True),
    ('big numbers', (ROOT / 'examples/factorial.fire').read_text(), False),
    ('numeric maps', (ROOT / 'examples/parallel.fire').read_text(), False),
    ('rejected proof', 'def f(x: u64) : u64 := x + 1\n#eval f(1)\n', None),
]

FAULTS = [
    ('start with a missing symbol', 'if (!target) { bad = 1; break; }', 'if (!target) target = (void *)getpid;'),
    ('keep the object', '|| unlink(argv[1])', ''),
    ('call one instruction late', '((target - (int64_t)place) >> 2)', '((target + 4 - (int64_t)place) >> 2)'),
    ('pass a stray argument', 'program(1, (char *[]){argv[2], NULL})', 'program(2, (char *[]){argv[2], argv[1], NULL})'),
    ('lose the exit status', 'return program(1, (char *[]){argv[2], NULL});', 'program(1, (char *[]){argv[2], NULL}); return 0;'),
    ('trust sizes in the file', '|| count > (size - offset) / width', ''),
]


def make_root(work: Path, name: str, loader: str) -> Path:
    """A private checkout, so faults never reach the real helper."""
    root = work / name
    (root / '.fire-build').mkdir(parents=True)
    (root / 'tmp').mkdir()
    (root / 'bootstrap').mkdir()
    shutil.copy2(ROOT / 'firec', root / 'firec')
    for item in (ROOT / 'bootstrap').iterdir():
        if item.name != 'run.c':
            (root / 'bootstrap' / item.name).symlink_to(item)
    (root / 'bootstrap/run.c').write_text(loader)
    for item in ('runtime', 'std', 'bench', 'VERSION'):
        (root / item).symlink_to(ROOT / item)
    (root / '.fire-build/firec').symlink_to(ROOT / '.fire-build/firec')
    return root


def fire(root: Path, *args: str) -> tuple[int, str, str]:
    env = {**os.environ, 'TMPDIR': str(root / 'tmp')}
    r = subprocess.run([str(root / 'firec'), 'run', *args], capture_output=True, text=True, env=env, timeout=60)
    # When a signal kills the program, the shell quotes its own command, which
    # differs. Only the signal and the status have to match.
    error = re.sub(r'\S*firec: line \d+: +\d+ ', 'shell: ', re.sub(r'ld: warning: .*\n', '', r.stderr))
    error = re.sub(r'(shell: [A-Za-z ]+: \d+).*', r'\1', error)
    return r.returncode, r.stdout, error


def compare(root: Path) -> None:
    def one(item):
        name, source, _ = item
        path = root / (name.replace(' ', '-') + '.fire')
        path.write_text(source)
        return name, fire(root, str(path)), fire(root, '--release', str(path))
    fire(root, str(write(root / 'warm.fire', PROGRAMS[0][1])))  # Builds the helper once.
    with ThreadPoolExecutor(3) as pool:
        for name, memory, linked in pool.map(one, PROGRAMS):
            assert memory == linked, f'{name}: from memory {memory!r:.300}, linked {linked!r:.300}'
    left = list((root / 'tmp').iterdir())
    assert not left, f'temporary files left: {left}'


def check_first_runs(root: Path) -> None:
    """Runs that all find no helper, or an old one, must all work."""
    helper = root / '.fire-build/firerun'
    path = write(root / 'first.fire', 'def f(x: u64) : u64 := x / 2\n#eval f(9)\n')
    for stale in (False, True):
        if stale:
            helper.write_text('#!/bin/sh\necho old helper\n')
            helper.chmod(0o755)
            os.utime(helper, (1, 1))
        with ThreadPoolExecutor(4) as pool:
            runs = list(pool.map(lambda _: fire(root, str(path)), range(4)))
        assert runs == [(0, 'f(9) = 4\n', '')] * 4, runs
        assert sorted(p.name for p in (root / '.fire-build').iterdir()) == ['firec', 'firerun']


def write(path: Path, text: str) -> Path:
    path.write_text(text)
    return path


def compile_object(source: str) -> bytes:
    program = source.encode() + b'\n#std\n' + (ROOT / 'std/std.fire').read_bytes()
    return subprocess.run([str(ROOT / '.fire-build/firec')], input=program, capture_output=True, check=True).stdout


def start(root: Path, name: str, data: bytes) -> tuple[int, bytes, bool]:
    path = root / f'{name}.o'
    path.write_bytes(data)
    r = subprocess.run([str(root / '.fire-build/firerun'), str(path), 'program'], capture_output=True, timeout=30)
    kept = path.exists()
    path.unlink(missing_ok=True)
    return r.returncode, r.stdout, kept


def check_objects(root: Path) -> int:
    for name, source, runs in PROGRAMS:
        if runs is None:
            continue
        data = compile_object(source)  # Two equal compiler errors would prove nothing.
        if name != 'stack overflow':
            code, out, kept = start(root, 'which', data)
            assert kept != runs, f'{name}: expected {"a start from memory" if runs else "a decline"}'
            assert runs or (code, out) == (2, b''), f'{name}: declined with exit {code}, output {out!r}'

    damaged = 0
    for name in ('constant', 'buffers'):
        data = compile_object(next(s for n, s, _ in PROGRAMS if n == name))
        good = start(root, 'good', data)
        section = 32 + 72  # After the file header and the only segment command.
        size, = struct.unpack_from('<Q', data, section + 40)
        code_at, = struct.unpack_from('<I', data, section + 48)
        code_end = code_at + size
        cases = [data[:n] for n in range(0, len(data), 1 if len(data) < 700 else 3)]
        for at in range(0, len(data) - 3, 4):
            if not code_at <= at < code_end:
                cases += [data[:at] + struct.pack('<I', v) + data[at + 4:] for v in (0xffffffff, 0x7ffffff0)]
        def one(item):
            return item[0], start(root, f'bad{item[0]}', item[1])
        with ThreadPoolExecutor(4) as pool:
            for k, got in pool.map(one, enumerate(cases)):
                # A changed field that the loader has no use for may still run.
                assert got == good or (got[0], got[1], got[2]) == (2, b'', True), f'{name}: damaged object {k} gave {got!r:.200}'
        damaged += len(cases)
    return damaged


def main() -> int:
    if (platform.system(), platform.machine()) != ('Darwin', 'arm64'):
        print('SKIP: fire run links on this host')
        return 0
    source = (ROOT / 'bootstrap/run.c').read_text()
    with tempfile.TemporaryDirectory(prefix='fire-run-') as td:
        work = Path(td)
        compare(make_root(work, 'unbuildable', '#error "no helper"\n'))
        # A host can refuse executable mappings. A decline must leave the
        # checked object available to the normal linker.
        permission = 'mprotect(memory, total, PROT_READ | PROT_EXEC)'
        assert source.count(permission) == 1
        denied = make_root(work, 'denied', source.replace(permission, '-1'))
        compare(denied)
        assert start(denied, 'declined', compile_object(PROGRAMS[0][1])) == (2, b'', True)
        locked = make_root(work, 'readonly', source)
        (locked / '.fire-build').chmod(0o555)
        compare(locked)
        assert not (locked / '.fire-build/firerun').exists()
        (locked / '.fire-build').chmod(0o755)
        root = make_root(work, 'plain', source)
        check_first_runs(root)
        compare(root)
        damaged = check_objects(root)

        def plant(item):
            k, (name, old, new) = item
            assert source.count(old) == 1, f'{name}: the planted fault no longer applies'
            root = make_root(work, f'fault{k}', source.replace(old, new))
            try:
                compare(root)
                check_objects(root)
            except AssertionError as error:
                return name, str(error)
            raise AssertionError(f'planted fault survived: {name}')

        with ThreadPoolExecutor(2) as pool:
            for name, how in pool.map(plant, enumerate(FAULTS)):
                print(f'  caught "{name}": {how[:120]}')
    print(f'PASS: {len(PROGRAMS)} programs match a linked run, {damaged:,} damaged objects handled, {len(FAULTS)} planted faults caught')
    return 0


if __name__ == '__main__':
    sys.exit(main())
