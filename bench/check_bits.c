/* Checks Fire's bitwise runtime functions against C on edge values and random inputs, through each
   code path: operands in registers, operands in stack slots, literal operands, and tail loops. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
typedef uint64_t u;
u b_and(u, u), b_or(u, u), b_xor(u, u), b_shl3(u), b_shr63(u), b_not(u), b_mask(u), b_big(u), b_mix(u, u, u), b_shift(u, u), b_pop(u), b_fold(u, u, u), b_call(u, u);
static u s = 88172645463325252u;
static u rnd(void) { s ^= s << 13; s ^= s >> 7; s ^= s << 17; return s; }
static int bad;
#define CHECK(name, got, want, ...) do { u g = (got), w = (want); if (g != w) { if (bad++ < 10) printf("%s wrong: got %llu, want %llu\n", name, (unsigned long long)g, (unsigned long long)w); } } while (0)
static u pop(u x) { u n = 0; while (x) { x &= x - 1; n++; } return n; }
static u mix(u a, u b, u c) { return ((a & b) + c ^ c) | (a << 1); }
static u fold(u a, u b, u n) { while (n) { u na = (a << 1) ^ (b >> 3); b = b | a; a = na; n--; } return a ^ b; }
int main(void) {
    u edge[] = {0, 1, 2, 3, 255, 256, 0x7fffffffu, 0x80000000u, 0xffffffffu, 0x100000000ull, 0x7fffffffffffffffull, 0x8000000000000000ull, 0xffffffffffffffffull, 0xfffffffffffffffeull, 0x0123456789abcdefull};
    int n = sizeof edge / sizeof *edge; long cases = 0;
    for (int i = 0; i < n + 200000; i++) for (int j = 0; j < (i < n ? n : 1); j++) {
        u x = i < n ? edge[i] : rnd() >> (rnd() % 64), y = i < n ? edge[j] : rnd() >> (rnd() % 64), z = i < n ? edge[(i + j) % n] : rnd();
        CHECK("and", b_and(x, y), x & y); CHECK("or", b_or(x, y), x | y); CHECK("xor", b_xor(x, y), x ^ y);
        CHECK("shl 3", b_shl3(x), x << 3); CHECK("shr 63", b_shr63(x), x >> 63); CHECK("not", b_not(x), ~x);
        CHECK("and 255", b_mask(x), x & 255); CHECK("or 2^40", b_big(x), x | 1099511627776ull);
        CHECK("mix", b_mix(x, y, z), mix(x, y, z));
        CHECK("variable shift left", b_shift(x, y % 64), x << (y % 64));
        CHECK("call", b_call(x, y), (x ^ y) + (x & y));
        if (i % 1000 == 0 || i < n) { CHECK("popcount loop", b_pop(x), pop(x)); CHECK("fold loop", b_fold(x, y, z % 200), fold(x, y, z % 200)); }
        cases++;
    }
    if (bad) { printf("%d mismatches\n", bad); return 1; }
    printf("bitwise functions agree with C on %ld inputs through every code path\n", cases);
    return 0;
}
