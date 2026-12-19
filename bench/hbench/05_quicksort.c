#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

static void insertion_sort(uint64_t *a, size_t lo, size_t hi) {
    for (size_t i = lo + 1; i <= hi; i++) {
        uint64_t key = a[i];
        size_t j = i;
        while (j > lo && a[j - 1] > key) {
            a[j] = a[j - 1];
            j--;
        }
        a[j] = key;
    }
}

static void quicksort(uint64_t *a, size_t n) {
    if (n <= 1) return;
    size_t stack_lo[128];
    size_t stack_hi[128];
    size_t sp = 0;
    stack_lo[sp] = 0;
    stack_hi[sp] = n - 1;
    sp++;

    while (sp > 0) {
        sp--;
        size_t lo = stack_lo[sp];
        size_t hi = stack_hi[sp];

        while (hi > lo) {
            if (hi - lo <= 16) {
                insertion_sort(a, lo, hi);
                break;
            }
            size_t mid = lo + ((hi - lo) >> 1);
            if (a[mid] < a[lo]) { uint64_t t = a[lo]; a[lo] = a[mid]; a[mid] = t; }
            if (a[hi] < a[lo])  { uint64_t t = a[lo]; a[lo] = a[hi];  a[hi] = t;  }
            if (a[hi] < a[mid]) { uint64_t t = a[mid]; a[mid] = a[hi]; a[hi] = t; }
            uint64_t pivot = a[mid];

            size_t i = lo;
            size_t j = hi;
            for (;;) {
                while (a[i] < pivot) i++;
                while (a[j] > pivot) j--;
                if (i >= j) break;
                uint64_t t = a[i];
                a[i] = a[j];
                a[j] = t;
                i++;
                j--;
            }

            if (j - lo < hi - (j + 1)) {
                if (j + 1 < hi) {
                    stack_lo[sp] = j + 1;
                    stack_hi[sp] = hi;
                    sp++;
                }
                hi = j;
            } else {
                if (lo < j) {
                    stack_lo[sp] = lo;
                    stack_hi[sp] = j;
                    sp++;
                }
                lo = j + 1;
            }
        }
    }
}

int main(void) {
    const size_t n = 2000000u;
    uint64_t *a = (uint64_t *)malloc(n * sizeof(uint64_t));
    if (!a) abort();

    uint64_t s = 0x123456789ABCDEF0ULL;
    for (size_t i = 0; i < n; i++) {
        s += 0x9E3779B97F4A7C15ULL;
        uint64_t z = s;
        z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
        z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
        a[i] = z ^ (z >> 31);
    }

    quicksort(a, n);

    int ok = 1;
    for (size_t i = 1; i < n; i++) {
        if (a[i - 1] > a[i]) {
            ok = 0;
            break;
        }
    }

    printf("RESULT=%d:%llu:%llu:%llu\n",
           ok,
           (unsigned long long)a[0],
           (unsigned long long)a[n >> 1],
           (unsigned long long)a[n - 1]);
    free(a);
    return 0;
}
