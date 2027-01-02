"""Fire vs Blood vs the host tools on public corpora at real sizes.

bench_normalized.py covers short runs, where process startup dominates. This
runner covers the other end: real package indexes, source trees, registry
JSON and flight records, from a few MB up to 100 MB and 150,000 files.

    python3 -B bench/dropin/bench_corpora.py fetch --root DIR
    python3 -B bench/dropin/bench_corpora.py run --root DIR --split dev \
        --fire-dir .fire-build/tools --blood-dir DIR --threads 1

Two disjoint splits (AGENTS.md rule 6). Tune on `dev`. `held` is for
publishing: it shares no file with `dev` and asks different questions, except
that fd-default, du-summary and du-directories walk a whole tree in both.
Its queries are in held_out.py, which nobody who tunes the tools may open.
A third split, `blood`, is Blood's own benchmark on its own generated files
(blood_suite.py). It is synthetic: neither for tuning nor for headlines.
Every timed run must first produce the same bytes as the host reference.
Sorting unordered output is the only normalization. Nothing is rewritten.
"""
import argparse
import csv
from datetime import datetime, timezone
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import random
import shutil
from statistics import median
import subprocess
import sys
import tarfile
import tempfile
from threading import Timer
from time import perf_counter_ns

import blood_suite

UBUNTU = 'https://archive.ubuntu.com/ubuntu'
NPM = 'https://registry.npmjs.org'
CRATES = 'https://index.crates.io'

# name -> url. `fetch` writes the SHA-256 of what it got to manifest.json, and
# `run` copies that into the report: indexes are living documents.
SOURCES = {
    'dev': {
        'contents.gz': f'{UBUNTU}/dists/noble/Contents-amd64.gz',
        'packages.gz': f'{UBUNTU}/dists/noble/universe/binary-amd64/Packages.gz',
        'npm-react.json': f'{NPM}/react',
        'npm-webpack.json': f'{NPM}/webpack',
        'crate-tokio.ndjson': f'{CRATES}/to/ki/tokio',
        'crate-clap.ndjson': f'{CRATES}/cl/ap/clap',
        'vega.tgz': f'{NPM}/vega-datasets/-/vega-datasets-3.3.1.tgz',
        # Python 3.12 and Go trees come from the same archive as the text.
        'tree.tar.xz': f'{UBUNTU}/pool/main/p/python3.12/python3.12_3.12.3.orig.tar.xz',
        'tree2.tar.gz': f'{UBUNTU}/pool/main/g/golang-1.22/golang-1.22_1.22.2.orig.tar.gz',
    },
    'held': {
        'contents.gz': f'{UBUNTU}/dists/jammy/Contents-amd64.gz',
        'packages.gz': f'{UBUNTU}/dists/jammy/universe/binary-amd64/Packages.gz',
        'npm-typescript.json': f'{NPM}/typescript',
        'npm-vite.json': f'{NPM}/vite',
        'crate-serde.ndjson': f'{CRATES}/se/rd/serde',
        'crate-windows-sys.ndjson': f'{CRATES}/wi/nd/windows-sys',
        'flights.tar.gz': 'https://files.pythonhosted.org/packages/a1/6a/'
                          'ce6fe2de399a54e1fc4c4b60c61987854974b936bab6d0f6444bc76939db/nycflights13-0.0.3.tar.gz',
        'tree.tar.xz': f'{UBUNTU}/pool/main/l/llvm-toolchain-18/llvm-toolchain-18_18.1.8.orig.tar.xz',
    },
}
LIMIT = 60  # seconds before a run is killed and reported as exit -9
BLOOD = {'fgrep': 'bgrep', 'ffd': 'bfd', 'fdu': 'bdu', 'fjq': 'bjq', 'fawk': 'bawk'}


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- corpora

def slice_lines(src, dst, skip, size):
    """Copy whole lines from a gzip stream: skip `skip` bytes, keep about `size`."""
    with gzip.open(src, 'rb') as fh, open(dst, 'wb') as out:
        while skip > 0:
            got = fh.read(min(skip, 1 << 20))
            if not got:
                raise SystemExit(f'{src} is shorter than expected')
            skip -= len(got)
        fh.readline()
        while size > 0:
            block = fh.read(1 << 20)
            if not block:
                break
            block += fh.readline()
            out.write(block)
            size -= len(block)


