"""Check compact development measurements offline. No builds or timing runs."""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path

import scoring

ROOT = Path(__file__).resolve().parent
KEYS = ['auto', 'scope', 'm0', 'm1', 'm2', 'm3']
RECOVERY = '10195be2b518191597f09402967f307f71c2900b24b9708541e8c2eaf9fc3eb6'


def journal(name, reader, records):
    """Expand the shared source, executable, counter and recovery receipts."""
    for n in range(scoring.rounds):
        for history in scoring.groups(n):
            for i in range(4):
                study, number, t, index, order, *values = next(reader)
                assert [study, number, t, index] == [name, str(n), history, str(i)]
                order = order.split()
                assert order == scoring.order(KEYS, t, n, i)
                times = dict(zip(KEYS, map(float, values), strict=True))
                assert all(math.isfinite(x) and x > 0 for x in times.values())
                entry = records[t, i]
                residents = [key for key in order if key != 'auto']
                if i == 0:
                    opened = residents
                yield dict(n=n, t=t, i=i, rev=entry['rev'],
                           ms={key: times[key] for key in order},
                           src=entry['src'], order=order,
                           exe=dict.fromkeys(order, entry['exe']),
                           counts=dict.fromkeys(residents, entry['counts']))
            yield dict(n=n, t=history, recovered=dict.fromkeys(opened, RECOVERY))


def verify(details=None):
    if not __debug__:
        raise SystemExit('Run with assertions enabled.')
    records = json.loads((ROOT / 'records.json').read_text())
    lookup = {(r['t'], r['i']): r for r in records}
    assert len(records) == len(lookup) == len({r['rev'] for r in records}) == 20
    studies = json.loads((ROOT / 'studies.json').read_text())
    assert len(studies) == 13
    with (ROOT / 'builds.csv').open(newline='') as fp:
        reader = csv.reader(fp)
        assert next(reader) == ['study', 'round', 'history', 'revision', 'order', *KEYS]
        for name, plan in studies.items():
            rows = list(journal(name, reader, lookup))
            raw = ''.join(json.dumps(r) + '\n' for r in rows).encode()
            assert hashlib.sha256(raw).hexdigest() == plan['journal_sha256'], name
            score = scoring.performance(rows, KEYS, plan['extra'])
            assert score['unmet'] == plan['unmet'] and all(score['unmet'].values()), name
            if details == name:
                print(json.dumps(score, indent=2))
        assert next(reader, None) is None
    if details is None:
        print('PASS 13 journals, 9,360 builds, 1,950 recovery checks and 52 decisions')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--details', choices=json.loads((ROOT / 'studies.json').read_text()))
    verify(parser.parse_args().details)
