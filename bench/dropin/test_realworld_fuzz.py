"""Non-hand-crafted real-world and differential fuzz suite for pure-Fire drop-in CLIs.

Exercises fjq, fawk, fgrep, ffd, and fdu against:
  1. Real repository files, git history, and system files (/etc/passwd).
  2. Seeded randomized differential fuzz corpora (nested JSON/NDJSON, variable-width
     AWK tables with arbitrary FS/RS, UTF-8/long-line grep corpora, nested directory
     trees with .gitignore negations, symlinks, and cross-directory hardlinks).

Zero output-rewriting normalizers are used. Line sorting is applied ONLY where
output order is inherently unspecified (directory traversal and AWK `for (k in a)`).
"""
import argparse
import json
import os
from pathlib import Path
import random
import shutil
import stat
import subprocess
import sys
import tempfile
import time


REPO_ROOT = Path(__file__).resolve().parents[2]


def find_bin(name, fallbacks=()):
    for cand in (name, *fallbacks):
        found = shutil.which(cand)
        if found:
            return Path(found).resolve()
    return None


def make_env(empty_home):
    return {
        'PATH': '/usr/bin:/bin:/opt/homebrew/bin',
        'HOME': str(empty_home),
        'XDG_CONFIG_HOME': str(empty_home),
        'RIPGREP_CONFIG_PATH': '/dev/null',
        'LC_ALL': 'C',
        'LANG': 'C',
        'NO_COLOR': '1',
    }


def run(binary, args, cwd, env, stdin_data=None):
    return subprocess.run(
        [str(binary), *args],
        cwd=cwd,
        env=env,
        input=stdin_data if stdin_data is not None else b'',
        capture_output=True,
        timeout=30,
    )


def sort_lines(data, label):
    if data and not data.endswith(b'\n'):
        raise AssertionError(f'{label}: missing trailing newline: {data[-64:]!r}')
    return sorted(data.splitlines(keepends=True))


def diff_preview(a, b, limit=240):
    i = 0
    n = min(len(a), len(b))
    while i < n and a[i] == b[i]:
        i += 1
    lo = max(0, i - 30)
    return (
        f'first diff at byte {i} (cand_len={len(a)}, ref_len={len(b)})\n'
        f'  cand: {a[lo:i + limit]!r}\n'
        f'  ref : {b[lo:i + limit]!r}'
    )


def assert_eq(label, cand_res, ref_res, sorted_out=False, check_stderr=False, stderr_only_rc=False):
    if cand_res.returncode != ref_res.returncode:
        raise AssertionError(
            f'{label}: exit mismatch cand={cand_res.returncode} ref={ref_res.returncode}\n'
            f'  cand_stderr={cand_res.stderr[:240]!r}\n'
            f'  ref_stderr={ref_res.stderr[:240]!r}\n'
            f'  cand_stdout={cand_res.stdout[:240]!r}\n'
            f'  ref_stdout={ref_res.stdout[:240]!r}'
        )
    if stderr_only_rc:
        if check_stderr and bool(cand_res.stderr) != bool(ref_res.stderr):
            raise AssertionError(
                f'{label}: stderr presence mismatch cand={cand_res.stderr[:120]!r} ref={ref_res.stderr[:120]!r}'
            )
        return
    if sorted_out:
        cs = sort_lines(cand_res.stdout, f'{label} cand')
        rs = sort_lines(ref_res.stdout, f'{label} ref')
        if cs != rs:
            raise AssertionError(f'{label}: sorted output mismatch\n{diff_preview(b"".join(cs), b"".join(rs))}')
    elif cand_res.stdout != ref_res.stdout:
        raise AssertionError(f'{label}: stdout mismatch\n{diff_preview(cand_res.stdout, ref_res.stdout)}')


def apparent_du_oracle(cwd, args):
    """GNU `du -b` model (coreutils >= 9.2): st_size of regular files and symlinks, hardlink dedup.

    Directories and other file types count 0. Before 9.2 GNU du also counted directory
    st_size. `check_apparent_oracle` compares this model with the host du where it can.
    """
    summarize = False
    emit_all = False
    total = False
    max_depth = None
    paths = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == '-b':
            i += 1
        elif a == '-s':
            summarize = True
            i += 1
        elif a == '-a':
            emit_all = True
            i += 1
        elif a == '-c':
            total = True
            i += 1
        elif a == '-d':
            max_depth = int(args[i + 1])
            i += 2
        else:
            paths.append(a)
            i += 1
    if not paths:
        paths = ['.']

    seen = set()
    lines = []
    grand = 0

    def walk(path_str, depth, emit_root):
        st = os.lstat(Path(cwd) / path_str)
        if not stat.S_ISDIR(st.st_mode):
            key = (st.st_dev, st.st_ino)
            if st.st_nlink > 1:
                if key in seen:
                    if emit_root:
                        lines.append(f'0\t{path_str}\n'.encode('utf-8', 'surrogateescape'))
                    return 0
                seen.add(key)
            size = st.st_size if stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode) else 0
            if emit_root or (not summarize and emit_all and (max_depth is None or depth <= max_depth)):
                lines.append(f'{size}\t{path_str}\n'.encode('utf-8', 'surrogateescape'))
            return size
        size = 0
        base = path_str.rstrip('/') if path_str != '/' else '/'
        for name in os.listdir(Path(cwd) / path_str):
            child = f'{base}/{name}' if base != '/' else f'/{name}'
            size += walk(child, depth + 1, False)
        if emit_root or (not summarize and (max_depth is None or depth <= max_depth)):
            lines.append(f'{size}\t{path_str}\n'.encode('utf-8', 'surrogateescape'))
        return size

    for p in paths:
        grand += walk(p, 0, True)
    if total:
        lines.append(f'{grand}\ttotal\n'.encode('utf-8'))
    return lines


