#!/usr/bin/env python3
"""Check that builds reuse the proved Files and codec runtimes, and only then.

Files.*, Store.crc32 and similar calls link checked Fire code. Proving it takes
seconds, so tools-runtime.sh and sys-codec-runtime.sh keep the finished archive
in .fire-build/cache. In a copy of the tree this check records which code the
compiler has to prove. A second build must prove nothing and give the same
program. A changed source, script, compiler or option, a damaged archive and an
unsafe directory must all prove it again, and code that fails its proof must
never be kept. It then breaks the cache in several ways and must notice each.
Run it after bootstrap/build.sh.
"""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CATCH = 'catch Files.Missing then 1 catch Files.Denied then 2 catch Files.Invalid then 3 catch Files.Failure then 4'
FNV = 14695981039346656037
for byte in b'fire':
    FNV = (FNV ^ byte) * 1099511628211 % 2**64
PROGRAMS = {
    'files': ('def go() : u64 uses [Files.Read] := let p := bytes("rows.txt"); let w := bytes("ring");\n'
              f'  try Files.countLines(borrow(p), borrow(w)) {CATCH}\n#eval go()\n', 'go() = 2\n'),
    'codec': ('def go() : u64 uses [Store] := Store.fnv1a64(Store.lit("fire"), 0, 4) % 1000\n#eval go()\n', f'go() = {FNV % 1000}\n'),
    'other': ('def go() : u64 uses [Store] := Store.crc32(Store.lit("123456789"), 0, 9)\n#eval go()\n', 'go() = 3421780262\n'),
}
# Only these codecs, so that the check does not spend its time on the others.
CODECS = [('partial def crcByte', 'partial def adlerLoop'), ('partial def fnvMul', 'partial def codecF32ToF16')]
# Each of these must make the checks below fail.
FAULTS = [
    ('ignore the sources', 'build-cache.sh', '"$root/bootstrap/build-cache.sh" "$@")', '"$root/bootstrap/build-cache.sh")'),
    ('ignore the options', 'build-cache.sh', "printf '%s\\n' \"$words\" ", "printf '%s\\n' "),
    ('ignore the compiler', 'build-cache.sh', 'library_digest "$compiler" ', 'library_digest '),
    ('trust a damaged archive', 'build-cache.sh', '[ "$(library_digest < "$1")" = "$(cat "$library.sha256")" ]', 'true'),
    ('ignore a failed proof', 'sys-codec-runtime.sh', 'wait "$pid" || failed=1', 'wait "$pid" || :'),
    ('never keep anything', 'build-cache.sh', '    [ -n "$library" ] || return 0\n', '    return 0\n'),
]


class Tree:
    def __init__(self, base, name, fault=None):
        self.top = base / name
        self.root, self.log = self.top / 'a tree', self.top / 'log'
        for part in ('bootstrap', 'runtime', 'std', 'examples/tools/core'):
            shutil.copytree(ROOT / part, self.root / part)
        for part in ('firec', 'VERSION'):
            shutil.copy(ROOT / part, self.root / part)
        if fault:
            path = self.root / 'bootstrap' / fault[0]
            text = path.read_text()
            assert text.count(fault[1]) == 1, f'the planted fault no longer applies: {fault[1]}'
            path.write_text(text.replace(fault[1], fault[2]))
        self.codec = self.root / 'runtime/sys_codec.fire'
        text = self.codec.read_text()
        self.codec.write_text(''.join(text[text.index(a):text.index(b)] for a, b in CODECS))
        build = self.root / '.fire-build'
        build.mkdir()
        self.cache = build / 'cache'
        self.compiler = build / 'firec'
        self.compiler.write_text(f"""#!/bin/sh
last=
for word do
    if [ "$last" = --lib ]; then
        echo "$word" >> "{self.log}"
        if [ "$word" = fire_codec_fnv1a64 ] && [ "${{FIRE_TEST_CODEC_LATE_FAILURE:-}}" = 1 ]; then
            "{ROOT}/.fire-build/firec" "$@" || exit 1
            echo 'test codec failed after writing its object' >&2
            exit 1
        fi
    fi
    last=$word
done
exec "{ROOT}/.fire-build/firec" "$@"
""")
        self.compiler.chmod(0o755)
        (self.top / 'rows.txt').write_text('a ring\nno\nring ring\n')
        for name, (text, _) in PROGRAMS.items():
            (self.top / f'{name}.fire').write_text(text)

    def build(self, name, exe=None, **env):
        """Returns exit status, errors, the program and the code that was proved for it."""
        exe = exe or self.top / name
        self.log.write_text('')
        exe.unlink(missing_ok=True)
        r = subprocess.run(['/bin/sh', str(self.root / 'firec'), 'build', '--release', str(self.top / f'{name}.fire'), '-o', str(exe)],
                           capture_output=True, text=True, env={**os.environ, **env})
        out = subprocess.run([str(exe)], cwd=self.top, capture_output=True, text=True).stdout if r.returncode == 0 else ''
        return r.returncode, r.stderr, out, sorted(self.log.read_text().split())

    def kept(self):
        return sorted(p.name for p in self.cache.glob('*-library.a')) if self.cache.is_dir() else []


