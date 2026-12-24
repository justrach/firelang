#!/usr/bin/env python3
"""The only tool a contestant gets: build one program and run it on the examples in the task text.

    attempt.py TASK SOURCE      from inside a run folder that holds run.json

Prints the compiler's diagnostics, or how each example went. Every call is stored with its
source under attempts/, so scores come from this log and not from what a contestant reports.
The hidden cases are not used here.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import toolchains as tc  # noqa: E402

BLOCK = re.compile(r'```(input|output)\n(.*?)```', re.S)


def examples(spec: str) -> list[tuple[bytes, bytes]]:
    blocks = BLOCK.findall(spec)
    assert blocks and len(blocks) % 2 == 0 and all(k == ('input', 'output')[i % 2] for i, (k, _) in enumerate(blocks))
    return [(blocks[i][1].encode(), blocks[i + 1][1].encode()) for i in range(0, len(blocks), 2)]


def clip(data: bytes, limit: int = 600) -> str:
    text = data.decode('utf-8', 'backslashreplace')
    return text if len(text) <= limit else text[:limit] + f'... ({len(data)} bytes)'


def main() -> int:
    root = Path.cwd()
    while not (root / 'run.json').exists():
        if root == root.parent:
            raise SystemExit('run attempt.py inside your run folder')
        root = root.parent
    config = json.loads((root / 'run.json').read_text())
    task, source = sys.argv[1], Path(sys.argv[2])
    if task not in config['tasks']:
        raise SystemExit(f"tasks in this run: {' '.join(config['tasks'])}")
    lang = config['lang']
    folder = root / 'attempts' / task
    folder.mkdir(parents=True, exist_ok=True)
    number = len(list(folder.glob('*.json'))) + 1
    kept = folder / f'{number:03}.{tc.EXT[lang]}'
    kept.write_bytes(source.read_bytes())
    exe = folder / 'program'
    exe.unlink(missing_ok=True)
    t0 = time.perf_counter()
    accepted, diagnostics = tc.build(lang, kept, exe)
    record = {'attempt': number, 'time': time.time(), 'build_s': round(time.perf_counter() - t0, 2),
              'accepted': accepted, 'examples': []}
    if not accepted:
        record['diagnostics'] = diagnostics[-6000:]
        print('BUILD FAILED\n' + diagnostics[:6000])
    else:
        for i, (data, want) in enumerate(examples((HERE / 'tasks' / task / 'spec.md').read_text()), 1):
            try:
                r = subprocess.run([str(exe)], input=data, capture_output=True, timeout=10)
                status = 'ok' if (r.returncode, r.stdout) == (0, want) else f'exit {r.returncode}' if r.returncode else 'wrong output'
                got, err = r.stdout, r.stderr
            except subprocess.TimeoutExpired:
                status, got, err = 'timeout', b'', b''
            record['examples'].append(status)
            print(f'example {i}: {status}')
            if status != 'ok':
                print(f'--- expected\n{clip(want)}\n--- got\n{clip(got)}\n--- stderr\n{clip(err)}')
        exe.unlink(missing_ok=True)
    record['passed'] = accepted and all(s == 'ok' for s in record['examples'])
    (folder / f'{number:03}.json').write_text(json.dumps(record) + '\n')
    print('PASSED the examples' if record['passed'] else 'NOT PASSED')
    return 0 if record['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