def host_du_counts_like_oracle(du, work):
    """True when the host du has `-b` with coreutils >= 9.2 semantics (empty directory = 0)."""
    empty = work / 'du_b_probe'
    empty.mkdir()
    r = subprocess.run([str(du), '-b', '-s', 'du_b_probe'], cwd=work, capture_output=True)
    return r.returncode == 0 and r.stdout == b'0\tdu_b_probe\n'


def check_apparent_oracle(du, cwd, args, env):
    """Fail if the Python `du -b` model disagrees with the host GNU du on a real tree."""
    ref = run(du, args, cwd, env)
    model = b''.join(sorted(apparent_du_oracle(cwd, args)))
    if ref.returncode != 0 or ref.stdout != model:
        raise AssertionError(f'du -b oracle disagrees with host du on {args}: host={ref.stdout!r} model={model!r}')


def gen_json_value(rng, depth):
    if depth <= 0:
        kind = rng.choice(['null', 'bool', 'int', 'float', 'str', 'empty_obj', 'empty_arr'])
    else:
        kind = rng.choices(
            ['null', 'bool', 'int', 'float', 'str', 'arr', 'obj'],
            weights=[8, 10, 20, 14, 24, 12, 12],
        )[0]
    if kind == 'null':
        return None
    if kind == 'bool':
        return rng.choice([True, False])
    if kind == 'int':
        return rng.choice([0, -1, 1, rng.randint(-100000, 100000), rng.randint(-10**12, 10**12)])
    if kind == 'float':
        # Avoid ultra-large exponents where BSD/jq formatting differs (e.g. 1e20 vs 1E+20).
        return round(rng.uniform(-9999.0, 9999.0), rng.randint(1, 5))
    if kind == 'str':
        alphabet = [
            'a', 'b', 'c', 'Z', '0', '9', ' ', '-', '_', '/', '.',
            '"', '\\', '\n', '\t', '\r', '\b', '\f', '\x01', 'é', 'λ', '火',
        ]
        return ''.join(rng.choice(alphabet) for _ in range(rng.randint(0, 18)))
    if kind == 'empty_obj':
        return {}
    if kind == 'empty_arr':
        return []
    if kind == 'arr':
        return [gen_json_value(rng, depth - 1) for _ in range(rng.randint(0, 5))]
    keys = ['alpha', 'beta', 'id', 'status', 'tags', 'meta', 'k_1', 'z', 'a"b', 'empty']
    n = rng.randint(0, 6)
    out = {}
    for _ in range(n):
        out[rng.choice(keys)] = gen_json_value(rng, depth - 1)
    return out


def raw_obj_with_dups(rng, depth):
    """Emit raw JSON object text that intentionally includes duplicate keys and odd whitespace."""
    keys = ['alpha', 'beta', 'id', 'status', 'tags', 'val', 'k', 'x']
    parts = []
    for _ in range(rng.randint(1, 8)):
        k = json.dumps(rng.choice(keys), ensure_ascii=False)
        v = json.dumps(gen_json_value(rng, depth - 1), ensure_ascii=False)
        ws1 = rng.choice(['', ' ', '\n  ', '\t'])
        ws2 = rng.choice(['', ' ', '\n'])
        parts.append(f'{ws1}{k}{ws2}:{ws1}{v}')
    return '{' + ','.join(parts) + rng.choice(['}', '\n}'])


