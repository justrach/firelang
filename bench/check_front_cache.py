#!/usr/bin/env python3
"""Check resident parser, type and proof reuse against fresh compiler runs.

check_resident.session checks every edit's diagnostic or complete object
against a nonincremental build, including preservation of the last good file.
"""
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile

from build_edits import ROOT, driver
from check_resident import counts, session
from dropin.pipe_run import run_with_input

FRONT = re.compile(rb'^front cache: parsed=(\d+) typed=(\d+) proved=(\d+)\n', re.MULTILINE)


def bump(i):
    return (f'def bump{i}(x: u64, go: bool) : u64 requires x < 100 ensures result <= {99 + i} :=\n'
            f'  let y := x + {i}; if go then y else x\n')


SERIES = ''.join(bump(i) for i in range(1, 9)) + 'def main() : u64 := bump8(10, 1 < 2)\n'
BINDINGS = '''def retain(x: u64, y: u64) : u64 requires x < y ensures result = x :=
  let z := x; let x := y; if x > z then z else x
def main() : u64 := retain(3, 4)
'''
GAP = '''def gap(x: u64, y: u64) : u64 requires x >= y ensures result <= x := x - y
def main() : u64 := gap(7, 3)
'''
FORWARD = '''def caller(x: u64) : u64 := later(x)
def relay(x: u64) : u64 := caller(x)
def later(x: u64) : u64 := x / 2
theorem half() : relay(18) = 9 := by decide
def main() : u64 := relay(18)
'''
LITERALS = '''def pick(b: Bytes) : u64 := if byteLen(b) > 1 then byteGet(b, 1) else 0
def text() : u64 := pick(lit("A\\nB"))
def main() : u64 := if text() = 10 then pick(lit("X!Y")) else 0
'''
BUFFER = '''def consume(b: ByteBuf) : ByteBuf := { change(b); b }
def change(b: ByteBuf) : ByteBuf := b
def second(b: ByteBuf) : u64 := 0
def main() : u64 := 0
'''
CUSTOM = '''def g(x: u64) : u64 throws [Odd] := if x = 0 then throw Odd else x
def main() : u64 := try g(0) catch Odd then 1
'''


def reuse(edit):
    cold = edit(SERIES)
    assert counts(FRONT, cold) == (0, 0, 0), cold
    warm = edit(SERIES)
    assert min(counts(FRONT, warm)) > 0, warm
    changed = edit(SERIES.replace('x + 8', 'x + 7'))
    assert min(counts(FRONT, changed)) > 0, changed

    # A single changed byte must invalidate the right obligation or binding.
    edit(SERIES.replace('x + 8', 'x + 9'), error=b'cannot prove postcondition')
    edit(SERIES.replace('x + 8', 'a + 8'), error=b'unknown variable')
    edit(SERIES)
    edit(SERIES.replace('<= 107', '<= 106'), error=b'cannot prove postcondition')
    edit(SERIES.replace('x < 100', 'x < 101', 1), error=b'cannot prove postcondition')
    edit(SERIES.replace('if go then', 'if x then', 1), error=b'expected bool')
    edit(SERIES)

    # Move the source locations of every declaration, then only the tail.
    moved = edit('-- heading\n\n' + SERIES)
    assert counts(FRONT, moved)[0] == 0, moved
    shifted = SERIES.replace('def bump8', '\n-- inserted\n  def bump8')
    edit(shifted)
    edit(shifted.replace('x + 8', 'x + 9'), error=b'cannot prove postcondition')
    edit(shifted.replace('def main', 'deff main'), error=b"expected 'def'")
    edit(SERIES)


def dependencies(edit):
    # Identical operator trees can refer to different variables. The
    # template must use the current bindings in both the body and contract.
    edit(BINDINGS)
    edit(BINDINGS)
    edit(bump(31) + BINDINGS)  # Relocate the shadowed parameter and both let bindings.
    edit(BINDINGS.replace('z := x', 'z := y'), error=b'cannot prove postcondition')
    edit(BINDINGS.replace('result = x', 'result = y'), error=b'cannot prove postcondition')
    edit(BINDINGS.replace('x > z', 'z > x'), error=b'cannot prove postcondition')
    edit(BINDINGS)
    edit(GAP)
    edit(GAP.replace('x - y', 'y - x'), error=b'cannot prove subtraction stays nonnegative')
    edit(GAP)

    # Both callers stay byte-identical. A changed forward reference can
    # still invalidate earlier type or proof decisions.
    edit(FORWARD)
    edit(FORWARD)
    edit(FORWARD.replace('x / 2', 'x / 3'), error=b'cannot prove theorem')
    edit(FORWARD.replace('def later', 'def other'), error=b'unknown function')
    edit(FORWARD.replace(':= x / 2', 'requires x < 18 := x / 2'), error=b'cannot prove call requirement')
    edit(FORWARD.replace('later(x: u64) : u64 := x / 2', 'later(x: bool) : u64 := if x then 1 else 2'),
         error=b'expected bool')
    edit(FORWARD.replace('x / 2', 'x / 3').replace('= 9', '= 6'))
    edit(FORWARD)

    # Statement syntax consults the names of later ByteBuf-returning
    # functions. Keep the count constant while changing which name qualifies.
    edit(BUFFER)
    edit(BUFFER.replace('change(b: ByteBuf) : ByteBuf := b', 'change(b: ByteBuf) : u64 := 0')
         .replace('second(b: ByteBuf) : u64 := 0', 'second(b: ByteBuf) : ByteBuf := b'))
    edit(BUFFER)


