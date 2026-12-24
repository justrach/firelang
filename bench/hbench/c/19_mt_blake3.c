#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

static const uint32_t IV[8] = {
    0x6A09E667u, 0xBB67AE85u, 0x3C6EF372u, 0xA54FF53Au,
    0x510E527Fu, 0x9B05688Cu, 0x1F83D9ABu, 0x5BE0CD19u
};

static const uint8_t MSG_PERM[16] = {2, 6, 3, 10, 7, 0, 4, 13, 1, 11, 12, 5, 9, 14, 15, 8};

#define FLAG_CHUNK_START 1u
#define FLAG_CHUNK_END   2u
#define FLAG_PARENT      4u
#define FLAG_ROOT        8u

#define THREADS     16
#define CHUNK_BYTES (4u * 1024u * 1024u)
#define NUM_TASKS   64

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

typedef struct {
    int tid;
    const uint8_t *buf;
    uint8_t *digests;
} WorkerArgs;

static void *worker(void *arg) {
    WorkerArgs *w = (WorkerArgs *)arg;
    for (int task_id = w->tid; task_id < NUM_TASKS; task_id += THREADS) {
        uint32_t cv_stack[32][8];
        int stack_len = 0;
        uint64_t local_chunks = 0;
        uint64_t base_counter = (uint64_t)task_id * 4096ULL;

        for (size_t off = 0; off < CHUNK_BYTES; off += 1024u) {
            uint32_t new_cv[8];
            hash_chunk_1024(w->buf + off, base_counter + local_chunks, new_cv);
            local_chunks++;
            uint64_t total_chunks = local_chunks;
            while ((total_chunks & 1ULL) == 0) {
                uint32_t words[16];
                uint32_t out[16];
                stack_len--;
                for (int i = 0; i < 8; i++) words[i] = cv_stack[stack_len][i];
                for (int i = 0; i < 8; i++) words[8 + i] = new_cv[i];
                uint32_t fl = FLAG_PARENT;
                if (total_chunks == 4096ULL && stack_len == 0) fl |= FLAG_ROOT;
                blake3_compress(IV, words, 0, 64u, fl, out);
                for (int i = 0; i < 8; i++) new_cv[i] = out[i];
                total_chunks >>= 1;
            }
            for (int i = 0; i < 8; i++) cv_stack[stack_len][i] = new_cv[i];
            stack_len++;
        }

        uint8_t *dst = w->digests + (size_t)task_id * 32u;
        for (int i = 0; i < 8; i++) {
            uint32_t word = cv_stack[0][i];
            dst[i * 4 + 0] = (uint8_t)(word & 0xFFu);
            dst[i * 4 + 1] = (uint8_t)((word >> 8) & 0xFFu);
            dst[i * 4 + 2] = (uint8_t)((word >> 16) & 0xFFu);
            dst[i * 4 + 3] = (uint8_t)((word >> 24) & 0xFFu);
        }
    }
    return NULL;
}

int main(void) {
    uint8_t *buf = (uint8_t *)malloc(CHUNK_BYTES);
    if (!buf) abort();
    for (size_t i = 0; i < CHUNK_BYTES; i++) {
        buf[i] = (uint8_t)(((i * 31u + 17u) ^ (i >> 7)) & 0xFFu);
    }

    uint8_t digests[NUM_TASKS * 32];
    pthread_t th[THREADS];
    WorkerArgs args[THREADS];
    for (int t = 0; t < THREADS; t++) {
        args[t].tid = t;
        args[t].buf = buf;
        args[t].digests = digests;
        if (pthread_create(&th[t], NULL, worker, &args[t]) != 0) abort();
    }
    for (int t = 0; t < THREADS; t++) {
        pthread_join(th[t], NULL);
    }

    uint8_t xor_d[32] = {0};
    uint64_t fnv = 14695981039346656037ULL;
    for (int t = 0; t < NUM_TASKS; t++) {
        for (int k = 0; k < 32; k++) {
            uint8_t b = digests[t * 32 + k];
            xor_d[k] ^= b;
            fnv = (fnv ^ (uint64_t)b) * 1099511628211ULL;
        }
    }

    printf("RESULT=");
    for (int k = 0; k < 32; k++) printf("%02x", xor_d[k]);
    printf(":%llu\n", (unsigned long long)fnv);
    free(buf);
    return 0;
}
