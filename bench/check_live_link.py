#!/usr/bin/env python3
"""Check resident native linking against fresh Fire builds and executions."""
import importlib.util
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile

from check_resident import CHAIN, EDIT, ROOT, driver, session


def imports():
    spec = importlib.util.spec_from_file_location('live_driver', ROOT / 'bootstrap/live/driver.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    select = module.runtime_selection
    assert select(None) is None and select(()) != select((b'_printf',))
    assert select((b'_fire_os_read',)) != select((b'_fire_heap_get',))
    assert select((b'_fire_os_read',)) == select((b'_fire_os_read', b'_fire_os_write'))
    for unknown in (b'_fire_sys_io', b'_other', b'_fire_os_x__gmp', b'_fire_heap_x_fire_tools_'):
        assert select((unknown,)) is None
    for target in ('--macos-arm64', '--macos-x64'):
        source = b'#eval Float.mod(2, 3)\n#std\n' + (ROOT / 'std/std.fire').read_bytes()
        data = subprocess.check_output([ROOT / '.fire-build/firec', target], input=source)
        assert module.object_imports(data) == (b'_fire_f64_mod', b'_printf', b'_putchar')
        assert module.object_imports(data[:-1]) is None
        symbols, n = struct.unpack_from('<2I', data, 216)
        last = symbols + (n - 1) * 16
        for off in (0, 32, 208, 216, 220, 224, 228, 232, 256, 260, last, last + 4):
            corrupt = data[:off] + bytes([255]) * 4 + data[off + 4:]
            assert module.object_imports(corrupt) is None, off


def check(fire):
    target = fire.parent.parent / 'live app'
    first, second = b'outer(22) = 6\n', b'outer(22) = 11\n'
    # Check the driver actually makes zero linker launches on reuse, only
    # ld on relink and the canonical shell on a miss. Ignore compiler
    # processes, including the FIRE_CACHE_VERIFY reference.
    trace = fire.parent / '.fire-build/spawn'
    trace.touch()
    script = fire.parent / 'bootstrap/live/driver.py'
    code = script.read_text()
    code = code.replace('def run(mode,', '''def note(event, args):
    if event == "subprocess.Popen" and Path(os.fsdecode(args[0])).name not in ("firec", "firelive"):
        with (BUILD / "spawn").open("a") as f:
            print(Path(os.fsdecode(args[0])).name, file=f)


sys.addaudithook(note)


def run(mode,''')
    script.write_text(code)

    def expect(log, kind):
        want = b'resident link: ' + kind
        if sys.platform == 'darwin':
            assert want in log.splitlines(), log
            observed = trace.read_text().splitlines()
            trace.write_text('')
            assert observed == {b'full': ['sh'], b'relink': ['ld'], b'reuse': []}[kind], observed
        else:
            assert b'resident link:' not in log, log

    # Each call checks a fresh uncached build and compares executable bytes,
    # exit status and stdout. A skipped link must preserve the output inode.
    with session(fire, 'build', 1, CHAIN) as edit:
        expect(edit(CHAIN, first), b'full')
        previous = target.stat().st_ino
        expect(edit(CHAIN + '-- comment\n', first), b'reuse')
        if sys.platform == 'darwin':
            assert target.stat().st_ino == previous
        edit(CHAIN.replace(':= 41', ':= 141'), error=b'cannot prove theorem')
        expect(edit(CHAIN, first), b'reuse')
        expect(edit(EDIT, second), b'relink')
        old = target.stat()
        target.write_bytes(bytes(old.st_size))
        os.utime(target, ns=(old.st_atime_ns, old.st_mtime_ns))
        expect(edit(EDIT, second), b'relink')
        target.unlink()
        expect(edit(EDIT, second), b'relink')

        if sys.platform != 'darwin':
            return
        # No runtime parts in either case, but imports switch the console
        # stub to the SDK and so require full discovery.
        expect(edit('#eval Float.sqrt(0)\n', b'Float.sqrt(0) = 0\n'), b'full')
        expect(edit(CHAIN, first), b'full')
        # Both objects import the same runtime. Only ld needs to run again.
        one = '#eval Float.pow(2, 3)\n'
        two = '#eval Float.pow(3, 2)\n'
        a = b'Float.pow(2, 3) = 4607182418800017408\n'
        b = b'Float.pow(3, 2) = 4607182418800017408\n'
        expect(edit(one, a), b'full')
        expect(edit(two, b), b'relink')
        expect(edit(two, b), b'reuse')
        expect(edit('#eval Float.mod(2, 3)\n', b'Float.mod(2, 3) = 2\n'), b'relink')
        expect(edit(two, b), b'relink')
        runtime = fire.parent / 'runtime/float.c'
        old = runtime.stat()
        with runtime.open('ab') as stream:
            stream.write(b'\n/* force runtime invalidation */\n')
        os.utime(runtime, ns=(old.st_atime_ns, old.st_mtime_ns))
        expect(edit(two, b), b'full')
        expect(edit(one, a), b'relink')
        shutil.rmtree(fire.parent / '.fire-build/cache', ignore_errors=True)
        expect(edit(one, a), b'full')
        expect(edit(CHAIN, first), b'full')


def main():
    if sys.platform not in ('darwin', 'linux'):
        print('SKIP resident linking requires macOS or Linux')
        return
    os.environ.update(FIRE_LIVE_LINK='1', FIRE_LIVE_LINK_STATS='1', FIRE_CACHE_VERIFY='1')
    imports()
    with tempfile.TemporaryDirectory(prefix='fire-link-') as tmp:
        check(driver(ROOT, Path(tmp) / 'tree'))
    print('Resident native linking, invalidation and mutation checks passed.')


if __name__ == '__main__':
    main()
