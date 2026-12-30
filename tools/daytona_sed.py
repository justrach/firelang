"""Verify cross-built fsed on private x64 Linux and Windows guests.

Use .fire-build/fsed/{linux-x64/fsed,windows-x64/fsed.exe}. Run from the repo:
uv run --no-project --python 3.13 --with 'daytona[v0-sdk]==2.12.0' python -I -B tools/daytona_sed.py

Append --os linux or --os windows for a single target. The native runner owns
authentication, isolation, expiry, cleanup and .fire-build/fsed/daytona.json.
Only the selected binary and the fixed fixtures below are uploaded per guest.
The Windows build uses cmd.exe for explicit shell commands and must reject -i.
To check the fixtures offline without the SDK or credentials, run:
python3.13 -I -B tools/daytona_sed.py --verify-reference /path/to/gsed
python3.13 -I -B tools/daytona_sed.py --verify-candidate .fire-build/tools/fsed
"""
from hashlib import sha256
from pathlib import Path
import os
import subprocess
import sys
import tempfile

# -I omits the script directory. Add it only to import the sibling runner.
sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import daytona_native as native
finally:
    sys.path.pop(0)

BUILD = native.ROOT / '.fire-build' / 'fsed'
PREFIX = b'abcd' * 32768
FIXTURES = {
    'lines.bin': b'one\ntwo\nthree\nfour\n',
    'colors.bin': b'red red\ngreen red\n',
    'fields.bin': b'abc=12\nred=789\nnone\n',
    'pairs.bin': b'red-red blue-blue\nnot-same\n',
    'paths.bin': b'us-node/us-cache\neu-us-node/us-cache\n',
    'overlap.bin': b'abbbb\n',
    'copies.bin': b'aaba\naabaa\nbb\n',
    'null.bin': b'red\0red\nred\0red',
    'mixed.bin': b'red\r\nred red\nred',
    'long.bin': PREFIX + b'tail\nend\n',
    'shell.bin': b'fixed\n',
    'edit.bin': b'red one\nred two',
    # Keep shell metacharacters in script files on both platforms.
    'fields.sed': rb's/^([a-z]+)=([0-9]+)/\2:\1/' + b'\n',
    'pairs.sed': rb's/\([a-z][a-z]*\)-\1/dup:\1/g' + b'\n',
    'leading.sed': rb's#^((|eu-|us-){2,3}node/)*\2(.*)$#\1\3#' + b'\n',
    'middle.sed': rb's#^((eu-||us-){2,3}node/)*\2(.*)$#\1\3#' + b'\n',
    'trailing.sed': rb's#^((eu-|us-|){2,3}node/)*\2(.*)$#\1\3#' + b'\n',
    'anchor.sed': rb's#^((^|eu-|us-){2,3}node/)*\2(.*)$#\1\3#' + b'\n',
    'overlap.sed': rb's/^((^|a|b){2,3}b)*\2(.*)$/[&:\1:\2:\3]/g' + b'\n',
    'copies.sed': rb's/((a*){1,2}b)*\2/(&:\1:\2)/g' + b'\n',
    'hold.sed': rb'1h;2{N;G;s/\n/:/g;p;}' + b'\n',
    'printf.sed': b'1e printf literal\n',
}
# Name, fixed shell-safe arguments, optional redirected stdin, GNU sed 4.9
# exit status and exact stdout. Diagnostics vary by implementation.
CASES = (
    ('scripts', '-e s/red/blue/g -e s/blue/green/', 'colors.bin', 0, b'green blue\ngreen green\n'),
    ('range', '-n 2,3p lines.bin', None, 0, b'two\nthree\n'),
    ('ere', '-E -f fields.sed fields.bin', None, 0, b'12:abc\n789:red\nnone\n'),
    ('backrefs', '-f pairs.sed pairs.bin', None, 0, b'dup:red dup:blue\nnot-same\n'),
    # In each case the first path must stay intact and the second must change.
    ('leading', '-E -f leading.sed paths.bin', None, 0, b'us-node/us-cache\neu-us-node/cache\n'),
    ('middle', '-E -f middle.sed paths.bin', None, 0, b'us-node/us-cache\neu-us-node/cache\n'),
    ('trailing', '-E -f trailing.sed paths.bin', None, 0, b'us-node/us-cache\neu-us-node/cache\n'),
    ('anchor', '-E -f anchor.sed paths.bin', None, 0, b'us-node/us-cache\neu-us-node/cache\n'),
    ('overlap', '-E -f overlap.sed overlap.bin', None, 0, b'[abbbb:abb:b:b]\n'),
    ('copies', '-E -f copies.sed copies.bin', None, 0, b'aaba\n(aabaa:aab:aa)\n(bb:bb:)\n'),
    ('hold', '-n -f hold.sed lines.bin', None, 0, b'two:three:one\n'),
    ('nuldata', '-z s/red/blue/g', 'null.bin', 0, b'blue\0blue\nblue\0blue'),
    ('unterminated', 's/red/blue/g mixed.bin', None, 0, b'blue\r\nblue blue\nblue'),
    ('malformed', 's/red/ lines.bin', None, 1, b''),
    ('quit', '2q7 lines.bin', None, 7, b'one\ntwo\n'),
    ('long', 's/tail/end/g', 'long.bin', 0, PREFIX + b'end\nend\n'),
    ('sandbox', '--sandbox -n -f printf.sed shell.bin', None, 1, b''),
)


