"""Exercise an extracted Fire tools kit, including on Windows (no shell or mkfifo)."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import tempfile


def check(kit, work):
    suffix = '.exe' if os.name == 'nt' else ''
    names = {'fgrep', 'ffd', 'fdu', 'fjq', 'fawk', 'fsed'}
    expected = {n + suffix for n in names} | {'LICENSE', 'VERSION'}
    if (kit / 'LICENSE-cJSON.txt').exists() or {p.name for p in kit.iterdir()} != expected | {'SHA256SUMS'}:
        raise AssertionError('unexpected kit contents')
    actual = {name: sha256((kit / name).read_bytes()).hexdigest() for name in expected}
    manifest = (kit / 'SHA256SUMS').read_text().splitlines()
    if sorted(manifest) != sorted(f'{digest}  {name}' for name, digest in actual.items()):
        raise AssertionError('kit checksum mismatch')

    def run(tool, *args, data=b'', output=b'', status=0, diagnostic=None):
        result = subprocess.run([kit / (tool + suffix), *args], input=data, cwd=work,
                                capture_output=True, timeout=10)
        if diagnostic is None:
            diagnostic = status >= 2
        if (result.returncode, result.stdout, bool(result.stderr)) != (status, output, diagnostic):
            raise AssertionError((tool, args, result.returncode, result.stdout[:80], result.stderr[:80]))

    folder = work / 'test dir'
    folder.mkdir()
    (folder / 'one.csv').write_bytes(b'a,17\r\nb,25')
    (folder / '.hidden').write_bytes(b'xx')
    (folder / 'vendor').mkdir()
    (folder / 'vendor' / 'file').write_bytes(b'ignored')
    (folder / '火').write_bytes(b'abc')
    csv = 'test dir/one.csv'
    hidden = 'test dir/.hidden'
    run('ffd', '-F', '.csv', 'test dir', output=(csv + '\n').encode())
    run('ffd', '-H', '-I', '-F', '.hidden', 'test dir', output=(hidden + '\n').encode())
    for args in (('fdu', '-s', 'test dir'), ('fdu', '-s', '-b', 'test dir')):
        result = subprocess.run([kit / (args[0] + suffix), *args[1:]], cwd=work,
                                capture_output=True, timeout=10)
        size, sep, rest = result.stdout.partition(b'\t')
        if result.returncode != 0 or result.stderr or not size.isdigit() or sep != b'\t' or rest != b'test dir\n':
            raise AssertionError((args, result.returncode, result.stdout[:80], result.stderr[:80]))
    run('fgrep', '-F', '-c', '--', 'abc', 'test dir/火', output=b'1\n')
    run('fgrep', '-n', 'a,', csv, output=b'1:a,17\r\n')
    run('fgrep', '-E', 'a,[0-9]+', csv, output=b'a,17\r\n')
    run('fgrep', '-c', 'x', csv, output=b'0\n', status=1)
    run('fgrep', 'x', 'missing', status=2)
    # A directory operand, and the working directory that -r implies.
    run('fgrep', '-r', '-F', 'ignored', 'test dir', output=b'test dir/vendor/file:ignored\n')
    run('fgrep', '-r', '-l', '-F', 'ignored', output=b'test dir/vendor/file\n')
    run('fgrep', '-j', '4', '-r', '-c', '-F', 'ignored', 'test dir/vendor/', output=b'test dir/vendor/file:1\n')
    run('fgrep', '-d', 'skip', 'x', 'test dir', status=1)
    run('fawk', '-F,', '{s+=$2} END {print s}', csv, output=b'42\n')
    run('fawk', '{print $1}', '-', data=b'\ta 1\r\n b 2', output=b'a\nb\n')
    run('fjq', '-r', '.[].k', data=b'[{"k":"ok"},{}]', output=b'ok\nnull\n')
    run('fjq', '-c', '.a[1]', data=b'{"a":[0,{"b":2,"a":true}]}', output=b'{"b":2,"a":true}\n')
    run('fjq', '.', data=b'{"bad":}', status=5)
    # Smoke-test the shared BSD/GNU subset, preserving CRLF and the missing final LF.
    run('fsed', '-En', r's/^([a-z]),([0-9]+)/\2:\1/p', csv, output=b'17:a\r\n25:b')
    run('fsed', '-n', '-e', '2,3p', data=b'one\ntwo\nthree\nfour\n', output=b'two\nthree\n')
    run('fsed', 's/x/', data=b'x\n', status=1, diagnostic=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kit', type=Path)
    kit = parser.parse_args().kit.resolve()
    with tempfile.TemporaryDirectory() as tmp:
        check(kit, Path(tmp))
    print(f'{kit.name}: checksums and all six tools passed')
