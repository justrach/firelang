"""Strict differential conformance suite for fdu (drop-in replacement for du)."""
import argparse
import errno
import os
from pathlib import Path
import random
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading

from test_fgrep import is_emulated


LIMIT = 30  # seconds for one run; an emulator on a busy machine can need more
LINE_RE = re.compile(rb'^\d+\t.+\n$')
WHY = {os.strerror(n).encode() for n in errno.errorcode}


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


def find_mac_du():
    return Path('/usr/bin/du') if sys.platform == 'darwin' else None


# What fdu has to do on macOS: what /usr/bin/du does with every command line that one takes, and what GNU du does with
# the others. /usr/bin/du ends with 64 if it does not take one, and so does fdu if GNU du does not take it either. The
# one exception is -B, by which /usr/bin/du means something else.
def reference(args, mac, gnu, run):
    """The status, stdout and stderr to compare with, or None if there is no GNU du and it takes one. `run` gives
    those of one of the two; `mac` is None on other systems."""
    ref = run(mac) if mac else None
    if ref and not any(os.fsencode(arg)[:2] == b'-B' for arg in args):
        if ref[0] != 64:
            return ref
    if not gnu:
        return None
    code, out, err = run(gnu)
    if ref and ref[0] == 64 and code == 1 and (b"--help' for more" in err or b' argument ' in err):
        return ref
    return code, out, err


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


def run_tool(binary, args, cwd, env, stdin=b'', user=None):
    return subprocess.run(
        [str(binary), *args],
        cwd=cwd,
        env=env,
        input=stdin,
        capture_output=True,
        timeout=LIMIT,
        user=user,
        group=user,
        extra_groups=None if user is None else [],
    )


def apparent_du_oracle(cwd, args):
    """GNU `du -b` where it is not installed: st_size of regular files and symlinks only (a
    directory adds nothing of its own, as in coreutils 9.4), each hard-linked file once."""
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
            subtotal = 0
            with os.scandir(fs_path) as it:
                entries = list(it)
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

    # Names linked at several levels: which one gets the size depends on the traversal order.
    hl_deep = root / 'hl_deep'
    (hl_deep / 'x' / 'y').mkdir(parents=True)
    (hl_deep / 'z').mkdir()
    for i in range(12):
        (hl_deep / f'f{i}').write_bytes(b'L' * (4096 * (i + 1)))
        os.link(hl_deep / f'f{i}', hl_deep / 'x' / f'g{i}')
        os.link(hl_deep / f'f{i}', hl_deep / 'x' / 'y' / f'h{i}')
        os.link(hl_deep / f'f{i}', hl_deep / 'z' / f'k{i}')

    links = root / 'links'
    (links / 'a' / 'b').mkdir(parents=True)
    (links / 'a' / 'b' / 'data').write_bytes(b'D' * 10000)
    os.symlink('../..', links / 'a' / 'b' / 'up')
    os.symlink('.', links / 'a' / 'self')
    os.symlink('a/b/data', links / 'to_file')
    os.symlink('../tree', links / 'to_tree')
    os.symlink('../empty_dir', links / 'to_empty')
    os.symlink('round', links / 'round')

    odd = root / 'odd names'
    odd.mkdir()
    for name in ('sp ace', 'new\nline', '-dash', '[b]', 'back\\slash', 'caf\xe9', '...', '.x'):
        (odd / name).write_bytes(b'o' * 77)

    (root / 'patterns').write_bytes(b'*.bin  \n\nsub1\n')
    (root / 'list0').write_bytes(b'tree/sub1\0hl_a\0tree\0')