def packages_table(src, dst):
    """Debian control stanzas -> TSV: name, version, section, installed KiB, bytes, description."""
    keep = ('Package', 'Version', 'Section', 'Installed-Size', 'Size', 'Description')
    with open(src, encoding='utf-8') as fh, open(dst, 'w', encoding='utf-8', newline='\n') as out:
        row = {}
        for line in fh:
            if line == '\n':
                if row:
                    out.write('\t'.join(row.get(k, '-').replace('\t', ' ') for k in keep) + '\n')
                row = {}
            elif line[0] != ' ':
                k, _, v = line.rstrip('\n').partition(': ')
                row[k] = v


def packages_records(src, lines, array):
    """The same table as small flat JSON records, one on each line and all in one array."""
    names = ('package', 'version', 'section', 'installed', 'size', 'description')
    with open(src, encoding='utf-8') as fh:
        rows = [json.dumps({k: int(v) if v.isdigit() and k in ('installed', 'size') else v for k, v in zip(names, line.rstrip('\n').split('\t'))},
                           ensure_ascii=False, separators=(',', ':')) for line in fh]
    lines.write_text(''.join(row + '\n' for row in rows), encoding='utf-8', newline='\n')
    array.write_text('[' + ','.join(rows) + ']\n', encoding='utf-8', newline='\n')


def access_log(dst, seed, rows):
    """Variable-width web log. The only generated input; no public one is as large."""
    rng = random.Random(seed)
    paths = ['/api/v1/users', '/api/v2/orders/items', '/static/js/app.min.js', '/health', '/index.html',
             '/api/v3/search', '/images/2026/11/photo_0001.jpg', '/login', '/a', '/docs/guide/getting-started/']
    agents = ['curl/8.5.0', 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36', 'Googlebot/2.1', '-',
              'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Version/17.1 Safari/605.1.15']
    with open(dst, 'w', encoding='utf-8', newline='\n') as out:
        for n in range(rows):
            q = ''.join(f'&{rng.choice("abcdeqrstz")}={rng.getrandbits(rng.choice((4, 16, 40)))}'
                        for _ in range(rng.choice((0, 0, 1, 2, 5))))
            path = rng.choice(paths) + ('?' + q[1:] if q else '')
            size = '-' if rng.random() < .06 else str(int(rng.lognormvariate(8, 2)))
            out.write(f'{rng.randrange(1, 224)}.{rng.randrange(256)}.{rng.randrange(256)}.{rng.randrange(256)}\t'
                      f'2026-12-{1 + n * 28 // rows:02d}T{rng.randrange(24):02d}:{rng.randrange(60):02d}\t{path}\t'
                      f'{rng.choice((200, 200, 200, 200, 204, 301, 304, 400, 404, 404, 500, 503))}\t{size}\t'
                      f'{rng.gauss(12, 40):.3f}\t{rng.choice(agents)}\n')


def concat_sources(tree, dst, suffixes, limit):
    with open(dst, 'wb') as out:
        # WindowsPath sorts without regard to case; keep the order of POSIX paths.
        for path in sorted((p for p in Path(tree).rglob('*') if p.suffix in suffixes), key=lambda p: p.parts):
            if limit <= 0:
                return
            if path.is_file() and not path.is_symlink():
                data = path.read_bytes()
                if b'\0' in data:
                    continue
                data += b'' if data.endswith(b'\n') else b'\n'
                out.write(data)
                limit -= len(data)


def split_registry(srcs, dst):
    """One package version per line, exactly as the registry describes it."""
    with open(dst, 'w', encoding='utf-8', newline='\n') as out:
        for src in srcs:
            with open(src, encoding='utf-8') as fh:
                for v in json.load(fh)['versions'].values():
                    out.write(json.dumps(v, ensure_ascii=False, separators=(',', ':')) + '\n')


