"""POSIX driver: only explicit --system library builds may export unproved code."""
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile

FIREC = Path(__file__).resolve().parents[1] / 'firec'


def check(driver=FIREC):
    if os.name != 'posix':
        print('SKIP: POSIX firec driver')
        return
    with tempfile.TemporaryDirectory(prefix='fire-export-') as scratch:
        tmp = Path(scratch)
        (tmp / 'checked.fire').write_text('def main() : u64 := 0\n')
        sample = 'partial def main(n: u64) : u64 := sys_sample_transform(sys_putchar(n))\n'
        (tmp / 'sample.fire').write_text(sample)

        def fire(*args, status=0, env=None):
            result = sp.run([driver, *args], cwd=tmp, env=env, capture_output=True, text=True, timeout=60)
            assert result.returncode == status, (args, result.returncode, result.stderr)
            if not status and args[0] == 'build' and '--system' in args:
                assert 'warning: --system skips verification' in result.stderr.splitlines()
            return result.stdout

        def symbols(obj):
            listing = sp.check_output(['nm', '-g', obj], cwd=tmp, text=True, timeout=30)
            prefix = '_' if sys.platform == 'darwin' else ''
            rows = (line.split()[-2:] for line in listing.splitlines() if line.strip())
            return {(kind, name.removeprefix(prefix)) for kind, name in rows}

        def system_report(*flags):
            report = fire('axioms', 'sample.fire', '--system', *flags)
            lines = [line.strip() for line in report.splitlines()]
            assert [s for s in lines if s.startswith(('proof:', 'capabilities:'))] == [
                'proof: skipped (--system)', 'capabilities: unproved (--system)'], report
            assert 'putchar [standard: libc/stdio]' in lines, report
            assert 'sample_transform [NON-STANDARD]' in lines, report
            assert 'non_standard_symbols (1): sample_transform' in lines, report
            return next(s for s in lines if s.startswith('mode:'))

        # Keep the two original modes distinct, including the checked default for --lib.
        fire('build', 'checked.fire', '--lib', 'checked_entry', '-o', 'checked.o')
        assert ('T', 'checked_entry') in symbols('checked.o')
        assert 'proof: verified\n' in fire('axioms', 'checked.fire', '--lib', 'checked_entry')
        fire('build', 'sample.fire', '--lib', 'sample_entry', '-o', 'bad.o', status=1)
        assert system_report() == 'mode: system (unproved)'

        # A valid project must not supply a missing FILE to an unchecked build.
        (tmp / 'fire.toml').write_text('[package]\nname = "sample"\n')
        (tmp / 'src').mkdir()
        (tmp / 'src/main.fire').write_text(sample)
        for args in [
            ('build', '--system', '--lib', 'sample_entry', '-o', 'bad.o'),
            ('axioms', '--system', '--lib=sample_entry'),
            ('build', 'sample.fire', '--system', '--system', '--lib=sample_entry', '-o', 'bad.o'),
            ('build', 'checked.fire', '--system', '-o', 'bad.o'),
            ('build', 'sample.fire', '--system', '--lib', 'bad-name', '-o', 'bad.o'),
            ('build', 'sample.fire', '--system', '--lib', 'sample_entry'),
            ('axioms', 'sample.fire', '--system', '--lib', 'bad-name'),
            ('run', 'checked.fire', '--system'),
            ('run', 'checked.fire', '--system', '--lib', 'sample_entry'),
        ]:
            fire(*args, status=2)
            assert not (tmp / 'bad.o').exists(), args

        fire('build', 'sample.fire', '--system', '--lib', 'sample_entry', '-o', 'out.o')
        syms = symbols('out.o')
        assert {('T', 'sample_entry'), ('U', 'putchar'), ('U', 'sample_transform')} <= syms, syms
        assert system_report('--lib', 'sample_entry') == 'mode: system (unproved) --lib sample_entry'
        fire('build', 'sample.fire', '--target=linux-x64', '--lib=sample_entry', '--system', '-o', 'cross.o')
        elf = (tmp / 'cross.o').read_bytes()
        assert elf[:6] == b'\x7fELF\x02\x01' and elf[18:20] == b'\x3e\x00'

        # The compiler, not the driver, enforces the export length limit. An
        # unnamed --system compilation would incorrectly produce a report.
        assert not fire('axioms', 'sample.fire', '--system', '--lib', 'x' * 128, status=1)
        nm = tmp / 'nm'
        nm.write_text('#!/bin/sh\nexit 1\n')
        nm.chmod(0o700)
        env = dict(os.environ, PATH=str(tmp) + os.pathsep + os.environ['PATH'])
        assert not fire('axioms', 'sample.fire', '--system', '--lib=sample_entry', status=2, env=env)
    print('PASS: explicit --system --lib exports and axiom disclosure')


if __name__ == '__main__':
    check()
