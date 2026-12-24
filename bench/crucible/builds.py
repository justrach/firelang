#!/usr/bin/env python3
"""Build time and size of the contest programs.

    builds.py DIR [DIR ...]      each DIR holds LANG/TASK.EXT, as for grade.py

The languages take turns and the first round is not counted. The size is given as built and after
`strip`, because Rust, Zig and Go leave symbols in a release build. Global caches (the compiled standard
library of Zig and Go) are warm.
"""
from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

import toolchains as tc
from report import NAMES, table


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('dirs', nargs='+', type=Path)
    ap.add_argument('--rounds', type=int, default=3)
    ap.add_argument('--json', type=Path)
    a = ap.parse_args()
    langs = [x for x in tc.LANGS if x != 'rattle' and all((d / x).is_dir() for d in a.dirs)]
    seconds, built, stripped = ({l: {} for l in langs} for _ in range(3))
    with tempfile.TemporaryDirectory(prefix='crucible-builds-') as tmp:
        for d in a.dirs:
            for task in sorted(p.stem for p in (d / 'rust').glob('*.rs')):
                times = {l: [] for l in langs}
                for _ in range(a.rounds + 1):
                    for l in langs:
                        exe = Path(tmp) / f'{l}.exe'
                        exe.unlink(missing_ok=True)
                        t = time.perf_counter()
                        ok, text = tc.build(l, d / l / f'{task}.{tc.EXT[l]}', exe)
                        times[l].append(time.perf_counter() - t)
                        if not ok:
                            raise SystemExit(f'{d}/{l}/{task}: {text[:500]}')
                for l in langs:
                    key, exe = f'{d.name}/{task}', Path(tmp) / f'{l}.exe'
                    seconds[l][key] = statistics.median(times[l][1:])
                    built[l][key] = exe.stat().st_size
                    subprocess.run(['strip', str(exe)], check=True)
                    stripped[l][key] = exe.stat().st_size
                    exe.unlink()
                print(f'{d.name}/{task}', *(f'{l} {seconds[l][key]:.2f} s' for l in langs), flush=True)
    med = lambda v: statistics.median(v.values())
    print()
    table(['', *(NAMES[l] for l in langs)], [
        ['build time, median', *(f'{med(seconds[l]):.2f} s' for l in langs)],
        ['build time, longest', *(f'{max(seconds[l].values()):.2f} s' for l in langs)],
        ['size, median', *(f'{med(built[l]) / 1000:,.0f} kB' for l in langs)],
        ['size after `strip`, median', *(f'{med(stripped[l]) / 1000:,.0f} kB' for l in langs)]])
    if a.json:
        a.json.write_text(json.dumps({'versions': {l: tc.version(l) for l in langs}, 'seconds': seconds,
                                      'bytes': built, 'stripped': stripped}, indent=1) + '\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