def test_fjq(tools_dir, rng, env, work, quick):
    fjq = tools_dir / 'fjq'
    jq = find_bin('/usr/bin/jq', ('jq',))
    if not jq:
        raise SystemExit('reference jq not found')
    t0 = time.monotonic()
    real_cases = 0
    fuzz_cases = 0

    # 1. Real tracked JSON files from the repository.
    tracked = subprocess.check_output(
        ['git', 'ls-files', '*.json'], cwd=REPO_ROOT, text=True
    ).splitlines()
    json_files = [REPO_ROOT / p for p in tracked if (REPO_ROOT / p).is_file()]
    assert len(json_files) >= 10, f'expected >=10 tracked json files, got {len(json_files)}'
    for jf in json_files:
        raw = jf.read_bytes()
        data = json.loads(raw)
        filters = [(['.'],), (['-c', '.'],), (['-S', '.'],), (['-S', '-c', '.'],), (['length'],), (['type'],)]
        if isinstance(data, (dict, list)):
            filters.append((['keys'],))
        for (fl,) in filters:
            assert_eq(f'fjq real {jf.name} {fl}', run(fjq, fl, work, env, raw), run(jq, fl, work, env, raw))
            real_cases += 1

    # Domain queries on real repo JSON files.
    res_json = REPO_ROOT / 'bench' / 'dropin' / 'results_macos_arm64.json'
    for fl in [
        ['.workloads[] | select(.candidate.median_ms > 5) | .name'],
        ['-c', '.workloads[] | {n: .name, m: .candidate.median_ms, eq: .eq_ref}'],
        ['-r', '.workloads[] | .name'],
        ['.workloads | length'],
        ['.workloads | map(.name) | length'],
        ['.metadata | keys'],
        ['.metadata | has("seed")'],
        ['.metadata | has("missing_key_xyz")'],
    ]:
        assert_eq(f'fjq real results {fl}', run(fjq, [*fl, str(res_json)], work, env), run(jq, [*fl, str(res_json)], work, env))
        real_cases += 1

    lock_json = REPO_ROOT / 'web' / 'package-lock.json'
    if lock_json.is_file():
        for fl in [['.packages | keys | length'], ['.packages | has("")'], ['-S', '-c', '.']]:
            assert_eq(f'fjq real web-lock {fl}', run(fjq, [*fl, str(lock_json)], work, env), run(jq, [*fl, str(lock_json)], work, env))
            real_cases += 1

    # 2. Seeded randomized JSON & NDJSON differential fuzzing.
    n_docs = 60 if quick else 160
    doc_filters = [
        ['.'], ['-c', '.'], ['-S', '.'], ['-S', '-c', '.'],
        ['keys'], ['length'], ['type'],
        ['has("id")'], ['has("nonexistent")'],
        ['.missing.deep[99]'],
        ['-c', '{a: .id, b: .alpha, c: (.tags | length)}'],
        ['-c', '{a: .id, b: .id, c: (.status == 200)}'],
        ['-c', '{ok: (.id != null), s: (.status == "ok"), n: (.tags | length)}'],
    ]
    for i in range(n_docs):
        if i % 4 == 0:
            raw = raw_obj_with_dups(rng, rng.randint(1, 3)).encode('utf-8') + b'\n'
        else:
            val = gen_json_value(rng, rng.randint(1, 5))
            indent = rng.choice([None, 1, 2, 4])
            raw = (json.dumps(val, indent=indent, ensure_ascii=rng.choice([True, False])) + '\n').encode('utf-8')
        p = work / f'fuzz_{i}.json'
        p.write_bytes(raw)
        mode = 'file' if i % 2 == 0 else 'stdin'
        picked = rng.sample(doc_filters, 4 if not quick else 2)
        for fl in picked:
            if fl == ['keys'] or fl == ['has("id")'] or fl == ['has("nonexistent")']:
                pass  # Match exit code + stdout/stderr semantics even on non-object roots.
            cand = run(fjq, [*fl, str(p)] if mode == 'file' else fl, work, env, None if mode == 'file' else raw)
            ref = run(jq, [*fl, str(p)] if mode == 'file' else fl, work, env, None if mode == 'file' else raw)
            # Only require matching nonzero exit code on type errors (jq exit 5 vs fjq exit 5).
            assert_eq(f'fjq fuzz#{i} {mode} {fl}', cand, ref, stderr_only_rc=(ref.returncode != 0))
            fuzz_cases += 1

    # Randomized streaming `.K0[] | select(.K1 <op> <num>) | .K2[.K3]` + `-c` projection on NDJSON.
    n_stream = 15 if quick else 40
    ops = ['==', '!=', '<', '<=', '>', '>=']
    keys = ['svc', 'code', 'ms', 'env', 'name', 'grp']
    for i in range(n_stream):
        k0 = rng.choice(['items', 'rows', 'events'])
        k1, k2, k3 = rng.sample(keys, 3)
        op = rng.choice(ops)
        thresh = rng.choice([0, 1, 5, 200, 404, 500, -3])
        recs = []
        for j in range(rng.randint(0, 25)):
            row = [
                (k1, rng.choice([0, 1, 5, 200, 404, 500, -3, 12.5])),
                (k2, {rng.choice(['a', 'b', 'c']): rng.choice(['x', 'y', j, None])}),
                (k3, rng.choice(['a', 'b', 'c', 'missing'])),
            ]
            if rng.random() < 0.25:
                extra_k = rng.choice([k for k in keys if k not in (k2, k3)])
                row.append((extra_k, rng.choice([True, False, None, 'hi'])))
            if rng.random() < 0.15:
                row.append((k1, rng.choice([200, 500])))  # duplicate key test
            rng.shuffle(row)
            # Format manually when duplicates exist.
            recs.append('{' + ', '.join(f'{json.dumps(k)}: {json.dumps(v)}' for k, v in row) + '}')
        if i % 2 == 0:
            raw = ('{\n  ' + json.dumps(k0) + ': [\n    ' + ',\n    '.join(recs) + '\n  ]\n}\n').encode('utf-8')
            fl = [f'.{k0}[] | select(.{k1} {op} {thresh}) | .{k2}[.{k3}]']
            assert_eq(f'fjq stream#{i}', run(fjq, fl, work, env, raw), run(jq, fl, work, env, raw))
            fuzz_cases += 1
        else:
            raw = ('\n'.join(recs) + ('\n' if recs else '')).encode('utf-8')
            fl = ['-c', f'{{{k2}: .{k2}, hit: (.{k1} {op} {thresh}), len: (.{k3} | length), dup: .{k1}}}']
            assert_eq(f'fjq ndjson#{i}', run(fjq, fl, work, env, raw), run(jq, fl, work, env, raw))
            fuzz_cases += 1
            assert_eq(f'fjq ndjson-slurp#{i}', run(fjq, ['-s', 'length'], work, env, raw), run(jq, ['-s', 'length'], work, env, raw))
            fuzz_cases += 1

    # Dedicated runtime-error parity checks:
    # - Single record: exact exit 5 + stderr matching /usr/bin/jq.
    err_one = b'{"x":false}\n'
    assert_eq(
        'fjq err-single',
        run(fjq, ['-c', '{l: (.x | length)}'], work, env, err_one),
        run(jq, ['-c', '{l: (.x | length)}'], work, env, err_one),
        stderr_only_rc=True,
        check_stderr=True,
    )
    fuzz_cases += 1
    # - An error in the middle of NDJSON or of one document: what came before it is
    #   printed, and so are the results of the inputs after it.
    err_mid = b'{"x":"ok"}\n{"x":false}\n{"x":"tail"}\n'
    err_last = b'{"x":"ok"}\n{"x":false}\n'
    err_stream = b'{"items":[{"env":1,"name":{"a":"x"},"code":"a"},{"env":1,"name":true,"code":"a"}]}\n'
    for fl, raw in (
        (['-c', '{l: (.x | length)}'], err_mid),
        (['-c', '{l: (.x | length)}'], err_last),
        (['.items[] | select(.env != 500) | .name[.code]'], err_stream),
    ):
        cand, ref = run(fjq, fl, work, env, raw), run(jq, fl, work, env, raw)
        assert_eq(f'fjq error {raw!r}', cand, ref, check_stderr=True)
        if cand.stderr != ref.stderr:
            raise AssertionError(f'fjq error {raw!r}: {cand.stderr!r} != {ref.stderr!r}')
        fuzz_cases += 1

    # Malformed JSON must exit nonzero (matching jq).
    bad_inputs = [
        b'', b'{', b'}', b'[1,2,]', b'{"a":}', b'{"a": 1,}',
        b'"unterminated', b'{"a": "\x01"}', b'tru', b'fals', b'nul',
        b'{"a": 1 2}', b'[1 2]', b'{"a": "\\u123"}',
        b'{"a": "\\q"}', b'{"a": 1}}', b'[1]]', b'{1: 2}', b'\'single\'',
    ]
    for i, raw in enumerate(bad_inputs):
        cand = run(fjq, ['.'], work, env, raw)
        ref = run(jq, ['.'], work, env, raw)
        if ref.returncode == 0:
            # Empty input succeeds with no output in jq.
            assert_eq(f'fjq bad#{i}', cand, ref)
        elif cand.returncode == 0:
            raise AssertionError(f'fjq bad#{i}: expected nonzero exit on {raw!r}, got stdout={cand.stdout!r}')
        fuzz_cases += 1

    # Numbers beyond RFC 8259 that jq reads, and some that it does not.
    for raw in (b'01', b'-01', b'1.', b'.5', b'+1', b'NaN', b'Infinity', b'1e', b'0x1', b'--1', b'1.2.3', b'[-]', b'[007,1.50]'):
        assert_eq(f'fjq number {raw!r}', run(fjq, ['-c', '.'], work, env, raw), run(jq, ['-c', '.'], work, env, raw), check_stderr=True)
        fuzz_cases += 1

    print(f'fjq  : PASS ({real_cases} real + {fuzz_cases} fuzz = {real_cases + fuzz_cases} cases, {time.monotonic() - t0:.2f}s)')
    return real_cases + fuzz_cases


