#!/usr/bin/env python3
"""Check the source checkout's advisory on interactive stderr."""
import errno
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
WARNING = 'fire: the compiler may be out of date; run sh bootstrap/build.sh --seed'


def check(kit, source, *, terminal=True, ci=False):
    env = os.environ.copy()
    env.pop('CI', None)
    if ci:
        env['CI'] = 'true'
    args = [kit / 'fire', 'check', source]
    if not terminal:
        result = subprocess.run(args, text=True, capture_output=True, env=env, timeout=20)
        assert result.returncode == 0, result
        return result.stderr.splitlines()
    import pty

    master, slave = pty.openpty()
    try:
        process = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=slave, env=env)
        # Read before the process ends: macOS drops what nobody has read when the terminal closes.
        os.close(slave)
        chunks = []
        try:
            while data := os.read(master, 4096):
                chunks.append(data)
        except OSError as error:
            if error.errno != errno.EIO:
                raise
        assert process.wait(timeout=20) == 0
        return b''.join(chunks).decode().splitlines()
    finally:
        os.close(master)


def main():
    if os.name != 'posix':
        print('SKIP: freshness check uses a Unix pseudo-terminal')
        return
    built = ROOT / '.fire-build/firec.sources'
    assert built.exists(), 'build the compiler first: sh bootstrap/build.sh --seed'
    with tempfile.TemporaryDirectory(prefix='fire-freshness-') as folder:
        kit = Path(folder)
        for name in ('fire', 'firec'):
            shutil.copy2(ROOT / name, kit / name)
        for name in ('bootstrap', 'std'):
            shutil.copytree(ROOT / name, kit / name)
        (kit / '.fire-build').mkdir()
        compiler, record = kit / '.fire-build/firec', kit / '.fire-build/firec.sources'
        shutil.copy2(ROOT / '.fire-build/firec', compiler)
        shutil.copy2(built, record)
        source = kit / 'test.fire'
        source.write_text('theorem t() : 1 + 1 = 2 := by decide\n')
        edited, original = kit / 'bootstrap/core.fire', (ROOT / 'bootstrap/core.fire').read_bytes()
        changed = original.replace(b'1048576', b'1048575', 1)
        assert changed != original
        now = int(record.stat().st_mtime)

        def times(built, folder, files):
            """Seconds after the build for the compiler and its record, the folder and the sources"""
            for paths, at in [((compiler, record), built), (kit.glob('bootstrap/*.fire'), files), ((kit / 'bootstrap',), folder)]:
                for p in paths:
                    if p.exists():
                        os.utime(p, (now + at, now + at))

        edited.chmod(0o644)
        times(0, -9, -9)
        assert check(kit, source) == []
        # The same text with newer times, as after a switch of branches and back
        times(0, 9, 9)
        assert check(kit, source) == []
        edited.write_bytes(changed)
        times(0, 9, 9)
        actual = check(kit, source)
        assert actual == [WARNING], actual
        assert check(kit, source, terminal=False) == []
        assert check(kit, source, ci=True) == []
        # An edit in the second of the build, where some shells and disks see equal times
        times(.9, -9, .1)
        assert os.stat(edited).st_mtime < now + .9
        if subprocess.run(['/bin/sh', '-c', '[ "$1" -nt "$2" ]', 'sh', record, edited]).returncode:
            assert check(kit, source) == [WARNING]
        times(0, -9, 0)
        assert check(kit, source) == [WARNING]
        edited.write_bytes(original)
        # A source that is gone leaves only a newer folder.
        extra = kit / 'bootstrap/extra.fire'
        extra.touch()
        extra.unlink()
        times(0, 9, -9)
        assert check(kit, source) == []
        edited.unlink()
        times(0, 9, -9)
        assert check(kit, source) == [WARNING]
        # A compiler from before the record: the times of the sources decide.
        edited.write_bytes(original)
        record.unlink()
        times(0, 9, -9)
        assert check(kit, source) == []
        times(0, 9, 9)
        assert check(kit, source) == [WARNING]
        (kit / 'bootstrap/build.sh').unlink()
        assert check(kit, source) == []
    print('PASS: one warning for changed sources, silent after restoring them and in kits, CI and captured stderr')


if __name__ == '__main__':
    main()
