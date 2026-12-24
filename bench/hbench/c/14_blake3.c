#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static const uint32_t IV[8] = {
    0x6A09E667u, 0xBB67AE85u, 0x3C6EF372u, 0xA54FF53Au,
    0x510E527Fu, 0x9B05688Cu, 0x1F83D9ABu, 0x5BE0CD19u
};

static const uint8_t MSG_PERM[16] = {2, 6, 3, 10, 7, 0, 4, 13, 1, 11, 12, 5, 9, 14, 15, 8};

#define FLAG_CHUNK_START 1u
#define FLAG_CHUNK_END   2u
#define FLAG_PARENT      4u
#define FLAG_ROOT        8u

static inline uint32_t rotr32(uint32_t x, uint32_t n) {
    return (x >> n) | (x << (32u - n));
}

static inline uint32_t load_u32_le(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static inline void g_fn(uint32_t *st, int a, int b, int c, int d, uint32_t mx, uint32_t my) {
    st[a] = st[a] + st[b] + mx;
    st[d] = rotr32(st[d] ^ st[a], 16);
    st[c] = st[c] + st[d];
    st[b] = rotr32(st[b] ^ st[c], 12);
    st[a] = st[a] + st[b] + my;
    st[d] = rotr32(st[d] ^ st[a], 8);
    st[c] = st[c] + st[d];
    st[b] = rotr32(st[b] ^ st[c], 7);
}

static void blake3_compress(
    const uint32_t cv[8],
    const uint32_t block_words[16],
    uint64_t counter,
    uint32_t block_len,
    uint32_t flags,
    uint32_t out[16]
) {
    uint32_t st[16];
    uint32_t m[16];
    for (int i = 0; i < 8; i++) st[i] = cv[i];
    st[8] = IV[0]; st[9] = IV[1]; st[10] = IV[2]; st[11] = IV[3];
    st[12] = (uint32_t)counter;
    st[13] = (uint32_t)(counter >> 32);
    st[14] = block_len;
    st[15] = flags;
    for (int i = 0; i < 16; i++) m[i] = block_words[i];

    for (int r = 0; r < 7; r++) {
        g_fn(st, 0, 4, 8,  12, m[0],  m[1]);
        g_fn(st, 1, 5, 9,  13, m[2],  m[3]);
        g_fn(st, 2, 6, 10, 14, m[4],  m[5]);
        g_fn(st, 3, 7, 11, 15, m[6],  m[7]);
        g_fn(st, 0, 5, 10, 15, m[8],  m[9]);
        g_fn(st, 1, 6, 11, 12, m[10], m[11]);
        g_fn(st, 2, 7, 8,  13, m[12], m[13]);
        g_fn(st, 3, 4, 9,  14, m[14], m[15]);
        if (r < 6) {
            uint32_t tmp[16];
            for (int i = 0; i < 16; i++) tmp[i] = m[MSG_PERM[i]];
            for (int i = 0; i < 16; i++) m[i] = tmp[i];
        }
    }

    for (int i = 0; i < 8; i++) {
        out[i] = st[i] ^ st[i + 8];
        out[i + 8] = st[i + 8] ^ cv[i];
    }
}

static void hash_chunk_1024(const uint8_t *chunk, uint64_t chunk_counter, uint32_t out_cv[8]) {
    uint32_t cv[8];
    uint32_t words[16];
    uint32_t out[16];
    for (int i = 0; i < 8; i++) cv[i] = IV[i];
    for (int b = 0; b < 16; b++) {
        const uint8_t *bp = chunk + (size_t)b * 64u;
        for (int i = 0; i < 16; i++) words[i] = load_u32_le(bp + (size_t)i * 4u);
        uint32_t fl = 0;
        if (b == 0) fl |= FLAG_CHUNK_START;
        if (b == 15) fl |= FLAG_CHUNK_END;
        blake3_compress(cv, words, chunk_counter, 64u, fl, out);
        for (int i = 0; i < 8; i++) cv[i] = out[i];
    }
    for (int i = 0; i < 8; i++) out_cv[i] = cv[i];
}

int main(void) {
    const size_t buf_len = 1048576u; // 1 MiB = 1024 chunks of 1024 bytes
    uint8_t *buf = (uint8_t *)malloc(buf_len);
    if (!buf) abort();
    for (size_t i = 0; i < buf_len; i++) {
        buf[i] = (uint8_t)(((i * 31u + 17u) ^ (i >> 7)) & 0xFFu);
    }

    uint32_t cv_stack[54][8];
    int stack_len = 0;
    uint64_t chunk_counter = 0;

    for (int rep = 0; rep < 128; rep++) {
        for (size_t off = 0; off < buf_len; off += 1024u) {
            uint32_t new_cv[8];
            hash_chunk_1024(buf + off, chunk_counter, new_cv);
            chunk_counter++;
            uint64_t total_chunks = chunk_counter;
            while ((total_chunks & 1ULL) == 0) {
                uint32_t words[16];
                uint32_t out[16];
                stack_len--;
                for (int i = 0; i < 8; i++) words[i] = cv_stack[stack_len][i];
                for (int i = 0; i < 8; i++) words[8 + i] = new_cv[i];
                uint32_t fl = FLAG_PARENT;
                if (total_chunks == 131072ULL && stack_len == 0) fl |= FLAG_ROOT;
                blake3_compress(IV, words, 0, 64u, fl, out);
                for (int i = 0; i < 8; i++) new_cv[i] = out[i];
                total_chunks >>= 1;
            }
            for (int i = 0; i < 8; i++) cv_stack[stack_len][i] = new_cv[i];
            stack_len++;
        }
    }

    uint8_t digest[32];
    for (int i = 0; i < 8; i++) {
        uint32_t w = cv_stack[0][i];
        digest[i * 4 + 0] = (uint8_t)(w & 0xFFu);
        digest[i * 4 + 1] = (uint8_t)((w >> 8) & 0xFFu);
        digest[i * 4 + 2] = (uint8_t)((w >> 16) & 0xFFu);
        digest[i * 4 + 3] = (uint8_t)((w >> 24) & 0xFFu);
    }

    printf("RESULT=");
    for (int i = 0; i < 32; i++) printf("%02x", digest[i]);
    printf("\n");
    free(buf);
    return 0;
}
