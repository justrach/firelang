#include <metal_stdlib>
using namespace metal;
// Sixteen bytes per lane with optional 17th byte for lookahead.
kernel void candidates(device const uchar* s [[buffer(0)]],
                       device const uint* tasks [[buffer(1)]],
                       device uint* masks [[buffer(2)]],
                       uint id [[thread_position_in_grid]]) {
    const uint t=tasks[id], base=t>>5, n=t&31u;
    uint bits=0, bad=0;
    #pragma clang loop unroll(full)
    for(uint j=0;j<16;++j) {
        if(j<n) {
            const uchar a=s[base+j];
            bad |= uint((a<32)|(a>126)|(a=='"')|(a=='|')|(a==';'));
            if(j+1<n) {
                const uchar b=s[base+j+1];
                const bool hit=(((a=='f')||(a=='v')) && ((b>='0')&&(b<='9'))) ||
                         ((a=='i')&&(b=='o')) || ((a=='l')&&(b=='i'));
                bits |= uint(hit)<<j;
            }
        }
    }
    masks[id]=bits|(bad<<31);
}