def extract(archive, dst):
    dst.mkdir()
    with tarfile.open(archive) as tar:
        if os.name != 'nt':
            tar.extractall(dst, filter='tar')
            return
        # tarfile makes Windows symlinks before their targets exist and keeps '/' in them,
        # which gives links that cannot be followed. Make them last, in the native form.
        members = tar.getmembers()
        links = [tarfile.tar_filter(m, str(dst)) for m in members if m.issym()]
        tar.extractall(dst, [m for m in members if not m.issym()], filter='tar')
        for m in links:
            link = os.path.join(dst, *m.name.split('/'))
            target = m.linkname.replace('/', '\\')
            os.makedirs(os.path.dirname(link), exist_ok=True)
            os.symlink(target, link, target_is_directory=os.path.isdir(os.path.join(os.path.dirname(link), target)))


def fetch(args):
    for split in args.splits.split(','):
        root = args.root / split
        if (root / 'manifest.json').exists():
            print(f'{split}: already prepared')
            continue
        shutil.rmtree(root, ignore_errors=True)
        if split == 'blood':
            root.mkdir(parents=True)
            blood_suite.build(root)
            finish(split, root, dict(generated=blood_suite.VERSION))
            continue
        dl = root / 'dl'
        dl.mkdir(parents=True)
        jobs = [(name, url, subprocess.Popen(['curl', '-fsSL', '--retry', '3', '-o', dl / name, url]))
                for name, url in SOURCES[split].items()]
        for name, url, job in jobs:
            if job.wait():
                raise SystemExit(f'download failed: {url}')
        manifest = {name: dict(url=url, sha256=sha256_file(dl / name)) for name, url, _ in jobs}
        build(split, root, dl)
        shutil.rmtree(dl)
        finish(split, root, manifest)


def finish(split, root, manifest):
    manifest['files'] = {p.name: dict(bytes=p.stat().st_size, sha256=sha256_file(p))
                         for p in sorted(root.iterdir()) if p.is_file()}
    manifest['tree_files'] = sum(len(f) for _, _, f in os.walk(root / 'tree'))
    (root / 'manifest.json').write_text(json.dumps(manifest, indent=1) + '\n', newline='\n')
    print(f'{split}: ready, {manifest["tree_files"]} files in tree')


def build(split, root, dl):
    held = split == 'held'
    slice_lines(dl / 'contents.gz', root / 'contents.txt', 300_000_000 if held else 90_000_000, 100_000_000)
    slice_lines(dl / 'packages.gz', root / 'packages.txt', 0, 1 << 40)
    packages_table(root / 'packages.txt', root / 'packages.tsv')
    packages_records(root / 'packages.tsv', root / 'packages.ndjson', root / 'packages.json')
    access_log(root / 'access.tsv', 77003 if held else 4242, 500_000)
    if held:
        with tarfile.open(dl / 'flights.tar.gz') as tar:
            member = next(m for m in tar.getmembers() if Path(m.name).name in ('flights.csv.zip', 'flights.csv'))
            data = tar.extractfile(member).read()
        if member.name.endswith('.zip'):
            from zipfile import ZipFile
            with ZipFile(io.BytesIO(data)) as z:
                data = z.read('flights.csv')
        (root / 'table.csv').write_bytes(data)
        registry, crates = ['npm-vite.json'], ['crate-serde.ndjson', 'crate-windows-sys.ndjson']
        doc = 'npm-typescript.json'
    else:
        with tarfile.open(dl / 'vega.tgz') as tar:
            flights = json.load(tar.extractfile('package/data/flights-200k.json'))
        with open(root / 'table.csv', 'w', newline='') as fh:
            out = csv.writer(fh, lineterminator='\n')
            out.writerow(flights[0])
            out.writerows(f.values() for f in flights)
        registry, crates = ['npm-webpack.json', 'npm-react.json'], ['crate-tokio.ndjson', 'crate-clap.ndjson']
        doc = 'npm-react.json'
    split_registry([dl / r for r in registry], root / 'versions.ndjson')
    with open(root / 'crates.ndjson', 'wb') as out:
        for c in crates:
            out.write((dl / c).read_bytes())
    with open(dl / doc, encoding='utf-8') as fh, open(root / 'pretty.json', 'w', encoding='utf-8', newline='\n') as out:
        json.dump(json.load(fh), out, indent=2, ensure_ascii=False)
        out.write('\n')
    shutil.copy(dl / doc, root / 'compact.json')
    extract(dl / 'tree.tar.xz', root / 'tree')
    if not held:
        extract(dl / 'tree2.tar.gz', root / 'tree' / 'go')
    # A repository, so that every tool honours the ignore files that upstream ships.
    subprocess.run(['git', 'init', '-q', root / 'tree'], check=True)
    concat_sources(root / 'tree', root / 'source.txt', {'.cpp', '.h'} if held else {'.go', '.py', '.c'}, 60_000_000)


