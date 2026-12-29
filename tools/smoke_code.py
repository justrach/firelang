"""Check the extracted Apple Silicon executables kit independently of the checkout."""
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def smoke(kit, work):
    subprocess.run(['shasum', '-a', '256', '-c', 'SHA256SUMS'], cwd=kit, check=True,
                   stdout=subprocess.DEVNULL)
    sources = {p.name for p in (ROOT / 'bootstrap').glob('*.fire')}
    packaged = {p.name for p in (kit / 'bootstrap').glob('*.fire')}
    assert packaged == sources, (sources - packaged, packaged - sources)
    for name in sources:
        assert (kit / 'bootstrap' / name).read_bytes() == (ROOT / 'bootstrap' / name).read_bytes(), name
    for name in ('fire.png', 'ring.svg', 'shell.svg'):
        assert (kit / 'docs/assets' / name).is_file(), name
    source = Path('examples/tools/pure/fsed.fire')
    assert (kit / source).read_bytes() == (ROOT / source).read_bytes(), source
    edited = subprocess.run([kit / 'bin/fsed', '-n', '2s/red/blue/p'], cwd=work, timeout=10,
                            input=b'first\nred\nlast\n', check=True, capture_output=True)
    assert (edited.stdout, edited.stderr) == (b'blue\n', b'')
    subprocess.run([kit / 'firecode', '--demo-tools'], cwd=kit, timeout=90, check=True)

    def around(path, status=0):
        result = subprocess.run([kit / 'bin/fnav', 'around', path, 'next'], cwd=work,
                                capture_output=True, text=True, timeout=10)
        assert result.returncode == status, (path, result.returncode, result.stdout, result.stderr)
        if status:
            assert not result.stdout and result.stderr, path
        return result.stdout

    folder = work / 'sample'
    folder.mkdir()
    entry = folder / 'ring.fire'
    entry.write_bytes((kit / 'examples/ring.fire').read_bytes())
    callers = around('sample')
    assert 'def next(' in callers and 'caller ' in callers
    # A large sibling must still trip the directory limit, but an explicit
    # query opens just the named source under the same file constraints.
    (folder / 'large.fire').write_bytes(b' ' * (256 * 1024 + 1))
    assert around('sample/ring.fire') == callers
    around('sample', 2)
    around('sample/large.fire', 2)
    (folder / 'alias.fire').symlink_to('ring.fire')
    around('sample/alias.fire', 2)
    (folder / 'other.fire').hardlink_to(entry)
    around('sample/ring.fire', 2)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        smoke(Path(sys.argv[1]).resolve(), Path(tmp))
    print('Fire Code archive, offline demo and source navigation passed')
