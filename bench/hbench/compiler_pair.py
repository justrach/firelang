"""Compare checked native compilers on unchanged hbench sources with a common linker."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def common(root, baseline, names, explicit):
    """Require identical Fire and reference C files. Never hide a failed build."""
    selected = []
    for name in names:
        files = [Path('bench/hbench') / (name + '.fire'), Path('bench/hbench/c') / (name + '.c')]
        if all((baseline / p).is_file() and digest(root / p) == digest(baseline / p) for p in files):
            selected.append(name)
        elif explicit:
            raise SystemExit(f'{name}: baseline sources absent or different')
        else:
            print(f'{name}: excluded, baseline sources absent or different')
    if not selected:
        raise SystemExit('no unchanged kernels in the baseline checkout')
    return selected


def stage(root, baseline, tmp):
    # New launchers append #std, which older compilers cannot parse. Use one
    # copy of the baseline launcher per compiler with the same current linker.
    drivers, ids = {}, {}
    for label, tree in [('fire', root), ('baseline', baseline)]:
        native = tree / '.fire-build/firec'
        if not native.is_file() or not os.access(native, os.X_OK):
            raise SystemExit(f'{native} missing. Run sh bootstrap/build.sh --seed in {tree}')
        dst = tmp / label
        (dst / '.fire-build').mkdir(parents=True)
        driver = dst / 'firec'
        shutil.copy2(baseline / 'firec', driver)
        shutil.copy2(native, dst / '.fire-build/firec')
        for part in ('bootstrap', 'runtime', 'std', 'VERSION', 'bench'):
            (dst / part).symlink_to(root / part)
        drivers[label] = driver
        ids[label] = digest(dst / '.fire-build/firec')
    if ids['fire'] == ids['baseline']:
        raise SystemExit('same compiler binary on both sides')
    inputs = ['bootstrap/link.sh', 'bootstrap/linux_rt.py', *(f'runtime/{name}.c' for name in ('os', 'heap', 'float'))]
    return drivers, {'compilers': ids, 'launcher': digest(drivers['fire']),
                     'shared': {path: digest(root / path) for path in inputs}}


def output(*cmd, timeout=180):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env={**os.environ, 'FIRE_CACHE': '0'})
    if r.returncode:
        raise SystemExit(f'{cmd}: exit {r.returncode}\n{r.stderr}\n{r.stdout}')
    return r.stdout


def disclose(binary, unstripped=False):
    symbols = output('nm', binary)
    undefined = output('nm', '-u', binary)
    if unstripped and not symbols.strip():
        raise SystemExit(f'no unstripped symbols for {binary}')
    bad = [s for line in (symbols + '\n' + undefined).splitlines() if line.split()
           if 'fire_tools_' in (s := line.split()[-1].lstrip('_'))
           or s.startswith('fire_') and not s.startswith(('fire_os_', 'fire_heap_', 'fire_f64_'))]
    if platform.system() == 'Darwin':
        deps = output('otool', '-L', binary)
        bad += [l.split()[0] for l in deps.splitlines()[1:] if l.split() and l.split()[0] != '/usr/lib/libSystem.B.dylib']
    else:
        deps = output('readelf', '-d', binary)
        bad += [lib for lib in re.findall(r'\(NEEDED\).*?\[(.*?)\]', deps)
                if lib not in ('libc.so.6', 'libm.so.6') and not lib.startswith('ld-linux-')]
    if bad:
        raise SystemExit(f'{binary}: unapproved imports or libraries {bad}')
    return {'sha256': digest(binary), 'nm': symbols, 'undefined': undefined, 'dependencies': deps}


def build(driver, src, *, dest=None, timeout=180):
    manifest = output(driver, '--axioms', src, timeout=timeout)
    allowed = {'runtime/os.c', 'runtime/heap.c', 'runtime/float.c', 'libc/stdio'}
    if (not {'mode: checked', 'proof: verified', 'non_standard_symbols: none'} <= set(manifest.splitlines())
            or set(re.findall(r'\[standard: ([^]]+)\]', manifest)) - allowed):
        raise SystemExit(f'{src}: unverified source or non-standard imports\n{manifest}')
    path = (dest or driver.parent) / src.stem
    # Linux release linking strips symbols. Also disclose the unstripped build.
    dev = path.with_suffix('.dev')
    output(driver, 'build', '--profile', 'dev', src, '-o', dev, timeout=timeout)
    output(driver, 'build', '--release', src, '-o', path, timeout=timeout)
    return path, {'axioms': manifest, 'dev': disclose(dev, True), 'release': disclose(path)}


def parity(name, exes, timeout):
    """Demand exactly the C result before collecting any samples."""
    observed = {}
    for label, exe in exes.items():
        child = subprocess.run([exe], capture_output=True, timeout=timeout)
        if child.returncode or not re.fullmatch(rb'RESULT=[^\r\n]+\n', child.stdout):
            raise SystemExit(f'{exe}: exit {child.returncode}, stdout {child.stdout[:200]!r}, stderr {child.stderr[:500]!r}')
        observed[label] = child.stdout
    if len(set(observed.values())) != 1:
        raise SystemExit(f'{name}: different results: {observed}')
    return observed['c']


def prepare(here, tmp, drivers, name, c_command, timeout):
    src, ref = here / f'{name}.fire', here / 'c' / f'{name}.c'
    exes = {'c': tmp / f'{name}_c'}
    output(*c_command(ref, exes['c']))
    trust = {'source_sha256': digest(src), 'c_sha256': digest(ref), 'c': disclose(exes['c'])}
    for label, driver in drivers.items():
        exes[label], trust[label] = build(driver, src)
    return exes, parity(name, exes, timeout), trust
