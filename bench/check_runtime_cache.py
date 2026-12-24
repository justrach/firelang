#!/usr/bin/env python3
"""Check that Linux builds reuse compiled C runtimes without changing a program.

bootstrap/link.sh keeps the objects of runtime/*.c in .fire-build/cache. In a
copy of the tree this check builds the same programs without the cache, with an
empty one and with a full one, and compares the executables. Then it edits a
runtime source, damages an object and loosens the permissions of the directory.
The next build must compile again. Run it after bootstrap/build.sh.
"""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
IO = 'catch Io.Denied then 0 catch Io.Invalid then 0 catch Io.Failure then 0'
PROGRAMS = {
    'scalar': 'partial def main() : u64 := 42\n',
    'heap': 'def f(x: u64) : u64 := Bit.mul(x, x)\n'
            'def main() : u64 := let b := parMapInPlace(buffer(5000), f); let c := get(b, 9); if c = 0 then 42 else 7\n',
    'io': 'def f(x: u64) : u64 := Bit.mul(x, x)\n'
          'partial def main() : u64 uses [Io] := let c := parMapInPlace(buffer(5000), f); let b := byteBufPush(byteBuf(0), 65); '
          f'let w := try Io.write(Io.stdout, byteBufBytes(b)) {IO}; if get(c, 9) = 0 then 42 else 7\n',
    'float': 'partial def main() : u64 := if Float.cmp(Float.sqrt(Float.fromU64(1764)), Float.fromU64(42)) = 1 then 42 else 7\n',
}


def main():
    if not sys.platform.startswith('linux'):
        print('SKIP: only Linux builds use this cache')
        return
    failed = []
    with tempfile.TemporaryDirectory(prefix='fire-cache-') as tmp:
        tree, out, log = Path(tmp) / 'a tree', Path(tmp) / 'out', Path(tmp) / 'log'
        for name in ('bootstrap', 'runtime', 'std'):
            shutil.copytree(ROOT / name, tree / name)
        shutil.copy(ROOT / 'firec', tree / 'firec')
        shutil.copy(ROOT / 'VERSION', tree / 'VERSION')
        (tree / '.fire-build').mkdir()
        shutil.copy(ROOT / '.fire-build/firec', tree / '.fire-build/firec')
        out.mkdir()
        cache = tree / '.fire-build/cache'
        # A C compiler that records the runtime sources it is given.
        real = os.environ.get('CC') or 'cc'
        wrapper = Path(tmp) / 'cc'
        wrapper.write_text(f'#!/bin/sh\nfor a do case $a in *.c) echo "${{a##*/}}" >> "{log}" ;; esac; done\nexec {real} "$@"\n')
        wrapper.chmod(0o755)
        for name, text in PROGRAMS.items():
            (out / f'{name}.fire').write_text(text)

        def build(name, profile='--release', use=True, exe=None):
            exe = exe or out / name
            r = subprocess.run(['sh', str(tree / 'firec'), 'build', profile, str(out / f'{name}.fire'), '-o', str(exe)], capture_output=True, text=True,
                               env={**os.environ, 'CC': str(wrapper), 'FIRE_CACHE': '1' if use else '0'})
            return r.returncode, r.stderr, exe.read_bytes() if r.returncode == 0 else b''

        def compiled(*args, **kw):
            log.write_text('')
            return build(*args, **kw), sorted(log.read_text().split())

        def expect(what, got, want):
            if got != want:
                failed.append(f'{what}: got {got}, want {want}')

        sources = {}
        for name in PROGRAMS:
            for profile in ('--release', '--fast', '--small', '--profile=dev'):
                profile = profile if profile != '--profile=dev' else '-r'
                (plain, all_sources) = compiled(name, profile, use=False)
                if plain[0]:
                    failed.append(f'{name} does not build: {plain[1]}')
                    continue
                sources[name] = all_sources
                (cold, _), (warm, again) = compiled(name, profile), compiled(name, profile)
                expect(f'{name} {profile} from an empty cache is the same program', cold == plain, True)
                expect(f'{name} {profile} from a full cache is the same program', warm == plain, True)
                expect(f'{name} {profile} compiles from a full cache', again, [])
            expect(f'{name} exits with', subprocess.run([str(out / name)], stdout=subprocess.DEVNULL).returncode, 42)
        print('sources compiled without the cache:', sources, flush=True)
        if len(sources.get('io', [])) < 2:
            failed.append('the io program needs no runtime, so this check shows nothing')

        want = build('io')
        for path in cache.glob('*.o'):
            data = bytearray(path.read_bytes())
            data[len(data) // 2] ^= 1
            path.write_bytes(data)
        damaged, again = compiled('io')
        expect('a damaged object is compiled again', (damaged == want, again), (True, sources['io']))
        for path in cache.glob('*.ok'):
            path.write_text('')
        expect('objects without digests are compiled again', compiled('io')[1], sources['io'])

        header = tree / 'runtime/os.h'
        header.write_text(header.read_text() + '\n/* edited */\n')
        expect('an edited header compiles again', compiled('io')[1], sources['io'])
        source = tree / 'runtime/os.c'
        good = source.read_text()
        source.write_text(good + '\nint edited(void) { return 1; }\n')
        expect('an edited source compiles again', compiled('io')[1], sources['io'])
        source.write_text(good + '\nthis is not C\n')
        (code, error, _), _ = compiled('io')
        if not code or 'os.c' not in error:
            failed.append(f'an error in a runtime source is not reported: {code} {error[:200]}')
        source.write_text(good)

        cache.chmod(0o755)
        expect('a directory open to others is not used', compiled('io')[1], sources['io'])
        cache.chmod(0o700)
        cache.rename(out / 'elsewhere')
        cache.symlink_to(out / 'elsewhere')
        expect('a symbolic link is not used', compiled('io')[1], sources['io'])
        cache.unlink()

        with ThreadPoolExecutor(6) as pool:
            results = list(pool.map(lambda i: build('io', exe=out / f'io-{i}'), range(6)))
        expect('six builds at once on an empty cache', {r[0] for r in results}, {0})
        expect('they build the same program', len({r[2] for r in results}), 1)
        expect('left-over directories', [p.name for p in cache.iterdir() if p.is_dir()], [])
    for f in failed[:8]:
        print('FAIL:', f)
    if failed:
        raise SystemExit(f'FAIL: {len(failed)} problems')
    print('PASS: cached runtimes build the same programs')


if __name__ == '__main__':
    main()