# -------------------------------------------------------------- workloads

def workloads(split, threads):
    """(tool, name, fire args, blood args, reference argv, sorted?) for one split."""
    if split == 'blood':
        return blood_suite.workloads(threads)
    j = str(threads)
    out = []
    held = None
    if split == 'held':
        from held_out import queries
        held = queries()

    def ask(key, dev):
        """What `dev` asks, or its held-out counterpart."""
        return held[key] if held else dev

    def add(tool, name, fire, ref, blood=None, unordered=False):
        out.append(dict(tool=tool, name=name, fire=fire, blood=blood or fire, ref=ref, sort=unordered))

    def awk(name, args, **kw):
        add('fawk', 'awk-' + name, args, ['awk', *args], **kw)

    csv_n, csv_key, csv_a, csv_b = ask('csv', ('$2', '$1', '$3', '$2'))
    awk('csv-sum', ['-F,', f'{{ s += {csv_n} }} END {{ printf "%.3f\\n", s }}', 'table.csv'])
    awk('csv-project', ['-F,', f'{{ print {csv_a}, {csv_b} }}', 'table.csv'])
    awk('csv-group', ['-F,', f'{{ n[{csv_key}]++; s[{csv_key}] += {csv_n} }} END {{ for (k in n) print k, n[k], s[k] / n[k] }}',
                      'table.csv'], unordered=True)
    awk('print-first', [ask('print-first', '{ print $1 }'), 'contents.txt'])
    awk('count-key', ask('count-key', ['{ c[$NF]++ } END { for (k in c) print c[k], k }', 'contents.txt']), unordered=True)
    awk('regex-filter', [ask('regex-filter', r'/lib\/.*\.so(\.[0-9]+)+/ { n++ } END { print n }'), 'contents.txt'])
    awk('literal-filter', [ask('literal-filter', '/firmware/ { print $2 }'), 'contents.txt'])
    awk('tsv-where', ['-F\t', ask('tsv-where', '$4 > 10000 && $3 != "universe/libs" { print $1, $4 }'), 'packages.tsv'])
    awk('gsub', ['-F\t', ask('gsub', '{ gsub(/[0-9]+/, "#", $3); print $3 }'), 'access.tsv'])
    awk('log-stats', ['-F\t', ask('log-stats', '$4 >= 400 { e[$4]++; if ($5 != "-") b += $5; if ($6 > m) m = $6 } '
                                                'END { for (k in e) print k, e[k]; print b, m }'), 'access.tsv'], unordered=True)
    awk('substr-length', [ask('substr-length', '{ n += length($0); if (substr($1, 1, 9) == "usr/share") k++ } END { print n, k }'),
                          'contents.txt'])
    awk('loop', [ask('loop', 'BEGIN { for (i = 0; i < 3000000; i++) { x = (x * 31 + i) % 1000003; '
                             'if (x % 3 == 0) y += x } print x, y }')])

    def jq(name, args):
        args = ask(name, args)
        add('fjq', 'jq-' + name, args, ['jq', *args])

    jq('field', ['-r', '.name', 'versions.ndjson'])
    jq('nested', ['-r', '.dist.tarball', 'versions.ndjson'])
    jq('select-project', ['-c', 'select(.dependencies != null) | {name, version, deps: (.dependencies | length)}', 'versions.ndjson'])
    jq('identity-compact', ['-c', '.', 'versions.ndjson'])
    jq('identity-pretty', ['.', 'crates.ndjson'])
    jq('sort-keys', ['-S', '-c', '.', 'crates.ndjson'])
    jq('yanked', ['-r', 'select(.yanked) | .vers', 'crates.ndjson'])
    jq('deps', ['-r', '.deps[] | select(.kind == "dev") | .name', 'crates.ndjson'])
    jq('doc-keys', ['-r', '.versions | keys[]', 'pretty.json'])
    jq('doc-iterate', ['-r', '.versions[] | .version + " " + .dist.shasum', 'compact.json'])
    jq('slurp-map', ['-s', '-c', 'map(.vers) | length', 'crates.ndjson'])

    if not held:  # these have no held-out counterpart yet
        jq('records-select', ['-c', 'select(.installed > 10000)', 'packages.ndjson'])
        jq('records-project', ['-c', 'select(.size > 1000000) | {package, version}', 'packages.ndjson'])
        jq('array-count', ['map(select(.installed > 10000)) | length', 'packages.json'])
        jq('array-group', ['-c', 'group_by(.section) | map({section: .[0].section, n: length})', 'packages.json'])

    def grep(name, fire, rg, unordered=False):
        rg = ['--no-config', '-j', j, *rg]
        add('fgrep', 'grep-' + name, ['-j', j, *fire], ['rg', *rg], blood=rg, unordered=unordered)

    lit, rare = ask('literals', ('return nil', 'runtime.gopark'))
    grep('common-count', ['-c', '-F', lit, 'source.txt'], ['-c', '-F', lit, 'source.txt'])
    grep('common-lines', ['-n', '-F', lit, 'source.txt'], ['-n', '-F', lit, 'source.txt'])
    grep('rare', ['-n', '-F', rare, 'source.txt'], ['-n', '-F', rare, 'source.txt'])
    word = ask('ignore-case', 'license')
    grep('ignore-case', ['-c', '-i', word, 'packages.txt'], ['-c', '-i', word, 'packages.txt'])
    word = ask('word', 'data')
    grep('word', ['-c', '-w', word, 'packages.txt'], ['-c', '-w', word, 'packages.txt'])
    alt = ask('alternation', 'django|numpy|scipy')
    grep('alternation', ['-c', '-E', alt, 'packages.txt'], ['-c', alt, 'packages.txt'])
    rx = ask('regex', r'func \([a-z]+ \*?[A-Z][A-Za-z]*\) [A-Z]')
    grep('regex', ['-c', '-E', rx, 'source.txt'], ['-c', rx, 'source.txt'])
    rx = ask('regex-noliteral', r'[a-z]+_[0-9]+\.[a-z]+[[:space:]]')
    grep('regex-noliteral', ['-c', '-E', rx, 'contents.txt'], ['-c', rx, 'contents.txt'])
    drop = ask('invert', '/')
    grep('invert', ['-c', '-v', '-F', drop, 'packages.txt'], ['-c', '-v', '-F', drop, 'packages.txt'])
    rx = ask('only-matching', r'[A-Za-z0-9._-]+@[A-Za-z0-9.-]+')
    grep('only-matching', ['-o', '-E', rx, 'packages.txt'], ['-o', rx, 'packages.txt'])
    # -I / rg's default: neither prints a "binary file matches" notice. -uu makes rg search what grep -r does.
    grep('tree-list', ['-r', '-l', '-I', '-F', lit, 'tree'], ['-uu', '-l', '-F', lit, 'tree'], unordered=True)
    grep('tree-lines', ['-r', '-I', '-F', rare, 'tree'], ['-uu', '--no-heading', '-F', rare, 'tree'], unordered=True)

    def fd(name, args):
        args = ['-j', j, *args]
        add('ffd', 'fd-' + name, args, ['fd', *args], unordered=True)

    fd('default', ['.', 'tree'])
    fd('unrestricted', ask('unrestricted', ['-u', '.', 'tree']))
    fd('extension', ['-H', '-I', '-e', ask('extension', 'go'), '.', 'tree'])
    fd('symlinks', ask('symlinks', ['-H', '-I', '-t', 'l', '.', 'tree']))
    fd('regex', [ask('fd-regex', r'_test\.(go|py)$'), 'tree'])
    fd('glob', ['-g', ask('glob', 'z*_linux_*.go'), 'tree'])
    fd('type-depth', ask('type-depth', ['-t', 'd', '-d', '4', '.', 'tree']))

    def du(name, args):
        add('fdu', 'du-' + name, ['-j', j, *args], ['du', *args], unordered=True)

    du('summary', ['-s', '-k', 'tree'])
    du('directories', ['-k', 'tree'])
    du('depth', ask('du-depth', ['-k', '-d', '2', 'tree']))
    return out


