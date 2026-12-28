#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <assert.h>
#include <stdint.h>
#include <stdlib.h>
#include <time.h>
#include "neon.h"
static uint64_t tick(void) {return clock_gettime_nsec_np(CLOCK_UPTIME_RAW);}
typedef struct {uint32_t offset,n;} Span;
typedef struct {
    const uint8_t *p;
    size_t size,n,blocks;
    Span *spans;
    uint32_t *out,*ref;
} Batch;
static Batch parse(const uint8_t *p, size_t size) {
    assert(size>4 && size<(1u<<27));
    Batch b={p,size,0,0,calloc(size/4,sizeof(Span)),malloc(size*4),malloc(size*4)};
    assert(b.spans && b.out && b.ref);
    for (size_t i=0;i<size;) {
        assert(size-i>=4);
        uint32_t n; memcpy(&n,p+i,4); i+=4;
        assert(n>0 && n<=65536 && n<=size-i);
        b.spans[b.n++]=(Span){(uint32_t)i,n};
        b.blocks+=(n+15)/16;
        i+=n;
    }
    return b;
}
static size_t scalar(const uint8_t *s, size_t n,uint32_t *out) {
    size_t k=0;
    for (size_t i=0;i<n;++i) {
        uint8_t a=s[i];
        if (a<32 || a>126 || a=='"' || a=='|' || a==';') return SIZE_MAX;
        if (i+1==n) break;
        uint8_t b=s[i+1];
        if (((a=='v'||a=='f') && b>='0' && b<='9') || (a=='i' && b=='o') ||
             (a=='l'&&b=='i')) out[k++]=(uint32_t)i;
    }
    return k;
}
// Results are a count followed by the strictly ascending positions.
// UINT32_MAX denotes an invalid string with zero associated positions.
static size_t direct(Batch b,int useNEON,uint32_t *out) {
    size_t used=0;
    for (size_t i=0;i<b.n;++i) {
        Span q=b.spans[i];
        size_t count=useNEON?neon_scan(b.p+q.offset,q.n,out+used+1):scalar(b.p+q.offset,q.n,out+used+1);
        out[used++]=(uint32_t)count;
        if (count!=SIZE_MAX) used+=count;
    }
    return used;
}
static void pack(Batch b,uint32_t *tasks,uint8_t *input) {
    memcpy(input,b.p,b.size);
    size_t j=0;
    for (size_t i=0;i<b.n;i++) {
        Span q=b.spans[i];
        for (uint32_t k=0;k<q.n;k+=16) tasks[j++]=((q.offset+k)<<5)|MIN(17u,q.n-k);
    }
    assert(j==b.blocks);
}
static size_t expand(Batch b,const uint32_t *m) {
    size_t used=0;
    for(size_t i=0;i<b.n;i++) {
        size_t at=used++;
        uint32_t invalid=0;
        for(uint32_t k=0;k<b.spans[i].n;k+=16) {
            uint32_t bits=*m++;
            invalid|=bits;
            bits &=65535;
            while (bits) {
                b.out[used++]=k+__builtin_ctz(bits);
                bits&=bits-1;
            }
        }
        b.out[at]=(uint32_t)(used-at-1);
        if (invalid>>31) {used=at+1;b.out[at]=UINT32_MAX;}
    }
    return used;
}
static id<MTLDevice> gpu;
static id<MTLCommandQueue> queue;
static id<MTLComputePipelineState> state;
static id<MTLBuffer> input,ops,output;
static uint64_t dispatch(Batch b) {
    id<MTLCommandBuffer> cmd=[queue commandBuffer];
    id<MTLComputeCommandEncoder> e=[cmd computeCommandEncoder];
    [e setComputePipelineState:state];
    [e setBuffer:input offset:0 atIndex:0];
    [e setBuffer:ops offset:0 atIndex:1];
    [e setBuffer:output offset:0 atIndex:2];
    [e dispatchThreads:MTLSizeMake(b.blocks,1,1)
        threadsPerThreadgroup:MTLSizeMake(MIN(256u,state.maxTotalThreadsPerThreadgroup),1,1)];
    [e endEncoding];[cmd commit];[cmd waitUntilCompleted];
    if(cmd.status!=MTLCommandBufferStatusCompleted){NSLog(@"%@",cmd.error);abort();}
    return (uint64_t)((cmd.GPUEndTime-cmd.GPUStartTime)*1e9);
}
static void initialize(NSString *path) {
    uint64_t t=tick();
    gpu=MTLCreateSystemDefaultDevice();
    assert(gpu && gpu.hasUnifiedMemory);
    queue=[gpu newCommandQueue];
    NSError *error=nil;
    id<MTLLibrary> lib=[gpu newLibraryWithURL:[NSURL fileURLWithPath:path] error:&error];
    if (!lib) {NSLog(@"%@",error);abort();}
    state=[gpu newComputePipelineStateWithFunction:[lib newFunctionWithName:@"candidates"] error:&error];
    if (!state) {NSLog(@"%@",error);abort();}
    assert(queue);
    uint64_t load=tick()-t;t=tick();
    input=[gpu newBufferWithLength:8*1024*1024 options:MTLResourceStorageModeShared];
    ops=[gpu newBufferWithLength:4*1024*1024 options:MTLResourceStorageModeShared];
    output=[gpu newBufferWithLength:4*1024*1024 options:MTLResourceStorageModeShared];
    assert(input && ops && output);
    printf("{\"device\":\"%s\",\"init\":%llu,\"buffers\":%llu}\n",gpu.name.UTF8String,load,tick()-t);
}
static void measure(NSData *raw,const char *name,int round,int j) {
    Batch b=parse(raw.bytes,raw.length);
    assert(b.size<=input.length && b.blocks*4<=ops.length && b.blocks*4<=output.length);
    size_t count=direct(b,0,b.ref);
    const char *mode[]={"scalar","neon","ready","staged"};
    for (int a=0;a<4;a++) @autoreleasepool {
        int m=(a+(round+j+4)/2)%4;
        if((round+j)&1) m=3-m;
        memset(b.out,0x55,count*sizeof(uint32_t));
        if(m>=2) memset(output.contents,0xaa,b.blocks*4);
        if(m==2) pack(b,ops.contents,input.contents);
        uint64_t t=tick(),kernel=0,packTime=0,cmdTime=0,expandTime=0;
        size_t size;
        if(m<2) size=direct(b,m,b.out);
        else {
            if(m==3) pack(b,ops.contents,input.contents);
            uint64_t sub=tick();
            packTime=sub-t;
            kernel=dispatch(b);
            uint64_t done=tick();
            cmdTime=done-sub;
            size=expand(b,output.contents);
            expandTime=tick()-done;
        }
        uint64_t elapsed=tick()-t;
        assert(size==count && !memcmp(b.out,b.ref,count*sizeof(uint32_t)));
        printf("{\"round\":%d,\"name\":\"%s\",\"mode\":\"%s\",\"ns\":%llu,\"kernel\":%llu,\"pack\":%llu,\"dispatch\":%llu,\"expand\":%llu,\"bytes\":%zu,\"spans\":%zu,\"blocks\":%zu,\"words\":%zu}\n",round,name,mode[m],elapsed,kernel,packTime,cmdTime,expandTime,b.size,b.n,b.blocks,count);
    }
    free(b.spans);free(b.out);free(b.ref);
}
int main(int argc,char **argv) {
    @autoreleasepool {
        assert(argc==13);
        initialize(@(argv[1]));
        int round=atoi(argv[2]);
        NSData *test=[NSData dataWithContentsOfFile:@(argv[3])];
        assert(test);
        measure(test,"boundary",-1,0);
        if (round<0) return 0;
        for (int j=0;j<9;j++) @autoreleasepool {
            NSString *s=@(argv[4+(round%2?8-j:j)]);
            NSData *raw=[NSData dataWithContentsOfFile:s];
            assert(raw);
            measure(raw,s.lastPathComponent.UTF8String,round,j);
        }
    }
}
