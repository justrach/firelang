#!/usr/bin/env python3
"""A speculative object can prepare a link, never authorize publication."""
import io
import os
from pathlib import Path
import select
import struct
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

from build_edits import ROOT, driver, resident_session
from check_live_bind import load
from check_live_overlap import CONFIRMED, EARLY, frame
from check_resident import session
from dropin.pipe_run import run_with_input

PREDICT = 1 << 62
LINKED = b'resident prediction: linked'
MATCHED = b'resident prediction: matched'
PROOF = 'def bound(x: u64) : u64 requires x < 100 ensures result < 101 := x + 1\n'
FIRST = PROOF + 'def main() : u64 uses [Io] := print(lit("one"))\n'
EDIT = FIRST.replace('"one"', '"two"')
WRONG = FIRST.replace('"one"', '"bad"')
BROKEN = FIRST.replace('x + 1', 'x + 2').replace('"one"', '"err"')


def reader(live):
    def worker(data):
        return SimpleNamespace(stdin=io.BytesIO(), stdout=io.BytesIO(data))

    # Mix optional guesses, ordinary replies, errors and staged objects.
    # The callbacks must see the right bytes before the following frame.
    guess, actual = frame(3, b'guess'), frame(2, b'real')
    wire = worker(guess + actual + b'\0' + guess + frame(1) +
                  guess + frame(0, b'plain') + actual + b'\0' + frame(0, b'end'))
    guesses, staged = [], []

    def preview(data):
        if not guesses:
            assert wire.stdout.tell() == len(guess)
        guesses.append(data)

    def stage(data):
        if not staged:
            assert wire.stdout.tell() == len(guess + actual)
        staged.append(data)

    for expected in (b'real', None, b'plain', b'real', b'end'):
        assert live.compile_request(wire, b'x', True, stage, preview) == expected
    assert wire.stdin.getvalue() == (struct.pack('<Q', EARLY | PREDICT | 1) + b'x') * 5
    assert guesses == [b'guess'] * 3 and staged == [b'real'] * 2
    assert not wire.stdout.read()

    def reject(payload, seen=(), *, emit=True, early=True, predict=True):
        calls = []
        try:
            live.compile_request(worker(payload), b'x', emit,
                                 calls.append if early else None, calls.append if predict else None)
        except live.Restart:
            assert tuple(calls) == seen, (payload, calls)
        else:
            raise AssertionError(payload)

    for bad in (frame(3), guess[:-1], struct.pack('<QQ', 3, 128 * 1024 * 1024 + 1)):
        reject(bad)
    reject(guess + actual + b'\0', predict=False)
    reject(guess + frame(0, b'bytes'), early=False)
    reject(guess + frame(0), emit=False)
    for tail in (b'', guess + actual + b'\0', actual[:12], actual[:-1], frame(2),
                 frame(1, b'bad'), frame(0), frame(4, b'bad')):
        reject(guess + tail, (b'guess',))
    for receipt in (b'', b'\1', b'\xff'):
        reject(guess + actual + receipt, (b'guess', b'real'))


def acceptance(live, work):
    # No stale plan or changed candidate can become the next link. Even
    # with an unchanged stamp, the candidate image must match byte for byte.
    plan = live.LinkPlan()
    plan.valid = lambda inputs: inputs == 'current'
    plan.obj, plan.digest, plan.published = previous = (b'old', b'digest', 'old')
    path, result = work / 'candidate', work / 'result'
    path.write_bytes(b'image')
    guess = b'object', path, b'image', live.stamp(path)
    assert not plan.accept_preview(guess, b'other', 'current', result)
    assert not plan.accept_preview(guess, b'object', 'obsolete', result)
    path.write_bytes(b'other')
    assert not plan.accept_preview(guess, b'object', 'current', result)
    with patch.object(live, 'stamp', return_value=guess[-1]):
        assert not plan.accept_preview(guess, b'object', 'current', result)
    assert (plan.obj, plan.digest, plan.published) == previous
    assert not result.exists()


def targets(fire):
    # Explicit targets use normal, checked exports and no link prediction.
    source = PROOF + 'def main(x: u64) : u64 := bound(x % 100)\n'
    changed = source.replace('x % 100', 'x % 97')
    for target in ('linux-x64', 'macos-arm64', 'windows-x64'):
        with session(fire, 'build', 1, source, '--target', target, library=True) as edit:
            start = edit(source)
            update = edit(changed)
            error = edit(changed.replace('x + 1', 'x + 2'), error=b'cannot prove postcondition')
            restore = edit(source)
            assert b'resident prediction:' not in start + update + error + restore


