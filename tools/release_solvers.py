"""Stage pinned Z3 release inputs for tools/package_native.sh on macOS."""
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

# SHA-256 digests from the upstream Z3 4.15.4 release, not fetched at build time.
ARCHIVES = {
    'linux-x64': ('x64-glibc-2.39', 'a41b690e89c343931471506cdc6d957b6044a200fd2d240cc017432afdff7d3e'),
    'linux-arm64': ('arm64-glibc-2.34', '9e832578e28d9ed51a79b97948728a874854a3c38ee49e7aae05e7d6e0e93508'),
    'macos-arm64': ('arm64-osx-13.7.6', '8bb3439772cafd75240d61abf255e89122850bab93563d1283b048359ab4e88f'),
    'windows-x64': ('x64-win', '842ddadfd5a0612da8834da559502257895af88f103cd2c18ff76f3a4743e661'),
    'windows-arm64': ('arm64-win', '318e108a5383b19a0a47133970c5d3e14c2ca08581539e2d283d526450893cb9'),
}


def stage(root):
    root.mkdir(parents=True)
    for target, (platform, digest) in ARCHIVES.items():
        name = 'z3-4.15.4-' + platform
        url = 'https://github.com/Z3Prover/z3/releases/download/z3-4.15.4/' + name + '.zip'
        print('Verifying', name, flush=True)
        with TemporaryDirectory(dir=root) as tmp:
            archive = Path(tmp) / 'solver.zip'
            subprocess.run(['curl', '--proto', '=https', '--retry', '3', '-fsSL', url, '-o', archive], check=True)
            if hashlib.sha256(archive.read_bytes()).hexdigest() != digest:
                raise SystemExit(f'Z3 digest mismatch for {target}')
            os = target.split('-')[0]
            ext = {'macos': 'dylib', 'linux': 'so', 'windows': 'dll'}[os]
            exe = 'z3.exe' if os == 'windows' else 'z3'
            dest = root / target
            dest.mkdir()
            with ZipFile(archive) as z:
                for member in ['LICENSE.txt', f'bin/libz3.{ext}', 'bin/' + exe]:
                    with z.open(name + '/' + member) as src, (dest / Path(member).name).open('xb') as out:
                        shutil.copyfileobj(src, out)
            (dest / exe).chmod(0o755)


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('usage: release_solvers.py NEW_DIRECTORY')
    stage(Path(sys.argv[1]))