# ------------------------------------------------------------------- timing

def launch(argv, cwd, env, out):
    """Wall ms, CPU ms, peak RSS KiB for one cold process writing to a regular file."""
    with open(out, 'wb') as fh, open(os.devnull, 'rb') as null, tempfile.TemporaryFile() as err:
        start = perf_counter_ns()
        proc = subprocess.Popen(argv, cwd=cwd, env=env, stdin=null, stdout=fh, stderr=err)
        guard = Timer(LIMIT, proc.kill)
        guard.start()
        _, status, use = os.wait4(proc.pid, 0)
        wall = (perf_counter_ns() - start) / 1e6
        guard.cancel()
        proc.returncode = code = os.waitstatus_to_exitcode(status)
        err.seek(0)
        message = err.read(300)
    rss = use.ru_maxrss // (1024 if sys.platform == 'darwin' else 1)
    return code, message, wall, (use.ru_utime + use.ru_stime) * 1e3, rss


def digest(path, unordered):
    data = path.read_bytes()
    if unordered:
        data = b'\n'.join(sorted(data.split(b'\n')))
    return hashlib.sha256(data).hexdigest(), len(data)


def run(args):
    cwd = args.root / args.split
    manifest = json.loads((cwd / 'manifest.json').read_text())
    env = {**os.environ, 'LC_ALL': args.locale, 'NO_COLOR': '1'}
    for k in ('GREP_OPTIONS', 'JQ_COLORS', 'POSIXLY_CORRECT', 'BLOCKSIZE', 'BLOCK_SIZE', 'DU_BLOCK_SIZE'):
        env.pop(k, None)
    scratch = Path('/dev/shm') if Path('/dev/shm').is_dir() else None
    cases = [w for w in workloads(args.split, args.threads)
             if (not args.tools or w['tool'] in args.tools.split(',')) and (not args.only or args.only in w['name'])]
    rows = []
    with tempfile.TemporaryDirectory(dir=scratch) as tmp:
        out = Path(tmp) / 'out'
        for w in cases:
            argv = {}
            if args.fire_dir:
                argv['fire'] = [str(args.fire_dir.resolve() / w['tool']), *w['fire']]
            if args.old_dir:
                argv['old'] = [str(args.old_dir.resolve() / w['tool']), *w['fire']]
            if args.blood_dir:
                argv['blood'] = [str(args.blood_dir.resolve() / BLOOD[w['tool']]), *w['blood']]
            override = getattr(args, w['ref'][0])
            argv['ref'] = [override or w['ref'][0], *w['ref'][1:]]
            if argv['ref'][0] == 'du' and sys.platform == 'darwin' and any(a in ('-b', '-sb') for a in argv['ref'][1:]):
                argv['ref'][0] = 'gdu'  # the du of the system has no -b
            row = dict(tool=w['tool'], name=w['name'], argv=argv, unordered=w['sort'], status={})
            # Parity first. Each process also gets its warmup here.
            for role in sorted(argv, key=lambda r: r != 'ref'):
                code, err, *_ = launch(argv[role], cwd, env, out)
                sha, size = digest(out, w['sort'])
                row['status'][role] = dict(exit=code, sha256=sha, bytes=size, stderr=err.decode('utf-8', 'replace'))
            want = row['status']['ref']
            bad = {r for r, s in row['status'].items() if (s['exit'], s['sha256']) != (want['exit'], want['sha256'])}
            timed = [r for r in argv if r not in bad and (r != 'ref' or args.ref_timing)]
            samples = {r: [] for r in timed}
            spent = perf_counter_ns()
            for n in range(args.rounds):
                order = timed[n % len(timed):] + timed[:n % len(timed)] if timed else []
                for role in order:
                    _, _, wall, cpu, rss = launch(argv[role], cwd, env, out)
                    samples[role].append((wall, cpu, rss))
                if n >= 2 and perf_counter_ns() - spent > args.budget * 1e9:
                    break
            for role, got in samples.items():
                row[role] = dict(wall_ms=round(median(s[0] for s in got), 3), min_ms=round(min(s[0] for s in got), 3),
                                 cpu_ms=round(median(s[1] for s in got), 3), rss_kib=max(s[2] for s in got),
                                 samples_ms=[round(s[0], 3) for s in got])
            rows.append(row)
            show(row, bad)
    report = dict(utc=datetime.now(timezone.utc).isoformat(), split=args.split, threads=args.threads,
                  system=platform.platform(), machine=platform.machine(), cpus=os.cpu_count(), corpus=manifest,
                  binaries={str(d / t): sha256_file(d / t) for d, names in
                            ((args.fire_dir, BLOOD), (args.old_dir, BLOOD), (args.blood_dir, BLOOD.values())) if d
                            for t in names}, rows=rows)
    if args.out:
        args.out.write_text(json.dumps(report, indent=1) + '\n')
    summary(rows)


