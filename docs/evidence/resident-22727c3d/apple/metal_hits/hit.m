#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

enum { SLOTS=65536, PROBES=8, EDITS=9 };
typedef struct { unsigned char key[32]; unsigned char answer; } Answer;
_Static_assert(sizeof(Answer)==33 && __BYTE_ORDER__==__ORDER_LITTLE_ENDIAN__, "layout");
static id<MTLDevice> device;
static id<MTLCommandQueue> queue;
static id<MTLComputePipelineState> byteKernel, indexKernel;
static id<MTLBuffer> inputs[EDITS], outputs[EDITS], transientInput, transientOutput;
static const char *methods[] = {"cpu", "resident", "staged"};
static const char *names[] = {"fdu-1","fdu-2","fdu-3","ffd-1","ffd-2","ffd-3","fjq-1","fjq-2","fjq-3"};

#define CHECK(ok, ...) do { if (!(ok)) { fprintf(stderr, __VA_ARGS__); fputc('\n',stderr); exit(1); } } while (0)
static uint64_t now(void) { return clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW); }

static id<MTLComputePipelineState> pipeline(id<MTLLibrary> lib, NSString *name) {
    NSError *err=nil;
    id<MTLFunction> fn=[lib newFunctionWithName:name];
    CHECK(fn, "missing %s", name.UTF8String);
    id<MTLComputePipelineState> ps=[device newComputePipelineStateWithFunction:fn error:&err];
    CHECK(ps, "pipeline failed %s",err.localizedDescription.UTF8String);
    return ps;
}

static uint64_t setup(NSString *path, bool timed) {
    NSError *err=nil;
    NSString *src=[NSString stringWithContentsOfFile:path encoding:NSUTF8StringEncoding error:&err];
    CHECK(src, "missing source %s",err.localizedDescription.UTF8String);
    uint64_t start=timed ? now() : 0;
    device=MTLCreateSystemDefaultDevice();
    CHECK(device && device.hasUnifiedMemory, "Metal device with unified memory required");
    queue=[device newCommandQueue];
    CHECK(queue,"command queue unavailable");
    id<MTLLibrary> lib=[device newLibraryWithSource:src options:nil error:&err];
    CHECK(lib, "shader compilation failed %s",err.localizedDescription.UTF8String);
    byteKernel=pipeline(lib,@"lookup");
    uint64_t ns=timed ? now()-start : 0;
    indexKernel=pipeline(lib,@"position");
    return ns;
}

static void dispatch(id<MTLComputePipelineState> ps, id<MTLBuffer> src,
                     id<MTLBuffer> dst, size_t count) {
    id<MTLCommandBuffer> cmd=[queue commandBuffer];
    id<MTLComputeCommandEncoder> encoder=[cmd computeCommandEncoder];
    CHECK(encoder,"cannot encode");
    [encoder setComputePipelineState:ps];
    [encoder setBuffer:src offset:0 atIndex:0];
    [encoder setBuffer:dst offset:0 atIndex:1];
    [encoder dispatchThreads:MTLSizeMake(count,1,1)
       threadsPerThreadgroup:MTLSizeMake(MIN(128u,ps.maxTotalThreadsPerThreadgroup),1,1)];
    [encoder endEncoding];
    [cmd commit];
    [cmd waitUntilCompleted];
    CHECK(cmd.status==MTLCommandBufferStatusCompleted,"Metal failed %s",cmd.error.localizedDescription.UTF8String);
}

// Same as bootstrap/live/host.c slot(), parameterized by captured table.
static inline const Answer *slot(const Answer *cache, const unsigned char key[32]) {
    uint32_t start;
    memcpy(&start, key, sizeof start);
    for (unsigned i=0; i<PROBES; ++i) {
        const Answer *item=cache+(start+i)%SLOTS;
        if (!item->answer || !memcmp(item->key,key,32)) return item;
    }
    return NULL;
}

static void cpu(const Answer *rows, unsigned char *out, size_t n) {
    for (size_t k=0; k<n; ++k) {
        const Answer *item=slot(rows,rows[SLOTS+k].key);
        out[k]=item ? item->answer : 0;
    }
}

