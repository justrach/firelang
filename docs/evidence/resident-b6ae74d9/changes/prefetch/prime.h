// Prepared checker only, after worker fork. No source is read, no request
// authorized and no published memory changed. A previous size is a hint for
// touching zeroes in a new allocation. Every shared byte read is discarded.
#include <sys/resource.h>
#define PRIME_LOCAL __attribute__((no_profile_instrument_function))
enum { PRIME_HEAP=67108864 };
static void *prime_heap;
static struct { unsigned hits, pages[3], stop, stride; } prime_stats;

static PRIME_LOCAL int prime_idle(int permit) {
    struct pollfd event = {permit,POLLIN,0};
    int ok=poll(&event,1,0)==0;
    if (!ok) prime_stats.stop=1;
    return ok;
}
static PRIME_LOCAL int prime_range(int fd,const void *p,size_t n,size_t cap,unsigned which) {
    const volatile unsigned char *read_only=p;
    size_t step=prime_stats.stride;
    if (n>cap) n=cap;
    if (!p || step<4096 || step>65536 || which>2 ||
        (!which && (p!=prime_heap || n>PRIME_HEAP))) return 0;
    for (size_t off=0,j=0;off<n;++j) {
        if (!(j%64) && !prime_idle(fd)) return 0;
        if (!which) ((volatile unsigned char *)prime_heap)[off]=0;
        else (void)read_only[off];
        ++prime_stats.pages[which];
        if (step>=n-off) break;
        off+=step;
    }
    return 1;
}
static PRIME_LOCAL void prime_work(int fd) {
    long size=sysconf(_SC_PAGESIZE);
    if (size<4096 || size>65536 || !prime_idle(fd)) return;
    prime_stats.stride=(unsigned)size;
    size_t n=parse_last?parse_last->count:0;
    if (n>PARSE_STEPS) n=0;
    size_t words=n?parse_last->points[n-1].words:0;
    if (words>PARSE_WORDS) words=PARSE_WORDS;
    if ((PRIME_MODE&1) && words && !prime_heap) {
        prime_heap=calloc(1,PRIME_HEAP);
        if (prime_heap && !prime_range(fd,prime_heap,words*sizeof(uint64_t),PRIME_HEAP,0)) return;
    }
#define SAMPLE(f,n,k) do { if (!prime_range(fd,(f),(n),sizeof(f),k)) return; } while (0)
    if (PRIME_MODE&2) {
        if (n) {
            SAMPLE(parse_last->points,n*sizeof(ParsePoint),1);
            SAMPLE(parse_last->kind,words,1);
            SAMPLE(parse_last->arena,words*sizeof(uint64_t),1);
            SAMPLE(parse_last->source,parse_last->size,1);
        }
        if (type_last) {
            SAMPLE(type_last->slots,sizeof type_last->slots,1);
            SAMPLE(type_last->data,(size_t)type_last->used*sizeof(uint32_t),1);
        }
    }
    if (PRIME_MODE&4) {
        if (body_last) {
            SAMPLE(body_last->slot,sizeof body_last->slot,2);
            SAMPLE(body_last->data,body_last->used,2);
        }
        if (term_last) {
            SAMPLE(term_last->slot,sizeof term_last->slot,2);
            SAMPLE(term_last->pool,term_last->used,2);
        }
    }
#undef SAMPLE
}
static PRIME_LOCAL __attribute__((noinline)) void prime_before(int fd) {
    int saved=errno;
    const char *s=getenv("FIRE_LIVE_PRIME_STATS");
    struct rusage a,b;
    int report=s && !strcmp(s,"1") && getrusage(RUSAGE_SELF,&a)==0;
    prime_work(fd);
    if (report && !getrusage(RUSAGE_SELF,&b)) {
#define PRIME_US(t) ((long)(t).tv_sec*1000000L+(t).tv_usec)
        fprintf(stderr,"prefetch mask=%d stride=%u private=%u front=%u proofs=%u stopped=%u faults=%ld cpu_us=%ld\n",
                PRIME_MODE,prime_stats.stride,prime_stats.pages[0],prime_stats.pages[1],prime_stats.pages[2],
                prime_stats.stop,b.ru_minflt-a.ru_minflt,
                PRIME_US(b.ru_utime)-PRIME_US(a.ru_utime)+PRIME_US(b.ru_stime)-PRIME_US(a.ru_stime));
#undef PRIME_US
    }
    errno=saved;
}
// Only compiler IR calls this allocator. The arena never comes from an
// earlier build. No zero allocation is published to the controller.
PRIME_LOCAL void *fire_prime_calloc(size_t count,size_t width) {
    if (count==1 && width==PRIME_HEAP && prime_heap) {
        int saved=errno;
        void *p=prime_heap;
        prime_heap=NULL;
        ++prime_stats.hits;
        const char *s=getenv("FIRE_LIVE_PRIME_STATS");
        if (s && !strcmp(s,"1")) fprintf(stderr,"prefetch consumed=%u\n",prime_stats.hits);
        errno=saved;
        return p;
    }
    return calloc(count,width);
}
#undef PRIME_LOCAL
