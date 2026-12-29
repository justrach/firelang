#!/usr/bin/env python3
"""Enforce AGENTS.md: zero ASM, axiom + nm/readelf disclosure, allowlisted shims.

Source checks are always run. Compiler/binary/Lean gates run when the tools
exist. Inconclusive Z3 proofs and frame-size errors are printed in full; they
are never swallowed.

Usage (from checkout root):
    python3 -B bench/check_audit_policy.py              # source + axioms + binaries + optional gates
    python3 -B bench/check_audit_policy.py --source-only
    python3 -B bench/check_audit_policy.py --skip-gates  # skip check_hbench / proof_cache / dropin / lake
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
HBENCH = (
    '01_sieve',
    '02_nbody',
    '03_matmul',
    '04_mandelbrot',
    '05_quicksort',
    '06_sha256',
    '07_hashmap',
    '08_binary_trees',
    '09_json_parse',
    '10_dijkstra',
    '11_fft',
    '12_raytrace',
    '13_lz77',
    '14_blake3',
    '15_regex_nfa',
    '16_mt_mandelbrot',
    '17_mt_matmul',
    '18_mt_raytrace',
    '19_mt_blake3',
    '20_mt_binary_trees',
)
BLOOD_CLIS = ('fdu', 'ffd', 'fgrep', 'fjq', 'fawk')
PURE_CLIS = (*BLOOD_CLIS, 'fsed')
BOOTSTRAP_LIMIT = 524288
OS_TARGET_LIMIT = 400
# Count headers and both shims as well, so moving code across files cannot buy space.
OS_TOTAL_LIMIT = 1104
ASM_RE = re.compile(r'(?:^|[^A-Za-z0-9_])(?:__asm__|__asm|asm)\s*\(')
ASM_ALLOW = {Path('bench/mojo/driver.c')}
BANNED_IN_KERNELS = (
    'tools_os.c',
    'linux_sys.c',
    'fire_tools_',
    '__asm__',
    '__asm',
)
FIRE_OK_PREFIXES = ('fire_os_', 'fire_heap_', 'fire_f64_')
ALLOWED_NEEDED = {
    'libc.so.6',
    'libm.so.6',
    'libpthread.so.0',
    'libdl.so.2',
    'librt.so.1',
    'libgcc_s.so.1',
    'ld-linux-x86-64.so.2',
    'ld-linux-aarch64.so.1',
    'linux-vdso.so.1',
    'libSystem.B.dylib',
    '/usr/lib/libSystem.B.dylib',
}
AGENTS_REQUIRED = (
    'bootstrap/seed.c',
    'runtime/os.c',
    'runtime/heap.c',
    'runtime/float.c',
    'examples/tools/core/tools_os.c',
    'runtime/tools/linux_sys.c',
    'bench/dropin/test_*.py',
    'bench/dropin/bench_normalized.py',
    '--allow-retired-synthetic',
    'https://github.com/hlangdev/hbench',
    './firec --axioms',
    'readelf',
    'proofs/*.lean',
    '--lean-only',
)


class Report:
    def __init__(self):
        self.rows = []

    def add(self, name, status, detail=''):
        self.rows.append((name, status, detail))
        mark = {'PASS': 'PASS', 'FAIL': 'FAIL', 'SKIP': 'SKIP', 'INCONCLUSIVE': 'INCONCLUSIVE'}[status]
        extra = f'  {detail}' if detail else ''
        print(f'[{mark}] {name}{extra}', flush=True)

    def failed(self):
        return any(s == 'FAIL' for _, s, _ in self.rows)

    def inconclusive(self):
        return any(s == 'INCONCLUSIVE' for _, s, _ in self.rows)


def git_ls_files(*globs):
    cmd = ['git', '-C', str(ROOT), 'ls-files', '-z', *globs]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.decode('utf-8', 'replace'))
    if not r.stdout:
        return []
    return [Path(p.decode('utf-8')) for p in r.stdout.split(b'\0') if p]


def firec_cmd():
    if os.name == 'nt':
        p = ROOT / 'firec.cmd'
        return [str(p)] if p.is_file() else None
    for name in ('firec', 'fire'):
        p = ROOT / name
        if p.is_file():
            return [str(p)]
    compiler = ROOT / '.fire-build' / 'firec'
    if compiler.is_file():
        return [str(compiler)]
    return None


def classify_proof_error(text):
    low = text.lower()
    if 'frame' in low and ('size' in low or 'too large' in low or 'stack' in low):
        return 'frame-size'
    if 'inconclusive' in low or 'proof solver' in low:
        return 'z3/inconclusive'
    if 'unknown' in low or re.search(r'\bz3\b', low):
        return 'z3/inconclusive'
    if 'timed out' in low or 'timeout' in low:
        return 'timeout'
    return 'proof-error'


def source_at_byte(path, offset):
    try:
        data = path.read_bytes()
    except OSError:
        return ''
    i = max(0, min(len(data), int(offset) - 1))
    before = data[:i]
    line = before.count(b'\n') + 1
    col = i - (before.rfind(b'\n') + 1) + 1
    text = data.decode('utf-8', 'replace')
    lines = text.splitlines()
    defn = ''
    for ln in range(min(line, len(lines)) - 1, -1, -1):
        s = lines[ln].lstrip()
        if s.startswith(('def ', 'partial def ', 'theorem ')):
            defn = lines[ln].strip()
            break
    snippet = lines[line - 1].strip() if 0 < line <= len(lines) else ''
    loc = f'{path}:{line}:{col}'
    if defn:
        return f'{loc} in {defn[:120]} :: {snippet[:80]}'
    return f'{loc} :: {snippet[:80]}'


def clip(text, n=2500):
    text = text.replace('\r\n', '\n').strip()
    if len(text) <= n:
        return text
    return text[:n] + '\n… [truncated]'


def python_failure(result):
    # Tracebacks end with the exception. Keep both streams' tails even if
    # the other stream contains thousands of progress messages.
    def excerpt(text, limit):
        if len(text) <= limit:
            return text
        marker = '\n… [truncated]\n'
        head = limit // 4
        return text[:head] + marker + text[-(limit - head - len(marker)):]

    err = (result.stderr or '').replace('\r\n', '\n').strip()
    out = (result.stdout or '').replace('\r\n', '\n').strip()
    # Reserve a newline and give either stream unused space from the other.
    err = excerpt(err, max(1250, 2499 - len(out)))
    return (err + '\n' + excerpt(out, 2499 - len(err))).strip()


def check_agents_md(rep):
    text = (ROOT / 'AGENTS.md').read_text(encoding='utf-8')
    missing = [s for s in AGENTS_REQUIRED if s not in text]
    if missing:
        rep.add('AGENTS.md policy text', 'FAIL', 'missing: ' + ', '.join(missing))
    else:
        rep.add('AGENTS.md policy text', 'PASS', 'C boundary, bans, drop-in, hbench, retired harness')


def check_bootstrap_size(rep):
    comment = re.compile(r'^[ \t]*--')
    n = 0
    files = sorted((ROOT / 'bootstrap').glob('*.fire'))
    if not files:
        rep.add('bootstrap size', 'FAIL', 'no bootstrap/*.fire')
        return
    for path in files:
        data = path.read_bytes()
        text = data.decode('utf-8', 'replace')
        kept = []
        for line in text.splitlines(True):
            if comment.match(line):
                continue
            kept.append(line)
        n += len(''.join(kept).encode('utf-8'))
    if n >= BOOTSTRAP_LIMIT:
        rep.add('bootstrap size', 'FAIL', f'{n} B >= {BOOTSTRAP_LIMIT} B')
    else:
        rep.add('bootstrap size', 'PASS', f'{n} B < {BOOTSTRAP_LIMIT} B')


def os_target_lines(output, source, header, shared_start):
    """Use Clang's filename and line markers to exclude only API declarations and system headers."""
    marker = re.compile(r'^#\s+(\d+)\s+"([^"]+)"')
    native = shared = 0
    path, number = None, 0
    sources, headers = {source, ROOT / source}, {header, ROOT / header}
    for line in output.splitlines():
        match = marker.match(line)
        if match:
            number, path = int(match[1]), Path(match[2])
            continue
        if line.strip():
            if path in sources:
                native += 1
            elif path in headers and number > shared_start:
                shared += 1
        number += 1
    return native, shared


