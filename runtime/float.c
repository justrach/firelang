// Thin pure IEEE-754 f64 bit-pattern runtime for pure-Fire CLIs.
#include "float.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifndef _WIN32
#include <sys/mman.h>
#endif

static double to_f64(uint64_t b) { double d; memcpy(&d, &b, sizeof(d)); return d; }
static uint64_t from_f64(double d) { uint64_t b; memcpy(&b, &d, sizeof(b)); return b; }

uint64_t fire_f64_from_i64(uint64_t x) { return from_f64((double)(int64_t)x); }
uint64_t fire_f64_from_u64(uint64_t x) { return from_f64((double)x); }

uint64_t fire_f64_to_i64(uint64_t bits) {
    double d = to_f64(bits);
    if (isnan(d)) return 0;
    if (d >= 9223372036854775808.0) return (uint64_t)INT64_MAX;
    if (d <= -9223372036854775808.0) return (uint64_t)INT64_MIN;
    return (uint64_t)(int64_t)d;
}

uint64_t fire_f64_add(uint64_t a, uint64_t b) { return from_f64(to_f64(a) + to_f64(b)); }
uint64_t fire_f64_sub(uint64_t a, uint64_t b) { return from_f64(to_f64(a) - to_f64(b)); }
uint64_t fire_f64_mul(uint64_t a, uint64_t b) { return from_f64(to_f64(a) * to_f64(b)); }
uint64_t fire_f64_div(uint64_t a, uint64_t b) { return from_f64(to_f64(a) / to_f64(b)); }
uint64_t fire_f64_mod(uint64_t a, uint64_t b) { return from_f64(fmod(to_f64(a), to_f64(b))); }
uint64_t fire_f64_pow(uint64_t a, uint64_t b) { return from_f64(pow(to_f64(a), to_f64(b))); }
uint64_t fire_f64_neg(uint64_t a) { return a ^ (UINT64_C(1) << 63); }
uint64_t fire_f64_sqrt(uint64_t a) { return from_f64(sqrt(to_f64(a))); }
uint64_t fire_f64_floor(uint64_t a) { return from_f64(floor(to_f64(a))); }

uint64_t fire_f64_cmp(uint64_t a, uint64_t b) {
    double da = to_f64(a), db = to_f64(b);
    return (isnan(da) || isnan(db)) ? 3ULL : (da < db) ? 0ULL : (da > db) ? 2ULL : 1ULL;
}

uint64_t fire_f64_parse(const FireBytes *s) {
    if (!s || s->len == 0 || !s->ptr || s->len >= FIRE_OS_MAX_BYTES) return 0ULL;
    static const double pow10[16] = {
        1.0, 1e1, 1e2, 1e3, 1e4, 1e5, 1e6, 1e7,
        1e8, 1e9, 1e10, 1e11, 1e12, 1e13, 1e14, 1e15
    };
    const uint8_t *p = s->ptr;
    size_t n = (size_t)s->len, i = 0;
    while (i < n && (p[i] == ' ' || p[i] == '\t' || p[i] == '\n' ||
                     p[i] == '\r' || p[i] == '\v' || p[i] == '\f')) ++i;
    int neg = 0;
    if (i < n && (p[i] == '-' || p[i] == '+')) { neg = (p[i] == '-'); ++i; }
    uint64_t mant = 0;
    unsigned digits = 0, frac = 0;
    int seen_dot = 0, ok = 1;
    while (i < n) {
        uint8_t c = p[i];
        if (c >= '0' && c <= '9') {
            if (++digits > 15) { ok = 0; break; }
            mant = mant * 10ULL + (uint64_t)(c - '0');
            if (seen_dot) ++frac;
            ++i;
        } else if (c == '.' && !seen_dot) {
            seen_dot = 1;
            ++i;
        } else {
            break;
        }
    }
    if (ok && digits > 0 && (i == n || (p[i] != 'e' && p[i] != 'E' && p[i] != 'x' && p[i] != 'X' && p[i] != '.'))) {
        double d = frac ? (double)mant / pow10[frac] : (double)mant;
        if (neg) d = -d;
        return from_f64(d);
    }
    char stack[512], *buf = (s->len < sizeof(stack)) ? stack : malloc((size_t)s->len + 1);
    if (!buf) return 0ULL;
    memcpy(buf, s->ptr, (size_t)s->len); buf[s->len] = '\0';
    char *end = NULL; double d = strtod(buf, &end);
    uint64_t res = (end == buf) ? 0ULL : from_f64(d);
    if (buf != stack) free(buf);
    return res;
}

