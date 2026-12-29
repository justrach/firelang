#!/usr/bin/env python3
"""Check how fdu reads directories on macOS, on Linux: runtime/os.c is compiled unchanged with its Darwin half, over the
stand-in for getattrlistbulk in bench/os_mac_mock.h, and fdu.fire with Dir.readbulk switched on and nothing else. Then
bench/dropin/test_fdu.py and fuzz_walk.py run on that program against GNU du, and mutants of os.c have to be noticed."""
from pathlib import Path
import argparse
import os
import platform
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SWITCH = 'def hasBulk() : bool := isMac()'
NOBODY = 65534

# what goes wrong, the text of os.c, the text instead of it
MUTATIONS = [
    ('a mount point counts as it is under the mount', 'e.of.dir.mount || ', ''),
    ('a firmlink counts as what it stands on', ' || (e.flags & SF_FIRMLINK)', ''),
    ('the error of an entry is taken for its name', '{ memcpy(&bad, p, 4); p += 4; }', '{ }'),
    ('attributes that are missing are read all the same', 'r.fileattr == nf && ', ''),

    ('no second name of a file is seen', 'dir ? 0 : e.of.file.links', '0'),
    ('sizes are rounded down to 512 bytes', '((uint64_t)alloc + 511) / 512', '(uint64_t)alloc / 1024'),
    ('the size is that of the blocks', 'size > 0 ? (uint64_t)size : 0', 'alloc > 0 ? (uint64_t)alloc : 0'),
    ('one entry fewer inside than there are', '(int64_t)e.of.dir.inside + 1', '(int64_t)e.of.dir.inside'),
    ('the name starts too early', 'p - entry + e.name.attr_dataoffset', 'p - entry + e.name.attr_dataoffset - 4'),
    ('what fstatat had to say is lost', 'count += (uint64_t)pack_stat_rec(dst, fd, entry + at, (uint64_t)n)', 'count += 0'),
    ('only the first record of a call', 'i < nent && end - cur >= 4', 'i < 1 && nent && end - cur >= 4'),
    ('an error is the end', 'if (nent < 0) { err = map_errno(errno, BASIC_ERRORS); break; }', 'if (nent < 0) break;'),
]


def compile_fire(work, name, source):
    target = {'x86_64': '--linux-x64', 'aarch64': '--linux-arm64'}[platform.machine()]
    done = subprocess.run([str(ROOT / '.fire-build/firec'), target], input=source.encode(), capture_output=True)
    if done.returncode or not done.stdout.startswith(b'\x7fELF'): raise SystemExit(f'check_bulk: {name} does not compile: {done.stdout[-500:]!r} {done.stderr[-500:]!r}')
    (work / f'{name}.o').write_bytes(done.stdout)


def compile_fdu(work):
    """fdu.fire as an object file, with the switch on."""
    source = (ROOT / 'examples/tools/pure/fdu.fire').read_text()
    if source.count(SWITCH) != 1: raise SystemExit(f'check_bulk: fdu.fire has no line {SWITCH!r}')
    compile_fire(work, 'fdu', source.replace(SWITCH, SWITCH.replace('isMac()', 'true')))
    (work / 'include/sys').mkdir(parents=True)
    shutil.copy(ROOT / 'bench/os_mac_mock.h', work / 'include/sys/attr.h')
    # Darwin's enum vtagtype from <sys/vnode.h>, used by both the encoder and the runtime.
    (work / 'include/sys/vnode.h').write_text('#pragma once\nenum vtagtype { VT_CIFS = 23, VT_APFS = 25 };\n')


def link_program(work, name, exe):
    subprocess.run([shutil.which('cc') or 'gcc', '-O2', str(work / f'{name}.o'), str(work / 'os.o'), str(ROOT / 'runtime/heap.c'), '-pthread', '-o', str(exe)], check=True)


def link(work, runtime, exe, *flags):
    (work / 'os.c').write_text(runtime)
    subprocess.run([shutil.which('cc') or 'gcc', '-std=c11', '-O2', *flags, '-U__linux__', '-D__APPLE__', f'-I{work}/include', f'-I{ROOT}/runtime',
                    '-c', str(work / 'os.c'), '-o', str(work / 'os.o')], check=True)
    link_program(work, 'fdu', exe)