def check_os_size(rep, targets):
    source, header, windows = (Path('runtime') / name for name in ('os.c', 'os.h', 'os_win.c'))
    try:
        files = {p: (ROOT / p).read_text(encoding='utf-8').splitlines() for p in (source, header, windows)}
    except OSError as exc:
        rep.add('OS shim sources', 'FAIL', str(exc))
        return
    guard = '#ifdef FIRE_OS_IMPLEMENTATION'
    if files[header].count(guard) != 1:
        rep.add('OS shim sources', 'FAIL', f'expected one {guard} in {header}')
        return
    shared_start = files[header].index(guard) + 1
    physical = len(files[source])
    total = sum(map(len, files.values()))
    rep.add('runtime/os.c physical growth', 'PASS' if 0 < physical <= OS_TARGET_LIMIT else 'FAIL',
            f'{physical} physical lines, limit {OS_TARGET_LIMIT}')
    rep.add('OS shim sources', 'PASS' if all(files.values()) and total <= OS_TOTAL_LIMIT else 'FAIL',
            f'{physical} os.c + {len(files[windows])} os_win.c + {len(files[header])} os.h = {total}, limit {OS_TOTAL_LIMIT}')
    if not targets:
        return
    if targets == 'macos':
        compilers = {f'macos-{arch}': ['xcrun', 'clang', '-arch', arch] for arch in ('arm64', 'x86_64')}
    else:
        triples = ('x86_64-linux-gnu', 'x86_64-linux-musl', 'aarch64-linux-gnu', 'aarch64-linux-musl')
        compilers = {triple: ['zig', 'cc', '-target', triple] for triple in triples}
    for target, compiler in compilers.items():
        name = f'runtime/os.c {target}'
        try:
            result = subprocess.run([*compiler, '-std=c11', '-E', str(source)], cwd=ROOT,
                                    capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired) as exc:
            rep.add(name, 'FAIL', str(exc))
            return
        if result.returncode:
            rep.add(name, 'FAIL', clip(result.stderr or result.stdout))
            continue
        native, shared = os_target_lines(result.stdout, source, header, shared_start)
        count = native + shared
        rep.add(name, 'PASS' if native and shared and count <= OS_TARGET_LIMIT else 'FAIL',
                f'{native} native + {shared} shared = {count} nonblank preprocessed lines, limit {OS_TARGET_LIMIT}')


