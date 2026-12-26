"""Compare resident proof text and builtin lookups with the original compiler."""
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


# Reuse the same token slot over changing source bytes, then move the token
# and look up the same spelling through a second slot. Nonzero padding makes
# a lookup that accidentally reads to a NUL differ from a token-span lookup.
NAME_PROBE = '''
def outName(t):=let a:=smN(seOp(t))+sM(58)+smN(bbMO(t))+sM(58)+smN(ioCV(t));sM(10)
def nameAt(s,t,p):=let n:=lE(s);let a:=sys_memcpy(sC()+p,s,n);let b:=jC(t,p,n,1);outName(t)
def tryName(s):=let a:=nameAt(s,1024,0);let b:=nameAt(s,1024,97);nameAt(s,1027,0)
def main(a,b):=let z:=rtSetRoot(neB(67108864));let x:=put(150,neB(8388609));
let h:=put(1,1030)+put(2,neB(256))+put(3,256)+put(5,3);let k:=sys_memset(sC(),95,256);
'''


IMAGE_PROBE = '''
def image(s,n):=let a:=Cl(143)+Az(s,s+n);let b:=sys_memcpy(smRe(ce(143)),ce(142),ce(143));sM(10)
def main(a,b):=let z:=rtSetRoot(neB(67108864));let x:=put(150,neB(8388609))+put(142,neB(33554433));
'''


def run_probe(setting, program):
    from resident_profile import ROOT, overlay

    with tempfile.TemporaryDirectory(prefix='fire-proof-text-') as tmp:
        work = Path(tmp)
        overlay(setting, work)
        main = work / 'probe.fire'
        main.write_text(program + 'let m:=sys_write(1,ce(150),ce(151));0\n')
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


def probe(setting, numbers):
    return run_probe(setting, PROBE
                     + ''.join(f'let d{i}:=outN({n});\n' for i, n in enumerate(numbers))
                     + ''.join(f'let e{i}:=outS("{s}");\n' for i, s in enumerate(TEXT)))


@unittest.skipUnless(sys.platform in ('darwin', 'linux'), 'resident compiler requires macOS or Linux')
class ProofText(unittest.TestCase):
    def test_integer_spans(self):
        # A '(' beyond the supplied end must never extend the current span.
        cases = [
            '', 'x', 'abc', ' ' * 2049, 'a(b)c', '()() ', '(_ BitVec 64)',
            '(bvadd v2 (_ bv19 64))', '((_ extract 31 0) v17)',
            '((_ zero_extend 64) (bvmul v1 v2))',
            '(declare-const v7 (_ BitVec 64))',
            '(declare-fun f9 ((_ BitVec 64) Bool) (_ BitVec 64))',
            '(push 1) (assert (bvult v24 (_ bv37 64))) (check-sat) (pop 1)',
        ]
        program = IMAGE_PROBE + ''.join(f'let a{i}:=image("{s}(outside)",{len(s)});\n'
                                        for i, s in enumerate(cases))
        expected = run_probe('default', program)
        self.assertEqual(expected.count(b'\n'), len(cases))
        self.assertIn(b'(ivadd v2 19)', expected)
        self.assertNotIn(b'outside', expected)
        for setting in ('span', 'emit-scan-names-span'):
            with self.subTest(setting=setting):
                self.assertEqual(run_probe(setting, program), expected)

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

    def test_builtin_names(self):
        names = [
            '', 'a', 'ab', 'abc', 'push', 'push64', 'append', 'ordinaryName',
            'Disk.save', 'Files.jsonSum', 'Cli.arg', 'Cli.argc', 'Io.open', 'Io.openat',
            'Dir.readnames', 'Proc.popen', 'F32.sqrt', 'Console.writeView', 'Store.decodeImage',
            'byteBuf', 'byteBufLen', 'byteBufMutBytes', 'statNew', 'statCtimeNsec', 'Float.parse',
            'Io.target', 'Io.cwd', 'Io.stdin', 'Io.stderr', 'Io.AT_SYMLINK_NOFOLLOW',
            'Io.O_CLOEXEC', *('x' * n for n in (47, 48, 49, 80)),
        ]
        # Equal lengths and identical first and last four bytes. Alternate
        # distinct hits with a miss, then revisit the first spelling.
        for first, second in [('Metal.texFree', 'Metal.aneFree'), ('byteBufGet64', 'byteBufSet64'),
                              ('Io.O_RDONLY', 'Io.O_WRONLY')]:
            names.extend([first, second, first[:4] + 'X' + first[5:], first])
        program = NAME_PROBE + ''.join(f'let d{i}:=tryName("{s}");\n' for i, s in enumerate(names))
        expected = run_probe('default', program).splitlines()
        self.assertEqual(len(expected), 3 * len(names))
        self.assertEqual(expected[3 * names.index('Io.target')], b'0:0:3')
        self.assertEqual(expected[3 * names.index('Disk.save')], b'51:0:1024')
        self.assertEqual(expected[3 * names.index('push')], b'0:97:1024')
        actual = run_probe('names', program).splitlines()
        self.assertEqual(len(actual), len(expected))
        for i, name in enumerate(names):
            with self.subTest(name=name):
                self.assertEqual(actual[3*i:3*i+3], expected[3*i:3*i+3])


if __name__ == '__main__':
    unittest.main()
