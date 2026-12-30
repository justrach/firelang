"""Observe macOS or Linux CPU idle percentages around a command. Never retry the command."""
import argparse
from datetime import datetime, timezone
import json
import math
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
    # Request CPU and load columns only. A change in the mounted disks can
    # otherwise change the column layout while iostat is running.
    output = subprocess.check_output(
        ['/usr/sbin/iostat', '-C', '-n', '0', '-c', '2', '-w', str(interval)],
        text=True, env={**os.environ, 'LC_ALL': 'C'}, timeout=interval + 10)
    # A terminal resize may repeat the header between readings. Require
    # exactly two readings. The first covers time since boot.
    lines = [line.split() for line in output.splitlines() if line.strip()]
    header = [['cpu', 'load', 'average'], ['us', 'sy', 'id', '1m', '5m', '15m']]
    if len(lines) == 6 and lines[3:5] == header:
        del lines[3:5]
    if (len(lines) != 4 or lines[:2] != header or
            any(len(row) != 6 or not all(x.isdigit() for x in row[:3]) for row in lines[2:])):
        raise ValueError(f'unrecognized macOS iostat columns: {output!r}')
    value = int(lines[3][2])
    if not 0 <= value <= 100:
        raise ValueError('invalid idle percentage')
    return value


def mac_cpu_groups():
    """Best-effort per-core CPU snapshot. Never log names supplied by ps."""
    categories = {
        'indexing': {'mds', 'mds_stores', 'mdworker', 'mdworker_shared', 'corespotlightd'},
        'filesystem': {'fseventsd', 'diskarbitrationd'},
        'signing': {'syspolicyd', 'trustd', 'amfid'},
        'runner': {'Runner.Worker', 'Runner.Listener'},
        'system': {'kernel_task', 'WindowServer', 'launchd', 'logd'},
    }
    labels = {name: group for group, names in categories.items() for name in names}
    try:
        rows = subprocess.check_output(['/bin/ps', '-A', '-o', 'pcpu=,ucomm='],
                                       env={'LC_ALL': 'C'}, stderr=subprocess.DEVNULL,
                                       text=True, timeout=3)
        totals = {}
        for row in rows.splitlines():
            if not row.strip():
                continue
            value, name = row.split(None, 1)
            value = float(value)
            if not math.isfinite(value) or value < 0:
                return None
            # Darwin ps pads the final ucomm column even with no heading.
            group = labels.get(name.rstrip(), 'other')
            totals[group] = totals.get(group, 0.0) + value
        return {group: round(cpu, 1) for group, cpu in totals.items()} or None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def monitor(args, log):
    def record(event, **data):
        print(json.dumps(dict(utc=datetime.now(timezone.utc).isoformat(), event=event, **data)),
              file=log, flush=True)

    def read(phase):
        value = sample(args.interval)
        record(phase, idle_pct=value)
        return value

    def window(phase, number):
        values = [read(phase) for _ in range(args.samples)]
        ok = min(values) >= args.min_idle and median(values) >= args.median_idle
        record('window', phase=phase, minimum=min(values), median=median(values), passed=ok)
        print(f'{phase} idle percentages {values}, passed={ok}', file=sys.stderr)
        # The snapshot follows all samples. It cannot change the decision.
        if not ok and args.diagnose_load and sys.platform == 'darwin':
            record('busy', phase=phase, window=number, cpu_pct_per_core=mac_cpu_groups())
        return ok

    record('policy', source='/proc/stat' if sys.platform == 'linux' else 'iostat',
           interval=args.interval, samples=args.samples, attempts=args.attempts,
           min_idle=args.min_idle, median_idle=args.median_idle, command=args.command)
    for attempt in range(1, args.attempts + 1):
        if window('before', attempt):
            break
        # The hosted Mac can spend twenty minutes waiting for a quiet window.
        # Check only between failed windows. A final idle failure stays final.
        if args.verify_blood_dev and attempt % 4 == 0 and attempt < args.attempts:
            from dropin import build_blood_dev
            try:
                commit = build_blood_dev.verify_dev(args.verify_blood_dev, announce=False)
            except build_blood_dev.DevMoved as moved:
                code = build_blood_dev.STALE_BEFORE_LAUNCH
                record('stale', window=attempt, reason=str(moved), exit=code)
                print(moved, file=sys.stderr)
                return code
            record('verified', window=attempt, commit=commit)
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
    post = window('after', 1)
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
    parser.add_argument('--diagnose-load', action='store_true',
                        help='Record aggregate CPU categories after failed macOS idle windows')
    parser.add_argument('--verify-blood-dev', type=Path, help='Recheck this Blood build every four failed preflight windows')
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