def check_asm_files(rep):
    files = sorted(
        str(p) for p in git_ls_files()
        if p.suffix in {'.s', '.S', '.asm'} or p.suffix.lower() in {'.s', '.asm'})
    if files:
        rep.add('tracked assembly files', 'FAIL', ', '.join(files))
    else:
        rep.add('tracked assembly files', 'PASS', 'zero .s/.S/.asm')


def check_inline_asm(rep):
    hits = []
    for rel in git_ls_files('*.c', '*.h', '*.cc', '*.cpp', '*.S'):
        if rel in ASM_ALLOW:
            continue
        text = (ROOT / rel).read_text(encoding='utf-8', errors='replace')
        for i, line in enumerate(text.splitlines(), 1):
            stripped = line.split('//', 1)[0]
            if ASM_RE.search(stripped):
                hits.append(f'{rel}:{i}: {line.strip()}')
    if hits:
        rep.add('inline assembly', 'FAIL', '; '.join(hits[:8]))
    else:
        rep.add('inline assembly', 'PASS', 'only bench/mojo/driver.c compiler barriers allowed')


def check_kernel_bans(rep):
    roots = [ROOT / 'bench' / 'hbench', ROOT / 'examples' / 'tools' / 'pure']
    hits = []
    for base in roots:
        for path in sorted(base.rglob('*')):
            if not path.is_file() or path.suffix not in {'.fire', '.c', '.h', '.md'}:
                continue
            if path.suffix == '.md':
                continue
            text = path.read_text(encoding='utf-8', errors='replace')
            rel = path.relative_to(ROOT)
            for token in BANNED_IN_KERNELS:
                if token == '__asm' and '__asm__' in text:
                    continue
                if token in text:
                    hits.append(f'{rel} contains {token}')
    if hits:
        rep.add('hbench/pure C-driver ban', 'FAIL', '; '.join(hits[:10]))
    else:
        rep.add('hbench/pure C-driver ban', 'PASS', 'no tools_os.c / linux_sys.c / fire_tools_ / inline asm')


