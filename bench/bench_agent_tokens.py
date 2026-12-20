#!/usr/bin/env python3
"""3-way head-to-head live agent token benchmark on identical workspaces.

Compares three harnesses on the exact same model (gpt-6.3-astra) and cloned
freshly-generated workspaces across 6 realistic, non-uniform tasks:
  - codemode: `./firec code normal --model chatgpt-new/gpt-6.3-astra --ws`
  - base:     `./firec code base --model chatgpt-new/gpt-6.3-astra --ws`
  - codex:    `codex exec --ignore-user-config -m gpt-6.3-astra -s read-only --json`

Never touches ~/.codex state (uses an isolated temp CODEX_HOME symlinking auth.json).
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import pty
import random
import re
import secrets
import signal
import subprocess
import sys
import tempfile
import time
import tty

sys.path.insert(0, str(Path(__file__).resolve().parent))
from code_walkthrough import PROMPT, receive

ASTRA = 'chatgpt-new/gpt-6.3-astra'
CODEX_MODEL = 'gpt-6.3-astra'
FILE_QUESTION = b'  Allow this file operation and share its result? [y/N] '
BASH_QUESTION = b'  Run this command locally and share its output? [y/N] '
USAGE = re.compile(rb'  \[input (\d+) \| cached (?:unknown|(\d+) \(\d+%\) \| uncached \d+) \| output (\d+)\]')
METERS = re.compile(rb'  \[requests (\d+) \| tools (\d+) \| request bytes (\d+) [^\n]+\]')
BASH_PROPOSAL = re.compile(rb'(?:.*\n)?  bash \[\d+s\] (.*)\n$', re.DOTALL)
READ_ALLOW = re.compile(
    rb'(?:  \[(?:requests|input) [^\n]*\]\n|  denied: [^\n]*\n|exit=\d+\n)*'
    rb'  (read_file|fgrep|ffd|fdu|fjq|fawk|fnav) (\{[^\n]*\})\n'
)
BAD_BASH = re.compile(
    r'(?:^|\s)(?:rm|mv|cp|chmod|chown|curl|wget|nc|ncat|ssh|scp|tee|git\s+push|git\s+commit|git\s+reset)\b'
    r'|sed\s+-i|perl\s+-i|\.\./|/etc/|/Users/|/var/|/tmp/|~/'
    r'|open\([^)]*[\'"][wax+]'
    r'|[>|&]\s*>'
)
DEFAULT_TASKS = [
    'real_code_flow',
    'messy_json_csv',
    'incident_log',
    'bug_param_hunt',
    'multi_env_audit',
    'cross_file_find',
]
DEFAULT_ARMS = ['codemode', 'base', 'codex']


def build_workspace(repo_root: Path, task: str):
    """Return (files_dict, prompts_list) where every file is <= 16 KiB."""
    rng = random.SystemRandom()

    if task == 'real_code_flow':
        names = ['agent.fire', 'base.fire', 'files.fire', 'workspace.fire']
        tags = [secrets.token_hex(4) for _ in names]
        files = {}
        for name, tag in zip(names, tags):
            src = (repo_root / 'harness' / name).read_text()
            files[name] = f'-- BENCH_TAG = "{tag}"\n{src}'
        tag_str = ' '.join(tags)
        prompts = [
            (
                'Read only. Inspect agent.fire, base.fire, files.fire, and workspace.fire. '
                'In one concise sentence explain how ask() handles a prompt and how workspaceFile() '
                'and fileApproval() gate local file access. Do not mention BENCH_TAG values.',
                lambda s: all(k in s.lower() for k in ('ask', 'workspacefile', 'fileapproval'))
                and not any(t in s for t in tags),
            ),
            (
                'Reply with ONLY the four BENCH_TAG values in order agent, base, files, workspace '
                'separated by single spaces (reuse prior context if already loaded).',
                lambda s: s == tag_str,
            ),
        ]
        return files, prompts

    if task == 'messy_json_csv':
        target_sha = secrets.token_hex(6)
        decoy_auth = secrets.token_hex(6)
        decoy_search = secrets.token_hex(6)
        regions = ['us-east-1', 'us-west-2', 'eu-central-1', 'ap-northeast-1']
        extra_services = {}
        for i in range(18):
            svc = f'worker_{i:02d}'
            extra_services[svc] = {
                'replicas': rng.randint(1, 12),
                'owner': f'team-{chr(97 + (i % 6))}',
                'canary_sha': secrets.token_hex(6),
                'flags': [f'flag_{j}_{i}' for j in range(rng.randint(2, 5))],
                'regions': rng.sample(regions, rng.randint(1, 3)),
                'limits': {'cpu_m': rng.choice([250, 500, 1000, 2000]), 'mem_mb': rng.choice([256, 512, 1024, 2048])},
            }
        deploy = {
            'metadata': {
                'cluster': 'prod-edge-04',
                'generated_at': '2026-12-20T09:14:22Z',
                'notes': 'Mixed key ordering; inspect services.billing specifically.',
                'audit_history': [{'rev': r, 'actor': f'bot-{r%4}', 'ok': True} for r in range(24)],
            },
            'services': {
                'auth': {'owner': 'identity', 'canary_sha': decoy_auth, 'replicas': 6, 'tier': 'p0'},
                'search': {'tier': 'p1', 'replicas': 9, 'canary_sha': decoy_search, 'owner': 'discovery'},
                **extra_services,
                'billing': {
                    'owner': 'payments',
                    'regions': ['us-east-1', 'eu-central-1'],
                    'limits': {'cpu_m': 2000, 'mem_mb': 4096},
                    'canary_sha': target_sha,
                    'replicas': 4,
                    'tier': 'p0',
                },
            },
        }
        deploy_text = json.dumps(deploy, indent=2) + '\n'
        endpoints = ['/api/v2/invoices', '/api/v2/charges/capture', '/healthz', '/v1/webhooks/stripe', '/api/v2/refunds']
        statuses = [200, 200, 200, 201, 204, 400, 429, 502]
        csv_rows = ['ts,endpoint,status,bytes_out,latency_ms']
        total_bytes = 0
        for i in range(220):
            ep = rng.choice(endpoints)
            st = rng.choice(statuses)
            b_out = rng.randint(120, 48000)
            lat = round(rng.uniform(1.4, 840.9), 2)
            total_bytes += b_out
            csv_rows.append(f'2026-12-20T08:{i//60:02d}:{i%60:02d}.{rng.randint(0,999):03d}Z,{ep},{st},{b_out},{lat}')
        csv_text = '\n'.join(csv_rows) + '\n'
        files = {'deploy.json': deploy_text, 'latency.csv': csv_text}
        expected = f'{target_sha} {total_bytes}'
        prompts = [
            (
                'Read only. From deploy.json extract services.billing.canary_sha, and from latency.csv '
                '(comma-separated with header on line 1) compute the integer sum of the bytes_out column '
                '(column 4) across all data rows. Reply with ONLY "<canary_sha> <sum>" separated by one space.',
                lambda s: s == expected,
            ),
        ]
        return files, prompts

    if task == 'incident_log':
        trace_id = secrets.token_hex(4)
        exit_code = f'E{rng.randint(100, 999)}'
        lines = []
        levels = ['INFO', 'INFO', 'DEBUG', 'INFO', 'WARN']
        msgs = [
            lambda i: f'dispatch job=j-{i:04d} worker=w{i%9} queue_depth={rng.randint(0, 64)} elapsed_ms={rng.randint(2, 190)}',
            lambda i: f'http req_id=r{secrets.token_hex(3)} method=POST path=/internal/sync status={rng.choice([200, 202, 204])} bytes={rng.randint(64, 8192)}',
            lambda i: f'cache lookup shard=s{i%12} key=user:{rng.randint(1000,99999)} hit={rng.choice(["true", "false"])}',
            lambda i: f'compaction pass={i%7} segments={rng.randint(1, 14)} reclaimed_kb={rng.randint(12, 4096)}',
        ]
        for i in range(112):
            lvl = rng.choice(levels)
            ts = f'2026-12-20T09:{(i*2)//60:02d}:{(i*2)%60:02d}.{rng.randint(0,999):03d}Z'
            lines.append(f'{ts} {lvl:5s} [svc=billing-worker] {rng.choice(msgs)(i)}')
            if i in (24, 58, 91):
                lines.extend([
                    f'{ts} WARN  [svc=billing-worker] transient timeout req_id=warn{i} status=504 retrying=true',
                    '  Traceback (most recent call last):',
                    f'    File "worker/client.py", line {40 + i}, in send_batch',
                    '      resp = await self._pool.post(url, timeout=2.5)',
                    '    TimeoutError: upstream read timed out after 2500ms',
                ])
        lines.extend([
            f'2026-12-20T09:05:11.402Z FATAL [svc=billing-worker] unrecoverable commit failure trace_id={trace_id} exit_code={exit_code} phase=wal_flush',
            '  Traceback (most recent call last):',
            '    File "worker/wal.py", line 188, in flush_segment',
            '      os.fsync(self._fd)',
            '    OSError: [Errno 5] Input/output error',
            '2026-12-20T09:05:11.409Z INFO  [svc=billing-worker] draining active leases count=3',
            '2026-12-20T09:05:11.512Z INFO  [svc=billing-worker] shutdown complete uptime_s=4821',
        ])
        log_text = '\n'.join(lines) + '\n'
        files = {'service.log': log_text}
        expected = f'{trace_id} {exit_code}'
        prompts = [
            (
                'Read only. From the FATAL entry near the end of service.log, what are the trace_id and exit_code? '
                'Reply with ONLY "<trace_id> <exit_code>" separated by one space.',
                lambda s: s == expected,
            ),
        ]
        return files, prompts

    if task == 'bug_param_hunt':
        target_val = rng.randint(17, 640)
        lines = [
            '"""Asynchronous job scheduler with per-tenant rate limiting and backoff."""',
            'from __future__ import annotations',
            'import time',
            '',
            '# Historical default backoff_limit used to be 12 before queue v3.',
            'retry_backoff_limit = 999',
            '',
        ]
        for i in range(62):
            lines.extend([
                f'def _helper_{i:02d}(item, weight={rng.randint(1, 9)}):',
                f'    """Normalize scheduling hint for bucket {i:02d}."""',
                f'    return (item + {i * 3 + 1}) * weight',
            ])
        lines.extend([
            '',
            'def check_guard(backoff_limit: int) -> bool:',
            '    if backoff_limit == 0:',
            '        return False',
            '    return backoff_limit < retry_backoff_limit',
            '',
            'def dispatch_job(batch, worker):',
            '    """Submit a batch with bounded retry backoff."""',
            f'    backoff_limit = {target_val}',
            '    if not check_guard(backoff_limit):',
            '        raise ValueError("invalid backoff_limit")',
            '    return worker.submit(batch, max_backoff=backoff_limit)',
            '',
        ])
        for i in range(44):
            lines.extend([
                f'def _post_{i:02d}(state, delta={rng.randint(2, 15)}):',
                f'    return (state ^ {i + 7}) + delta',
            ])
        files = {'scheduler.py': '\n'.join(lines) + '\n'}
        expected = str(target_val)
        prompts = [
            (
                'Read only. What exact integer is assigned to backoff_limit inside dispatch_job in scheduler.py? '
                'Reply with ONLY the integer.',
                lambda s: s == expected,
            ),
        ]
        return files, prompts

    if task == 'multi_env_audit':
        specs = [
            ('auth.conf', 'SIGNING_KID', 'kid_' + secrets.token_hex(4), 'OLD_SIGNING_KID', True),
            ('db.conf', 'REPLICA_TAG', 'rep_' + secrets.token_hex(4), 'REPLICA_TAG_PREV', False),
            ('cache.conf', 'SHARD_EPOCH', str(rng.randint(100, 99999)), 'SHARD_EPOCH_MIN', False),
            ('broker.conf', 'BROKER_VHOST', 'vh_' + secrets.token_hex(4), 'DEFAULT_BROKER_VHOST', True),
        ]
        files = {}
        vals = []
        for idx, (fname, key, val, decoy, quoted) in enumerate(specs):
            rows = [
                f'# Configuration for {fname}',
                '[global]',
                'env = production',
                '',
            ]
            for j in range(140):
                if j == 54 + idx * 12:
                    rows.append(f'# Deprecated fallback; do not use {decoy}')
                    rows.append(f'{decoy} = stale_{secrets.token_hex(3)}')
                    rows.append('')
                    rows.append(f'[service_{idx}]')
                elif j == 88 + idx * 9:
                    v = f'"{val}"' if quoted else val
                    rows.append(f'{key} = {v}')
                else:
                    rows.append(f'opt_{idx}_{j:02d} = v{rng.randint(1000, 99999)}')
            files[fname] = '\n'.join(rows) + '\n'
            vals.append(val)
        expected = ' '.join(vals)
        prompts = [
            (
                'Read only. Extract SIGNING_KID from auth.conf, REPLICA_TAG from db.conf, '
                'SHARD_EPOCH from cache.conf, and BROKER_VHOST from broker.conf. '
                'Reply with ONLY those four values in that order separated by single spaces.',
                lambda s: s == expected,
            ),
        ]
        return files, prompts

    if task == 'cross_file_find':
        names = ['router.py', 'auth.py', 'queue.py', 'storage.py', 'metrics.py', 'worker.py']
        target_name = rng.choice(names)
        grace = rng.randint(12, 240)
        files = {}
        for idx, fname in enumerate(names):
            rows = [f'"""Service module {fname}."""', '']
            n_funcs = rng.randint(30, 42)
            for j in range(n_funcs):
                rows.append(f'def _op_{idx}_{j:02d}(x: int) -> int:')
                rows.append(f'    return (x + {j * 5 + idx}) & 0xFFFF')
                if fname == target_name and j == n_funcs // 2:
                    rows.extend([
                        '',
                        'def drain_inflight(pool):',
                        '    """Wait for active RPCs before closing listener sockets."""',
                        f'    DRAIN_GRACE_SEC = {grace}',
                        '    return pool.drain(timeout=DRAIN_GRACE_SEC)',
                        '',
                    ])
            files[fname] = '\n'.join(rows) + '\n'
        expected = f'{target_name} {grace}'
        prompts = [
            (
                'Read only. Which Python file in . defines drain_inflight, and what integer is assigned to '
                'DRAIN_GRACE_SEC inside it? Reply with ONLY "<filename> <value>" separated by one space.',
                lambda s: s == expected,
            ),
        ]
        return files, prompts

    raise ValueError(f'unknown task: {task}')


def clone_files(root: Path, files: dict[str, str]) -> None:
    for name, content in files.items():
        data = content.encode()
        if len(data) > 16384:
            raise ValueError(f'{name} is {len(data)} B (> 16384 B Fire Code limit)')
        (root / name).write_bytes(data)


def approve_codemode(block: bytes, paths: set[str]) -> bool:
    if not block.endswith(FILE_QUESTION):
        return False
    m = READ_ALLOW.fullmatch(block[:-len(FILE_QUESTION)])
    return bool(m and json.loads(m[2]).get('path') in paths)


def approve_base_bash(block: bytes) -> bool:
    if not block.endswith(BASH_QUESTION):
        return False
    m = BASH_PROPOSAL.search(block[:-len(BASH_QUESTION)])
    if not m:
        return False
    cmd = m[1].decode(errors='replace').strip()
    scrubbed = re.sub(r'\b[12]?>\s*/dev/null', '', cmd)
    if '>' in scrubbed:
        return False
    return not BAD_BASH.search(scrubbed)


def resolve_codegraff_key() -> str:
    key = os.environ.get('CODEGRAFF_API_KEY', '').strip()
    if key:
        return key
    key = subprocess.check_output(
        ['pi', 'auth', 'print-api-key', '--provider', 'codegraff'], text=True
    ).strip()
    if not key:
        raise RuntimeError('empty CodeGraff API key from pi auth print-api-key')
    return key


def run_fire_arm(firec: str, arm: str, files: dict[str, str], prompts, model: str, verbose: bool) -> dict:
    profile = 'normal' if arm == 'codemode' else 'base'
    provider = model.split('/', 1)[0] if '/' in model else ''
    use_ws = provider in ('chatgpt', 'chatgpt-new', 'openai', 'openai-responses')
    with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryFile() as out:
        root, home = Path(tmp) / 'work', Path(tmp) / 'home'
        root.mkdir()
        home.mkdir(mode=0o700)
        clone_files(root, files)
        paths = {'.'} | set(files)
        env = dict(
            PATH=os.environ['PATH'],
            HOME=str(home),
            TERM='dumb',
            NO_COLOR='1',
            FIRE_INTERACTIONS_STORE='0',
            CODEX_HOME=os.environ.get('CODEX_HOME') or str(Path.home() / '.codex'),
        )
        if provider == 'codegraff':
            env['CODEGRAFF_API_KEY'] = resolve_codegraff_key()
        args = [firec, 'code', profile, '--model', model]
        if use_ws:
            args.append('--ws')
        args.extend(['--max-model-calls', '8', '--max-run-tool-calls', '16', '-c'])
        checks, denied, log = [], 0, bytearray()
        t0 = time.monotonic()
        master, slave = pty.openpty()
        try:
            tty.setraw(slave)
            with subprocess.Popen(args, cwd=root, env=env, stdin=slave, stderr=slave,
                                  stdout=out, start_new_session=True) as proc:
                try:
                    if not receive(master).endswith(PROMPT):
                        raise RuntimeError(f'{arm}: missing initial prompt')
                    for prompt, check in prompts:
                        os.write(master, prompt.encode() + b'\n')
                        while True:
                            block = receive(master)
                            log.extend(block)
                            if block.endswith(PROMPT):
                                break
                            ok = approve_codemode(block, paths) if arm == 'codemode' else approve_base_bash(block)
                            denied += int(not ok)
                            if verbose and not ok:
                                print(f'[{arm} DENIED] {block.decode(errors="replace").strip()}', file=sys.stderr)
                            os.write(master, b'y\n' if ok else b'n\n')
                        tpath = next(home.glob('.fire-code/*/transcript.json'), None)
                        if not tpath:
                            raise RuntimeError(f'{arm}: no transcript')
                        items = json.loads(tpath.read_text())['items']
                        answer = items[-1] if items else {}
                        if answer.get('role') != 'assistant' or answer.get('tool_calls'):
                            raise RuntimeError(f'{arm}: incomplete turn')
                        text = answer['content'].strip()
                        checks.append(bool(check(text)))
                    os.write(master, b'/quit\n')
                    proc.wait(timeout=10)
                finally:
                    if proc.poll() is None:
                        os.killpg(proc.pid, signal.SIGKILL)
                        tty.tcflush(slave, tty.TCIOFLUSH)
        finally:
            os.close(master)
            os.close(slave)
        elapsed = round(time.monotonic() - t0, 2)
        calls = [c['function'] for item in items for c in item.get('tool_calls', [])]
        results = [item['content'] for item in items if item['role'] == 'tool']
        if verbose:
            for c in calls:
                print(f'[{arm}] {json.dumps(c)}', file=sys.stderr)
        meters = METERS.findall(log)
        usage = USAGE.findall(log)
        inputs, cached, outputs = usage[-1] if usage and len(usage) == len(meters) else (None, None, None)
        return dict(
            arm=arm,
            checks=checks,
            passed=all(checks) and denied == 0,
            seconds=elapsed,
            requests=int(meters[-1][0]) if meters else None,
            tool_calls=len(calls),
            denied=denied,
            tool_bytes=sum(len(s.encode()) for s in results),
            request_bytes=sum(int(m[2]) for m in meters) if meters and int(meters[-1][0]) == len(meters) else None,
            input_tokens=int(inputs) if inputs else None,
            cached_tokens=int(cached) if cached else None,
            uncached=(int(inputs) - int(cached)) if cached is not None and inputs is not None else None,
            output_tokens=int(outputs) if outputs else None,
            final_answer=items[-1]['content'].strip(),
        )


def parse_codex_jsonl(stdout: str, verbose: bool) -> dict:
    final_msg = ''
    any_msg = ''
    cmd_calls = 0
    usage = None
    cmds = []
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith('{'):
            continue
        ev = json.loads(line)
        etype = ev.get('type')
        if etype == 'item.completed':
            item = ev.get('item', {})
            if item.get('type') == 'command_execution':
                cmd_calls += 1
                cmds.append(item.get('command', ''))
            elif item.get('type') == 'agent_message':
                txt = item.get('text', '').strip()
                any_msg = txt
                if item.get('phase') == 'final_answer':
                    final_msg = txt
        elif etype == 'turn.completed':
            usage = ev.get('usage') or {}
    if verbose:
        for cmd in cmds:
            print(f'[codex] {cmd}', file=sys.stderr)
    return dict(
        answer=final_msg or any_msg,
        cmd_calls=cmd_calls,
        usage=usage,
    )


def run_codex_arm(files: dict[str, str], prompts, verbose: bool) -> dict:
    src_auth = Path(os.environ.get('CODEX_HOME') or (Path.home() / '.codex')) / 'auth.json'
    if not src_auth.exists():
        raise RuntimeError(f'missing Codex auth file: {src_auth}')
    with tempfile.TemporaryDirectory() as tmp:
        root, chome = Path(tmp) / 'work', Path(tmp) / 'codex_home'
        root.mkdir()
        chome.mkdir(mode=0o700)
        os.symlink(src_auth, chome / 'auth.json')
        clone_files(root, files)
        env = dict(os.environ, CODEX_HOME=str(chome), NO_COLOR='1')
        checks, per_turn_usage, total_cmds, last_answer = [], [], 0, ''
        t0 = time.monotonic()
        for idx, (prompt, check) in enumerate(prompts):
            if idx == 0:
                cmd = [
                    'codex', 'exec', '--ignore-user-config', '-c', 'approval_policy="never"',
                    '-m', CODEX_MODEL, '-s', 'read-only', '--skip-git-repo-check',
                    '--json', '-C', str(root), prompt,
                ]
            else:
                cmd = [
                    'codex', 'exec', 'resume', '--last', '--ignore-user-config',
                    '-c', 'approval_policy="never"', '-m', CODEX_MODEL,
                    '--skip-git-repo-check', '--json', prompt,
                ]
            proc = subprocess.run(cmd, cwd=root, env=env, capture_output=True, text=True, timeout=180)
            if proc.returncode != 0:
                raise RuntimeError(f'codex exit {proc.returncode}: {proc.stderr[-400:]}')
            parsed = parse_codex_jsonl(proc.stdout, verbose)
            last_answer = parsed['answer']
            total_cmds += parsed['cmd_calls']
            u = parsed['usage'] or {}
            per_turn_usage.append(u)
            if verbose:
                print(f'[codex turn {idx + 1} usage] {json.dumps(u)}', file=sys.stderr)
            checks.append(bool(check(last_answer)))
        elapsed = round(time.monotonic() - t0, 2)
        # Codex `turn.completed.usage` on `resume` reports cumulative thread totals.
        # Guard explicitly: if Turn 2 ever looked smaller than Turn 1, fall back to summing.
        if len(per_turn_usage) > 1 and (per_turn_usage[-1].get('input_tokens', 0) < per_turn_usage[0].get('input_tokens', 0)):
            usage_mode = 'summed_fallback'
            inputs = sum(u.get('input_tokens', 0) for u in per_turn_usage)
            cached = sum(u.get('cached_input_tokens', 0) for u in per_turn_usage)
            outputs = sum(u.get('output_tokens', 0) for u in per_turn_usage)
            reasoning = sum(u.get('reasoning_output_tokens', 0) for u in per_turn_usage)
        else:
            usage_mode = 'cumulative_final'
            fin = per_turn_usage[-1] if per_turn_usage else {}
            inputs = fin.get('input_tokens', 0)
            cached = fin.get('cached_input_tokens', 0)
            outputs = fin.get('output_tokens', 0)
            reasoning = fin.get('reasoning_output_tokens', 0)
        return dict(
            arm='codex',
            checks=checks,
            passed=all(checks),
            seconds=elapsed,
            requests=None,
            tool_calls=total_cmds,
            denied=0,
            tool_bytes=None,
            request_bytes=None,
            input_tokens=inputs,
            cached_tokens=cached,
            uncached=inputs - cached,
            output_tokens=outputs,
            reasoning_output_tokens=reasoning,
            usage_mode=usage_mode,
            per_turn_usage=per_turn_usage,
            final_answer=last_answer,
        )


def run_pi_arm(files: dict[str, str], prompts, pi_model: str, verbose: bool) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        root, sdir = Path(tmp) / 'work', Path(tmp) / 'sess'
        root.mkdir()
        sdir.mkdir(mode=0o700)
        clone_files(root, files)
        base = [
            'pi', '--mode', 'json', '-p', '--session-dir', str(sdir),
            '--no-extensions', '--no-skills', '--no-prompt-templates',
            '--no-context-files', '--no-mcp', '--model', pi_model,
        ]
        checks, tool_calls, requests = [], 0, 0
        input_tokens = cached_tokens = uncached = output_tokens = reasoning_tokens = 0
        last_answer = ''
        t0 = time.monotonic()
        for idx, (prompt, check) in enumerate(prompts):
            cmd = base + ([prompt] if idx == 0 else ['-c', prompt])
            proc = subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=180)
            if proc.returncode != 0:
                raise RuntimeError(f'pi exit {proc.returncode}: {proc.stderr[-400:]}')
            turn_answer = ''
            for line in proc.stdout.splitlines():
                line = line.strip()
                if not line.startswith('{'):
                    continue
                ev = json.loads(line)
                etype = ev.get('type')
                if etype == 'tool_execution_start':
                    tool_calls += 1
                    if verbose:
                        print(f'[pi] {ev.get("toolName")} {json.dumps(ev.get("args"))}', file=sys.stderr)
                elif etype == 'turn_end':
                    msg = ev.get('message') or {}
                    if msg.get('stopReason') == 'error':
                        raise RuntimeError(f'pi error: {msg.get("errorMessage")}')
                    requests += 1
                    u = msg.get('usage') or {}
                    inp = u.get('input', 0)
                    cr = u.get('cacheRead', 0)
                    cw = u.get('cacheWrite', 0)
                    out = u.get('output', 0)
                    reas = u.get('reasoning', 0)
                    input_tokens += inp + cr + cw
                    cached_tokens += cr
                    uncached += inp + cw
                    output_tokens += out
                    reasoning_tokens += reas
                    txt = ''.join(c.get('text', '') for c in msg.get('content', []) if c.get('type') == 'text').strip()
                    if txt:
                        turn_answer = txt
            last_answer = turn_answer
            checks.append(bool(check(last_answer)))
        elapsed = round(time.monotonic() - t0, 2)
        return dict(
            arm='pi',
            checks=checks,
            passed=all(checks),
            seconds=elapsed,
            requests=requests,
            tool_calls=tool_calls,
            denied=0,
            tool_bytes=None,
            request_bytes=None,
            input_tokens=input_tokens,
            cached_tokens=cached_tokens,
            uncached=uncached,
            output_tokens=output_tokens,
            reasoning_output_tokens=reasoning_tokens,
            final_answer=last_answer,
        )


def print_summary(rows: list[dict], arms: list[str]) -> dict:
    print('\n=== PER-TASK SUMMARY ===', flush=True)
    header = f'{"task":16} {"arm":9} {"pass":4} {"calls":5} {"in_tok":8} {"cached":8} {"uncach":8} {"out":6} {"sec":6}'
    print(header)
    print('-' * len(header))
    for r in rows:
        print(
            f'{r["task"]:16} {r["arm"]:9} {"OK" if r["passed"] else "FAIL":4} '
            f'{r["tool_calls"]:5d} {r["input_tokens"]:8d} {r["cached_tokens"]:8d} '
            f'{r["uncached"]:8d} {r["output_tokens"]:6d} {r["seconds"]:6.1f}'
        )
    print('\n=== TOTALS BY ARM ===', flush=True)
    totals = {}
    for arm in arms:
        ar = [r for r in rows if r['arm'] == arm]
        if not ar:
            continue
        totals[arm] = dict(
            runs=len(ar),
            passed=sum(r['passed'] for r in ar),
            requests=sum(r['requests'] or 0 for r in ar),
            tool_calls=sum(r['tool_calls'] for r in ar),
            input_tokens=sum(r['input_tokens'] for r in ar),
            cached_tokens=sum(r['cached_tokens'] for r in ar),
            uncached=sum(r['uncached'] for r in ar),
            output_tokens=sum(r['output_tokens'] for r in ar),
            seconds=round(sum(r['seconds'] for r in ar), 2),
        )
    t_header = f'{"arm":9} {"pass":5} {"calls":5} {"in_tok":8} {"cached":8} {"uncach":8} {"out":6} {"sec":6}'
    print(t_header)
    print('-' * len(t_header))
    for arm, t in totals.items():
        print(
            f'{arm:9} {t["passed"]}/{t["runs"]:<3} {t["tool_calls"]:5d} '
            f'{t["input_tokens"]:8d} {t["cached_tokens"]:8d} {t["uncached"]:8d} '
            f'{t["output_tokens"]:6d} {t["seconds"]:6.1f}'
        )
    if 'codemode' in totals:
        cm = totals['codemode']
        for other in ('base', 'pi', 'codex'):
            if other in totals and cm['input_tokens'] and cm['uncached']:
                o = totals[other]
                in_pct = 100.0 * (1.0 - cm['input_tokens'] / o['input_tokens']) if o['input_tokens'] else 0.0
                un_pct = 100.0 * (1.0 - cm['uncached'] / o['uncached']) if o['uncached'] else 0.0
                print(
                    f'codemode vs {other}: input {in_pct:+.1f}% ({other}/codemode={o["input_tokens"]/cm["input_tokens"]:.2f}x), '
                    f'uncached {un_pct:+.1f}% ({other}/codemode={o["uncached"]/cm["uncached"]:.2f}x)',
                    flush=True,
                )
    return totals


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('firec', type=Path)
    parser.add_argument('--model', default=ASTRA)
    parser.add_argument('--pi-model')
    parser.add_argument('--arms', default=','.join(DEFAULT_ARMS))
    parser.add_argument('--tasks', default=','.join(DEFAULT_TASKS))
    parser.add_argument('--repeat', type=int, default=1)
    parser.add_argument('--out', type=Path)
    parser.add_argument('--verbose', action='store_true')
    args = parser.parse_args()

    firec = str(args.firec.resolve(strict=True))
    repo_root = Path(__file__).resolve().parents[1]
    model = args.model
    pi_model = args.pi_model or model
    arms = [a.strip() for a in args.arms.split(',') if a.strip()]
    tasks = [t.strip() for t in args.tasks.split(',') if t.strip()]
    rows = []

    for task in tasks:
        for rep in range(args.repeat):
            files, prompts = build_workspace(repo_root, task)
            raw_bytes = sum(len(v.encode()) for v in files.values())
            for arm in arms:
                if arm in ('codemode', 'base'):
                    res = run_fire_arm(firec, arm, files, prompts, model, args.verbose)
                elif arm == 'pi':
                    res = run_pi_arm(files, prompts, pi_model, args.verbose)
                elif arm == 'codex':
                    res = run_codex_arm(files, prompts, args.verbose)
                else:
                    raise ValueError(f'unknown arm: {arm}')
                rec = dict(task=task, run=rep + 1, raw_bytes=raw_bytes, file_count=len(files), **res)
                rows.append(rec)
                print(json.dumps(rec), flush=True)

    totals = print_summary(rows, arms)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(dict(model=model, pi_model=pi_model, tasks=tasks, arms=arms, rows=rows, totals=totals), indent=2) + '\n')
    return 0 if all(r['passed'] for r in rows) else 1


if __name__ == '__main__':
    raise SystemExit(main())
