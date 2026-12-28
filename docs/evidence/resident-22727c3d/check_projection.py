#!/usr/bin/env python3
"""Check that an unchanged remainder expression cannot authorize a stale rewrite."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from check_state import check
from resume import COMMON, PROFILE


def edits():
    from check_live_batch import PREFIX
    guards = ('x <= y && y > 0', 'y > 0', 'y >= 0', 'x <= y && y > 0',
              'y > 10 && x < 20', 'x <= y && y > 0')
    for guard in guards:
        yield PREFIX + f"""def main(x: u64, y: u64) : u64
  requires {guard}
  -- This expression is unchanged even when its local proof context changes.
  := x % y
-- The source window around its operator stays identical across revisions.
""", guard == 'y >= 0'


def stale(fire, settings, target, phase, work):
    from build_edits import resident_session
    from tune_resident import request
    work.mkdir()
    src, output, fresh, trace = (work / n for n in ('app.fire', 'live.o', 'fresh.o', 'events'))
    env = dict(settings, FIRE_LIVE_PHASE=str(phase), FIRE_PAIR_LOG=str(trace))
    plain = dict(settings, FIRE_CACHE='0', FIRE_CACHE_STATS='0')
    flags = ['--target', target, '--lib', 'demo', src, '-o']
    cases = list(edits())
    windows = set()
    for body, _ in cases:
        data = body.encode()
        pos = data.rindex(b'%')
        windows.add(data[pos-32:pos+32])
    assert len(windows) == 1 and len(windows.pop()) == 64
    src.write_text(cases[0][0])
    previous = None
    route = 'shadow' if phase == 1 else 'fallback'
    with resident_session([fire, 'build', '--resident', *flags, output], env, work / 'log') as live:
        for i, (body, invalid) in enumerate(cases):
            src.write_text(body)
            trace.write_text('')
            fresh.unlink(missing_ok=True)
            ref = subprocess.run([fire, 'build', *flags, fresh], env=plain, capture_output=True,
                                 text=True, timeout=120)
            status, _, log = request(live)
            events = [json.loads(line) for line in trace.read_text().splitlines()]
            context = target, phase, i, ref.stderr, status, log, events
            if invalid:
                assert ref.returncode == 1 and status == 'failed\n', context
                diagnostic = ref.stderr.splitlines()[0]
                assert 'cannot prove divisor is nonzero' in diagnostic and diagnostic in log.splitlines(), context
                assert previous and output.read_bytes() == previous, context
                assert not any(e['event'] == 'adopt' for e in events), context
                continue
            assert ref.returncode == 0 and status == 'built\n', context
            previous = output.read_bytes()
            assert previous and previous == fresh.read_bytes(), context
            if i == 0:
                assert not events, context
                continue
            assert len(events) == 1, context
            event = events[0]
            assert event['event'] == route and not event['exit'], context
            assert not event['input'] and not event['match'] and not event['received'], context
    print(f'PASS {target} · {route} · four mismatches, five fresh matches, rejection and recovery')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('projection', type=Path)
    tree = cli.parse_args().projection.resolve()
    if not __debug__ or not (tree / 'bootstrap/live/builtin.h').is_file() or not (tree / '.fire-build/firec').is_file():
        cli.error('Use a bootstrapped projection tree with Python assertions enabled.')
    sys.path.insert(0, str(tree / 'bench'))
    from elite_search import Variant
    with TemporaryDirectory(prefix='fire-test-projection-') as tmp:
        work = Path(tmp).resolve()
        fire, env = Variant.parse(PROFILE).setup(work / 'host', tree)
        env.update({'FIRE_LIVE_' + k: str(v) for k, v in COMMON.items()})
        env.update(FIRE_LIVE_PHASE='2', FIRE_LIVE_WORD_FIRST='1', FIRE_LIVE_BUILTIN='1', FIRE_LIVE_REAP='1')
        subprocess.run(['sh', 'bootstrap/build-live.sh'], cwd=fire.parent, env=env,
                       check=True, stdout=sys.stderr)
        for target in ('macos-arm64', 'linux-x64', 'windows-x64'):
            # Require a positive example of checked reuse as well.
            check(fire, env, target, False, work / target)
            for phase in (1, 2):
                stale(fire, env, target, phase, work / f'{target}-{phase}')


if __name__ == '__main__':
    main()