def wire_protocol(tree):
    # Exercise the unmodified native host. Either compiler may finish
    # first. Only the checked response determines the returned object.
    build = tree / '.fire-build'
    host = [build / 'firelive', build, '--emit']
    std = b'\n#std\n' + (tree / 'std/std.fire').read_bytes()
    first, changed, broken = (text.encode() + std for text in (FIRST, EDIT, BROKEN))
    requests = ((first, 0), (changed, EARLY | PREDICT), (broken, EARLY | PREDICT),
                (first, EARLY | PREDICT), (changed, EARLY), (first, 0))
    payload = b''.join(struct.pack('<Q', flags | len(data)) + data for data, flags in requests)
    run = run_with_input(host, input=payload, capture_output=True, check=True, timeout=60)
    stream = io.BytesIO(run.stdout)
    clean = {data: subprocess.check_output([build / 'firec'], input=data, timeout=30)
             for data in (first, changed)}
    assert clean[first] != clean[changed]
    for data, flags in requests:
        status, length = struct.unpack('<QQ', stream.read(16))
        if status == 3:
            assert flags & PREDICT and 0 < length <= 128 * 1024 * 1024
            assert len(stream.read(length)) == length
            status, length = struct.unpack('<QQ', stream.read(16))
        if data == broken:
            assert (status, length) == (1, 0) and b'cannot prove postcondition' in run.stderr
        else:
            assert status == (2 if flags & EARLY else 0), run.stderr
            assert stream.read(length) == clean[data]
            if status == 2:
                assert stream.read(1) == b'\0'
    assert not stream.read()

    # Prediction is opt-in, native-only, and requires staging.
    for command, flags in ((host, PREDICT), ([*host, '--linux-x64'], EARLY | PREDICT),
                           (host[:-1], EARLY | PREDICT)):
        invalid = struct.pack('<Q', flags | len(first)) + first
        result = run_with_input(command, input=invalid, capture_output=True, timeout=30)
        assert result.returncode == 1 and not result.stdout, result.stderr


def inject(tree):
    # Let the private controller wait for the optional preview pipe first
    # so a fast actual compile cannot race these coverage assertions.
    header = tree / 'bootstrap/live/ahead.h'
    text = header.read_text()
    marker = 'poll(fds, 2, -1)'
    assert text.count(marker) == 1
    text = text.replace(marker, 'poll(fds + 1, 1, -1)')
    # Wait in the private exit handler instead of cancelling the predictor
    # on a fast proof failure. Its independent alarm still bounds the wait.
    wait = 'waitpid(preview.child, NULL, WNOHANG)'
    assert text.count(wait) == 1
    text = text.replace(wait, 'waitpid(preview.child, NULL, 0)')
    finish = 'uint64_t fire_ahead_finish(void) {'
    assert text.count(finish) == 1
    header.write_text(text.replace(finish, finish + '''
    if (!unlink("drop-preview")) _exit(1);
    if (!unlink("closed-preview")) close(preview.pipe[1]);
    if (!access("empty-preview", F_OK) && !ftruncate(1, 0)) unlink("empty-preview");
    if (!access("huge-preview", F_OK) && !ftruncate(1, OBJECT_LIMIT + 1)) unlink("huge-preview");'''))

    # Substitute a complete, valid, independently compiled object with the
    # same imports but a different main. Leave the real compiler untouched.
    script = tree / 'bootstrap/live/driver.py'
    code = script.read_text()
    guard = '            if promoted and (stamp(result) != promoted[0] or result.read_bytes() != promoted[1]):'
    assert code.count(guard) == 1
    code = code.replace(guard, '''            if promoted and (BUILD / "corrupt-promoted").exists():
                (BUILD / "corrupt-promoted").unlink()
                result.write_bytes(b"corrupt")
''' + guard)
    marker = '            preview(guess)'
    assert code.count(marker) == 1
    script.write_text(code.replace(marker, '''            forced = BUILD / "wrong.o"
            preview(forced.read_bytes() if forced.exists() else guess)'''))


