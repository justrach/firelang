#!/usr/bin/env python3
"""Held-out multi-file token-efficiency benchmark for Fire Code Mode.

Offline mode (default): compares raw full-file read bytes against `./firec code --local`
Code Mode projections across 5 realistic tasks (zero API calls).
Live mode (`--live`): runs each task end-to-end against a real model route with strict
read-only approval (no shell/edits/writes) and records requests, tool_bytes, request_bytes,
input_tokens, cached/uncached, and output_tokens.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import pty
import re
import secrets
import signal
import subprocess
import sys
import tempfile
import time
import tty

sys.path.insert(0, str(Path(__file__).resolve().parent))
from code_walkthrough import receive, PROMPT

ASTRA = 'chatgpt-new/gpt-6.3-astra'
FILE_QUESTION = b'  Allow this file operation and share its result? [y/N] '
USAGE = re.compile(rb'  \[input (\d+) \| cached (?:unknown|(\d+) \(\d+%\) \| uncached \d+) \| output (\d+)\]')


def _pad_py(module_doc: str, stage_id: str, helper_prefix: str, target_code: str, n_pad: int = 36) -> str:
    lines = [f'"""{module_doc}"""', 'from __future__ import annotations', 'import math', '']
    for i in range(14):
        lines.append(f'{helper_prefix}_CONST_{i:02d} = {(i * 19 + 7) % 97}')
    lines.append(f'STAGE_ID = "{stage_id}"')
    lines.append('')
    for i in range(n_pad):
        lines.append(f'def _{helper_prefix}_pad_{i:02d}(v: int) -> int: return (v + {i * 3 + 1}) & 0xFFFF')
    lines.append('')
    lines.append(target_code)
    lines.append('')
    for i in range(12):
        lines.append(f'def _{helper_prefix}_tail_{i:02d}(x: int) -> int: return x ^ {i + 5}')
    return '\n'.join(lines) + '\n'


def build_task(root: Path, name: str):
    if name == 'arch':
        tags = [secrets.token_hex(4) for _ in range(4)]
        files = {
            'ingest.py': _pad_py(
                'Raw event ingestion module with bounded ring buffering.', tags[0], 'ing',
                'def collect_events(raw_lines: list[str]) -> list[str]:\n'
                '    """Strip comments and blank lines from incoming raw event records."""\n'
                '    return [ln.strip() for ln in raw_lines if ln.strip() and not ln.startswith("#")]',
                n_pad=40),
            'parse.py': _pad_py(
                'Structured event parser turning raw records into typed tuples.', tags[1], 'prs',
                'def decode_records(lines: list[str]) -> list[tuple[str, int]]:\n'
                '    """Split each line on colon and convert the numeric weight."""\n'
                '    return [(k, int(v)) for k, v in (ln.split(":", 1) for ln in lines)]',
                n_pad=45),
            'score.py': _pad_py(
                'Scoring stage applying bounded integer weighting.', tags[2], 'scr',
                'def rank_records(items: list[tuple[str, int]]) -> list[tuple[int, str]]:\n'
                '    """Sort decoded items by descending integer weight."""\n'
                '    return sorted(((w * 2, k) for k, w in items), reverse=True)',
                n_pad=50),
            'report.py': _pad_py(
                'Pipeline entrypoint orchestrating ingest, parse, and score.', tags[3], 'rpt',
                'from ingest import collect_events\nfrom parse import decode_records\nfrom score import rank_records\n\n'
                'def build_report(raw_lines: list[str]) -> list[tuple[int, str]]:\n'
                '    """Run collect_events -> decode_records -> rank_records end to end."""\n'
                '    return rank_records(decode_records(collect_events(raw_lines)))',
                n_pad=38),
        }
        for fname, content in files.items():
            (root / fname).write_text(content)
        raw_bytes = sum(len(v.encode()) for v in files.values())
        tag_str = ' '.join(tags)
        prompts = [
            ('Read only. Inspect ingest.py, parse.py, score.py, and report.py. '
             'In one sentence explain how build_report flows from input to output, naming all four primary functions '
             '(collect_events, decode_records, rank_records, build_report). Do not mention STAGE_ID values.',
             lambda s: all(f in s for f in ('collect_events', 'decode_records', 'rank_records', 'build_report'))
             and not any(t in s for t in tags)),
            ('From the saved snapshots (without rereading files), reply with ONLY the four STAGE_ID values '
             'in order ingest, parse, score, report separated by single spaces.',
             lambda s: s == tag_str),
        ]
        old_code = (
            'let a := read_file("ingest.py"); let b := read_file("parse.py"); '
            'let c := read_file("score.py"); let d := read_file("report.py"); '
            'print(grep(a,"def collect_events")); print(grep(b,"def decode_records")); '
            'print(grep(c,"def rank_records")); print(grep(d,"def build_report"))'
        )
        new_code = (
            'let a := peek("ingest.py", 0); let b := peek("parse.py", 0); '
            'let c := peek("score.py", 0); let d := peek("report.py", 0); '
            'print(around(a,"def collect_events",0,3))\n'
            'print(around(b,"def decode_records",0,3))\n'
            'print(around(c,"def rank_records",0,3))\n'
            'print(around(d,"def build_report",0,3))'
        )
        return files, raw_bytes, prompts, old_code, new_code

    if name == 'keys4':
        vals = [secrets.token_hex(4) for _ in range(4)]
        fnames = ['api.env', 'db.env', 'cache.env', 'queue.env']
        keys = ['API_REGION_ID', 'DB_SHARD_ID', 'CACHE_POOL_ID', 'QUEUE_LANE_ID']
        files = {}
        for idx, (fn, key, val) in enumerate(zip(fnames, keys, vals)):
            rows = [f'OPT_{j:02d}=val_{idx}_{j:02d}' for j in range(55)]
            rows[28 + idx * 4] = f'{key}={val}'
            files[fn] = '\n'.join(rows) + '\n'
            (root / fn).write_text(files[fn])
        raw_bytes = sum(len(v.encode()) for v in files.values())
        expected = ' '.join(vals)
        prompts = [
            ('Read only. Fetch API_REGION_ID from api.env, DB_SHARD_ID from db.env, CACHE_POOL_ID from cache.env, '
             'and QUEUE_LANE_ID from queue.env. Reply with ONLY those four values separated by single spaces.',
             lambda s: s == expected),
        ]
        old_code = (
            'let a := read_file("api.env"); let b := read_file("db.env"); '
            'let c := read_file("cache.env"); let d := read_file("queue.env"); '
            'print(lookup(a,"API_REGION_ID")); print(lookup(b,"DB_SHARD_ID")); '
            'print(lookup(c,"CACHE_POOL_ID")); print(lookup(d,"QUEUE_LANE_ID"))'
        )
        new_code = (
            'let a := read_file("api.env"); let b := read_file("db.env"); '
            'let c := read_file("cache.env"); let d := read_file("queue.env"); '
            'print(cat(cat(lookup(a,"API_REGION_ID"), " "), cat(cat(lookup(b,"DB_SHARD_ID"), " "), '
            'cat(cat(lookup(c,"CACHE_POOL_ID"), " "), lookup(d,"QUEUE_LANE_ID")))))'
        )
        return files, raw_bytes, prompts, old_code, new_code

    if name == 'midsearch':
        limit = 17 + secrets.randbelow(800)
        lines = [f'def helper_{i:03d}(n): return n + {i}' for i in range(140)]
        lines.extend([
            '',
            'def retry_batch(items, attempts):',
            '    """Retry failed items up to the configured backoff cap."""',
            f'    max_wait_ms = {limit}',
            '    if attempts > 5:',
            '        raise RuntimeError("retry limit exceeded")',
            '    return min(attempts * 50, max_wait_ms)',
            '',
        ])
        lines.extend(f'def after_{i:03d}(n): return n * {i + 2}' for i in range(110))
        content = '\n'.join(lines) + '\n'
        (root / 'worker.py').write_text(content)
        files = {'worker.py': content}
        raw_bytes = len(content.encode())
        prompts = [
            ('Read only. What exact integer is assigned to max_wait_ms inside retry_batch in worker.py? '
             'Reply with ONLY the integer.',
             lambda s: s == str(limit)),
        ]
        old_code = 'let s := read_file("worker.py"); print(grep(s, "max_wait_ms"))'
        new_code = 'let s := peek("worker.py", 0); print(kv(around(s, "def retry_batch", 0, 5), "max_wait_ms"))'
        return files, raw_bytes, prompts, old_code, new_code

    if name == 'logtail':
        err_code = f'E{100 + secrets.randbelow(899)}'
        mod = f'mod_{secrets.token_hex(3)}'
        lines = [f'2026-12-20T10:{i//60:02d}:{i%60:02d}Z INFO step={i:03d} ok unit=u{i%17}' for i in range(292)]
        lines.extend([
            f'2026-12-20T10:05:01Z ERROR module={mod} code={err_code} phase=link',
            '2026-12-20T10:05:02Z FATAL build halted',
        ])
        content = '\n'.join(lines) + '\n'
        (root / 'build.log').write_text(content)
        files = {'build.log': content}
        raw_bytes = len(content.encode())
        prompts = [
            ('Read only. From the end of build.log, what are the module name and error code? '
             'Reply with ONLY "<module> <code>" separated by one space.',
             lambda s: s == f'{mod} {err_code}'),
        ]
        old_code = 'let s := read_file("build.log"); print(lines(s, 290, 295))'
        new_code = 'let s := peek("build.log", 0); let t := tail(s, 5); print(cat(cat(kv(t, "module"), " "), kv(t, "code")))'
        return files, raw_bytes, prompts, old_code, new_code

    if name == 'proj':
        tag = secrets.token_hex(5)
        counts = [secrets.randbelow(500) for _ in range(300)]
        manifest = json.dumps({'history': list(range(1200)), 'release': {'id': tag}})
        metrics = ''.join(f'svc-{i%12},{v}\n' for i, v in enumerate(counts))
        (root / 'manifest.json').write_text(manifest)
        (root / 'metrics.csv').write_text(metrics)
        files = {'manifest.json': manifest, 'metrics.csv': metrics}
        raw_bytes = len(manifest.encode()) + len(metrics.encode())
        expected = f'{tag} {sum(counts)}'
        prompts = [
            ('Read only. Extract release.id from manifest.json and sum column 2 of metrics.csv (comma-separated, no header). '
             'Reply with ONLY those two values separated by one space.',
             lambda s: s == expected),
        ]
        old_code = 'print(trim(fjq("manifest.json",".release.id"))); print(trim(fawk("metrics.csv",",","{s+=$2} END {print s}")))'
        new_code = 'let a := trim(fjq("manifest.json",".release.id")); let b := trim(fawk("metrics.csv",",","{s+=$2} END {print s}")); print(cat(cat(a," "),b))'
        return files, raw_bytes, prompts, old_code, new_code

    if name == 'locate':
        fnames = ['alpha.py', 'beta.py', 'gamma.py', 'delta.py', 'epsilon.py']
        target_idx = 1 + secrets.randbelow(len(fnames) - 1)
        retries = 3 + secrets.randbelow(15)
        files = {}
        for idx, fn in enumerate(fnames):
            rows = [f'def _util_{idx}_{j:02d}(x: int) -> int: return x + {j * 7 + idx}' for j in range(52)]
            if idx == target_idx:
                rows.insert(31, f'def finalize_batch(items):\n    MAX_RETRIES = {retries}\n    return len(items) * MAX_RETRIES')
            content = '\n'.join(rows) + '\n'
            files[fn] = content
            (root / fn).write_text(content)
        raw_bytes = sum(len(v.encode()) for v in files.values())
        expected = f'{fnames[target_idx]} {retries}'
        prompts = [
            ('Read only. Find which Python file in . defines finalize_batch and what integer MAX_RETRIES is set to inside it. '
             'Reply with ONLY "<filename> <value>" separated by one space.',
             lambda s: s == expected),
        ]
        old_code = (
            'print(read_file("alpha.py")); print(read_file("beta.py")); print(read_file("gamma.py"))'
        )
        new_code = (
            f'let p := ffd(".", "{fnames[target_idx]}"); '
            f'let s := peek("{fnames[target_idx]}", 0); '
            'print(cat(cat(trim(p), " "), kv(around(s, "def finalize_batch", 0, 3), "MAX_RETRIES")))'
        )
        return files, raw_bytes, prompts, old_code, new_code

    if name == 'config2':
        timeout_ms = 500 + secrets.randbelow(2500)
        backoff_ms = 50 + secrets.randbelow(450)
        conf_lines = [f'opt_{i:02d} = val_{i:02d}' for i in range(180)]
        conf_lines[96] = f'request_timeout_ms = {timeout_ms}'
        conf_lines[142] = f'retry_backoff_ms = {backoff_ms}'
        conf = '\n'.join(conf_lines) + '\n'
        py_lines = [f'def _prep_{i:02d}(x): return x + {i}' for i in range(110)]
        py_lines.extend([
            '',
            'def handle_request(req, cfg):',
            '    """Enforce request_timeout_ms and sleep retry_backoff_ms between transient failures."""',
            '    limit = cfg["request_timeout_ms"]',
            '    delay = cfg["retry_backoff_ms"]',
            '    return send_with_retry(req, limit, delay)',
            '',
        ])
        py_lines.extend(f'def _post_{i:02d}(x): return x ^ {i}' for i in range(40))
        py = '\n'.join(py_lines) + '\n'
        (root / 'service.conf').write_text(conf)
        (root / 'handler.py').write_text(py)
        files = {'service.conf': conf, 'handler.py': py}
        raw_bytes = len(conf.encode()) + len(py.encode())
        expected = f'{timeout_ms} {backoff_ms}'
        prompts = [
            ('Read only. Inspect service.conf and handler.py. In one sentence describe how handle_request uses '
             'request_timeout_ms and retry_backoff_ms (do not mention their numeric values).',
             lambda s: 'handle_request' in s and 'request_timeout_ms' in s and 'retry_backoff_ms' in s
             and str(timeout_ms) not in s and str(backoff_ms) not in s),
            ('From the saved snapshots (without rereading files), reply with ONLY '
             '"<request_timeout_ms> <retry_backoff_ms>" separated by one space.',
             lambda s: s == expected),
        ]
        old_code = 'let c := read_file("service.conf"); let h := read_file("handler.py"); print(grep(h, "handle_request"))'
        new_code = (
            'let c := peek("service.conf", 0); let h := peek("handler.py", 0); '
            'print(around(h, "def handle_request", 0, 5))'
        )
        return files, raw_bytes, prompts, old_code, new_code

    raise ValueError(f'unknown task: {name}')


def approve(block: bytes, paths: set[str]) -> bool:
    if not block.endswith(FILE_QUESTION):
        return False
    m = re.fullmatch(rb'(?:  \[(?:requests|input) [^\n]*\]\n|exit=0\n)*  (read_file|fgrep|ffd|fdu|fjq|fawk|fnav) (\{[^\n]*\})\n',
                     block[:-len(FILE_QUESTION)])
    return bool(m and json.loads(m[2]).get('path') in paths)


def run_offline(firec: str, tasks: list[str], ops: str) -> None:
    print(f'{"task":10} {"raw_B":>7} {"proj_B":>7} {"saved":>7}  ops={ops}')
    print('-' * 44)
    tot_raw = tot_proj = 0
    for name in tasks:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, raw_b, _, old_code, new_code = build_task(root, name)
            code = old_code if ops == 'old' else new_code
            env = {'HOME': tmp, 'PATH': os.environ['PATH']}
            r = subprocess.run([firec, 'code', '--local', code], cwd=root, env=env,
                               capture_output=True, text=True, timeout=15)
            if r.returncode != 0:
                print(f'{name:10} {raw_b:7d} {"ERR":>7} {"-":>7}  stderr={r.stderr.strip()[:120]}')
                continue
            proj_b = len(r.stdout.encode())
            saved = 100.0 * (1.0 - proj_b / raw_b) if raw_b else 0.0
            tot_raw += raw_b
            tot_proj += proj_b
            print(f'{name:10} {raw_b:7d} {proj_b:7d} {saved:6.1f}%')
    saved = 100.0 * (1.0 - tot_proj / tot_raw) if tot_raw else 0.0
    print('-' * 44)
    print(f'{"TOTAL":10} {tot_raw:7d} {tot_proj:7d} {saved:6.1f}%')


def drive_live(master: int, home: Path, root: Path, prompts, verbose: bool) -> dict:
    if not receive(master).endswith(PROMPT):
        raise RuntimeError('missing initial prompt')
    paths = {'.'} | {p.name for p in root.iterdir()}
    checks, reads, denied, log = [], 0, 0, bytearray()
    t0 = time.monotonic()
    for i, (prompt, check) in enumerate(prompts):
        os.write(master, prompt.encode() + b'\n')
        while True:
            block = receive(master)
            log.extend(block)
            if block.endswith(PROMPT):
                break
            ok = i == 0 and approve(block, paths)
            reads += int(ok)
            denied += int(not ok)
            os.write(master, b'y\n' if ok else b'n\n')
        tpath = next(home.glob('.fire-code/*/transcript.json'), None)
        if not tpath:
            raise RuntimeError('no transcript; check credentials')
        items = json.loads(tpath.read_text())['items']
        answer = items[-1] if items else {}
        if answer.get('role') != 'assistant' or answer.get('tool_calls'):
            raise RuntimeError('incomplete turn')
        checks.append(bool(check(answer['content'].strip())))
    calls = [c['function'] for item in items for c in item.get('tool_calls', [])]
    results = [item['content'] for item in items if item['role'] == 'tool']
    if verbose:
        for call in calls:
            print(json.dumps(call), file=sys.stderr)
    meters = re.findall(rb'  \[requests (\d+) \| tools (\d+) \| request bytes (\d+) [^\n]+\]', log)
    usage = USAGE.findall(log)
    inputs, cached, outputs = usage[-1] if usage and len(usage) == len(meters) else (None, None, None)
    return dict(
        checks=checks,
        seconds=round(time.monotonic() - t0, 2),
        requests=int(meters[-1][0]) if meters else None,
        reads=reads,
        denied=denied,
        codemode=sum(c['name'] == 'codemode' for c in calls),
        tool_bytes=sum(len(s.encode()) for s in results),
        request_bytes=sum(int(m[2]) for m in meters) if meters and int(meters[-1][0]) == len(meters) else None,
        input_tokens=int(inputs) if inputs else None,
        cached_tokens=int(cached) if cached else None,
        uncached=int(inputs) - int(cached) if cached else None,
        output_tokens=int(outputs) if outputs else None,
    )


def run_live(firec: str, model: str, tasks: list[str], repeat: int, verbose: bool) -> int:
    rows = []
    for name in tasks:
        for r in range(repeat):
            with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryFile() as out:
                root, home = Path(tmp) / 'work', Path(tmp) / 'home'
                root.mkdir()
                home.mkdir(mode=0o700)
                _, raw_b, prompts, _, _ = build_task(root, name)
                env = dict(
                    PATH=os.environ['PATH'], HOME=str(home), TERM='dumb', NO_COLOR='1',
                    FIRE_INTERACTIONS_STORE='0',
                    CODEX_HOME=os.environ.get('CODEX_HOME') or str(Path.home() / '.codex'),
                )
                args = [firec, 'code', 'normal', '--model', model, '--ws',
                        '--max-model-calls', '6', '--max-run-tool-calls', '12', '-c']
                master, slave = pty.openpty()
                try:
                    tty.setraw(slave)
                    with subprocess.Popen(args, cwd=root, env=env, stdin=slave, stderr=slave,
                                          stdout=out, start_new_session=True) as proc:
                        try:
                            row = drive_live(master, home, root, prompts, verbose)
                            os.write(master, b'/quit\n')
                            proc.wait(timeout=10)
                        finally:
                            if proc.poll() is None:
                                os.killpg(proc.pid, signal.SIGKILL)
                                tty.tcflush(slave, tty.TCIOFLUSH)
                finally:
                    os.close(master)
                    os.close(slave)
                full = dict(task=name, run=r + 1, raw_bytes=raw_b, **row)
                rows.append(full)
                print(json.dumps(full), flush=True)
    ok_all = all(all(x['checks']) and x['denied'] == 0 for x in rows)
    tot = dict(
        tasks=len(rows),
        passed=sum(all(x['checks']) and x['denied'] == 0 for x in rows),
        requests=sum(x['requests'] or 0 for x in rows),
        tool_bytes=sum(x['tool_bytes'] for x in rows),
        request_bytes=sum(x['request_bytes'] or 0 for x in rows),
        input_tokens=sum(x['input_tokens'] or 0 for x in rows),
        cached_tokens=sum(x['cached_tokens'] or 0 for x in rows),
        uncached=sum(x['uncached'] or 0 for x in rows),
        output_tokens=sum(x['output_tokens'] or 0 for x in rows),
    )
    print(json.dumps(dict(summary=tot)), flush=True)
    return 0 if ok_all else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('firec', type=Path)
    parser.add_argument('--live', action='store_true')
    parser.add_argument('--ops', choices=['old', 'new'], default='old')
    parser.add_argument('--model', default=ASTRA)
    parser.add_argument('--repeat', type=int, default=1)
    parser.add_argument('--tasks', default='arch,keys4,midsearch,logtail,proj')
    parser.add_argument('--all-tasks', action='store_true')
    parser.add_argument('--verbose', action='store_true')
    args = parser.parse_args()
    firec = str(args.firec.resolve(strict=True))
    if args.all_tasks:
        tasks = ['arch', 'keys4', 'midsearch', 'logtail', 'proj', 'locate', 'config2']
    else:
        tasks = [t.strip() for t in args.tasks.split(',') if t.strip()]
    if args.live:
        return run_live(firec, args.model, tasks, args.repeat, args.verbose)
    run_offline(firec, tasks, args.ops)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