def check(tree, programs):
    def expect(what, got, want):
        if got != want:
            raise AssertionError(f'{what}: got {got!r}, want {want!r}')

    proved = {}
    for name in programs:
        answer = PROGRAMS[name][1]
        code, error, out, names = tree.build(name, FIRE_CACHE='0')
        expect(f'{name}: exit status {error[-300:]}', code, 0)
        expect(f'{name}: proves something', bool(names), True)
        expect(f'{name}: answer', out, answer)
        expect(f'{name}: kept with FIRE_CACHE=0', tree.kept(), [])
        proved[name] = (names, out)
    for name, (names, out) in proved.items():
        expect(f'{name}: first build', tree.build(name)[2:], (out, names))
        expect(f'{name}: second build', tree.build(name)[2:], (out, []))
        expect(f'{name}: FIRE_CACHE=0 proves again', tree.build(name, FIRE_CACHE='0')[2:], (out, names))
    expect('one archive for each program', len(tree.kept()), len(programs))

    core = tree.root / 'examples/tools/core'
    for name, path in (('files', core / 'bytes.fire'), ('files', core / 'tools_os.c'), ('files', tree.root / 'bootstrap/tools-runtime.sh'),
                       ('codec', tree.codec), ('codec', tree.root / 'runtime/sys_codec_abi.c'), ('codec', tree.root / 'bootstrap/sys-codec-runtime.sh'),
                       ('codec', tree.root / 'runtime/heap.h'), ('codec', tree.compiler)):
        if name not in programs:
            continue
        names, out = proved[name]
        path.write_text(path.read_text() + ('\n-- edited\n' if path.suffix == '.fire' else '\n// edited\n' if path.suffix in ('.c', '.h') else '\n# edited\n'))
        expect(f'{path.name} edited', tree.build(name)[2:], (out, names))
        expect(f'{path.name} edited, second build', tree.build(name)[2:], (out, []))

    names, out = proved['codec']
    # A real proof failure can leave an empty object. Some archivers then
    # refuse it, hiding a missing wait-status check. Simulate a late failure
    # with a complete object as well, so the archiver cannot mask the bug.
    code, error, _, again = tree.build('codec', FIRE_CACHE='0', FIRE_TEST_CODEC_LATE_FAILURE='1')
    if again != names or 'test codec failed after writing its object' not in error:
        raise RuntimeError(f'late codec failure did not run: {again}, {error[-300:]}')
    if code == 0:
        raise AssertionError('linked a codec despite a failed compiler exit')

    good = tree.codec.read_text()
    tree.codec.write_text(good.replace('14695981039346656037', '14695981039346656038'))
    if tree.build('codec')[2] == out:
        raise AssertionError('an edited codec still gives the old answer')
    count = len(tree.kept())
    tree.codec.write_text(good.replace('if i >= byteLen(src) then h', 'if i > byteLen(src) then h'))
    for _ in range(2):
        code, error, _, again = tree.build('codec')
        if code == 0 or again != names or 'cannot prove byte slice index < length' not in error:
            raise AssertionError(f'expected a failed bounds proof: exit {code}, proved {again}, {error[-300:]}')
    expect('archives after a failed proof', len(tree.kept()), count)
    tree.codec.write_text(good)
    expect('the good codec is still kept', tree.build('codec')[2:], (out, []))

    def damage(change):
        for p in tree.cache.glob('*-library.a'):
            p.write_bytes(change(p.read_bytes()))
        expect('a damaged archive is made again', tree.build('codec')[2:], (out, names))

    damage(lambda b: b[:len(b) // 2])
    damage(lambda b: b[:len(b) // 2] + bytes([b[len(b) // 2] ^ 1]) + b[len(b) // 2 + 1:])
    for p in tree.cache.glob('*-library.a.sha256'):
        p.write_text('')
    expect('an archive without a digest is made again', tree.build('codec')[2:], (out, names))
    tree.cache.chmod(0o755)
    expect('a directory open to others is not used', tree.build('codec')[2:], (out, names))
    tree.cache.chmod(0o700)
    real = tree.top / 'elsewhere'
    tree.cache.rename(real)
    tree.cache.symlink_to(real)
    expect('a symbolic link is not used', tree.build('codec')[2:], (out, names))
    tree.cache.unlink()

    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda i: tree.build('codec', exe=tree.top / f'codec-{i}')[:3], range(4)))
    expect('four builds at once', {(r[0], r[2]) for r in results}, {(0, out)})
    expect('a build after them', tree.build('codec')[2:], (out, []))
    expect('left-over directories', [p.name for p in tree.cache.iterdir() if p.is_dir()], [])


def main():
    if (platform.system(), platform.machine()) not in (('Darwin', 'arm64'), ('Linux', 'x86_64'), ('Linux', 'aarch64')):
        print('SKIP: Files.* needs macOS arm64 or Linux')
        return
    with tempfile.TemporaryDirectory(prefix='fire-proved-') as tmp:
        base = Path(tmp).resolve()
        check(Tree(base, 'good'), PROGRAMS)
        print('the cache works; planting faults', flush=True)

        def plant(item):
            k, (name, *fault) = item
            try:
                check(Tree(base, f'fault{k}', fault), ['codec', 'other'])
            except AssertionError as error:
                if name == 'ignore a failed proof' and 'failed compiler exit' not in str(error):
                    raise
                return f'  caught "{name}": {str(error)[:140]}'
            raise SystemExit(f'FAIL: planted fault survived: {name}')

        with ThreadPoolExecutor(2) as pool:
            for line in pool.map(plant, enumerate(FAULTS)):
                print(line, flush=True)
    print(f'PASS: proved runtimes are reused only when nothing changed; {len(FAULTS)} planted faults caught')


if __name__ == '__main__':
    main()