# Every GNU option fdu has, run on each of GNU_ROOTS. Units are explicit because the macOS
# default differs from GNU's; the plain default is compared with the host's own du above.
GNU_FLAGS = [
    ['-k'], ['-k', '-a'], ['-k', '-c'], ['-k', '-s'], ['-k', '-S'], ['-k', '-S', '-a'], ['-k', '-l'],
    ['-k', '-l', '-a'], ['-k', '-x'], ['-k', '-P'], ['-k', '-D'], ['-k', '-H'], ['-k', '-0'], ['-k', '-0', '-a'],
    ['-k', '--total'], ['-k', '--all'], ['-k', '--summarize'], ['-k', '--separate-dirs'],
    ['-k', '--count-links'], ['-k', '--one-file-system'], ['-k', '--null'], ['-k', '--no-dereference'],
    ['-k', '-L'], ['-k', '-L', '-a'], ['-k', '-L', '-l'], ['-k', '--dereference', '-c'],
    ['-m'], ['-m', '-a'], ['-h'], ['-h', '-a'], ['-h', '-a', '-l'], ['--si', '-a'], ['--human-readable'],
    ['-b'], ['-b', '-a'], ['--bytes', '-c'], ['--apparent-size', '-k', '-a'], ['--apparent-size', '-h', '-a'],
    ['--inodes'], ['--inodes', '-a'], ['--inodes', '-S'], ['--inodes', '-c', '-h'], ['--inodes', '-b'],
    ['--inodes', '-BkB'], ['--inodes', '-a', '-BMiB'], ['--inodes', '-BM'],
    ['-B', '1'], ['-B1000'], ['-B', '1K', '-a'], ['-BK'], ['-BM', '-a'], ['-BMB'], ['-BkB'], ['-BKiB'], ['-Bk'],
    ['-B', '3KB'], ['-B', '0x400'], ['-B', '02000'], ['-B', 'human-readable', '-a'], ['-B', 'si', '-a'],
    ['--block-size=G'], ['--block-size=512', '-a'], ['--block-size', '100'],
    ['-hk', '-a'], ['-kh', '-a'], ['-hb'], ['-kb'],
    ['-k', '-d0'], ['-k', '-d', '1'], ['-k', '-d1', '-a'], ['-k', '--max-depth=1'], ['-k', '--max-depth', '2'],
    ['-k', '-d', '-1'], ['-kad-2'], ['-k', '-d', ' +1'], ['-k', '-d', '-0'], ['-k', '-d', '-0x1'], ['-k', '-d', '9223372036854775807'], ['-k', '-d', '-1', '-d', '1'],
    ['-k', '-t', '10K'], ['-m', '-t', '10K'], ['-ht', '5000'], ['-k', '-a', '-t', '10KB'], ['-k', '-t', '-10K'], ['-k', '-a', '-t4097'], ['-k', '-a', '--threshold=12KB'],
    ['-k', '-a', '--threshold=-4096'], ['-k', '-a', '-t', '0'], ['-k', '-a', '--th=12KB'], ['-k', '-a', '--thr', '12KB'],
    ['-k', '-a', '--exclude=*.bin'], ['-k', '-a', '--exclude', 'sub1'], ['-k', '-a', '--exclude=tree/sub1'],
    ['-k', '-a', '--exclude=sub1/deep'], ['-k', '-a', '--exclude=*/deep/*'], ['-k', '-a', '--exclude=[a-m]*'],
    ['-k', '-a', '--exclude=[!a-z]*'], ['-k', '-a', '--exclude=[[:digit:][:upper:]]*'], ['-k', '-a', '--exclude=?ub[12]'],
    ['-k', '-a', '--exclude=\\[b\\]'], ['-k', '-a', '--exclude=['], ['-k', '-a', '--exclude=[]b]*'],
    ['-k', '-a', '--exclude=**a**'], ['-k', '-a', '--exclude=*'], ['-k', '-a', '--exclude=.*', '--exclude=f1*'],
    ['-k', '-a', '-X', 'patterns'], ['-k', '-a', '--exclude-from=patterns'], ['-k', '-a', '--exclude=tree'],
    # Text before, between and after wildcards, no text at all, and a last backslash that escapes nothing.
    ['-k', '-a', '--exclude=sub1*'], ['-k', '-a', '--exclude=s*b*1'], ['-k', '-a', '--exclude=*b1/d*p'], ['-k', '-a', '--exclude=t*/*.bin'],
    ['-k', '-a', '--exclude='], ['-k', '-a', '--exclude=*/'], ['-k', '-a', '--exclude=sub1\\'], ['-k', '-a', '--exclude=*1\\'],
    ['-k', '-a', '--exclude=\\sub1'],
    # Names in brackets as glibc reads them: one that does not exist makes the whole pattern match nothing.
    ['-k', '-a', '--exclude=[[.s.]]*'], ['-k', '-a', '--exclude=[[=s=]x]*'], ['-k', '-a', '--exclude=[[.su.]]*'], ['-k', '-a', '--exclude=[s[.su.]]*'],
    ['-k', '-a', '--exclude=[[:none:]s]*'], ['-k', '-a', '--exclude=[s[:none:]]*'], ['-k', '-a', '--exclude=[[.a.]-[.m.]]*'], ['-k', '-a', '--exclude=[a-[.m.]]*'],
    ['-k', '-a', '--exclude=[[.s.]-]*'], ['-k', '-a', '--exclude=[![.x.]]*'], ['-k', '-a', '--exclude=[[.s'], ['-k', '-a', '--exclude=[[=s]*'], ['-k', '-a', '--exclude=[s[=]*'],
    # Patterns that the name alone decides, together with some that need the path.
    ['-k', '-a', '--exclude=*.bin', '--exclude=sub1/deep'], ['-k', '-a', '--exclude=tree/s*1', '--exclude=f*', '--exclude=[a-c]*'],
    ['-k', '-a', '--exclude=sub1\\/deep'], ['-k', '-a', '--exclude=sub1[/]deep'], ['-k', '-a', '--exclude=tree[!a]sub1', '--exclude=deep'],
    ['-k', '--exclude=sub1?deep', '--exclude=sub2'], ['-s', '-k', '--exclude=*b1', '--exclude=t*/*.bin'], ['-k', '-a', '-x', '--exclude=*/deep', '--exclude=*1'],
    ['-kac'], ['-ksc'], ['-kS', '-c'], ['--app', '-k'], ['--sum', '-k'], ['--sep', '-k'],
]
GNU_ROOTS = [
    ['tree'], ['hl_deep'], ['hl_a', 'hl_b'], ['tree/sub1', 'tree', 'tree/sub1/deep'], ['hl_deep/x', 'hl_deep'],
    ['hl_deep/f3', 'hl_deep', 'hl_deep/z/k3'], ['tree/', 'tree//'], ['links'], ['links/to_tree', 'tree'],
    ['./odd names'], ['empty_dir'], ['empty_dir//', 'hl_a/'], ['links/to_empty/'], ['tree/small.txt', 'tree/small.txt'],
]
# Exit status and stdout only: the messages differ in the program name and some details.
GNU_ERRORS = [
    ['-s', '-a', 'tree'], ['-s', '-d', '1', 'tree'], ['-dx', 'tree'], ['-d', '1K', 'tree'], ['-d'], ['--max-depth'],
    ['-s', '-d', '-1', 'tree'], ['-d', '- 1', 'tree'], ['-d', '-', 'tree'], ['-d', '-1 ', 'tree'], ['-d', '08', 'tree'], ['-d', '9223372036854775808', 'tree'], ['-d', '-9223372036854775809', 'tree'],
    ['-t', '-0', 'tree'], ['-t', 'x', 'tree'], ['-t', '1Y', 'tree'], ['-B', 'foo', 'tree'], ['-B0', 'tree'],
    ['-B', '99999999Y', 'tree'], ['--s', 'tree'], ['--total=3', 'tree'], ['-q', 'tree'], ['--exclude'],
    ['-B1Y', 'tree'], ['-B', '1X', 'tree'], ['-B2147483648Y', 'tree'], ['--block-size=1Y', 'tree'],
    ['-X', 'no_such_file', 'tree'], ['--files0-from=list0', 'tree'], ['--files0-from=no_such_file'], ['-X', 'tree', 'tree'], ['--files0-from=tree'],
    ['-kD', 'tree/broken_sym'], ['-kL', 'tree/broken_sym', 'hl_a'], ['-kaL', 'tree'], ['-k', '', 'hl_a'],
    ['-k', 'tree/small.txt/', 'tree/small.txt/x', 'hl_a'], ['-k', 'n' * 300, 'hl_a'], ['-kD', 'links/round', 'hl_a'], ['-kL', 'links/round'],
    ['-k', 'nope', 'hl_a', 'nope2'],
    # A link to a directory above it, between things that are fine.
    ['-kL', 'links/a'], ['-kaL', 'tree/sub1', 'links/a', 'tree'], ['-hcL', 'hl_a', 'links/a/b/up'], ['-ksL', 'links/a/b'], ['-kLS', 'links/a'],
]
# How GNU du picks a unit when no option does. Linux only: fdu reads /proc/self/environ.
UNIT_ENVIRONMENTS = [
    {}, {'POSIXLY_CORRECT': '1'}, {'POSIXLY_CORRECT': ''}, {'DU_BLOCK_SIZE': '1'}, {'BLOCK_SIZE': 'human-readable'},
    {'BLOCKSIZE': '512'}, {'BLOCKSIZE': 'junk'}, {'BLOCKSIZE': 'junk', 'POSIXLY_CORRECT': '1'},
    {'DU_BLOCK_SIZE': 'junk', 'BLOCK_SIZE': '1'}, {'DU_BLOCK_SIZE': 'M', 'BLOCK_SIZE': '1'},
    {'BLOCK_SIZE': '1K', 'POSIXLY_CORRECT': '1'}, {'NOT_BLOCK_SIZE': '1'},
]


def reasons(err):
    """Why things could not be read, in the words of the system: '' where du has none. The rest of a message is the
    program's own affair."""
    said = [(text, text.rstrip().rsplit(b': ', 1)[-1]) for text in re.split(rb'(?:^|\n)[^\n ]*du: ', err)]
    return sorted(why if why in WHY else b'' for text, why in said if why in WHY or text.startswith(b'cannot access '))


