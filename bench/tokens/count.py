#!/usr/bin/env python3
"""Tokens that a model wrote for each snippet, from its log.

    count.py RUNS LOGS --json report.json

RUNS has one folder LANG-MODEL per model and language, with the attempts/ that attempt.py wrote. LOGS has the
*.jsonl logs of Claude Code. A log belongs to the run whose folder its first message names. The API reports the
output tokens of every message, thinking included; nothing here is estimated.

A message counts for the snippet that passes next after it. What was written after the last one passed (the
closing summary) is counted apart, and so is what was written before the first attempt of the first snippet.
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
from datetime import datetime
from pathlib import Path

TASKS = 12                                          # in each set


def messages(log: Path):
    """First user text, then (time, output tokens, new input tokens, input tokens from the cache) per message."""
    first, seen = None, {}
    for line in log.open():
        d = json.loads(line)
        m = d.get('message') or {}
        if d.get('type') == 'user' and first is None:
            c = m['content']
            first = c if isinstance(c, str) else ' '.join(x.get('text', '') for x in c)
        elif d.get('type') == 'assistant':
            u, t = m['usage'], datetime.fromisoformat(d['timestamp']).timestamp()
            old = seen.get(m['id'], (t, 0, 0, 0))
            seen[m['id']] = (t, max(old[1], u['output_tokens']), u.get('input_tokens', 0) + u.get('cache_creation_input_tokens', 0), u.get('cache_read_input_tokens', 0))
    return first or '', sorted(seen.values())


def run(folder: Path, log: list) -> dict:
    tries = sorted((json.loads(p.read_text()) | {'name': p.parent.name} for p in folder.glob('attempts/*/*.json')), key=lambda a: a['time'])
    out, at = {}, 0
    for a in tries:
        s = out.setdefault(a['name'], {'attempts': 0, 'build_failures': 0, 'solved': False})
        if s['solved']:
            continue
        s['attempts'] += 1
        s['build_failures'] += a['result'] == 'build'
        if a['result'] == 'passed':
            # The message that asked for this attempt began before it.
            end = next((i for i, m in enumerate(log) if m[0] > a['time']), len(log))
            s |= {'solved': True, 'first_try': s['attempts'] == 1, 'tokens': sum(m[1] for m in log[at:end]),
                  'bytes': max(folder.glob(f"attempts/{a['name']}/{a['attempt']:03}.[!j]*")).stat().st_size}
            at = max(at, end)
    start = tries[0]['time'] if tries else 0
    return {'snippets': out, 'solved': sum(s['solved'] for s in out.values()), 'first_try': sum(s.get('first_try', False) for s in out.values()),
            'output_tokens': sum(m[1] for m in log), 'before_first_attempt': sum(m[1] for m in log if m[0] < start), 'after_last': sum(m[1] for m in log[at:]),
            'input_tokens': sum(m[2] for m in log), 'cached_input_tokens': sum(m[3] for m in log), 'messages': len(log)}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('runs', type=Path)
    ap.add_argument('logs', type=Path)
    ap.add_argument('--json', type=Path)
    a = ap.parse_args()
    logs = [messages(p) for p in a.logs.rglob('*.jsonl') if p.stat().st_size < 50_000_000]
    report = {}
    for folder in sorted(p.parent for p in a.runs.glob('*/run.json')):
        mine = [log for first, log in logs if re.search(re.escape(f'/runs/{folder.name}') + r'(?![\w-])', first)]
        if not mine or not (folder / 'attempts').exists():
            continue
        assert len(mine) == 1, f'{len(mine)} logs for {folder.name}'
        r = report[folder.name] = run(folder, mine[0])
        middle = [s['tokens'] for s in r['snippets'].values() if s['solved']]
        print(f"{folder.name:18} {r['output_tokens']:7} tokens, {r['solved']:2} of {TASKS} solved, {r['first_try']:2} at the first try, "
              f"median {statistics.median(middle) if middle else 0:.0f} per snippet, {r['input_tokens']:7} read")
    if a.json:
        a.json.write_text(json.dumps(report, indent=1) + '\n')


if __name__ == '__main__':
    main()
