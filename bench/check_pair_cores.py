#!/usr/bin/env python3
"""Check how runtime/distances.c spreads pair distances over CPU cores.

A harness hands the runtime plain C kernels and compares every pair, in order,
with a separate whole-table reference. It also counts threads: only a SIMD
sweep of a million cells or more may start any, and the benchmark entry points
never do. ThreadSanitizer repeats the run. Compiled Fire programs then have to
agree on every CPU backend. Each planted fault must fail, which shows that
these checks can.
"""
from __future__ import annotations

import os
import platform
import random
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

HARNESS = r'''
#define _DEFAULT_SOURCE
#define _DARWIN_C_SOURCE
#include "grid.h"
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static _Atomic int threads;
static int refuse; // Let this many threads start, then fail. -1 allows all.
int counted_create(pthread_t *t, const pthread_attr_t *a, void *(*f)(void *), void *x) {
    if (refuse >= 0 && threads >= refuse) return 11;
    ++threads;
    return pthread_create(t, a, f, x);
}

static uint64_t cell(uint64_t diagonal, uint64_t above, uint64_t left, uint64_t x, uint64_t y) {
    uint64_t best = diagonal + (x != y);
    if (above + 1 < best) best = above + 1;
    return left + 1 < best ? left + 1 : best;
}
static void sweep(uint16_t *dst, const uint16_t *diagonal, const uint16_t *above, const uint16_t *left,
                  const uint8_t *column, const uint8_t *row, uint64_t n) {
    for (uint64_t i = 0; i < n; i++) dst[i] = (uint16_t)cell(diagonal[i], above[i], left[i], column[i], row[i]);
}

enum { MOST = 88, LONGEST = 750 };
static char text[MOST][LONGEST + 1];
static uint64_t length[MOST], want[MOST * MOST];

static uint64_t reference(uint64_t a, uint64_t b) {
    static uint64_t t[LONGEST + 1][LONGEST + 1];
    for (uint64_t i = 0; i <= length[a]; i++)
        for (uint64_t j = 0; j <= length[b]; j++)
            t[i][j] = !i ? j : !j ? i : cell(t[i-1][j-1], t[i-1][j], t[i][j-1], text[a][i-1], text[b][j-1]);
    return t[length[a]][length[b]];
}

static void check(uint64_t count, uint64_t longest, uint64_t ordered, const char *mode, int may_spread) {
    static uint32_t data[MOST * (LONGEST / 4 + 2)];
    Word words[MOST];
    uint32_t *p = data;
    uint64_t cells = 0, total = 0;
    for (uint64_t i = 0; i < count; i++) {
        length[i] = random() % 9 ? longest - (uint64_t)random() % (longest / 2 + 1) : (uint64_t)random() % 4;
        for (uint64_t k = 0; k < length[i]; k++) text[i][k] = (char)('a' + random() % 5);
        text[i][length[i]] = 0;
        words[i] = (Word){(const uint8_t *)text[i], length[i]};
        *p++ = (uint32_t)length[i];
        memset(p, 0, (length[i] / 4 + 1) * 4);
        memcpy(p, text[i], length[i]);
        p += length[i] / 4 + 1;
    }
    for (uint64_t i = 0; i < count; i++)
        for (uint64_t j = ordered ? 0 : i + 1; j < count; j++)
            if (i != j) { cells += length[i] * length[j]; want[total++] = reference(i, j); }

    setenv("FIRE_BACKEND", mode, 1);
    for (int kind = 0; kind < 4; kind++) { // SIMD list, SIMD sum, scalar cell, benchmark entry.
        threads = 0;
        uint64_t sum = 0, k = 0;
        if (kind == 3) {
            uint64_t *got = fire_grid_run(words, count, ordered, sweep);
            for (; k < total; k++) if (!got || got[k] != want[k]) { printf("benchmark entry is wrong at %llu\n", (unsigned long long)k); exit(1); }
            free(got);
        } else {
            FILE *all = stdout, *out = tmpfile();
            fflush(all);
            int keep = dup(1);
            dup2(fileno(out), 1);
            if (kind == 2) fire_distances_cell(data, count, 0, ordered, cell, "f");
            else fire_distances(data, count, (uint64_t)kind, ordered, sweep, sweep, NULL, "f");
            fflush(stdout);
            dup2(keep, 1); close(keep);
            rewind(out);
            int c;
            while ((c = fgetc(out)) != '=' && c != EOF) {}
            if (kind == 1) {
                unsigned long long got = 0;
                for (uint64_t i = 0; i < total; i++) sum += want[i];
                if (fscanf(out, " %llu", &got) != 1 || got != sum) { printf("sum is %llu, expected %llu\n", got, (unsigned long long)sum); exit(1); }
            } else for (; k < total; k++) {
                unsigned long long got = 0;
                if (fscanf(out, k ? ", %llu" : " [%llu", &got) != 1 || got != want[k]) {
                    printf("pair %llu of %llu is %llu, expected %llu\n", (unsigned long long)k, (unsigned long long)total, got, (unsigned long long)want[k]); exit(1);
                }
            }
            fclose(out);
        }
        const int spread = kind < 2 && may_spread && cells >= 1048576 && sysconf(_SC_NPROCESSORS_ONLN) > 1 && refuse;
        if (spread ? !threads || threads > 15 : threads != 0) {
            printf("%s, kind %d, %llu cells: %d threads\n", mode, kind, (unsigned long long)cells, threads); exit(1);
        }
    }
}

int main(void) {
    srandom(1);
    refuse = -1;
    for (int i = 0; i < 12; i++) check(2 + (uint64_t)random() % 87, 1 + (uint64_t)random() % 40, i % 2, "auto", 1);
    check(88, 60, 0, "auto", 1); check(88, 60, 1, "simd", 1); check(88, 60, 1, "scalar", 0);
    check(2, 750, 0, "auto", 1); check(3, 750, 1, "auto", 1); check(20, 700, 0, "auto", 1);
    refuse = 0; check(88, 60, 0, "auto", 1);
    refuse = 1; check(88, 60, 0, "auto", 1);
    puts("ok");
}
'''