def run_gnu_cases(candidate, gnu_du, mac_du, work, env, bulk=False):
    """Every option on every root, against GNU du and on macOS the du there. On Linux both list a
    directory in readdir order, so the output has to match line for line, including which name of a
    hard-linked file gets its size. All cases that differ are reported."""
    exact = sys.platform.startswith('linux')
    wrong, left_out = [], []

    def check(args, cwd=work, more_env=None, stdin=b'', out_only=False, user=None, exe=candidate):
        e = {**env, **(more_env or {})}
        ran = []

        def run(du):
            ran.append(du)
            done = run_tool(du, args, cwd, e, stdin, user)
            return done.returncode, done.stdout, done.stderr

        ref = reference(args, mac_du, gnu_du, run)
        if ref is None:
            left_out.append(args)
            return 0
        code, b, err = ref
        cand = run_tool(exe, args, cwd, e, stdin, user)
        a = cand.stdout
        expected = f'expected as {ran[-1]} {code} {b[-2000:]!r} {err[-2000:]!r}\ngot {cand.returncode} {a[-2000:]!r} {cand.stderr[-2000:]!r}'
        same = (cand.returncode, bool(cand.stderr), reasons(cand.stderr)) == (code, bool(err), reasons(err))
        if not same or a != b:
            wrong.append(f'{args} {more_env or ""}: {expected}')
        return 1

    def finish(passed):
        if left_out:
            print(f'NOTE: no GNU du here (brew install coreutils); left out {len(left_out)} cases that /usr/bin/du does not take')
        if wrong:
            raise AssertionError('\n'.join(wrong[:60]) + f'\n{len(wrong)} of {passed} cases differ')
        return passed

    passed = 0
    for flags in GNU_FLAGS:
        for roots in GNU_ROOTS:
            passed += check([*flags, *roots])
    for args in GNU_ERRORS:
        passed += check(args)
    # On Darwin GNU du can consume the inner ] as the end of the set,
    # leaving a literal ] (or x]) to match. Exercise both outcomes with
    # filenames that actually contain these suffixes. glibc parses the
    # collating symbols and equivalence classes as nested items.
    # Use two roots so the pattern never excludes both before looking at the files.
    for root_name in ('q', 'x'):
        brackets = work.parent / root_name
        brackets.mkdir()
        for name in ('s', 's]', 'sx]', 'm', 'm]', 'a', 'x', 'x]', '[]', '.]', '=]', '9]'):
            (brackets / name).write_bytes(b'x')
    for pattern in ('[[.s.]]*', '[[=s=]x]*', '[![.x.]]*', '[a-[.m.]]*', '[[.a.]-[.m.]]*',
                    '[s[.su.]]*', '[[:digit:]]*', '[s[=x=]]*'):
        passed += check(['-ka', '--exclude=' + pattern, 'q', 'x'], cwd=work.parent)
    passed += check(['-k', '--files0-from=list0'])
    # Duplicate and overlapping roots count every name with -l, including hard
    # links in several directories. Also check a final root without a terminator.
    overlap = b'hl_deep/x\0hl_deep\0hl_deep/x/y\0hl_deep/x'
    passed += check(['-k', '-l', '-s', '-c', '--files0-from=-'], stdin=overlap)
    passed += check(['--inodes', '--count-links', '-d', '1', '--files0-from=-'], stdin=overlap)
    passed += check(['-b', '-l', '-D', 'tree/sym_dir', 'tree/sub1', 'tree/sym_dir'])
    passed += check(['-b', '-L', '-l', 'links/a', 'tree/sym_dir', 'tree/sub1'])
    passed += check(['-k', '-s', '--files0-from=-'], stdin=b'hl_a\0tree\0hl_a')
    passed += check(['-k', '-a', '-X', '-', 'tree'], stdin=b'*.dat\nsmall*')
    passed += check(['-k', '--', 'tree'])
    passed += check(['tree', '-k', '-a'])
    passed += check(['-k', '--all', 'tree', '--total'])
    passed += denied_cases(candidate, work, check)
    if mac_du:
        # Around where -h and --si drop the decimal place or take the next unit.
        sizes = work.parent / 'sizes'
        sizes.mkdir()
        for blocks in (2, 244, 245, 2427, 2430, 2441, 2535, 2550):
            (sizes / str(blocks)).write_bytes(bytes(blocks * 4096))
        # That du counts an operand each time, so a hundred of the largest come to just below a gigabyte.
        for args in (['-h', '-a', 'sizes'], ['--si', '-a', 'sizes'], ['-h', '-a', '-S', 'sizes'], ['--si', '-c', *['sizes/2441'] * 100]):
            passed += check(args, cwd=work.parent)
        shutil.rmtree(sizes)
        # Links that lead back up, with nothing before them that ends the run as well.
        cycle = work.parent / 'cycle'
        (cycle / 'below').mkdir(parents=True)
        (cycle / 'file').write_bytes(bytes(9000))
        for name, target in (('self', '.'), ('below/up', '..')):
            (cycle / name).symlink_to(target)
            for args in (['-k', '-L', 'cycle'], ['-k', '-a', '-L', 'cycle/file', 'cycle/below', 'cycle'], ['-k', '-L', '-S', 'cycle']):
                passed += check(args, cwd=work.parent)
            (cycle / name).unlink()
        shutil.rmtree(cycle)
        # Other filesystems are mounted in there. The second place is for a run on Linux with --mac-du.
        for place, inside in (('/System/Volumes', '/System/Volumes/Data'), ('/dev', '/dev/shm')):
            if os.path.ismount(inside):
                for args in (['-k', '-x', place], ['-k', '-a', '-x', place], ['-k', '-x', '-L', place], ['-k', '-S', '-x', place]):
                    passed += check(args)
    if not exact or mac_du:
        return finish(passed)

    # The Darwin short form is still an invalid option to GNU du.
    for args in (['-A', 'tree'], ['-kAs', 'tree'], ['-A', '--apparent-size', 'tree'],
                 ['-I', 'build', 'tree'], ['-aI*.o', 'tree']):
        passed += check(args)
    for extra in UNIT_ENVIRONMENTS:
        for args in (['tree'], ['-a', 'tree'], ['-k', 'tree'], ['--apparent-size', '-a', 'tree'], ['--inodes', 'tree']):
            passed += check(args, more_env=extra)
    for args in (['tree', '-a'], ['-a', '--', 'tree', '-k'], ['-a', '--exclude=[^s]*', 'tree/sub1'], ['-a', '--exclude=[!s]*', 'tree/sub1']):
        passed += check(args, more_env={'POSIXLY_CORRECT': '1'})

    # Above 10,000 entries GNU du goes by inode, unless the filesystem is tmpfs or a network one.
    large = work.parent / 'large'
    large.mkdir()
    last = None  # The first entry is a regular file. Links reuse the latest one.
    for i in range(10100):
        name = large / f'{i * 7919 % 10007:05d}{i}'
        if i % 101 == 5:
            name.mkdir()
        elif i % 10 == 7:
            os.link(last, name)
        else:
            name.write_bytes(b'l' * (i % 3))
            last = name
    for args in (['-k', '-a', 'large'], ['-k', 'large'], ['-k', '-a', '-L', '--exclude=*3', 'large']):
        passed += check(args, cwd=work.parent)

    # Output that cannot be written.
    for args in (['tree'], ['-a', 'large'], ['--version'], ['nope']):
        for redirect in ('> /dev/full', '>&-'):
            codes = [subprocess.run(['sh', '-c', f'exec "$0" "$@" {redirect}', str(tool), *args], cwd=work.parent, env=env, stderr=subprocess.DEVNULL).returncode
                     for tool in (gnu_du, candidate)]
            if codes[0] != codes[1]:
                raise AssertionError(f'{args!r} {redirect}: exit {codes[1]}, expected {codes[0]}')
            passed += 1

    # Paths longer than PATH_MAX: both open directories relative to their parents.
    deep = work.parent / 'deep'
    here = os.open('.', os.O_RDONLY)
    try:
        deep.mkdir()
        os.chdir(deep)
        for level in range(130):
            name = f'{level:03d}' + 'x' * 97
            os.mkdir(name)
            os.chdir(name)
            Path('f').write_bytes(b'z' * (level * 50))
    finally:
        os.fchdir(here)
        os.close(here)
    passed += check(['-k', 'deep'], cwd=work.parent)
    passed += check(['-k', '-a', '-c', 'deep/'], cwd=work.parent)

    return finish(passed)


def denied_cases(candidate, work, check):
    """A directory without search permission, one without read permission. Root ignores both."""
    passed = 0
    denied = work.parent / 'denied'
    for name in ('no_read', 'no_search', 'fine'):
        (denied / name / 'sub').mkdir(parents=True)
        (denied / name / 'file').write_bytes(b'p' * 5000)
    exe = work.parent / 'candidate'
    shutil.copy(candidate, exe)
    for path in (work.parent, exe):
        path.chmod(0o755)
    (denied / 'no_read').chmod(0o311)
    (denied / 'no_search').chmod(0o644)
    try:
        user = 65534 if os.geteuid() == 0 else None
        for args in (['-k', 'denied'], ['-k', '-a', 'denied'], ['-s', '-k', 'denied/no_read', 'denied/no_search'], ['-b', 'denied'], ['-k', '-L', 'denied']):
            passed += check(args, cwd=work.parent, user=user, exe=exe)
    finally:
        for name in ('no_read', 'no_search'):
            (denied / name).chmod(0o755)
    return passed


