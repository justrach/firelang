#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <arm_neon.h>
#include <mach/mach_time.h>
#include <stdint.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>

#define REQUIRE(expr) do { if (!(expr)) { fprintf(stderr,"failure at line %d: %s\n",__LINE__,#expr); exit(2); } } while (0)
typedef const uint8_t *Data;
typedef size_t (*Scan)(Data,size_t,Data,size_t);
__attribute__((noinline)) static size_t retained(Data a,size_t n,Data b,size_t m) {
    size_t parse_common=0;
    while (parse_common<n && parse_common<m &&
           a[parse_common]==b[parse_common]) ++parse_common;
    return parse_common;
}
__attribute__((noinline)) static size_t blocks(Data a,size_t n,Data b,size_t m) {
    size_t end=n<m?n:m,i=0;
    while (end-i>=1024 && !memcmp(a+i,b+i,1024)) i+=1024;
    while (end-i>=32 && !memcmp(a+i,b+i,32)) i+=32;
    while (i<end && a[i]==b[i]) ++i;
    return i;
}
__attribute__((noinline)) static size_t neon(Data a,size_t n,Data b,size_t m) {
    size_t end=n<m?n:m,i=0;
    while (end-i>=64) {
        uint8x16_t u=veorq_u8(vld1q_u8(a+i),vld1q_u8(b+i));
        uint8x16_t v=veorq_u8(vld1q_u8(a+i+16),vld1q_u8(b+i+16));
        uint8x16_t w=veorq_u8(vld1q_u8(a+i+32),vld1q_u8(b+i+32));
        uint8x16_t x=veorq_u8(vld1q_u8(a+i+48),vld1q_u8(b+i+48));
        if (vmaxvq_u8(vorrq_u8(vorrq_u8(u,v),vorrq_u8(w,x)))) break;
        i+=64;
    }
    while (i<end && a[i]==b[i]) ++i;
    return i;
}
static NSString *shader=
@"#include <metal_stdlib>\n"
@"using namespace metal;\n"
@"kernel void prefix(device const uint4 *a [[buffer(0)]], device const uint4 *b [[buffer(1)]],"
@" constant uint &n [[buffer(2)]], device atomic_uint *result [[buffer(3)]],"
@" uint i [[thread_position_in_grid]], uint lane [[thread_index_in_simdgroup]]) {"
@" uint p=16*i, first=n;"
@" if (p+16<=n) {"
@"   uint4 x=a[i]^b[i];"
@"   if (any(x!=uint4(0))) {"
@"     uint j=x.x?0u:(x.y?1u:(x.z?2u:3u));"
@"     first=p+j*4+ctz(x[j])/8;"
@"   }"
@" } else {"
@"   device const uchar *u=(device const uchar*)a;"
@"   device const uchar *v=(device const uchar*)b;"
@"   for (uint j=p;j<n;j++) if (u[j]!=v[j]) { first=j; break; }"
@" }"
@" uint group=simd_min(first);"
@" if (lane==0 && group<n) atomic_fetch_min_explicit(result,group,memory_order_relaxed);"
@"}";
static id<MTLDevice> gpu;
static id<MTLCommandQueue> queue;
static id<MTLComputePipelineState> pipeState;
static id<MTLBuffer> oldBytes,newBytes,answer;
static void setup(void) {
    gpu=MTLCreateSystemDefaultDevice();
    REQUIRE(gpu);
    queue=[gpu newCommandQueue];
    NSError *error=nil;
    id<MTLLibrary> lib=[gpu newLibraryWithSource:shader options:nil error:&error];
    if (!lib) NSLog(@"Metal source %@",error);
    REQUIRE(lib && queue);
    id<MTLFunction> f=[lib newFunctionWithName:@"prefix"];
    pipeState=[gpu newComputePipelineStateWithFunction:f error:&error];
    if (!pipeState) NSLog(@"Metal pipeline %@",error);
    REQUIRE(pipeState && pipeState.maxTotalThreadsPerThreadgroup>=128);
}
static void upload(Data a,size_t n,Data b,size_t m) {
    oldBytes=[gpu newBufferWithBytes:a length:n?n:1 options:MTLResourceStorageModeShared];
    newBytes=[gpu newBufferWithBytes:b length:m?m:1 options:MTLResourceStorageModeShared];
    answer=[gpu newBufferWithLength:4 options:MTLResourceStorageModeShared];
    REQUIRE(oldBytes && newBytes && answer);
}
static size_t dispatch(size_t n,size_t m) {
    uint32_t count=(uint32_t)(n<m?n:m);
    if (!count) return 0;
    *(uint32_t *)answer.contents=count;
    id<MTLCommandBuffer> cmd=[queue commandBuffer];
    id<MTLComputeCommandEncoder> enc=[cmd computeCommandEncoder];
    REQUIRE(cmd && enc);
    [enc setComputePipelineState:pipeState];
    [enc setBuffer:oldBytes offset:0 atIndex:0];
    [enc setBuffer:newBytes offset:0 atIndex:1];
    [enc setBytes:&count length:4 atIndex:2];
    [enc setBuffer:answer offset:0 atIndex:3];
    [enc dispatchThreads:MTLSizeMake((count+15)/16,1,1) threadsPerThreadgroup:MTLSizeMake(128,1,1)];
    [enc endEncoding];
    [cmd commit];
    [cmd waitUntilCompleted];
    REQUIRE(cmd.status==MTLCommandBufferStatusCompleted);
    return *(uint32_t *)answer.contents;
}
static void check(Data a,size_t n,Data b,size_t m,size_t ref) {
    REQUIRE(retained(a,n,b,m)==ref && blocks(a,n,b,m)==ref && neon(a,n,b,m)==ref);
    upload(a,n,b,m);
    REQUIRE(dispatch(n,m)==ref);
}
static void boundaries(void) {
    const size_t size=1114113;
    uint8_t *a=malloc(size+8),*b=malloc(size+8);
    REQUIRE(a && b);
    for (size_t i=0;i<size;i++) a[i+1]=b[i+3]=(uint8_t)(i*137);
    size_t positions[]={0,1,2,3,4,7,8,11,12,14,15,16,17,31,32,33,63,64,65,511,512,513,
                         1023,1024,1025,2047,2048,2049,4095,4096,4097,65535,65536,1114111,1114112};
    unsigned tests=0;
    for (unsigned k=0;k<sizeof positions/sizeof *positions;k++) {
        size_t p=positions[k];
        check(a+1,p,b+3,p+1,p);
        check(a+1,p+1,b+3,p,p);
        b[p+3]^=0x80;
        check(a+1,p+1,b+3,p+1,p);
        check(a+1,size,b+3,size,p);
        b[p+3]^=0x80;
        tests+=4;
    }
    check(a+1,size,b+3,size,size);
    memset(b+3,0,size);
    check(a+1,size,b+3,size,1);
    printf("PASS %u boundary and mutation checks, GPU %s\n",tests+2,gpu.name.UTF8String);
    free(a);free(b);
}
static NSData *loadInput(const char *name) {
    NSData *x=[NSData dataWithContentsOfFile:[NSString stringWithUTF8String:name]];
    REQUIRE(x && x.length && x.length<=1114113);
    return x;
}
int main(int argc,char **argv) {
    @autoreleasepool {
        REQUIRE(argc>=2);
        if (!strcmp(argv[1],"check")) {
            setup(); boundaries();
            REQUIRE((argc-2)%3==0);
            for(int i=2;i<argc;i+=3) {
                NSData *a=loadInput(argv[i]), *b=loadInput(argv[i+1]);
                check(a.bytes,a.length,b.bytes,b.length,strtoull(argv[i+2],NULL,10));
            }
            printf("PASS %d historical pairs\n",(argc-2)/3);
            return 0;
        }
        REQUIRE(argc==4);
        NSData *a=loadInput(argv[2]),*b=loadInput(argv[3]);
        size_t n=a.length,m=b.length;
        Data s=a.bytes,t=b.bytes;
        Scan cpu=NULL;
        if (!strcmp(argv[1],"retained")) cpu=retained;
        if (!strcmp(argv[1],"memcmp")) cpu=blocks;
        if (!strcmp(argv[1],"neon")) cpu=neon;
        int full=!strcmp(argv[1],"full"), copy=!strcmp(argv[1],"copy"), ready=!strcmp(argv[1],"ready");
        REQUIRE(cpu || full || copy || ready);
        uint8_t x[4097]={0},y[4097]={0}; y[4095]=3;
        if (cpu) REQUIRE(cpu(x,sizeof x,y,sizeof y)==4095);
        if (!cpu && !full) {
            setup(); upload(x,sizeof x,y,sizeof y);
            REQUIRE(dispatch(sizeof x,sizeof y)==4095);
            if (ready) upload(s,n,t,m);
        }
        mach_timebase_info_data_t info;mach_timebase_info(&info);
        uint64_t start=mach_absolute_time();
        size_t result;
        uint64_t prepared=start, transferred=start;
        if (cpu) result=cpu(s,n,t,m);
        else {
            if (full) { setup(); prepared=mach_absolute_time(); }
            if (!ready) upload(s,n,t,m);
            if (full) transferred=mach_absolute_time();
            result=dispatch(n,m);
        }
        uint64_t elapsed=mach_absolute_time()-start;
        double ns=(double)info.numer/info.denom;
        printf("%zu %.0f %.0f %.0f\n",result,elapsed*ns,(prepared-start)*ns,(transferred-prepared)*ns);
    }
    return 0;
}
