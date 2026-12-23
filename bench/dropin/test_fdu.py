"""Strict differential conformance suite for fdu (drop-in replacement for du)."""
import argparse
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile


LINE_RE = re.compile(rb'^\d+\t.+\n$')
# GNU du prints the unit after each size when the block size is a bare suffix.
UNIT_LINE_RE = re.compile(rb'^\d+(?:k|[KMGTPE](?:i?B)?|kB)\t.+\n$')

# Block-size environments. GNU and BSD du disagree on almost all of them, so each
# is compared with the reference on this host. BSD du warns about values that it
# rejects, so only values that both accept are run against it.
SIZE_ENVS = [
    {'POSIXLY_CORRECT': '1'},
    {'POSIXLY_CORRECT': ''},
    {'BLOCKSIZE': '512'},
    {'BLOCKSIZE': '1024'},
    {'BLOCKSIZE': '4096'},
    {'BLOCKSIZE': '1000'},
    {'BLOCKSIZE': '1K'},
    {'BLOCKSIZE': '3k'},
    {'BLOCKSIZE': '1M'},
    {'BLOCKSIZE': '1G'},
    {'BLOCKSIZE': '2048', 'POSIXLY_CORRECT': '1'},
    {'BLOCKSIZE': '4096', 'BLOCK_SIZE': '512'},
    {'BLOCKSIZE': '4096', 'BLOCK_SIZE': '2048', 'DU_BLOCK_SIZE': '8192'},
]
GNU_SIZE_ENVS = [
    {'BLOCKSIZE': value} for value in (
        '', '0', '1', '3', '-5', '+7', ' 9', '010', '0x10', '1KB', '1KiB', '2MiB', '5kx',
        'K', 'KB', 'KiB', 'k', 'M', 'mB', 'G', 'junk', 'e', '7Q0', '18446744073709551615', '99999999999999999999', '1Z', "'1024",
    )
] + [
    {'DU_BLOCK_SIZE': 'junk', 'BLOCK_SIZE': '512'},
    {'DU_BLOCK_SIZE': '', 'BLOCKSIZE': '4096', 'POSIXLY_CORRECT': '1'},
]


def resolve_bin(arg):
    path = Path(arg)
    if path.exists() or os.sep in arg:
        return path.resolve()
    found = shutil.which(arg)
    if not found:
        raise SystemExit(f'candidate binary not found: {arg}')
    return Path(found).resolve()


def find_ref_du():
    for name in ('/usr/bin/du', 'du'):
        found = shutil.which(name)
        if found:
            return Path(found).resolve()
    raise SystemExit('reference du binary not found')


def find_gnu_du(ref_du):
    gdu = shutil.which('gdu')
    if gdu:
        return Path(gdu).resolve()
    probe = subprocess.run([str(ref_du), '--version'], capture_output=True)
    if probe.returncode == 0 and b'GNU coreutils' in probe.stdout:
        return ref_du
    return None


def is_bsd_stock_du(candidate):
    stock = Path('/usr/bin/du')
    if sys.platform != 'darwin' or not stock.exists():
        return False
    return os.path.samefile(candidate, stock)


def make_env(empty_home):
    return {
        'PATH': '/usr/bin:/bin:/opt/homebrew/bin',
        'HOME': str(empty_home),
        'XDG_CONFIG_HOME': str(empty_home),
        'LC_ALL': 'C',
        'LANG': 'C',
    }


def dir_apparent_bytes(st):
    """GNU du counts no apparent bytes for a directory itself since coreutils 9.2.

    fdu follows that on Linux; elsewhere it keeps adding the directory's st_size.
    """
    return 0 if sys.platform.startswith('linux') else st.st_size


def run_tool(binary, args, cwd, env):
    return subprocess.run(
        [str(binary), *args],
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=30,
    )


def apparent_du_oracle(cwd, args):
    """`du -b` oracle: st_size for files and symlinks, dir_apparent_bytes, hardlink dedup."""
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
    if summarize:
        max_depth = 0

    seen_inodes = set()
    lines = []
    grand_total = 0

    def walk(fs_path, disp_path, depth):
        st = os.lstat(fs_path)
        if stat.S_ISDIR(st.st_mode):
            subtotal = dir_apparent_bytes(st)
            with os.scandir(fs_path) as it:
                entries = sorted(it, key=lambda e: e.name)
            for entry in entries:
                child_disp = f'{disp_path}/{entry.name}' if disp_path != '.' else f'./{entry.name}'
                subtotal += walk(Path(entry.path), child_disp, depth + 1)
            if max_depth is None or depth <= max_depth:
                lines.append(f'{subtotal}\t{disp_path}\n'.encode())
            return subtotal
        inode = (st.st_dev, st.st_ino)
        if inode in seen_inodes:
            return 0
        seen_inodes.add(inode)
        size = st.st_size
        if emit_all and (max_depth is None or depth <= max_depth):
            lines.append(f'{size}\t{disp_path}\n'.encode())
        elif depth == 0:
            lines.append(f'{size}\t{disp_path}\n'.encode())
        return size

    for raw_arg in paths:
        target = cwd / raw_arg
        grand_total += walk(target, raw_arg, 0)
    if total:
        lines.append(f'{grand_total}\ttotal\n'.encode())
    return b''.join(lines)


