#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

#define WIDTH 4096
#define HEIGHT 4096
#define MAX_ITER 256
#define THREADS 16

typedef struct {
    int tid;
    uint8_t *img;
    uint64_t inside;
    uint64_t iters;
    uint64_t hash;
} WorkerArgs;

static void *worker(void *arg) {
    WorkerArgs *w = (WorkerArgs *)arg;
    const size_t row_bytes = (size_t)WIDTH >> 3;
    const double inv_w = 2.0 / (double)WIDTH;
    const double inv_h = 2.0 / (double)HEIGHT;
    uint64_t inside = 0;
    uint64_t total_iters = 0;
    uint64_t xor_hash = 0;

    for (size_t y = (size_t)w->tid; y < (size_t)HEIGHT; y += THREADS) {
        double ci = (double)y * inv_h - 1.0;
        uint8_t *row = w->img + y * row_bytes;
        uint8_t byte_acc = 0;
        uint64_t rh = 14695981039346656037ULL ^ ((uint64_t)(y + 1) * 0x9E3779B97F4A7C15ULL);
        for (size_t x = 0; x < (size_t)WIDTH; x++) {
            double cr = (double)x * inv_w - 1.5;
            double zr = 0.0;
            double zi = 0.0;
            int iter = 0;
            while (iter < MAX_ITER) {
                double zr2 = zr * zr;
                double zi2 = zi * zi;
                if (zr2 + zi2 > 4.0) break;
                zi = 2.0 * zr * zi + ci;
                zr = zr2 - zi2 + cr;
                iter++;
            }
            total_iters += (uint64_t)iter;
            byte_acc <<= 1;
            if (iter == MAX_ITER) {
                byte_acc |= 1;
                inside++;
            }
            if ((x & 7) == 7) {
                row[x >> 3] = byte_acc;
                rh = (rh ^ (uint64_t)byte_acc) * 1099511628211ULL;
                byte_acc = 0;
            }
        }
        xor_hash ^= rh;
    }

    w->inside = inside;
    w->iters = total_iters;
    w->hash = xor_hash;
    return NULL;
}

int main(void) {
    size_t total = ((size_t)WIDTH >> 3) * (size_t)HEIGHT;
    uint8_t *img = (uint8_t *)malloc(total);
    if (!img) abort();

    pthread_t th[THREADS];
    WorkerArgs args[THREADS];
    for (int i = 0; i < THREADS; i++) {
        args[i].tid = i;
        args[i].img = img;
        args[i].inside = 0;
        args[i].iters = 0;
        args[i].hash = 0;
        if (pthread_create(&th[i], NULL, worker, &args[i]) != 0) abort();
    }

    uint64_t inside = 0;
    uint64_t iters = 0;
    uint64_t hash = 0;
    for (int i = 0; i < THREADS; i++) {
        pthread_join(th[i], NULL);
        inside += args[i].inside;
        iters += args[i].iters;
        hash ^= args[i].hash;
    }

    free(img);
    printf("RESULT=%llu:%llu:%llu\n",
           (unsigned long long)inside,
           (unsigned long long)iters,
           (unsigned long long)hash);
    return 0;
}
