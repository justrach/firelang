#!/usr/bin/env python3
"""Check that the table of capabilities and foreign symbols in examples/tools/README.md is what `./firec --axioms`
says about the six tools today (AGENTS.md rule 10). `--write` puts the current one there."""
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / 'examples/tools/README.md'
HEAD = ['| CLI | Mode / Proof | Capabilities | `external_symbols` | `non_standard_symbols` |', '|---|---|---|---|---|']


def row(tool):
    # The solver has 15 seconds for a proof, which a busy machine may use for something else.
    for _ in range(3):
        r = subprocess.run([str(ROOT / 'firec'), '--axioms', f'examples/tools/pure/{tool}.fire'], cwd=ROOT, capture_output=True, text=True)
        if r.returncode == 0 or 'inconclusive' not in r.stdout + r.stderr:
            break
    assert r.returncode == 0, f'{tool}: {r.stderr or r.stdout}'
    said = dict(re.findall(r'^(mode|proof|capabilities|non_standard_symbols): (.*)$', r.stdout, re.M))
    count = int(re.search(r'^external_symbols \((\d+)\):$', r.stdout, re.M)[1])
    files = re.findall(r'^  \S+ \[(.*)\]$', r.stdout, re.M)
    assert len(files) == count, r.stdout
    parts = ', '.join(f'{files.count(name)} `{name.removeprefix("standard: ")}`' for name in sorted(set(files), key=lambda name: (-files.count(name), name)))
    return f'| `{tool}` | `{said["mode"]}` / `{said["proof"]}` | `{said["capabilities"]}` | {count} ({parts}) | `{said["non_standard_symbols"]}` |'


def main():
    want = ''.join(f'   {line}\n' for line in HEAD + [row(tool) for tool in ('fdu', 'ffd', 'fgrep', 'fjq', 'fawk', 'fsed')])
    text = README.read_text()
    found = re.findall(r'(?m)^   \| CLI \|.*\n(?:   \|.*\n)+', text)
    assert len(found) == 1, 'the README has not one such table'
    if sys.argv[1:] == ['--write']:
        README.write_text(text.replace(found[0], want))
    elif found[0] != want:
        sys.exit(f'FAIL: examples/tools/README.md is not up to date, run {sys.argv[0]} --write. It should say\n{want}')
    print('PASS: the trust table of the six tools')


if __name__ == '__main__':
    main()