def build_fixtures(root):
    (root / 'empty_dir').mkdir()

    tree = root / 'tree'
    tree.mkdir()
    (tree / 'small.txt').write_bytes(b'hello world!\n')
    (tree / 'exact4k.bin').write_bytes(b'A' * 4096)
    (tree / 'medium.bin').write_bytes(b'B' * 5000)
    (tree / 'zero.bin').write_bytes(b'')
    (tree / '.hidden').write_bytes(b'H' * 250)

    sub1 = tree / 'sub1'
    (sub1 / 'deep').mkdir(parents=True)
    (sub1 / 'a.dat').write_bytes(b'a' * 123)
    (sub1 / 'deep' / 'b.dat').write_bytes(b'b' * 9000)

    sub2 = tree / 'sub2'
    (sub2 / '.dotdir').mkdir(parents=True)
    (sub2 / '.dotdir' / 'c.dat').write_bytes(b'c' * 700)

    os.symlink('medium.bin', tree / 'sym_file')
    os.symlink('sub1', tree / 'sym_dir')
    os.symlink('does_not_exist_target', tree / 'broken_sym')

    hl_a = root / 'hl_a'
    hl_b = root / 'hl_b'
    hl_same = root / 'hl_same'
    hl_a.mkdir()
    hl_b.mkdir()
    hl_same.mkdir()
    (hl_a / 'shared.bin').write_bytes(b'S' * 6000)
    os.link(hl_a / 'shared.bin', hl_b / 'shared_link.bin')
    (hl_b / 'own.bin').write_bytes(b'O' * 300)
    (hl_same / 'one.bin').write_bytes(b'X' * 7000)
    os.link(hl_same / 'one.bin', hl_same / 'two.bin')


def verify_tab_lines(data, label, unit_suffix=False):
    if not data:
        return
    for line in data.splitlines(keepends=True):
        if not LINE_RE.match(line) and not (unit_suffix and UNIT_LINE_RE.match(line)):
            raise AssertionError(f'{label}: expected <size>\\t<path>\\n, got line {line!r}')


def compare_outputs(cand_out, ref_out, sort_mode, label):
    # Accept a unit suffix only where the reference prints one.
    verify_tab_lines(cand_out, label, any(UNIT_LINE_RE.match(line) for line in ref_out.splitlines(keepends=True)))
    if sort_mode == 'exact':
        if cand_out != ref_out:
            raise AssertionError(f'{label}: stdout mismatch\nexpected={ref_out!r}\ngot     ={cand_out!r}')
        return
    if sort_mode == 'sorted':
        if sorted(cand_out.splitlines(keepends=True)) != sorted(ref_out.splitlines(keepends=True)):
            raise AssertionError(f'{label}: sorted lines mismatch\nexpected={ref_out!r}\ngot     ={cand_out!r}')
        return
    if sort_mode == 'sorted-then-total':
        c_lines = cand_out.splitlines(keepends=True)
        r_lines = ref_out.splitlines(keepends=True)
        if not c_lines or not r_lines or c_lines[-1] != r_lines[-1] or not c_lines[-1].endswith(b'\ttotal\n'):
            raise AssertionError(f'{label}: total line mismatch\nexpected={r_lines[-1:]!r}\ngot     ={c_lines[-1:]!r}')
        if sorted(c_lines[:-1]) != sorted(r_lines[:-1]):
            raise AssertionError(f'{label}: body lines mismatch\nexpected={ref_out!r}\ngot     ={cand_out!r}')
        return
    raise ValueError(f'unknown sort_mode: {sort_mode}')


