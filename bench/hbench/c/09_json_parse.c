#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    const uint8_t *buf;
    size_t len;
    size_t pos;
    int64_t obj_count;
    int64_t str_bytes;
    int64_t int_sum;
    int64_t dec_sum;
    int64_t true_count;
} Parser;

static void skip_ws(Parser *p) {
    while (p->pos < p->len) {
        uint8_t c = p->buf[p->pos];
        if (c == ' ' || c == '\n' || c == '\r' || c == '\t') {
            p->pos++;
        } else {
            break;
        }
    }
}

static void parse_string(Parser *p) {
    p->pos++; /* opening '"' */
    while (p->pos < p->len) {
        uint8_t c = p->buf[p->pos++];
        if (c == '"') return;
        if (c == '\\' && p->pos < p->len) {
            p->pos++;
            p->str_bytes++;
        } else {
            p->str_bytes++;
        }
    }
}

static void parse_value(Parser *p);

static void parse_object(Parser *p) {
    p->obj_count++;
    p->pos++; /* '{' */
    skip_ws(p);
    if (p->pos < p->len && p->buf[p->pos] == '}') {
        p->pos++;
        return;
    }
    while (p->pos < p->len) {
        skip_ws(p);
        parse_string(p);
        skip_ws(p);
        if (p->pos < p->len && p->buf[p->pos] == ':') p->pos++;
        parse_value(p);
        skip_ws(p);
        if (p->pos < p->len && p->buf[p->pos] == ',') {
            p->pos++;
        } else if (p->pos < p->len && p->buf[p->pos] == '}') {
            p->pos++;
            return;
        } else {
            return;
        }
    }
}

static void parse_array(Parser *p) {
    p->pos++; /* '[' */
    skip_ws(p);
    if (p->pos < p->len && p->buf[p->pos] == ']') {
        p->pos++;
        return;
    }
    while (p->pos < p->len) {
        parse_value(p);
        skip_ws(p);
        if (p->pos < p->len && p->buf[p->pos] == ',') {
            p->pos++;
        } else if (p->pos < p->len && p->buf[p->pos] == ']') {
            p->pos++;
            return;
        } else {
            return;
        }
    }
}

static void parse_number(Parser *p) {
    int64_t sign = 1;
    if (p->pos < p->len && p->buf[p->pos] == '-') {
        sign = -1;
        p->pos++;
    }
    int64_t iv = 0;
    while (p->pos < p->len) {
        uint8_t c = p->buf[p->pos];
        if (c >= '0' && c <= '9') {
            iv = iv * 10 + (int64_t)(c - '0');
            p->pos++;
        } else {
            break;
        }
    }
    if (p->pos < p->len && p->buf[p->pos] == '.') {
        p->pos++;
        int64_t frac = 0;
        int digits = 0;
        while (p->pos < p->len) {
            uint8_t c = p->buf[p->pos];
            if (c >= '0' && c <= '9') {
                if (digits < 2) {
                    frac = frac * 10 + (int64_t)(c - '0');
                    digits++;
                }
                p->pos++;
            } else {
                break;
            }
        }
        while (digits < 2) {
            frac *= 10;
            digits++;
        }
        p->dec_sum += sign * (iv * 100 + frac);
    } else {
        p->int_sum += sign * iv;
    }
}

static void parse_value(Parser *p) {
    skip_ws(p);
    if (p->pos >= p->len) return;
    uint8_t c = p->buf[p->pos];
    if (c == '{') {
        parse_object(p);
    } else if (c == '[') {
        parse_array(p);
    } else if (c == '"') {
        parse_string(p);
    } else if (c == 't') {
        p->true_count++;
        p->pos += 4;
    } else if (c == 'f') {
        p->pos += 5;
    } else if (c == 'n') {
        p->pos += 4;
    } else {
        parse_number(p);
    }
}

static size_t append_str(uint8_t *dst, size_t pos, const char *s) {
    while (*s) dst[pos++] = (uint8_t)*s++;
    return pos;
}

static size_t append_i64(uint8_t *dst, size_t pos, int64_t v) {
    if (v < 0) {
        dst[pos++] = '-';
        v = -v;
    }
    uint8_t tmp[32];
    size_t n = 0;
    if (v == 0) {
        tmp[n++] = '0';
    } else {
        while (v > 0) {
            tmp[n++] = (uint8_t)('0' + (v % 10));
            v /= 10;
        }
    }
    while (n > 0) dst[pos++] = tmp[--n];
    return pos;
}

int main(void) {
    const int64_t count = 100000;
    size_t cap = (size_t)count * 128u + 64u;
    uint8_t *buf = (uint8_t *)malloc(cap);
    if (!buf) abort();

    size_t pos = 0;
    buf[pos++] = '[';
    for (int64_t i = 0; i < count; i++) {
        if (i > 0) buf[pos++] = ',';
        pos = append_str(buf, pos, "{\"id\":");
        pos = append_i64(buf, pos, i);
        pos = append_str(buf, pos, (i % 3 != 0) ? ",\"active\":true,\"score\":" : ",\"active\":false,\"score\":");
        pos = append_i64(buf, pos, (i * 17) % 1000);
        buf[pos++] = '.';
        int64_t frac = (i * 31) % 100;
        if (frac < 10) buf[pos++] = '0';
        pos = append_i64(buf, pos, frac);
        pos = append_str(buf, pos, ((i & 1) == 0) ? ",\"tags\":[\"alpha\"," : ",\"tags\":[\"gamma\",");
        pos = append_str(buf, pos, ((i & 2) == 0) ? "\"beta\"],\"meta\":{\"x\":" : "\"delta\"],\"meta\":{\"x\":");
        pos = append_i64(buf, pos, (i * 13) % 500);
        pos = append_str(buf, pos, ",\"y\":");
        pos = append_i64(buf, pos, -((i * 7) % 500));
        pos = append_str(buf, pos, "}}");
    }
    buf[pos++] = ']';

    Parser p = { buf, pos, 0, 0, 0, 0, 0, 0 };
    parse_value(&p);

    printf("RESULT=%lld:%lld:%lld:%lld:%lld\n",
           (long long)p.obj_count,
           (long long)p.str_bytes,
           (long long)p.int_sum,
           (long long)p.dec_sum,
           (long long)p.true_count);
    free(buf);
    return 0;
}
