"""Cross-build the five standalone Fire tools into a fresh release directory."""
import argparse
import gzip
import hashlib
import io
import os
from pathlib import Path
import platform
import re
import subprocess
import tarfile
import tempfile
import zipfile

SOURCE = Path(__file__).resolve().parent
ROOT = SOURCE.parents[1]
TOOLS = ('fgrep', 'ffd', 'fdu', 'fjq', 'fawk')
ENV = dict(os.environ, GOTOOLCHAIN='local', GOWORK='off', GOENV='off', GOFLAGS='',
           GOPROXY='off', GOSUMDB='off', CGO_ENABLED='0', GOAMD64='v1', GOARM64='v8.0')


def checksums(files):
    return ''.join(f'{hashlib.sha256(data).hexdigest()}  {name}\n'
                   for name, data in files.items()).encode('ascii')


def package(release, stem, files, binaries, windows):
    # Write explicit members, never a recursive copy. Keep timestamps, modes,
    # paths and owner metadata independent of the builder's filesystem.
    if windows:
        path = release / (stem + '.zip')
        with zipfile.ZipFile(path, 'x', zipfile.ZIP_DEFLATED) as z:
            for name, data in files.items():
                entry = zipfile.ZipInfo(f'{stem}/{name}', (2000, 1, 1, 0, 0, 0))
                entry.create_system = 3
                entry.external_attr = (0o100755 if name in binaries else 0o100644) << 16
                z.writestr(entry, data, compress_type=zipfile.ZIP_DEFLATED)
    else:
        path = release / (stem + '.tar.gz')
        with gzip.GzipFile(path, 'xb', mtime=0) as f, tarfile.open(
                fileobj=f, mode='w', format=tarfile.USTAR_FORMAT) as tar:
            for name, data in files.items():
                entry = tarfile.TarInfo(f'{stem}/{name}')
                entry.size, entry.mtime = len(data), 946684800
                entry.mode = 0o755 if name in binaries else 0o644
                tar.addfile(entry, io.BytesIO(data))
    return path


def build(work, release, native):
    version = (ROOT / 'VERSION').read_text().strip()
    if not re.fullmatch(r'[0-9]+(?:\.[0-9]+)*', version):
        raise SystemExit('expected a numeric release in VERSION')
    goroot = Path(subprocess.check_output(['go', 'env', 'GOROOT'], env=ENV, cwd=SOURCE,
                                          text=True).strip())
    license_go = goroot / 'LICENSE'
    if not license_go.is_file():  # Homebrew
        license_go = goroot.parent / 'LICENSE'
    metadata = {'VERSION': (version + '\n').encode('ascii'),
                'LICENSE': (ROOT / 'LICENSE').read_bytes()}
    go_notice = {'LICENSE-Go.txt': license_go.read_bytes()}
    (release / 'VERSION').write_bytes(metadata['VERSION'])
    manifest = checksums({'VERSION': metadata['VERSION']})
    for system, goos in [('linux', 'linux'), ('windows', 'windows'), ('macos', 'darwin')]:
        for cpu, goarch in [('x64', 'amd64'), ('arm64', 'arm64')]:
            if (system, cpu) == ('macos', 'x64'):
                continue
            stem = f'fire-tools-{version}-{system}-{cpu}'
            print('Packaging', stem, flush=True)
            dest = work / stem
            dest.mkdir()
            if native and (system, cpu) == ('macos', 'arm64'):
                subprocess.run(['/bin/sh', 'examples/tools/build.sh', dest], cwd=ROOT, check=True)
                notice = {}
            else:
                subprocess.run(['go', 'build', '-trimpath', '-buildvcs=false', '-ldflags=-s -w',
                                '-o', str(dest), *(f'./{name}' for name in TOOLS)],
                               cwd=SOURCE, env=dict(ENV, GOOS=goos, GOARCH=goarch), check=True)
                notice = go_notice
            windows = system == 'windows'
            binaries = [name + ('.exe' if windows else '') for name in TOOLS]
            files = {name: (dest / name).read_bytes() for name in binaries}
            files.update(metadata)
            files.update(notice)
            files['SHA256SUMS'] = checksums(files)
            path = package(release, stem, files, binaries, windows)
            manifest += checksums({path.name: path.read_bytes()})
    (release / 'SHA256SUMS').write_bytes(manifest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', metavar='NEW_DIR')
    apple = (platform.system(), platform.machine()) == ('Darwin', 'arm64')
    parser.add_argument('--macos-arm64', choices=('fire', 'go'), default='fire' if apple else 'go',
                        help='Apple Silicon implementation (default: Fire on Apple Silicon, Go elsewhere)')
    args = parser.parse_args()
    if args.macos_arm64 == 'fire' and not apple:
        parser.error('building the native Fire tools requires Apple Silicon macOS')
    out = Path(args.output).absolute()
    if out.exists() or out.is_symlink():
        parser.error(f'choose a fresh directory: {out}')
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent, prefix='.fire-tools-') as temp:
        release = Path(temp) / 'release'
        release.mkdir()
        build(Path(temp), release, args.macos_arm64 == 'fire')
        if out.exists() or out.is_symlink():
            parser.error(f'destination exists: {out}')
        release.rename(out)
    print('Packaged Fire tools in', out)


if __name__ == '__main__':
    main()
