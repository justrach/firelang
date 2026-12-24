#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

enum {
    OP_CHAR  = 0,
    OP_RANGE = 1,
    OP_ANY   = 2,
    OP_SPLIT = 3,
    OP_JMP   = 4,
    OP_MATCH = 5
};

typedef struct {
    uint8_t op;
    uint8_t c1;
    uint8_t c2;
    uint8_t pad;
    uint16_t x;
    uint16_t y;
} Inst;

// Pattern: .*(err|warn)[0-9]+:[a-z]+(dx|vk)[0-9a-f]+
static const Inst PROG[] = {
    // 0..2: .*
    {OP_SPLIT, 0, 0, 0, 3, 1},
    {OP_ANY,   0, 0, 0, 0, 0},
    {OP_JMP,   0, 0, 0, 0, 0},
    // 3..12: (err|warn)
    {OP_SPLIT, 0, 0, 0, 4, 8},
    {OP_CHAR,  'e', 0, 0, 0, 0},
    {OP_CHAR,  'r', 0, 0, 0, 0},
    {OP_CHAR,  'r', 0, 0, 0, 0},
    {OP_JMP,   0, 0, 0, 12, 0},
    {OP_CHAR,  'w', 0, 0, 0, 0},
    {OP_CHAR,  'a', 0, 0, 0, 0},
    {OP_CHAR,  'r', 0, 0, 0, 0},
    {OP_CHAR,  'n', 0, 0, 0, 0},
    // 12..13: [0-9]+
    {OP_RANGE, '0', '9', 0, 0, 0},
    {OP_SPLIT, 0, 0, 0, 12, 14},
    // 14: ':'
    {OP_CHAR,  ':', 0, 0, 0, 0},
    // 15..16: [a-z]+
    {OP_RANGE, 'a', 'z', 0, 0, 0},
    {OP_SPLIT, 0, 0, 0, 15, 17},
    // 17..22: (dx|vk)
    {OP_SPLIT, 0, 0, 0, 18, 21},
    {OP_CHAR,  'd', 0, 0, 0, 0},
    {OP_CHAR,  'x', 0, 0, 0, 0},
    {OP_JMP,   0, 0, 0, 23, 0},
    {OP_CHAR,  'v', 0, 0, 0, 0},
    {OP_CHAR,  'k', 0, 0, 0, 0},
    // 23..26: ([0-9]|[a-f])+
    {OP_SPLIT, 0, 0, 0, 24, 26},
    {OP_RANGE, '0', '9', 0, 0, 0},
    {OP_JMP,   0, 0, 0, 27, 0},
    {OP_RANGE, 'a', 'f', 0, 0, 0},
    {OP_SPLIT, 0, 0, 0, 23, 28},
    // 28: MATCH
    {OP_MATCH, 0, 0, 0, 0, 0}
};

#define NUM_STATES 29u
#define NUM_LINES 400000u
#define LINE_LEN 64u

static inline void add_state(
    uint16_t *list, uint32_t *len,
    uint32_t *visited, uint32_t gen,
    uint16_t pc
) {
    uint16_t stack[64];
    uint32_t sp = 0;
    stack[sp++] = pc;
    while (sp > 0) {
        uint16_t s = stack[--sp];
        if (visited[s] == gen) continue;
        visited[s] = gen;
        uint8_t op = PROG[s].op;
        if (op == OP_SPLIT) {
            stack[sp++] = PROG[s].y;
            stack[sp++] = PROG[s].x;
        } else if (op == OP_JMP) {
            stack[sp++] = PROG[s].x;
        } else {
            list[(*len)++] = s;
        }
    }
}

