"""Compare resident proof text and emitter return values before Z3 sees them."""
import os
from pathlib import Path
from random import Random
import subprocess
import sys
import tempfile
import unittest


# smN returns the last digit's ASCII code. a2 returns a pointer to the last
# copied segment. Report its offset from the string start and run iu on
# the same buffer to expose every space it writes over unused definitions.
PROBE = '''
def outN(n):=let a:=smN(n);let t:=sM(58)+smN(a)+sM(10);0
def outS(s):=let i:=ce(150)+ce(151);let p:=a2(s);let e:=ce(150)+ce(151);let k:=iu(i,e);let z:=sM(58)+smN(p-i)+sM(10);0
def main(a,b):=let z:=rtSetRoot(neB(67108864));let x:=put(150,neB(8388609));
'''

TEXT = [
    '', ' ', '~', '(x~)', '~~', '(~a~b', 'x', 'AB',
    '(define-fun v12 () Int 10) (assert (= v12 10))',
    '(define-fun v12 () Int 10) (assert (= v123 10))',
    '(define-fun v123 () Int 10) (assert (= v12 10))',
    '(declare-const v123 Int)(define-fun v1 () Int 10) (define-fun v2 () Int v1) (assert (= v23 10))',
    '(define-fun v1 () Int 10)(define-fun v2 () Int v1) (assert (= v2 10))',
    '(define-fun v1 ((v2 Int)) Int v2) (assert (= (v1 10) 10))',
]


def probe(setting, numbers):
    from resident_profile import ROOT, overlay

    with tempfile.TemporaryDirectory(prefix='fire-proof-text-') as tmp:
        work = Path(tmp)
        overlay(setting, work)
        main = work / 'probe.fire'
        main.write_text(PROBE
                        + ''.join(f'let d{i}:=outN({n});\n' for i, n in enumerate(numbers))
                        + ''.join(f'let e{i}:=outS("{s}");\n' for i, s in enumerate(TEXT))
                        + 'let m:=sys_write(1,ce(150),ce(151));0\n')
        # Shake only the real compiler functions this probe reaches. The
        # resulting native object depends on libc alone.
        boot = ROOT / 'bootstrap'
        source = subprocess.check_output(['awk', '-f', boot / 'try/shake.awk', main,
                                          *sorted(work.glob('tune_*.fire')), *sorted(boot.glob('*.fire'))])
        obj = work / 'probe.o'
        obj.write_bytes(subprocess.check_output([ROOT / '.fire-build/firec', '--system'], input=source, timeout=30))
        exe = work / 'probe'
        subprocess.run([os.environ.get('CC', 'cc'), obj, '-o', exe], check=True, timeout=30)
        return subprocess.check_output([exe], timeout=10)


@unittest.skipUnless(sys.platform in ('darwin', 'linux'), 'resident compiler requires macOS or Linux')
class ProofText(unittest.TestCase):
    def test_emit_and_scan(self):
        rng = Random(41)
        numbers = [0, 1, 2, 9, 10, 2**64 - 1]
        numbers += [10**i + d for i in range(1, 20) for d in (-1, 0, 1)]
        numbers += [rng.randrange(2**64) for _ in range(24)]
        expected = probe('default', numbers)
        self.assertEqual(expected.count(b'\n'), len(numbers) + len(TEXT))
        self.assertTrue(expected.startswith(b''.join(f'{n}:{48 + n % 10}\n'.encode() for n in numbers)))
        for setting in ('emit', 'scan', 'emit-scan'):
            with self.subTest(setting=setting):
                self.assertEqual(probe(setting, numbers), expected)


if __name__ == '__main__':
    unittest.main()
