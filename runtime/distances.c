// Bounded pair scheduling only. The checked Fire program supplies the cell
// computation for every backend, including the tail of each vector sweep.
#if defined(FIRE_GRID_CPU_ONLY) && !defined(_WIN32) && !defined(_POSIX_C_SOURCE)
#define _POSIX_C_SOURCE 200809L
#define _DARWIN_C_SOURCE // Keeps sysconf's processor count visible on macOS.
#endif
#include "grid.h"
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifndef _WIN32
#include <pthread.h>
#include <stdatomic.h>
#include <unistd.h>
#endif

#ifdef FIRE_GRID_CPU_ONLY
static const char *fire_backend(void) {
    const char *mode = getenv("FIRE_BACKEND");
    return mode ? mode : "auto";
}

#ifdef _WIN32
#include <windows.h>
static uint64_t fire_clock(void) {
    LARGE_INTEGER ticks, rate;
    if (!QueryPerformanceFrequency(&rate) || rate.QuadPart <= 0 ||
        !QueryPerformanceCounter(&ticks) || ticks.QuadPart < 0) return 0;
    const uint64_t hz = (uint64_t)rate.QuadPart, t = (uint64_t)ticks.QuadPart;
    // Convert the remainder separately so a long uptime doesn't overflow.
    return (t / hz) * 1000000000 + (t % hz) * 1000000000 / hz;
}
#else
#include <time.h>
static uint64_t fire_clock(void) {
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t)) return 0;
    return (uint64_t)t.tv_sec * 1000000000 + (uint64_t)t.tv_nsec;
}
#endif
#else
#include "plan.h"
#endif

#if defined(__x86_64__) || defined(_M_X64)
#define GRID_VECTOR "simd"
#else
#define GRID_VECTOR "neon"
#endif

enum { MAX_WORDS = 88, MAX_BYTES = 750 };

static int valid_word(Word word) {
    if (!word.data || word.length > MAX_BYTES) return 0;
    for (uint64_t i = 0; i < word.length; i++)
        if (word.data[i] > 127) return 0;
    return 1;
}

static uint64_t grid(Word column, Word row, Sweep sweep) {
    const uint64_t m = column.length, n = row.length;
    if (!m) return n;
    uint8_t reversed[MAX_BYTES];
    for (uint64_t i = 0; i < n; i++) reversed[i] = row.data[n - 1 - i];

    uint16_t ring[3][MAX_BYTES + 1];
    uint16_t *past = ring[0], *prev = ring[1], *curr = ring[2];
    past[0] = 0;
    for (uint64_t k = 2; k <= m + n; k++) {
        // At column j on diagonal k the row is k-j. Intersect 1..m with
        // 1 <= k-j <= n. Each preceding diagonal retains its edge cells
        // for the next iteration's diag reads. Both indices fit in 0..750.
        const uint64_t first = k > n ? k - n : 1;
        const uint64_t last = k > m ? m : k - 1;
        const uint64_t width = last - first + 1;
        if (k - 1 <= n) prev[0] = (uint16_t)(k - 1);
        if (k - 1 <= m) prev[k - 1] = (uint16_t)(k - 1);

        // The two immutable views of prev may alias; curr is exclusive.
        sweep(curr + first, past + (first - 1), prev + first, prev + (first - 1),
              column.data + (first - 1), reversed + (n - (k - first)), width);
        uint16_t *reuse = past;
        past = prev;
        prev = curr;
        curr = reuse;
    }
    return prev[m];
}

static uint64_t matrix(Word column, Word row, Cell cell) {
    const uint64_t m = column.length, n = row.length;
    if (!m) return n;
    uint64_t rows[2][MAX_BYTES + 1];
    uint64_t *prev = rows[0], *curr = rows[1];
    for (uint64_t j = 0; j <= m; j++) prev[j] = j;
    for (uint64_t i = 1; i <= n; i++) {
        curr[0] = i;
        for (uint64_t j = 1; j <= m; j++) {
            curr[j] = cell(prev[j - 1], prev[j], curr[j - 1],
                           column.data[j - 1], row.data[i - 1]);
        }
        uint64_t *reuse = prev;
        prev = curr;
        curr = reuse;
    }
    return prev[m];
}