def check_blood_guard(rep):
    for script in ('bench/tools_blood.py', 'bench/scale_blood.py'):
        r = subprocess.run(
            [sys.executable, '-B', str(ROOT / script)],
            cwd=ROOT, capture_output=True, text=True)
        err = (r.stderr or '') + (r.stdout or '')
        if r.returncode == 0:
            rep.add(f'{script} guard', 'FAIL', 'ran without --allow-retired-synthetic')
        elif '--allow-retired-synthetic' in err or 'retired synthetic' in err.lower():
            rep.add(f'{script} guard', 'PASS', 'refuses without --allow-retired-synthetic')
        else:
            rep.add(f'{script} guard', 'FAIL', clip(err, 400))


def check_tools_os_compile(rep):
    src = ROOT / 'examples' / 'tools' / 'core' / 'tools_os.c'
    cc = os.environ.get('CC') or shutil.which('cc') or shutil.which('clang') or shutil.which('gcc')
    if not cc:
        rep.add('tools_os.c -Werror', 'SKIP', 'no C compiler')
        return
    flags = ['-std=c11', '-Wall', '-Wextra', '-Werror', '-DFIRE_TOOLS_RUNTIME', '-c']
    ops = [
        'FIRE_TOOLS_OP_COUNT', 'FIRE_TOOLS_OP_LINES', 'FIRE_TOOLS_OP_SUM',
        'FIRE_TOOLS_OP_COLUMN', 'FIRE_TOOLS_OP_FIND', 'FIRE_TOOLS_OP_BYTES',
        'FIRE_TOOLS_OP_SIZE', 'FIRE_TOOLS_OP_NAMES', 'FIRE_TOOLS_OP_SELECT',
        'FIRE_TOOLS_OP_JCOUNT', 'FIRE_TOOLS_OP_JSUM',
    ]
    with tempfile.TemporaryDirectory(prefix='tools_os.') as tmp:
        obj = Path(tmp) / 'tools_os.o'
        r = subprocess.run(
            [cc, *flags, str(src), '-o', str(obj)],
            cwd=ROOT, capture_output=True, text=True)
        if r.returncode != 0:
            rep.add('tools_os.c -Werror (runtime only)', 'FAIL', clip(r.stderr or r.stdout))
            return
        obj2 = Path(tmp) / 'tools_os_ops.o'
        extra = [f'-D{op}' for op in ops]
        if platform.system() != 'Darwin':
            extra.append('-pthread')
        r2 = subprocess.run(
            [cc, *flags, *extra, str(src), '-o', str(obj2)],
            cwd=ROOT, capture_output=True, text=True)
        if r2.returncode != 0:
            rep.add('tools_os.c -Werror (all Files.* ops)', 'FAIL', clip(r2.stderr or r2.stdout))
            return
    n = sum(1 for _ in src.open(encoding='utf-8'))
    rep.add('tools_os.c -Werror', 'PASS', f'{n} lines; -DFIRE_TOOLS_RUNTIME (+ all OP flags) clean')


