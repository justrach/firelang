"""Observe macOS or Linux CPU idle percentages around a command. Never retry the command."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
import time


def linux_ticks():
    # Aggregate CPU time through steal. The last two guest columns already
    # contribute to user and nice. Neither I/O wait nor steal counts as idle.
    with Path('/proc/stat').open() as f:
        row = f.readline().split()
    if len(row) < 9 or row[0] != 'cpu':
        raise ValueError('unrecognized Linux CPU counters')
    return [int(n) for n in row[1:9]]


def sample(interval):
    if sys.platform == 'linux':
        before = linux_ticks()
        time.sleep(interval)
        delta = [b - a for a, b in zip(before, linux_ticks())]
        if min(delta) < 0 or sum(delta) == 0:
            raise ValueError('invalid Linux CPU interval')
        return 100 * delta[3] / sum(delta)
    # iostat's first observation is since boot. The final four columns are
    # idle percent and three load averages, independent of the disk count.
    output = subprocess.check_output(
        ['/usr/sbin/iostat', '-c', '2', '-w', str(interval)],
        text=True, env={**os.environ, 'LC_ALL': 'C'}, timeout=interval + 10)
    lines = output.strip().splitlines()
    if len(lines) < 4 or len(lines[-1].split()) < 4 or lines[-3].split()[-4:] != ['id', '1m', '5m', '15m']:
        raise ValueError('unrecognized macOS iostat columns')
    value = int(lines[-1].split()[-4])
    if not 0 <= value <= 100:
        raise ValueError('invalid idle percentage')
    return value


def monitor(args, log):
    def record(event, **data):
        print(json.dumps(dict(utc=datetime.now(timezone.utc).isoformat(), event=event, **data)),
              file=log, flush=True)

    def read(phase):
        value = sample(args.interval)
        record(phase, idle_pct=value)
        return value

    def window(phase):
        values = [read(phase) for _ in range(args.samples)]
        ok = min(values) >= args.min_idle and median(values) >= args.median_idle
        record('window', phase=phase, minimum=min(values), median=median(values), passed=ok)
        print(f'{phase} idle percentages {values}, passed={ok}', file=sys.stderr)
        return ok

    record('policy', source='/proc/stat' if sys.platform == 'linux' else 'iostat',
           interval=args.interval, samples=args.samples, attempts=args.attempts,
           min_idle=args.min_idle, median_idle=args.median_idle, command=args.command)
    for _ in range(args.attempts):
        if window('before'):
            break
    else:
        record('skipped', reason='preflight idle threshold')
        return 75

    # Measurements that overlap the workload include its own CPU usage.
    # Keep them for context. Never use individual values to prune samples.
    record('start')
    child = subprocess.Popen(args.command)
    try:
        while child.poll() is None:
            read('overlap')
    finally:
        record('end', exit=child.wait())
    post = window('after')
    record('summary', exit=child.returncode, quiet_before_and_after=post)
    return child.returncode or (0 if post else 75)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--log', type=Path, required=True, help='New JSONL file')
    parser.add_argument('--min-idle', type=int, required=True)
    parser.add_argument('--median-idle', type=int, required=True)
    parser.add_argument('--interval', type=int, default=5, help='Seconds per observation')
    parser.add_argument('--samples', type=int, default=6, help='Observations per idle window')
    parser.add_argument('--attempts', type=int, default=1, help='Maximum preflight windows')
    parser.add_argument('command', nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.command[:1] == ['--']:
        args.command.pop(0)
    if not args.command or min(args.interval, args.samples, args.attempts) < 1:
        parser.error('give a command and positive counts')
    if not 0 <= args.min_idle <= args.median_idle <= 100:
        parser.error('require 0 <= min-idle <= median-idle <= 100')
    if sys.platform not in ('darwin', 'linux'):
        parser.error('this observer requires macOS or Linux')
    with args.log.open('x', encoding='utf-8') as log:
        return monitor(args, log)


if __name__ == '__main__':
    sys.exit(main())