def literals(edit):
    # Restore escaped literal bytes from the prefix while allocating fresh
    # ones in the suffix. Switch order, length and offsets across edits.
    edit(LITERALS)
    edit(LITERALS.replace('X!Y', 'XY'))
    edit(LITERALS.replace('A\\nB', 'A\\tB').replace('X!Y', 'X..longer..Y'))
    edit(LITERALS.replace('A\\nB', 'AB'))
    edit(LITERALS)


def custom_errors(edit):
    # A restored declaration must agree with the current mapping from
    # error names to tags, even if the suffix introduces another name.
    edit(CUSTOM)
    edit(CUSTOM)
    edit(CUSTOM.replace('then 1', 'then 2'))
    extra = 'def h(x: u64) : u64 throws [Other] := if x = 0 then throw Other else x\n'
    changed = CUSTOM.replace('def main', extra + 'def main')
    edit(changed)
    edit(changed.replace('Other', 'Another'))
    edit(changed.replace('catch Odd', 'catch Other'), error=b'this call does not throw')
    edit(CUSTOM)


def workers(edit):
    # Cross the threshold for parallel proving with new declarations. Shift
    # the existing bindings, then break the last contract at its new offset.
    long = ''.join(bump(i) for i in range(101, 197)) + SERIES
    edit(SERIES)
    edit(long)
    warm = edit(long)
    assert min(counts(FRONT, warm)) > 0, warm
    edit(long.replace('x + 8;', 'x + 9;'), error=b'cannot prove postcondition')
    edit(long)


def standalone(fire):
    # The CLI appends #std. Isolate reuse in the user's code so standard
    # library hits cannot satisfy the counter checks. Then vary a final
    # token whose end was determined by reaching EOF.
    store = fire.parent / '.fire-build'
    requests, replies = bytearray(), bytearray()
    sources = [SERIES, SERIES, SERIES.replace('x + 8', 'x + 7')]
    sources.extend('def main() : u64 := ' + tail for tail in ('1', '10', '10 / 2', '10 /', '10 / 2', '1'))
    for text in sources:
        source = text.encode()
        fresh = subprocess.run([store / 'firec'], input=source, capture_output=True, timeout=30)
        assert fresh.returncode == int(text.endswith('/')), fresh
        requests.extend(struct.pack('<Q', len(source)) + source)
        replies.extend(struct.pack('<QQ', fresh.returncode, len(fresh.stdout)) + fresh.stdout)
    live = run_with_input([store / 'firelive', store, '--emit'], input=requests, capture_output=True,
                          env={**os.environ, 'FIRE_JOBS': '1', 'FIRE_CACHE_STATS': '1'}, timeout=30)
    assert live.returncode == 0 and live.stdout == replies, live.stderr
    stats = [tuple(map(int, row)) for row in FRONT.findall(live.stderr)]
    assert len(stats) == len(sources) and stats[0] == (0, 0, 0), live.stderr
    assert min(stats[1]) > 0 and min(stats[2]) > 0, stats


def verification(fire):
    # Check the opt-in clean comparison on real calls, then corrupt the
    # transport in this disposable driver to force each disagreement.
    source = fire.parent / 'verify.fire'
    output = fire.parent / 'verify.obj'
    source.write_text(SERIES)
    env = {**os.environ, 'FIRE_CACHE_VERIFY': '1', 'FIRE_JOBS': '1'}
    build = [fire, 'build', '--resident', '--target', 'linux-x64', '--lib', 'audit', source, '-o', output]
    check = [fire, 'check', '--resident', source]

    def invoke(cmd, inputs):
        return subprocess.run(cmd, input=inputs, env=env, capture_output=True, timeout=60)

    run = invoke(build, b'build\nbuild\n')
    assert run.returncode == 0 and run.stdout == b'built\nbuilt\n', run
    previous = output.read_bytes()
    run = invoke(check, b'check\n')
    assert run.returncode == 0 and run.stdout == b'checked\n', run
    source.write_text(SERIES.replace('x + 8', 'x + 9'))
    run = invoke(check, b'check\n')
    assert run.returncode == 0 and run.stdout == b'failed\n' and b'cannot prove postcondition' in run.stderr, run
    source.write_text(SERIES)
    script = fire.parent / 'bootstrap/live/driver.py'
    original = script.read_text()
    needle = 'return None if status else data'
    assert original.count(needle) == 1
    script.write_text(original.replace(needle, 'return None if not data else bytes([data[0] ^ 1]) + data[1:]'))
    run = invoke(build, b'build\n')
    assert run.returncode == 1 and run.stdout == b'failed\n' and b'object differs at byte 0' in run.stderr, run
    assert output.read_bytes() == previous
    run = invoke(check, b'check\n')
    assert run.returncode == 1 and run.stdout == b'failed\n' and b'verdicts differ' in run.stderr, run


def main():
    if sys.platform not in ('darwin', 'linux'):
        print('SKIP resident sessions require macOS or Linux')
        return
    with tempfile.TemporaryDirectory(prefix='fire-front-') as tmp:
        fire = driver(ROOT, Path(tmp) / 'tree')
        for target in ('linux-x64', 'macos-arm64', 'windows-x64'):
            with session(fire, 'build', 1, SERIES, '--target', target, library=True) as edit:
                reuse(edit)
                dependencies(edit)
                literals(edit)
                custom_errors(edit)
        with session(fire, 'check', 4, SERIES) as edit:
            reuse(edit)
            dependencies(edit)
            custom_errors(edit)
            workers(edit)
        standalone(fire)
        verification(fire)
    print('Resident parsing, type checking and proof construction match fresh runs.')


if __name__ == '__main__':
    main()