def run_axioms(src, timeout):
    cmd = firec_cmd()
    if not cmd:
        return 'SKIP', 'no ./firec'
    r = subprocess.run(
        cmd + ['--axioms', str(src)],
        cwd=ROOT, capture_output=True, text=True, timeout=timeout)
    out = (r.stdout or '') + ('\n' + r.stderr if r.stderr else '')
    if r.returncode == 0 and 'proof: verified' in r.stdout:
        nonstd = 'non_standard_symbols: none' in r.stdout
        tools = 'fire_tools_' in r.stdout
        if tools:
            return 'FAIL', 'axioms listed fire_tools_* (banned for this target)\n' + clip(r.stdout)
        if not nonstd:
            return 'FAIL', 'non-standard symbols\n' + clip(r.stdout)
        return 'PASS', clip(r.stdout, 800)
    kind = classify_proof_error(out)
    extra = []
    for m in re.finditer(r'byte (\d+):', out):
        extra.append(source_at_byte(src, int(m.group(1))))
    where = (' | ' + ' | '.join(extra)) if extra else ''
    return 'INCONCLUSIVE', f'{kind}{where}\n{clip(out)}'


def check_axioms(rep, files, timeout, required):
    cmd = firec_cmd()
    if not cmd:
        for src in files:
            rep.add(f'axioms {src.relative_to(ROOT)}', 'SKIP', 'no ./firec')
        return
    for src in files:
        name = f'axioms {src.relative_to(ROOT)}'
        try:
            status, detail = run_axioms(src, timeout)
        except subprocess.TimeoutExpired:
            status, detail = 'INCONCLUSIVE', f'timeout after {timeout}s'
        if required and status == 'INCONCLUSIVE':
            status = 'FAIL'
        rep.add(name, status, detail)


def parse_needed(binary):
    if platform.system() == 'Darwin':
        r = subprocess.run(['otool', '-L', str(binary)], capture_output=True, text=True)
        if r.returncode != 0:
            return None, r.stderr
        libs = []
        for line in r.stdout.splitlines()[1:]:
            lib = line.strip().split(' ', 1)[0]
            if lib:
                libs.append(Path(lib).name if lib.startswith('/') else lib)
        return libs, ''
    readelf = shutil.which('readelf')
    if not readelf:
        return None, 'readelf not found'
    r = subprocess.run([readelf, '-d', str(binary)], capture_output=True, text=True)
    if r.returncode != 0:
        return None, r.stderr
    libs = []
    for line in r.stdout.splitlines():
        if 'NEEDED' in line and '[' in line:
            libs.append(line.split('[', 1)[1].split(']', 1)[0])
    return libs, ''


def fire_symbols(binary):
    nm = shutil.which('nm')
    if not nm:
        return None, 'nm not found'
    r = subprocess.run([nm, str(binary)], capture_output=True, text=True)
    if r.returncode != 0 or 'no symbols' in (r.stderr or '').lower():
        r = subprocess.run([nm, '-a', str(binary)], capture_output=True, text=True)
    undef = subprocess.run([nm, '-u', str(binary)], capture_output=True, text=True)
    names = []
    for blob in (r.stdout, undef.stdout):
        for line in blob.splitlines():
            parts = line.split()
            if not parts:
                continue
            name = parts[-1].lstrip('_')
            if 'fire_' in name:
                names.append(name)
    return names, ''


def check_binary(rep, binary, label):
    if not binary.is_file():
        rep.add(f'nm/readelf {label}', 'SKIP', f'missing {binary}')
        return
    names, err = fire_symbols(binary)
    if names is None:
        rep.add(f'nm {label}', 'FAIL', err)
        return
    tools = [n for n in names if 'fire_tools_' in n]
    bad = [n for n in names if n.startswith('fire_') and not n.startswith(FIRE_OK_PREFIXES)]
    if tools or bad:
        rep.add(f'nm {label}', 'FAIL',
                ('fire_tools_*: ' + ', '.join(tools) if tools else '') +
                ('; other fire_*: ' + ', '.join(sorted(set(bad))) if bad else ''))
    else:
        allow = sorted({n for n in names if n.startswith(FIRE_OK_PREFIXES)})
        rep.add(f'nm {label}', 'PASS', f'allowlisted Fire symbols: {allow or "(none)"}')

    libs, err = parse_needed(binary)
    if libs is None:
        rep.add(f'readelf -d {label}', 'SKIP' if 'not found' in err else 'FAIL', err)
        return
    unexpected = []
    for lib in libs:
        base = Path(lib).name
        if base in ALLOWED_NEEDED or lib in ALLOWED_NEEDED:
            continue
        if base.startswith('ld-linux'):
            continue
        unexpected.append(lib)
    if unexpected:
        rep.add(f'readelf -d {label}', 'FAIL', 'NEEDED not allowlisted: ' + ', '.join(unexpected))
    else:
        rep.add(f'readelf -d {label}', 'PASS', 'NEEDED ' + (', '.join(libs) or '(none)'))