// Independent byte-wise oracle, including empty slot vs probe exhaustion.
static uint32_t oracle(const Answer *table, const unsigned char *key, size_t *collisions) {
    unsigned i=key[0]+256u*key[1];
    for (unsigned step=0; step<8; ++step) {
        if (!table[i].answer) return i;
        unsigned j=0;
        while (j<32 && table[i].key[j]==key[j]) ++j;
        if (j==32) return i;
        ++*collisions;
        if (++i==SLOTS) i=0;
    }
    return SLOTS;
}

static id<MTLBuffer> buffer(size_t bytes) {
    id<MTLBuffer> b=[device newBufferWithLength:bytes options:MTLResourceStorageModeShared];
    CHECK(b,"allocation failed for %zu bytes", bytes);
    return b;
}

static void checkSlots(const char *name, id<MTLBuffer> src, size_t n, const uint32_t *forced) {
    const Answer *rows=src.contents;
    id<MTLBuffer> pos=buffer(sizeof(uint32_t)*n);
    memset(pos.contents,0xff,n*sizeof(uint32_t));
    dispatch(indexKernel,src,pos,n);
    const uint32_t *gpu=pos.contents;
    size_t hits=0, exhausted=0, collisions=0, displaced=0;
    for (size_t k=0; k<n; ++k) {
        const Answer *q=rows+SLOTS+k;
        size_t before=collisions;
        uint32_t expected=oracle(rows,q->key,&collisions);
        const Answer *found=slot(rows,q->key);
        CHECK((!forced || forced[k]==expected) && gpu[k]==expected &&
              (found ? (uint32_t)(found-rows) : SLOTS)==expected,
              "%s request %zu position mismatch",name,k);
        unsigned answer=expected==SLOTS ? 0 : rows[expected].answer;
        CHECK(q->answer==answer,"%s request %zu differs from recorded answer",name,k);
        hits+=answer!=0;
        exhausted+=expected==SLOTS;
        displaced+=before!=collisions;
    }
    if (!forced)
        printf("{\"kind\":\"input\",\"edit\":\"%s\",\"requests\":%zu,\"hits\":%zu,\"empty\":%zu,"
               "\"exhausted\":%zu,\"with_collision\":%zu,\"collisions\":%zu}\n",
               name,n,hits,n-hits-exhausted,exhausted,displaced,collisions);
}

// Synthetic adversarial cases are used only for correctness. The returned
// position matters even when a miss would hide an incorrect early stop.
static void edges(void) {
    enum { N=32+8+4 };
    uint32_t expected[N];
    id<MTLBuffer> b=buffer((SLOTS+N)*sizeof(Answer)), out=buffer(N);
    Answer *a=b.contents, *q=a+SLOTS;
    memset(a,0,b.length);
    // An occupied record with a duplicate later in the chain.
    a[64].key[0]=64; a[64].answer=1;
    a[65]=a[64]; a[65].answer=2;
    for (unsigned j=0;j<32;++j) {
        q[j]=a[64]; q[j].key[j]^=0x80; q[j].answer=0;
        expected[j]=j==0 ? 192 : j==1 ? 32832 : 66;
    }
    q[32]=a[64]; expected[32]=64;
    // UINT32_MAX wraps through zero. A ninth matching record is out of range.
    for (unsigned j=0;j<9;++j) {
        unsigned i=(65535u+j)%SLOTS;
        memset(a[i].key,255,4); a[i].key[31]=j; a[i].answer=1+(j%2);
        q[33+j]=a[i]; expected[33+j]=j==8 ? SLOTS : i;
    }
    q[41].answer=0;
    // An empty slot hides a later match. The all-zero key has no null semantics.
    a[102].key[0]=100; a[102].answer=1;
    q[42]=a[102]; q[42].answer=0; expected[42]=100;
    expected[43]=SLOTS;
    checkSlots("edges",b,N,expected);
    // Poison the recorded answer column so that reusing it would fail.
    unsigned char correct[N], scalar[N];
    for (unsigned j=0;j<N;++j) { correct[j]=q[j].answer; q[j].answer^=255; }
    cpu(a,scalar,N);
    dispatch(byteKernel,b,out,N);
    CHECK(!memcmp(correct,scalar,N) && !memcmp(correct,out.contents,N),"mutation mismatch");
}

static size_t count[EDITS];
static unsigned char *answers, *expected[EDITS];

