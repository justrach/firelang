#!/usr/bin/env python3
"""Check the Words argmax example against native FP32 comparisons with guards at each end."""
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile

from check_checked_slices import ROOT, compile_lib


# The example orders integer encodings. Use actual floats as an independent oracle,
# including when the compiler's optimized and reference paths share a backend.
HARNESS = r'''
#define _GNU_SOURCE
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

typedef struct { const uint32_t *ptr; uint64_t len; } Words;
typedef struct { uint64_t value, ok; } Result;
extern Result greedy(const Words *);
extern Result reference(const Words *);
static unsigned cases;

static void check(const uint32_t *p, size_t n) {
    uint64_t want = UINT64_MAX - 1;  // empty
    float best = -INFINITY;
    for (size_t i = 0; i < n; ++i) {
        float x;
        memcpy(&x, &p[i], sizeof x);
        if (!isfinite(x)) { want = UINT64_MAX; break; }
        if (x > best) { best = x; want = i; }
    }
    Words w = {p, n};
    Result a = greedy(&w), b = reference(&w);
    if (a.ok != 1 || b.ok != 1 || a.value != want || b.value != want) {
        fprintf(stderr, "case %u, len %zu: optimized %llu/%llu, reference %llu/%llu, expected %llu/1\n",
                cases, n, (unsigned long long)a.value, (unsigned long long)a.ok,
                (unsigned long long)b.value, (unsigned long long)b.ok, (unsigned long long)want);
        exit(1);
    }
    ++cases;
}

static uint32_t word(void) {
    static uint32_t seed = 0x12345678;
    seed ^= seed << 13; seed ^= seed >> 17; seed ^= seed << 5;
    return seed;
}

int main(void) {
    check(NULL, 0);
    long pagesize = sysconf(_SC_PAGESIZE);
    if (pagesize < (long)(2 * 97 * sizeof(uint32_t))) return 1;
    size_t page = (size_t)pagesize;
    char *area = mmap(NULL, page * 3, PROT_NONE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (area == MAP_FAILED || mprotect(area + page, page, PROT_READ | PROT_WRITE)) {
        perror("guard pages");
        return 1;
    }
    uint32_t *base = (uint32_t *)(area + page);
    for (size_t n = 1; n <= 97; ++n) {
        uint32_t *end = base + page / sizeof(*base) - n;
        for (size_t i = 0; i < n; ++i) end[i] = word() & 0xff7fffff;  // finite, so scan to the end
        check(end, n);
        memcpy(base, end, n * sizeof(*base));
        check(base, n);
    }
    const uint32_t special[] = {0xff800000, 0x7f800000, 0x7fc00000, 0x7f800001, 0xffc00001,
                                0x80000000, 0, 0x80000001, 1, 0xff7fffff, 0x7f7fffff};
    for (size_t i = 0; i < 64; ++i) {
        for (size_t j = 0; j < 65; ++j) base[j] = 0xbf800000;  // -1
        for (size_t j = 0; j < sizeof special / sizeof *special; ++j) {
            base[i] = special[j];
            check(base, 65);
        }
        base[i] = 0x80000000; base[i + 1] = 0;  // first zero wins, even across a block boundary
        check(base, 65);
    }
    munmap(area, page * 3);
    uint32_t buf[4096];
    for (int trial = 0; trial < 2000; ++trial) {
        size_t n = 1 + word() % 4096;
        for (size_t i = 0; i < n; ++i) {
            uint32_t v = word();
            if (trial % 50 && (v & 0x7f800000) == 0x7f800000) v &= ~0x00800000u;
            buf[i] = v;
        }
        check(buf, n);
    }
    printf("%u cases passed\n", cases);
}
'''


def targets():
    yield None, ['cc'], []
    if (platform.system(), platform.machine()) == ('Darwin', 'arm64'):
        if subprocess.run(['arch', '-x86_64', '/usr/bin/true'], capture_output=True).returncode == 0:
            yield 'macos-x64', ['cc', '-arch', 'x86_64'], ['arch', '-x86_64']
    elif (platform.system(), platform.machine()) == ('Linux', 'x86_64'):
        cross = shutil.which('aarch64-linux-gnu-gcc')
        qemu = shutil.which('qemu-aarch64-static') or shutil.which('qemu-aarch64')
        if cross and qemu:
            yield 'linux-arm64', [cross, '-static'], [qemu]


def main():
    if platform.system() not in ('Linux', 'Darwin'):
        print('SKIP: guard pages require Linux or macOS')
        return
    src = (ROOT / 'examples/f32_greedy.fire').read_text()
    with tempfile.TemporaryDirectory() as td:
        work = Path(td)
        harness = work / 'check.c'
        harness.write_text(HARNESS)
        for target, cc, runner in targets():
            opt, ref, exe = work / 'opt.o', work / 'ref.o', work / 'check'
            compile_lib(src, 'greedy', opt, '--lib', target)
            compile_lib(src, 'reference', ref, '--lib-reference', target)
            subprocess.run([*cc, '-O2', harness, opt, ref, '-o', exe], check=True)
            got = subprocess.check_output([*runner, exe], text=True, timeout=60)
            print(f'FP32 argmax ({target or platform.machine()}): {got.strip()}')


if __name__ == '__main__':
    main()
