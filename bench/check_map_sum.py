#!/usr/bin/env python3
"""Check the multi-core sum of a mapped range in runtime/parallel.m (macOS ARM64).

A harness gives the runtime callbacks that count how often each index is
visited, so a skipped, repeated or shifted block fails even when the total
happens to agree. Compiled Fire programs then have to print the same sums on
every backend. Each planted fault must fail, which shows that this can.
"""
from __future__ import annotations

import os
import platform
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# dispatch_apply_f may run all chunks serially. Give ThreadSanitizer two
# real chunk updates with no happens-before edge between them, even on
# a single core. Use the same probe for the runtime and the mutant.
PAIR = r'''
#include <pthread.h>

static void *second_chunk(void *context) {
    sumChunk(context, 1);
    return NULL;
}

void check_sum_pair(Scalar scalar, Vector vector) {
    RangeSum s = {scalar, vector, 2 * BLOCK, 2, 2, 0};
    pthread_t other;
    if (pthread_create(&other, NULL, second_chunk, &s)) exit(2);
    sumChunk(&s, 0);
    if (pthread_join(other, NULL)) exit(2);
    uint64_t expected = 0;
    for (uint64_t i = 0; i < s.count; i++) expected += scalar(i);
    if (s.total != expected) exit(1);
}
'''

HARNESS = r'''
#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint64_t (*Scalar)(uint64_t);
typedef void (*Vector)(const uint32_t *, uint32_t *, uint64_t);
void fire_parallel(const char *, const uint32_t *, uint64_t, uint64_t, Scalar, Vector, const char *, uint64_t);

enum { MOST = 16777216 };
static _Atomic uint8_t visits[MOST];
static uint64_t f(uint64_t x) { return (uint32_t)(x * 2654435761u) ^ (uint32_t)(x >> 3); }
static uint64_t scalar(uint64_t x) { visits[x]++; return f(x); }
static void vector(const uint32_t *in, uint32_t *out, uint64_t n) {
    if (!n || n % 4) { fprintf(stderr, "invalid vector length: %llu\n", (unsigned long long)n); exit(1); }
    for (uint64_t i = 0; i < n; i++) { visits[in[i]]++; out[i] = (uint32_t)f(in[i]); }
}

static void check(uint64_t n) {
    memset((void *)visits, 0, n);
    char want[64], got[64] = "";
    uint64_t total = 0;
    for (uint64_t i = 0; i < n; i++) total += f(i);
    snprintf(want, sizeof want, "%llu = %llu\n", (unsigned long long)n, (unsigned long long)total);
    char label[32];
    snprintf(label, sizeof label, "%llu", (unsigned long long)n);
    FILE *all = stdout, *out = tmpfile();
    stdout = out;
    fire_parallel(label, NULL, n, 1, scalar, vector, NULL, 1);
    stdout = all;
    rewind(out);
    if (!fgets(got, sizeof got, out) || strcmp(got, want)) { printf("wrong total: got %swant %s", got, want); exit(1); }
    fclose(out);
    for (uint64_t i = 0; i < n; i++) if (visits[i] != 1) {
        printf("range(%llu) visited %llu %d times\n", (unsigned long long)n, (unsigned long long)i, visits[i]); exit(1);
    }
}

int main(void) {
#ifdef CHECK_PAIR
    extern void check_sum_pair(Scalar, Vector);
    check_sum_pair(scalar, vector);
#endif
    const uint64_t edges[] = {4, 32, 4096, 16384, 32768, 65536, 262144, 1048576, 1052672};
    for (uint64_t n = 0; n < 70; n++) check(n);
    for (size_t i = 0; i < sizeof edges / sizeof *edges; i++)
        for (uint64_t d = 0; d < 9; d++) check(edges[i] + d - 4);
    srandom(1);
    for (int i = 0; i < 150; i++) check((uint64_t)random() % (i % 2 ? 40000 : 700000));
    check(MOST - 1); check(MOST);
    puts("ok");
}
'''

PROGRAM = '''@parallel
def low(x: u64) : u64
  requires x < 16_777_216
:= if x < 100 then x * x + 1 else x * 3 + 7
@parallel
def wide(x: u64) : u64
  requires x < 16_777_216
:= if x * 7 < 90_000_001 then x * 200 + 95 else x * 255 + 1
#eval range(0).map(low).sum()
#eval range(31).map(low).sum()
#eval range(1003).map(low).sum()
#eval range(4097).map(low).sum()
#eval range(4098).map(low).sum()
#eval range(4099).map(low).sum()
#eval range(1_000_003).map(low).sum()
#eval range(16_777_216).map(wide).sum()
#eval range(16_777_215).map(low).sum()
#eval range(7).map(low)
#eval [5, 0, 99, 100, 7].map(low).sum()
'''


