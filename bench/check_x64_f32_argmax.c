#define _GNU_SOURCE
#include <float.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

typedef struct {
    const uint32_t *ptr;
    uint64_t len;
} FireWords;

typedef struct {
    uint64_t value;
    uint64_t ok;
} FireResult;

extern FireResult fire_greedy_f32(const FireWords *logits);
extern FireResult fire_greedy_ref(const FireWords *logits);

static uint64_t ns_now(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ULL + (uint64_t)ts.tv_nsec;
}

static int cmp_u64(const void *a, const void *b) {
    uint64_t va = *(const uint64_t *)a;
    uint64_t vb = *(const uint64_t *)b;
    return (va > vb) - (va < vb);
}

static void check_case(const char *label, const uint32_t *buf, size_t n) {
    FireWords w = { buf, (uint64_t)n };
    FireResult got = fire_greedy_f32(&w);
    FireResult ref = fire_greedy_ref(&w);
    if (got.ok != ref.ok || got.value != ref.value) {
        fprintf(stderr, "FAIL %s (n=%zu): got=(%llu, ok=%llu) ref=(%llu, ok=%llu)\n",
                label, n,
                (unsigned long long)got.value, (unsigned long long)got.ok,
                (unsigned long long)ref.value, (unsigned long long)ref.ok);
        exit(1);
    }
}

int main(void) {
    /* 1. Empty slice */
    uint32_t dummy = 0;
    check_case("empty", &dummy, 0);

    /* 2. Exhaustive lengths 1..97 with guard pages before and after */
    long pg = sysconf(_SC_PAGESIZE);
    uint8_t *region = mmap(NULL, (size_t)pg * 3, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (region == MAP_FAILED) { perror("mmap"); return 1; }
    if (mprotect(region, (size_t)pg, PROT_NONE) != 0) { perror("mprotect lo"); return 1; }
    if (mprotect(region + (size_t)pg * 2, (size_t)pg, PROT_NONE) != 0) { perror("mprotect hi"); return 1; }
    uint32_t *page = (uint32_t *)(region + pg);
    size_t page_words = (size_t)pg / 4;

    uint32_t rng = 0x12345678u;
    for (size_t n = 1; n <= 97; ++n) {
        uint32_t *tail_ptr = page + page_words - n;
        for (size_t k = 0; k < n; ++k) {
            rng ^= rng << 13; rng ^= rng >> 17; rng ^= rng << 5;
            uint32_t v = (rng % 7 == 0) ? 0x80000000u :
                         (rng % 7 == 1) ? 0x00000000u :
                         (rng % 7 == 2) ? 0xFF7FFFFFu :
                         (rng % 7 == 3) ? 0x7F7FFFFFu :
                         ((rng & 0x7FFFFFFFu) % 0x7F7FFFFFu);
            if (rng & 1) v ^= 0x80000000u;
            tail_ptr[k] = v;
        }
        check_case("tail_guard_page", tail_ptr, n);

        /* Also head-aligned near lower PROT_NONE guard page */
        memcpy(page, tail_ptr, n * 4);
        check_case("head_guard_page", page, n);
    }

    /* 3. Ties and special IEEE-754 patterns: -0.0 vs +0.0, subnormals, NaNs, +-Inf */
    uint32_t specials[] = {
        0xFF800000u, 0x7F800000u, 0x7FC00000u, 0x7F800001u, 0xFFC00001u,
        0x80000000u, 0x00000000u, 0x80000001u, 0x00000001u, 0xFF7FFFFFu, 0x7F7FFFFFu
    };
    uint32_t work[64];
    for (size_t si = 0; si < sizeof(specials) / sizeof(specials[0]); ++si) {
        for (size_t pos = 0; pos < 64; ++pos) {
            for (size_t i = 0; i < 64; ++i) work[i] = 0xBF800000u; /* -1.0f */
            work[pos] = specials[si];
            check_case("special_pos", work, 64);
        }
    }
    /* -0.0 followed by +0.0 across SIMD and tail boundaries */
    for (size_t first = 0; first < 63; ++first) {
        for (size_t i = 0; i < 64; ++i) work[i] = 0xBF800000u;
        work[first] = 0x80000000u;
        work[first + 1] = 0x00000000u;
        check_case("neg_zero_tie", work, 64);
    }

    /* 4. 2,000 randomized differential tests across mixed sizes */
    uint32_t *big = malloc(4096 * sizeof(uint32_t));
    for (int trial = 0; trial < 2000; ++trial) {
        rng ^= rng << 13; rng ^= rng >> 17; rng ^= rng << 5;
        size_t n = 1 + (rng % 4096);
        for (size_t i = 0; i < n; ++i) {
            rng ^= rng << 13; rng ^= rng >> 17; rng ^= rng << 5;
            uint32_t b = rng;
            if (trial % 50 != 0 && ((b >> 23) & 0xFFu) == 0xFFu) b &= ~0x00800000u;
            big[i] = b;
        }
        check_case("fuzz", big, n);
    }
    free(big);
    munmap(region, (size_t)pg * 3);

    /* 5. Paired benchmark at DeepSeek-V4.1 vocab size (129,280 floats) */
    const size_t V = 129280;
    uint32_t *logits = aligned_alloc(64, V * sizeof(uint32_t));
    for (size_t i = 0; i < V; ++i) {
        float x = -4.0f + 8.0f * ((float)(i % 1024) / 1024.0f);
        if (i == 98765) x = 42.5f;
        memcpy(&logits[i], &x, 4);
    }
    FireWords fw = { logits, (uint64_t)V };
    /* Warmup */
    for (int w = 0; w < 5; ++w) {
        if (fire_greedy_f32(&fw).value != 98765 || fire_greedy_ref(&fw).value != 98765) return 2;
    }

    enum { ROUNDS = 40 };
    uint64_t sse_ns[ROUNDS], ref_ns[ROUNDS];
    for (int r = 0; r < ROUNDS; ++r) {
        uint64_t t0 = ns_now();
        FireResult a = fire_greedy_f32(&fw);
        uint64_t t1 = ns_now();
        FireResult b = fire_greedy_ref(&fw);
        uint64_t t2 = ns_now();
        if (a.value != 98765 || b.value != 98765 || !a.ok || !b.ok) return 3;
        sse_ns[r] = t1 - t0;
        ref_ns[r] = t2 - t1;
    }
    qsort(sse_ns, ROUNDS, sizeof(uint64_t), cmp_u64);
    qsort(ref_ns, ROUNDS, sizeof(uint64_t), cmp_u64);
    double med_sse_us = (double)sse_ns[ROUNDS / 2] / 1000.0;
    double med_ref_us = (double)ref_ns[ROUNDS / 2] / 1000.0;
    printf("X64_F32_ARGMAX_OK vocab=%zu sse2_median_us=%.2f ref_median_us=%.2f speedup=%.2fx\n",
           V, med_sse_us, med_ref_us, med_ref_us / (med_sse_us > 0.0 ? med_sse_us : 0.001));
    free(logits);
    return 0;
}
