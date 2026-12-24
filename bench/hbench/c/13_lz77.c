#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CORPUS_LEN (16u * 1024u * 1024u)
#define HASH_SIZE 65536u
#define MAX_DIST 32767u
#define MAX_MATCH 131u

static inline uint32_t load_u32_le(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static inline uint32_t hash4(uint32_t v) {
    return (v * 2654435761u) >> 16;
}

static size_t lz77_compress(const uint8_t *src, size_t n, uint8_t *dst) {
    uint32_t *ht = (uint32_t *)malloc(HASH_SIZE * sizeof(uint32_t));
    if (!ht) abort();
    for (size_t i = 0; i < HASH_SIZE; i++) ht[i] = 0xFFFFFFFFu;

    size_t ip = 0;
    size_t op = 0;
    size_t lit_start = 0;

    while (ip + 4 <= n) {
        uint32_t h = hash4(load_u32_le(src + ip));
        uint32_t cand = ht[h];
        ht[h] = (uint32_t)ip;

        size_t best_len = 0;
        size_t best_dist = 0;
        if (cand != 0xFFFFFFFFu && ip > (size_t)cand && (ip - (size_t)cand) <= MAX_DIST) {
            size_t dist = ip - (size_t)cand;
            size_t max_l = n - ip;
            if (max_l > MAX_MATCH) max_l = MAX_MATCH;
            size_t mlen = 0;
            while (mlen < max_l && src[cand + mlen] == src[ip + mlen]) {
                mlen++;
            }
            if (mlen >= 4) {
                best_len = mlen;
                best_dist = dist;
            }
        }

        if (best_len >= 4) {
            while (lit_start < ip) {
                size_t chunk = ip - lit_start;
                if (chunk > 128) chunk = 128;
                dst[op++] = (uint8_t)(chunk - 1);
                memcpy(dst + op, src + lit_start, chunk);
                op += chunk;
                lit_start += chunk;
            }
            dst[op++] = (uint8_t)(128u + (best_len - 4u));
            dst[op++] = (uint8_t)(best_dist & 0xFFu);
            dst[op++] = (uint8_t)((best_dist >> 8) & 0xFFu);

            size_t next_ip = ip + best_len;
            size_t cur = ip + 1;
            while (cur < next_ip && cur + 4 <= n) {
                ht[hash4(load_u32_le(src + cur))] = (uint32_t)cur;
                cur++;
            }
            ip = next_ip;
            lit_start = ip;
        } else {
            ip++;
        }
    }

    while (lit_start < n) {
        size_t chunk = n - lit_start;
        if (chunk > 128) chunk = 128;
        dst[op++] = (uint8_t)(chunk - 1);
        memcpy(dst + op, src + lit_start, chunk);
        op += chunk;
        lit_start += chunk;
    }

    free(ht);
    return op;
}

static size_t lz77_decompress(const uint8_t *src, size_t comp_len, uint8_t *dst) {
    size_t ip = 0;
    size_t op = 0;
    while (ip < comp_len) {
        uint8_t tag = src[ip++];
        if (tag < 128u) {
            size_t len = (size_t)tag + 1u;
            memcpy(dst + op, src + ip, len);
            ip += len;
            op += len;
        } else {
            size_t len = (size_t)(tag - 128u) + 4u;
            size_t dist = (size_t)src[ip] | ((size_t)src[ip + 1] << 8);
            ip += 2;
            size_t match_pos = op - dist;
            for (size_t k = 0; k < len; k++) {
                dst[op + k] = dst[match_pos + k];
            }
            op += len;
        }
    }
    return op;
}

int main(void) {
    uint8_t *src = (uint8_t *)malloc(CORPUS_LEN);
    uint8_t *comp = (uint8_t *)malloc(CORPUS_LEN + CORPUS_LEN / 32u + 64u);
    uint8_t *dec = (uint8_t *)malloc(CORPUS_LEN);
    if (!src || !comp || !dec) abort();

    static const char phrase[] = "GET /api/v2/telemetry/frame?engine=bitters&shader=spirv16&pass=deferred HTTP/1.1\n";
    size_t plen = sizeof(phrase) - 1;
    uint64_t rng = 0x123456789ABCDEF0ULL;
    size_t pos = 0;
    while (pos < CORPUS_LEN) {
        rng += 0x9E3779B97F4A7C15ULL;
        uint64_t z = rng;
        z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
        z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
        z = z ^ (z >> 31);
        if ((z & 3u) != 0) {
            size_t take = CORPUS_LEN - pos;
            if (take > plen) take = plen;
            memcpy(src + pos, phrase, take);
            if (take > 12) src[pos + 11] = (uint8_t)('0' + ((z >> 4) & 7u));
            pos += take;
        } else {
            size_t run = 8u + (size_t)((z >> 8) & 15u);
            if (run > CORPUS_LEN - pos) run = CORPUS_LEN - pos;
            for (size_t k = 0; k < run; k++) {
                src[pos + k] = (uint8_t)(((z >> ((k & 7u) * 8u)) ^ (pos + k)) & 0xFFu);
            }
            pos += run;
        }
    }

    size_t comp_len = lz77_compress(src, CORPUS_LEN, comp);
    size_t dec_len = lz77_decompress(comp, comp_len, dec);
    if (dec_len != CORPUS_LEN || memcmp(src, dec, CORPUS_LEN) != 0) abort();

    uint64_t h = 14695981039346656037ULL;
    for (size_t i = 0; i < CORPUS_LEN; i++) {
        h = (h ^ (uint64_t)dec[i]) * 1099511628211ULL;
    }

    printf("RESULT=%zu:%llu\n", comp_len, (unsigned long long)h);
    free(src);
    free(comp);
    free(dec);
    return 0;
}