def expected() -> list[str]:
    def low(n):
        k = min(n, 100)
        return sum(x * x + 1 for x in range(k)) + sum(range(k, n)) * 3 + 7 * (n - k)
    def wide(n):
        k = min(n, (90_000_001 + 6) // 7)
        return sum(range(k)) * 200 + 95 * k + sum(range(k, n)) * 255 + (n - k)
    return ['0', str(low(31)), str(low(1003)), str(low(4097)), str(low(4098)), str(low(4099)),
            str(low(1_000_003)), str(wide(16_777_216)), str(low(16_777_215)),
            '[1, 2, 5, 10, 17, 26, 37]', str(26 + 1 + 9802 + 307 + 50)]


ATOMIC_ADD = 'atomic_fetch_add_explicit(&s->total, total, memory_order_relaxed);'
TSAN = ('-g', '-fsanitize=thread', '-DCHECK_PAIR')

FAULTS = [
    ('call the vector with zero lanes', 'if (lanes) s->vector(in, out, lanes);', 's->vector(in, out, lanes);'),
    ('skip the scalar tail', 'for (uint64_t i = lanes; i < n; i++) out[i]', 'for (uint64_t i = n; i < n; i++) out[i]'),
    ('drop the short last block', '(count + BLOCK - 1) / BLOCK', 'MAX(1, count / BLOCK)'),
    ('overlap two chunks', '(chunk + 1) / s->chunks;', '(chunk + 1) / s->chunks + (chunk + 1 < s->chunks);'),
    ('leave a gap between chunks', 'block = s->blocks * chunk / s->chunks;', 'block = (s->blocks * chunk + s->chunks - 1) / s->chunks;'),
    ('add without an atomic', ATOMIC_ADD, '*(volatile uint64_t *)&s->total = *(volatile uint64_t *)&s->total + total;'),
    ('restart each block at zero', '(uint32_t)(first + i)', '(uint32_t)i'),
    ('keep only 32 bits of a block', 'uint32_t in[BLOCK], out[BLOCK];\n    uint64_t total', 'uint32_t in[BLOCK], out[BLOCK];\n    uint32_t total'),
]


def run_harness(work: Path, name: str, source: str, *flags: str) -> tuple[int, str]:
    here = work / name
    here.mkdir()
    (here / 'parallel.m').write_text(source + (PAIR if '-DCHECK_PAIR' in flags else ''))
    (here / 'main.c').write_text(HARNESS)
    subprocess.run(['xcrun', 'clang', '-O2', '-fobjc-arc', *flags, f'-I{ROOT / "runtime"}', str(here / 'parallel.m'),
                    str(ROOT / 'runtime/metal.m'), str(here / 'main.c'), '-framework', 'Foundation', '-framework', 'Metal',
                    '-o', str(here / 'run')], check=True, capture_output=True)
    env = {k: v for k, v in os.environ.items() if k not in ('FIRE_BACKEND', 'FIRE_TRACE')}
    if '-fsanitize=thread' in flags:
        env['TSAN_OPTIONS'] = 'halt_on_error=1:abort_on_error=0'
    r = subprocess.run([str(here / 'run')], capture_output=True, text=True, timeout=120, env=env)
    return r.returncode, (r.stdout + r.stderr).strip()


def main() -> int:
    if (platform.system(), platform.machine()) != ('Darwin', 'arm64'):
        print('SKIP: numeric map evaluations run on macOS ARM64 only')
        return 0
    source = (ROOT / 'runtime/parallel.m').read_text()
    with tempfile.TemporaryDirectory(prefix='fire-map-sum-') as td:
        work = Path(td)
        code, out = run_harness(work, 'plain', source)
        assert (code, out) == (0, 'ok'), f'exit {code}: {out}'
        code, out = run_harness(work, 'tsan', source, *TSAN)
        assert (code, out) == (0, 'ok'), f'ThreadSanitizer: exit {code}: {out[:4000]}'

        (work / 'sums.fire').write_text(PROGRAM)
        subprocess.run([str(ROOT / 'firec'), 'build', str(work / 'sums.fire'), '-o', str(work / 'sums')], check=True,
                       capture_output=True)
        for backend in ('auto', 'scalar', 'neon', 'metal'):
            got = subprocess.check_output([str(work / 'sums')], text=True, env={**os.environ, 'FIRE_BACKEND': backend})
            values = [line.split(' = ', 1)[1] for line in got.splitlines()]
            assert values == expected(), (backend, values, expected())

        def plant(item):
            k, (name, old, new) = item
            assert source.count(old) == 1, f'{name}: the planted fault no longer applies'
            flags = TSAN if old == ATOMIC_ADD else ()
            code, out = run_harness(work, f'fault{k}', source.replace(old, new), *flags)
            if old == ATOMIC_ADD:
                if not code or 'ThreadSanitizer: data race' not in out:
                    raise AssertionError(f'{name}: expected a data race, exit {code}: {out[:1600]}')
                return name, 'ThreadSanitizer: data race'
            if not code:
                raise AssertionError(f'planted fault survived: {name}')
            return name, out.splitlines()[0]

        with ThreadPoolExecutor(3) as pool:
            for name, how in pool.map(plant, enumerate(FAULTS)):
                print(f'  caught "{name}": {how}')
    print(f'PASS: range sums visit every index once, agree on every backend, no data races, {len(FAULTS)} planted faults caught')
    return 0


if __name__ == '__main__':
    sys.exit(main())
