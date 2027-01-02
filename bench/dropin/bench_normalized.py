"""Compare pure Fire CLIs on generated fixtures or disjoint public development and held-out corpora."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import locale
import json
import os
import platform
import random
from pathlib import Path
import shutil
import stat
from statistics import median
import subprocess
import tempfile
from time import perf_counter_ns


TOOL_ALIASES = {
    'du': 'du', 'fdu': 'du',
    'fd': 'fd', 'ffd': 'fd',
    'grep': 'grep', 'rg': 'grep', 'fgrep': 'grep',
    'jq': 'jq', 'fjq': 'jq',
    'awk': 'awk', 'fawk': 'awk',
    'sed': 'sed', 'fsed': 'sed',
}
FIRE_BIN_NAME = {'du': 'fdu', 'fd': 'ffd', 'grep': 'fgrep', 'jq': 'fjq', 'awk': 'fawk', 'sed': 'fsed'}
BLOOD_BIN_NAME = {'du': 'bdu', 'fd': 'bfd', 'grep': 'bgrep', 'jq': 'bjq', 'awk': 'bawk'}
WINDOWS = os.name == 'nt'


def executable(directory, name):
    """The program called `name` in `directory`; Windows builds end in .exe."""
    path = directory / name
    if WINDOWS and (directory / (name + '.exe')).is_file():
        return directory / (name + '.exe')
    return path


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
        exe = executable(blood_dir, name).resolve()
        if not exe.is_file() or not os.access(exe, os.X_OK):
            raise SystemExit(f'missing executable Blood binary: {exe}')
        proc = subprocess.run([str(exe), '--version'], capture_output=True, text=True, timeout=10)
        version = (proc.stdout or proc.stderr).strip().splitlines()[0] if (proc.stdout or proc.stderr).strip() else 'unknown'
        st = exe.stat()
        info[name] = {
            'path': str(exe),
            'version': version,
            'size_bytes': st.st_size,
            'nlink': st.st_nlink,
            'sha256': sha256_file(exe),
        }
    return info


def find_ref_tools():
    refs = {}
    candidates = {
        'du': ['/usr/bin/du', 'du'],
        'gdu': ['gdu'],
        'fd': ['fd'],
        'rg': ['/opt/homebrew/bin/rg', 'rg'],
        'grep': ['/usr/bin/grep', 'grep'],
        'jq': ['/usr/bin/jq', 'jq'],
        'awk': ['/usr/bin/awk', 'awk'],
    }
    if WINDOWS:
        # Windows has no system du, grep or awk. Take every reference from PATH, in that order.
        candidates = {key: [key] for key in candidates}
        candidates['awk'] = ['gawk', 'awk']
    for key, opts in candidates.items():
        for opt in opts:
            found = shutil.which(opt)
            if found:
                refs[key] = str(Path(found).resolve())
                break
    if platform.system() == 'Linux':                # GNU, so it has -b
        refs.setdefault('gdu', refs['du'])
    if WINDOWS and 'du' in refs and 'gdu' not in refs:
        if b'GNU coreutils' in subprocess.run([refs['du'], '--version'], capture_output=True).stdout:
            refs['gdu'] = refs['du']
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


def make_env(home, language='C'):
    if WINDOWS:
        # Windows processes need SystemRoot. MSYS2's GNU tools read LC_ALL and find their
        # shell on PATH.
        system = os.environ.get('SystemRoot', r'C:\Windows')
        tools = [str(Path(found).parent) for found in (shutil.which('gawk'),) if found]
        return {
            'SystemRoot': system,
            'windir': system,
            'PATH': os.pathsep.join([*tools, os.path.join(system, 'System32'), system]),
            'HOME': str(home),
            'USERPROFILE': str(home),
            'APPDATA': str(home),
            'LOCALAPPDATA': str(home),
            'TEMP': str(home),
            'TMP': str(home),
            'XDG_CONFIG_HOME': str(home),
            'RIPGREP_CONFIG_PATH': os.devnull,
            'LC_ALL': language,
            'LANG': language,
            'NO_COLOR': '1',
        }
    return {
        'PATH': '/usr/bin:/bin:/opt/homebrew/bin',
        'HOME': str(home),
        'XDG_CONFIG_HOME': str(home),
        'RIPGREP_CONFIG_PATH': '/dev/null',
        'LC_ALL': language,
        'LANG': language,
        'NO_COLOR': '1',
    }


def generate_corpora(work, seed, quick):
    """Build non-uniform fixtures for all five tool classes."""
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
    (repo_a / '.gitignore').write_text('*.o\n*.tmp\ntarget/\n!keep.tmp\n', newline='\n')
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
    raise ValueError(f'unknown mode: {mode}')


def sed_programs(split):
    """Portable sed scripts. Each public question consumes a different file."""
    lower = 'abcdefghijklmnopqrstuvwxyz'
    upper = lower.upper()
    if split:
        held = split == 'held'
        literal = 's|"name":|"module":|g' if held else 's|"version":|"release":|g'
        yield 'literal', [literal, 'versions.ndjson']
        yield 'range', ['-n', '2501,12500p' if held else '501,8500p', 'source.txt']
        remove = ('tarball', 'integrity') if held else ('shasum', 'license')
        yield 'delete', ['-e', f'/"{remove[0]}"/d', '-e', f'/"{remove[1]}"/d', 'pretty.json']
        fields = r's/^([^,]*),([^,]*),([^,]*),/\3,\2,\1,/' if held else r's/^([^,]*),([^,]*),/\2,\1,/'
        yield 'captures', ['-E', fields, 'table.csv']
        yield 'translate', [f'y/{upper}/{lower}/' if held else f'y/{lower}/{upper}/', 'packages.tsv']
        begin, end, records = '^Package: ', '^Section: ' if held else '^Version: ', 'packages.txt'
        pairs = 'packages.ndjson' if held else 'crates.ndjson'
    else:
        # Generated fixtures are for quick local checks only.
        yield 'literal', ['s|/api/v1/|/api/v3/|g', 'access.tsv']
        yield 'range', ['-n', '101,350p', 'corpus_all.txt']
        yield 'delete', ['-e', '/"latency_ms"/d', '-e', '/"trace"/d', 'events_pretty.json']
        yield 'captures', ['-E', 's/^([^\t]+)\t([^\t]+)\t/\\2\t\\1\t/', 'access.tsv']
        yield 'translate', [f'y/{lower}/{upper}/', 'corpus_all.txt']
        begin, end, records = '"status"', '"tags"', 'events_pretty.json'
        pairs = 'events.ndjson'
    # Branch to the end of the script unless this line completes a pair.
    yield 'hold-branch', ['-n', '-e', f'/{begin}/h', '-e', f'/{end}/!b', '-e', 'H;x;p', records]
    yield 'multiline', ['-n', r'N;s/\n/ /;p', pairs]


def build_workloads(refs, cand_dir, blood_dir, threads, corpus_files=None, split=None, *,
                    flat_jq=False, everyday_awk=False, grep_definitions=False):
    cases = []

    def add(tool, name, ref_cmd, cand_cmd, blood_cmd, cwd, note='', oracle=None):
        # Host du has no -j, so use it only for correctness in parallel runs.
        cases.append({
            'tool': tool,
            'name': name,
            'ref_cmd': ref_cmd,
            'time_ref': tool != 'du' or threads == 1,
            'cand_cmd': ([str(executable(cand_dir, FIRE_BIN_NAME[tool])), *cand_cmd[1:]] if cand_dir else None),
            'blood_cmd': ([str(executable(blood_dir, BLOOD_BIN_NAME[tool])), *blood_cmd[1:]] if (blood_dir and blood_cmd) else None),
            'cwd': cwd,
            'norm': 'sorted-lines' if tool == 'fd' and threads > 1 else 'bytes',
            'note': note,
            'oracle': oracle,
        })

    if grep_definitions:
        # Search the entire tree, including hidden and ignored files. The
        # reference and Blood both use rg's spelling for recursive search.
        if split == 'held':
            from grep_definitions_held import TERMS
        else:
            TERMS = [('scheduler', 'func gopark('), ('goroutine', 'func newproc1(')]
        for label, term in TERMS:
            for mode, flag in [('list', '-l'), ('lines', '-n')]:
                args = [flag, '-F', term, 'tree']
                rg = ['--no-config', '-j', str(threads), '-uu', *args]
                add('grep', f'grep-definition-{label}-{mode}', [refs['rg'], *rg],
                    ['fgrep', '-j', str(threads), '-r', '-I', *args], ['bgrep', *rg],
                    '.', note=f'public source lookup ({split})')
                cases[-1]['require_match'] = True
        return cases

    if everyday_awk:
        if split == 'held':
            from everyday_awk_held import CASES
        else:
            from everyday_awk_dev import CASES
        for name, args in CASES:
            add('awk', f'awk-everyday-{name}', [refs['awk'], *args], ['fawk', *args], ['bawk', *args],
                '.', note=f'public everyday awk ({split})')
        return cases

    if flat_jq:
        # Both encodings come from the same package table. Do not load the default questions.
        if split == 'held':
            from flat_jq_held import condition, projection
        else:
            condition, projection = '.installed >= 4096', '.package'
        select = f'select({condition})'
        for query, expr in [('select', select), ('project', f'{select} | {projection}')]:
            for form, prefix, path in [('ndjson', '', 'packages.ndjson'), ('array', '.[] | ', 'packages.json')]:
                args = ['-c', prefix + expr, path]
                add('jq', f'jq-flat-{query}-{form}', [refs['jq'], *args], ['fjq', *args], ['bjq', *args],
                    '.', note=f'public package records ({split})')
        return cases

    if 'sed' in refs:
        source = f'public corpus ({split})' if split else 'generated fixtures'
        for name, args in sed_programs(split):
            add('sed', f'sed-{name}', [refs['sed'], *args], ['fsed', *args], None,
                '.', note=f'{source}, single worker, cold process, filesystem cache uncontrolled')
        if len(refs) == 1:
            return cases

    if split:
        import bench_corpora
        for w in bench_corpora.workloads(split, threads):
            ref, *args = w['ref']
            tool = TOOL_ALIASES[w['tool']]
            add(tool, w['name'], [refs[ref], *args], [w['tool'], *w['fire']],
                [BLOOD_BIN_NAME[tool], *w['blood']], '.', note=f'public corpus ({split})')
        return cases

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
        '.', note='1-thread vs 1-thread, including array iteration order')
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
        ['fgrep', '-j', '1', '-F', '-c', 'err', 'corpus_all.txt'],
        ['bgrep', '--no-config', '-j', '1', '-F', '-c', 'err', 'corpus_all.txt'],
        '.', note=f'1-thread vs 1-thread (rg -j 1{", bgrep -j 1" if blood_dir else ""})')
    add('grep', 'grep-long-literal-1t',
        [refs['rg'], '--no-config', '-j', '1', '-F', '-n', 'parse_header_frame_boundary', 'corpus_all.txt'],
        ['fgrep', '-j', '1', '-F', '-n', 'parse_header_frame_boundary', 'corpus_all.txt'],
        ['bgrep', '--no-config', '-j', '1', '-F', '-n', 'parse_header_frame_boundary', 'corpus_all.txt'],
        '.', note=f'1-thread vs 1-thread (rg -j 1{", bgrep -j 1" if blood_dir else ""})')
    add('grep', 'grep-regex-1t',
        [refs['rg'], '--no-config', '-j', '1', '-c', r'fn [a-z_][a-z0-9_]*\(', 'corpus_all.txt'],
        ['fgrep', '-j', '1', '-E', '-c', r'fn [a-z_][a-z0-9_]*\(', 'corpus_all.txt'],
        ['bgrep', '--no-config', '-j', '1', '-c', r'fn [a-z_][a-z0-9_]*\(', 'corpus_all.txt'],
        '.', note=f'1-thread vs 1-thread ({"rg/bgrep" if blood_dir else "rg"} ERE default{" without -E" if blood_dir else ""} vs fgrep -E)')
    add('grep', 'grep-multifile-matched',
        [refs['rg'], '--no-config', '-j', str(threads), '-F', '-l', 'TODO_AUDIT', *corpus_files],
        ['fgrep', '-j', str(threads), '-F', '-l', 'TODO_AUDIT', *corpus_files],
        ['bgrep', '--no-config', '-j', str(threads), '-F', '-l', 'TODO_AUDIT', *corpus_files],
        '.', note=f'matched concurrency (-j {threads} for {"rg/bgrep" if blood_dir else "rg"})')

    # fd: matched -j <threads>
    add('fd', 'fd-ext-fire',
        [refs['fd'], '-j', str(threads), '-e', 'fire', '-t', 'f'],
        ['ffd', '-j', str(threads), '-e', 'fire', '-t', 'f'],
        ['bfd', '-j', str(threads), '-e', 'fire', '-t', 'f'],
        'repo_a', note=f'matched -j {threads}')
    add('fd', 'fd-regex-hidden-path',
        [refs['fd'], '-j', str(threads), '-H', '-p', r'src/.*/unit_[0-9]+\.(rs|py)$'],
        ['ffd', '-j', str(threads), '-H', '-p', r'src/.*/unit_[0-9]+\.(rs|py)$'],
        ['bfd', '-j', str(threads), '-H', '-p', r'src/.*/unit_[0-9]+\.(rs|py)$'],
        'repo_a', note=f'matched -j {threads}')
    add('fd', 'fd-noignore-glob',
        [refs['fd'], '-j', str(threads), '-I', '-g', '*.tmp'],
        ['ffd', '-j', str(threads), '-I', '-g', '*.tmp'],
        ['bfd', '-j', str(threads), '-I', '-g', '*.tmp'],
        'repo_a', note=f'matched -j {threads}')

    # du: POSIX + GNU -b
    du_suffix = f' (-j {threads} on the tools that support it)'
    add('du', 'du-posix-summary-k',
        [refs['du'], '-s', '-k', 'repo_a', 'repo_b'],
        ['fdu', '-j', str(threads), '-s', '-k', 'repo_a', 'repo_b'],
        ['bdu', '-j', str(threads), '-s', '-k', 'repo_a', 'repo_b'],
        '.', note=f'POSIX -s -k with cross-dir hardlink dedup{du_suffix}')
    add('du', 'du-posix-depth-c',
        [refs['du'], '-d', '2', '-c', 'repo_a'],
        ['fdu', '-j', str(threads), '-d', '2', '-c', 'repo_a'],
        ['bdu', '-j', str(threads), '-d', '2', '-c', 'repo_a'],
        '.', note=f'POSIX -d 2 -c (host default units){du_suffix}')
    add('du', 'du-posix-depth-k-c',
        [refs['du'], '-k', '-d', '2', '-c', 'repo_a'],
        ['fdu', '-j', str(threads), '-k', '-d', '2', '-c', 'repo_a'],
        ['bdu', '-j', str(threads), '-k', '-d', '2', '-c', 'repo_a'],
        '.', note=f'POSIX -k -d 2 -c (exact 3-way 1K blocks){du_suffix}')
    if 'gdu' in refs:
        add('du', 'du-apparent-bytes',
            [refs['gdu'], '-b', '-s', 'repo_a', 'repo_b'],
            ['fdu', '-j', str(threads), '-b', '-s', 'repo_a', 'repo_b'],
            ['bdu', '-j', str(threads), '-b', '-s', 'repo_a', 'repo_b'],
            '.', note=f'gdu -b -s apparent bytes{du_suffix}')
    else:
        add('du', 'du-apparent-bytes',
            None,
            ['fdu', '-j', str(threads), '-b', '-s', 'repo_a', 'repo_b'],
            ['bdu', '-j', str(threads), '-b', '-s', 'repo_a', 'repo_b'],
            '.', note=f'Python GNU du -b oracle (gdu absent){du_suffix}', oracle='du-b')

    return cases


def launch_args(cmd):
    """The command line for subprocess. MSYS2 and Cygwin programs parse it by their own rules and
    expand unquoted wildcards and braces, so quote every argument for them."""
    if WINDOWS and any((Path(cmd[0]).parent / dll).is_file() for dll in ('msys-2.0.dll', 'cygwin1.dll')):
        return ' '.join('"' + str(arg).replace('\\', '\\\\').replace('"', '\\"') + '"' for arg in cmd)
    return cmd


def time_cmd(cmd, cwd, env):
    argv = launch_args(cmd)
    start = perf_counter_ns()
    proc = subprocess.run(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
    elapsed_ms = (perf_counter_ns() - start) / 1e6
    return proc, elapsed_ms


def measure(w, cwd, env, warmups, rounds, *, grep_outputs=None):
    """Establish parity before rotating the launch order; recheck every sample."""
    cmds = {r: w[f'{r}_cmd'] for r in ('ref', 'cand', 'blood') if w[f'{r}_cmd']}
    samples = {r: [] for r in ('ref', 'cand', 'blood')}
    status = {}
    failed = {}
    if w['oracle'] == 'du-b':
        want = (0, sha256_bytes(apparent_du_b_oracle(cwd, ['repo_a', 'repo_b'])))
    else:
        want = None

    def run(role, phase):
        try:
            proc, ms = time_cmd(cmds[role], cwd, env)
        except subprocess.TimeoutExpired:
            status.pop(role, None)
            failed[role] = f'{phase}: timeout'
            return None
        try:
            data = normalize_output(proc.stdout, w['norm'])
        except ValueError as e:
            failed[role] = f'{phase}: {e}'
            data = proc.stdout
        status[role] = dict(exit=proc.returncode, sha256=sha256_bytes(data), bytes=len(data),
                            stderr=proc.stderr[:240].decode('utf-8', 'replace'))
        if w['norm'] != 'bytes':
            status[role]['raw_sha256'] = sha256_bytes(proc.stdout)
        if grep_outputs is not None:
            # Retain the reference used by the gate even if a later reference
            # invocation overwrites its status. Never serialize these bytes.
            if role == 'ref' and phase == 'preflight':
                grep_outputs['expected'] = proc.stdout
            grep_outputs[role] = proc.stdout
        got = (proc.returncode, status[role]['sha256'])
        # grep and rg also have a successful no-match outcome.
        if proc.stderr or (proc.returncode != 0 and not (w['tool'] == 'grep' and proc.returncode == 1)):
            failed[role] = f'{phase}: exit={proc.returncode}, stderr={proc.stderr[:120]!r}'
        elif w.get('require_match') and (proc.returncode or not proc.stdout):
            failed[role] = f'{phase}: no definition found'
        elif want is not None and got != want:
            failed[role] = f'{phase}: exit or stdout differs from reference'
        elif phase == 'timed':
            samples[role].append(ms)
        return got

    for role in cmds:
        result = run(role, 'preflight')
        if role == 'ref':
            want = result
    # Discard all timings for a row if even one later sample disagrees.
    # Keep the failing hashes and exit codes in the report.
    roles = [role for role in cmds if role != 'ref' or w['time_ref']]
    for rnd in range(-warmups, rounds):
        if failed or not roles:
            break
        shift = rnd % len(roles)
        for role in roles[shift:] + roles[:shift]:
            run(role, 'timed' if rnd >= 0 else 'warmup')
            if failed:
                break
    if failed:
        for values in samples.values():
            values.clear()
    return samples, status, failed, want


def grep_lf_relation(expected, actual):
    """Describe a rejected row without changing any bytes or the parity decision."""
    if expected == actual:
        return 'identical'

    def records(data):
        lines = data.split(b'\n')
        tail = lines.pop()  # Any unterminated suffix must stay last and match exactly.
        return tail, Counter(lines)

    if len(expected) == len(actual) and records(expected) == records(actual):
        return 'order-only'
    return 'different'


def grep_output_checks(w, cwd, env, expected):
    """Untimed raw stdout evidence only. Never retry the comparison gate."""
    def check(cmd):
        try:
            proc = subprocess.run(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                  capture_output=True, timeout=60)
        except subprocess.TimeoutExpired:
            return {'error': 'timeout'}
        except OSError as error:
            return {'error': str(error)}
        return dict(exit=proc.returncode, bytes=len(proc.stdout), sha256=sha256_bytes(proc.stdout),
                    stderr_bytes=len(proc.stderr),
                    lf_vs_preflight_ref=grep_lf_relation(expected, proc.stdout))

    checks = {}
    for role in ('ref', 'cand', 'blood'):
        cmd = w[f'{role}_cmd']
        if cmd:
            serial = cmd.copy()
            serial[serial.index('-j') + 1] = '1'
            checks[role] = dict(repeat=check(cmd), serial=check(serial))
    return checks


def parallel_workload(w):
    # All public fd/du searches accept -j. Only recursive grep uses a pool.
    return w['tool'] in ('du', 'fd') or (w['tool'] == 'grep' and '-r' in w['cand_cmd'])


def run_benchmark(args):
    cand_dir = args.candidate_dir.resolve() if args.candidate_dir else None
    blood_dir = args.blood_dir.resolve() if args.blood_dir else None
    selected = {TOOL_ALIASES[t] for t in args.only} if args.only else {'du', 'fd', 'grep', 'jq', 'awk'}
    # Standalone sed comparisons should not require fd, rg or jq to be installed.
    refs = {} if selected == {'sed'} else find_ref_tools()
    if 'sed' in selected:
        sed = args.sed_reference or shutil.which('/usr/bin/sed') or shutil.which('sed')
        if not sed or not Path(sed).is_file() or not os.access(sed, os.X_OK):
            raise SystemExit(f'missing executable sed reference: {sed or "sed"}')
        # Preserve the basename of a user-supplied gsed symlink.
        refs['sed'] = str(Path(sed).absolute())

    if args.parallel_only:
        if not args.split or args.threads < 2 or not cand_dir:
            raise SystemExit('--parallel-only needs a public split, a candidate and --threads >= 2')
        selected &= {'du', 'fd', 'grep'}
        if not selected:
            raise SystemExit('no parallel workloads selected')

    candidate_nlink = {}
    if cand_dir:
        for tool in sorted(selected):
            exe = executable(cand_dir, FIRE_BIN_NAME[tool])
            if not exe.is_file() or not os.access(exe, os.X_OK):
                raise SystemExit(f'missing executable candidate: {exe}')
            candidate_nlink[tool] = exe.stat().st_nlink
    blood_meta = inspect_blood_tools(blood_dir, selected) if blood_dir else None

    rounds = args.rounds if args.rounds is not None else (3 if args.quick else 6)
    warmups = args.warmups if args.warmups is not None else (1 if args.quick else 2)
    if rounds < 1 or warmups < 0 or args.threads < 1:
        raise SystemExit('--rounds >= 1, --warmups >= 0, and --threads >= 1 required')

    with tempfile.TemporaryDirectory(prefix='dropin_bench.') as tmp:
        root = Path(tmp).resolve()
        home = root / 'home'
        home.mkdir()
        # Reject unavailable locales before collecting any measurements.
        previous = locale.setlocale(locale.LC_ALL)
        try:
            locale.setlocale(locale.LC_ALL, args.locale)
        except locale.Error:
            raise SystemExit(f'locale unavailable: {args.locale}')
        finally:
            locale.setlocale(locale.LC_ALL, previous)
        env = make_env(home, args.locale)

        if args.split:
            work = args.corpus_root.resolve() / args.split
            manifest = work / 'manifest.json'
            if not manifest.is_file():
                raise SystemExit(f'missing {manifest}, first use bench_corpora.py fetch --root {args.corpus_root} --splits {args.split}')
            meta = json.loads(manifest.read_text())
            corpus_files = None
        else:
            work = root / 'work'
            work.mkdir()
            meta, corpus_files = generate_corpora(work, args.seed, args.quick)
        workloads = build_workloads(refs, cand_dir, blood_dir, args.threads, corpus_files, args.split,
                                    flat_jq=args.flat_jq, everyday_awk=args.everyday_awk,
                                    grep_definitions=args.grep_definitions)
        if cand_dir and 'sed' in selected and Path(refs['sed']).name == 'gsed':
            # fsed selects its GNU dialect through argv[0]. Keep every script
            # and flag identical and continue hashing the original candidate.
            alias = root / 'gsed'
            alias.symlink_to(executable(cand_dir, FIRE_BIN_NAME['sed']))
            for w in workloads:
                if w['tool'] == 'sed':
                    w['cand_cmd'][0] = str(alias)
        results = []
        rejected_grep = []
        for w in workloads:
            if w['tool'] not in selected or (args.parallel_only and not parallel_workload(w)):
                continue
            probe = (args.threads > 1 and w['tool'] == 'grep' and w['cand_cmd']
                     and parallel_workload(w) and w['norm'] == 'bytes')
            grep_outputs = {} if probe else None
            samples, status, failed, want = measure(w, work / w['cwd'], env, warmups, rounds,
                                                    grep_outputs=grep_outputs)
            role_sha = {r: status.get(r, {}).get('sha256') for r in samples}

            def stats(vals):
                if not vals:
                    return None, None, None
                return median(vals), min(vals), max(vals)

            ref_med, ref_min, ref_max = stats(samples['ref'])
            cand_med, cand_min, cand_max = stats(samples['cand'])
            blood_med, blood_min, blood_max = stats(samples['blood'])
            exp_code, exp_sha = want or (None, None)
            ratio_ref = (ref_med / cand_med) if (ref_med and cand_med) else None
            ratio_blood = (blood_med / cand_med) if (blood_med and cand_med) else None
            eq_ref = ('ref' not in failed and 'cand' not in failed) if cand_dir else None
            blood_eq_ref = 'ref' not in failed and 'blood' not in failed

            entry = {
                'tool': w['tool'],
                'name': w['name'],
                'norm': w['norm'],
                'note': w['note'],
                'expected_sha256': exp_sha,
                'stdout_sha256': role_sha['cand'] if cand_dir else exp_sha,
                'expected_exit': exp_code,
                'status': status,
                'failed': failed,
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
            if w['tool'] == 'sed':
                entry['args'] = w['ref_cmd'][1:]
                entry['candidate_name'] = Path(w['cand_cmd'][0]).name if cand_dir else None
            if blood_dir:
                entry.update({
                    'blood_samples_ms': samples['blood'],
                    'blood_median_ms': blood_med,
                    'blood_min_ms': blood_min,
                    'blood_max_ms': blood_max,
                    'blood_stdout_sha256': role_sha['blood'],
                    'blood_eq_ref': blood_eq_ref,
                    'eq_blood': blood_eq_ref and (eq_ref is not False),
                    'ratio_vs_blood': ratio_blood,
                })
            results.append(entry)
            if (failed and probe and exp_code == 0
                    and all(status.get(r, {}).get('exit') == 0 and not status[r]['stderr']
                            for r in samples if w[f'{r}_cmd'])):
                rejected_grep.append((w, entry, grep_outputs))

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
            if failed:
                parts.extend(f'{role} FAIL {reason}' for role, reason in failed.items())
            elif w['oracle'] and cand_med is not None and blood_med is None:
                parts.append('oracle_verified')
            if not failed and cand_med is None and blood_med is None:
                parts.append(f"sha={exp_sha[:12]}")
            parts.append(f"({w['note']})")
            print('  '.join(parts), flush=True)

        # Extra reads must not affect launch order, warm the next measured
        # workload, or change any failure or timing decision.
        for w, entry, outputs in rejected_grep:
            expected = outputs['expected']
            for role, status in entry['status'].items():
                status['lf_vs_preflight_ref'] = grep_lf_relation(expected, outputs[role])
            entry['grep_output_checks'] = grep_output_checks(w, work / w['cwd'], env, expected)

        report = {
            'utc': datetime.now(timezone.utc).isoformat(),
            'os': platform.system() + ' ' + platform.mac_ver()[0] if platform.system() == 'Darwin' else platform.platform(),
            'machine': platform.machine(),
            'threads': args.threads,
            'locale': args.locale,
            'parallel_only': args.parallel_only,
            'seed': None if args.split else args.seed,
            'split': args.split or 'generated',
            'quick': args.quick,
            'rounds': rounds,
            'warmups': warmups,
            'corpus': meta,
            'references': refs,
            'candidate_dir': str(cand_dir) if cand_dir else None,
            'candidate_sha256': {t: sha256_file(executable(cand_dir, FIRE_BIN_NAME[t]))
                                 for t in sorted(selected)} if cand_dir else None,
            'candidate_nlink': candidate_nlink if cand_dir else None,
            'blood_dir': str(blood_dir) if blood_dir else None,
            'blood_binaries': blood_meta,
            'results': results,
        }
        if args.flat_jq:
            report['supplement'] = 'flat-jq'
        if args.everyday_awk:
            report['supplement'] = 'everyday-awk'
        if args.grep_definitions:
            report['supplement'] = 'grep-definitions'
        if 'sed' in selected:
            report['reference_sha256'] = {'sed': sha256_file(Path(refs['sed']))}
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8', newline='\n')
            print(f'Wrote report: {args.out}')
        failures = sum(bool(r['failed']) for r in results)
        if failures:
            raise SystemExit(f'{failures}/{len(results)} workloads failed parity, see diagnostics above')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--candidate-dir', type=Path, help='Directory containing the selected Fire binaries')
    parser.add_argument('--blood-dir', type=Path, help='Optional directory containing bdu, bfd, bgrep, bjq, bawk binaries')
    parser.add_argument('--reference-only', action='store_true', help='Run reference baselines & oracles only')
    parser.add_argument('--corpus-root', type=Path, help='Directory prepared by bench_corpora.py fetch')
    parser.add_argument('--split', choices=('dev', 'held'), help='Use the development or held-out public corpus')
    parser.add_argument('--only', choices=sorted(TOOL_ALIASES), action='append',
                        help='Restrict to specific tool(s). Use --only sed to compare fsed with the host sed.')
    parser.add_argument('--sed-reference', type=Path,
                        help='Override the host sed with this executable. A gsed basename selects GNU mode for fsed.')
    supplement = parser.add_mutually_exclusive_group()
    supplement.add_argument('--grep-definitions', action='store_true', help='Only recursive source lookups with nonempty output')
    supplement.add_argument('--everyday-awk', action='store_true', help='Only six single-worker awk questions on a public split')
    supplement.add_argument('--flat-jq', action='store_true', help='Only the single-worker package selection supplement on a public split')
    parser.add_argument('--parallel-only', action='store_true', help='Run just public fd, du and recursive grep at matched worker counts')
    parser.add_argument('--locale', default='C', help='Installed locale for all three executables, e.g. en_US.UTF-8')
    parser.add_argument('--threads', type=int, default=1, help='Matched worker concurrency (default: 1 for 1v1 parity)')
    parser.add_argument('--rounds', type=int, help='Measured rounds per workload')
    parser.add_argument('--warmups', type=int, help='Warmup runs per workload')
    parser.add_argument('--quick', action='store_true', help='Use fewer rounds and smaller generated fixtures')
    parser.add_argument('--seed', type=int, default=20261219, help='PRNG seed for generated fixtures')
    parser.add_argument('--out', type=Path, help='Optional JSON output path')
    args = parser.parse_args()
    if not args.candidate_dir and not args.blood_dir and not args.reference_only:
        parser.error('pass --candidate-dir DIR, --blood-dir DIR, or --reference-only')
    if bool(args.corpus_root) != bool(args.split):
        parser.error('pass both --corpus-root and --split for public data')
    if args.reference_only and (args.candidate_dir or args.blood_dir):
        parser.error('--reference-only cannot be combined with a candidate or Blood')
    if any(TOOL_ALIASES[t] == 'sed' for t in args.only or []):
        if args.threads != 1 or args.parallel_only or args.blood_dir:
            parser.error('sed requires --threads 1 and a host comparison without --parallel-only or --blood-dir')
    elif args.sed_reference:
        parser.error('--sed-reference requires --only sed')
    if args.flat_jq:
        if not args.split or args.threads != 1 or args.parallel_only or any(TOOL_ALIASES[t] != 'jq' for t in args.only or []):
            parser.error('--flat-jq needs a public split, --threads 1 and only jq')
        args.only = ['jq']
    if args.everyday_awk:
        if not args.split or args.threads != 1 or args.parallel_only or any(TOOL_ALIASES[t] != 'awk' for t in args.only or []):
            parser.error('--everyday-awk needs a public split, --threads 1 and only awk')
        args.only = ['awk']
    if args.grep_definitions:
        if not args.split or any(TOOL_ALIASES[t] != 'grep' for t in args.only or []):
            parser.error('--grep-definitions needs a public split and only grep')
        args.only = ['grep']
    run_benchmark(args)


if __name__ == '__main__':
    main()