def test_fawk(tools_dir, rng, env, work, quick):
    fawk = tools_dir / 'fawk'
    awk = find_bin('/usr/bin/awk', ('awk',))
    if not awk:
        raise SystemExit('reference awk not found')
    t0 = time.monotonic()
    real_cases = 0
    fuzz_cases = 0

    # 1. Real /etc/passwd, live git log, markdown docs, and source files.
    passwd = Path('/etc/passwd')
    if passwd.is_file():
        for prog in [
            ['-F:', '!/^#/ && NF >= 7 { c[$7]++ } END { for (k in c) print k, c[k] }'],
            ['-F:', '!/^#/ && $3 == 0 { print $1, $6 }'],
            ['-F:', '!/^#/ && $1 ~ /^_/ { n++ } END { print n }'],
            ['-F:', '!/^#/ { printf "%s:%d\\n", $1, length($6) }'],
        ]:
            sort_it = any('for (k in c)' in a for a in prog)
            assert_eq(
                f'fawk passwd {prog}',
                run(fawk, [*prog, str(passwd)], work, env),
                run(awk, [*prog, str(passwd)], work, env),
                sorted_out=sort_it,
            )
            real_cases += 1

    # Export real git commit history across multiple delimiters.
    for sep, sep_name in [('\t', 'tab'), (',', 'comma'), (':', 'colon'), ('|', 'pipe')]:
        fmt = sep.join(['%h', '%an', '%at', '%s'])
        out = subprocess.check_output(['git', 'log', '-n', '300', f'--format={fmt}'], cwd=REPO_ROOT)
        gp = work / f'gitlog_{sep_name}.txt'
        gp.write_bytes(out)
        for prog in [
            ['-F', sep, '{ c[$2]++ } END { for (k in c) print k, c[k] }'],
            ['-F', sep, '$3 > 0 { s += $3; n++ } END { printf "%d %.0f\\n", n, s }'],
            ['-F', sep, '$4 ~ /fix|bug|Wave|opt/ { m++ } END { print m + 0 }'],
        ]:
            sort_it = any('for (k in c)' in a for a in prog)
            assert_eq(
                f'fawk gitlog-{sep_name} {prog[2]}',
                run(fawk, [*prog, str(gp)], work, env),
                run(awk, [*prog, str(gp)], work, env),
                sorted_out=sort_it,
            )
            real_cases += 1

    # Real repo markdown and source files.
    for rel in ['README.md', 'bench/dropin/README.md', 'bootstrap/loop.fire', 'runtime/os.c', 'examples/tools/pure/fdu.fire']:
        fp = REPO_ROOT / rel
        if not fp.is_file():
            continue
        for prog in [
            ['{ n++; w += NF; b += length($0) } END { print n, w, b }'],
            [r'/^\|/ && NF >= 3 { c++ } END { print c + 0 }'],
            ['{ s = substr($0, 1, 12); if (s ~ /def|if|return/) print NR, length($0) }'],
        ]:
            assert_eq(
                f'fawk repo {fp.name} {prog[0][:16]}',
                run(fawk, [*prog, str(fp)], work, env),
                run(awk, [*prog, str(fp)], work, env),
            )
            real_cases += 1

    # 2. Seeded randomized differential fuzzing (covers SWAR fs<32 AND non-SWAR fs>=32,
    #    every len % 8 residue, empty/adjacent fields, control bytes, >1200 unique keys).
    seps = [
        ('\t', 'tab'), (',', 'comma'), (':', 'colon'), ('|', 'pipe'),
        (';', 'semi'), ('\x01', 'soh'), ('\x1f', 'us'), ('', 'ws'),
    ]
    n_fuzz = 50 if quick else 160
    progs = [
        ('hist2', '{ c[$2]++ } END { for (k in c) print k, c[k] }', True),
        ('hist4', '{ c[$4]++ } END { for (k in c) print k, c[k] }', True),
        ('fsum', '$3 > 0 { s += $5; n++ } END { printf "%d %.2f\\n", n + 0, s + 0 }', False),
        ('fsum_eq', '$2 == "k1" { s += $3 } END { printf "%.2f\\n", s + 0 }', False),
        ('coerce_re', '$5 + 0 > 10 && $1 ~ /a|b/ { n++ } END { print n + 0 }', False),
        ('nf_nr', '{ print NR, NF, $1, $NF }', False),
        ('substr_len', '{ print length($1), substr($2, 1, 3) }', False),
        ('neg_sum', '{ s += $5 } END { printf "%.3f\\n", s + 0 }', False),
    ]
    for i in range(n_fuzz):
        sep, sep_name = rng.choice(seps)
        eol = rng.choice(['\n', '\n', '\n', '\r\n'])
        n_rows = rng.choice([0, 1, 2, 3, rng.randint(5, 45), rng.randint(120, 200)])
        lines = []
        tok_pool = ['k0', 'k1', 'k2', '200', '404', '500', '000200', '12abc', '-0', '1e2', '-', '', 'ab', 'x' * rng.randint(1, 28)]
        for r in range(n_rows):
            if rng.random() < 0.08:
                lines.append('')
                continue
            nf = rng.choice([0, 1, 2, 4, 6, 9, rng.randint(1, 22)])
            fields = []
            for f in range(nf):
                if f == 4 and rng.random() < 0.7:
                    fields.append(rng.choice(['-12.5', '0', '3.141', '100', '12abc', '-', '1e2', '-0', '99.75']))
                elif sep == '\t' and rng.random() < 0.08:
                    # Control bytes < 0x20 inside TSV field (must NOT trigger false FS hits).
                    fields.append(rng.choice(['a\x02b', '\x01x', 'y\x1fz', 'p\x08q']))
                else:
                    fields.append(rng.choice(tok_pool))
            joiner = rng.choice([' ', '  ', '\t', ' \t ']) if sep == '' else sep
            row = joiner.join(fields)
            if rng.random() < 0.1 and sep != '':
                row += sep
            lines.append(row)
        raw_str = eol.join(lines)
        if raw_str and rng.random() < 0.85:
            raw_str += eol
        raw = raw_str.encode('latin1')
        # Occasionally pad trailing bytes to hit every len % 8 residue.
        if i < 16:
            pad_len = (i % 8 - len(raw) % 8) % 8
            raw += b'z' * pad_len
        fp = work / f'awk_fuzz_{i}.dat'
        fp.write_bytes(raw)
        fs_args = [] if sep == '' else ['-F', sep]
        chosen = rng.sample(progs, 3 if not quick else 2)
        mode = 'file' if i % 2 == 0 else 'stdin'
        for pname, pcode, sort_it in chosen:
            args = [*fs_args, pcode]
            if mode == 'file':
                args.append(str(fp))
            cand = run(fawk, args, work, env, None if mode == 'file' else raw)
            ref = run(awk, args, work, env, None if mode == 'file' else raw)
            assert_eq(f'fawk fuzz#{i} {sep_name} {mode} {pname}', cand, ref, sorted_out=sort_it)
            fuzz_cases += 1

    # High-cardinality hash table test (>1,300 distinct keys forcing table grow + collisions).
    big_tsv = ''.join(f'row{j}\tkey_{j}\t{j % 500}\t{j * 0.25:.2f}\n' for j in range(1350)).encode('utf-8')
    bp = work / 'awk_big_keys.tsv'
    bp.write_bytes(big_tsv)
    assert_eq(
        'fawk big-hash-grow',
        run(fawk, ['-F', '\t', '{ c[$2]++ } END { for (k in c) print k, c[k] }', str(bp)], work, env),
        run(awk, ['-F', '\t', '{ c[$2]++ } END { for (k in c) print k, c[k] }', str(bp)], work, env),
        sorted_out=True,
    )
    fuzz_cases += 1

    print(f'fawk : PASS ({real_cases} real + {fuzz_cases} fuzz = {real_cases + fuzz_cases} cases, {time.monotonic() - t0:.2f}s)')
    return real_cases + fuzz_cases