def show(row, bad):
    cells = [f"{row['name']:22}"]
    for role in ('fire', 'old', 'blood', 'ref'):
        if role in row:
            cells.append(f"{role} {row[role]['wall_ms']:9.2f}")
    if 'fire' in row and 'blood' in row:
        cells.append(f"blood/fire {row['blood']['wall_ms'] / row['fire']['wall_ms']:5.2f}x")
    if 'fire' in row and 'old' in row:
        cells.append(f"old/fire {row['old']['wall_ms'] / row['fire']['wall_ms']:5.2f}x")
    for role in sorted(bad):
        s = row['status'][role]
        cells.append(f"{role.upper()} DIFFERS exit={s['exit']} bytes={s['bytes']} {s['stderr'][:70].strip()!r}")
    print('  '.join(cells), flush=True)


def summary(rows):
    both = [r for r in rows if 'fire' in r and 'blood' in r]
    wins = sum(r['fire']['wall_ms'] < r['blood']['wall_ms'] for r in both)
    wrong = sum(r['status'].get('fire', r['status']['ref'])['sha256'] != r['status']['ref']['sha256'] for r in rows)
    print(f'\nfire is faster on {wins}/{len(both)} comparable workloads; fire output differs from the host on {wrong}/{len(rows)}')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(required=True)
    f = sub.add_parser('fetch')
    f.add_argument('--root', type=Path, required=True)
    f.add_argument('--splits', default='dev,held')
    f.set_defaults(go=fetch)
    r = sub.add_parser('run')
    r.add_argument('--root', type=Path, required=True)
    r.add_argument('--split', choices=('dev', 'held', 'blood'), default='dev')
    r.add_argument('--fire-dir', type=Path)
    r.add_argument('--old-dir', type=Path, help='a previous Fire build, timed in the same rotation')
    r.add_argument('--blood-dir', type=Path)
    r.add_argument('--threads', type=int, default=1)
    r.add_argument('--rounds', type=int, default=7)
    r.add_argument('--budget', type=float, default=6, help='seconds per workload; at least 3 rounds always run')
    r.add_argument('--tools', help='comma list of fgrep,ffd,fdu,fjq,fawk')
    r.add_argument('--only', help='substring of the workload name')
    r.add_argument('--locale', default='C', help='LC_ALL of every tool; with C.UTF-8 awk and grep work on characters')
    r.add_argument('--no-ref-timing', dest='ref_timing', action='store_false')
    for t in ('awk', 'jq', 'rg', 'fd', 'du'):
        r.add_argument('--' + t, help=f'path of the reference {t}')
    r.add_argument('--out', type=Path)
    r.set_defaults(go=run)
    args = parser.parse_args()
    args.root = args.root.resolve()
    args.go(args)


if __name__ == '__main__':
    main()
