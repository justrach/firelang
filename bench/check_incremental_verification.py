#!/usr/bin/env python3
"""Check that the opt-in fresh compilation spots wrong cached results."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from check_proof_cache import ROOT, helper

GOOD = '''def clamp(x: u64) : u64
  ensures result <= 10
:= if x < 10 then x else 10
#eval clamp(3)
'''
BAD = GOOD.replace('x < 10', 'x < 99')
LIBRARY = GOOD.split('#eval')[0] + 'def main(x: u64) : u64 := clamp(x)\n'
VERDICT = 'cache verification failed, compiler verdicts differ'
OBJECT = 'cache verification failed, object differs at byte '


def check(folder):
    kit = folder / 'kit'
    compiler = ROOT / '.fire-build/firec'
    build = helper(kit, compiler)
    for file in ('fire', 'firec'):
        shutil.copy2(ROOT / file, kit / file)
    for sub in ('bootstrap', 'std', 'runtime'):
        shutil.copytree(ROOT / sub, kit / sub)
    proof = build / 'fireproof'
    os.utime(proof, None)
    source = folder / 'sample.fire'
    output = folder / 'sample'

    def run(action, *args, verify=True):
        env = {**os.environ, 'FIRE_CACHE_VERIFY': '1' if verify else '0'}
        return subprocess.run([kit / 'fire', action, '--incremental', source, *args],
                              text=True, capture_output=True, timeout=30, env=env)

    source.write_text(GOOD)
    checked = run('check', '--json')
    assert checked.returncode == 0 and 'cache' in json.loads(checked.stdout), checked
    built = run('build', '-o', output)
    assert built.returncode == 0, built
    executable = output.read_bytes()
    assert run('test').returncode == 0
    source.write_text(LIBRARY)
    library = folder / 'sample.o'
    cross = run('build', '--target', 'linux-x64', '--lib', 'clamp', '-o', library)
    assert cross.returncode == 0 and library.read_bytes().startswith(b'\x7fELF'), cross

    source.write_text(BAD)
    rejected = run('check', '--json')
    plain = run('check', '--json', verify=False)
    assert rejected.returncode == plain.returncode == 1
    assert json.loads(plain.stdout)['diagnostic'] == json.loads(rejected.stdout)['diagnostic']

    # A genuine helper reports each runtime warning once, including on a hit.
    warning = 'firec: not proved, checked while it runs'
    checks = 'def f(x: u64) : u64\n  checks result > 10\n    && result < 20\n:= x\n'
    source.write_text(checks)
    for _ in range(2):
        checked = run('check', '--json')
        data = json.loads(checked.stdout)
        assert checked.returncode == 0 and data['output'].count(warning) == 1 and 'cache' in data, checked
    source.write_text(BAD)

    # The planted helper fault remembers an incorrect answer. A new question
    # still goes to the solver first, so the first ordinary check must fail.
    fault = ('remember(key, answer);', 'remember(key, PROVED);')
    planted = helper(folder / 'planted', compiler, fault)
    shutil.copy2(planted / proof.name, proof)
    os.utime(proof, None)
    assert run('check', verify=False).returncode == 1
    cached = run('check', verify=False)
    assert cached.returncode == 0, cached
    print('With verification off, the deliberately broken helper accepts its cached answer', flush=True)
    for action, args in [('check', ('--json',)), ('build', ('-o', output)), ('test', ())]:
        verified = run(action, *args)
        diagnostic = json.loads(verified.stdout)['diagnostic'] if action == 'check' and verified.returncode else verified.stderr
        assert verified.returncode == 1 and VERDICT in diagnostic, verified
        assert output.read_bytes() == executable

    # Compare a different first byte and a matching object with extra data.
    clean = helper(folder / 'clean', compiler)
    shutil.copy2(clean / proof.name, build / 'clean')
    source.write_text(LIBRARY)
    expected = library.read_bytes()
    for command, offset in [('printf x; exec', 0), ('', len(expected))]:
        proof.write_text('#!/bin/sh\n'
                         f'{command} "${{0%/*}}/clean" "$@" || exit\n'
                         'printf x\n')
        verified = run('build', '--target', 'linux-x64', '--lib', 'clamp', '-o', library)
        assert verified.returncode == 1 and OBJECT + str(offset) in verified.stderr, verified
        assert library.read_bytes() == expected

    # A helper that says something of its own, and one that refuses a right program
    for command, status, expected in [('echo stray', 0, OBJECT + '0'), ('echo "the reason" >&2; false', 1, 'the reason')]:
        proof.write_text(f'#!/bin/sh\ncat > /dev/null\n{command}\n')
        verified = run('check')
        assert verified.returncode == 1 and expected in verified.stderr and 'stray' not in verified.stdout, verified
        assert status == 0 or VERDICT in verified.stderr, verified
    # A helper that loses stderr still returns the right check result.
    source.write_text(checks)
    proof.write_text('#!/bin/sh\nexec "${0%/*}/clean" "$@" 2>/dev/null\n')
    checked = run('check')
    assert checked.returncode == 0 and checked.stderr.count(warning) == 1 and '&& result < 20' in checked.stderr, checked

    # Abnormal termination cannot agree with an ordinary rejection.
    source.write_text(BAD)
    proof.write_text('#!/bin/sh\ncat >/dev/null\nexit 2\n')
    checked = run('check')
    assert checked.returncode == 1 and 'unexpected status (cached 2, fresh 1)' in checked.stderr, checked
    proof.write_text('#!/bin/sh\ncat >/dev/null\nexit 1\n')
    (build / 'firec').write_text('#!/bin/sh\ncat >/dev/null\nkill -TERM "$$"\n')
    checked = run('check')
    assert checked.returncode == 1 and 'unexpected status (cached 1, fresh ' in checked.stderr, checked
    print('PASS: check, build and test verify verdicts, and an object mismatch preserves the old output')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='fire-verify-incremental-') as tmp:
        check(Path(tmp))