def test_fgrep(tools_dir, rng, env, work, quick):
    fgrep = tools_dir / 'fgrep'
    grep = find_bin('/usr/bin/grep', ('grep',))
    if not grep:
        raise SystemExit('reference grep not found')
    t0 = time.monotonic()
    real_cases = 0
    fuzz_cases = 0

    # 1. Real repository directories and files.
    real_targets = [
        ('bootstrap', ['partial def ', 'bootstrap']),
        ('runtime', ['errno', 'runtime']),
        ('pure', ['byteGet64', 'examples/tools/pure']),
        ('docs', ['ByteBuf', 'docs']),
    ]
    for label, (pat, rel) in real_targets:
        target = REPO_ROOT / rel
        for flags in [['-F', '-r'], ['-F', '-r', '-c'], ['-F', '-r', '-l'], ['-F', '-r', '-n', '-i']]:
            assert_eq(
                f'fgrep real {label} {flags}',
                run(fgrep, [*flags, pat, str(target)], work, env),
                run(grep, [*flags, pat, str(target)], work, env),
                sorted_out=True,
            )
            real_cases += 1

    # Complex real regexes against real source files.
    real_files = [
        str(REPO_ROOT / 'bootstrap' / 'loop.fire'),
        str(REPO_ROOT / 'runtime' / 'os.c'),
        str(REPO_ROOT / 'examples' / 'tools' / 'pure' / 'fdu.fire'),
    ]
    regexes = [
        r'partial def [a-zA-Z0-9_]+\(',
        r'cell\([0-9]+\)',
        r'0x[0-9a-f]{4,}',
        r'byteGet(32|64)?',
        r'^#.*$',
        r'return [0-9]+;',
    ]
    for rx in regexes:
        for flags in [['-E', '-n'], ['-E', '-c'], ['-E', '-o'], ['-E', '-v', '-c'], ['-E', '-m', '5']]:
            assert_eq(
                f'fgrep real rx {rx[:16]} {flags}',
                run(fgrep, [*flags, rx, *real_files], work, env),
                run(grep, [*flags, rx, *real_files], work, env),
            )
            real_cases += 1

    # Fixed long needle > 64 bytes and multi-pattern -e on real file.
    loop_txt = (REPO_ROOT / 'bootstrap' / 'loop.fire').read_text()
    long_line = next(ln for ln in loop_txt.splitlines() if len(ln) >= 72)
    needle64 = long_line[:68]
    assert_eq(
        'fgrep real long-needle-68',
        run(fgrep, ['-F', '-n', needle64, str(REPO_ROOT / 'bootstrap' / 'loop.fire')], work, env),
        run(grep, ['-F', '-n', needle64, str(REPO_ROOT / 'bootstrap' / 'loop.fire')], work, env),
    )
    real_cases += 1
    for flags in [['-F', '-n', '-A', '2', '-B', '1'], ['-F', '-C', '2'], ['-F', '-e', 'loopExpr', '-e', 'loopStateBody']]:
        args = [*flags, 'loopCommit', str(REPO_ROOT / 'bootstrap' / 'loop.fire')] if '-e' not in flags else [*flags, str(REPO_ROOT / 'bootstrap' / 'loop.fire')]
        assert_eq(f'fgrep real ctx {flags}', run(fgrep, args, work, env), run(grep, args, work, env))
        real_cases += 1

    # 2. Seeded randomized differential fuzzing.
    n_fuzz = 40 if quick else 100
    alphabet = 'abcdefXYZ0123_- \t.:()'
    for i in range(n_fuzz):
        n_lines = rng.choice([0, 1, 5, rng.randint(10, 80)])
        lines = []
        for _ in range(n_lines):
            if rng.random() < 0.03:
                # Very long line crossing 64 KiB read buffers.
                lines.append('a' * 70000 + 'NEEDLE_MID_' + 'b' * 30)
            else:
                lines.append(''.join(rng.choice(alphabet) for _ in range(rng.randint(0, 100))))
        eol = rng.choice(['\n', '\r\n'])
        text = eol.join(lines) + (eol if (lines and rng.random() < 0.8) else '')
        if rng.random() < 0.15:
            text += 'éλ火_utf8_hit\n'
        raw = text.encode('utf-8')
        fp = work / f'grep_fuzz_{i}.txt'
        fp.write_bytes(raw)
        if i % 3 == 0:
            pat = rng.choice(['a', 'ab', 'XYZ', 'NEEDLE_MID_', '012', 'éλ', 'zzzz_nomatch', 'a' * rng.randint(1, 70)])
            base = ['-F']
        else:
            pat = rng.choice([r'a[bc]+', r'X(Y|Z)+', r'[0-9]{2,4}', r'^a', r'hit$', r'a.*0', r'foo|bar|012'])
            base = ['-E']
        extra = rng.choice([[], ['-i'], ['-v'], ['-w'], ['-x'], ['-c'], ['-l'], ['-n'], ['-o'], ['-m', '3']])
        mode = 'file' if i % 2 == 0 else 'stdin'
        args = [*base, *extra, '--', pat, str(fp) if mode == 'file' else '-']
        assert_eq(
            f'fgrep fuzz#{i} {mode} {args[:-1]}',
            run(fgrep, args, work, env, None if mode == 'file' else raw),
            run(grep, args, work, env, None if mode == 'file' else raw),
        )
        fuzz_cases += 1

    print(f'fgrep: PASS ({real_cases} real + {fuzz_cases} fuzz = {real_cases + fuzz_cases} cases, {time.monotonic() - t0:.2f}s)')
    return real_cases + fuzz_cases


