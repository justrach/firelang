#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

#define MAT_N 1024
#define THREADS 16

typedef struct {
    size_t r0;
    size_t r1;
    const double *a;
    const double *b;
    double *c;
} WorkerArgs;

static void *worker(void *arg) {
    WorkerArgs *w = (WorkerArgs *)arg;
    const size_t n = MAT_N;
    for (size_t i = w->r0; i < w->r1; i++) {
        double *ci = w->c + i * n;
        for (size_t j = 0; j < n; j++) {
            ci[j] = 0.0;
        }
        const double *ai = w->a + i * n;
        for (size_t k = 0; k < n; k++) {
            double aik = ai[k];
            const double *bk = w->b + k * n;
            for (size_t j = 0; j < n; j++) {
                ci[j] += aik * bk[j];
            }
        }
    }
    return NULL;
}

int main(void) {
    const size_t n = MAT_N;
    const size_t nn = n * n;
    double *a = (double *)malloc(nn * sizeof(double));
    double *b = (double *)malloc(nn * sizeof(double));
    double *c = (double *)malloc(nn * sizeof(double));
    if (!a || !b || !c) abort();

    for (size_t i = 0; i < n; i++) {
        for (size_t j = 0; j < n; j++) {
            a[i * n + j] = ((double)((i * 131 + j * 17) % 1024) - 512.0) / 512.0;
            b[i * n + j] = ((double)((i * 37 + j * 97) % 1024) - 512.0) / 512.0;
        }
    }

    pthread_t th[THREADS];
    WorkerArgs args[THREADS];
    size_t rows_per = n / THREADS;
    for (int t = 0; t < THREADS; t++) {
        args[t].r0 = (size_t)t * rows_per;
        args[t].r1 = args[t].r0 + rows_per;
        args[t].a = a;
        args[t].b = b;
        args[t].c = c;
        if (pthread_create(&th[t], NULL, worker, &args[t]) != 0) abort();
    }
    for (int t = 0; t < THREADS; t++) {
        pthread_join(th[t], NULL);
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

    long long tr = (long long)(trace * 1000000.0 + (trace < 0.0 ? -0.5 : 0.5));
    long long sp = (long long)(sample * 1000000.0 + (sample < 0.0 ? -0.5 : 0.5));
    printf("RESULT=%lld:%lld\n", tr, sp);
    return 0;
}
