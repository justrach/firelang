"""Held-out, non-uniform, matched-concurrency benchmark runner for pure-Fire drop-in CLIs."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
import platform
import random
from pathlib import Path
import shutil
import stat
from statistics import median
import subprocess
import sys
import tempfile
from time import perf_counter_ns


TOOL_ALIASES = {
    'du': 'du', 'fdu': 'du',
    'fd': 'fd', 'ffd': 'fd',
    'grep': 'grep', 'rg': 'grep', 'fgrep': 'grep',
    'jq': 'jq', 'fjq': 'jq',
    'awk': 'awk', 'fawk': 'awk',
}
FIRE_BIN_NAME = {'du': 'fdu', 'fd': 'ffd', 'grep': 'fgrep', 'jq': 'fjq', 'awk': 'fawk'}
BLOOD_BIN_NAME = {'du': 'bdu', 'fd': 'bfd', 'grep': 'bgrep', 'jq': 'bjq', 'awk': 'bawk'}


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    with path.open('rb') as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def inspect_blood_tools(blood_dir, selected):
    info = {}
    for tool in sorted(selected):
        name = BLOOD_BIN_NAME[tool]
        exe = (blood_dir / name).resolve()
        if not exe.is_file() or not os.access(exe, os.X_OK):
            raise SystemExit(f'missing executable Blood binary: {exe}')
        proc = subprocess.run([str(exe), '--version'], capture_output=True, text=True, timeout=10)
        version = (proc.stdout or proc.stderr).strip().splitlines()[0] if (proc.stdout or proc.stderr).strip() else 'unknown'
        info[name] = {
            'path': str(exe),
            'version': version,
            'size_bytes': exe.stat().st_size,
            'sha256': sha256_file(exe),
        }
    return info


def find_ref_tools():
    refs = {}
    candidates = {
        'du': ['/usr/bin/du', 'du'],
        'gdu': ['gdu'],
        'fd': ['/Users/rachpradhan/.local/bin/fd', 'fd'],
        'rg': ['/opt/homebrew/bin/rg', 'rg'],
        'grep': ['/usr/bin/grep', 'grep'],
        'jq': ['/usr/bin/jq', 'jq'],
        'awk': ['/usr/bin/awk', 'awk'],
    }
    for key, opts in candidates.items():
        for opt in opts:
            found = shutil.which(opt)
            if found:
                refs[key] = str(Path(found).resolve())
                break
    if platform.system() == 'Linux':                # GNU, so it has -b
        refs.setdefault('gdu', refs['du'])
    for req in ('du', 'fd', 'rg', 'grep', 'jq', 'awk'):
        if req not in refs:
            raise SystemExit(f'missing required host reference tool: {req}')
    return refs


def apparent_du_b_oracle(cwd, paths):
    """GNU `du -b -s` model (coreutils >= 9.2) for hosts without gdu.

    Counts st_size of regular files and symlinks only; directories count 0.
    """
    seen = set()
    lines = []

    def walk(fs_path):
        st = os.lstat(fs_path)
        if stat.S_ISDIR(st.st_mode):
            total = 0
            with os.scandir(fs_path) as it:
                for entry in sorted(it, key=lambda e: e.name):
                    total += walk(Path(entry.path))
            return total
        inode = (st.st_dev, st.st_ino)
        if inode in seen:
            return 0
        seen.add(inode)
        return st.st_size if stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode) else 0

    for raw in paths:
        total = walk(cwd / raw)
        lines.append(f'{total}\t{raw}\n'.encode())
    return b''.join(lines)


def make_env(home, threads):
    return {
        'PATH': '/usr/bin:/bin:/opt/homebrew/bin:/Users/rachpradhan/.local/bin',
        'HOME': str(home),
        'XDG_CONFIG_HOME': str(home),
        'RIPGREP_CONFIG_PATH': '/dev/null',
        'LC_ALL': 'C',
        'LANG': 'C',
        'NO_COLOR': '1',
        'FIRE_THREADS': str(threads),
    }


def generate_corpora(work, seed, quick):
    """Build held-out non-uniform realistic corpora for all five tool classes."""
    rng = random.Random(seed)
    meta = {}

    # 1. Variable-width access log (awk)
    n_rows = 8000 if quick else 120000
    methods = ('GET', 'POST', 'PUT', 'DELETE', 'PATCH')
    statuses = (200, 200, 200, 201, 204, 304, 400, 404, 500, 503)
    prefixes = ('/api/v1/users', '/api/v2/orders', '/static/assets', '/healthz', '/api/v1/search/query')
    access_path = work / 'access.tsv'
    with access_path.open('wb') as fh:
        for i in range(n_rows):
            ip = f'{10 + (i % 180)}.{(i * 7) % 255}.{(i * 13) % 255}.{(i * 29) % 254 + 1}'
            method = methods[rng.randrange(len(methods))]
            slug_len = rng.randrange(3, 42)
            slug = ''.join(rng.choice('abcdefghijklmnopqrstuvwxyz0123456789_-') for _ in range(slug_len))
            req_path = f'{prefixes[rng.randrange(len(prefixes))]}/{slug}'
            if i % 5 == 0:
                req_path += f'?limit={rng.randrange(10, 500)}&cursor=c{i}'
            status = statuses[rng.randrange(len(statuses))]
            resp_bytes = '-' if i % 13 == 0 else str(rng.randrange(0, 65536))
            latency = round((rng.random() * 1450.0) - (15.0 if i % 23 == 0 else 0.0), 3)
            agent = 'bot/' + ('x' * rng.randrange(2, 24))
            fh.write(f'{ip}\t{method}\t{req_path}\t{status}\t{resp_bytes}\t{latency:.3f}\t{agent}\n'.encode())
    meta['access_tsv_bytes'] = access_path.stat().st_size

    # 2. Pretty-printed & mixed-key-order multi-MB JSON + NDJSON (jq)
    n_json = 1800 if quick else 18000
    events = []
    for i in range(n_json):
        pairs = [
            ('id', i),
            ('status', statuses[rng.randrange(len(statuses))]),
            ('latency_ms', round(rng.uniform(-2.5, 950.0), 3)),
            ('msg', f'req-{i}\t"ok"\\path\u03bb' if i % 17 == 0 else f'event-{i}'),
            ('tags', [f't{k}' for k in range(rng.randrange(0, 5))]),
        ]
        if i % 4 != 0:
            pairs.append(('trace', {'region': f'us-east-{(i % 4) + 1}', 'hop': i % 9}))
        rng.shuffle(pairs)
        events.append(dict(pairs))
    pretty_path = work / 'events_pretty.json'
    pretty_path.write_bytes(
        json.dumps({'schema': 3, 'events': events}, indent=2, ensure_ascii=False).encode('utf-8') + b'\n'
    )
    meta['events_pretty_bytes'] = pretty_path.stat().st_size

    n_ndjson = 2200 if quick else 22000
    ndjson_path = work / 'events.ndjson'
    with ndjson_path.open('wb') as fh:
        for i in range(n_ndjson):
            pairs = [
                ('id', i),
                ('status', statuses[rng.randrange(len(statuses))]),
                ('tags', [f'k{j}' for j in range(rng.randrange(0, 6))]),
            ]
            if i % 3 == 0:
                pairs.append(('service', f'svc-{i % 12}'))
            rng.shuffle(pairs)
            fh.write(json.dumps(dict(pairs), separators=(',', ':')).encode('utf-8') + b'\n')
    meta['events_ndjson_bytes'] = ndjson_path.stat().st_size

    # 3. Mixed source corpus (grep/rg)
    src_corpus = work / 'corpus'
    src_corpus.mkdir()
    n_files = 60 if quick else 400
    corpus_files = []
    corpus_parts = []
    templates = [
        'fn parse_header_frame_x(buf: u64) -> u64 { return buf + 1; }\n',
        'fn handle_request_line(id: u64) { /* err check */ }\n',
        'def process_batch(items): # variable width comment ' + ('#' * 30) + '\n',
        'let status_code = compute_checksum(frame_len, offset);\n',
        '    if (ret < 0) { fprintf(stderr, "err: invalid frame\\n"); return -1; }\n',
        '/* neutral documentation block with varying padding */\n',
        '\n',
    ]
    for i in range(n_files):
        ext = ('fire', 'rs', 'py', 'c', 'md')[i % 5]
        rel = f'corpus/mod_{i // 25:02d}/unit_{i:04d}.{ext}'
        p = work / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        buf = []
        n_lines = rng.randrange(40, 140)
        for j in range(n_lines):
            if (i + j) % 97 == 0:
                buf.append('    // parse_header_frame_boundary aligned check\n')
            elif (i * 3 + j) % 131 == 0:
                buf.append(f'fn worker_{i % 17}_{j % 9}(arg: u64) := arg\n')
            elif j == 7 and i % 4 == 0:
                buf.append('// TODO_AUDIT: verify bounds before drop-in dispatch\n')
            else:
                pad = ' ' * rng.randrange(0, 24)
                buf.append(pad + templates[rng.randrange(len(templates))])
        raw = ''.join(buf).encode('utf-8')
        p.write_bytes(raw)
        corpus_files.append(rel)
        corpus_parts.append(raw)
    corpus_blob = work / 'corpus_all.txt'
    corpus_blob.write_bytes(b''.join(corpus_parts))
    meta['corpus_all_bytes'] = corpus_blob.stat().st_size
    meta['corpus_file_count'] = len(corpus_files)

    # 4. Realistic nested trees with .gitignore, hidden files, symlinks, hardlinks (fd & du)
    repo_a = work / 'repo_a'
    repo_b = work / 'repo_b'
    repo_a.mkdir()
    repo_b.mkdir()
    (repo_a / '.git').mkdir()
    (repo_a / '.gitignore').write_text('*.o\n*.tmp\ntarget/\n!keep.tmp\n')
    (repo_a / 'keep.tmp').write_bytes(b'k' * 17)
    (repo_a / 'drop.tmp').write_bytes(b'd' * 513)
    (repo_a / '.env.local').write_bytes(b'SECRET=1\n')
    (repo_a / 'target').mkdir()
    (repo_a / 'target' / 'debug.o').write_bytes(b'O' * 4096)

    n_tree = 120 if quick else 1000
    sizes = (0, 17, 513, 4096, 9123, 32771)
    for i in range(n_tree):
        ext = ('fire', 'rs', 'py', 'jpg', 'jpg.bak', 'tmp')[i % 6]
        sub = repo_a / 'src' / f'g{i % 12:02d}'
        if i % 9 == 0:
            sub = sub / 'deep'
        sub.mkdir(parents=True, exist_ok=True)
        fp = sub / f'unit_{i}.{ext}'
        fp.write_bytes(b'D' * sizes[rng.randrange(len(sizes))])
        if i % 20 == 0:
            os.link(fp, repo_b / f'hl_{i}.{ext}')
    os.symlink('keep.tmp', repo_a / 'sym_keep')
    os.symlink('src', repo_a / 'sym_src')
    os.symlink('missing_target', repo_a / 'sym_broken')
    (repo_b / 'own.dat').write_bytes(b'B' * 1500)
    meta['repo_a_files'] = n_tree

    return meta, corpus_files


def normalize_output(data, mode):
    if mode == 'bytes':
        return data
    if mode == 'sorted-lines':
        if data and not data.endswith(b'\n'):
            raise ValueError('output missing trailing newline before line sort')
        return b'\n'.join(sorted(data[:-1].split(b'\n'))) + (b'\n' if data else b'')
    if mode == 'sorted-then-total':
        lines = data.splitlines(keepends=True)
        if not lines or not lines[-1].endswith(b'\ttotal\n'):
            raise ValueError('expected trailing total line')
        return b''.join(sorted(lines[:-1]) + [lines[-1]])
    raise ValueError(f'unknown mode: {mode}')


def build_workloads(refs, cand_dir, blood_dir, threads, corpus_files):
    cases = []

    def add(tool, name, ref_cmd, cand_cmd, blood_cmd, cwd, norm='bytes', note='', oracle=None, blood_note=''):
        cases.append({
            'tool': tool,
            'name': name,
            'ref_cmd': ref_cmd,
            'cand_cmd': ([str(cand_dir / FIRE_BIN_NAME[tool]), *cand_cmd[1:]] if cand_dir else None),
            'blood_cmd': ([str(blood_dir / BLOOD_BIN_NAME[tool]), *blood_cmd[1:]] if (blood_dir and blood_cmd) else None),
            'cwd': cwd,
            'norm': norm,
            'note': note,
            'oracle': oracle,
            'blood_note': blood_note,
        })

    # awk: strictly 1-thread vs 1-thread
    add('awk', 'awk-access-filter-sum',
        [refs['awk'], '-F', '\t', '$4 == 200 { sum += $6; n++ } END { printf "%d %.3f\\n", n, sum }', 'access.tsv'],
        ['fawk', '-F', '\t', '$4 == 200 { sum += $6; n++ } END { printf "%d %.3f\\n", n, sum }', 'access.tsv'],
        ['bawk', '-F', '\t', '$4 == 200 { sum += $6; n++ } END { printf "%d %.3f\\n", n, sum }', 'access.tsv'],
        '.', note='1-thread vs 1-thread')
    add('awk', 'awk-access-status-hist',
        [refs['awk'], '-F', '\t', '{ c[$4]++ } END { for (k in c) print k, c[k] }', 'access.tsv'],
        ['fawk', '-F', '\t', '{ c[$4]++ } END { for (k in c) print k, c[k] }', 'access.tsv'],
        ['bawk', '-F', '\t', '{ c[$4]++ } END { for (k in c) print k, c[k] }', 'access.tsv'],
        '.', norm='sorted-lines', note='1-thread vs 1-thread; sorted for unordered for(k in c)')
    add('awk', 'awk-access-coerce-regex',
        [refs['awk'], '-F', '\t', '/\\/api\\/v[12]\\// { bytes += $5 + 0 } END { printf "%.0f\\n", bytes }', 'access.tsv'],
        ['fawk', '-F', '\t', '/\\/api\\/v[12]\\// { bytes += $5 + 0 } END { printf "%.0f\\n", bytes }', 'access.tsv'],
        ['bawk', '-F', '\t', '/\\/api\\/v[12]\\// { bytes += $5 + 0 } END { printf "%.0f\\n", bytes }', 'access.tsv'],
        '.', note='1-thread vs 1-thread')

    # jq: strictly 1-thread vs 1-thread
    add('jq', 'jq-pretty-filter',
        [refs['jq'], '-r', '.events[] | select(.status >= 400) | .trace.region', 'events_pretty.json'],
        ['fjq', '-r', '.events[] | select(.status >= 400) | .trace.region', 'events_pretty.json'],
        ['bjq', '-r', '.events[] | select(.status >= 400) | .trace.region', 'events_pretty.json'],
        '.', note='1-thread vs 1-thread; >1 MiB pretty mixed-key JSON')
    add('jq', 'jq-ndjson-construct',
        [refs['jq'], '-c', '{id: .id, ok: (.status < 400), tags: (.tags | length)}', 'events.ndjson'],
        ['fjq', '-c', '{id: .id, ok: (.status < 400), tags: (.tags | length)}', 'events.ndjson'],
        ['bjq', '-c', '{id: .id, ok: (.status < 400), tags: (.tags | length)}', 'events.ndjson'],
        '.', note='1-thread vs 1-thread; NDJSON streaming')
    add('jq', 'jq-pretty-sort-keys',
        [refs['jq'], '-S', '-c', '.events[0:500]', 'events_pretty.json'],
        ['fjq', '-S', '-c', '.events[0:500]', 'events_pretty.json'],
        ['bjq', '-S', '-c', '.events[0:500]', 'events_pretty.json'],
        '.', note='1-thread vs 1-thread; -S recursive key sort')

    # grep: matched concurrency (--threads 1 -> rg -j 1[, bgrep -j 1])
    add('grep', 'grep-short-literal-1t',
        [refs['rg'], '--no-config', '-j', '1', '-F', '-c', 'err', 'corpus_all.txt'],
        ['fgrep', '-F', '-c', 'err', 'corpus_all.txt'],
        ['bgrep', '--no-config', '-j', '1', '-F', '-c', 'err', 'corpus_all.txt'],
        '.', note=f'1-thread vs 1-thread (rg -j 1{", bgrep -j 1" if blood_dir else ""})')
    add('grep', 'grep-long-literal-1t',
        [refs['rg'], '--no-config', '-j', '1', '-F', '-n', 'parse_header_frame_boundary', 'corpus_all.txt'],
        ['fgrep', '-F', '-n', 'parse_header_frame_boundary', 'corpus_all.txt'],
        ['bgrep', '--no-config', '-j', '1', '-F', '-n', 'parse_header_frame_boundary', 'corpus_all.txt'],
        '.', note=f'1-thread vs 1-thread (rg -j 1{", bgrep -j 1" if blood_dir else ""})')
    add('grep', 'grep-regex-1t',
        [refs['rg'], '--no-config', '-j', '1', '-c', r'fn [a-z_][a-z0-9_]*\(', 'corpus_all.txt'],
        ['fgrep', '-E', '-c', r'fn [a-z_][a-z0-9_]*\(', 'corpus_all.txt'],
        ['bgrep', '--no-config', '-j', '1', '-c', r'fn [a-z_][a-z0-9_]*\(', 'corpus_all.txt'],
        '.', note=f'1-thread vs 1-thread ({"rg/bgrep" if blood_dir else "rg"} ERE default{" without -E" if blood_dir else ""} vs fgrep -E)')
    add('grep', 'grep-multifile-matched',
        [refs['rg'], '--no-config', '-j', str(threads), '-F', '-l', 'TODO_AUDIT', *corpus_files],
        ['fgrep', '-F', '-l', 'TODO_AUDIT', *corpus_files],
        ['bgrep', '--no-config', '-j', str(threads), '-F', '-l', 'TODO_AUDIT', *corpus_files],
        '.', norm='sorted-lines' if threads > 1 else 'bytes',
        note=f'matched concurrency (-j {threads} for {"rg/bgrep" if blood_dir else "rg"})')

    # fd: matched -j <threads>
    add('fd', 'fd-ext-fire',
        [refs['fd'], '-j', str(threads), '-e', 'fire', '-t', 'f'],
        ['ffd', '-j', str(threads), '-e', 'fire', '-t', 'f'],
        ['bfd', '-j', str(threads), '-e', 'fire', '-t', 'f'],
        'repo_a', norm='sorted-lines', note=f'matched -j {threads}')
    add('fd', 'fd-regex-hidden-path',
        [refs['fd'], '-j', str(threads), '-H', '-p', r'src/.*/unit_[0-9]+\.(rs|py)$'],
        ['ffd', '-j', str(threads), '-H', '-p', r'src/.*/unit_[0-9]+\.(rs|py)$'],
        ['bfd', '-j', str(threads), '-H', '-p', r'src/.*/unit_[0-9]+\.(rs|py)$'],
        'repo_a', norm='sorted-lines', note=f'matched -j {threads}')
    add('fd', 'fd-noignore-glob',
        [refs['fd'], '-j', str(threads), '-I', '-g', '*.tmp'],
        ['ffd', '-j', str(threads), '-I', '-g', '*.tmp'],
        ['bfd', '-j', str(threads), '-I', '-g', '*.tmp'],
        'repo_a', norm='sorted-lines', note=f'matched -j {threads}')

    # du: POSIX + GNU -b
    bdu_suffix = f' (bdu -j {threads})' if blood_dir else ''
    add('du', 'du-posix-summary-k',
        [refs['du'], '-s', '-k', 'repo_a', 'repo_b'],
        ['fdu', '-s', '-k', 'repo_a', 'repo_b'],
        ['bdu', '-j', str(threads), '-s', '-k', 'repo_a', 'repo_b'],
        '.', note=f'POSIX -s -k with cross-dir hardlink dedup{bdu_suffix}')
    add('du', 'du-posix-depth-c',
        [refs['du'], '-d', '2', '-c', 'repo_a'],
        ['fdu', '-d', '2', '-c', 'repo_a'],
        ['bdu', '-j', str(threads), '-d', '2', '-c', 'repo_a'],
        '.', norm='sorted-then-total', note=f'POSIX -d 2 -c (512B default){bdu_suffix}',
        blood_note='' if platform.system() == 'Linux' else 'bdu defaults to 1K blocks instead of POSIX 512-byte blocks when -k is omitted')
    add('du', 'du-posix-depth-k-c',
        [refs['du'], '-k', '-d', '2', '-c', 'repo_a'],
        ['fdu', '-k', '-d', '2', '-c', 'repo_a'],
        ['bdu', '-j', str(threads), '-k', '-d', '2', '-c', 'repo_a'],
        '.', norm='sorted-then-total', note=f'POSIX -k -d 2 -c (exact 3-way 1K blocks){bdu_suffix}')
    if 'gdu' in refs:
        add('du', 'du-apparent-bytes',
            [refs['gdu'], '-b', '-s', 'repo_a', 'repo_b'],
            ['fdu', '-b', '-s', 'repo_a', 'repo_b'],
            ['bdu', '-j', str(threads), '-b', '-s', 'repo_a', 'repo_b'],
            '.', note=f'gdu -b -s apparent bytes{bdu_suffix}')
    else:
        add('du', 'du-apparent-bytes',
            None,
            ['fdu', '-b', '-s', 'repo_a', 'repo_b'],
            ['bdu', '-j', str(threads), '-b', '-s', 'repo_a', 'repo_b'],
            '.', note=f'Python GNU du -b oracle (gdu absent){bdu_suffix}', oracle='du-b')

    return cases


def time_cmd(cmd, cwd, env):
    start = perf_counter_ns()
    proc = subprocess.run(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
    elapsed_ms = (perf_counter_ns() - start) / 1e6
    return proc, elapsed_ms


def run_benchmark(args):
    refs = find_ref_tools()
    cand_dir = args.candidate_dir.resolve() if args.candidate_dir else None
    blood_dir = args.blood_dir.resolve() if args.blood_dir else None
    selected = {TOOL_ALIASES[t] for t in args.only} if args.only else {'du', 'fd', 'grep', 'jq', 'awk'}

    if cand_dir:
        for tool in sorted(selected):
            exe = cand_dir / FIRE_BIN_NAME[tool]
            if not exe.is_file() or not os.access(exe, os.X_OK):
                raise SystemExit(f'missing executable candidate: {exe}')
    blood_meta = inspect_blood_tools(blood_dir, selected) if blood_dir else None

    rounds = args.rounds if args.rounds is not None else (3 if args.quick else 6)
    warmups = args.warmups if args.warmups is not None else (1 if args.quick else 2)
    if rounds < 1 or warmups < 0 or args.threads < 1:
        raise SystemExit('--rounds >= 1, --warmups >= 0, and --threads >= 1 required')

    with tempfile.TemporaryDirectory(prefix='dropin_bench.') as tmp:
        root = Path(tmp).resolve()
        work = root / 'work'
        home = root / 'home'
        work.mkdir()
        home.mkdir()
        env = make_env(home, args.threads)

        meta, corpus_files = generate_corpora(work, args.seed, args.quick)
        workloads = [w for w in build_workloads(refs, cand_dir, blood_dir, args.threads, corpus_files) if w['tool'] in selected]

        results = []
        for w in workloads:
            cwd = work / w['cwd']
            if w['oracle'] == 'du-b':
                expected_raw = apparent_du_b_oracle(cwd, ['repo_a', 'repo_b'])
                expected_norm = normalize_output(expected_raw, w['norm'])
            else:
                expected_raw = None
                expected_norm = None

            samples = {'ref': [], 'cand': [], 'blood': []}
            role_sha = {'ref': None, 'cand': None, 'blood': None}
            cmds = {'ref': w['ref_cmd'], 'cand': w['cand_cmd'], 'blood': w['blood_cmd']}
            active_roles = [r for r in ('ref', 'cand', 'blood') if cmds[r] is not None]

            if not active_roles:
                # Reference-only mode with du-b oracle: validate oracle output non-empty.
                exp_sha = sha256_bytes(expected_norm)
                results.append({
                    'tool': w['tool'],
                    'name': w['name'],
                    'norm': w['norm'],
                    'note': w['note'],
                    'expected_sha256': exp_sha,
                    'stdout_sha256': exp_sha,
                    'ref_median_ms': None,
                    'cand_median_ms': None,
                    'speedup_ref_over_cand': None,
                })
                print(f"{w['name']:26}  oracle_only  sha={exp_sha[:12]}  ({w['note']})")
                continue

            for rnd in range(-warmups, rounds):
                shift = rnd % len(active_roles)
                order = active_roles[shift:] + active_roles[:shift]
                for role in order:
                    proc, ms = time_cmd(cmds[role], cwd, env)
                    if proc.returncode != 0 or proc.stderr:
                        raise SystemExit(
                            f"{w['name']} ({role}): exit={proc.returncode} err={proc.stderr[:240]!r}"
                        )
                    normed = normalize_output(proc.stdout, w['norm'])
                    digest = sha256_bytes(normed)
                    if role_sha[role] is None:
                        role_sha[role] = digest
                    elif role_sha[role] != digest:
                        raise SystemExit(
                            f"{w['name']} ({role}): nondeterministic stdout across rounds"
                        )
                    if expected_norm is None and role != 'blood':
                        expected_norm = normed
                    elif role == 'blood' and expected_norm is None and 'ref' not in active_roles and 'cand' not in active_roles:
                        expected_norm = normed
                    elif role != 'blood' and normed != expected_norm:
                        raise SystemExit(
                            f"{w['name']} ({role}): output mismatch against baseline\n"
                            f"expected_len={len(expected_norm)} got_len={len(normed)}"
                        )
                    elif role == 'blood' and not w['blood_note'] and expected_norm is not None and normed != expected_norm:
                        raise SystemExit(
                            f"{w['name']} (blood): unexpected output mismatch against baseline\n"
                            f"expected_len={len(expected_norm)} got_len={len(normed)}"
                        )
                    if rnd >= 0:
                        samples[role].append(ms)

            def stats(vals):
                if not vals:
                    return None, None, None
                return median(vals), min(vals), max(vals)

            ref_med, ref_min, ref_max = stats(samples['ref'])
            cand_med, cand_min, cand_max = stats(samples['cand'])
            blood_med, blood_min, blood_max = stats(samples['blood'])
            exp_sha = sha256_bytes(expected_norm) if expected_norm is not None else None
            ratio_ref = (ref_med / cand_med) if (ref_med and cand_med) else None
            ratio_blood = (blood_med / cand_med) if (blood_med and cand_med) else None
            eq_ref = (role_sha['cand'] == role_sha['ref']) if (role_sha['cand'] and role_sha['ref']) else None
            eq_blood = (role_sha['cand'] == role_sha['blood']) if (role_sha['cand'] and role_sha['blood']) else (
                (role_sha['blood'] == exp_sha) if (role_sha['blood'] and exp_sha) else None
            )

            entry = {
                'tool': w['tool'],
                'name': w['name'],
                'norm': w['norm'],
                'note': w['note'],
                'expected_sha256': exp_sha,
                'stdout_sha256': role_sha['cand'] or exp_sha,
                'ref_samples_ms': samples['ref'],
                'cand_samples_ms': samples['cand'],
                'ref_median_ms': ref_med,
                'cand_median_ms': cand_med,
                'speedup_ref_over_cand': ratio_ref,
                'median_ms': cand_med,
                'min_ms': cand_min,
                'max_ms': cand_max,
                'ref_min_ms': ref_min,
                'ref_max_ms': ref_max,
                'ref_stdout_sha256': role_sha['ref'],
                'eq_ref': eq_ref,
                'ratio_vs_ref': ratio_ref,
            }
            if blood_dir:
                entry.update({
                    'blood_samples_ms': samples['blood'],
                    'blood_median_ms': blood_med,
                    'blood_min_ms': blood_min,
                    'blood_max_ms': blood_max,
                    'blood_stdout_sha256': role_sha['blood'],
                    'eq_blood': eq_blood,
                    'ratio_vs_blood': ratio_blood,
                })
                if w['blood_note']:
                    entry['blood_note'] = w['blood_note']
            results.append(entry)

            parts = [f"{w['name']:26}"]
            if cand_med is not None:
                parts.append(f"cand={cand_med:8.3f} ms")
            if blood_med is not None:
                parts.append(f"blood={blood_med:8.3f} ms")
            if ref_med is not None:
                parts.append(f"ref={ref_med:8.3f} ms")
            if ratio_ref is not None:
                parts.append(f"ref/cand={ratio_ref:5.2f}x")
            if ratio_blood is not None:
                parts.append(f"blood/cand={ratio_blood:5.2f}x")
            if eq_blood is False:
                parts.append('eq_blood=False')
            elif cand_med is not None and ref_med is None and blood_med is None:
                parts.append('oracle_verified')
            if ref_med is not None and cand_med is None and blood_med is None:
                parts.append(f"sha={exp_sha[:12]}")
            parts.append(f"({w['note']})")
            print('  '.join(parts))

        report = {
            'utc': datetime.now(timezone.utc).isoformat(),
            'os': platform.system() + ' ' + platform.mac_ver()[0] if platform.system() == 'Darwin' else platform.platform(),
            'machine': platform.machine(),
            'threads': args.threads,
            'seed': args.seed,
            'quick': args.quick,
            'rounds': rounds,
            'warmups': warmups,
            'corpus': meta,
            'references': refs,
            'candidate_dir': str(cand_dir) if cand_dir else None,
            'blood_dir': str(blood_dir) if blood_dir else None,
            'blood_binaries': blood_meta,
            'results': results,
        }
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
            print(f'Wrote report: {args.out}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--candidate-dir', type=Path, help='Directory containing fdu, ffd, fgrep, fjq, fawk binaries')
    parser.add_argument('--blood-dir', type=Path, help='Optional directory containing bdu, bfd, bgrep, bjq, bawk binaries')
    parser.add_argument('--reference-only', action='store_true', help='Run reference baselines & oracles only')
    parser.add_argument('--only', choices=sorted(TOOL_ALIASES), action='append', help='Restrict to specific tool(s)')
    parser.add_argument('--threads', type=int, default=1, help='Matched worker concurrency (default: 1 for 1v1 parity)')
    parser.add_argument('--rounds', type=int, help='Measured rounds per workload')
    parser.add_argument('--warmups', type=int, help='Warmup runs per workload')
    parser.add_argument('--quick', action='store_true', help='Use smaller fixtures and fewer rounds for smoke checks')
    parser.add_argument('--seed', type=int, default=20261219, help='Deterministic PRNG seed for held-out generation')
    parser.add_argument('--out', type=Path, help='Optional JSON output path')
    args = parser.parse_args()
    if not args.candidate_dir and not args.blood_dir and not args.reference_only:
        parser.error('pass --candidate-dir DIR, --blood-dir DIR, or --reference-only')
    run_benchmark(args)


if __name__ == '__main__':
    main()