def make_random_tree(root, rng, with_hardlinks=False):
    names = ['alpha', 'beta', 'gamma', 'a-b', 'c.d', 'sp ace', 'file1', 'dir_x', 'build', 'keep', 'temp']
    exts = ['', '.fire', '.c', '.py', '.md', '.tmp', '.log', '.ignored', '.bak', '.json']
    (root / '.git').mkdir(exist_ok=True)
    (root / '.gitignore').write_text('*.ignored\nbuild/\n/rootonly.log\n!keep.ignored\n')
    (root / 'rootonly.log').write_text('ignored\n')
    (root / 'keep.ignored').write_text('kept\n')
    (root / 'drop.ignored').write_text('dropped\n')
    (root / '.hidden').write_text('h\n')
    hdir = root / '.hdir'
    hdir.mkdir()
    (hdir / 'nested.fire').write_text('def f() : u64 := 1\n')

    created_files = []
    dirs = [root]
    for _ in range(rng.randint(4, 10)):
        parent = rng.choice(dirs)
        d = parent / f'{rng.choice(names)}_{len(dirs)}'
        d.mkdir(exist_ok=True)
        dirs.append(d)
        if rng.random() < 0.35:
            (d / '.gitignore').write_text('*.tmp\n!keep.tmp\n')
            (d / 'drop.tmp').write_text('t\n')
            (d / 'keep.tmp').write_text('k\n')

    for i in range(rng.randint(15, 40)):
        parent = rng.choice(dirs)
        fn = f'{rng.choice(names)}_{i}{rng.choice(exts)}'
        fp = parent / fn
        if fp.exists() or fp.is_symlink():
            continue
        size = rng.choice([0, 1, 7, 512, 4096, 9000, rng.randint(1, 20000)])
        fp.write_bytes(b'x' * size)
        created_files.append(fp)

    # Symlinks (valid file, valid dir, broken).
    if created_files:
        os.symlink(os.path.relpath(created_files[0], root), root / 'sym_file')
    if len(dirs) > 1:
        os.symlink(os.path.relpath(dirs[1], root), root / 'sym_dir')
    os.symlink('no_such_target', root / 'sym_broken')

    # Hardlinks across sibling/nested directories for du inode dedup testing.
    if with_hardlinks and len(created_files) >= 3 and len(dirs) >= 2:
        for k in range(min(4, len(created_files))):
            src = created_files[k]
            dst_dir = rng.choice(dirs)
            dst = dst_dir / f'hlink_{k}_{src.name}'
            if not dst.exists():
                os.link(src, dst)


