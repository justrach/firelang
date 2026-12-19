#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void run_sieve(size_t limit, uint64_t *out_count, uint64_t *out_xor) {
    size_t max_k = (limit - 1) >> 1;
    size_t nbytes = (max_k >> 3) + 1;
    uint8_t *bits = (uint8_t *)calloc(nbytes, 1);
    if (!bits) abort();

    for (size_t k = 1; ; k++) {
        size_t p = (k << 1) + 1;
        if (p * p > limit) break;
        if (((bits[k >> 3] >> (k & 7)) & 1u) == 0u) {
            size_t j = (p * p - 1) >> 1;
            while (j <= max_k) {
                bits[j >> 3] |= (uint8_t)(1u << (j & 7));
                j += p;
            }
        }
    }

    uint64_t count = 1;
    uint64_t xsum = 2;
    for (size_t k = 1; k <= max_k; k++) {
        if (((bits[k >> 3] >> (k & 7)) & 1u) == 0u) {
            count++;
            xsum ^= (uint64_t)((k << 1) + 1);
        }
    }

    free(bits);
    *out_count = count;
    *out_xor = xsum;
}

int main(void) {
    uint64_t count = 0, xsum = 0;
    run_sieve(100000000u, &count, &xsum);
    printf("RESULT=%llu:%llu\n", (unsigned long long)count, (unsigned long long)xsum);
    return 0;
}
