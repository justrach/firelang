#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

#define NUM_NODES 200000
#define DEG 6
#define NUM_EDGES (NUM_NODES * DEG)
#define INF_DIST 0x3fffffffffffffffULL

static uint64_t splitmix64(uint64_t *state) {
    uint64_t z = (*state += 0x9e3779b97f4a7c15ULL);
    z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL;
    z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL;
    return z ^ (z >> 31);
}

typedef struct {
    uint64_t dist;
    uint32_t node;
} HeapItem;

static void heap_push(HeapItem **buf, size_t *len, size_t *cap, uint64_t dist, uint32_t node) {
    if (*len == *cap) {
        size_t ncap = (*cap == 0) ? 1024 : (*cap * 2);
        *buf = (HeapItem *)realloc(*buf, ncap * sizeof(HeapItem));
        *cap = ncap;
    }
    size_t i = (*len)++;
    HeapItem *h = *buf;
    while (i > 0) {
        size_t p = (i - 1) >> 1;
        if (h[p].dist <= dist) break;
        h[i] = h[p];
        i = p;
    }
    h[i].dist = dist;
    h[i].node = node;
}

static HeapItem heap_pop(HeapItem *h, size_t *len) {
    HeapItem top = h[0];
    size_t n = --(*len);
    if (n > 0) {
        HeapItem last = h[n];
        size_t i = 0;
        for (;;) {
            size_t l = (i << 1) + 1;
            if (l >= n) break;
            size_t r = l + 1;
            size_t c = (r < n && h[r].dist < h[l].dist) ? r : l;
            if (last.dist <= h[c].dist) break;
            h[i] = h[c];
            i = c;
        }
        h[i] = last;
    }
    return top;
}

int main(void) {
    uint32_t *to = (uint32_t *)malloc((size_t)NUM_EDGES * sizeof(uint32_t));
    uint32_t *wt = (uint32_t *)malloc((size_t)NUM_EDGES * sizeof(uint32_t));
    uint64_t *dist = (uint64_t *)malloc((size_t)NUM_NODES * sizeof(uint64_t));
    if (!to || !wt || !dist) return 1;

    uint64_t rng = 0x123456789abcdef0ULL;
    for (uint32_t u = 0; u < NUM_NODES; u++) {
        size_t base = (size_t)u * DEG;
        to[base] = (u + 1 < NUM_NODES) ? (u + 1) : 0;
        wt[base] = (uint32_t)((splitmix64(&rng) % 997ULL) + 1ULL);
        for (size_t k = 1; k < DEG; k++) {
            uint64_t r1 = splitmix64(&rng);
            uint64_t r2 = splitmix64(&rng);
            to[base + k] = (uint32_t)(r1 % NUM_NODES);
            wt[base + k] = (uint32_t)((r2 % 997ULL) + 1ULL);
        }
    }

    HeapItem *heap = NULL;
    size_t hcap = 0;
    uint64_t checksum = 0;
    uint64_t max_dist = 0;

    for (uint32_t src = 0; src < 3; src++) {
        for (uint32_t i = 0; i < NUM_NODES; i++) dist[i] = INF_DIST;
        size_t hlen = 0;
        dist[src] = 0;
        heap_push(&heap, &hlen, &hcap, 0, src);

        while (hlen > 0) {
            HeapItem cur = heap_pop(heap, &hlen);
            if (cur.dist > dist[cur.node]) continue;
            size_t base = (size_t)cur.node * DEG;
            for (size_t k = 0; k < DEG; k++) {
                uint32_t v = to[base + k];
                uint64_t nd = cur.dist + (uint64_t)wt[base + k];
                if (nd < dist[v]) {
                    dist[v] = nd;
                    heap_push(&heap, &hlen, &hcap, nd, v);
                }
            }
        }

        for (uint32_t i = 0; i < NUM_NODES; i++) {
            checksum += dist[i];
            if (dist[i] > max_dist) max_dist = dist[i];
        }
    }

    printf("RESULT=%llu %llu\n", (unsigned long long)checksum, (unsigned long long)max_dist);
    free(heap);
    free(dist);
    free(wt);
    free(to);
    return 0;
}