# Windows-specific cmd.exe expectations. Keep command strings out of the
# verifier shell, including the sentinel that detects unintended execution.
WINDOWS_FIXTURES = {
    'guard.bin': b'unchanged\n',
    'commands.bin': b'echo first\necho second\n',
    'commandnul.bin': b'echo wrong>guard.bin\0ignored\n',
    'invalid.bin': b'echo wrong>guard.bin\xff\n',
    'nultext.sed': b'1e echo wrong>guard.bin\0ignored\n',
    'nulsubst.sed': b's/fixed/echo wrong>guard.bin\0ignored/e\n',
    'commandempty.bin': b'\n',
    'commandlong.bin': PREFIX + b'tail\r\nend\r\n',
    'echo.sed': b'1e echo literal\n',
    'replace.sed': b's/fixed/echo changed/e\n',
    'unmatched.sed': b's/missing/echo wrong>guard.bin/e\n',
    'blocked.sed': b's/fixed/echo wrong>guard.bin/e\n',
    'blockedtext.sed': b'1e echo wrong>guard.bin\n',
    'exited.sed': b'1e echo kept&exit /b 7\n',
    'stderr.sed': b'1e echo hidden>&2\n',
    'piped.sed': b'1e echo piped|findstr /x piped\n',
    'large.sed': b's/fixed/type commandlong.bin/e\n',
}
WINDOWS_CASES = (
    ('shell', '-n -f echo.sed shell.bin', None, 0, b'literal\r\n'),
    ('command', 'e commands.bin', None, 0, b'first\r\nsecond\r\n'),
    ('replace', '-f replace.sed shell.bin', None, 0, b'changed\r\n'),
    ('unmatched', '-f unmatched.sed shell.bin', None, 0, b'fixed\n'),
    ('blocked', '--sandbox -f blocked.sed shell.bin', None, 1, b''),
    ('blockedtext', '--sandbox -n -f blockedtext.sed shell.bin', None, 1, b''),
    ('commandnul', 'e commandnul.bin', None, 4, b''),
    ('invalid', 'e invalid.bin', None, 4, b''),
    ('nultext', '-n -f nultext.sed shell.bin', None, 4, b''),
    ('nulsubst', '-f nulsubst.sed shell.bin', None, 4, b''),
    ('commandempty', 'e commandempty.bin', None, 0, b'\n'),
    ('exited', '-n -f exited.sed shell.bin', None, 0, b'kept\r\n'),
    ('stderr', '-n -f stderr.sed shell.bin', None, 0, b''),
    ('piped', '-n -f piped.sed shell.bin', None, 0, b'piped\r\n'),
    ('large', '-f large.sed shell.bin', None, 0, WINDOWS_FIXTURES['commandlong.bin']),
    ('inplace', '-i.bak s/red/blue/g edit.bin', None, 4, b''),
)


def fixtures(windows):
    return {**FIXTURES, **WINDOWS_FIXTURES} if windows else FIXTURES


def cases(windows):
    if windows:
        return CASES + WINDOWS_CASES
    return CASES + (
        ('shell', '-n -f printf.sed shell.bin', None, 0, b'literal'),
        ('inplace', '-i.bak s/red/blue/g edit.bin', None, 0, b''),
    )


def expected_files(name, windows):
    if windows and name in ('unmatched', 'blocked', 'blockedtext', 'commandnul', 'invalid', 'nultext', 'nulsubst'):
        return {'guard.bin': WINDOWS_FIXTURES['guard.bin']}
    if name in ('shell', 'sandbox'):
        return {'shell.bin': FIXTURES['shell.bin']}
    if name == 'inplace':
        if windows:
            return {'edit.bin': FIXTURES['edit.bin']}
        return {'edit.bin': b'blue one\nblue two', 'edit.bin.bak': FIXTURES['edit.bin']}
    return {}