def check_directory_hints(work, fdu, du):
    """An unsupported count and a known empty directory must have distinct packed sizes."""
    compile_fire(work, 'hint', '''
def openHere() : u64 uses [Io] :=
  try Io.open(lit("."), Io.O_RDONLY + Io.O_DIRECTORY, 0)
  catch Io.Missing then 0 catch Io.Denied then 0 catch Io.Invalid then 0 catch Io.Failure then 0

def readHint(fd: u64, dst: MutByteBuf) : u64 uses [Dir] :=
  try Dir.readbulk(fd, dst) catch Io.Invalid then 0 catch Io.Failure then 0

def main() : u64 uses [Cli, Io, Dir] :=
  let fd := openHere();
  if fd = 0 then 10 else
  let b := byteBuf(0);
  let n := readHint(fd, mutBuf(b));
  let closed := try Io.close(fd) catch Io.Invalid then 1 catch Io.Failure then 1;
  let answer := if n != 1 || closed != 0 || byteBufLen(b) != 72 then 11
                else if byteBufGet64(b, 0) != 4 || byteBufGet64(b, 1) != 16877 then 12
                else if byteBufGet64(b, 5) > 2 then 13 else byteBufGet64(b, 5);
  let dropped := byteBufDrop(b);
  answer
''')
    exe = work / 'hint'
    link_program(work, 'hint', exe)
    tree = work / 'counts'
    child = tree / 'child'
    child.mkdir(parents=True)
    child.chmod(0o755)  # Directory mode 040755 must survive a fallback to fstatat.

    def check(case, expected):
        got = subprocess.run([exe], cwd=tree, env={'FIRE_MOCK_BULK_HINT': case}, capture_output=True, timeout=30)
        if (got.returncode, got.stdout, got.stderr) != (expected, b'', b''):
            raise SystemExit(f'FAIL: {case} directory hint, expected {expected}, got {got}')

        # Run the real consumer on the same tree. Even if the mock reports
        # zero children, an untrusted count must not hide the nested file.
        args = ['--inodes', '-a', 'counts']
        env = {'LC_ALL': 'C', 'FIRE_MOCK_BULK_HINT': case}
        ref = subprocess.run([du, *args], cwd=work, env=env, capture_output=True, check=True, timeout=30)
        for j in ('1', '4'):
            result = subprocess.run([fdu, '-j', j, *args], cwd=work, env=env, capture_output=True, timeout=30)
            if (result.returncode, result.stdout, result.stderr) != (ref.returncode, ref.stdout, ref.stderr):
                raise SystemExit(f'FAIL: {case} directory traversal with {j} workers, {result!r} vs {ref!r}')

    check('apfs', 1)
    (child / 'file').touch()
    check('apfs', 2)
    for case in ('smb', 'dataless', 'synthetic', 'root0', 'root1', 'root2', 'no-tag'):
        check(case, 0)


def make_tree(top):
    """Enough inodes in a row for each of the strange records, and a directory that others may not search."""
    for i in range(40):
        d = top / f'd{i}'
        d.mkdir(parents=True)
        for k in range(i % 5 * 9): (d / f'{"n" * (k * 7 % 90)}{k}').write_bytes(b'x' * (k * 700))
        (d / 'link').symlink_to('x' * (i + 1))
        os.mkfifo(d / 'pipe')
        if i: os.link(top / f'd{i // 2}/link', d / 'again', follow_symlinks=False)
    for i in range(1500): (top / 'wide' / f'e{i}').mkdir(parents=True)
    # A call of the stand-in gives 168 of these at most, so somewhere the last is alone. Go on until the directory
    # is one that mock_record in os_mac_mock.h says everything about.
    for n in range(166, 171):
        for k in range(99):
            d = top / f'some{n}-{k}'
            d.mkdir()
            for i in range(n): (d / f'{i:03}').touch()
            if d.stat().st_ino % 13 > 3: break
    (top / 'no-search').mkdir()
    for name in ('a', 'b', 'c'): (top / 'no-search' / name).write_text(name)
    # A non-root runner owns this directory. It must be able to list the
    # names but unable to stat them, just like nobody when run as root.
    os.chmod(top / 'no-search', 0o444)


def differs(exe, du, top):
    """The first command for which this fdu is not du, or None."""
    who = {'user': NOBODY, 'group': NOBODY, 'extra_groups': []} if os.geteuid() == 0 else {}
    def run(*command):
        done = subprocess.run(list(map(str, command)), cwd=top, capture_output=True, env={'LC_ALL': 'C'}, timeout=60, **who)
        name = os.fsencode(command[0]) + b': '
        return done.returncode, done.stdout.split(b'\n'), [line.removeprefix(name).removeprefix(b'fdu: ') for line in done.stderr.split(b'\n')]
    for args in (['-k'], ['-ka'], ['-b'], ['-bax'], ['--inodes'], ['-ksl'], ['-kS', '--exclude=n*'], ['-kx', '/dev']):
        for j in '1', '4':
            # What is in /dev can change between two runs.
            for _ in range(5):
                want, got, again = run(du, *args), run(exe, '-j', j, *args), run(du, *args)
                if got in (want, again): break
                if want == again:
                    return f'fdu -j{j} {" ".join(args)}: exit {got[0]} for {want[0]}, missing {[x for x in want[1] if x not in got[1]][:4]}, too many {[x for x in got[1] if x not in want[1]][:4]}, {got[2][:4]} for {want[2][:4]}'
    return None


