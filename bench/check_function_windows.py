#!/usr/bin/env python3
"""Check Windows x64 COFF reuse on Unix, then compare and run that object on Windows."""
import argparse
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile

BUILD = Path(__file__).resolve().parents[1] / '.fire-build'
TARGET = '--windows-x64'
SOURCE = b'''def steady(x: u64) : u64 := Bit.mul(x, 4)
def changed(x: u64) : u64 := Bit.add(x, 1)
def score(x: u64) : u64 := changed(steady(x))
theorem stable() : steady(10) = 40 := by decide
#eval score(10)
#eval steady(10)
'''
EDIT = SOURCE.replace(b'Bit.add(x, 1)', b'Bit.add(x, 2)')


def cross(folder, output):
    from check_proof_cache import helper

    store = helper(folder, BUILD / 'firec')
    command = [store / 'fireproof', store, '--emit', TARGET]

    def compare(phase, source):
        clean = subprocess.check_output([store / 'firec', TARGET], input=source, timeout=30)
        cached = subprocess.run(command, input=source, capture_output=True, timeout=30,
                                env={**os.environ, 'FIRE_CACHE_STATS': '1'})
        print(phase, cached.stderr.decode(errors='replace'), flush=True)
        cached.check_returncode()
        if not clean or cached.stdout != clean:
            raise SystemExit(f'{phase} Windows object differs from a clean cross-build')
        stats = re.search(rb'function cache: hits=(\d+) misses=(\d+)', cached.stderr)
        if not stats:
            raise SystemExit(f'{phase} build gave no function cache statistics')
        return cached.stdout, int(stats[1]), int(stats[2])

    cold, hits, misses = compare('cold', SOURCE)
    if hits or not misses:
        raise SystemExit('expected a cold cache in the new store')
    edited, hits, misses = compare('edited', EDIT)
    if not hits or not misses or edited == cold:
        raise SystemExit('expected reuse and recompilation after the edit')
    warm, hits, misses = compare('warm', EDIT)
    if not hits or misses or warm != edited:
        raise SystemExit('warm build did not reuse the edited functions')
    # Use a separate helper identity and one session for all three edits.
    # Hand its second object to the Windows runner for native verification.
    subprocess.run(['sh', BUILD.parent / 'bootstrap/build-live.sh'], check=True, timeout=60)
    shutil.copy2(BUILD / 'firelive', store / 'firelive')
    sources = (SOURCE, EDIT, EDIT)
    requests = b''.join(struct.pack('<Q', len(src)) + src for src in sources)
    live = subprocess.run([store / 'firelive', store, '--emit', TARGET], input=requests,
                          capture_output=True, timeout=60, env={**os.environ, 'FIRE_CACHE_STATS': '1'})
    print(live.stderr.decode(errors='replace'), flush=True)
    live.check_returncode()
    replies = b''.join(struct.pack('<QQ', 0, len(obj)) + obj for obj in (cold, edited, warm))
    if live.stdout != replies:
        raise SystemExit('resident Windows object differs from a clean cross-build')
    memory = re.findall(rb'resident proofs: hits=(\d+)', live.stderr)
    counts = re.findall(rb'function cache: hits=(\d+) misses=(\d+)', live.stderr)
    if len(memory) != 3 or not int(memory[1]) or len(counts) != 3 or not all(map(int, counts[1])):
        raise SystemExit('resident edit did not reuse proofs and rebuild affected functions')
    if output:
        offset = 16 + len(cold) + 16
        output.write_bytes(live.stdout[offset:offset + len(edited)])


def windows(folder, obj):
    clean = subprocess.check_output([BUILD / 'firec.exe', TARGET], input=EDIT, timeout=30)
    if not clean or obj.read_bytes() != clean:
        raise SystemExit('cached COFF differs from a clean Windows build')
    exe = folder / 'edited.exe'
    subprocess.run(['zig', 'cc', '-target', 'x86_64-windows-gnu', '-s', obj, '-o', exe], check=True)
    result = subprocess.check_output([exe], text=True, timeout=30)
    if result != 'score(10) = 42\nsteady(10) = 40\n':
        raise SystemExit(f'wrong result from the cached Windows object: {result!r}')
    print('Cached COFF matches the Windows compiler byte for byte and runs correctly')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--emit', type=Path, help='save the incrementally edited COFF object')
    action.add_argument('--run', type=Path, help='verify and execute a saved COFF object on Windows')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        if args.run:
            windows(Path(folder), args.run)
        else:
            cross(Path(folder), args.emit)


if __name__ == '__main__':
    main()
