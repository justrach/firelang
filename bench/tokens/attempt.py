#!/usr/bin/env python3
"""The only tool a model gets here: build one snippet and run all its tests.

    attempt.py SNIPPET SOURCE      from inside a run folder that holds run.json

run.json is {"lang": "fire"}, with "set": "held_out" for the second set and "third" for the third. Prints PASSED, the compiler's messages,
or the first test that went wrong. Every call is stored with its time and source under attempts/; count.py joins
them with the token counts of the model's log.
"""
from __future__ import annotations

import importlib
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / 'crucible')]
import toolchains as tc  # noqa: E402


def clip(data: bytes, other: bytes, limit: int = 400) -> str:
    """The text from the line before the first difference on."""
    at = next((i for i, (x, y) in enumerate(zip(data, other)) if x != y), min(len(data), len(other)))
    start = max(data.rfind(b'\n', 0, max(data.rfind(b'\n', 0, at), 0)) + 1, at - limit // 2, 0)
    text = data[start:start + limit].decode('utf-8', 'backslashreplace')
    return ('...' if start else '') + text + ('...' if len(data) > start + limit else '')


def main() -> int:
    root = Path.cwd()
    config = json.loads((root / 'run.json').read_text())
    name, source = sys.argv[1], Path(sys.argv[2])
    chosen = importlib.import_module(config.get('set', 'snippets'))
    if name not in chosen.SNIPPETS:
        raise SystemExit(f"snippets: {' '.join(chosen.SNIPPETS)}")
    lang = config['lang']
    folder = root / 'attempts' / name
    folder.mkdir(parents=True, exist_ok=True)
    number = len(list(folder.glob('*.json'))) + 1
    kept, exe = folder / f'{number:03}.{tc.EXT[lang]}', folder / 'program'
    kept.write_bytes(source.read_bytes())
    exe.unlink(missing_ok=True)
    record = {'attempt': number, 'time': time.time(), 'result': 'passed'}
    accepted, diagnostics = tc.build(lang, kept, exe)
    if not accepted:
        record |= {'result': 'build', 'diagnostics': diagnostics[-6000:]}
        print('BUILD FAILED\n' + diagnostics[:6000])
    else:
        all_ = chosen.tests(name)
        for i, (data, want) in enumerate(all_, 1):
            try:
                r = subprocess.run([str(exe)], input=data, capture_output=True, timeout=10)
                got, err = r.stdout, r.stderr
                status = '' if (r.returncode, got) == (0, want) else f'exit status {r.returncode}' if r.returncode else 'wrong output'
            except subprocess.TimeoutExpired:
                status, got, err = 'more than 10 seconds', b'', b''
            if status:
                record |= {'result': 'wrong', 'test': i, 'status': status}
                print(f'TEST {i} of {len(all_)}: {status}\n--- input ({len(data)} bytes)\n{clip(data, b"")}\n--- expected\n{clip(want, got)}\n--- got\n{clip(got, want)}')
                if err:
                    print(f'--- stderr\n{clip(err, b"")}')
                break
        else:
            print('PASSED')
        exe.unlink(missing_ok=True)
    (folder / f'{number:03}.json').write_text(json.dumps(record) + '\n')
    return 0 if record['result'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
