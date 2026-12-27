#include <metal_stdlib>
using namespace metal;

// Each SIMD group owns the match starts in one 1024-byte tile. Lookahead
// may cross tiles, but never EOF. Nonempty patterns contain no line feeds.
kernel void count_lines(device const uchar *text [[buffer(0)]],
                        device const uchar *pattern [[buffer(1)]],
                        device uint *result [[buffer(2)]],
                        constant uint *params [[buffer(11)]],
                        uint tile [[threadgroup_position_in_grid]],
                        uint lane [[thread_index_in_threadgroup]],
                        uint width [[threads_per_simdgroup]]) {
    if (width != 32) {
        if (lane == 0) result[tile] = 0xffffffffu;
        return;
    }
    const uint n = params[0], m = params[1];
    const uint bit = 1u << lane;
    uint count = 0;
    bool head = false, tail = false, split = false;
    for (uint offset = 0; offset < 1024; offset += 32) {
        const uint i = tile * 1024 + offset + lane;
        const uchar c = i < n ? text[i] : 0;
        bool hit = i < n && m <= n - i && c == pattern[0];
        if (hit && m > 1) {
            hit = text[i + (m - 1)] == pattern[m - 1];
            for (uint j = 1; hit && j < m - 1; ++j) {
                if (text[i + j] != pattern[j]) { hit = false; break; }
            }
        }

        // A bit occurs in at most one mask. Comparing the masks compares
        // the last events. Only the first hit after each LF counts.
        const uint hits = simd_sum(hit ? bit : 0u);
        const uint breaks = simd_sum(c == 10 ? bit : 0u);
        if (!hits) {
            if (breaks) { split = true; tail = false; }
            continue;
        }
        const uint prior = bit - 1;
        const bool firstHit = hit && (hits & prior) <= (breaks & prior);
        const bool firstLine = !breaks || (hits & -hits) < (breaks & -breaks);
        count += simd_sum(uint(firstHit)) - uint(tail && firstLine);
        head |= !split && firstLine;
        tail = hits > breaks || (!breaks && tail);
        split |= breaks != 0;
    }

    // Bits 0 and 1 mark matching first and last fragments. Bit 2 marks
    // any LF. Fire combines these summaries in file order.
    if (lane == 0)
        result[tile] = (count << 3) | (uint(split) << 2) | (uint(tail) << 1) | uint(head);
}
