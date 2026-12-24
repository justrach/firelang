#!/usr/bin/env python3
"""Check examples/parallel_walk.fire: with any thread count its sorted output is
byte-identical to the host's `find`, on trees that stress the shared stack."""
from pathlib import Path
import os
import platform
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / 'examples/parallel_walk.fire'
THREADS = (1, 2, 3, 4, 8, 32)


def make_trees(top):
    """One mixed tree, one very wide, one very deep and one empty directory."""
    mixed = top / 'mixed'
    for i in range(40):
        d = mixed / f'd{i % 7}' / f'sub dir {i}' / ('x' * (i * 5 + 1))
        d.mkdir(parents=True)
        for j in range(i % 9):
            (d / f'{"." * (j % 3)}file-{j}').write_bytes(b'x' * j)
    (mixed / '...').mkdir()
    (mixed / '..hidden').mkdir()
    (mixed / 'new\nline').mkdir()
    (mixed / 'new\nline' / 'tab\tand\\slash').touch()
    with open(os.fsencode(mixed) + b'/not-utf8-\xff\xfe' if platform.system() == 'Linux' else mixed / 'ascii', 'wb'):
        pass
    (mixed / 'loop').symlink_to('.')
    (mixed / 'gone').symlink_to('/nonexistent')
    (mixed / 'to-dir').symlink_to('d1')
    os.mkfifo(mixed / 'fifo')
    os.link(mixed / 'd1' / 'sub dir 1' / 'xxxxxx' / 'file-0', mixed / 'hardlink')
    for i in range(3000):
        (top / 'wide' / f'{i}').mkdir(parents=True)
    deep = top / 'deep'
    for i in range(60):
        deep = deep / f'level-{i:03}'
    deep.mkdir(parents=True)
    (top / 'empty').mkdir()
    return [mixed, top / 'wide', top / 'deep', top / 'empty', str(mixed) + '/', mixed / 'fifo']


def sorted_lines(command):
    done = subprocess.run([str(part) for part in command], capture_output=True, timeout=120)
    assert done.returncode in (0, 1) and not done.stderr, (command, done.returncode, done.stderr)
    return done.returncode, sorted(done.stdout.split(b'\n'))


def builds(work):
    exe = work / 'walk'
    subprocess.run([str(ROOT / 'firec'), 'build', str(EXAMPLE), '-o', str(exe)], check=True, capture_output=True)
    yield 'native', [exe]
    cross, qemu = shutil.which('aarch64-linux-gnu-gcc'), shutil.which('qemu-aarch64-static') or shutil.which('qemu-aarch64')
    if platform.machine() == 'x86_64' and cross and qemu:
        obj, arm = work / 'walk-arm64.o', work / 'walk-arm64'
        with open(EXAMPLE, 'rb') as src:
            obj.write_bytes(subprocess.run([str(ROOT / '.fire-build/firec'), '--linux-arm64'], stdin=src,
                                           capture_output=True, check=True).stdout)
        subprocess.run([cross, '-static', '-O2', str(obj), str(ROOT / 'runtime/heap.c'), str(ROOT / 'runtime/os.c'),
                        '-pthread', '-o', str(arm)], check=True)
        yield 'linux-arm64', [qemu, arm]


def main():
    with tempfile.TemporaryDirectory(prefix='fire-walk-') as td:
        trees = make_trees(Path(td) / 'trees')
        names = []
        for name, command in builds(Path(td)):
            names.append(name)
            for tree in trees:
                want = sorted_lines(['find', tree])[1]
                for threads in THREADS:
                    for _ in range(3):
                        code, got = sorted_lines([*command, threads, tree])
                        assert got == want, f'{name}, {threads} threads: {tree} differs from find'
                        assert code == (1 if tree == trees[-1] else 0), (name, threads, tree, code)
    print(f'PASS: parallel walk equals find on {len(trees)} trees with {THREADS} threads on {", ".join(names)}')


if __name__ == '__main__':
    main()