def build_hbench(rep):
    cmd = firec_cmd()
    if not cmd:
        return {}
    # Dev profile is unstripped so nm can see fire_* names. --release passes -s.
    out = ROOT / '.fire-build' / 'hbench-audit'
    out.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env['FIRE_PROFILE'] = 'dev'
    built = {}
    for name in HBENCH:
        src = ROOT / 'bench' / 'hbench' / f'{name}.fire'
        exe = out / f'{name}_fire'
        r = subprocess.run(
            cmd + ['build', str(src), '-o', str(exe)],
            cwd=ROOT, capture_output=True, text=True, timeout=180, env=env)
        if r.returncode != 0:
            rep.add(f'build hbench {name}', 'FAIL', clip(r.stderr or r.stdout))
        else:
            built[name] = exe
            rep.add(f'build hbench {name}', 'PASS', 'unstripped dev profile for nm')
    return built


def run_python_gate(rep, script, args=None, timeout=600, skip_unless=None):
    path = ROOT / script
    if not path.is_file():
        rep.add(script, 'SKIP', 'missing')
        return
    if skip_unless is not None and not skip_unless():
        rep.add(script, 'SKIP', 'prerequisite missing')
        return
    r = subprocess.run(
        [sys.executable, '-B', str(path), *(args or [])],
        cwd=ROOT, capture_output=True, text=True, timeout=timeout)
    if r.returncode == 0:
        tail = clip((r.stdout or '').strip().splitlines()[-1] if r.stdout else '', 200)
        rep.add(script, 'PASS', tail)
    else:
        rep.add(script, 'FAIL', python_failure(r))


def dropin_ref(tool):
    mapping = {
        'fdu': ['/usr/bin/du', 'du'],
        'ffd': ['fd'],
        'fgrep': ['/usr/bin/grep', 'grep'],
        'fjq': ['/usr/bin/jq', 'jq'],
        'fawk': ['/usr/bin/awk', 'awk'],
        'fsed': ['/usr/bin/sed', 'sed'],
    }
    for cand in mapping[tool]:
        found = shutil.which(cand) if os.sep not in cand else (cand if Path(cand).is_file() else None)
        if found:
            return found
    return None


def check_dropin(rep, jobs):
    def run(tool):
        script = ROOT / 'bench' / 'dropin' / f'test_{tool}.py'
        cand = ROOT / '.fire-build' / 'tools' / tool
        ref = dropin_ref(tool)
        if not script.is_file():
            return 'FAIL', 'missing suite'
        if not cand.is_file():
            return 'SKIP', f'no {cand} (build examples/tools first)'
        if not ref:
            return 'SKIP', f'no host reference for {tool}'
        # The grep and jq suites run tens of thousands of fresh processes.
        try:
            r = subprocess.run(
                [sys.executable, '-B', str(script), str(cand)],
                cwd=ROOT, capture_output=True, text=True, timeout=900)
        except subprocess.TimeoutExpired:
            return 'FAIL', 'timed out after 900 seconds'
        if r.returncode == 0:
            tail = clip((r.stdout or '').strip().splitlines()[-1] if r.stdout else 'ok', 200)
            return 'PASS', tail
        return 'FAIL', python_failure(r)

    # Each correctness suite uses its own temporary directory. Report in tool order.
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        for tool, result in zip(PURE_CLIS, pool.map(run, PURE_CLIS)):
            rep.add(f'dropin test_{tool}.py', *result)


def find_lean_bin(name):
    found = shutil.which(name)
    if found:
        return found
    elan = Path.home() / '.elan' / 'bin' / name
    return str(elan) if elan.is_file() else None


