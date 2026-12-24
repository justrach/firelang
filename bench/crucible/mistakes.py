#!/usr/bin/env python3
"""Tables of track B: mistakes.py mistakes.json (from mutate.py)."""
from __future__ import annotations

import json
import sys
from collections import Counter

from mutate import BUILDS, KINDS
from report import share, table

NAMES = {'fire': 'Fire', 'rust': 'Rust', 'rust+checks': 'Rust, overflow checks', 'zig': 'Zig ReleaseFast',
         'zig+checks': 'Zig ReleaseSafe', 'go': 'Go'}
WHAT = (('compiler', 'does not build'), ('stopped', 'stops with an error'), ('hangs', 'more than 10 s'),
        ('silent', '**silent: wrong output**'), ('no effect', 'no effect'))


def main() -> int:
    data = json.load(open(sys.argv[1]))
    builds = [b for l in data['versions'] for b in BUILDS[l]]
    rows = {b: [e for e in data['edits'] if e['lang'] == b.split('+')[0]] for b in builds}
    count = {b: Counter(e['results'][b][0] for e in rows[b]) for b in builds}
    print(f"Seed {data['seed']}, up to {data['each']} edits of each of the {len(KINDS)} kinds in each program.\n")
    table(['', *(NAMES[b] for b in builds)],
          [['edits', *(str(len(rows[b])) for b in builds)]]
          + [[text, *(share(count[b][key], len(rows[b])) for b in builds)] for key, text in WHAT])
    print('Silent, by kind of edit:\n')
    table(['', *(NAMES[b] for b in builds)], [[k, *(
        '{}/{}'.format(sum(e['results'][b][0] == 'silent' for e in rows[b] if e['kind'] == k), sum(e['kind'] == k for e in rows[b]))
        for b in builds)] for k in KINDS])
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
