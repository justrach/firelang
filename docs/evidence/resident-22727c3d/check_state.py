#!/usr/bin/env python3
"""Exercise checked preview reuse and fallback on a private copy of a restored state tree."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from resume import COMMON, PROFILE


def corrupt_snapshot(host):
    # Only the disposable test host contains this edit. A different source
    # byte must prevent reuse, even when the emitted object would be correct.
    path = host / 'bootstrap/live/pair.h'
    marker = '    atomic_store_explicit(&t->ready,1,memory_order_release);'
    text = path.read_text()
    assert text.count(marker) == 1
    path.write_text(text.replace(marker, '    t->source[0] ^= 1;\n' + marker))


def cases():
    from check_live_batch import PREFIX
    yield PREFIX + 'def main(x: u64, y: u64) : u64 requires y > 0 := x % y\n', False
    # Changing only leaf can invalidate the subtraction in the unchanged caller.
    for result in (11, 14, 16, 13):
        yield PREFIX + f"""def leaf(x: u64) : u64 := if x < 16 then {result} else 16
def through(x: u64) : u64 := leaf(11)
def main(x: u64) : u64 requires x < 20 :=
  let y := through(x);
  15 - y
""", result == 16


def check(fire, settings, target, corrupt, work):
    from build_edits import resident_session
    from tune_resident import request
    work.mkdir()
    src, output, expected = (work / n for n in ('app.fire', 'live.o', 'reference.o'))
    trace = work / 'events'
    env = dict(settings, FIRE_PAIR_LOG=str(trace))
    plain = dict(settings, FIRE_CACHE='0', FIRE_CACHE_STATS='0')
    flags = ['--target', target, '--lib', 'demo', src, '-o']
    examples = list(cases())
    src.write_text(examples[0][0])
    previous = None
    witnessed = 0
    with resident_session([fire, 'build', '--resident', *flags, output], env, work / 'log') as live:
        for i, (body, invalid) in enumerate(examples):
            trace.write_text('')
            src.write_text(body)
            expected.unlink(missing_ok=True)
            ref = subprocess.run([fire, 'build', *flags, expected], env=plain, capture_output=True,
                                 text=True, timeout=120)
            status, _, log = request(live)
            events = [json.loads(line) for line in trace.read_text().splitlines()]
            context = target, corrupt, i, ref.stderr, status, log, events
            if invalid:
                assert ref.returncode == 1 and status == 'failed\n', context
                first = ref.stderr.splitlines()[0]
                assert 'cannot prove subtraction stays nonnegative' in first and first in log.splitlines(), context
                assert previous and output.read_bytes() == previous, context
                assert not any(e['event'] == 'adopt' for e in events), context
                continue
            assert ref.returncode == 0 and status == 'built\n', context
            previous = output.read_bytes()
            assert previous and previous == expected.read_bytes(), context
            if i == 0:
                assert not events, context
                continue
            assert len(events) == 1, context
            event = events[0]
            if event['event'] == 'adopt':
                assert not corrupt and event['match'] and event['input'] and not event['exit'], context
                witnessed += 1
            else:
                assert event['event'] == 'fallback' and not event['input'] and not event['received'], context
                if corrupt and not event['exit']:
                    witnessed += 1
    # A timeout triggers a safe fallback but cannot demonstrate the intended route.
    route = 'source mismatch' if corrupt else 'checked reuse'
    assert witnessed, (target, route, 'intended route never observed')
    print(f'PASS {target} · {route} · {witnessed} observed · four object matches, rejection and recovery')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('state', type=Path)
    tree = cli.parse_args().state.resolve()
    if not __debug__ or not (tree / 'bootstrap/live/pair.h').is_file() or not (tree / '.fire-build/firec').is_file():
        cli.error('Use a bootstrapped state tree with Python assertions enabled.')
    sys.path.insert(0, str(tree / 'bench'))
    from elite_search import Variant
    for corrupt in (False, True):
        with TemporaryDirectory(prefix='fire-test-state-') as tmp:
            directory = Path(tmp).resolve()
            fire, env = Variant.parse(PROFILE).setup(directory / 'host', tree)
            env.update({'FIRE_LIVE_' + k: str(v) for k, v in COMMON.items()})
            env.update(FIRE_LIVE_PHASE='2', FIRE_LIVE_WORD_FIRST='1')
            if corrupt:
                corrupt_snapshot(fire.parent)
            subprocess.run(['sh', 'bootstrap/build-live.sh'], cwd=fire.parent, env=env,
                           check=True, stdout=sys.stderr)
            for target in ('macos-arm64', 'linux-x64', 'windows-x64'):
                check(fire, env, target, corrupt, directory / target)


if __name__ == '__main__':
    main()
