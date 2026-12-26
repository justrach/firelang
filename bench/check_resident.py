#!/usr/bin/env python3
"""Compare long-lived build/check sessions with fresh checked invocations."""
from contextlib import contextmanager
import os
from pathlib import Path
import re
import select
import signal
import struct
import subprocess
import sys
import tempfile

from build_edits import ROOT, driver
from check_function_cache import CHAIN, EDIT, FUNCTIONS, PROOFS
from check_proof_cache import PROGRAM

MEMORY = re.compile(rb'resident proofs: hits=(\d+)\b')


def counts(pattern, log):
    rows = pattern.findall(log)
    assert len(rows) == 1, log
    return tuple(map(int, rows[0]))


@contextmanager
def session(fire, action, jobs, initial, *flags, watch=False, library=False):
    work = fire.parent.parent
    source, target, clean = (work / name for name in ('source file.fire', 'live app', 'clean app'))
    source.write_text(initial)
    target.unlink(missing_ok=True)
    mode = '--watch' if watch else '--resident'
    build = action == 'build'
    env = {**os.environ, 'FIRE_JOBS': str(jobs), 'FIRE_CACHE_STATS': '1', 'FIRE_CACHE': '1'}

    def command(out, *options):
        export = ['--lib', 'demo'] if library else []
        return [fire, action, *options, *export, source] + (['-o', out] if build else [])

    # Keep diagnostics out of the status pipe, including for large failures.
    log = work / 'diagnostics'
    with log.open('wb') as errors, log.open('rb') as reader:
        proc = subprocess.Popen(command(target, mode, *flags), cwd=work, env=env,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors,
                                start_new_session=True, bufsize=0)

        def edit(text, expected=None, *, error=None, during_link=None):
            previous = target.read_bytes() if target.exists() else None
            if text != source.read_text():
                # Editors commonly save by replacing the inode.
                temp = source.with_suffix('.tmp')
                temp.write_text(text)
                temp.replace(source)
            if during_link:
                (work / 'next.fire').write_text(during_link)
                error = b'input changed during compilation'
            if not watch:
                proc.stdin.write(b'build\n')
            assert select.select([proc.stdout], [], [], 60)[0], log.read_bytes()
            status = proc.stdout.readline()
            diagnostics = reader.read()
            wanted = b'failed\n' if error else b'built\n' if build else b'checked\n'
            assert status == wanted, (status, diagnostics, text[:500])
            if error:
                assert error in diagnostics, diagnostics
                assert (target.read_bytes() if target.exists() else None) == previous, diagnostics
            if during_link:
                assert source.read_text() == during_link
                return diagnostics
            plain = command(clean, *(f for f in flags if f != '--incremental'))
            regular = subprocess.run(plain, cwd=work, env={**env, 'FIRE_CACHE': '0'},
                                     capture_output=True, timeout=60)
            assert regular.returncode == int(error is not None), regular
            if error:
                # The ordinary driver follows the compiler diagnostic with
                # extra source context and help. Compare the full diagnostic.
                message = regular.stderr.splitlines()[0]
                assert error in message and message in diagnostics.splitlines(), (message, diagnostics)
            elif build:
                assert target.read_bytes() == clean.read_bytes(), (diagnostics, text[:500])
                if not library:
                    for exe in (clean, target):
                        assert subprocess.check_output([exe], timeout=10) == expected, exe
            return diagnostics

        try:
            yield edit
            if watch:
                proc.terminate()
            proc.stdin.close()
            assert proc.wait(timeout=10) == (143 if watch else 0), log.read_bytes()
            assert not proc.stdout.read() and not reader.read(), log.read_bytes()
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
            proc.stdin.close()
            proc.stdout.close()


def reused(log):
    hits, misses = counts(PROOFS, log)
    assert hits > 0 and misses == 0 and MEMORY.findall(log) == [str(hits).encode()], log