FAULTS = [
    ('skip a pair per claim', 'measure(&s->pairs, k, s', 'measure(&s->pairs, k + (k > 0), s'),
    ('drop the last claim', '< s->step ? s->pairs.total : k', '< s->step ? k : k'),
    ('share the claim counter without an atomic',
     'atomic_fetch_add_explicit(&s->next, s->step, memory_order_relaxed)',
     '(*(volatile uint64_t *)&s->next += s->step) - s->step'),
    ('return before the threads finish', 'while (started) pthread_join(threads[--started], NULL);', 'while (started) pthread_detach(threads[--started]);'),
    ('leave the pairs to the threads', '    worker(&shared); // Covers', '    if (!started) return; // Covers'),
    ('spread a small map', 'cells >= 1048576);', 'cells >= 1);'),
    ('never spread', 'cells >= 1048576);', '0);'),
    ('spread the benchmark entry', 'return run(words, count, ordered, sweep, NULL, 0);', 'return run(words, count, ordered, sweep, NULL, 1);'),
    ('swap rows and columns', 'const uint64_t row = col == i ? j : i;', 'const uint64_t row = col == i ? i : j;'),
]


def run_harness(work: Path, name: str, source: str, *flags: str) -> tuple[int, str]:
    here = work / name
    here.mkdir()
    (here / 'distances.c').write_text(source)
    (here / 'main.c').write_text(HARNESS)
    cc = [os.environ.get('CC', 'cc'), '-O2', '-pthread', '-DFIRE_GRID_CPU_ONLY', f'-I{ROOT / "runtime"}', *flags]
    subprocess.run([*cc, '-Dpthread_create=counted_create', '-c', str(here / 'distances.c'), '-o', str(here / 'd.o')], check=True, capture_output=True)
    subprocess.run([*cc, str(here / 'main.c'), str(here / 'd.o'), '-o', str(here / 'run')], check=True, capture_output=True)
    command = [str(here / 'run')]
    if flags and platform.system() == 'Linux':
        command = ['setarch', '-R', *command]  # Older sanitizers reject some address layouts.
    try:
        r = subprocess.run(command, capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        return 124, 'timed out'
    return r.returncode, (r.stdout + r.stderr).strip()


def distance(a: str, b: str) -> int:
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        last, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            last, row[j] = row[j], min(last + (x != y), row[j] + 1, row[j - 1] + 1)
    return row[-1]


def check_program(work: Path) -> None:
    pick = random.Random(7)
    words = [''.join(pick.choice('abcde') for _ in range(pick.randint(30, 60))) for _ in range(45)]
    pairs = [distance(a, b) for i, a in enumerate(words) for b in words[i + 1:]]
    listed = '[' + ', '.join(f'"{w}"' for w in words) + ']'
    source = work / 'pairs.fire'
    source.write_text(f'#eval {listed}.pairs.map(levenshtein)\n#eval {listed}.orderedPairs.map(levenshtein).sum()\n')
    subprocess.run([str(ROOT / 'firec'), 'build', str(source), '-o', str(work / 'pairs')], check=True, capture_output=True)
    for backend in ('auto', 'scalar', 'simd'):
        got = subprocess.check_output([str(work / 'pairs')], text=True, env={**os.environ, 'FIRE_BACKEND': backend})
        values = [line.split(' = ', 1)[1] for line in got.splitlines()]
        assert values == [str(pairs), str(2 * sum(pairs))], f'{backend}: compiled program differs'


def main() -> int:
    source = (ROOT / 'runtime/distances.c').read_text()
    with tempfile.TemporaryDirectory(prefix='fire-pair-cores-') as td:
        work = Path(td)
        code, out = run_harness(work, 'plain', source)
        assert (code, out) == (0, 'ok'), f'exit {code}: {out}'
        code, out = run_harness(work, 'tsan', source, '-g', '-fsanitize=thread')
        assert (code, out) == (0, 'ok'), f'ThreadSanitizer: exit {code}: {out[:4000]}'
        check_program(work)

        def plant(item):
            k, (name, old, new) = item
            assert source.count(old) == 1, f'{name}: the planted fault no longer applies'
            for i in range(5):
                code, out = run_harness(work, f'fault{k}-{i}', source.replace(old, new))
                if code:
                    return name, out.splitlines()[0] if out else f'exit {code}'
            # A lost update is rare. The sanitizer must still see the race.
            code, out = run_harness(work, f'fault{k}-tsan', source.replace(old, new), '-g', '-fsanitize=thread')
            assert code, f'planted fault survived: {name}'
            return name, 'ThreadSanitizer report'

        with ThreadPoolExecutor(3) as pool:
            for name, how in pool.map(plant, enumerate(FAULTS)):
                print(f'  caught "{name}": {how}')
    print(f'PASS: pair distances match on every CPU backend, no data races, {len(FAULTS)} planted faults caught')
    return 0


if __name__ == '__main__':
    sys.exit(main())