static void load(NSString *folder) {
    size_t maxBytes=0, maxCount=0;
    for (int i=0;i<EDITS;++i) @autoreleasepool {
        NSString *file=[folder stringByAppendingPathComponent:[NSString stringWithFormat:@"%s.bin",names[i]]];
        NSData *data=[NSData dataWithContentsOfFile:file];
        CHECK(data && data.length%sizeof(Answer)==0 && data.length/sizeof(Answer)>SLOTS &&
              data.length/sizeof(Answer)<=UINT32_MAX,"invalid input %s",file.UTF8String);
        count[i]=data.length/sizeof(Answer)-SLOTS;
        inputs[i]=buffer(data.length);
        outputs[i]=buffer(count[i]);
        memcpy(inputs[i].contents,data.bytes,data.length);
        checkSlots(names[i],inputs[i],count[i],NULL);
        const Answer *records=inputs[i].contents;
        expected[i]=malloc(count[i]);
        CHECK(expected[i],"cannot allocate reference");
        for (size_t j=0;j<count[i];++j) expected[i][j]=records[SLOTS+j].answer;
        maxBytes=MAX(maxBytes,data.length);
        maxCount=MAX(maxCount,count[i]);
    }
    transientInput=buffer(maxBytes);
    transientOutput=buffer(maxCount);
    answers=malloc(maxCount);
    CHECK(answers,"cannot allocate result");
}

static uint64_t run(int i, int method, bool timed) {
    size_t n=count[i], bytes=inputs[i].length;
    const Answer *table=inputs[i].contents;
    unsigned char *readback=method==1 ? outputs[i].contents : answers;
    // Clear outputs outside timing. Preloaded path exposes shared bytes directly.
    memset(readback,255,n);
    if (method==2) memset(transientOutput.contents,255,n);
    uint64_t start=timed ? now() : 0;
    if (method==0) {
        cpu(table,readback,n);
    } else if (method==1) {
        dispatch(byteKernel,inputs[i],outputs[i],n);
    } else {
        memcpy(transientInput.contents,table,bytes);
        dispatch(byteKernel,transientInput,transientOutput,n);
        memcpy(readback,transientOutput.contents,n);
    }
    uint64_t ns=timed ? now()-start : 0;
    CHECK(!memcmp(readback,expected[i],n),"wrong answer in %s %s",methods[method], names[i]);
    return ns;
}

int main(int argc, char **argv) {
    @autoreleasepool {
        CHECK(argc==3 || argc==4,"usage: ./run.sh INPUT_DIR [--check|ROUNDS]");
        bool timed=argc==3 || strcmp(argv[3],"--check");
        char *end=NULL;
        long rounds=argc==3 ? 7 : timed ? strtol(argv[3],&end,10) : 0;
        CHECK(!timed || (rounds>0 && rounds<=999 && (!end || !*end)), "invalid rounds");
        uint64_t setupNS=setup(@(argv[1]),timed);
        edges();
        load(@(argv[2]));
        for (int i=0;i<EDITS;++i)
            for (int m=0;m<3;++m) @autoreleasepool { run(i,m,false); }
        printf("{\"kind\":\"validated\",\"device\":\"%s\",\"edge_cases\":44,\"edits\":9}\n",
               device.name.UTF8String);
        if (timed) printf("{\"kind\":\"setup\",\"ns\":%llu,\"rounds\":%ld}\n",setupNS,rounds);
        for (int r=0;r<rounds;++r) {
            uint64_t ns[EDITS][3];
            // Rotate edit order and balance all six method permutations.
            for (int j=0;j<EDITS;++j) {
                int i=(r%2 ? r+EDITS-1-j : r+j)%EDITS;
                for (int k=0;k<3;++k) @autoreleasepool {
                    int m=(r+i+(r%2 ? 2-k : k))%3;
                    ns[i][m]=run(i,m,true);
                }
            }
            for (int i=0;i<EDITS;++i)
                printf("{\"kind\":\"time\",\"round\":%d,\"edit\":\"%s\",\"cpu_ns\":%llu,"
                       "\"resident_ns\":%llu,\"staged_ns\":%llu}\n",r+1,names[i],ns[i][0],ns[i][1],ns[i][2]);
        }
        for (int i=0;i<EDITS;++i) free(expected[i]);
        free(answers);
    }
    return 0;
}
