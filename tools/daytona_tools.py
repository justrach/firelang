"""Exercise the six native Fire utilities in disposable x64 Linux and Windows guests.

Build with `sh tools/package_tools.sh dist/portable-tools` then run:
uv run --no-project --python 3.13 --with 'daytona[v0-sdk]==2.12.0' python -I -B tools/daytona_tools.py

Accepts --os windows or --os linux. Use DAYTONA_API_KEY or the hidden prompt.
Only the six named binaries and these tiny synthetic inputs leave the host.
"""
from hashlib import sha256
from pathlib import Path
import sys
import tarfile
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import daytona_native as native
finally:
    sys.path.pop(0)

RELEASE = native.ROOT / 'dist' / 'portable-tools'
TOOLS = ('fgrep', 'ffd', 'fdu', 'fjq', 'fawk', 'fsed')


def inputs(system, _grid=False):
    version = (native.ROOT / 'VERSION').read_text().strip()
    windows = system == 'windows'
    stem = f'fire-tools-{version}-{system}-x64'
    path = RELEASE / (stem + ('.zip' if windows else '.tar.gz'))
    if not path.is_file() or path.resolve() != path:
        raise ValueError('expected a local archive')
    digest = sha256(path.read_bytes()).hexdigest()
    if f'{digest}  {path.name}' not in (RELEASE / 'SHA256SUMS').read_text().splitlines():
        raise ValueError('checksum mismatch')
    files = {'sample.csv': b'first,20\nlast,22\n', 'sample.json': b'{"items":[{"name":"ring"}]}'}
    with (ZipFile(path) if windows else tarfile.open(path)) as archive:
        for tool in TOOLS:
            name = tool + ('.exe' if windows else '')
            member = f'{stem}/{name}'
            if windows:
                files[name] = archive.read(member)
            else:
                data = archive.getmember(member)
                if not data.isfile():
                    raise ValueError('expected executable')
                files[name] = archive.extractfile(data).read()
    return files, None


def exercise(box, system, files, _expected, record):
    cwd = native.stage_files(box, system, files, record, 'sample.csv')
    windows = system == 'windows'

    def run(stage, cmd):
        record['stage'] = stage
        response = box.process.exec(cmd, cwd=cwd, timeout=20)
        if response.exit_code != 0:
            raise ValueError('unexpected exit code')
        return response.result.strip()

    if windows:
        run('setup', native.powershell('New-Item -ItemType Directory data; Copy-Item sample.csv data'))
    else:
        run('setup', 'chmod 700 ' + ' '.join(TOOLS) + ' && mkdir data && cp sample.csv data/')
    for name, args, want in (
        ('fgrep', '-n last sample.csv', '2:last,22'),
        ('ffd', '-F .csv data', 'data/sample.csv'),
        ('fdu', '-b sample.csv', f"{len(files['sample.csv'])}\tsample.csv"),
        ('fjq', "-r '.items[].name' sample.json", 'ring'),
        ('fawk', "-F ',' '{s+=$2} END {print s}' sample.csv", '42'),
    ):
        command = (native.powershell(f'.\\{name}.exe {args}; exit $LASTEXITCODE') if windows
                   else f'./{name} {args}')
        if run(name, command) != want:
            raise ValueError('output mismatch')
        record[name] = True
    # Redirect bytes in cmd.exe so a PowerShell pipeline cannot convert LF to CRLF.
    args = '-n 2s/last/end/p sample.csv >fsed.out 2>fsed.err'
    run('fsed', f'cmd.exe /d /c ".\\fsed.exe {args}"' if windows else f'./fsed {args}')
    native.verify_hashes(box, windows, cwd, ['fsed.out', 'fsed.err'],
                         [sha256(b'end,22\n').hexdigest(), sha256(b'').hexdigest()])
    record['fsed'] = True


if __name__ == '__main__':
    native.cli(build=native.ROOT / '.fire-build' / 'portable-tools', load=inputs, test=exercise)
