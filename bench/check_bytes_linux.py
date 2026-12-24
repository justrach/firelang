#!/usr/bin/env python3
"""Byte searches, copies and comparisons in vector instructions against the plain loop, on Linux.

    check_bytes_linux.py [--arm64]     --arm64: on x86-64 also Linux ARM64, under qemu-aarch64

The kernels and the C program that calls them are those of check_bytes_neon.py, which needs macOS. Here the
two-byte search also runs on buffers that end where the readable memory ends. Then each rule of the x86-64
two-byte search is broken in turn in a copy of the compiler, and the same program has to notice it.
"""
from __future__ import annotations

import argparse
import platform
import re
import subprocess
import tempfile
from pathlib import Path

from check_bytes_neon import DIFF_C, FIREC, KERNELS_FIRE, ROOT, compile_obj

ARM = platform.machine() in ('aarch64', 'arm64')
EDGE = r'''
#include <sys/mman.h>
#include <unistd.h>
/* The buffer ends at a page that cannot be read. */
static void check_find2_edge(void) {
    size_t page = (size_t)sysconf(_SC_PAGESIZE);
    uint8_t *m = mmap(NULL, 2 * page, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    assert(m != MAP_FAILED && !mprotect(m + page, page, PROT_NONE));
    for (int trial = 0; trial < 4000; trial++) {
        size_t len = (size_t)(next64() % 200);
        uint8_t *p = m + page - len;
        for (size_t k = 0; k < len; k++) p[k] = "ho.x"[next64() % 4];
        for (int k = 0; k < 2; k++) if (len) p[next64() % len] = 'o';
        if (trial % 3 == 0) for (size_t k = 0; k < len; k++) if (p[k] == 'h') p[k] = '.';
        if (trial % 3 == 0 && len) p[next64() % len] = 'h';
        Bytes b = { p, len };
        uint64_t d = next64() % 40, i = next64() % (len + 2), stop = trial % 2 ? UINT64_MAX : next64() % (len + 20);
        uint64_t b0 = trial % 17 ? 'h' : 256 + 'h', b1 = trial % 19 ? 'o' : 512 + 'o';
        assert(neon_find2(&b, i, stop, d, b0, b1).value == ref_find2(&b, i, stop, d, b0, b1).value);
    }
}
int main(void) {
    check_find2_edge();'''
# (name, code, broken code) in xbCm, xbPo, xbCr and xbEF of bootstrap/xbytes.fire
BROKEN = [
    ('the distance does not shorten the search', 'if m=3 then(let x:=aN(43,10,l);', 'if m=3 then(let x:=aX(11,10,0);'),
    ('the second byte is compared with the first', 'let d:=aG(116,4,1);', 'let d:=aG(116,4,0);'),
    ('the second byte is taken from the wrong place', 'else xbDq(false,4,b,l,o))', 'else xbDq(false,4,b,l,o+1))'),
    ('fewer than 16 bytes are left', 'let a:=aX(15,10,w);let i:=a9(130);', 'let a:=aX(15,10,1);let i:=a9(130);'),
    ('the start is behind the end', 'aN(43,10,b);let y:=a9(134);', 'aN(43,10,b);let y:=0;'),
    ('the search goes on behind the match', 'let T:=aN(3,11,0)+xbP3(', 'let T:=aX(10,11,1)+aN(3,11,0)+xbP3('),
]


# The same comparison as a function that answers with a number. Another answer than 1 or 0 needs the plain loop.
NUMBERS = {f'equal_{name}': KERNELS_FIRE['equal'].replace(': bool :=', ': u64 :=').replace('then true', f'then {yes}').replace('then false', f'then {no}')
           for name, yes, no in (('numbers', 1, 0), ('two', 2, 0))}


def vectors(work: Path, key: str, arm: bool) -> int:
    """How many instructions with a vector register the main function of a kernel has."""
    text = subprocess.check_output(['objdump' if arm == ARM else 'aarch64-linux-gnu-objdump', '-d', '--no-show-raw-insn', work / f'neon-{key}.o'], text=True)
    return len(re.findall(r'\b[vq]\d+\b|%[xyz]mm', text))


def shapes(work: Path, arm: bool) -> None:
    """A change elsewhere in the compiler can hide a loop from the vectorizer. The results stay the same then."""
    for key, src in NUMBERS.items():
        compile_obj(work, f'neon-{key}', src, f'neon_{key}', target='linux-arm64' if arm else 'linux-x64')
    slow = [key for key in [*KERNELS_FIRE, 'equal_numbers'] if not vectors(work, key, arm)]
    assert not slow, f'not in vector instructions on {"ARM64" if arm else "x86-64"}: {", ".join(slow)}'
    assert not vectors(work, 'equal_two', arm), 'a loop that answers with 2 cannot be this comparison'


def run(firec: Path, work: Path, arm: bool) -> subprocess.CompletedProcess:
    objs = []
    for key, src in KERNELS_FIRE.items():
        for tag, ref in (('neon', False), ('ref', True)):
            objs.append(compile_obj(work, f'{tag}-{key}', src, f'{tag}_{key}', target='linux-arm64' if arm else 'linux-x64', ref=ref, firec=firec))
    (work / 'diff.c').write_text(DIFF_C.replace('int main(void) {', EDGE))
    cc = ['aarch64-linux-gnu-gcc', '-static'] if arm and not ARM else ['cc']
    subprocess.run([*cc, '-std=gnu11', '-O2', work / 'diff.c', *objs, '-o', work / 'diff'], check=True)
    return subprocess.run([*(['qemu-aarch64'] if arm and not ARM else []), work / 'diff'], capture_output=True, text=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--arm64', action='store_true')
    a = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix='fire-bytes-') as d:
        work = Path(d)
        for arm in sorted({ARM, ARM or a.arm64}):
            r = run(FIREC, work, arm)
            assert r.stdout == 'OK\n', f'{r.returncode} {r.stdout}{r.stderr}'
            shapes(work, arm)
            if not arm:     # movdqu, pand and pmovmskb of the two-byte search
                code = (work / 'neon-find2.o').read_bytes()
                assert b'\x66\x0f\xdb\xd4' in code and b'\x66\x0f\xd7\xc2' in code, 'the two-byte search is not in vector instructions'
            print(f'{len(KERNELS_FIRE)} byte kernels do the same as the plain loops on Linux {"ARM64" if arm else "x86-64"}', flush=True)
        if ARM:
            return
        parts = sorted((ROOT / 'bootstrap').glob('*.fire'), key=lambda p: p.name.encode())
        source = ''.join(l for p in parts for l in p.read_text().splitlines(True) if not l.lstrip(' \t').startswith('--'))
        for name, old, new in BROKEN:
            assert source.count(old) == 1, f'{name}: the rule is not where this test expects it'
            with open(work / 'c.o', 'wb') as o:
                subprocess.run([FIREC, '--system'], input=source.replace(old, new).encode(), stdout=o, check=True)
            subprocess.run(['/bin/sh', ROOT / 'bootstrap/link.sh', 'compiler', work / 'c.o', work / 'firec'], check=True, cwd=ROOT)
            r = run(work / 'firec', work, False)
            assert r.stdout != 'OK\n', f'{name}: not noticed'
            print(f'  noticed: {name}', flush=True)


if __name__ == '__main__':
    main()
