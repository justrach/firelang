#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

#define FFT_N 262144u
#define FFT_PASSES 12u
#define PI 3.14159265358979323846

static void fft_inplace(double *re, double *im, size_t n) {
    size_t j = 0;
    for (size_t i = 1; i < n; i++) {
        size_t bit = n >> 1;
        while ((j & bit) != 0) {
            j ^= bit;
            bit >>= 1;
        }
        j ^= bit;
        if (i < j) {
            double tr = re[i]; re[i] = re[j]; re[j] = tr;
            double ti = im[i]; im[i] = im[j]; im[j] = ti;
        }
    }

    for (size_t len = 2; len <= n; len <<= 1) {
        size_t half = len >> 1;
        double ang = -2.0 * PI / (double)len;
        double wlen_r = cos(ang);
        double wlen_i = sin(ang);
        for (size_t i = 0; i < n; i += len) {
            double wr = 1.0;
            double wi = 0.0;
            for (size_t k = 0; k < half; k++) {
                size_t u = i + k;
                size_t v = u + half;
                double vr = re[v] * wr - im[v] * wi;
                double vi = re[v] * wi + im[v] * wr;
                double ur = re[u];
                double ui = im[u];
                re[u] = ur + vr;
                im[u] = ui + vi;
                re[v] = ur - vr;
                im[v] = ui - vi;
                double nwr = wr * wlen_r - wi * wlen_i;
                double nwi = wr * wlen_i + wi * wlen_r;
                wr = nwr;
                wi = nwi;
            }
        }
    }
}

int main(void) {
    double *re = (double *)malloc(FFT_N * sizeof(double));
    double *im = (double *)malloc(FFT_N * sizeof(double));
    if (!re || !im) abort();

    double sum_r = 0.0;
    double sum_i = 0.0;
    for (size_t p = 0; p < FFT_PASSES; p++) {
        for (size_t i = 0; i < FFT_N; i++) {
            size_t v1 = (i * 73u + p * 31u + 19u) & 1023u;
            size_t v2 = (i * 19u + p * 97u + 7u) & 1023u;
            re[i] = ((double)v1 - 512.0) / 512.0;
            im[i] = ((double)v2 - 512.0) / 1024.0;
        }
        fft_inplace(re, im, FFT_N);
        for (size_t i = 0; i < FFT_N; i += 17u) {
            sum_r += re[i];
            sum_i += im[i];
        }
    }

    int64_t qr = (int64_t)(sum_r * 100.0 + (sum_r < 0.0 ? -0.5 : 0.5));
    int64_t qi = (int64_t)(sum_i * 100.0 + (sum_i < 0.0 ? -0.5 : 0.5));
    printf("RESULT=%lld:%lld\n", (long long)qr, (long long)qi);
    free(re);
    free(im);
    return 0;
}
