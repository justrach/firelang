#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

static void run_matmul(size_t n, long long *out_trace, long long *out_sample) {
    size_t nn = n * n;
    double *a = (double *)malloc(nn * sizeof(double));
    double *b = (double *)malloc(nn * sizeof(double));
    double *c = (double *)calloc(nn, sizeof(double));
    if (!a || !b || !c) abort();

    for (size_t i = 0; i < n; i++) {
        for (size_t j = 0; j < n; j++) {
            a[i * n + j] = ((double)((i * 131 + j * 17) % 1024) - 512.0) / 512.0;
            b[i * n + j] = ((double)((i * 37 + j * 97) % 1024) - 512.0) / 512.0;
        }
    }

    for (size_t i = 0; i < n; i++) {
        double *ci = c + i * n;
        for (size_t k = 0; k < n; k++) {
            double aik = a[i * n + k];
            const double *bk = b + k * n;
            for (size_t j = 0; j < n; j++) {
                ci[j] += aik * bk[j];
            }
        }
    }

    double trace = 0.0;
    for (size_t i = 0; i < n; i++) {
        trace += c[i * n + i];
    }
    double sample = 0.0;
    for (size_t idx = 0; idx < nn; idx += 7) {
        sample += c[idx];
    }

    free(a);
    free(b);
    free(c);

    *out_trace = (long long)(trace * 1000000.0 + (trace < 0.0 ? -0.5 : 0.5));
    *out_sample = (long long)(sample * 1000000.0 + (sample < 0.0 ? -0.5 : 0.5));
}

int main(void) {
    long long tr = 0, sp = 0;
    run_matmul(512, &tr, &sp);
    printf("RESULT=%lld:%lld\n", tr, sp);
    return 0;
}