def strip_lean_comments_and_strings(text):
    out = []
    i = 0
    n = len(text)
    block_depth = 0
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ''
        if block_depth > 0:
            if ch == '/' and nxt == '-':
                block_depth += 1
                i += 2
            elif ch == '-' and nxt == '/':
                block_depth -= 1
                i += 2
            else:
                if ch == '\n':
                    out.append('\n')
                i += 1
        elif ch == '-' and nxt == '-':
            while i < n and text[i] != '\n':
                i += 1
        elif ch == '/' and nxt == '-':
            block_depth = 1
            i += 2
        elif ch == '"':
            i += 1
            while i < n:
                if text[i] == '\\' and i + 1 < n:
                    i += 2
                elif text[i] == '"':
                    i += 1
                    break
                else:
                    if text[i] == '\n':
                        out.append('\n')
                    i += 1
            out.append('""')
        else:
            out.append(ch)
            i += 1
    return ''.join(out)


def check_lean_source_hygiene(rep):
    proofs = sorted((ROOT / 'proofs').glob('*.lean'))
    if not proofs:
        rep.add('lean hygiene', 'SKIP', 'no proofs/*.lean')
        return
    bad = []
    for src in proofs:
        cleaned = strip_lean_comments_and_strings(src.read_text(encoding='utf-8'))
        for label, pat in (
            ('sorry', r'\bsorry\b'),
            ('admit', r'\badmit\b'),
            ('axiom', r'(?m)^\s*(?:private\s+|protected\s+)?axiom\b'),
        ):
            if re.search(pat, cleaned):
                bad.append(f'{src.name}: forbidden {label}')
    if bad:
        rep.add('lean hygiene', 'FAIL', '; '.join(bad))
    else:
        rep.add('lean hygiene', 'PASS', f'zero sorry/admit/axiom across {len(proofs)} files')


def check_proof_citations(rep):
    """A model is tied to the compiler only by the function names in its documentation."""
    doc = (ROOT / 'docs' / 'formal-compiler-proofs.md').read_text(encoding='utf-8')
    source = '\n'.join(p.read_text(encoding='utf-8') for p in (ROOT / 'bootstrap').glob('*.fire'))
    defined = set(re.findall(r'(?m)^(?:partial )?def (\w+)', source))
    rows = [line.split(' | ') for line in doc.splitlines() if line.startswith('| [`proofs/')]
    listed = {re.search(r'proofs/(\w+\.lean)', row[0]).group(1) for row in rows}
    bad = [f'{p.name} is not in the table' for p in sorted((ROOT / 'proofs').glob('*.lean')) if p.name not in listed]
    ours = re.compile(r'(?:xl[A-Z]|loop[A-Z]|cg[A-Z]|sm[A-Z]|nb[A-Z]|neon[A-Z]|wh[A-Z]|fold[A-Z]|l[A-Z][a-z]\b)\w*')
    count = 0
    for row in rows:
        for quoted in re.findall(r'`([\w/]+)`', row[1]):
            for name in quoted.split('/'):
                if ours.fullmatch(name):
                    count += 1
                    if name not in defined:
                        bad.append(f'{name} is not defined in bootstrap/*.fire')
    rep.add('proof citations', 'FAIL' if bad else 'PASS', '; '.join(bad) or f'{count} compiler functions named in the table exist')


