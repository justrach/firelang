"""Local resident choices. A profile can name only an enumerated compiler setting."""
import fcntl
from hashlib import sha256
import itertools
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
PROFILE = '.fire-build/resident-profile'
THRESHOLDS = (4, 16, 32, 128, 256)
SETTINGS = {}
for emit, scan, jobs, threshold in itertools.product((False, True), (False, True), range(17), (0, *THRESHOLDS)):
    parts = ('emit' if emit else '', 'scan' if scan else '', f'j{jobs}' if jobs else '', f'm{threshold}' if threshold else '')
    SETTINGS['-'.join(filter(None, parts)) or 'default'] = (emit, scan, jobs, threshold)


def overlay(name, dest, root=ROOT):
    """Prepare trusted source overrides for the same shaker in search and normal use."""
    if name not in SETTINGS:
        raise ValueError('unknown resident setting')
    emit, scan, _, threshold = SETTINGS[name]
    for feature, enabled in (('emit', emit), ('scan', scan)):
        if enabled:
            shutil.copyfile(root / f'bench/resident_variants/{feature}.fire', dest / f'tune_{feature}.fire')
    if threshold:
        lines = (root / 'bootstrap/proof.fire').read_bytes().splitlines()
        line, = (s for s in lines if s.startswith(b'def smDe('))
        if line.count(b'ce(165)<64||') != 1:
            raise ValueError('unexpected proof worker threshold')
        (dest / 'tune_m.fire').write_bytes(line.replace(b'ce(165)<64||', f'ce(165)<{threshold}||'.encode()) + b'\n')


def cpu_count():
    # firec loads this module with python -I. Match that process even if
    # the invoking interpreter has a PYTHON_CPU_COUNT override.
    if hasattr(os, 'sched_getaffinity'):
        return len(os.sched_getaffinity(0))
    return os.sysconf('SC_NPROCESSORS_ONLN')


def signature(root=ROOT):
    """Fingerprint the machine, compiler inputs and actual solver, independent of checkout path."""
    solver = subprocess.check_output(
        ['/bin/sh', '-c', '. ./bootstrap/build-cache.sh; cache_solver "$(uname -s)" "$PWD/.fire-build/firec"'],
        cwd=root, timeout=10, text=True).strip()
    if not solver or not Path(solver).is_absolute():
        raise RuntimeError('cannot identify resident solver')
    digest = sha256(repr((os.uname(), cpu_count())).encode())
    files = ['fire', 'firec', '.fire-build/firec', 'bootstrap/build-live.sh', 'bootstrap/build-cache.sh',
             'bootstrap/proofcache.c', 'bootstrap/try/shake.awk', 'bootstrap/link.sh',
             'bench/resident_profile.py', 'bench/resident_variants/emit.fire', 'bench/resident_variants/scan.fire',
             'std/std.fire']
    for glob in ('bootstrap/*.fire', 'bootstrap/live/*.fire', 'bootstrap/live/*.c',
                 'bootstrap/live/*.h', 'bootstrap/live/driver.py'):
        files.extend(sorted(str(path.relative_to(root)) for path in root.glob(glob)))
    for name in files:
        digest.update(os.fsencode(name) + b'\0' + sha256((root / name).read_bytes()).digest())
    digest.update(sha256(Path(solver).read_bytes()).digest())
    return digest.hexdigest()


def receipt(name, fingerprint):
    checksum = sha256((name + '\n' + fingerprint).encode()).hexdigest()
    return f'{name}\n{checksum}\n'.encode()


def trusted(directory):
    s = directory.lstat()
    return stat.S_ISDIR(s.st_mode) and s.st_uid == os.getuid() and not s.st_mode & 0o022


def load(root=ROOT):
    profile = root / PROFILE
    try:
        if not trusted(profile.parent):
            return 'default'
        with open(profile, 'rb', opener=lambda n, f: os.open(n, f | os.O_NOFOLLOW | os.O_NONBLOCK)) as stream:
            s = os.fstat(stream.fileno())
            if not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid() or s.st_mode & 0o077 or s.st_nlink != 1:
                return 'default'
            data = stream.read(128)
        name = data.partition(b'\n')[0].decode('ascii')
        if name in SETTINGS and data == receipt(name, signature(root)):
            return name
    except (OSError, RuntimeError, subprocess.SubprocessError, UnicodeError):
        pass
    return 'default'


def install(name, expected, fingerprint, root=ROOT):
    """Publish a verified update only if the measured incumbent is still current."""
    if name not in SETTINGS or expected not in SETTINGS:
        raise ValueError('unknown resident setting')
    path = root / PROFILE
    if not trusted(path.parent):
        raise RuntimeError('untrusted compiler directory')
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        if load(root) != expected or signature(root) != fingerprint:
            raise RuntimeError('resident setting or toolchain changed during search')
        if name == 'default':
            path.unlink(missing_ok=True)
            return
        with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
            staged = Path(tmp) / 'profile'
            with staged.open('xb') as stream:
                os.fchmod(stream.fileno(), 0o600)
                stream.write(receipt(name, fingerprint))
            os.replace(staged, path)
    finally:
        os.close(directory)


if __name__ == '__main__':
    current = load()
    if len(sys.argv) == 1:
        print(current + ':' + str(SETTINGS[current][2]))
    elif len(sys.argv) == 3 and current == sys.argv[1] and current != 'default':
        overlay(current, Path(sys.argv[2]))
    else:
        raise SystemExit('fire: resident setting changed before build')