def builds(fire):
    first, second = b'outer(22) = 6\n', b'outer(22) = 11\n'
    # The unstripped x64 Linux program uses printf. GNU ld records the
    # runtime object's basename in .strtab, so this also checks that two
    # independent links of the same program have identical local symbols.
    with session(fire, 'build', 1, CHAIN) as edit:
        cold = edit(CHAIN, first)
        assert counts(FUNCTIONS, cold) == (0, 4, 0) and counts(PROOFS, cold)[1] > 0, cold
        warm = edit(CHAIN, first)
        reused(warm)
        assert counts(FUNCTIONS, warm) == (4, 0, 0), warm
        # Changing the inlined predicate invalidates both transitive callers.
        changed = edit(EDIT, second)
        assert counts(FUNCTIONS, changed) == (1, 3, 0), changed
        edit(EDIT + 'def', error=b'expected an identifier')
        edit(EDIT.replace(':= 41', ':= 141'), error=b'cannot prove theorem')
        undo = edit(CHAIN, first)
        assert counts(FUNCTIONS, undo) == (4, 0, 0), undo
        for n in (1, 2, 3, 0, 2, 0, 1, 3, 2, 1):
            edit(PROGRAM.replace(':= 1', f':= {n}'), f'mid() = {n}\n'.encode())
        # A callee edit can invalidate the very same theorem text.
        edit(PROGRAM.replace(':= 1', ':= 4'), error=b'cannot prove theorem')

    # Restart after EOF on failure. A new process must get disk hits first.
    with session(fire, 'build', 4, CHAIN, '--incremental') as edit:
        restart = edit(CHAIN, first)
        assert MEMORY.findall(restart) == [b'0'] and counts(PROOFS, restart)[1] == 0, restart
        reused(edit(CHAIN, first))

    with session(fire, 'build', 1, CHAIN, watch=True) as edit:
        edit(CHAIN, first)
        # A second session cannot publish to an output reserved by watch.
        other = subprocess.run([fire, 'build', '--resident', 'source file.fire', '-o', 'live app'],
                               cwd=fire.parent.parent, input=b'build\n', capture_output=True, timeout=30)
        assert other.returncode > 0 and b'cannot reserve output' in other.stderr, other
        edit(CHAIN.replace(':= 41', ':= 101'), error=b'cannot prove theorem')
        edit(EDIT, second)

    library = PROGRAM.split('#eval')[0] + 'def main() : u64 := mid()\n'
    with session(fire, 'build', 1, library, library=True) as edit:
        edit(library)
        edit(library.replace(':= 1', ':= 2'))

    with session(fire, 'build', 1, library, '--target', 'windows-x64', library=True) as edit:
        edit(library)
        edit(library.replace(':= 1', ':= 2'))

    # Mutate the private checkout's input between linking and publication.
    # This hook runs for both the shell and direct ld paths, even on reuse.
    script = fire.parent / 'bootstrap/live/driver.py'
    original = script.read_text()
    point = '    def verify(snapshot):\n'
    assert original.count(point) == 1
    script.write_text(original.replace(point, point +
                      '        if Path("next.fire").exists(): Path("next.fire").replace(source)\n'))
    with session(fire, 'build', 1, CHAIN) as edit:
        edit(CHAIN, first)
        edit(EDIT, during_link=PROGRAM)
        edit(PROGRAM, b'mid() = 1\n')


