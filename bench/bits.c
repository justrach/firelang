/* Fire's edit distance: the scalar sweep, the SIMD sweep and the bit-parallel version, on both word
   lists and on random pairs, checked against a textbook implementation. */
#define _GNU_SOURCE
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "grid.h"

uint64_t *fire_lev(const uint64_t *, uint64_t, uint64_t), *fire_bits(const uint64_t *, uint64_t, uint64_t), *fire_bits2(const uint64_t *, uint64_t, uint64_t);
int fire_grid_main(void);
extern Sweep fire_vec;

#define DIE(...) do { fprintf(stderr, __VA_ARGS__); fputc('\n', stderr); exit(1); } while (0)
static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec * 1e9 + t.tv_nsec; }
static int cmpd(const void *a, const void *b) { double x = *(const double *)a, y = *(const double *)b; return x < y ? -1 : x > y; }
static uint64_t rnd(void) { static uint64_t s = 42; s ^= s << 13; s ^= s >> 7; s ^= s << 17; return s; }

static uint64_t ref_lev(const Word *x, const Word *y) {
    uint64_t r[751]; for (uint64_t j = 0; j <= x->length; j++) r[j] = j;
    for (uint64_t i = 1; i <= y->length; i++) { uint64_t d = r[0]; r[0] = i;
        for (uint64_t j = 1; j <= x->length; j++) { uint64_t u = r[j], v = d + (x->data[j-1] != y->data[i-1]);
            if (u + 1 < v) v = u + 1; if (r[j-1] + 1 < v) v = r[j-1] + 1; r[j] = v; d = u; } }
    return r[x->length];
}

static Word words[88];
static uint8_t data[88][751];

/* the textbook distance for every pair, both orders, from the shorter word's columns as the sweep does */
static void check_pairs(const char *title, int n, uint64_t ordered, uint64_t *(*fn)(const uint64_t *, uint64_t, uint64_t)) {
    uint64_t *o = fn((const uint64_t *)words, n, ordered); size_t k = 0;
    if (!o) DIE("%s returned null", title);
    for (int i = 0; i < n; i++) for (int j = ordered ? 0 : i + 1; j < n; j++) if (i != j) {
        uint64_t want = ref_lev(&words[i], &words[j]);
        if (o[k] != want) DIE("%s wrong for lengths %llu and %llu: %llu, want %llu", title, (unsigned long long)words[i].length, (unsigned long long)words[j].length, (unsigned long long)o[k], (unsigned long long)want);
        k++; }
    free(o);
}

static void random_pairs(void) {
    static const int len[] = {1, 2, 63, 64, 65, 127, 128, 129, 192, 193, 511, 512, 513, 749, 750};
    for (int round = 0; round < 6; round++) {
        int n = 27 + round;
        for (int i = 0; i < n; i++) { words[i].data = data[i]; words[i].length = round & 1 ? 1 + rnd() % 750 : len[i % 15];
            for (uint64_t j = 0; j < words[i].length; j++) data[i][j] = 'a' + rnd() % (round < 3 ? 2 : 26); }
        check_pairs("random pairs", n, 0, fire_bits); check_pairs("random pairs", n, 1, fire_bits);
        check_pairs("random pairs, two at once", n, 0, fire_bits2); check_pairs("random pairs, two at once", n, 1, fire_bits2);
    }
    printf("bit-parallel distance agrees with the textbook on random pairs of every block boundary\n");
}

static int load(const char *path) {
    FILE *f = fopen(path, "r"); if (!f) DIE("no %s", path); char buf[1024]; int n = 0;
    while (fscanf(f, "%1023s", buf) == 1) { if (n == 88) DIE("too many words"); words[n].data = (uint8_t *)strdup(buf); words[n].length = strlen(buf); n++; }
    fclose(f); return n;
}

static void lev(const char *title, const char *path, uint64_t ordered) {
    int n = load(path); size_t total = (size_t)n * (n - 1) / (ordered ? 1 : 2);
    const char *names[] = {"Fire scalar sweep", "Fire SIMD 8 sweep", "Fire bit-parallel", "Fire bit-parallel, two texts at once"};
    double t[4][10]; uint64_t *want = fire_lev((const uint64_t *)words, n, ordered);
    check_pairs(title, n, ordered, fire_bits); check_pairs(title, n, ordered, fire_bits2);
    for (int r = -1; r < 10; r++) for (int p = 0; p < 4; p++) {
        int id = (p + r + 4) % 4; double a = now(); uint64_t *o =
            id == 0 ? fire_lev((const uint64_t *)words, n, ordered) :
            id == 1 ? fire_grid_run(words, n, ordered, fire_vec) :
            id == 2 ? fire_bits((const uint64_t *)words, n, ordered) :
            fire_bits2((const uint64_t *)words, n, ordered);
        double ms = (now() - a) / 1e6; if (!o || memcmp(o, want, total * 8)) DIE("%s wrong", names[id]); free(o); if (r >= 0) t[id][r] = ms;
    }
    printf("%s: %zu pairs agree with the textbook\n", title, total);
    for (int i = 0; i < 4; i++) { qsort(t[i], 10, sizeof(double), cmpd); printf("%s | %s | %.2f ms\n", title, names[i], (t[i][4] + t[i][5]) / 2); }
}

int main(void) {
    setvbuf(stdout, NULL, _IOLBF, 0);
    fire_grid_main();
    if (!fire_vec) DIE("no Fire vector sweep captured");
    random_pairs();
    lev("Edit distance, 2556 pairs", ".fire-build/bits/levenshtein-words.txt", 0);
    lev("Edit distance, 7656 pairs", ".fire-build/bits/input.txt", 1);
    return 0;
}