def run_suite(candidate):
    ref_du = find_ref_du()
    gnu_du = find_gnu_du(ref_du)
    bsd_stock = is_bsd_stock_du(candidate)

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        work = root / 'work'
        home = root / 'home'
        work.mkdir()
        home.mkdir()
        build_fixtures(work)
        env = make_env(home)

        posix_cases = [
            ('default tree', ['tree'], work, 'sorted'),
            ('default cwd', [], work / 'hl_a', 'sorted'),
            ('-s tree', ['-s', 'tree'], work, 'exact'),
            ('-s empty_dir', ['-s', 'empty_dir'], work, 'exact'),
            ('-s zero file', ['-s', 'tree/zero.bin'], work, 'exact'),
            ('-k tree', ['-k', 'tree'], work, 'sorted'),
            ('-s -k tree', ['-s', '-k', 'tree'], work, 'exact'),
            ('-a tree', ['-a', 'tree'], work, 'sorted'),
            ('-a -k tree', ['-a', '-k', 'tree'], work, 'sorted'),
            ('-c tree', ['-c', 'tree'], work, 'sorted-then-total'),
            ('-s -c multi', ['-s', '-c', 'tree', 'empty_dir'], work, 'exact'),
            ('-c -k hardlink dirs', ['-c', '-k', 'hl_a', 'hl_b'], work, 'exact'),
            ('-d 0 tree', ['-d', '0', 'tree'], work, 'exact'),
            ('-d 1 tree', ['-d', '1', 'tree'], work, 'sorted'),
            ('-d 2 tree', ['-d', '2', 'tree'], work, 'sorted'),
            ('-d 1 -c tree', ['-d', '1', '-c', 'tree'], work, 'sorted-then-total'),
            ('multi-path args', ['-s', 'tree', 'empty_dir', 'tree/small.txt'], work, 'exact'),
            ('hardlink dedup dir order ab', ['-s', 'hl_a', 'hl_b'], work, 'exact'),
            ('hardlink dedup dir order ba', ['-s', 'hl_b', 'hl_a'], work, 'exact'),
            ('hardlink dedup same dir', ['-s', 'hl_same'], work, 'exact'),
            ('hardlink dedup file args', ['-s', 'hl_a/shared.bin', 'hl_b/shared_link.bin'], work, 'exact'),
            ('symlink dir not followed', ['-s', 'tree/sym_dir'], work, 'exact'),
            ('symlink file not followed', ['-s', 'tree/sym_file'], work, 'exact'),
            ('broken symlink ok', ['-s', 'tree/broken_sym'], work, 'exact'),
        ]

        passed = 0

        def check_case(ref_bin, label, args, cwd, sort_mode, extra=None):
            case_env = {**env, **(extra or {})}
            ref = run_tool(ref_bin, args, cwd, case_env)
            if ref.returncode != 0 or ref.stderr:
                raise RuntimeError(f'reference du failed on {label}: rc={ref.returncode} err={ref.stderr!r}')
            cand = run_tool(candidate, args, cwd, case_env)
            if cand.returncode != 0 or cand.stderr:
                raise AssertionError(f'{label}: expected rc=0, empty stderr; got rc={cand.returncode}, err={cand.stderr!r}')
            compare_outputs(cand.stdout, ref.stdout, sort_mode, label)

        for label, args, cwd, sort_mode in posix_cases:
            check_case(ref_du, label, args, cwd, sort_mode)
            passed += 1

        # The environment changes the unit of a plain run, never that of -k.
        gnu_ref = gnu_du is not None and ref_du == gnu_du
        for extra in SIZE_ENVS + (GNU_SIZE_ENVS if gnu_ref else []):
            for args, sort_mode in ((['tree'], 'sorted'), (['-s', '-c', 'tree', 'hl_a'], 'exact'), (['-k', 'tree'], 'sorted')):
                check_case(ref_du, f'env {extra} {args}', args, work, sort_mode, extra)
                passed += 1
        if gnu_ref:
            gnu_cases = [
                ('--apparent-size -a tree', ['--apparent-size', '-a', 'tree'], 'sorted'),
                ('--apparent-size -k tree', ['--apparent-size', '-k', 'tree'], 'sorted'),
                ('-b -k tree', ['-b', '-k', 'tree'], 'sorted'),
                ('-k -b tree', ['-k', '-b', 'tree'], 'sorted'),
                ('subtree after tree', ['tree', 'tree/sub1'], 'sorted'),
                ('subtree before tree', ['tree/sub1', 'tree'], 'sorted'),
                ('same file twice', ['-c', 'tree/small.txt', 'tree/small.txt'], 'exact'),
            ]
            for label, args, sort_mode in gnu_cases:
                for extra in ({}, {'BLOCKSIZE': '1000'}, {'BLOCK_SIZE': 'KiB'}):
                    check_case(ref_du, f'{label} {extra}', args, work, sort_mode, extra)
                    passed += 1

        error_cases = [
            ('missing path', ['does_not_exist'], work, False),
            ('partial missing path', ['-s', 'tree', 'does_not_exist', 'empty_dir'], work, True),
            ('invalid flag', ['--nonexistent-du-flag-xyz', 'tree'], work, False),
        ]
        for label, args, cwd, allow_partial in error_cases:
            ref = run_tool(ref_du, args, cwd, env)
            cand = run_tool(candidate, args, cwd, env)
            if ref.returncode <= 0 or cand.returncode <= 0:
                raise AssertionError(f'{label}: expected rc > 0, got ref={ref.returncode}, cand={cand.returncode}')
            if not cand.stderr:
                raise AssertionError(f'{label}: expected non-empty stderr on error')
            if allow_partial:
                compare_outputs(cand.stdout, ref.stdout, 'exact', label)
            elif cand.stdout:
                raise AssertionError(f'{label}: expected empty stdout on error, got {cand.stdout!r}')
            passed += 1

        b_cases = [
            ('-b tree default walk', ['-b', 'tree'], work, 'sorted'),
            ('-b -s tree', ['-b', '-s', 'tree'], work, 'exact'),
            ('-b -a tree', ['-b', '-a', 'tree'], work, 'sorted'),
            ('-b -s hardlink ab', ['-b', '-s', 'hl_a', 'hl_b'], work, 'exact'),
            ('-b -s hardlink ba', ['-b', '-s', 'hl_b', 'hl_a'], work, 'exact'),
            ('-b -s hardlink same', ['-b', '-s', 'hl_same'], work, 'exact'),
            ('-b -a sub1', ['-b', '-a', 'tree/sub1'], work, 'sorted'),
            ('-b -d 1 tree', ['-b', '-d', '1', 'tree'], work, 'sorted'),
            ('-b -s -c multi', ['-b', '-s', '-c', 'hl_a', 'hl_b', 'tree/sym_dir'], work, 'exact'),
        ]

        # Validate Python apparent-bytes oracle against exact invariants even when skipped for BSD du.
        oracle_ab = apparent_du_oracle(work, ['-b', '-s', 'hl_a', 'hl_b'])
        oracle_ba = apparent_du_oracle(work, ['-b', '-s', 'hl_b', 'hl_a'])
        ab_map = {p: int(sz) for sz, p in (ln.split('\t') for ln in oracle_ab.decode().splitlines())}
        ba_map = {p: int(sz) for sz, p in (ln.split('\t') for ln in oracle_ba.decode().splitlines())}
        own = {d: dir_apparent_bytes(os.lstat(work / d)) for d in ('hl_a', 'hl_b', 'hl_same')}
        assert ab_map['hl_a'] == own['hl_a'] + 6000
        assert ab_map['hl_b'] == own['hl_b'] + 300
        assert ba_map['hl_b'] == own['hl_b'] + 6000 + 300
        assert ba_map['hl_a'] == own['hl_a']
        oracle_same = apparent_du_oracle(work, ['-b', '-s', 'hl_same'])
        assert oracle_same == f"{own['hl_same'] + 7000}\thl_same\n".encode()
        oracle_sym = apparent_du_oracle(work, ['-b', '-s', 'tree/sym_dir'])
        assert oracle_sym == f"{os.lstat(work / 'tree/sym_dir').st_size}\ttree/sym_dir\n".encode()

        if bsd_stock and gnu_du is None:
            print(f'NOTE: candidate is macOS stock /usr/bin/du (lacks GNU -b); skipped {len(b_cases)} GNU -b cases '
                  '(enforced via Python GNU-du -b oracle for fdu and all other candidates).')
        else:
            for label, args, cwd, sort_mode in b_cases:
                if gnu_du is not None:
                    ref = run_tool(gnu_du, args, cwd, env)
                    if ref.returncode != 0 or ref.stderr:
                        raise RuntimeError(f'reference gdu failed on {label}: rc={ref.returncode} err={ref.stderr!r}')
                    expected_out = ref.stdout
                else:
                    expected_out = apparent_du_oracle(cwd, args)
                cand = run_tool(candidate, args, cwd, env)
                if cand.returncode != 0 or cand.stderr:
                    raise AssertionError(f'{label}: expected rc=0, empty stderr; got rc={cand.returncode}, err={cand.stderr!r}')
                compare_outputs(cand.stdout, expected_out, sort_mode, label)
                passed += 1

    print(f'test_fdu: {passed}/{passed} checks passed for {candidate}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('candidate', help='Path or name of candidate du/fdu binary')
    args = parser.parse_args()
    run_suite(resolve_bin(args.candidate))


if __name__ == '__main__':
    main()
