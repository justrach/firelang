#!/usr/bin/env python3
"""Check package admission with the standard library and in isolation."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FIRE = ROOT / ('fire.cmd' if os.name == 'nt' else 'fire')


def check(fire, root):
    def run(*args):
        return subprocess.run([fire, *args], cwd=root, text=True, capture_output=True, timeout=90)

    def succeeds(*args):
        result = run(*args)
        assert result.returncode == 0, (args, result.stderr)

    succeeds('pkg', 'init', 'halfkit')
    succeeds('-C', 'halfkit', 'pack')
    first = '../halfkit/halfkit-0.1.0.firepkg'
    manifest = root / 'halfkit/fire.toml'
    manifest.write_text(manifest.read_text().replace('0.1.0', '0.2.0'))
    succeeds('-C', 'halfkit', 'pack')
    second = '../halfkit/halfkit-0.2.0.firepkg'

    succeeds('init', 'hello')
    main = root / 'hello/src/main.fire'
    starter = main.read_text()
    result = run('-C', 'hello', 'add', first)
    failures = [('add', result.stderr)] if result.returncode else []
    if result.returncode:
        # Set up the lock on older compilers too, to exercise verify and replace.
        main.write_text('def answer() : u64 := 42\n')
        succeeds('-C', 'hello', 'add', first)
        main.write_text(starter)
    for args in [('pkg', 'verify'), ('add', second, '--replace')]:
        result = run('-C', 'hello', *args)
        if result.returncode:
            failures.append((' '.join(args), result.stderr))

    library = root / 'halfkit/src/main.fire'
    library.write_text(library.read_text() +
                       '\ndef halfkit.needs_std() : u64 := std.min(1, 2)\n')
    rejected = run('-C', 'halfkit', 'pack')
    assert rejected.returncode and 'unknown function' in rejected.stderr, rejected
    assert not failures, failures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fire', type=Path, default=FIRE)
    args = parser.parse_args()
    fire = args.fire.resolve()
    helper = ROOT / '.fire-build' / ('firepkg.exe' if os.name == 'nt' else 'firepkg')
    if fire == FIRE and not shutil.which('go') and not helper.exists():
        print('SKIP: package checks need Go or a built firepkg')
        return
    with tempfile.TemporaryDirectory(prefix='fire-packages-') as folder:
        check(fire, Path(folder))
    print('PASS: add, verify and replace accept a new project, and a library still stands alone')


if __name__ == '__main__':
    main()
