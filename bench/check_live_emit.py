#!/usr/bin/env python3
"""Check the trusted host's arena lowering against the original accessors."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

from build_edits import ROOT, driver
from check_front_cache import SERIES, dependencies, reuse
from check_resident import session

spec = importlib.util.spec_from_file_location('live_emit', ROOT / 'bootstrap/live/emit.py')
emit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(emit)


def lexical():
    # In system mode a backslash immediately before a quote ends the string.
    keep = (b'let s:="put(1,ce(4)) ce(x)\\";let t:=\'"\';'
            b'capce(x)+ns.ce(x)+eD(tick(x))+ce(init())+Cl(0)+On(1024)+put(0,x)')
    comment = b'-- ce(a) e2(b) put(1,x)'
    head = b'\n'.join(emit.ACCESSORS.values()) + b'\n'
    code = head + b'def main(a,b):=let e:=rtSetRoot(neB(67108864));' + keep
    original = code + b'+ce(4)+e1(a)+' + comment + b'\n'
    lowered = emit.expand(original)
    assert keep in lowered and comment in lowered and lowered.startswith(head)
    assert b'rtLoad(rtRoot()+32)' in lowered and b'a+1>=8388608' in lowered
    assert emit.expand(code + b' ' * (emit.MAX_SOURCE-len(code)-6) + b'+ce(1)') == (
        code + b' ' * (emit.MAX_SOURCE-len(code)-6) + b'+ce(1)')
    for changed in (original.replace(b'ce(a+1)', b'ce(a+2)', 1),
                    original + b'def reset():=rtSetRoot (0)\n'):
        try:
            emit.expand(changed)
        except ValueError:
            continue
        raise AssertionError('expected altered accessor or arena initialization to fail closed')


def probe(work):
    # The read indexes come from argv, including the boundary and u64 wrap.
    # Incrementing a slot counts evaluation of a nontrivial argument.
    choices = [f'if j={i} then {op.decode()}(v)else ' for i, op in enumerate(emit.FIELDS)]
    source = work / 'probe.fire'
    source.write_text('''
def tick():=put(541,ce(541)+1)
def probe(j,v):=''' + ''.join(choices) + '''if j=98 then put(0,v)else put(8388608,v)
def main(a,b):=
let e:=rtSetRoot(neB(67108864));
let j:=sys_strtoull(rtLoad(b+8),0,10);let v:=sys_strtoull(rtLoad(b+16),0,10);
let c:=put(8388607,73)+put(541,43)+put(540,tick())+put(542,ce(tick()));
let h:=Cl(543)+On(544)+put(545,probe(j,v));
let f:=sys_write(1,rtRoot()+4320,48);0
''')
    boot = ROOT / 'bootstrap'
    plain = subprocess.check_output(['awk', '-f', boot / 'try/shake.awk', source, *sorted(boot.glob('*.fire'))])
    lowered = emit.expand(plain)
    assert b'put(540,tick())' not in lowered and b'ce(tick())' in lowered
    exes = []
    for number, body in enumerate((plain, lowered)):
        obj = work / f'host{number}.o'
        obj.write_bytes(subprocess.check_output([ROOT / '.fire-build/firec', '--system'], input=body, timeout=30))
        exe = work / f'host{number}'
        subprocess.run([os.environ.get('CC', 'cc'), obj, '-o', exe], check=True, timeout=30)
        exes.append(exe)

    def compare(j, v, ok):
        results = []
        for exe in exes:
            proc = subprocess.run([exe, str(j), str(v)], capture_output=True, timeout=10)
            results.append((proc.returncode, proc.stdout, proc.stderr))
        assert results[0] == results[1], (j, v, results)
        code, out, diag = results[0]
        if ok:
            assert code == 0 and not diag and len(out) == 48
            assert [int.from_bytes(out[x:x+8], 'little') for x in range(0, 40, 8)] == [44,45,0,0,1]
        else:
            assert code == 1 and b'invalid arena' in diag, (j, v, results)

    for j, offset in enumerate(emit.FIELDS.values()):
        compare(j, 8388607-offset, True)
        compare(j, 8388608-offset, False)
        if offset:
            compare(j, (1 << 64)-offset, True)
    compare(98, 0, False)
    compare(99, 0, False)


def main():
    if sys.platform not in ('darwin', 'linux'):
        print('SKIP resident host requires a POSIX compiler')
        return
    lexical()
    with tempfile.TemporaryDirectory(prefix='fire-arena-') as tmp, patch.dict(os.environ, FIRE_CACHE_VERIFY='1'):
        work = Path(tmp)
        probe(work)
        fire = driver(ROOT, work / 'tree')
        (fire.parent / 'bootstrap/live/tune_arena.fire').touch()
        for target in ('macos-arm64', 'linux-x64', 'windows-x64'):
            with session(fire, 'build', 4, SERIES, '--target', target, library=True) as edit:
                reuse(edit)
                dependencies(edit)
    print('Resident arena byte, boundary, diagnostic and dependency checks passed.')


if __name__ == '__main__':
    main()
