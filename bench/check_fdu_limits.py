#!/usr/bin/env python3
"""Build fdu with very small shared areas and run the thread cases of bench/dropin/test_fdu.py on it.

The queue, the table of claimed directories, the room for results, the number of held directories and
the depth limit are too large to overflow in a test. With the small ones below, nearly every
parallel run hits several of them, and the output still has to be that of `-j 1` and of GNU du."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'examples/tools/pure/fdu.fire'
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / 'bench/dropin'))
import test_fdu


def small_limits(source, queue, table, room, take, part, whole, held, depth, spins, start):
    """The source with other limits. Sizes are in words: `room` is what all results have, and a worker takes `take`
    of it at a time. `part` and `whole` count names, and `part` divides 100000."""
    table_at = 64 + queue
    workers_at = table_at + table
    blocks_at = workers_at + 16 * 1024
    for old, new, count in (
        ('def queueEnd() : u64 := 524352', f'def queueEnd() : u64 := {table_at}', 1),
        ('def workersAt() : u64 := 1048640', f'def workersAt() : u64 := {workers_at}', 1),
        ('let own := 1048640 + me * 16', f'let own := {workers_at} + me * 16', 1),
        ('def blocksAt() : u64 := 1065024', f'def blocksAt() : u64 := {blocks_at}', 1),
        ('def roomWords() : u64 := 8388608', f'def roomWords() : u64 := {blocks_at + room}', 1),
        ('if n > 1024 then reserveShared(c, n)', f'if n > {take // 2} then reserveShared(c, n)', 1),
        ('else reserveShared(c, 2048)', f'else reserveShared(c, {take})', 1),
        ('if n <= left then left else 2048, n', f'if n <= left then left else {take}, n', 1),
        ('524352 + Bit.and(slot, 524287)', f'{table_at} + Bit.and(slot, {table - 1})', 1),
        ('requires len(c) > 1048640', f'requires len(c) > {workers_at}', 2),
        ('requires len(c) > 1065024', f'requires len(c) > {blocks_at}', 5),
        ('requires len(c) >= 8388608', f'requires len(c) >= {blocks_at + 1}', 1),
        ('if len(b4) < 8388608 then', f'if len(b4) < {blocks_at + 1} then', 1),
        ('def partNames() : u64 := 50 ', f'def partNames() : u64 := {part} ', 1),
        ('got > 300', f'got > {whole}', 1),
        ('atomicAdd(c, hHeld(), 1) < atomicLoad(c, hMayHold())', f'atomicAdd(c, hHeld(), 1) < {held}', 1),
        ('if depth > 1000 then 0', f'if depth > {depth} then 0', 1),
        ('def spinTries() : u64 := 1000', f'def spinTries() : u64 := {spins}', 1),
        ('waiting >= 2 && Bit.add(waiting, word(arena, aScans() * 8)) >= 32', f'waiting >= {start}', 1),
        ('word(arena, aWaiting() * 8)) >= 64', f'word(arena, aWaiting() * 8)) >= {start}', 1),
    ):
        if source.count(old) != count:
            raise SystemExit(f'check_fdu_limits: {old!r} is not in {SOURCE.name} {count} times; update this check')
        source = source.replace(old, new)
    return source


VARIANTS = {
    'little room, long queue': dict(queue=4096, table=4096, room=32000, take=512, part=10, whole=30, held=5, depth=1000, spins=0, start=2),
    'everything small': dict(queue=40, table=32, room=1400, take=128, part=10, whole=30, held=3, depth=6, spins=3, start=2),
}


def main():
    if not sys.platform.startswith(('linux', 'darwin')):
        print('SKIP: fdu needs Linux or macOS')
        return
    gnu_du = test_fdu.find_gnu_du(test_fdu.find_ref_du())
    source = SOURCE.read_text()
    with tempfile.TemporaryDirectory() as tmp:
        for name, limits in VARIANTS.items():
            top = Path(tmp) / name.replace(' ', '-').replace(',', '')
            (top / 'work').mkdir(parents=True)
            top.chmod(0o755)
            Path(tmp).chmod(0o755)
            (top / 'fdu.fire').write_text(small_limits(source, **limits))
            built = subprocess.run([ROOT / 'firec', 'build', '--release', top / 'fdu.fire', '-o', top / 'fdu'],
                                   cwd=ROOT, capture_output=True, text=True)
            if built.returncode:
                raise SystemExit(f'check_fdu_limits: {name}: {built.stderr or built.stdout}')
            passed = test_fdu.run_thread_cases(top / 'fdu', gnu_du, top / 'work', test_fdu.make_env(top))
            shutil.rmtree(top)
            print(f'{name}: {passed} checks passed')
    print('PASS: fdu gives the same output when its shared areas overflow')


if __name__ == '__main__':
    main()