# Thread counts must not show. None stands for the default, which depends on the machine.
THREADS = ['1', '2', '3', '4', '8', '0', None]
THREAD_CASES = [
    ['-k', 'many'], ['-s', '-k', 'many'], ['-k', '-a', 'many'], ['-k', '-d', '2', 'many'], ['-k', '-d', '3', '-a', 'many'],
    ['-k', '-S', 'many'], ['-k', '-S', '-d', '1', 'many'], ['-k', '-l', 'many'], ['-k', '-x', 'many'], ['-b', '-a', 'many'],
    ['--inodes', 'many'], ['--inodes', '-s', 'many'], ['-k', '-t', '20K', 'many'], ['-k', '-0', 'many/'],
    ['-k', '--exclude=d*7', 'many'], ['-s', '-k', '--exclude=many/d?', 'many'], ['-k', '-a', '--exclude=f*', 'many'],
    ['-k', '-L', 'many'], ['-k', '-L', '-a', 'many'], ['-s', '-k', '-L', 'many'], ['-k', '-L', '-x', 'many'],
    ['-k', '-L', '-d', '2', 'many'], ['-k', '-D', 'many/loop0', 'many'], ['-k', '-c', 'many', 'many/d1', 'many'],
    ['-k', '-l', 'many', 'many'], ['-k', 'nope', 'many/d2', 'pairs', 'many/d2/nope', 'many'],
    ['-k', 'pairs'], ['-s', '-k', 'pairs'], ['-k', 'pairs/a', 'pairs', 'pairs/b'],
    ['-b', '-l', 'pairs'], ['--inodes', '-l', 'pairs/a', 'pairs', 'pairs/b'],
    ['-b', '-l', '--exclude=d*7', 'many'], ['-b', '-s', '-c', 'many'],
    ['-k', 'flat'], ['-s', '-k', 'flat'], ['-k', '-a', 'flat'], ['-k', '-d', '1', 'flat'], ['-k', '-a', '-L', 'flat'],
    ['-k', '-d', '1', 'flat//'],
    ['-k', '-a', '-x', 'many'], ['-k', '-a', '-t', '9K', 'many'], ['-k', '-a', '-t', '-9K', 'flat'], ['-h', '-a', '-0', 'many'],
    ['-k', '-a', '-l', 'many'], ['-k', '-a', 'many/d1', 'many', 'pairs'], ['-k', '-a', '--exclude=f?', 'flat', 'many'],
    ['-k', '-x', '--exclude=many/*/*/*/d*', 'many'], ['-k', '-a', '-d', '1', 'flat', 'flat'],
    ['-k', '--exclude=*9', 'flat'], ['-k', 'flat', 'pairs', 'many'], ['-k', '-a', 'flat/sub7', 'flat'],
    ['-k', '--files0-from=roots0'], ['-s', '-k', '--files0-from=roots0'],
    ['-k', '-l', '-s', '-c', '--files0-from=roots0'], ['-b', '-L', '-l', 'twice', 'twice/k2/in'],
    ['-k', 'crowd'], ['-s', '-k', 'crowd'], ['-k', '-a', 'crowd'], ['-k', '-S', '-d', '1', 'crowd', 'many'],
    ['-k', '-a', '-x', '--exclude=*3', 'crowd'], ['-k', 'crowd/09574', 'crowd'], ['-k', '-a', '-l', 'pairs', 'crowd', 'crowd'],
    ['-k', '-L', 'crowd'], ['-k', '-a', '-L', 'crowd', 'pairs'], ['-k', '-a', '-L', '--exclude=f', 'crowd/', 'many'],
    ['-k', '-L', 'none//', 'none/', 'pairs/a/', 'none'], ['-k', '-a', '-L', '--exclude=f', 'flat/sub7/below//', 'none//'],
    ['-c', *['pairs/a/f', 'none'] * 12000],
    ['-s', '-k', 'rooms'], ['-k', '-d', '1', 'rooms'], ['-k', '-d', '2', 'rooms', 'pairs'], ['-k', '-d', '4', 'rooms'], ['-b', '-d', '3', '-S', 'rooms'], ['-k', 'rooms'],
    # What is left out depends on the name by which the walk comes to a directory first.
    ['-k', '-L', '--exclude=l*/x1', 'twice'], ['-k', '-L', '-a', '--exclude=d*/x1', 'twice'], ['-s', '-k', '-L', '--exclude=l?/x*/f', 'twice'],
    ['-k', '-L', '-a', '--exclude=l*/d*', 'many'], ['-k', '--exclude=./twice/k*/in/d1', './twice', 'twice/k3/in', 'twice/k11'],
    ['-k', '-L', '--exclude=in/d*', 'twice/k2/in', 'twice'], ['-k', '--exclude=d*7', '--files0-from=roots0'],
]


def build_thread_fixtures(root):
    """Trees that keep several threads busy: `many` has hard links between its directories, links
    to directories above and beside them and directories that a user cannot open or search, `pairs`
    never has many directories waiting, `flat` has thousands of names in one directory, `crowd` so many
    that GNU du goes by inode, and `twice` has directories with a second name beside the first."""
    rng = random.Random(20261222)
    many = root / 'many'
    many.mkdir()
    dirs, files = [many], []
    for i in range(500):
        d = rng.choice(dirs[-80:]) / f'd{i}'
        d.mkdir()
        dirs.append(d)
        for k in range(rng.randrange(4)):
            f = d / f'f{k}'
            f.write_bytes(b'm' * rng.randrange(20000))
            files.append(f)
    for i in range(80):
        os.link(rng.choice(files), rng.choice(dirs) / f'hard{i}')
    for i in range(60):
        d = rng.choice(dirs)
        os.symlink(os.path.relpath(rng.choice(dirs), d), d / f'loop{i}' if i else many / 'loop0')
    os.symlink('nowhere', dirs[40] / 'dangling')

    def split(path, levels):
        path.mkdir()
        (path / 'f').write_bytes(b'p' * (levels * 1000))
        if levels:
            split(path / 'a', levels - 1)
            split(path / 'b', levels - 1)

    split(root / 'pairs', 8)

    flat = root / 'flat'
    flat.mkdir()
    for i in range(3000):
        (flat / f'a-rather-long-name-{i}').write_bytes(b'f' * (i % 9000))
        if i % 10 == 0:
            (flat / f'sub{i // 10}' / 'below').mkdir(parents=True)
            (flat / f'sub{i // 10}' / 'below' / 'f').write_bytes(b'f' * i)
    os.link(flat / 'a-rather-long-name-2999', flat / 'sub3' / 'hard')
    os.symlink('../many', flat / 'to_many')

    crowd = root / 'crowd'
    crowd.mkdir()
    last = None
    for i in range(10400):
        name = crowd / f'{i * 7919 % 10007:05d}{"" if i < 10007 else i}'
        if i % 40 == 5:
            name.mkdir()
            (name / 'f').write_bytes(b'c' * i)
            os.link(last, name / 'hard')
        elif i % 40 in (6, 26):
            os.symlink(('../pairs/a', '../pairs/b/a', name.name, 'nowhere')[rng.randrange(4)], name)
        elif i % 10 == 7:
            os.link(last, name)
        else:
            name.write_bytes(b'c' * rng.randrange(9000))
            last = name
    (root / 'none').mkdir()

    # Directories that are shared in parts, some levels down, where the threads add up the totals, and one
    # of so many names that they are sorted, all of them links to one file.
    for i in range(6):
        for x in ('a', 'b'):
            d = root / 'rooms' / 'east' / f'r{i}' / 'in' / x
            d.mkdir(parents=True)
            for k in range(280 + 90 * i):
                (d / f'{k * 37 % 1009:04d}').write_bytes(b'r' * (k % 7000))
            for k in range(i):
                (d / f'0{k}s' / 'in').mkdir(parents=True)
                (d / f'0{k}s' / 'in' / 'f').write_bytes(b'r' * 9000)
            (d.parent / f'{x}2').write_bytes(b'r' * 3000)
    hall = root / 'rooms' / 'east' / 'r7' / 'in' / 'hall'
    hall.mkdir(parents=True)
    for k in range(10100):
        os.link(root / 'rooms' / 'east' / 'r0' / 'in' / 'a2', hall / f'{k}')

    for k in range(20):
        for i in range(6):
            for x in (0, 1):
                d = root / 'twice' / f'k{k}' / 'in' / f'd{i}' / f'x{x}'
                (d / 'deep').mkdir(parents=True)
                (d / 'f').write_bytes(b't' * (5000 * i + 1))
                (d / 'deep' / 'g').write_bytes(b't' * 9000)
            os.symlink(f'd{i * 5 % 6}', root / 'twice' / f'k{k}' / 'in' / f'l{i}')

    roots = [os.path.relpath(d, root) for d in dirs] + ['nope', 'pairs/a', 'flat'] + ['many/d3', 'many/d4']
    (root / 'roots0').write_bytes(b''.join(os.fsencode(r) + b'\0' for r in roots))
    return dirs