static int parse_fmt(const FireBytes *fmt, char out[64], int *is_int) {
    if (fmt->len == 0) { memcpy(out, "%.6g", 5); *is_int = 0; return 0; }
    if (!fmt->ptr || fmt->len > 48) return 1;
    const uint8_t *p = fmt->ptr;
    size_t n = (size_t)fmt->len, i = 0, o = 0;
    if (p[i++] != '%') return 1;
    out[o++] = '%';
    while (i < n && p[i] != '\0' && memchr("-+ #0", p[i], 5) && o < 56) out[o++] = (char)p[i++];
    uint64_t w = 0;
    while (i < n && p[i] >= '0' && p[i] <= '9' && o < 56) {
        w = w * 10 + (uint64_t)(p[i] - '0'); if (w > 4096) return 1; out[o++] = (char)p[i++];
    }
    if (i < n && p[i] == '.' && o < 56) {
        out[o++] = '.'; ++i; uint64_t pr = 0;
        while (i < n && p[i] >= '0' && p[i] <= '9' && o < 56) {
            pr = pr * 10 + (uint64_t)(p[i] - '0'); if (pr > 4096) return 1; out[o++] = (char)p[i++];
        }
    }
    int len_l = 0;
    while (i < n && p[i] == 'l' && len_l < 2) { ++i; ++len_l; }
    if (i + 1 != n || o >= 58 || p[i] == '\0') return 1;
    char c = (char)p[i];
    if (memchr("eEfFgGaA", c, 8)) { if (len_l > 1) return 1; out[o++] = c; out[o] = '\0'; *is_int = 0; return 0; }
    if (memchr("diuoxX", c, 6)) { out[o++] = 'l'; out[o++] = 'l'; out[o++] = c; out[o] = '\0'; *is_int = (c == 'd' || c == 'i') ? 1 : 2; return 0; }
    return 1;
}

static int fmt_run(char *buf, size_t cap, const char *cfmt, int is_int, uint64_t bits) {
    double d = to_f64(bits);
    if (is_int == 0) return snprintf(buf, cap, cfmt, d);
    if (is_int == 1) return snprintf(buf, cap, cfmt, (long long)(int64_t)fire_f64_to_i64(bits));
    unsigned long long uv = (!isnan(d) && d >= 0.0 && d < 18446744073709551616.0)
        ? (unsigned long long)(uint64_t)d : (unsigned long long)fire_f64_to_i64(bits);
    return snprintf(buf, cap, cfmt, uv);
}

static int append_chars(FireByteBuf *dst, const char *s, size_t len) {
    if (len == 0) return 0;
    if (dst->len > FIRE_OS_MAX_BYTES || len > FIRE_OS_MAX_BYTES - dst->len) return 1;
    uint64_t need = dst->len + (uint64_t)len;
    if (need > dst->cap || dst->error > 0) {
        uint64_t cap = dst->cap ? dst->cap : 64;
        while (cap < need) cap = (cap <= FIRE_OS_MAX_BYTES / 2) ? cap * 2 : FIRE_OS_MAX_BYTES;
        uint8_t *p = (dst->error > 0) ? malloc((size_t)cap) : realloc(dst->data, (size_t)cap);
        if (!p) return 1;
        if (dst->error > 0) {
            if (dst->len > 0) memcpy(p, dst->data, (size_t)dst->len);
#ifndef _WIN32
            munmap(dst->data, (size_t)dst->error);
#else
            free(dst->data);
#endif
            dst->error = 0;
        }
        dst->data = p; dst->cap = cap;
    }
    memcpy(dst->data + dst->len, s, len);
    dst->len += (uint64_t)len;
    return 0;
}

uint64_t fire_f64_format(uint64_t bits, const FireBytes *fmt, FireByteBuf *dst) {
    if (!fmt || !dst) return 1;
    char cfmt[64]; int is_int = 0;
    if (parse_fmt(fmt, cfmt, &is_int) != 0) return 1;
    char tmp[128];
    int n = fmt_run(tmp, sizeof(tmp), cfmt, is_int, bits);
    if (n < 0) return 1;
    if ((size_t)n < sizeof(tmp)) return (uint64_t)append_chars(dst, tmp, (size_t)n);
    char *big = malloc((size_t)n + 1);
    if (!big) return 1;
    fmt_run(big, (size_t)n + 1, cfmt, is_int, bits);
    int rc = append_chars(dst, big, (size_t)n);
    free(big);
    return (uint64_t)rc;
}