def test_ffd(tools_dir, rng, env, work, quick):
    ffd = tools_dir / 'ffd'
    fd = find_bin('fd')
    if not fd:
        print('ffd  : SKIP (reference fd not installed)')
        return 0
    t0 = time.monotonic()
    real_cases = 0
    fuzz_cases = 0

    # 1. Real repository directories.
    real_dirs = ['bootstrap', 'runtime', 'examples', 'bench', 'docs', 'tests', 'film', 'editor']
    queries = [
        ['-j', '1', '-e', 'fire'],
        ['-j', '1', '-e', 'c'],
        ['-j', '1', '-e', 'md'],
        ['-j', '1', '-t', 'f', '^check_'],
        ['-j', '1', '-H', '-I', '-d', '2'],
        ['-j', '1', '-t', 'd', '-d', '2'],
        ['-j', '1', '-p', 'loop|neon'],
        ['-j', '1', '-g', '*.fire'],
    ]
    for d in real_dirs:
        if not (REPO_ROOT / d).is_dir():
            continue
        for q in queries:
            assert_eq(
                f'ffd real {d} {q[2:]}',
                run(ffd, [*q, d], REPO_ROOT, env),
                run(fd, [*q, d], REPO_ROOT, env),
                sorted_out=True,
            )
            real_cases += 1

    # 2. Randomized nested directory trees.
    n_trees = 10 if quick else 30
    tree_queries = [
        ['-j', '1'],
        ['-j', '1', '-H'],
        ['-j', '1', '-I'],
        ['-j', '1', '-H', '-I'],
        ['-j', '1', '-t', 'f', '-e', 'fire'],
        ['-j', '1', '-t', 'd'],
        ['-j', '1', '-t', 'l'],
        ['-j', '1', '-d', '2', 'alpha|beta'],
        ['-j', '1', '-p', 'hdir'],
        ['-j', '1', '-g', '*.tmp'],
    ]
    for i in range(n_trees):
        tdir = work / f'fd_tree_{i}'
        tdir.mkdir()
        make_random_tree(tdir, rng, with_hardlinks=False)
        for q in rng.sample(tree_queries, 6 if not quick else 4):
            assert_eq(
                f'ffd fuzz#{i} {q[2:]}',
                run(ffd, q, tdir, env),
                run(fd, q, tdir, env),
                sorted_out=True,
            )
            fuzz_cases += 1

    print(f'ffd  : PASS ({real_cases} real + {fuzz_cases} fuzz = {real_cases + fuzz_cases} cases, {time.monotonic() - t0:.2f}s)')
    return real_cases + fuzz_cases


def verify_hardlink_du_invariants(label, cand_stdout, ref_lines, cwd):
    """Verify exact `<size>\t<path>\n` output, single-count hardlink dedup, and root total."""
    def parse(lines, who):
        entries = {}
        for ln in lines:
            if not ln.endswith(b'\n') or b'\t' not in ln:
                raise AssertionError(f'{label} ({who}): malformed line {ln!r}')
            sz_b, path_b = ln[:-1].split(b'\t', 1)
            if not sz_b.isdigit():
                raise AssertionError(f'{label} ({who}): non-numeric size {ln!r}')
            path_s = path_b.decode('utf-8', 'surrogateescape')
            if path_s in entries:
                raise AssertionError(f'{label} ({who}): duplicate path {path_s!r}')
            entries[path_s] = int(sz_b)
        return entries

    cand_map = parse(sort_lines(cand_stdout, f'{label} cand'), 'cand')
    ref_map = parse(ref_lines, 'ref')
    # Root and optional total must match identically.
    for key in ('.', 'total'):
        if (key in cand_map) != (key in ref_map) or cand_map.get(key) != ref_map.get(key):
            raise AssertionError(
                f'{label}: {key!r} mismatch cand={cand_map.get(key)} ref={ref_map.get(key)}'
            )
    # Partition paths by inode for regular files/symlinks; dirs must have same path set.
    def inode_multiset(entries):
        non_hl = {}
        hl_inodes = {}
        dirs = set()
        for p, sz in entries.items():
            if p == 'total':
                continue
            st = os.lstat(Path(cwd) / p)
            if stat.S_ISDIR(st.st_mode):
                dirs.add(p)
            elif st.st_nlink > 1:
                ino = (st.st_dev, st.st_ino)
                if ino in hl_inodes:
                    raise AssertionError(f'{label}: inode {ino} double-counted at {p!r}')
                hl_inodes[ino] = sz
            else:
                non_hl[p] = sz
        return non_hl, hl_inodes, dirs

    c_non, c_hl, c_dirs = inode_multiset(cand_map)
    r_non, r_hl, r_dirs = inode_multiset(ref_map)
    if c_dirs != r_dirs:
        raise AssertionError(f'{label}: dir set mismatch cand={c_dirs ^ r_dirs}')
    if c_non != r_non:
        raise AssertionError(f'{label}: non-hardlink file mismatch cand={c_non} ref={r_non}')
    if c_hl != r_hl:
        raise AssertionError(f'{label}: hardlink inode sizes mismatch cand={c_hl} ref={r_hl}')


