#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

static void run_mandelbrot(size_t w, size_t h, int max_iter, uint64_t *out_inside, uint64_t *out_hash) {
    size_t row_bytes = w >> 3;
    uint8_t *img = (uint8_t *)calloc(row_bytes * h, 1);
    if (!img) abort();

    uint64_t inside = 0;
    double inv_w = 2.0 / (double)w;
    double inv_h = 2.0 / (double)h;

    for (size_t y = 0; y < h; y++) {
        double ci = (double)y * inv_h - 1.0;
        uint8_t *row = img + y * row_bytes;
        uint8_t byte_acc = 0;
        for (size_t x = 0; x < w; x++) {
            double cr = (double)x * inv_w - 1.5;
            double zr = 0.0, zi = 0.0;
            int iter = 0;
            while (iter < max_iter) {
                double zr2 = zr * zr;
                double zi2 = zi * zi;
                if (zr2 + zi2 > 4.0) break;
                zi = 2.0 * zr * zi + ci;
                zr = zr2 - zi2 + cr;
                iter++;
            }
            byte_acc <<= 1;
            if (iter == max_iter) {
                byte_acc |= 1u;
                inside++;
            }
            if ((x & 7u) == 7u) {
                row[x >> 3] = byte_acc;
                byte_acc = 0;
            }
        }
    }

    uint64_t hash = 14695981039346656037ULL;
    size_t total = row_bytes * h;
    for (size_t i = 0; i < total; i++) {
        hash = (hash ^ (uint64_t)img[i]) * 1099511628211ULL;
    }

    free(img);
    *out_inside = inside;
    *out_hash = hash;
}

int main(void) {
    uint64_t inside = 0, hash = 0;
    run_mandelbrot(2048, 2048, 256, &inside, &hash);
    printf("RESULT=%llu:%llu\n", (unsigned long long)inside, (unsigned long long)hash);
    return 0;
}
