"""Check macOS build reuse, including checked object reuse after incremental proofs.

The driver runs in private copies of the checkout, so that the check can change every file. Their compiler is a
script that notes each call and starts the real one. The programs are built but never run.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
COMPILER = ROOT / '.fire-build/firec'
PLAIN = '#eval 6 * 7\n'
# Together these need every runtime that the link step compiles.
PROGRAMS = {
    'tools': '''def go() : u64 uses [Files.Read] := let p := bytes("rows.txt"); let w := bytes("ring");
  try Files.countLines(borrow(p), borrow(w))
  catch Files.Missing then 1 catch Files.Denied then 2 catch Files.Invalid then 3 catch Files.Failure then 4
#eval go()
''',
    'codec': '''partial def main() : u64 uses [Store] := let s := Store.lit("fire"); Store.fnv1a64(s, 0, Store.len(s))
#eval main()
''',
    'metal': '''partial def main() : u64 uses [Metal, Store] :=
  let ctx := Metal.open();
  let image := Metal.texAllocRgba8(ctx, 1, 1);
  let buffer := Metal.allocFast(ctx, 64);
  let fixed := Metal.accelFree(ctx, 1);
  let moving := Metal.accelBuild(ctx, Store.alloc(64), 0);
  let model := Metal.aneFree(ctx, 1);
  Metal.sync(ctx)
#eval main()
''',
    'services': '''partial def main() : u64 uses [Files.Read, Store] :=
  let name := Store.lit("picture.png");
  if Files.exists(name, 0, Store.len(name)) = 0 then F32.sin(0) else
  Files.decodeImageStore(name, 0, Store.len(name))
#eval main()
''',
    'maps': (ROOT / 'examples/evolve.fire').read_text(),
    'storage': (ROOT / 'examples/crash_recovery.fire').read_text(),
    'float': '#eval Float.pow(2, 3)\n',
    'plain': PLAIN,
}


class Copy:
    def __init__(self, folder):
        self.folder, self.root = folder, folder / 'checkout'
        for name in ('bootstrap', 'runtime', 'std', 'examples/tools/core'):
            shutil.copytree(ROOT / name, self.root / name)
        (self.root / 'bench').mkdir()
        (self.root / '.fire-build').mkdir(mode=0o700)
        for name in ('firec', 'VERSION', 'bench/levenshtein.m'):
            shutil.copy(ROOT / name, self.root / name)
        compiler = self.root / '.fire-build/firec'
        compiler.write_text(f'#!/bin/sh\necho "$*" >> "$CALLS"\nexec {shlex.quote(str(COMPILER))} "$@"\n')
        compiler.chmod(0o755)
        self.cache = self.root / '.fire-build/cache'
        # An installed driver is often a link in another folder.
        self.fire = folder / 'bin/fire'
        self.fire.parent.mkdir()
        self.fire.symlink_to(self.root / 'firec')
        # Other settings can turn the cache off.
        self.env = {k: os.environ[k] for k in ('PATH', 'HOME', 'DEVELOPER_DIR', 'PKG_CONFIG_PATH') if k in os.environ}

    def build(self, name, wanted, program, *args, error=None, **settings):
        """Expect a program that is `built`, `reused`, or only `checked`: compiled again, but not replaced."""
        calls = program.with_suffix('.calls')
        calls.write_text('')
        old = program.exists() and program.stat()
        run = subprocess.run([self.fire, *args], cwd=self.folder, env={**self.env, 'CALLS': str(calls), **settings},
                             stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=300)
        output = (0, f'built {program}\n') if error is None else (1, '')
        if (run.returncode, run.stdout) != output or (error or '') not in run.stderr:
            raise SystemExit(f'FAIL: {name}: exit {run.returncode}, {run.stdout}{run.stderr}')
        new = program.stat()
        replaced = not old or (old.st_ino, old.st_mtime_ns) != (new.st_ino, new.st_mtime_ns)
        result = ('built' if replaced else 'checked') if calls.read_text() else 'replaced' if replaced else 'reused'
        if result != wanted:
            raise SystemExit(f'FAIL: {name}: {result}, not {wanted}')
        return run.stderr


def incremental_builds(copy):
    """The helper runs on every request, even when the verified object needs no new link."""
    source, program = copy.folder / 'leaf.fire', copy.folder / 'leaf'
    args = ('build', source, '-o', program)
    original = 'def leaf() : u64 := 1\ntheorem small() : leaf() < 4 := by decide\n#eval leaf()\n'
    source.write_text(original)

    def build(name, wanted, **options):
        diagnostics = copy.build(name, wanted, program, *args, '--incremental', **options)
        stats = re.findall(r'proof cache: hits=(\d+) misses=(\d+)', diagnostics)
        if len(stats) != 1 or program.with_suffix('.calls').read_text().splitlines() != ['--incremental']:
            raise SystemExit(f'FAIL: {name}: expected one incremental compilation, got {diagnostics}')
        return tuple(map(int, stats[0]))

    build('first incremental build', 'built')
    hits, misses = build('unchanged incremental build', 'checked')
    if not hits or misses:
        raise SystemExit(f'FAIL: warm incremental build had {hits} hits and {misses} misses')
    # The first plain build must prove the program independently. A subsequent
    # incremental edit with identical code must leave that plain receipt intact.
    copy.build('plain after incremental', 'built', program, *args)
    source.write_text(original + '-- A comment.\n')
    build('incremental comment', 'checked')
    source.write_text(original)
    copy.build('plain receipt survived the edit', 'reused', program, *args)

    changed = original.replace(':= 1', ':= 2')
    source.write_text(changed)
    build('new incremental value', 'built')
    good = program.read_bytes()
    source.write_text(changed.replace('< 4', '< 2'))
    build('false incremental theorem', 'checked', error='cannot prove theorem')
    if program.read_bytes() != good:
        raise SystemExit('FAIL: failed proof changed the program')
    source.write_text(changed)
    build('last valid incremental source', 'checked')
    with program.open('ab') as file:
        file.write(b'changed')
    build('tampered incremental output', 'built')
    if program.read_bytes() != good:
        raise SystemExit('FAIL: incremental rebuild did not restore the program')
    build('incremental link cache disabled', 'built', FIRE_CACHE='0')
    build('changed incremental link target', 'built', MACOSX_DEPLOYMENT_TARGET='14.0')


def reuse(copy):
    """Every kind of program is reused, and is the one that a build without the cache makes."""
    folder, programs = copy.folder / 'programs', dict(PROGRAMS)
    folder.mkdir()
    parts = set(re.findall(r'runtime_object (\w+)', (copy.root / 'bootstrap/link.sh').read_text()))
    sdk = subprocess.check_output(['xcrun', '--sdk', 'macosx', '--show-sdk-version'], env=copy.env, text=True)
    if int(sdk.split('.')[0]) < 26:
        print(f'The Metal services need the macOS 26 SDK, not {sdk.strip()}. Skipping them.')
        del programs['metal']
        parts = {part for part in parts if not part.startswith('sys_metal')}
    if subprocess.run(['pkg-config', '--exists', 'gmp'], env=copy.env).returncode == 0:
        programs['GMP'] = (ROOT / 'examples/factorial.fire').read_text()

    def build(name, wanted, program, **settings):
        copy.build(name, wanted, folder / program, 'build', folder / f'{name}.fire', '-o', folder / program, **settings)

    for name, source in programs.items():
        (folder / f'{name}.fire').write_text(source)
    with ThreadPoolExecutor(4) as pool:
        for job in [pool.submit(build, name, 'built', program, **settings) for name in programs
                    for program, settings in ((name, {}), (f'{name}-uncached', {'FIRE_CACHE': '0'}))]:
            job.result()
    for name in programs:
        if (folder / name).read_bytes() != (folder / f'{name}-uncached').read_bytes():
            raise SystemExit(f'FAIL: {name}: another program without the cache')
        build(name, 'reused', name)
    for name in ('examples/tools/core/bytes.fire', 'examples/tools/core/tools_os.c', 'bootstrap/tools-runtime.sh'):
        with (copy.root / name).open('a') as file:
            file.write('\n')
        build('tools', 'built', 'tools')
        build('tools', 'reused', 'tools')
    if 'GMP' in programs:
        # Change pkg-config's link directory without touching installed libraries.
        lib = subprocess.check_output(['pkg-config', '--variable=libdir', 'gmp'], env=copy.env, text=True).strip()
        local = folder / 'libgmp.dylib'
        if (Path(lib) / local.name).is_file():
            shutil.copy(Path(lib) / local.name, local)
            (folder / 'gmp.pc').write_text(f'libdir={folder}\nName: gmp\nDescription: private GMP\nVersion: 1\n')
            build('GMP', 'built', 'GMP', PKG_CONFIG_PATH=str(folder))
            build('GMP', 'reused', 'GMP', PKG_CONFIG_PATH=str(folder))
            build('GMP', 'built', 'GMP')
    # A kit has a prebuilt tools archive. Losing it must not leave a usable
    # receipt, even if the existing executable still has the right digest.
    archive = copy.root / 'runtime/tools.a'
    subprocess.run(['/bin/sh', copy.root / 'bootstrap/tools-runtime.sh', copy.root, archive.parent, '_fire_tools_lines'],
                   env={**copy.env, 'CALLS': str(folder / 'kit.calls')}, check=True)
    (copy.root / 'THIRD_PARTY_NOTICES.txt').touch()
    build('tools', 'built', 'tools')
    build('tools', 'reused', 'tools')
    archive.unlink()
    build('tools', 'checked', 'tools', error='tool runtime missing')
    unused = parts - {path.stem.split('-', 1)[1] for path in copy.cache.glob('*.o')}
    if unused:
        raise SystemExit(f'FAIL: no program here needs {sorted(unused)}')


def linked(root):
    """The common runtime files. The tools runtime has its own tests."""
    text = (root / 'bootstrap/link.sh').read_text().split('\narch=', 1)[1]
    text += (root / 'bootstrap/sys-codec-runtime.sh').read_text()
    names = set(re.findall(r'\$root/((?:bench|bootstrap|runtime)/[\w.-]+)', text))
    names |= {f'runtime/{path.name}' for path in (root / 'runtime').glob('*.h')}
    return sorted(names - {'bootstrap/tools-runtime.sh', 'bootstrap/tune.py', 'runtime/tune.m'})


def changes(copy):
    """A project is built again after any change to it, to its settings or to Fire itself."""
    project = copy.folder / 'project'
    source, program = project / 'src/main.fire', project / 'target/dev/app'
    for path in (source, program):
        path.parent.mkdir(parents=True)
    (project / 'fire.toml').write_text('[package]\nname = "app"\n')
    source.write_text(PLAIN)

    def build(name, wanted, *flags, **settings):
        copy.build(name, wanted, program, '-C', project, 'build', *flags, **settings)

    def append(path, text='\n'):
        with path.open('a') as file:
            file.write(text)

    build('new project', 'built')
    build('unchanged project', 'reused')
    source.write_text('#eval 6 - 7\n')
    build('wrong source', 'checked', error='cannot prove subtraction')
    source.write_text(PLAIN)
    build('first source again', 'reused')
    append(source, '-- The answer.\n')
    build('new comment', 'checked')
    source.write_text('#eval 6 * 8\n')
    build('new value', 'built')
    # The library is part of every program, but only what a program uses reaches its code.
    append(copy.root / 'std/std.fire', '-- The end.\n')
    build('new comment in the library', 'checked')
    build('that library again', 'reused')
    append(program)
    build('modified program', 'built')
    build('other profile', 'built', '--release', '-o', program)
    build('first profile again', 'built')
    build('other macOS version', 'built', MACOSX_DEPLOYMENT_TARGET='14.0')
    build('that version again', 'reused', MACOSX_DEPLOYMENT_TARGET='14.0')
    paths = dict(CPATH='/opt/homebrew/include', LIBRARY_PATH='/opt/homebrew/lib')
    build('nondefault search paths', 'built', **paths)
    build('same search paths', 'reused', **paths)
    build('just headers', 'built', CPATH=paths['CPATH'])
    build('same headers', 'reused', CPATH=paths['CPATH'])
    build('just libraries', 'built', LIBRARY_PATH=paths['LIBRARY_PATH'])
    build('same libraries', 'reused', LIBRARY_PATH=paths['LIBRARY_PATH'])
    build('first version again', 'built')
    build('cache turned off', 'built', FIRE_CACHE='0')
    build('cache turned on', 'reused')
    copy.cache.chmod(0o755)
    build('cache that others can read', 'built')
    copy.cache.chmod(0o700)
    build('private cache', 'reused')
    for record in copy.cache.glob('*.ok'):
        record.write_text(record.read_text()[:-2])
    build('damaged record', 'built')
    for name in ('firec', '.fire-build/firec', 'bootstrap/link.sh', *linked(copy.root)):
        append(copy.root / name)
        build(name, 'built')
    build('unchanged at the end', 'reused')
    # Give the forwarding compiler a real install name in a private prefix.
    # The system solver and the checkout's compiler remain untouched.
    compiler = copy.root / '.fire-build/firec'
    forward = compiler.with_name('forward')
    compiler.rename(forward)
    solver = project / 'another prefix/libz3.dylib'
    solver.parent.mkdir()
    subprocess.run(['cc', '-dynamiclib', '-o', solver, '-x', 'c', '-'], input='int version(void){return 1;}',
                   check=True, text=True)
    subprocess.run(['cc', '-o', compiler, '-x', 'c', '-', '-x', 'none', solver],
                   input=f'#include <unistd.h>\nint version(void);\nint main(int c,char **v){{return version() && execv("{forward}",v);}}',
                   check=True, text=True)
    build('custom solver', 'built')
    build('same solver', 'reused')
    solver.touch()
    build('solver changed', 'built')
    build('new solver again', 'reused')

    # The forwarded compiler always reports the same Z3 version. Replacing
    # its linked library must also invalidate individual solver answers.
    source.write_text('def leaf() : u64 := 1\ntheorem small() : leaf() < 4 := by decide\n')

    def incremental(warm):
        result = subprocess.run([copy.fire, 'check', source, '--incremental', '--json'], capture_output=True,
                                text=True, env={**copy.env, 'CALLS': str(project / 'checks')}, check=True)
        counts = json.loads(result.stdout)['cache']
        assert counts['hits' if warm else 'misses'] > 0 and counts['misses' if warm else 'hits'] == 0, result

    incremental(False)
    incremental(True)
    subprocess.run(['cc', '-dynamiclib', '-o', solver, '-x', 'c', '-'], input='int version(void){return 2;}',
                   check=True, text=True)
    incremental(False)
    incremental(True)


def main():
    if (platform.system(), platform.machine()) != ('Darwin', 'arm64'):
        raise SystemExit('check_build_cache requires Apple Silicon')
    with tempfile.TemporaryDirectory(prefix='build-cache-') as temp, ThreadPoolExecutor(2) as pool:
        for job in [pool.submit(test, Copy(Path(temp).resolve() / test.__name__))
                    for test in (reuse, changes, incremental_builds)]:
            job.result()
    print('PASS: macOS build reuse and invalidation, including relinking after incremental proofs')


if __name__ == '__main__':
    main()
