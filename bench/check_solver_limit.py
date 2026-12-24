#!/usr/bin/env python3
"""The limit of a solver query counts its work, not the time: a compiler that hardly gets the CPU proves what it proves
on an idle machine. It is stopped most of the time here, so that its one hard query takes longer than the 15 seconds
that were the limit once."""
from pathlib import Path
import argparse
import os
import signal
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
HARD = '''def limit(x: u64, most: u64) : u64 := if x < most then x else most
def f(a: u64, b: u64, c: u64) : u64 :=
  let w := limit(a, 48) % 49;
  let x := limit(b, 32) % 33;
  let y := limit(c, 4) % 5;
  y * w * (x + 1)
#eval f(1, 2, 3)
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--firec', type=Path, default=ROOT / '.fire-build/firec')
    firec = parser.parse_args().firec.resolve()
    if os.name != 'posix':
        print('SKIP needs SIGSTOP')
        return
    import resource
    subprocess.run([firec, '--check'], input=HARD, text=True, check=True)
    used = resource.getrusage(resource.RUSAGE_CHILDREN)
    alone = used.ru_utime + used.ru_stime
    share = max(alone / 30, 0.005)  # of each second that it may run
    with tempfile.TemporaryFile('w+') as source, tempfile.TemporaryFile('w+') as said:
        source.write(HARD)
        source.seek(0)
        start = time.monotonic()
        with subprocess.Popen([firec, '--check'], stdin=source, stdout=said, stderr=said) as p:
            while p.poll() is None:
                time.sleep(share)
                p.send_signal(signal.SIGSTOP)
                time.sleep(1 - min(share, 0.9))
                p.send_signal(signal.SIGCONT)
        took = time.monotonic() - start
        said.seek(0)
        assert p.returncode == 0, f'refused after {took:.0f} s with 1/{1 / share:.0f} of the CPU: {said.read()}'
    print(f'PASS: a proof that needs {alone:.1f} s of the CPU is found also when it takes {took:.0f} s')


if __name__ == '__main__':
    sys.exit(main())
