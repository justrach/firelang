#!/usr/bin/env python3
"""Check locations in composed projects and the package proof deadline."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def run(*args, fire=ROOT / 'fire', cwd=None):
    return subprocess.run([fire, *args], cwd=cwd, text=True, capture_output=True, timeout=45)


def project(folder):
    library, app = folder / 'halfkit', folder / 'hello'
    for args in [('pkg', 'init', 'halfkit'), ('-C', library, 'pack'), ('init', app)]:
        result = run(*args, cwd=folder)
        assert result.returncode == 0, result
    (app / 'src/main.fire').write_text('def answer() : u64 := halfkit.half(84)')
    return app, library / 'halfkit-0.1.0.firepkg'


def locations(folder):
    app, package = project(folder)
    added = run('-C', app, 'add', package)
    assert added.returncode == 0, added

    main = app / 'src/main.fire'
    saved = main.read_bytes()
    main.write_bytes(b'-- first\r\n\r\ndef answer() : u64 := missing(84)')
    expected = 'src/main.fire:3:23: unknown function'
    checked = run('-C', app, 'check')
    assert checked.returncode == 1 and expected in checked.stderr, checked
    checked = run('-C', app, 'check', '--json')
    assert checked.returncode == 1 and expected in json.loads(checked.stdout)['diagnostic'], checked

    main.write_bytes(saved)
    (app / 'tests/main.fire').write_text('-- first\ntheorem answer_is_42() : answer() = 43 := by decide\n')
    tested = run('-C', app, 'test')
    assert tested.returncode == 1 and 'tests/main.fire:2:' in tested.stderr, tested
    assert 'testing src/main.fire' in tested.stdout, tested
    print('PASS: main, JSON and test diagnostics use the original source paths and lines')


def timeout(folder):
    app, package = project(folder)
    kit = folder / 'kit'
    build = kit / '.fire-build'
    build.mkdir(parents=True)
    for name in ('fire', 'firec'):
        shutil.copy2(ROOT / name, kit / name)
    shutil.copy2(ROOT / '.fire-build/firepkg', build / 'firepkg')
    shutil.copy2(ROOT / '.fire-build/firec', build / 'real')
    shutil.copytree(ROOT / 'std', kit / 'std')
    slow = build / 'firec'
    slow.write_text('#!/bin/sh\nif [ "$1" = --check ]; then exec sleep 60; fi\nexec "${0%/*}/real" "$@"\n')
    slow.chmod(0o755)
    result = run('-C', app, 'add', package, fire=kit / 'fire')
    assert result.returncode == 1 and 'proof check timed out after 30 seconds' in result.stderr, result
    assert not (app / 'fire.lock').exists()
    print('PASS: a timed-out package check reports its deadline and leaves no lockfile')


def main():
    if os.name != 'posix':
        print('SKIP: project diagnostics use a shell script as a slow compiler')
        return
    if not shutil.which('go') and not (ROOT / '.fire-build/firepkg').exists():
        print('SKIP: project diagnostics need Go or a built firepkg')
        return
    for check in (locations, timeout):
        with tempfile.TemporaryDirectory(prefix='fire-diagnostics-') as folder:
            check(Path(folder))


if __name__ == '__main__':
    main()
