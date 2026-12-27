#!/usr/bin/env python3
"""Check provisional resident objects, final receipts and output publication."""
from contextlib import closing
import importlib.util
import io
import os
from pathlib import Path
import select
import sqlite3
import struct
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

from build_edits import ROOT, driver
from check_resident import session
from dropin.pipe_run import run_with_input

EARLY = 1 << 63
CONFIRMED = b'resident link: confirmed'
REJECTED = b'unconfirmed resident object'
FIRST = '''def bump(x: u64) : u64 requires x < 100 ensures result < 200 := x + 20
#eval bump(3)
'''
EDIT = FIRST.replace('x + 20', 'x + 21')
BROKEN = FIRST.replace('x + 20', 'x + 101')


def request(data, early=True):
    return struct.pack('<Q', len(data) | (EARLY if early else 0)) + data


def frame(status, data=b''):
    return struct.pack('<QQ', status, len(data)) + data


def reader(tree):
    spec = importlib.util.spec_from_file_location('overlap', tree / 'bootstrap/live/driver.py')
    live = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(live)

    def worker(stream):
        return SimpleNamespace(stdin=io.BytesIO(), stdout=io.BytesIO(stream))

    # A provisional object must be staged before confirmation. Even a
    # raised linker error has to drain the receipt before the next request.
    staged = frame(2, b'odd')
    stream = worker(staged + b'\0' + frame(0, b'next') + frame(1))

    def fail(data):
        assert data == b'odd' and stream.stdout.tell() == len(staged)
        raise OSError('link failed')

    try:
        live.compile_request(stream, b'a', True, fail)
    except OSError as e:
        assert str(e) == 'link failed', e
    else:
        raise AssertionError('lost link failure')
    # The worker may fall back to an ordinary reply even when asked to stage.
    assert live.compile_request(stream, b'b', True, fail) == b'next'
    assert live.compile_request(stream, b'c', True) is None
    assert stream.stdin.getvalue() == request(b'a') + request(b'b') + request(b'c', False)
    assert not stream.stdout.read()

    # Never accept a short or nonzero receipt, unsolicited provisional
    # object, impossible status/length pair, truncated header or payload.
    for bad in (staged, staged + b'\1', staged + b'\xff', frame(2), frame(2, b'abc')[:-1],
                frame(1, b'bad'), frame(3, b'abc'), frame(0), frame(0)[:10],
                struct.pack('<QQ', 2, 128 * 1024 * 1024 + 1)):
        seen = []
        try:
            live.compile_request(worker(bad), b'x', True, seen.append)
        except live.Restart:
            assert seen == ([b'odd'] if bad.startswith(staged) else []), bad
        else:
            raise AssertionError(bad)
    for emit in (True, False):
        try:
            live.compile_request(worker(staged + b'\0'), b'x', emit)
        except live.Restart:
            pass
        else:
            raise AssertionError('unsolicited provisional frame')


def inject(tree):
    # Only this test's private helper changes. The real compiler must have
    # finished writing its object and notified the controller before the
    # injected failure. Neither SQLite publication may have started.
    cache = tree / 'bootstrap/proofcache.c'
    code = cache.read_text()
    # Lose the optional notification after an otherwise successful build.
    ready = '        if (complete && ok && emit && !send_all(live_notify,'
    assert code.count(ready) == 1
    code = code.replace(ready, '        if (!unlink("drop-notice")) close(live_notify);\n' + ready)
    marker = '        close(live_notify);\n    }\n#endif\n    publish();'
    assert code.count(marker) == 1
    cache.write_text(code.replace(marker, '''        close(live_notify);
        if (complete && ok && emit && !unlink("fail-publication")) _exit(77);
    }
#endif
    publish();'''))
    script = tree / 'bootstrap/live/driver.py'
    code = script.read_text()
    marker = '                argv = self.arguments(obj)'
    assert code.count(marker) == 1
    script.write_text(code.replace(marker, marker + '''
                if (BUILD / "fail-link").exists():
                    argv.append(str(BUILD / "missing-link-input.o"))'''))