def run_thread_cases(candidate, gnu_du, work, env, bulk=False):
    """The same stdout, stderr and exit status for every thread count. On Linux stdout and the
    status are those of GNU du as well."""
    passed = 0
    top = work.parent / 'threads'
    top.mkdir()
    dirs = build_thread_fixtures(top)
    exact = gnu_du is not None and sys.platform.startswith('linux')

    def check(args, user=None, exe=candidate, prefix=(), cwd=top):
        first = None
        if exact:
            ref = run_tool('/usr/bin/env', [*prefix, gnu_du, *args], cwd, env, user=user)
        for n in THREADS:
            got = run_tool('/usr/bin/env', [*prefix, exe, *([] if n is None else ['-j', n]), *args], cwd, env, user=user)
            label = f'{args} with {n or "the default number of"} threads'
            if first is None:
                first = got
            for what in ('returncode', 'stdout', 'stderr'):
                a, b = getattr(got, what), getattr(first, what)
                if a != b:
                    raise AssertionError(f'{label}: {what} differs from -j 1\nexpected={b!r}\ngot     ={a!r}')
            if exact and (got.returncode, got.stdout, reasons(got.stderr)) != (ref.returncode, ref.stdout, reasons(ref.stderr)):
                raise AssertionError(f'{label}: not like GNU du\nexpected={ref!r}\ngot     ={got!r}')
        return len(THREADS)

    for args in THREAD_CASES:
        passed += check(args)

    # Starting threads costs more than they save on a small tree. The memory they share does not
    # fit in 40 MB of address space, so this fails if they are started. An emulator would not fit either.
    if sys.platform.startswith('linux') and not is_emulated(candidate):
        for i in range(20):
            (top / 'small' / f'd{i}').mkdir(parents=True)
            (top / 'small' / f'd{i}' / 'f').write_bytes(b'x')
        limit = ('sh', '-c', 'ulimit -v 40000; exec "$@"', 'sh')
        passed += check(['-k', 'small'], prefix=limit)

    # Where to look and what to say when directories cannot be opened, searched or read.
    exe = work.parent / 'candidate'
    shutil.copy(candidate, exe)
    for path in (work.parent, exe):
        path.chmod(0o755)
    # Not the first ones: most of the tree would be out of reach.
    closed = [d for i, d in enumerate(dirs[120:]) if i % 9 == 4]
    # A user other than root has to close a directory after those in it, and open it before them.
    for i, d in reversed(list(enumerate(closed))):
        d.chmod((0o000, 0o311, 0o644)[i % 3])
    try:
        user = 65534 if os.geteuid() == 0 else None
        for args in (['-k', 'many'], ['-k', '-a', 'many'], ['-s', '-k', 'many'], ['-k', '-d', '2', 'many'], ['-k', '-x', 'many'],
                     ['-k', '-L', 'many'], ['-k', 'many/d8', 'many'], ['--inodes', 'many'], ['-k', '--exclude=d*3', 'many']):
            passed += check(args, user=user, exe=exe)
    finally:
        for d in closed:
            d.chmod(0o755)

    # More levels than open files, and paths longer than PATH_MAX.
    if (work.parent / 'deep').is_dir():
        few = ['sh', '-c', 'ulimit -n 30; exec "$@"', 'sh']
        for prefix in ([], few):
            for args in (['-k', 'deep'], ['-k', '-a', 'deep', 'threads/pairs'], ['-k', '-d', '1', 'deep']):
                passed += check(args, prefix=prefix, cwd=work.parent)

    # Many files with two names, so that all places in the set of what was seen get used.
    for i in range(24):
        links = top / f'links{i}'
        links.mkdir()
        for k in range(24):
            (links / f'a{k}').write_bytes(b'l' * 100)
            os.link(links / f'a{k}', links / f'b{k}')
        args = ['-b', '-a', links.name]
        got = run_tool(candidate, ['-j', '1', *args], top, env)
        if got.returncode or got.stdout.count(b'\n') != 25:
            raise AssertionError(f'{args}: expected 24 files and a directory, got {got.stdout!r}')
        if exact and got.stdout != run_tool(gnu_du, args, top, env).stdout:
            raise AssertionError(f'{args}: not like GNU du, got {got.stdout!r}')
        passed += 1

    # GNU du sorts a large directory in memory only with -L.
    if exact and os.path.ismount('/dev/shm') and os.access('/dev/shm', os.W_OK):
        with tempfile.TemporaryDirectory(dir='/dev/shm') as memory:
            for i in range(10100):
                name = Path(memory, f'{i * 7919 % 10007:05d}{"" if i < 10007 else i}')
                if i % 50 == 9:
                    name.symlink_to('00000')
                else:
                    name.touch()
            for args in (['-k', '-a', memory], ['-k', '-a', '-L', memory], ['-k', '-a', '-x', '--exclude=*3', memory]):
                passed += check(args)
            # Finding out where it is takes one more open file. At some of these limits there is none left
            # once the directory itself is open. GNU du gives up long before.
            nested = Path(memory, 'a/b/c/d')
            nested.mkdir(parents=True)
            for i in range(10100):
                (nested / f'{i * 7919 % 10007:05d}{"" if i < 10007 else i}').touch()
            want = run_tool(gnu_du, ['-k', '-a', 'a'], memory, env)
            for limit in range(7, 14):
                for n in ('1', '4'):
                    got = run_tool('/bin/sh', ['-c', f'ulimit -n {limit}; exec "$0" "$@"', str(candidate), '-j', n, '-k', '-a', 'a'], memory, env)
                    if (got.returncode, got.stdout, got.stderr) != (0, want.stdout, b''):
                        raise AssertionError(f'large directory in memory, {limit} open files, {n} threads: exit {got.returncode}, {got.stderr!r}, '
                                             f'{len(got.stdout)} bytes, expected {len(want.stdout)}; the order may differ')
                    passed += 1

    if exact:
        # A long list of roots. What the threads are given must not grow with it, or the time is quadratic.
        (top / 'roots1').write_bytes(b''.join(f'{"./" * (i // 6000 % 5)}pairs/{"ab"[i % 2]}/{"ab"[i // 2 % 2]}\0'.encode() for i in range(400000)))
        for extra in ([], ['--exclude=nothing']):
            runs = []
            for n in ('1', '4'):
                before = os.times()
                got = run_tool(candidate, ['-j', n, '-k', *extra, '--files0-from=roots1'], top, env)
                after = os.times()
                runs.append((got, after.children_user - before.children_user))
            if runs[0][0].returncode or (runs[0][0].stdout, runs[0][0].stderr) != (runs[1][0].stdout, runs[1][0].stderr):
                raise AssertionError(f'400,000 roots {extra}: -j 4 differs from -j 1')
            if runs[1][1] > 5 * runs[0][1] + 0.5:
                raise AssertionError(f'400,000 roots {extra}: {runs[1][1]:.2f} s of processor time with -j 4, {runs[0][1]:.2f} s with -j 1')
            passed += 1

        # A list of roots that is longer than the room the threads have for their results.
        names = [os.fsencode(os.path.relpath(d, top)) for d in dirs]
        (top / 'roots2').write_bytes(b''.join(b'./' * 1950 + names[i % len(names)] + b'\0' for i in range(20000)))
        want = run_tool(gnu_du, ['-k', '--files0-from=roots2'], top, env)
        got = run_tool(candidate, ['-j', '4', '-k', '--files0-from=roots2'], top, env)
        (top / 'roots2').unlink()
        if (got.returncode, got.stdout, got.stderr) != (0, want.stdout, b''):
            raise AssertionError(f'long list of roots: exit {got.returncode}, {got.stderr[:200]!r}, {len(got.stdout)} bytes, expected {len(want.stdout)}')
        passed += 1

    # The ways to give the number, and what is not one.
    want = run_tool(candidate, ['-k', 'many'], top, env)
    for args in (['-j2'], ['-j', '2'], ['--threads=2'], ['--threads', '2'], ['-kj3'], ['-j0'], ['-j', '999'], ['-j2', '-j', '1']):
        got = run_tool(candidate, [*args, '-k', 'many'], top, env)
        if (got.returncode, got.stdout, got.stderr) != (want.returncode, want.stdout, want.stderr):
            raise AssertionError(f'{args}: not the same as without; {got.stderr!r}')
        passed += 1
    for args in (['-j', 'x', 'many'], ['-j', '', 'many'], ['-j-1', 'many'], ['-j2x', 'many'], ['--threads=', 'many'], ['-j'], ['--threads']):
        got = run_tool(candidate, args, top, env)
        if got.returncode not in (1, 64) or got.stdout or not got.stderr:
            raise AssertionError(f'{args}: expected exit 1, or 64 as on macOS, and a message, got {got!r}')
        passed += 1

    return passed + run_mounts(candidate, gnu_du, top, env) + run_changing_tree(candidate, top, env)


def run_mounts(candidate, gnu_du, top, env):
    """Directories with a second name through a bind mount, which does not show what is mounted
    below the first one. What a worker found by one name must not be counted for the other."""
    if gnu_du is None or not sys.platform.startswith('linux'):
        return 0
    script = '''
        mount -t tmpfs none "$1" && cd "$1" && mkdir other || exit 99
        for i in $(seq 20); do
            for n in 1 2 3; do
                d=r/k$i/in/d$n x=r/k$i/in/x$n
                mkdir -p $d/m $x && mount -t tmpfs none $d/m || exit 99
                mkdir $d/m/in; head -c 20000 /dev/zero > $d/m/in/f
                mount --bind $d $x || exit 99
            done
        done
        status=0
        for args in '-L r' 'r other' '-x -L r' '-a r/k9/in/d1 r' 'r'; do
            "$3" -k $args > want
            for n in 1 2 4 4 4 8; do
                "$2" -j $n -k $args > got
                cmp want got >&2 || { echo "$args with $n threads" >&2; status=1; }
            done
        done
        exit $status'''
    where = top / 'mounts'
    where.mkdir()
    got = run_tool('/usr/bin/env', ['unshare', '-m', 'sh', '-c', script, 'sh', str(where), candidate, gnu_du], top, env)
    if got.returncode in (99, 1) and b'threads' not in got.stderr:
        print('NOTE: mounting is not allowed here; skipped the cases with mounts.')
        return 0
    if got.returncode != 0:
        raise AssertionError(f'directories with mounts below them: {got.stderr!r}')
    return 30


