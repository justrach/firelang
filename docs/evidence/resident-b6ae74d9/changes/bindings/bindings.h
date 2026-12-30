// One process-local overlay per proof walk, entered only after a successful
// fork. Its exact tags resolve collisions by writing the other address
// through. No spare arena cell, sentinel name or hash is required.
#include <stdint.h>
#include <stdlib.h>
enum { BI_LIMIT=8388608, BI_FIRST=1024, BI_N=BI_LIMIT/8 };
static struct {
    uint64_t *r;
    uint32_t limit;
    uint32_t slot[BI_N];
} bi;
static size_t bi_bytes(void) {
    return ((size_t)bi.limit+7)/8*sizeof(uint32_t);
}
static void bi_begin(uint64_t *r) {
    if (bi.r || !r || r[1]<=BI_FIRST || r[1]>BI_LIMIT) return;
    bi.r=r;
    bi.limit=(uint32_t)r[1];
}
uint64_t fire_bi_get(uint64_t root,uint64_t i) {
    const uint64_t *r=(const uint64_t *)(uintptr_t)root;
    if (r==bi.r && i>=BI_FIRST && i<bi.limit) {
        uint32_t u=bi.slot[i>>3];
        if ((u&15)==(8u|(i&7))) return u>>4;
    }
    return r[i];
}
uint64_t fire_bi_set(uint64_t root,uint64_t i,uint64_t x) {
    uint64_t *r=(uint64_t *)(uintptr_t)root;
    if (r==bi.r && i>=BI_FIRST && i<bi.limit) {
        uint32_t *p=bi.slot+(i>>3);
        uint32_t tag=8u|(i&7);
        if (!*p || (*p&15)==tag) {
            if (x<(UINT64_C(1)<<28)) {
                *p=((uint32_t)x<<4)|tag;
                return x;
            }
            *p=0;
        }
    }
    r[i]=x;
    return x;
}
static void bi_flush(void) {
    if (!bi.r) return;
    size_t n=bi_bytes()/sizeof(uint32_t);
    for (size_t j=BI_FIRST/8;j<n;++j) {
        uint32_t v=bi.slot[j];
        if (v) {
            size_t i=(j<<3)+(v&7);
            if (!(v&8) || i>=bi.limit) abort();
            bi.r[i]=v>>4;
            bi.slot[j]=0;
        }
    }
    bi.r=NULL;
    bi.limit=0;
}