def check_bulk_denial(exe, du, work):
    """Before iteration, fall back to names. After a batch, preserve its sum and report the error."""
    tree = work / 'batch'
    tree.mkdir()
    (tree / 'item').write_bytes(b'x')
    env = {'LC_ALL': 'C'}
    # The root has no entry-count hint, so the second call would read EOF. Its one
    # entry was either summed or filtered. Neither case left a record in the arena.
    for args in (['--inodes', 'batch'], ['--inodes', '--exclude=item', 'batch']):
        ref = subprocess.run([du, *args], cwd=work, env=env, capture_output=True, check=True, timeout=30)
        for call in ('1', '2'):
            # GNU du supplies the complete listing only. The injected fault is specific
            # to the simulated bulk reader, so its expected status and diagnostic are explicit.
            want = (0, ref.stdout, b'') if call == '1' else (
                1, ref.stdout, b"fdu: cannot read directory 'batch': Permission denied\n")
            for j in ('1', '4'):
                got = subprocess.run([exe, '-j', j, *args], cwd=work, capture_output=True, timeout=30,
                                     env={**env, 'FIRE_MOCK_BULK_DENY_CALL': call})
                if (got.returncode, got.stdout, got.stderr) != want:
                    raise SystemExit(f'FAIL: bulk denial on call {call}, expected {want!r}, got {got!r}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--keep', type=Path, help='only build that fdu, into this file')
    args = parser.parse_args()
    # Catch stale or ambiguous mutations even on hosts that cannot run the
    # simulator. Each mutant must alter exactly the intended expression.
    runtime = (ROOT / 'runtime/os.c').read_text()
    for what, old, new in MUTATIONS:
        hits = runtime.count(old)
        if hits != 1 or old == new:
            raise SystemExit(f'FAIL: {what}: expected one change in os.c, found {hits} sites for {old!r}')
    if not sys.platform.startswith('linux') or platform.machine() not in ('x86_64', 'aarch64'):
        return print('SKIP: check_bulk.py stands in for macOS on Linux; on macOS test_fdu.py has the real thing')
    du = shutil.which('du')
    if b'GNU coreutils' not in subprocess.run([du, '--version'], capture_output=True).stdout: return print('SKIP: check_bulk.py needs GNU du')
    with tempfile.TemporaryDirectory(prefix='fire-bulk-') as td:
        work = Path(td)
        os.chmod(work, 0o755)
        compile_fdu(work)
        if args.keep: return link(work, runtime, args.keep)
        exe, top = work / 'fdu', work / 'tree'
        link(work, runtime, exe, '-Wall', '-Wextra', '-Werror')
        check_directory_hints(work, exe, du)
        check_bulk_denial(exe, du, work)
        make_tree(top)
        wrong = differs(exe, du, top)
        if wrong: raise SystemExit(f'FAIL: {wrong}')
        for what, old, new in MUTATIONS:
            link(work, runtime.replace(old, new), work / 'mutant', '-w')
            if not differs(work / 'mutant', du, top): raise SystemExit(f'FAIL: not noticed: {what}')
        # Darwin returns bulk entries in directory order. GNU du reorders large
        # directories by inode on ext4, but preserves directory order on tmpfs
        # unless following links. Use the same tmpfs tree for both programs.
        # The native Linux suite still checks the host filesystem's ordering.
        env = os.environ.copy()
        if (os.path.ismount('/dev/shm') and os.access('/dev/shm', os.W_OK)
                and shutil.disk_usage('/dev/shm').free >= 256 * 1024 * 1024):
            env['TMPDIR'] = '/dev/shm'
        print(f"Forced Darwin bulk comparison fixtures in {env.get('TMPDIR', tempfile.gettempdir())}", flush=True)
        subprocess.run([sys.executable, '-B', 'bench/dropin/test_fdu.py', str(exe), '--bulk'], cwd=ROOT, env=env, check=True)
        subprocess.run([sys.executable, '-B', 'bench/dropin/fuzz_walk.py', str(exe), '--trees', '150'], cwd=ROOT, check=True)
    print(f'PASS: simulated Darwin Dir.readbulk on Linux, {len(MUTATIONS)} mutants of os.c noticed')


if __name__ == '__main__':
    main()