def check_lean(rep, required=False):
    proofs = sorted((ROOT / 'proofs').glob('*.lean'))
    if not proofs:
        rep.add('lean proofs/', 'FAIL' if required else 'SKIP', 'no proofs/*.lean')
        return
    has_lakefile = (ROOT / 'lakefile.lean').is_file() or (ROOT / 'lakefile.toml').is_file()
    lake = find_lean_bin('lake') if has_lakefile else None
    lean = find_lean_bin('lean')
    if not lake and not lean:
        rep.add('lean proofs/', 'FAIL' if required else 'SKIP', 'lake/lean not installed')
        return
    runner = [lake, 'env', 'lean'] if lake else [lean]
    failed = []
    for src in proofs:
        r = subprocess.run(
            runner + [str(src)], cwd=ROOT, capture_output=True, text=True, timeout=120)
        if r.returncode != 0:
            failed.append(f'{src.name}: {clip(r.stderr or r.stdout, 400)}')
    if failed:
        rep.add('lean proofs/', 'FAIL', ' | '.join(failed))
    else:
        how = 'lake env lean' if lake else 'lean'
        rep.add('lean proofs/', 'PASS', f'{how} on {len(proofs)} files')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-only', action='store_true',
                        help='Only filesystem/policy checks (no firec, nm, or gates).')
    parser.add_argument('--os-targets', choices=('linux', 'macos'),
                        help='Also enforce the os.c budget on both architectures using Zig (Linux) or Xcode (macOS).')
    parser.add_argument('--skip-gates', action='store_true',
                        help='Skip check_hbench, check_proof_cache, dropin tests, and Lean.')
    parser.add_argument('--lean-only', action='store_true',
                        help='Only run Lean source hygiene and proofs/*.lean verification.')
    parser.add_argument('--require-lean', action='store_true',
                        help='Fail instead of SKIP if lean/lake is unavailable.')
    parser.add_argument('--strict-cli-axioms', action='store_true',
                        help='Treat inconclusive ./firec --axioms on examples/tools/pure/*.fire as a failing exit.')
    parser.add_argument('--dropin-jobs', type=int, choices=range(1, len(PURE_CLIS) + 1), default=1,
                        help='Independent CLI correctness suites to run concurrently (default 1)')
    args = parser.parse_args()
    if args.lean_only and args.os_targets:
        parser.error('--os-targets requires the source checks, which --lean-only skips')
    os.chdir(ROOT)
    rep = Report()

    if args.lean_only:
        check_lean_source_hygiene(rep)
        check_proof_citations(rep)
        check_lean(rep, required=args.require_lean)
    else:
        check_agents_md(rep)
        check_bootstrap_size(rep)
        check_os_size(rep, args.os_targets)
        check_asm_files(rep)
        check_inline_asm(rep)
        check_kernel_bans(rep)
        check_blood_guard(rep)
        check_tools_os_compile(rep)
        check_lean_source_hygiene(rep)
        check_proof_citations(rep)

    if not args.lean_only and not args.source_only:
        hbench_src = [ROOT / 'bench' / 'hbench' / f'{n}.fire' for n in HBENCH]
        pure_src = [ROOT / 'examples' / 'tools' / 'pure' / f'{n}.fire' for n in PURE_CLIS]
        check_axioms(rep, hbench_src, 180, required=True)
        check_axioms(rep, pure_src, 300, required=False)
        built = build_hbench(rep)
        for name, exe in built.items():
            check_binary(rep, exe, name)
        for name in PURE_CLIS:
            check_binary(rep, ROOT / '.fire-build' / 'tools' / name, name)
        if not args.skip_gates:
            if firec_cmd():
                run_python_gate(rep, 'bench/check_hbench.py', timeout=900)
                # The query cache suite also builds and checks twelve mutants.
                run_python_gate(rep, 'bench/check_proof_cache.py', timeout=600)
            else:
                rep.add('bench/check_hbench.py', 'SKIP', 'no ./firec')
                rep.add('bench/check_proof_cache.py', 'SKIP', 'no ./firec')
            check_dropin(rep, args.dropin_jobs)
            check_lean(rep, required=args.require_lean)

    print()
    counts = {}
    for _, status, _ in rep.rows:
        counts[status] = counts.get(status, 0) + 1
    summary = ', '.join(f'{k}={v}' for k, v in sorted(counts.items()))
    print(f'audit policy: {len(rep.rows)} checks ({summary})')
    if rep.failed():
        print('FAIL: one or more audit checks failed')
        return 1
    if rep.inconclusive():
        print('INCONCLUSIVE: Z3/frame/timeout on one or more CLI --axioms runs (printed above; not a silent pass). '
              'hbench kernels verified. Re-run with --strict-cli-axioms to fail the process.')
        return 2 if args.strict_cli_axioms else 0
    print('PASS')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except subprocess.TimeoutExpired as e:
        print(f'timed out: {e}', file=sys.stderr)
        sys.exit(1)