def test_fdu(tools_dir, rng, env, work, quick):
    fdu = tools_dir / 'fdu'
    du = find_bin('/usr/bin/du', ('du',))
    if not du:
        raise SystemExit('reference du not found')
    host_b = host_du_counts_like_oracle(du, work)
    if not host_b:
        print('fdu  : note: host du has no `-b` with coreutils >= 9.2 semantics; -b checked against the Python model only')
    t0 = time.monotonic()
    real_cases = 0
    fuzz_cases = 0

    # 1. Real repository directories.
    real_dirs = ['bootstrap', 'runtime', 'examples', 'bench', 'docs', 'tests', 'film', 'editor']
    flag_sets = [
        ['-s'], ['-s', '-k'], ['-a', '-k'], ['-d', '1', '-k'], ['-d', '2', '-k', '-c'], ['-c'],
    ]
    for d in real_dirs:
        if not (REPO_ROOT / d).is_dir():
            continue
        for fl in flag_sets:
            assert_eq(
                f'fdu real {d} {fl}',
                run(fdu, [*fl, d], REPO_ROOT, env),
                run(du, [*fl, d], REPO_ROOT, env),
                sorted_out=True,
            )
            real_cases += 1
        # Apparent bytes (-b -s) checked against the GNU `du -b` model.
        if host_b:
            check_apparent_oracle(du, REPO_ROOT, ['-b', '-s', d], env)
        cand = run(fdu, ['-b', '-s', d], REPO_ROOT, env)
        if cand.returncode != 0:
            raise AssertionError(f'fdu real -b -s {d}: exit {cand.returncode} stderr={cand.stderr!r}')
        if sort_lines(cand.stdout, f'fdu real -b -s {d}') != sorted(apparent_du_oracle(REPO_ROOT, ['-b', '-s', d])):
            raise AssertionError(f'fdu real -b -s {d}: mismatch vs GNU du -b oracle')
        real_cases += 1

    # 2. Randomized nested trees with cross-directory hardlinks and symlinks.
    n_trees = 10 if quick else 30
    fuzz_flags = [
        ['-s'], ['-s', '-k'], ['-a'], ['-a', '-k'], ['-c', '-k'],
        ['-d', '0', '-k'], ['-d', '1', '-k'], ['-d', '2', '-k', '-c'],
    ]
    for i in range(n_trees):
        tdir = work / f'du_tree_{i}'
        tdir.mkdir()
        make_random_tree(tdir, rng, with_hardlinks=True)
        for fl in rng.sample(fuzz_flags, 5 if not quick else 3):
            cand = run(fdu, [*fl, '.'], tdir, env)
            ref = run(du, [*fl, '.'], tdir, env)
            if '-s' in fl or fl == ['-d', '0', '-k']:
                assert_eq(f'fdu fuzz#{i} {fl}', cand, ref, sorted_out=True)
            else:
                # Cross-dir hardlink attribution depends on readdir/fts_read traversal order.
                if cand.returncode != ref.returncode:
                    raise AssertionError(f'fdu fuzz#{i} {fl}: exit cand={cand.returncode} ref={ref.returncode}')
                verify_hardlink_du_invariants(f'fdu fuzz#{i} {fl}', cand.stdout, sort_lines(ref.stdout, f'fdu fuzz#{i} {fl} ref'), tdir)
            fuzz_cases += 1
        # Hardlink-dedup apparent-byte oracle checks.
        if host_b:
            check_apparent_oracle(du, tdir, ['-b', '-s', '.'], env)
        for bfl in [['-b', '-s'], ['-b', '-a', '-c']]:
            cand = run(fdu, [*bfl, '.'], tdir, env)
            if cand.returncode != 0:
                raise AssertionError(f'fdu fuzz#{i} {bfl}: exit {cand.returncode} stderr={cand.stderr!r}')
            expected = sorted(apparent_du_oracle(tdir, [*bfl, '.']))
            if '-a' in bfl:
                verify_hardlink_du_invariants(f'fdu fuzz#{i} {bfl}', cand.stdout, expected, tdir)
            else:
                actual = sort_lines(cand.stdout, f'fdu fuzz#{i} {bfl}')
                if actual != expected:
                    raise AssertionError(
                        f'fdu fuzz#{i} {bfl}: mismatch vs GNU du -b oracle\n'
                        f'{diff_preview(b"".join(actual), b"".join(expected))}'
                    )
            fuzz_cases += 1

    print(f'fdu  : PASS ({real_cases} real + {fuzz_cases} fuzz = {real_cases + fuzz_cases} cases, {time.monotonic() - t0:.2f}s)')
    return real_cases + fuzz_cases


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--tools-dir', default='.fire-build/tools', help='directory containing fdu/ffd/fgrep/fjq/fawk')
    ap.add_argument('--seed', type=int, default=20261219, help='PRNG seed for fuzz corpora')
    ap.add_argument('--quick', action='store_true', help='run a smaller fuzz count for fast checks')
    args = ap.parse_args()

    tools_dir = Path(args.tools_dir).resolve()
    for tool in ('fdu', 'ffd', 'fgrep', 'fjq', 'fawk'):
        if not (tools_dir / tool).is_file():
            raise SystemExit(f'missing tool binary: {tools_dir / tool}')

    t0 = time.monotonic()
    rng = random.Random(args.seed)
    total = 0
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        work = root / 'work'
        home = root / 'home'
        work.mkdir()
        home.mkdir()
        env = make_env(home)
        total += test_fjq(tools_dir, rng, env, work, args.quick)
        total += test_fawk(tools_dir, rng, env, work, args.quick)
        total += test_fgrep(tools_dir, rng, env, work, args.quick)
        total += test_ffd(tools_dir, rng, env, work, args.quick)
        total += test_fdu(tools_dir, rng, env, work, args.quick)

    print(f'ALL REAL-WORLD + FUZZ PASSED: {total} cases (seed={args.seed}, {time.monotonic() - t0:.2f}s)')


if __name__ == '__main__':
    main()