static uint64_t pair_count(uint64_t count, uint64_t ordered) {
    return count < 2 ? 0 : count * (count - 1) / (ordered ? 1 : 2);
}

typedef struct {
    const Word *words;
    uint64_t count, total;
    Sweep sweep;
    Cell cell;
    uint64_t *out; // Each entry names its pair until the distance replaces it.
} Pairs;

static void measure(const Pairs *p, uint64_t first, uint64_t end) {
    for (uint64_t k = first; k < end; k++) {
        const Word column = p->words[p->out[k] / p->count], row = p->words[p->out[k] % p->count];
        p->out[k] = p->cell ? matrix(column, row, p->cell) : grid(column, row, p->sweep);
    }
}

#ifndef _WIN32
typedef struct { Pairs pairs; uint64_t step; _Atomic uint64_t next; } Shared;

// Pairs differ in size, so workers claim a few at a time. Joining publishes them.
static void *worker(void *arg) {
    Shared *s = arg;
    for (uint64_t k; (k = atomic_fetch_add_explicit(&s->next, s->step, memory_order_relaxed)) < s->pairs.total;)
        measure(&s->pairs, k, s->pairs.total - k < s->step ? s->pairs.total : k + s->step);
    return NULL;
}

static void measure_on_cores(const Pairs *pairs) {
    enum { MAX_THREADS = 16 };
    const long cpus = sysconf(_SC_NPROCESSORS_ONLN);
    uint64_t count = cpus > MAX_THREADS ? MAX_THREADS : cpus > 0 ? (uint64_t)cpus : 1, started = 0;
    if (count > pairs->total) count = pairs->total;
    Shared shared = {*pairs, pairs->total / 1024 + 1, 0};
    pthread_t threads[MAX_THREADS - 1];
    while (started + 1 < count && !pthread_create(&threads[started], NULL, worker, &shared)) ++started;
    worker(&shared); // Covers every pair if no thread starts.
    while (started) pthread_join(threads[--started], NULL);
}
#else
static void measure_on_cores(const Pairs *pairs) { measure(pairs, 0, pairs->total); }
#endif

// Callers validate the input before scheduling. At most 88*87 results; the
// same allocation first holds the job list, for Metal and for CPU threads.
static uint64_t *run(const Word *words, uint64_t count, uint64_t ordered, Sweep sweep, Cell cell, int cores) {
#ifdef FIRE_GRID_CPU_ONLY
    if (!sweep && !cell) return NULL;
#endif
    const uint64_t total = pair_count(count, ordered);
    uint64_t *out = malloc(total * sizeof(*out));
    if (!out) return NULL;
    uint64_t k = 0;
    for (uint64_t i = 0; i < count; i++) {
        for (uint64_t j = ordered ? 0 : i + 1; j < count; j++) {
            if (i == j) continue;
            const uint64_t col = words[i].length <= words[j].length ? i : j;
            const uint64_t row = col == i ? j : i;
            out[k++] = col * count + row;
        }
    }
#ifndef FIRE_GRID_CPU_ONLY
    if (!sweep && !cell) {
        if (fire_metal_run(words, count, out, total)) return out;
        free(out);
        return NULL;
    }
#endif
    const Pairs pairs = {words, count, total, sweep, cell, out};
    if (cores) measure_on_cores(&pairs);
    else measure(&pairs, 0, total);
    return out;
}

static int valid_pairs(const Word *words, uint64_t count, uint64_t ordered) {
    if (!words || count < 2 || count > MAX_WORDS || ordered > 1) return 0;
    for (uint64_t i = 0; i < count; i++)
        if (!valid_word(words[i])) return 0;
    return 1;
}

