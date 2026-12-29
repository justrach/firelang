"""Cross-build the standalone Fire tools into a fresh release directory."""
import argparse
import gzip
import hashlib
import io
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile
import zipfile

SOURCE = Path(__file__).resolve().parent
ROOT = SOURCE.parents[1]
TOOLS = ('fgrep', 'ffd', 'fdu', 'fjq', 'fawk', 'fsed')
# linux-x64 runs on every x64 CPU; linux-x64-v3 needs AVX2 and BMI2 and scans faster.
TARGETS = ('linux-x64', 'linux-x64-v3', 'linux-arm64', 'macos-x64', 'macos-arm64', 'windows-x64', 'windows-arm64')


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


def build(work, release, targets):
    version = (ROOT / 'VERSION').read_text().strip()
    if not re.fullmatch(r'[0-9]+(?:\.[0-9]+)*', version):
        raise SystemExit('expected a numeric release in VERSION')
    metadata = {'VERSION': (version + '\n').encode('ascii'),
                'LICENSE': (ROOT / 'LICENSE').read_bytes()}
    (release / 'VERSION').write_bytes(metadata['VERSION'])
    manifest = checksums({'VERSION': metadata['VERSION']})
    for target in targets:
        stem = f'fire-tools-{version}-{target}'
        print('Packaging', stem, flush=True)
        dest = work / stem
        dest.mkdir()
        windows = target.startswith('windows-')
        binaries = [name + ('.exe' if windows else '') for name in TOOLS]
        # A failed proof or cross-link must stop the release, never substitute
        # another implementation. Serialize proofs on small CI runners.
        for tool, binary in zip(TOOLS, binaries):
            subprocess.run(['./firec', 'build', '--release', '--target', target,
                            f'examples/tools/pure/{tool}.fire', '-o', dest / binary],
                           cwd=ROOT, check=True)
        files = {name: (dest / name).read_bytes() for name in binaries}
        files.update(metadata)
        files['SHA256SUMS'] = checksums(files)
        path = package(release, stem, files, binaries, windows)
        manifest += checksums({path.name: path.read_bytes()})
    (release / 'SHA256SUMS').write_bytes(manifest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', metavar='NEW_DIR')
    parser.add_argument('--target', action='append', choices=TARGETS, help='build only this kit (can be repeated)')
    args = parser.parse_args()
    out = Path(args.output).absolute()
    if out.exists() or out.is_symlink():
        parser.error(f'choose a fresh directory: {out}')
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent, prefix='.fire-tools-') as temp:
        release = Path(temp) / 'release'
        release.mkdir()
        build(Path(temp), release, args.target or TARGETS)
        if out.exists() or out.is_symlink():
            parser.error(f'destination exists: {out}')
        release.rename(out)
    print('Packaged Fire tools in', out)


if __name__ == '__main__':
    main()
