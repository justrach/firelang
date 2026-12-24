#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    uint64_t *keys;
    uint64_t *vals;
    uint8_t *states;
    size_t cap;
    size_t count;
    size_t used;
} HashMap;

static inline uint64_t mix64(uint64_t x) {
    x += 0x9E3779B97F4A7C15ULL;
    x = (x ^ (x >> 30)) * 0xBF58476D1CE4E5B9ULL;
    x = (x ^ (x >> 27)) * 0x94D049BB133111EBULL;
    return x ^ (x >> 31);
}

static void hm_alloc(HashMap *m, size_t cap) {
    m->keys = (uint64_t *)malloc(cap * sizeof(uint64_t));
    m->vals = (uint64_t *)malloc(cap * sizeof(uint64_t));
    m->states = (uint8_t *)calloc(cap, 1);
    if (!m->keys || !m->vals || !m->states) abort();
    m->cap = cap;
    m->count = 0;
    m->used = 0;
}

static void hm_put(HashMap *m, uint64_t key, uint64_t val);

static void hm_rehash(HashMap *m, size_t new_cap) {
    uint64_t *ok = m->keys;
    uint64_t *ov = m->vals;
    uint8_t *os = m->states;
    size_t ocap = m->cap;
    hm_alloc(m, new_cap);
    for (size_t i = 0; i < ocap; i++) {
        if (os[i] == 1) {
            hm_put(m, ok[i], ov[i]);
        }
    }
    free(ok);
    free(ov);
    free(os);
}

static void hm_put(HashMap *m, uint64_t key, uint64_t val) {
    if ((m->used + 1) * 10 >= m->cap * 7) {
        size_t next_cap = (m->count * 2 < m->cap) ? m->cap : (m->cap * 2);
        hm_rehash(m, next_cap);
    }
    size_t mask = m->cap - 1;
    size_t idx = (size_t)(mix64(key) & mask);
    size_t first_tomb = (size_t)-1;
    for (;;) {
        uint8_t st = m->states[idx];
        if (st == 0) {
            size_t target = (first_tomb != (size_t)-1) ? first_tomb : idx;
            if (first_tomb == (size_t)-1) m->used++;
            m->keys[target] = key;
            m->vals[target] = val;
            m->states[target] = 1;
            m->count++;
            return;
        }
        if (st == 1 && m->keys[idx] == key) {
            m->vals[idx] = val;
            return;
        }
        if (st == 2 && first_tomb == (size_t)-1) {
            first_tomb = idx;
        }
        idx = (idx + 1) & mask;
    }
}

static int hm_get(const HashMap *m, uint64_t key, uint64_t *out) {
    size_t mask = m->cap - 1;
    size_t idx = (size_t)(mix64(key) & mask);
    for (;;) {
        uint8_t st = m->states[idx];
        if (st == 0) return 0;
        if (st == 1 && m->keys[idx] == key) {
            *out = m->vals[idx];
            return 1;
        }
        idx = (idx + 1) & mask;
    }
}

static int hm_del(HashMap *m, uint64_t key) {
    size_t mask = m->cap - 1;
    size_t idx = (size_t)(mix64(key) & mask);
    for (;;) {
        uint8_t st = m->states[idx];
        if (st == 0) return 0;
        if (st == 1 && m->keys[idx] == key) {
            m->states[idx] = 2;
            m->count--;
            return 1;
        }
        idx = (idx + 1) & mask;
    }
}

int main(void) {
    HashMap m;
    hm_alloc(&m, 16);

    for (uint64_t i = 0; i < 1500000ULL; i++) {
        hm_put(&m, mix64(i + 1ULL), i * 3ULL + 7ULL);
    }
    for (uint64_t i = 0; i < 500000ULL; i++) {
        hm_del(&m, mix64(i + 1ULL));
    }
    for (uint64_t i = 1500000ULL; i < 2000000ULL; i++) {
        hm_put(&m, mix64(i + 1ULL), i * 3ULL + 7ULL);
    }

    uint64_t found = 0;
    uint64_t vsum = 0;
    for (uint64_t i = 0; i < 2000000ULL; i++) {
        uint64_t v = 0;
        if (hm_get(&m, mix64(i + 1ULL), &v)) {
            found++;
            vsum += v;
        }
    }

    printf("RESULT=%llu:%llu:%llu\n",
           (unsigned long long)m.count,
           (unsigned long long)found,
           (unsigned long long)vsum);
    free(m.keys);
    free(m.vals);
    free(m.states);
    return 0;
}