def run_changing_tree(candidate, top, env):
    """Directories that come and go during the walk: any count is fine, but it has to end, and
    with nothing worse than messages about what could not be found."""
    message = re.compile(rb"fdu: cannot (access|read directory) 'moving(/[^']*)?': .*")
    moving = top / 'moving'
    moving.mkdir()
    stop = threading.Event()

    def change():
        i = 0
        while not stop.is_set():
            branch = moving / f'm{i % 6}'
            shutil.rmtree(branch, ignore_errors=True)
            for a in range(8):
                for b in range(8):
                    (branch / f'x{a}' / f'y{b}').mkdir(parents=True)
                    (branch / f'x{a}' / f'y{b}' / 'f').write_bytes(b'v' * 300)
            i += 1

    thread = threading.Thread(target=change)
    thread.start()
    passed = 0
    try:
        for _ in range(15):
            for args in (['-j', '1', '-k'], ['-j', '4', '-k'], ['-j', '4', '-s', '-k'], ['-j', '8', '-k', '-a', '-L']):
                got = run_tool(candidate, [*args, 'moving'], top, env)
                lines = got.stdout.splitlines()
                odd = [m for m in got.stderr.splitlines() if not message.fullmatch(m)]
                if got.returncode != (1 if got.stderr else 0) or odd or not lines or not lines[-1].endswith(b'\tmoving'):
                    raise AssertionError(f'{args} on a changing tree: exit {got.returncode}, {odd!r}, last line {lines[-1:]!r}')
                passed += 1
    finally:
        stop.set()
        thread.join()
    return passed


def verify_tab_lines(data, label):
    if not data:
        return
    for line in data.splitlines(keepends=True):
        if not LINE_RE.match(line):
            raise AssertionError(f'{label}: expected <size>\\t<path>\\n, got line {line!r}')


def compare_outputs(cand_out, ref_out, label):
    verify_tab_lines(cand_out, label)
    if cand_out != ref_out:
        raise AssertionError(f'{label}: stdout mismatch\nexpected={ref_out!r}\ngot     ={cand_out!r}')


def resource_fork_fixture(root):
    """A resource fork adds disk blocks without changing the data length."""
    tree = root / 'forks'
    tree.mkdir()
    item = tree / 'item'
    item.write_bytes(b'hi')
    try:
        (item / '..namedfork' / 'rsrc').write_bytes(b'x' * 9216)
    except OSError as exc:
        if exc.errno not in (errno.ENOTSUP, errno.ENOTDIR):
            raise
        print('NOTE: test volume does not support resource forks')
        return False
    return True


def check_bulk_runs(candidate, ref_du, root, env):
    """Mixed retained records cross several Darwin bulk reads, preserving their order."""
    tree = root / 'runs'
    tree.mkdir()
    source = tree / 'base'
    source.write_bytes(b'q' * 7777)
    for i in range(850):
        name = tree / (f'{i:04d}' + ('n' * (i * 43 % 89)))
        if i % 11 < 4:
            name.mkdir()
            if i % 3 == 0:
                (name / 'child').write_bytes(b'r' * (20 * i))
            if i % 9 == 0:
                os.link(source, name / 'linked')
        elif i % 11 < 7:
            os.link(source, name)
        elif i % 11 == 7:
            name.symlink_to('base')
        else:
            name.write_bytes(b'u' * (i ** 2 % 11117))
    checks = 0
    for flags in ([], ['-s'], ['-k'], ['-d', '1'], ['-a'], ['-ak'], ['-al'], ['-l'],
                  ['-x'], ['-A'], ['-I', '00*'], ['-ac'], ['-I', 'base', '-a']):
        args = [*flags, 'runs']
        ref = run_tool(ref_du, args, root, env)
        if ref.returncode or ref.stderr:
            raise AssertionError(f'bulk runs {args}: Apple du failed with {ref.returncode}: {ref.stderr!r}')
        got = run_tool(candidate, args, root, env)
        if (got.returncode, got.stdout, got.stderr) != (ref.returncode, ref.stdout, ref.stderr):
            raise AssertionError(f'bulk runs {args}: expected status {ref.returncode}, {len(ref.stdout)} bytes, '
                                 f'got {got.returncode}, {len(got.stdout)} bytes, stderr {got.stderr!r}')
        checks += 1
    return checks


def run_apple_apparent_cases(candidate, ref_du, root, env):
    """Apple -A rounds objects before summing them, including directory st_size."""
    tree = root / 'apparent'
    tree.mkdir()
    (tree / 'empty').mkdir()
    for size in (0, 1, 511, 512, 513, 1025, 32769):
        with (tree / str(size)).open('wb') as f:
            f.truncate(size)
    (tree / 'sym').symlink_to('511')
    os.link(tree / '513', tree / 'hard')
    # Include more than a block of directory metadata and enough subdirectories
    # for worker scans. Keep the paths of hard links in their original order.
    for i in range(40):
        (tree / f'd{i}').mkdir()
    passed = 0
    for flags in (['-A'], ['-AA'], ['-Aac'], ['-aAk'], ['-sA'], ['-Ask'], ['-Aah'],
                  ['-Aal'], ['-ALa'], ['-Ad1'], ['-xA'], ['-A', '--si'], ['-A', '-t', '512'],
                  ['-A', '--apparent-size'], ['-bA'], ['-Ab'], ['-Asd0'], ['-Aas']):
        args = [*flags, 'apparent']
        ref = run_tool(ref_du, args, root, env)
        for workers in ([], ['-j', '1'], ['-j', '4']):
            if workers and is_bsd_stock_du(candidate):
                continue
            got = run_tool(candidate, [*workers, *args], root, env)
            if (got.returncode, got.stdout) != (ref.returncode, ref.stdout) or bool(got.stderr) != bool(ref.stderr):
                raise AssertionError(f'{workers} {args}: expected {ref!r}, got {got!r}')
            passed += 1
    return passed


def run_bsd_unicode_cases(candidate, ref_du, root, env):
    """Check native du display and threshold handling on named and walked files."""
    directory = root / 'unicode'
    directory.mkdir()
    # A child directory needs a descriptor-relative open even when the
    # native du inserts another slash after a slash-terminated operand.
    (directory / 'nested').mkdir()
    (directory / 'nested/child').write_bytes(b'child')
    names = ['unicode/café', 'unicode/東京']
    for name in names:
        (root / name).write_bytes(b'x')
    passed = 0
    for locale in ('C', 'en_US.UTF-8'):
        settings = {**env, 'LC_ALL': locale, 'LANG': locale}
        for args in (['-ka', 'unicode'], ['-ka', 'unicode/'], ['-ka', 'unicode//'],
                     ['-k', *names], ['-ka', '-t', '1M', 'unicode'], ['-k', '-t', '1M', *names]):
            ref = run_tool(ref_du, args, root, settings)
            got = run_tool(candidate, args, root, settings)
            if ref.returncode or ref.stderr or got.returncode != ref.returncode or got.stderr:
                raise AssertionError(f'{locale} {args}: expected {ref!r}, got {got!r}')
            compare_outputs(got.stdout, ref.stdout, f'{locale} {args}')
            passed += 1
    return passed