def raw(tree):
    build = tree / '.fire-build'
    subprocess.run(['sh', 'bootstrap/build-live.sh'], cwd=tree, check=True, timeout=90)
    host = [build / 'firelive', build]
    std = b'\n#std\n' + (tree / 'std/std.fire').read_bytes()

    def source(text):
        return text.replace('#eval bump(3)', 'def main() : u64 := bump(3)').encode() + std

    first, changed, broken = map(source, (FIRST, EDIT, BROKEN))
    # Cross the host's 64 KiB output chunk boundary with non-aligned data.
    large = (b'def main(i: u64) : u64 := let b := lit("' + b'abcd' * 17001 +
             b'x"); if i < byteLen(b) then byteGet(b, i) else 0\n' + std)
    for target in ('linux-x64', 'macos-arm64', 'windows-x64'):
        flags = ['--' + target, '--lib', 'demo']
        emit = [*host, '--emit', *flags]

        def clean(data):
            return subprocess.check_output([build / 'firec', *flags], input=data, timeout=30)

        before, after, big = map(clean, (first, changed, large))
        assert before != after and len(big) > 65536, (target, len(big))
        # Real staged bytes followed by a *negative* receipt. The first
        # failure starts with a fresh store and cannot leave any receipts.
        (build / 'fail-publication').touch()
        run = run_with_input(emit, input=request(first), capture_output=True, timeout=30, check=True)
        assert run.stdout == frame(2, before) + b'\1', (target, run.stderr)
        if target == 'linux-x64':
            with closing(sqlite3.connect(build / 'proof-cache/checks.sqlite3')) as db:
                for table in ('answers', 'functions'):
                    assert db.execute(f'SELECT count(*) FROM {table}').fetchone() == (0,)

        # EOF without a ready byte falls back to one ordinary frame.
        # The following edit in the same process must still be staged.
        (build / 'drop-notice').touch()
        run = run_with_input(emit, input=request(first) + request(changed),
                             capture_output=True, timeout=30, check=True)
        assert run.stdout == frame(0, before) + frame(2, after) + b'\0', (target, run.stderr)
        assert run.stderr.count(b'resident link: readiness notice unavailable') == 1, run.stderr

        # Mix both protocols on a single connection. The rejected edit must
        # have no object or trailing receipt. The next request must succeed.
        data = (request(first, False) + request(changed) + request(broken) +
                request(large) + request(changed, False) + request(first))
        expected = (frame(0, before) + frame(2, after) + b'\0' + frame(1) +
                    frame(2, big) + b'\0' + frame(0, after) + frame(2, before) + b'\0')
        run = run_with_input(emit, input=data, capture_output=True, timeout=60, check=True)
        assert run.stdout == expected and b'cannot prove postcondition' in run.stderr, (target, run.stderr)

    for args, payload in ((host, request(first)), (emit, request(b'')),
                          (emit, request(first)[:-1]), (emit, struct.pack('<Q', EARLY | 1114114))):
        run = run_with_input(args, input=payload, capture_output=True, timeout=30)
        assert run.returncode == 1 and not run.stdout, run.stderr
    with patch.dict(os.environ, FIRE_LIVE_OVERLAP='0'):
        run = run_with_input(emit, input=request(first), capture_output=True, timeout=30)
        assert run.returncode == 1 and not run.stdout, run.stderr
        run = run_with_input(emit, input=request(first, False), capture_output=True, timeout=30, check=True)
        assert run.stdout == frame(0, before), run.stderr


def native(fire):
    # session compares fresh executable bytes, stdout and diagnostics, and
    # checks that proof failures preserve the last successful output.
    with session(fire, 'build', 1, FIRST) as edit:
        assert CONFIRMED not in edit(FIRST, b'bump(3) = 23\n')
        change = edit(EDIT, b'bump(3) = 24\n')
        same = edit(EDIT + '-- unchanged\n', b'bump(3) = 24\n')
        if sys.platform == 'darwin':
            assert CONFIRMED in change and b'resident link: relink' in change, change
            assert CONFIRMED in same and b'resident link: reuse' in same, same
        else:
            assert CONFIRMED not in change + same
        edit(BROKEN, error=b'cannot prove postcondition')
        edit(FIRST, b'bump(3) = 23\n')


def failures(fire):
    # Darwin's warm link plan is the only public consumer of staged objects.
    # A linker failure can recover in the same session. An unconfirmed
    # object must instead terminate the session without replacing -o.
    work, build = fire.parent.parent, fire.parent / '.fire-build'
    src, out, log = (work / n for n in ('source.fire', 'program', 'log'))
    src.write_text(FIRST)
    command = [fire, 'build', '--resident', src, '-o', out]
    with log.open('wb') as errors, log.open('rb') as messages, subprocess.Popen(
            command, cwd=work, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors) as proc:
        def step(text, status):
            src.write_text(text)
            proc.stdin.write(b'build\n')
            proc.stdin.flush()
            assert select.select([proc.stdout], [], [], 60)[0], log.read_bytes()
            reply = proc.stdout.readline()
            info = messages.read()
            assert reply == status, (reply, info)
            return info

        def output():
            return out.stat().st_ino, out.read_bytes()

        try:
            step(FIRST, b'built\n')
            original = output()
            (build / 'fail-link').touch()
            failed = step(EDIT, b'failed\n')
            assert b'missing-link-input.o' in failed and CONFIRMED in failed, failed
            assert output() == original
            (build / 'fail-link').unlink()
            step(EDIT, b'built\n')
            previous = output()
            assert previous[1] != original[1]
            (build / 'fail-publication').touch()
            denied = step(FIRST, b'failed\n')
            assert REJECTED in denied and CONFIRMED not in denied, denied
            assert output() == previous
            assert proc.wait(timeout=10) == 1 and not proc.stdout.read(), log.read_bytes()
        finally:
            if proc.poll() is None:
                proc.kill()
    assert not list(work.glob('firec.*'))


def main():
    if sys.platform not in ('darwin', 'linux'):
        print('SKIP resident compilation requires macOS or Linux')
        return
    with tempfile.TemporaryDirectory(prefix='fire-overlap-') as tmp, patch.dict(
            os.environ, FIRE_CACHE='1', FIRE_JOBS='1', FIRE_CACHE_VERIFY='0',
            FIRE_LIVE_LINK='1', FIRE_LIVE_LINK_STATS='1', FIRE_LIVE_FASTLINK='0',
            FIRE_LIVE_OVERLAP='1', FIRE_LIVE_OVERLAP_STATS='1'):
        fire = driver(ROOT, Path(tmp) / 'tree')
        reader(fire.parent)
        inject(fire.parent)
        raw(fire.parent)
        if sys.platform == 'darwin':
            failures(fire)
        native(fire)
    print('Resident object confirmation, protocol alignment and publication checks passed.')


if __name__ == '__main__':
    main()