static int nfa_match(const uint8_t *line, size_t len, uint32_t *visited, uint32_t *gen_io) {
    uint16_t cur[NUM_STATES];
    uint16_t nxt[NUM_STATES];
    uint32_t cur_len = 0;
    uint32_t gen = ++(*gen_io);
    add_state(cur, &cur_len, visited, gen, 0);

    for (size_t i = 0; i < len; i++) {
        uint8_t ch = line[i];
        uint32_t nxt_len = 0;
        gen = ++(*gen_io);
        for (uint32_t k = 0; k < cur_len; k++) {
            uint16_t s = cur[k];
            uint8_t op = PROG[s].op;
            if (op == OP_MATCH) {
                return 1;
            } else if (op == OP_CHAR) {
                if (ch == PROG[s].c1) add_state(nxt, &nxt_len, visited, gen, (uint16_t)(s + 1));
            } else if (op == OP_RANGE) {
                if (ch >= PROG[s].c1 && ch <= PROG[s].c2) add_state(nxt, &nxt_len, visited, gen, (uint16_t)(s + 1));
            } else if (op == OP_ANY) {
                add_state(nxt, &nxt_len, visited, gen, (uint16_t)(s + 1));
            }
        }
        cur_len = nxt_len;
        for (uint32_t k = 0; k < cur_len; k++) cur[k] = nxt[k];
        if (cur_len == 0) return 0;
    }

    for (uint32_t k = 0; k < cur_len; k++) {
        if (PROG[cur[k]].op == OP_MATCH) return 1;
    }
    return 0;
}

static inline uint64_t splitmix64(uint64_t *st) {
    uint64_t s = (*st += 0x9E3779B97F4A7C15ULL);
    uint64_t z = s;
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
    return z ^ (z >> 31);
}

int main(void) {
    uint8_t line[LINE_LEN];
    uint32_t visited[NUM_STATES];
    for (uint32_t i = 0; i < NUM_STATES; i++) visited[i] = 0;
    uint32_t gen = 0;
    uint64_t rng = 0xCAFEBABE12345678ULL;
    uint64_t matches = 0;
    uint64_t checksum = 14695981039346656037ULL;

    static const char hex[] = "0123456789abcdef";

    for (uint32_t idx = 0; idx < NUM_LINES; idx++) {
        uint64_t r0 = splitmix64(&rng);
        uint64_t r1 = splitmix64(&rng);
        for (uint32_t i = 0; i < LINE_LEN; i++) {
            line[i] = (uint8_t)('a' + ((r0 + i * 7u + idx) % 26u));
        }

        uint32_t pos = (uint32_t)(r0 & 31u);
        uint32_t kind = (uint32_t)((r0 >> 8) & 7u);
        if (kind < 5u) {
            if ((kind & 1u) == 0) {
                line[pos++] = 'e'; line[pos++] = 'r'; line[pos++] = 'r';
            } else {
                line[pos++] = 'w'; line[pos++] = 'a'; line[pos++] = 'r'; line[pos++] = 'n';
            }
            line[pos++] = (uint8_t)('0' + (r1 % 10u));
            line[pos++] = (uint8_t)('0' + ((r1 >> 4) % 10u));
            line[pos++] = (kind == 4u) ? '_' : ':';
            line[pos++] = 's'; line[pos++] = 'h'; line[pos++] = 'd';
            if ((r1 & 3u) == 0) {
                line[pos++] = 'd'; line[pos++] = 'x';
            } else if ((r1 & 3u) == 1) {
                line[pos++] = 'v'; line[pos++] = 'k';
            } else {
                line[pos++] = 'g'; line[pos++] = 'l';
            }
            line[pos++] = (uint8_t)hex[(r1 >> 8) & 15u];
            line[pos++] = (uint8_t)hex[(r1 >> 12) & 15u];
        }

        if (nfa_match(line, LINE_LEN, visited, &gen)) {
            matches++;
            checksum = (checksum ^ (uint64_t)idx) * 1099511628211ULL;
        }
    }

    printf("RESULT=%llu:%llu\n", (unsigned long long)matches, (unsigned long long)checksum);
    return 0;
}
