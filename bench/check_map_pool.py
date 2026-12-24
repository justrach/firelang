#!/usr/bin/env python3
"""Check how runtime/heap.c spreads maps over threads.

A C harness calls the real runtime. Every index must run exactly once, for
short, long, cheap, costly and uneven maps, alone, nested and from several
threads at once. On Linux it also checks the worker pool: cheap maps start no
thread, costly ones share a fixed set, callbacks keep the caller's signal mask,
idle workers block signals, and a forked child gets a pool of its own, even when
it may not start every thread. ThreadSanitizer repeats the run where it is available.
Each planted fault must fail, which shows that these checks can.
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
POOL = platform.system() == 'Linux'

HARNESS = r'''
#define _DEFAULT_SOURCE
#include "heap.h"
#include "os.h"
#include <pthread.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

FireBuffer *fire_heap_new(uint64_t);
uint64_t fire_heap_drop(FireBuffer *);
FireBuffer *fire_heap_map(FireBuffer *, const FireBuffer *, uint64_t (*)(uint64_t));
FireBuffer *fire_heap_map_in_place(FireBuffer *, uint64_t (*)(uint64_t));
typedef uint64_t (*Each)(uint64_t, FireBuffer *);
FireBuffer *fire_heap_for(FireBuffer *, uint64_t, Each, uint64_t, uint64_t, uint64_t, uint64_t);
FireByteBuf *fire_heap_rows(FireByteBuf *, uint64_t, uint64_t, uint64_t (*)(uint64_t, FireMutBytes *, uint64_t, uint64_t, uint64_t, uint64_t),
                            uint64_t, uint64_t, uint64_t, uint64_t);
uint64_t fire_heap_sum(uint64_t, uint64_t (*)(uint64_t, uint64_t, uint64_t, uint64_t, uint64_t), uint64_t, uint64_t, uint64_t, uint64_t);
FireBuffer *fire_heap_for_range(FireBuffer *, uint64_t, void (*)(uint64_t, FireBuffer *, uint64_t));

// The pool sees this clock, which only callbacks advance. A busy machine then
// cannot change which maps look worth sharing.
static _Atomic uint64_t clock_ns;
static _Atomic int threads;
static int allowed = 1000; // Thread creation fails after this many.
#ifdef COUNT_THREADS
// A worker holds the lock on its way to sleep. Lingering there makes that
// moment long enough for the main thread to fork in the middle of it.
static _Atomic int linger;
int lingering_wait(pthread_cond_t *c, pthread_mutex_t *m) {
    if (linger) usleep(300);
    return pthread_cond_wait(c, m);
}
int callback_clock(clockid_t id, struct timespec *t) {
    (void)id;
    const uint64_t ns = clock_ns;
    *t = (struct timespec){(time_t)(ns / 1000000000), (long)(ns % 1000000000)};
    return 0;
}
int counted_create(pthread_t *t, const pthread_attr_t *a, void *(*f)(void *), void *x) {
    if (threads >= allowed) return 11;
    ++threads;
    return pthread_create(t, a, f, x);
}
#endif

#define NEED(ok, ...) do { if (!(ok)) { printf(__VA_ARGS__); putchar('\n'); fflush(stdout); _exit(1); } } while (0)

static FireBuffer *par_for(FireBuffer *b, uint64_t n, Each each) { return fire_heap_for(b, n, each, 0, 0, 0, 0); }
static uint64_t work(uint64_t x, uint64_t rounds) {
    clock_ns += rounds;
    while (rounds--) x = (x ^ (x >> 13)) * 0x9E3779B97F4A7C15u + 1;
    return x;
}
static uint64_t cheap(uint64_t x) { return work(x, 1); }
static uint64_t costly(uint64_t x) { return work(x, 2000); }
static uint64_t mark(uint64_t i, FireBuffer *b) { ++clock_ns; return __atomic_fetch_add(&b->words[i], 1, __ATOMIC_SEQ_CST); }
static void marks(uint64_t i, FireBuffer *b, uint64_t end) { while (i < end) mark(i++, b); }
static uint64_t slowMark(uint64_t i, FireBuffer *b) { return work(i, 2000) ^ mark(i, b); }
// Claims to be slow but is not, so its map ends before late workers arrive.
static uint64_t briefMark(uint64_t i, FireBuffer *b) { clock_ns += 2000; return mark(i, b); }
static uint64_t lateMark(uint64_t i, FireBuffer *b) { return mark(i, b) ^ (i * 4 > b->length ? work(i, 4000) : 0); }

// Four shared values reach every row and every term, whichever thread runs it.
static uint64_t row(uint64_t i, FireMutBytes *r, uint64_t a, uint64_t b, uint64_t c, uint64_t d) {
    for (uint64_t k = 0; k < r->len; k++) ((uint8_t *)r->ptr)[k] += (uint8_t)(i * a + k * b + c + d);
    return work(i, 2000);
}
static uint64_t term(uint64_t i, uint64_t a, uint64_t b, uint64_t c, uint64_t d) { return work(i, 2000), i * a + b + c + d; }

static void once(const char *what, FireBuffer *b, uint64_t n) {
    for (uint64_t i = 0; i < n; i++) NEED(b->words[i] == 1, "%s of %llu ran index %llu %llu times", what,
        (unsigned long long)n, (unsigned long long)i, (unsigned long long)b->words[i]);
    fire_heap_drop(b);
}
static void all_forms(uint64_t n) {
    FireBuffer *src = fire_heap_new(n), *dst = fire_heap_new(n);
    for (uint64_t i = 0; i < n; i++) src->words[i] = i;
    fire_heap_map(dst, src, cheap);
    fire_heap_map_in_place(dst, costly);
    for (uint64_t i = 0; i < n; i++) NEED(dst->words[i] == costly(cheap(i)), "map of %llu is wrong at %llu",
        (unsigned long long)n, (unsigned long long)i);
    fire_heap_drop(src); fire_heap_drop(dst);
    once("parFor", par_for(fire_heap_new(n), n, mark), n);
    once("range parFor", fire_heap_for_range(fire_heap_new(n), n, marks), n);
    once("costly parFor", par_for(fire_heap_new(n), n, slowMark), n);
    once("uneven parFor", par_for(fire_heap_new(n), n, lateMark), n);
    uint8_t *bytes = calloc(n * 3 + 1, 1);
    FireByteBuf rows = {.data = bytes, .len = n * 3 + 1};
    fire_heap_rows(&rows, n, 3, row, 7, 5, 3, 1);
    for (uint64_t i = 0; i < n * 3; i++) NEED(bytes[i] == (uint8_t)(i / 3 * 7 + i % 3 * 5 + 4), "parRows of %llu is wrong at byte %llu",
        (unsigned long long)n, (unsigned long long)i);
    NEED(!bytes[n * 3], "parRows wrote past the last row");
    free(bytes);
    const uint64_t sum = fire_heap_sum(n, term, 7, 5, 3, 1), want = n ? n * (n - 1) / 2 * 7 + n * 9 : 0;
    NEED(sum == want, "parSum of %llu is %llu, not %llu", (unsigned long long)n, (unsigned long long)sum, (unsigned long long)want);
}

static uint64_t nested(uint64_t i, FireBuffer *b) {
    if (i % 512 == 0) once("nested parFor", par_for(fire_heap_new(2048), 2048, slowMark), 2048);
    return mark(i, b);
}
static void *concurrent(void *seed) {
    const uint64_t k = (uint64_t)(uintptr_t)seed;
    for (uint64_t r = 0; r < ROUNDS; r++) all_forms(1024 + (k * 7919 + r * 104729) % 3000);
    return NULL;
}

static __thread int seen;
static _Atomic int workers;
static uint64_t here(uint64_t i, FireBuffer *b) {
    if (!seen) { seen = 1; ++workers; }
    return slowMark(i, b);
}

static _Atomic int wrong_masks;
static uint64_t maskMark(uint64_t i, FireBuffer *b) {
    sigset_t mask;
    pthread_sigmask(SIG_BLOCK, NULL, &mask);
    if (!sigismember(&mask, SIGUSR2) || sigismember(&mask, SIGTERM)) ++wrong_masks;
    return slowMark(i, b);
}

int main(void) {
    const long cpus = sysconf(_SC_NPROCESSORS_ONLN);
    const uint64_t sizes[] = {0, 1, 511, 1023, 1024, 1025, 4096, 5456, 5457, 20011};
#ifdef COUNT_THREADS
    // Usefulness first: a cheap map stays here, a costly one gets help.
    for (int i = 0; i < 1000; i++) once("cheap parFor", par_for(fire_heap_new(1024), 1024, mark), 1024);
    NEED(threads == 0, "1,000 cheap maps started %d threads", threads);
#endif
    if (cpus > 1) {
        for (int i = 0; i < 200 && workers < 2; i++) once("shared parFor", par_for(fire_heap_new(1024), 1024, here), 1024);
        NEED(workers > 1, "a costly map of 1,024 stayed on one thread");
    }
    for (size_t i = 0; i < sizeof sizes / sizeof *sizes; i++) all_forms(sizes[i]);
    once("outer parFor", par_for(fire_heap_new(8192), 8192, nested), 8192);
    pthread_t t[4];
    for (uintptr_t i = 0; i < 4; i++) NEED(!pthread_create(&t[i], NULL, concurrent, (void *)i), "no thread");
    for (int i = 0; i < 4; i++) pthread_join(t[i], NULL);
#ifdef COUNT_THREADS
    const int most = cpus < 16 ? (int)cpus - 1 : 15;
    NEED(threads <= most, "%d threads started, expected at most %d", threads, most);
    // Callbacks see the caller's signal mask, on every thread.
    sigset_t one, pending;
    sigemptyset(&one); sigaddset(&one, SIGUSR2);
    pthread_sigmask(SIG_BLOCK, &one, NULL);
    for (int i = 0; i < 50; i++) once("masked parFor", par_for(fire_heap_new(1024), 1024, maskMark), 1024);
    NEED(!wrong_masks, "%d callbacks ran with another signal mask", wrong_masks);
    // A signal sent to the process must wait for a thread that accepts it.
    sigemptyset(&one); sigaddset(&one, SIGUSR1);
    pthread_sigmask(SIG_BLOCK, &one, NULL);
    kill(getpid(), SIGUSR1); usleep(20000);
    sigpending(&pending);
    NEED(sigismember(&pending, SIGUSR1) == 1, "an idle worker took a signal");
#ifndef SANITIZED
    // Fork while workers of the last map may still be on their way to sleep. The
    // child has none of them. It must finish, and start threads if it is allowed.
    for (int i = 0; i < 150; i++) {
        linger = 1;
        once("parFor before fork", par_for(fire_heap_new(1024), 1024, briefMark), 1024);
        const pid_t child = fork();
        if (!child) {
            alarm(5);
            linger = 0;
            threads = 0;
            allowed = i % 3 ? 1000 : i % 2 * 2; // None, two or all.
            once("parFor after fork", par_for(fire_heap_new(1024), 1024, slowMark), 1024);
            if (cpus > 2) NEED(allowed < 1000 ? threads == allowed : threads > 1, "a child started %d threads", threads);
            if (i % 50 == 1) all_forms(5456);
            _exit(0);
        }
        int status = 1;
        NEED(waitpid(child, &status, 0) == child && status == 0, "fork %d: a map in the child failed (status %d)", i, status);
    }
#endif
#endif
    puts("ok");
    return 0;
}
'''

# Text of runtime/heap.c, its broken replacement and what must notice.
FAULTS = [
    ('return before workers finish', 'while (pool.active) pthread_cond_wait', 'while (0) pthread_cond_wait'),
    ('drop the last block', 'if (s.first >= s.end) return 0;', 'if (s.first + job->step >= s.end) return 0;'),
    ('run a block past its end', 'if (s.end - s.first > job->step) s.end = s.first + job->step;', 's.end = s.first + job->step;'),
    ('lose the sum of other threads', 'atomic_fetch_add_explicit(&job->total, sum,', 'atomic_store_explicit(&job->total, sum,'),
    ('lose the sum before the threads', '.total = total}', '.total = 0}'),
    ('admit two maps at once', 'while (pthread_mutex_trylock(&pool.busy))', 'if (pthread_mutex_trylock(&pool.busy) && 0)'),
    ('start threads for every map', 'if (pool.threads >= want) return;', 'pool.threads = 0;'),
    ('wake the pool for every map', 'if (spent >= ALONE ||', 'if (spent + 1 ||'),
    ('never wake the pool', 'if (count < 2) return', 'if (count < 17) return'),
    ('wait for a worker to join', 'add_threads(count - 1);',
     'add_threads(count - 1); pthread_mutex_lock(&pool.lock); '
     'while (pool.seats && !pool.active) pthread_cond_wait(&pool.idle, &pool.lock); pthread_mutex_unlock(&pool.lock);'),
    ('let idle workers take signals', 'pthread_sigmask(SIG_SETMASK, &pool.all, NULL);\n        pthread_mutex_lock', 'pthread_mutex_lock'),
    ('block signals in callbacks', 'pthread_sigmask(SIG_SETMASK, &pool.mask, NULL);\n        while', 'while'),
    ('share the pool with a child', 'if (!guarded && pthread_atfork(NULL, NULL, reset_in_child)) return;', ''),
    ('copy a held lock into a child', '    pthread_mutex_init(&pool.lock, NULL);\n', ''),
]


def build_and_run(work: Path, name: str, source: str, sanitize: bool = False, limit: int = 60) -> tuple[int, str]:
    here = work / name
    here.mkdir()
    (here / 'heap.c').write_text(source)
    for header in ('heap.h', 'os.h'):
        (here / header).write_text((ROOT / 'runtime' / header).read_text())
    (here / 'main.c').write_text(HARNESS)
    cc = [os.environ.get('CC', 'cc'), '-O2', '-pthread', f'-DROUNDS={2 if sanitize else 8}']
    if sanitize:
        cc += ['-g', '-fsanitize=thread', '-DSANITIZED']
    count = ['-DCOUNT_THREADS'] if POOL else []
    swap = ['-Dpthread_create=counted_create', '-Dclock_gettime=callback_clock', '-Dpthread_cond_wait=lingering_wait'] if POOL else []
    subprocess.run([*cc, *swap, '-c', str(here / 'heap.c'), '-o', str(here / 'heap.o')], check=True, capture_output=True)
    subprocess.run([*cc, *count, str(here / 'main.c'), str(here / 'heap.o'), '-o', str(here / 'run')], check=True, capture_output=True)
    command = [str(here / 'run')]
    if sanitize and POOL:
        command = ['setarch', '-R', *command]  # Older sanitizers reject some address layouts.
    try:
        r = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=limit)
    except subprocess.TimeoutExpired:
        return 124, 'timed out'
    return r.returncode, (r.stdout + r.stderr).strip()


def main() -> int:
    source = (ROOT / 'runtime/heap.c').read_text()
    with tempfile.TemporaryDirectory(prefix='fire-map-pool-') as td:
        work = Path(td)
        for i in range(3):
            code, out = build_and_run(work, f'plain{i}', source)
            assert (code, out) == (0, 'ok'), f'exit {code}: {out}'
        note = 'ThreadSanitizer unavailable'
        try:
            code, out = build_and_run(work, 'tsan', source, sanitize=True)
            assert (code, out) == (0, 'ok'), f'ThreadSanitizer: exit {code}: {out[:4000]}'
            note = 'no data races'
        except (subprocess.CalledProcessError, FileNotFoundError):
            if os.environ.get('CI') and POOL:
                raise
        if not POOL:
            print(f'PASS: every map index runs once, {note} (the worker pool is Linux only)')
            return 0

        def plant(item):
            k, (name, old, new) = item
            assert source.count(old) == 1, f'{name}: the planted fault no longer applies'
            for i in range(5):
                code, out = build_and_run(work, f'fault{k}-{i}', source.replace(old, new), limit=12)
                if code:
                    return name, out.splitlines()[-1] if out else f'exit {code}'
            raise AssertionError(f'planted fault survived: {name}')

        with ThreadPoolExecutor(4) as pool:
            for name, how in pool.map(plant, enumerate(FAULTS)):
                print(f'  caught "{name}": {how[:110]}')
        print(f'PASS: every map index runs once, {note}, {len(FAULTS)} planted faults caught')
    return 0


if __name__ == '__main__':
    sys.exit(main())