def run_bsd_ignore_cases(candidate, ref_du, root, env):
    """Native -I matches the entry name, including the last component of each operand."""
    tree = root / 'ignore'
    for name in ('sub/a', 'sub/skip/nested', 'sub/.x', 'other/skip/data', 'file.txt',
                 'file4.txt', 'filea.txt', 'a*b', 'a.b', 'other/é', 'other/ë', 'other/α', 'other/β',
                 'other/文', 'other/日', 'other/A', 'other/😀', '.hidden', 'sub/file.txt'):
        path = tree / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'x')
    args_list = [
        ['-a', '-I', 'skip', 'ignore'], ['-kaIskip', 'ignore'],
        ['-a', '-I', 'skip', '-I', '*.txt', 'ignore'], ['-a', '-I', 'sub/a', 'ignore'],
        ['-a', '-I', '*/a', 'ignore'], ['-a', '-I', '.*', 'ignore'],
        ['-a', '-I', 'file[[:digit:]].txt', 'ignore'], ['-a', '-I', 'file[!0-9].txt', 'ignore'],
        ['-a', '-I', r'a\*b', 'ignore'], ['-a', '-I', r'a\.b', 'ignore'],
        ['-a', '-I', '?', 'ignore'], ['-a', '-I', '??', 'ignore'],
        ['-a', '-I', 'sub', 'ignore/sub', 'ignore/other'], ['-a', '-I', 'sub', 'ignore/sub/'],
        ['-a', 'ignore/sub/'], ['-a', 'ignore/sub//'], ['-a', '-I', 'skip', 'ignore/sub//'],
        ['-a', '-I', '', 'ignore/sub/'], ['-s', '-I', '*', 'ignore'],
        ['-c', '-I', 'ignore', 'ignore'], ['--si', '-I', 'skip', 'ignore'],
        ['-I', '*', 'absent'], ['-I'], ['-I', 'skip', '-b', 'ignore'],
        ['--exclude=skip', '-I', 'a', 'ignore'], ['-I', 'skip', '-sd0', 'ignore'],
        ['-A', '-s', '-I', 'skip', 'ignore'], ['-AkI*.txt', 'ignore'],
        *(['-Aa', '-I', pattern, 'ignore'] for pattern in
          ('[α]', '[!é]', '[é-ë]', '[文]', '[😀]', '[a-z]', '[[:alpha:]]', '[[:print:]]')),
    ]
    passed = 0
    for locale in ('C', 'en_US.UTF-8'):
        settings = {**env, 'LC_ALL': locale, 'LANG': locale}
        for args in args_list:
            ref = run_tool(ref_du, args, root, settings)
            got = run_tool(candidate, args, root, settings)
            if (got.returncode, got.stdout, bool(got.stderr)) != (ref.returncode, ref.stdout, bool(ref.stderr)):
                raise AssertionError(f'{locale} {args}: expected {ref!r}, got {got!r}')
            passed += 1
    return passed


def run_bsd_denied_cases(candidate, ref_du, root, env):
    """macOS du diagnoses an unreadable directory but emits no line for it."""
    user = 65534 if os.geteuid() == 0 else None
    stock = is_bsd_stock_du(candidate)
    if user is not None:
        root.chmod(0o755)
        candidate = Path(shutil.copy(candidate, root / 'bsd-candidate'))
        candidate.chmod(0o755)
    tree = root / 'bsd-tree'
    denied = tree / 'denied'
    denied.mkdir(parents=True)
    tree.chmod(0o755)
    (tree / 'visible').write_bytes(b'visible')
    (denied / 'hidden').write_bytes(b'hidden')
    denied.chmod(0)
    passed = 0
    try:
        for args in (['-k', 'bsd-tree/denied'], ['-k', 'bsd-tree'], ['-s', '-k', 'bsd-tree']):
            ref = run_tool(ref_du, args, root, env, user=user)
            if not ref.returncode or not ref.stderr:
                raise AssertionError(f'{args}: permission fixture unexpectedly readable')
            for prefix in ([[]] if stock else [['-j', '1'], ['-j', '4']]):
                got = run_tool(candidate, [*prefix, *args], root, env, user=user)
                if got.returncode != ref.returncode or not got.stderr:
                    raise AssertionError(f'{args} {prefix}: expected exit {ref.returncode} and a diagnostic, got {got!r}')
                compare_outputs(got.stdout, ref.stdout, f'{args} {prefix}')
                passed += 1
    finally:
        denied.chmod(0o755)
    return passed


def run_time_cases(candidate, gnu_du, root, env, mac_du=None):
    """Compare complete rows, including NULs, embedded newlines and subsecond timestamps."""
    base = root / 'clock'
    sub = base / 'nested'
    sub.mkdir(parents=True)
    leaf = sub / 'file'
    leaf.write_bytes(b'clock')
    sibling = base / 'also'
    sibling.write_bytes(b'a second file')
    (base / 'link').symlink_to('nested/file')
    os.link(leaf, sub / 'same-inode')
    # The newest descendant wins by a fraction, even when its line is omitted.
    instant = 1709210096 * 10**9  # 2024-02-29 at 12:34:56 UTC
    for path, offset in ((leaf, 987654321), (sibling, 123456789), (base / 'link', -10**9), (sub, -2 * 10**9), (base, -3 * 10**9)):
        os.utime(path, ns=(instant - 60 * 10**9, instant + offset), follow_symlinks=False)
    cases = [
        (['--time', 'clock'], {}),
        (['--time', '-ac', '--time-style=full-iso', 'clock'], {}),
        (['--time-style', 'iso', '--time', '-bSc', 'clock'], {}),
        (['--time', '--time-style=long-iso', '-a0', 'clock'], {}),
        (['--time', '-d', '-1', '--time-style=+%s.%N', 'clock'], {}),
        (['-d', '-1', 'clock'], {}),
        (['-d', '-1', '--time', 'clock'], {}),
        (['--time', '-d', '-0', 'clock'], {}),
        (['--max-depth=-2', '-d1', 'clock'], {}),
        (['--time', '-d', '-0x1', 'clock'], {}),
        (['-k', '--max-depth=-1', 'clock'], {}),
        (['--time', '-d0', '--time-style=+%F/%R:%S.%6N', 'clock'], {}),
        (['--time', '--exclude=nested', '--time-style=+%s.%N', '-c', 'clock'], {}),
        (['--time', '--exclude=clock', '--time-style=+%s.%N', '-c', 'clock'], {}),
        (['--time', '--time-style=+%Y %b %d %r %U %W %G %V %z %Z %:z %::z %:::z %3N %10N %q %s %c %%', 'clock'], {'TZ': 'America/Los_Angeles'}),
        (['--time', '--time-style=+%a %A %B %j %F %T %z %Z', 'clock'], {'TZ': 'Asia/Kathmandu'}),
        (['--time', '--time-style=+%s:%3N:%%:%#Z:%^a:%^b:%_d:%Z', 'clock'], {}),
        (['--time', '--time-style=+%F %T %z %Z', 'clock'], {'TZ': 'EST5EDT,M3.2.0,M11.1.0'}),
        (['--time', '--time-style=+%Y%m%d-%H%M%S-%z-%Z', 'clock'], {'TZ': 'UTC0'}),
        (['--time', '--time-style=+%s.%N', '-Lac', 'clock'], {}),
        (['--time', '--time-style=+%s.%N', '--inodes', '-ac', 'clock'], {}),
        (['--time', '--time-style=+%F\n%T', 'clock'], {}),
        (['--time', '--time-style=+', 'clock'], {}),
        (['--time-style=iso', 'clock'], {}),
        (['--time-style=bogus', 'clock'], {}),
        (['--time', 'clock'], {'TIME_STYLE': 'full-iso'}),
        (['--time', 'clock'], {'TIME_STYLE': 'posix-iso'}),
        (['--time', 'clock'], {'TIME_STYLE': 'locale'}),
        (['--time', 'clock'], {'TIME_STYLE': 'posix-locale'}),
        (['--time', 'clock'], {'TIME_STYLE': '+%s\nunused'}),
        (['--time', '--time-style=iso', 'clock'], {'TIME_STYLE': 'bad'}),
        (['--time', '--time-style=iso', '--time-style=full-iso', 'clock'], {}),
        (['--time', '--time-style=bogus', 'clock'], {}),
        (['--time=mtime', 'clock'], {}),
        (['--time=', 'clock'], {}),
        (['--time=wrong', 'clock'], {}),
    ]
    # Looking at a directory can advance atime. A file's stat does not read its contents.
    cases.extend(([f'--time={mode}', '--time-style=full-iso', 'clock/nested/file'], {})
                 for mode in ('atime', 'access', 'use', 'ctime', 'status', 'a', 'st'))
    # A broad tree makes parallel replay and the serial walk visit the same records.
    wide = root / 'many-clocks'
    wide.mkdir()
    for i in range(64):
        folder = wide / str(i)
        folder.mkdir()
        file = folder / 'child'
        file.write_bytes(b'child')
        os.utime(file, ns=(instant, instant + i))
        os.utime(folder, ns=(instant, instant))
    os.utime(wide, ns=(instant, instant))
    cases.append((['--time', '--time-style=full-iso', '-ac', 'many-clocks'], {}))
    old = root / 'pre-epoch'
    old.mkdir()
    early = old / 'midnight'
    early.touch()
    for path in (old, early):
        os.utime(path, ns=(-10**9, -10**9))
    cases.append((['--time', '--time-style=+%F %T %s %-N %e %k %l %c', '-ac', 'pre-epoch'], {}))
    passed = 0
    stock = os.path.samefile(candidate, gnu_du)
    for args, more in cases:
        e = {**env, 'TZ': 'UTC', **more}
        # Plain short options use the system du on macOS. The long options
        # here (--time, --time-style, --max-depth) are GNU-only.
        native = mac_du and not any(arg.startswith('--') for arg in args)
        ref = run_tool(mac_du if native else gnu_du, args, root, e)
        for prefix in ([[]] if stock else [[], ['-j', '1'], ['-j', '4']]):
            got = run_tool(candidate, [*prefix, *args], root, e)
            if (got.returncode, got.stdout, bool(got.stderr)) != (ref.returncode, ref.stdout, bool(ref.stderr)):
                raise AssertionError(f'{args} {more} {prefix}: expected {ref!r}, got {got!r}')
            passed += 1
    return passed