uint64_t *fire_grid_run(const Word *words, uint64_t count, uint64_t ordered, Sweep sweep) {
    if (!valid_pairs(words, count, ordered)) return NULL;
    return run(words, count, ordered, sweep, NULL, 0);
}

uint64_t *fire_matrix_run(const Word *words, uint64_t count, uint64_t ordered, Cell cell) {
    if (!cell || !valid_pairs(words, count, ordered)) return NULL;
    return run(words, count, ordered, NULL, cell, 0);
}

static void fatal(const char *reason) {
    fprintf(stderr, "Fire parallel: %s\n", reason);
    exit(1);
}

static void dispatch(const uint32_t *data, uint64_t count, uint64_t sum, uint64_t ordered,
                     Sweep scalar, Sweep vector, const char *shader, const char *name, Cell cell) {
    const char *mode = fire_backend();
    const uint64_t start = getenv("FIRE_TRACE") ? fire_clock() : 0;
    const int automatic = !strcmp(mode, "auto");
    const int metal = !strcmp(mode, "metal");
    const int simd = !strcmp(mode, GRID_VECTOR) || !strcmp(mode, "simd");
    if (!automatic && !metal && !simd && strcmp(mode, "scalar"))
        fatal("expected auto, scalar, " GRID_VECTOR " or metal");
    if ((!cell && (!scalar || !vector)) || (count && !data) || count > MAX_WORDS || ordered > 1 || sum > 1)
        fatal("invalid pair map");
    Word words[MAX_WORDS];
    uint64_t cells = 0, bytes = 0;
    for (uint64_t i = 0; i < count; i++) {
        const uint32_t n = *data++;
        words[i] = (Word){(const uint8_t *)data, n};
        if (!valid_word(words[i]) || words[i].data[n] != 0) fatal("invalid ASCII word");
        data += n / 4 + 1;
        cells += bytes * n;
        bytes += n;
    }
    if (ordered) cells *= 2;
    const uint64_t total = pair_count(count, ordered);
    const char *used = "scalar";
    uint64_t *out = NULL;
#ifdef FIRE_GRID_CPU_ONLY
    (void)shader;
#else
    if (total && vector && shader && (metal || (automatic && cells >= 200000000)) && fire_metal_init(shader)) {
        out = run(words, count, ordered, NULL, NULL, 0);
        if (out) used = "metal";
    }
#endif
    if (total && !out) {
        if (cell) {
            // A cell may call checked definitions that need the main stack.
            out = run(words, count, ordered, NULL, cell, 0);
        } else {
            const int use_vector = simd || ((automatic || metal) && cells >= 65536);
            // Threads start in well under the time this many cells take.
            out = run(words, count, ordered, use_vector ? vector : scalar, NULL, use_vector && cells >= 1048576);
            if (use_vector) used = GRID_VECTOR;
        }
        if (!out) fatal("cannot allocate distances");
    }
    printf("%s.map(%s)%s = ", ordered ? "orderedPairs" : "pairs", name, sum ? ".sum()" : "");
    uint64_t value = 0;
    if (!sum) putchar('[');
    for (size_t i = 0; i < total; i++) {
        if (sum) value += out[i];
        else printf("%s%" PRIu64, i ? ", " : "", out[i]);
    }
    if (sum) printf("%" PRIu64 "\n", value);
    else puts("]");
    free(out);
    if (start) fprintf(stderr, "pairs: n=%" PRIu64 " cells=%" PRIu64 " requested=%s used=%s ns=%" PRIu64 "\n",
                       total, cells, mode, used, fire_clock() - start);
}

void fire_distances(const uint32_t *data, uint64_t count, uint64_t sum, uint64_t ordered,
                    Sweep scalar, Sweep vector, const char *shader, const char *name) {
    dispatch(data, count, sum, ordered, scalar, vector, shader, name, NULL);
}

void fire_distances_cell(const uint32_t *data, uint64_t count, uint64_t sum, uint64_t ordered,
                         Cell cell, const char *name) {
    dispatch(data, count, sum, ordered, NULL, NULL, NULL, name, cell);
}
