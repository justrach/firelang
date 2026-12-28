#include <metal_stdlib>
using namespace metal;

// The query answer byte belongs only to the host-side correctness check.
struct Record { packed_uchar4 key[8]; uchar answer; };
static_assert(sizeof(Record) == 33, "expected 33-byte row");

inline bool equal_key(device const Record &a, device const Record &b) {
    #pragma unroll
    for (uint j=0; j<8; ++j)
        if (any(uchar4(a.key[j]) != uchar4(b.key[j]))) return false;
    return true;
}

inline uint locate(device const Record *table, device const Record &q) {
    // Modulo 65536 only depends on the low two little-endian bytes.
    uint start = uint(q.key[0].x) | (uint(q.key[0].y) << 8);
    for (uint n=0; n<8; ++n) {
        uint i = (start+n) & 65535u;
        if (!table[i].answer || equal_key(table[i], q)) return i;
    }
    return 65536u;
}

kernel void lookup(device const Record *rows [[buffer(0)]],
                   device uchar *out [[buffer(1)]],
                   uint tid [[thread_position_in_grid]]) {
    uint i = locate(rows, rows[65536u + tid]);
    out[tid] = i == 65536u ? 0 : rows[i].answer;
}

// Extra diagnostics only. Never dispatch this kernel in the timing loop.
kernel void position(device const Record *rows [[buffer(0)]],
                     device uint *out [[buffer(1)]],
                     uint tid [[thread_position_in_grid]]) {
    out[tid] = locate(rows, rows[65536u + tid]);
}