def run_suite(candidate, bulk=False, mac_du=None):
    global LIMIT
    if is_emulated(candidate):
        LIMIT = 150
    ref_du = find_ref_du()
    gnu_du = find_gnu_du(ref_du)
    mac_du = mac_du or find_mac_du()
    ref_du = mac_du or ref_du
    wrong = None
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
            ('default tree', ['tree'], work),
            ('default cwd', [], work / 'hl_a'),
            ('-s tree', ['-s', 'tree'], work),
            ('-s empty_dir', ['-s', 'empty_dir'], work),
            ('-s zero file', ['-s', 'tree/zero.bin'], work),
            ('-k tree', ['-k', 'tree'], work),
            ('-s -k tree', ['-s', '-k', 'tree'], work),
            ('-a tree', ['-a', 'tree'], work),
            ('-a -k tree', ['-a', '-k', 'tree'], work),
            ('-c tree', ['-c', 'tree'], work),
            ('-s -c multi', ['-s', '-c', 'tree', 'empty_dir'], work),
            ('-c -k hardlink dirs', ['-c', '-k', 'hl_a', 'hl_b'], work),
            ('-d 0 tree', ['-d', '0', 'tree'], work),
            ('-d 1 tree', ['-d', '1', 'tree'], work),
            ('-d 2 tree', ['-d', '2', 'tree'], work),
            ('-d 1 -c tree', ['-d', '1', '-c', 'tree'], work),
            ('multi-path args', ['-s', 'tree', 'empty_dir', 'tree/small.txt'], work),
            ('hardlink dedup dir order ab', ['-s', 'hl_a', 'hl_b'], work),
            ('hardlink dedup dir order ba', ['-s', 'hl_b', 'hl_a'], work),
            ('hardlink dedup same dir', ['-s', 'hl_same'], work),
            ('hardlink dedup file args', ['-s', 'hl_a/shared.bin', 'hl_b/shared_link.bin'], work),
            ('symlink dir not followed', ['-s', 'tree/sym_dir'], work),
            ('symlink file not followed', ['-s', 'tree/sym_file'], work),
            ('broken symlink ok', ['-s', 'tree/broken_sym'], work),
        ]

        passed = 0
        forks = sys.platform == 'darwin' and resource_fork_fixture(work)
        if forks:
            posix_cases += [
                ('allocated blocks with resource fork', ['-ak', 'forks'], work),
                ('Apple apparent size with resource fork', ['-Aak', 'forks'], work),
            ]
        if sys.platform == 'darwin':
            passed += run_bsd_ignore_cases(candidate, ref_du, root, env)
            passed += run_bsd_denied_cases(candidate, ref_du, root, env)
            passed += run_bsd_unicode_cases(candidate, ref_du, root, env)
            passed += run_apple_apparent_cases(candidate, ref_du, root, env)
            passed += check_bulk_runs(candidate, ref_du, root, env)
        for label, args, cwd in posix_cases:
            ref = run_tool(ref_du, args, cwd, env)
            if ref.returncode != 0 or ref.stderr:
                raise RuntimeError(f'reference du failed on {label}: rc={ref.returncode} err={ref.stderr!r}')
            cand = run_tool(candidate, args, cwd, env)
            if cand.returncode != 0 or cand.stderr:
                raise AssertionError(f'{label}: expected rc=0, empty stderr; got rc={cand.returncode}, err={cand.stderr!r}')
            compare_outputs(cand.stdout, ref.stdout, label)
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
                compare_outputs(cand.stdout, ref.stdout, label)
            elif cand.stdout:
                raise AssertionError(f'{label}: expected empty stdout on error, got {cand.stdout!r}')
            passed += 1

        # `-b` is GNU only.
        b_cases = [
            ('-b tree default walk', ['-b', 'tree'], work),
            ('-b -s tree', ['-b', '-s', 'tree'], work),
            ('-b -a tree', ['-b', '-a', 'tree'], work),
            ('-b -s hardlink ab', ['-b', '-s', 'hl_a', 'hl_b'], work),
            ('-b -s hardlink ba', ['-b', '-s', 'hl_b', 'hl_a'], work),
            ('-b -s hardlink same', ['-b', '-s', 'hl_same'], work),
            ('-b -a sub1', ['-b', '-a', 'tree/sub1'], work),
            ('-b -d 1 tree', ['-b', '-d', '1', 'tree'], work),
            ('-b -s -c multi', ['-b', '-s', '-c', 'hl_a', 'hl_b', 'tree/sym_dir'], work),
        ]
        if forks:
            b_cases += [
                ('-b direct stat with resource fork', ['-b', 'forks/item'], work),
                ('-b bulk stat with resource fork', ['-b', '-a', 'forks'], work),
                ('-b subtotal with resource fork', ['-b', '-s', 'forks'], work),
            ]

        # Validate Python apparent-bytes oracle against exact invariants even when skipped for BSD du.
        oracle_ab = apparent_du_oracle(work, ['-b', '-s', 'hl_a', 'hl_b'])
        oracle_ba = apparent_du_oracle(work, ['-b', '-s', 'hl_b', 'hl_a'])
        ab_map = {p: int(sz) for sz, p in (ln.split('\t') for ln in oracle_ab.decode().splitlines())}
        ba_map = {p: int(sz) for sz, p in (ln.split('\t') for ln in oracle_ba.decode().splitlines())}
        assert ab_map == {'hl_a': 6000, 'hl_b': 300}
        assert ba_map == {'hl_b': 6000 + 300, 'hl_a': 0}
        oracle_same = apparent_du_oracle(work, ['-b', '-s', 'hl_same'])
        assert oracle_same == b'7000\thl_same\n'
        oracle_sym = apparent_du_oracle(work, ['-b', '-s', 'tree/sym_dir'])
        assert oracle_sym == f"{os.lstat(work / 'tree/sym_dir').st_size}\ttree/sym_dir\n".encode()

        if bsd_stock and gnu_du is None:
            print(f'NOTE: candidate is macOS stock /usr/bin/du (lacks GNU -b); skipped {len(b_cases)} GNU -b cases '
                  '(enforced via Python GNU-du -b oracle for fdu and all other candidates).')
        else:
            for label, args, cwd in b_cases:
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
                compare_outputs(cand.stdout, expected_out, label)
                passed += 1

        if gnu_du is not None and not bsd_stock:
            passed += run_time_cases(candidate, gnu_du, root, env, mac_du)

        if (gnu_du is not None or mac_du) and not bsd_stock:
            try:
                passed += run_gnu_cases(candidate, gnu_du, mac_du, work, env, bulk)
            except AssertionError as error:
                wrong = error

        if any(ref is not None and os.path.samefile(candidate, ref) for ref in (ref_du, gnu_du)):
            print('NOTE: the reference du has no -j; skipped the thread cases.')
        else:
            passed += run_thread_cases(candidate, None if mac_du else gnu_du, work, env, bulk)
        if wrong:
            raise wrong

    print(f'test_fdu: {passed}/{passed} checks passed for {candidate}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('candidate', help='Path or name of candidate du/fdu binary')
    parser.add_argument('--bulk', action='store_true', help='the program is that of bench/check_bulk.py, which as on macOS never goes by inode')
    parser.add_argument('--mac-du', type=Path, help='the du of macOS, to compare with it on another system')
    args = parser.parse_args()
    run_suite(resolve_bin(args.candidate), args.bulk, args.mac_du)


if __name__ == '__main__':
    main()