def checks(fire):
    # Enough new obligations for the incremental worker pool to start.
    program = ''.join(f'def f{i}(a: u64) : u64 requires a < {i+2} ensures result < {i+3} := a + 1\n'
                      for i in range(96))
    program += 'theorem xorX(a: u64) : Bit.xor(a,a) = 0 := by decide\n'
    with session(fire, 'check', 4, program) as edit:
        cold = edit(program)
        assert counts(PROOFS, cold)[1] >= 64, cold
        reused(edit(program))
        # Force worker activation on an edit. The suffix has the same proof
        # questions under new generated names, with an unchanged obligation
        # followed by a false one in the negative variant.
        prefix = ''.join(f'def g{i}(a: u64) : u64 requires a < {i+202} ensures result < {i+203} := a + 1\n'
                         for i in range(96))
        mixed = edit(prefix + program)
        assert counts(PROOFS, mixed)[1] >= 64 and int(MEMORY.search(mixed)[1]) >= 96, mixed
        edit(prefix.replace('a + 1', '1 + a') + program.replace('= 0 := by', '= 1 := by'),
             error=b'cannot prove theorem')
        reused(edit(prefix + program))
        bad = edit(program.replace('result < 98', 'result < 97'), error=b'cannot prove postcondition')
        assert counts(PROOFS, bad)[1] > 0, bad
        reused(edit(program))
        edit(program.replace('= 0 := by', '= 1 := by'), error=b'cannot prove theorem')
        reused(edit(program))


def protocol(fire):
    store = fire.parent / '.fire-build'
    source = fire.parent.parent / 'commands.fire'
    source.write_text(PROGRAM)
    result = subprocess.run([fire, 'check', '--resident', source], input=b'bad\ncheck\nbuild',
                            capture_output=True, timeout=30)
    assert result.returncode == 0 and result.stdout == b'failed\nchecked\nfailed\n', result
    assert len(PROOFS.findall(result.stderr)) == 1, result.stderr

    def run(data):
        return subprocess.run([store / 'firelive', store, '--emit'], input=data,
                              capture_output=True, timeout=30)

    for invalid in ('--system', '--reference', '--incremental', '--not-a-target'):
        result = subprocess.run([store / 'firelive', store, '--emit', invalid],
                                input=b'', capture_output=True, timeout=10)
        assert result.returncode == 2 and not result.stdout, result

    # A large object and a failed parse must leave the next reply aligned.
    requests, replies = bytearray(), bytearray()
    for source in (b''.join(f'#eval {i}\n'.encode() for i in range(12000)), b'def', b'#eval 42\n'):
        ref = subprocess.run([store / 'firec'], input=source, capture_output=True, timeout=30)
        assert ref.returncode == int(source == b'def'), ref
        requests.extend(struct.pack('<Q', len(source)) + source)
        replies.extend(struct.pack('<QQ', ref.returncode, len(ref.stdout)) + ref.stdout)
    result = run(requests)
    assert result.returncode == 0 and result.stdout == replies, result.stderr
    for partial in (b'\x09', struct.pack('<Q', 9) + b'#eval', struct.pack('<Q', 0), struct.pack('<Q', 1114114)):
        result = run(partial)
        assert result.returncode > 0 and not result.stdout, result


def stale_host(fire):
    # A restored older source must not silently reuse a host built earlier.
    host = fire.parent / '.fire-build/firelive'
    override = fire.parent / 'bootstrap/live/queries.fire'
    override.write_bytes(override.read_bytes().replace(b'sys_fire_live_begin()', b'('))
    os.utime(override, (1, 1))
    assert override.stat().st_mtime < host.stat().st_mtime
    result = subprocess.run([fire, 'check', '--resident', 'commands.fire'], cwd=fire.parent.parent,
                            input=b'check\n', capture_output=True, timeout=30)
    assert result.returncode != 0 and b'firec:' in result.stderr and not result.stdout, result


def main():
    if sys.platform not in ('darwin', 'linux'):
        print('SKIP resident sessions require macOS or Linux')
        return
    with tempfile.TemporaryDirectory(prefix='fire-resident-') as tmp:
        fire = driver(ROOT, Path(tmp) / 'tree')
        builds(fire)
        checks(fire)
        protocol(fire)
        stale_host(fire)
    print('Resident builds, checks, proof mutations, watch and protocol passed.')


if __name__ == '__main__':
    main()