def verify_local(path, reference):
    exe = str(Path(path).absolute())
    windows = sys.platform == 'win32' and not reference
    env = dict(os.environ, LC_ALL='C') if windows else {'LC_ALL': 'C', 'PATH': '/usr/bin:/bin'}
    label = 'GNU sed 4.9' if reference else 'fsed'
    if reference:
        version = subprocess.check_output([exe, '--version'], env=env, timeout=10).splitlines()[0]
        if not version.endswith(b'(GNU sed) 4.9'):
            raise ValueError('expected GNU sed 4.9')
    with tempfile.TemporaryDirectory() as directory:
        files = fixtures(windows)
        for name, data in files.items():
            (Path(directory) / name).write_bytes(data)
        if sys.platform == 'darwin' and not reference:
            alias = Path(directory) / 'gsed'
            alias.symlink_to(exe)
            exe = str(alias)
        checks = cases(windows)
        for name, args, source, code, stdout in checks:
            result = subprocess.run([exe, *args.split()], cwd=directory, env=env, timeout=10,
                                    input=files[source] if source else b'', capture_output=True)
            if result.returncode != code or result.stdout != stdout:
                raise ValueError(f'{label} output mismatch for {name} (exit {result.returncode})')
            if windows and name == 'stderr' and result.stderr != b'hidden\r\n':
                raise ValueError('shell stderr mismatch')
            if windows and name == 'inplace' and (Path(directory) / 'edit.bin.bak').exists():
                raise ValueError('unexpected backup on Windows')
            for filename, content in expected_files(name, windows).items():
                if (Path(directory) / filename).read_bytes() != content:
                    raise ValueError(f'{label} file mismatch for {name}')
    print(f'{label} verified {len(checks)} cases offline.')


def inputs(system, _grid=False):
    binary = {'linux': 'fsed', 'windows': 'fsed.exe'}[system]
    path = BUILD / f'{system}-x64' / binary
    if path.resolve() != path or not path.is_file() or not path.stat().st_size:
        raise ValueError('invalid fsed build input')
    windows = system == 'windows'
    return {**fixtures(windows), binary: path.read_bytes()}, cases(windows)


def exercise(box, system, files, expected, record):
    windows = system == 'windows'
    binary = 'fsed.exe' if windows else 'fsed'
    record.update(binary_sha256=sha256(files[binary]).hexdigest(), cases={},
                  reference='GNU sed 4.9 + Windows cmd.exe fixtures' if windows else 'GNU sed 4.9')
    cwd = native.stage_files(box, system, files, record, 'lines.bin')
    if not windows:
        record['stage'] = 'setup'
        if box.process.exec('chmod 700 fsed', cwd=cwd, timeout=10).exit_code != 0:
            raise ValueError('runtime setup failed')
    for name, args, source, code, stdout in expected:
        record['stage'] = 'execute ' + name
        redirect = f' <{source}' if source else ''
        # Never pass native stdout through a PowerShell pipeline or the SDK.
        tail = f'{args}{redirect} >{name}.out 2>{name}.err'
        command = f'cmd.exe /d /c ".\\fsed.exe {tail}"' if windows else f'LC_ALL=C ./fsed {tail}'
        result = box.process.exec(command, cwd=cwd, timeout=20)
        if result.exit_code != code:
            record.update(exit_code=int(result.exit_code), expected_exit=code)
            raise ValueError('unexpected exit code')
        record['stage'] = 'verify ' + name
        digest = sha256(stdout).hexdigest()
        outputs = {path: sha256(data).hexdigest() for path, data in expected_files(name, windows).items()}
        if windows and name == 'stderr':
            outputs[name + '.err'] = sha256(b'hidden\r\n').hexdigest()
        native.verify_hashes(box, windows, cwd, [name + '.out', *outputs], [digest, *outputs.values()])
        if windows and name == 'inplace':
            probe = native.powershell("if (Test-Path -LiteralPath 'edit.bin.bak') {exit 1}")
            if box.process.exec(probe, cwd=cwd, timeout=10).exit_code != 0:
                raise ValueError('unexpected backup output mismatch')
        row = record['cases'][name] = dict(exit=result.exit_code, stdout_bytes=len(stdout), stdout_sha256=digest)
        if outputs:
            row['files_sha256'] = outputs
        if windows and name == 'inplace':
            row['unsupported_rejected'] = True


if __name__ == '__main__':
    if sys.argv[1:2] in (['--verify-reference'], ['--verify-candidate']):
        if len(sys.argv) != 3:
            sys.exit('Supply one executable path')
        verify_local(sys.argv[2], sys.argv[1] == '--verify-reference')
    else:
        native.cli(build=BUILD, load=inputs, test=exercise)
