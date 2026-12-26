"""Local resident choices. A profile can name only an enumerated compiler setting."""
from collections.abc import Mapping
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
LIVE_FEATURES = ('solver', 'proofs', 'link', 'keys', 'slice', 'share', 'terms', 'reparse', 'quick', 'fastlink', 'batch', 'bind', 'overlap', 'owner', 'sites', 'ahead', 'queue', 'witness', 'edges')
FEATURES = ('emit', 'scan', 'names', 'span', *LIVE_FEATURES, 'tokens', 'front', 'arena')


def settings():
    # Profiles never contain paths, source text, arbitrary environment
    # values or linker arguments.
    for flags in itertools.product((False, True), repeat=len(FEATURES)):
        for jobs in range(17):
            for threshold in (0, *THRESHOLDS):
                yield setting_name(flags, jobs, threshold), (*flags[:2], jobs, threshold, *flags[2:])


def setting_name(flags, jobs, threshold):
    if jobs not in range(17) or threshold not in (0, *THRESHOLDS):
        raise ValueError('unknown resident setting')
    parts = [key for key, active in zip(FEATURES, flags) if active]
    if jobs:
        parts.append(f'j{jobs}')
    if threshold:
        parts.append(f'm{threshold}')
    return '-'.join(parts) or 'default'


class Settings(Mapping):
    # Do not construct every combination in every driver invocation.
    # Only an exact round trip through the canonical spelling is allowed.
    def __getitem__(self, name):
        parts = name.split('-')
        flags = tuple(f in parts for f in FEATURES)
        jobs = next((n for n in range(1, 17) if f'j{n}' in parts), 0)
        threshold = next((n for n in THRESHOLDS if f'm{n}' in parts), 0)
        if setting_name(flags, jobs, threshold) != name:
            raise KeyError(name)
        return (*flags[:2], jobs, threshold, *flags[2:])

    def __iter__(self):
        return (name for name, _ in settings())

    def __len__(self):
        return 2 ** len(FEATURES) * 17 * (len(THRESHOLDS) + 1)


SETTINGS = Settings()


def name_lookups(root):
    """Memoize pure spelling lookups within a single fixed-target request."""
    # Separate, zero-filled tables at cells 506–508. The hash is only a slot
    # selector. Compare the length and every byte, including on negative hits.
    # Copy the spelling because the parser can move or reuse source storage.
    # Synthetic tokens, long names and allocation failures use the original.
    result = ['''def liveNameHash(p,n):=if n<4 then byte(p,0)*257+byte(p,n-1)else rtWord(p)*131+rtWord(p+n-4)
''']
    functions = [('services', 'seOp'), ('bytebuf', 'bbMO'), ('bytebuf', 'ioCV')]
    for cell, (file, name) in enumerate(functions, 506):
        source = (root / f'bootstrap/{file}.fire').read_text()
        line, = (s for s in source.splitlines() if s.startswith(f'def {name}('))
        original = 'liveRaw' + name
        result.append(line.replace(f'def {name}(', f'def {original}(', 1) + '\n')
        result.append(f'''def {name}(t):=
let n:=e1(t);let off:=po(t);
if n=0||n>48||off>=size()||n>size()-off then {original}(t)else
let tab:=if ce({cell})=0 then put({cell},sys_calloc(4093,64))else ce({cell});
if tab=0 then {original}(t)else
let p:=sC()+off;let slot:=tab+(liveNameHash(p,n)+n*997)%4093*64;
if rtLoad(slot)=n&&sys_memcmp(slot+16,p,n)=0 then rtLoad(slot+8)else
let v:={original}(t);let a:=rtStore(slot,n)+rtStore(slot+8,v)+sys_memcpy(slot+16,p,n);v
''')
    return ''.join(result)


def integer_spans(root):
    # Az dispatches only at '('. Copy the intervening bytes in one bounded
    # operation, including a final run with no delimiter. Keep ivS's limit.
    source = (root / 'bootstrap/proofint.fire').read_text()
    start = source.index('def Az(')
    az = source[start:source.index('\ndef ', start)]
    step = 'if byte(i,0)!=40 then(let a:=ivS(i,1);Az(i+1,e))'
    if az.count(step) != 1:
        raise ValueError('unexpected integer image scanner')
    return az.replace(step, 'if byte(i,0)!=40 then(let pos:=sys_memchr(i+1,40,e-i-1);'
                            'let stop:=if pos=0 then e else pos;let a:=iA(i,stop);Az(stop,e))') + '\n'


def overlay(name, dest, root=ROOT):
    """Prepare trusted source overrides for the same shaker in search and normal use."""
    if name not in SETTINGS:
        raise ValueError('unknown resident setting')
    emit, scan, _, threshold, names, span, *_, front, arena = SETTINGS[name]
    tokens = 'tokens' in name.split('-')
    if tokens:
        shutil.copyfile(root / 'bench/resident_variants/tokens.fire', dest / 'tune_tokens.fire')
    if front or tokens or 'reparse' in name.split('-'):
        shutil.copyfile(root / 'bench/resident_variants/front.fire', dest / '00front.fire')
    if arena or tokens:
        (dest / 'tune_arena.fire').write_text('def liveInlineArena():=0\n')
    if names:
        (dest / 'tune_names.fire').write_text(name_lookups(root))
    if span:
        (dest / 'tune_span.fire').write_text(integer_spans(root))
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
             'bench/resident_variants/front.fire', 'bootstrap/live/emit.py',
             'std/std.fire']
    # Older baseline checkouts lack the token overlay. Keep their
    # original input order and fingerprint when measuring paired controls.
    for glob in ('bench/resident_variants/tokens.fire', 'bootstrap/*.fire', 'bootstrap/live/*.fire', 'bootstrap/live/*.c',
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
            data = stream.read(256)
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