def native(fire):
    # session compares each executable's bytes, exit code and stdout with
    # a clean build, and checks diagnostics and rollback on proof failures.
    build = fire.parent / '.fire-build'
    inject(fire.parent)
    with session(fire, 'build', 1, FIRST) as edit:
        start = edit(FIRST, b'one')
        assert b'fastlink: calibrated' in start and LINKED not in start, start
        changed = edit(EDIT, b'two')
        assert LINKED in changed and MATCHED in changed and CONFIRMED in changed, changed
        failed = edit(BROKEN, error=b'cannot prove postcondition')
        assert LINKED in failed and MATCHED not in failed and CONFIRMED not in failed, failed
        same = edit(EDIT, b'two')
        assert b'resident link: reuse' in same, same

        other = WRONG.encode() + b'\n#std\n' + (fire.parent / 'std/std.fire').read_bytes()
        forced = build / 'wrong.o'
        forced.write_bytes(subprocess.check_output([build / 'firec'], input=other, timeout=30))
        fallback = edit(FIRST, b'one')
        assert LINKED in fallback and MATCHED not in fallback and CONFIRMED in fallback, fallback
        forced.unlink()
        assert MATCHED in edit(EDIT, b'two')

        # A missing or unusable guess must not interrupt the checked build.
        for fault in ('drop-preview', 'closed-preview', 'empty-preview', 'huge-preview'):
            marker = build / fault
            marker.touch()
            ordinary = edit(FIRST, b'one')
            assert not marker.exists() and CONFIRMED in ordinary, ordinary
            assert b'resident prediction:' not in ordinary, ordinary
            assert MATCHED in edit(EDIT, b'two')
    return (fire.parent.parent / 'clean app').read_bytes()


def corruption(fire, expected):
    # Change a successful private link after promotion and confirmation.
    # The source is valid, so the failed publication has no fresh analogue.
    work = fire.parent.parent
    src, out, log = (work / name for name in ('source.fire', 'program', 'log'))
    src.write_text(FIRST)
    command = [fire, 'build', '--resident', src, '-o', out]
    with resident_session(command, dict(os.environ), log) as (proc, messages):
        def step(text, expected):
            src.write_text(text)
            proc.stdin.write('build\n')
            proc.stdin.flush()
            assert select.select([proc.stdout], [], [], 60)[0], log.read_text()
            reply = proc.stdout.readline()
            info = messages.read()
            assert reply == expected + '\n', (reply, info)
            return info

        step(FIRST, 'built')
        previous = out.stat().st_ino, out.read_bytes()
        marker = fire.parent / '.fire-build/corrupt-promoted'
        marker.touch()
        rejected = step(EDIT, 'failed')
        assert not marker.exists() and MATCHED.decode() in rejected and CONFIRMED.decode() in rejected, rejected
        assert 'predicted executable changed before publication' in rejected, rejected
        assert (out.stat().st_ino, out.read_bytes()) == previous
        step(EDIT, 'built')
        assert subprocess.check_output([out], timeout=10) == b'two'
        assert out.read_bytes() == expected


def main():
    if sys.platform not in ('darwin', 'linux'):
        print('SKIP resident compilation requires macOS or Linux')
        return
    with tempfile.TemporaryDirectory(prefix='fire-ahead-') as tmp, patch.dict(
            os.environ, FIRE_CACHE='1', FIRE_CACHE_VERIFY='0', FIRE_JOBS='1',
            FIRE_LIVE_LINK='1', FIRE_LIVE_LINK_STATS='1', FIRE_LIVE_FASTLINK='1',
            FIRE_LIVE_FASTLINK_STATS='1', FIRE_LIVE_OVERLAP='1', FIRE_LIVE_OVERLAP_STATS='1',
            FIRE_LIVE_AHEAD='1', FIRE_LIVE_AHEAD_STATS='1'):
        work = Path(tmp)
        fire = driver(ROOT, work / 'tree')
        live = load(fire.parent / 'bootstrap/live/driver.py')
        reader(live)
        acceptance(live, work)
        targets(fire)
        wire_protocol(fire.parent)
        if sys.platform == 'darwin':
            clean = native(fire)
            corruption(fire, clean)
    print('Resident prediction protocol, rejection and checked object comparisons passed.')


if __name__ == '__main__':
    main()
