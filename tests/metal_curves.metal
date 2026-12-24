#include <metal_stdlib>
using namespace metal;
using namespace metal::raytracing;

// Eight strands of seven control points each, far enough apart that a ray can meet only its own one.
constant uint kStrands = 8;
constant uint kPoints = 7;
constant uint kStraight = 9; // this shape has straight strands of one radius

// A basis is numbered as in the record of Metal.accelBuild: B-spline, Catmull-Rom, linear, Bezier.
static uint segments(uint basis) { return basis == 2 ? 6 : basis == 3 ? 2 : 4; }
static uint advance(uint basis) { return basis == 3 ? 3 : 1; }

static float4 weights(uint basis, float u) {
    float v = 1.0f - u;
    switch (basis) {
    case 0: return float4(v * v * v, 3.0f * u * u * u - 6.0f * u * u + 4.0f, 3.0f * v * v * v - 6.0f * v * v + 4.0f, u * u * u) / 6.0f;
    case 1: return float4(-u * v * v, 3.0f * u * u * u - 5.0f * u * u + 2.0f, 3.0f * v * v * v - 5.0f * v * v + 2.0f, -v * u * u) / 2.0f;
    case 2: return float4(v, u, 0.0f, 0.0f);
    default: return float4(v * v * v, 3.0f * u * v * v, 3.0f * u * u * v, u * u * u);
    }
}

// Position and radius of a control point. Point 3 lies between its neighbours, so that Bezier strands stay smooth.
static float4 wave(uint shape, uint strand, float j) {
    float a = j + 0.9f * float(shape), q = float(strand);
    if (shape == kStraight) return float4(0.35f * (j - 3.0f), 4.0f * q, 0.0f, 0.08f);
    return float4(0.35f * (j - 3.0f), 4.0f * q + 0.25f * sin(1.3f * a + q), 0.25f * cos(1.1f * a + 2.0f * q), 0.06f + 0.03f * sin(a + q));
}
static float4 control(uint shape, uint strand, uint j) {
    return j == 3 ? 0.5f * (wave(shape, strand, 2.0f) + wave(shape, strand, 4.0f)) : wave(shape, strand, float(j));
}

struct Point { packed_float3 at; float radius; uint unused; };

kernel void curve_points(device Point *p [[buffer(0)]], constant uint *params [[buffer(11)]], uint i [[thread_position_in_grid]]) {
    if (i >= kStrands * kPoints) return;
    float4 c = control(params[0], i / kPoints, i % kPoints);
    p[i] = { c.xyz, c.w, 0 };
}

kernel void curve_segments(device uint *first [[buffer(0)]], constant uint *params [[buffer(11)]], uint i [[thread_position_in_grid]]) {
    uint n = segments(params[0]);
    if (i < kStrands * n) first[i] = i / n * kPoints + i % n * advance(params[0]);
}

// Position and radius at u, which counts segments: 1.5 is the middle of the second one.
static float4 along(thread const float4 *p, uint basis, float u) {
    uint segment = min(uint(u), segments(basis) - 1);
    float4 w = weights(basis, u - float(segment)), c = 0.0f;
    for (uint k = 0; k < (basis == 2 ? 2u : 4u); ++k) c += w[k] * p[segment * advance(basis) + k];
    return c;
}

// The signed distance from x to all balls along the strand, and where it is reached.
struct Near { float gap, u; float4 ball; };
static Near nearest(thread const float4 *p, uint basis, float3 x) {
    Near n = { INFINITY, 0.0f, 0.0f };
    float end = float(segments(basis));
    for (uint k = 0; k <= 16 * segments(basis); ++k) {
        float4 c = along(p, basis, k / 16.0f);
        float gap = distance(x, c.xyz) - c.w;
        if (gap < n.gap) n = { gap, k / 16.0f, c };
    }
    float lo = max(n.u - 0.0625f, 0.0f), hi = min(n.u + 0.0625f, end);
    for (uint k = 0; k < 16; ++k) {
        float a = mix(lo, hi, 1.0f / 3.0f), b = mix(lo, hi, 2.0f / 3.0f);
        float4 ca = along(p, basis, a), cb = along(p, basis, b);
        if (distance(x, ca.xyz) - ca.w < distance(x, cb.xyz) - cb.w) hi = b; else lo = a;
    }
    n.u = 0.5f * (lo + hi);
    n.ball = along(p, basis, n.u);
    n.gap = distance(x, n.ball.xyz) - n.ball.w;
    return n;
}

static void count_ray(device atomic_uint *count, bool good) {
    atomic_fetch_add_explicit(count, 1, memory_order_relaxed);
    if (!good) atomic_fetch_add_explicit(count + 1, 1, memory_order_relaxed);
}

// Evenly spread numbers from 0 to 1, one column for each step.
static float4 spread(uint i) { return float4(i * uint4(3242174889u, 2447445414u, 2654435769u, 1779033704u)) * 0x1p-32f; }

// A ray from above that passes a point of the strand at up to one and a half times the radius.
static ray view(uint i, thread const float4 *p, uint basis) {
    float4 a = spread(i);
    float4 c = along(p, basis, a.x * float(segments(basis)));
    float y = spread(i * i).y;
    ray r;
    r.direction = normalize(float3(1.2f * (a.zw - 0.5f), -1.0f));
    r.origin = c.xyz + 3.0f * c.w * float3(a.y - 0.5f, y - 0.5f, 0.0f) - 2.0f * r.direction;
    r.min_distance = 0.001f;
    r.max_distance = 100.0f;
    return r;
}

// Walks along the ray by the distance to the strand, which finds the first hit without the acceleration
// structure. Rays that pass the surface closely or meet it at a flat angle are not judged.
static void judge(device atomic_uint *count, uint basis, thread const float4 *p, ray r, float hit, float u) {
    float t = 0.0f, last = INFINITY;
    Near n;
    for (uint i = 0; i < 128; ++i) {
        n = nearest(p, basis, r.origin + t * r.direction);
        if (abs(n.gap) < 2e-6f || t > 5.0f) break;
        if (n.gap > last && last < 0.2f * n.ball.w) return;
        last = n.gap;
        t += n.gap;
    }
    if (t > 5.0f) return count_ray(count, hit < 0.0f);
    float facing = -dot(normalize(r.origin + t * r.direction - n.ball.xyz), r.direction);
    if (facing < 0.2f || (basis == 2 && abs(fract(n.u) - 0.5f) > 0.45f)) return; // at a bend, the search may pick the wrong side
    // The surface point must have the radius of the curve at the reported segment and parameter.
    float4 ball = along(p, basis, u);
    bool on = abs(distance(r.origin + hit * r.direction, ball.xyz) - ball.w) <= 0.01f * ball.w;
    count_ray(count, hit > 0.0f && u >= 0.0f && u <= float(segments(basis)) && on && abs(hit - t) * facing <= 0.01f * n.ball.w);
}

// params: basis, slot, shape. A structure with motion goes from this shape to the next one.
kernel void curve_trace(device atomic_uint *count [[buffer(0)]], primitive_acceleration_structure strands [[buffer(1)]],
                        constant uint *params [[buffer(11)]], uint i [[thread_position_in_grid]]) {
    float4 p[kPoints];
    for (uint j = 0; j < kPoints; ++j) p[j] = control(params[2], i % kStrands, j);
    intersector<curve_data> it;
    it.assume_geometry_type(geometry_type::curve);
    ray r = view(i, p, params[0]);
    auto h = it.intersect(r, strands);
    judge(count + 2 * params[1], params[0], p, r, h.type == intersection_type::curve ? h.distance : -1.0f,
          h.curve_parameter + float(int(h.primitive_id - i % kStrands * segments(params[0]))));
}

kernel void curve_trace_motion(device atomic_uint *count [[buffer(0)]], acceleration_structure<primitive_motion> strands [[buffer(1)]],
                               constant uint *params [[buffer(11)]], uint i [[thread_position_in_grid]]) {
    float time = 1.2f * spread(i * i).x - 0.1f;
    float4 p[kPoints];
    for (uint j = 0; j < kPoints; ++j) p[j] = mix(control(params[2], i % kStrands, j), control(params[2] + 1, i % kStrands, j), saturate(time));
    intersector<curve_data, primitive_motion> it;
    it.assume_geometry_type(geometry_type::curve);
    ray r = view(i, p, params[0]);
    auto h = it.intersect(r, strands, time);
    judge(count + 2 * params[1], params[0], p, r, h.type == intersection_type::curve ? h.distance : -1.0f,
          h.curve_parameter + float(int(h.primitive_id - i % kStrands * segments(params[0]))));
}

// Rays almost along the axis of straight Bezier strands, which start at x = -1.05. params[2] is the kind of
// the end caps: open, flat or round. A ray that enters an open strand leaves it at the other end.
kernel void curve_caps(device atomic_uint *count [[buffer(0)]], primitive_acceleration_structure strands [[buffer(1)]],
                       constant uint *params [[buffer(11)]], uint i [[thread_position_in_grid]]) {
    float radius = 0.08f, off = radius * (0.1f + 0.7f * spread(i).z), a = 6.2831853f * spread(i).w;
    float3 end = float3(-1.05f, 4.0f * float(i % kStrands), 0.0f);
    ray r;
    r.direction = normalize(float3(1.0f, 0.002f, 0.003f));
    r.origin = end + float3(0.0f, off * cos(a), off * sin(a)) - 2.0f * r.direction;
    r.min_distance = 0.001f;
    r.max_distance = 100.0f;
    intersector<curve_data> it;
    it.assume_geometry_type(geometry_type::curve);
    auto h = it.intersect(r, strands);
    float3 o = r.origin - end;
    float b = dot(o, r.direction), want = params[2] == 1 ? 2.0f : -b - sqrt(b * b - dot(o, o) + radius * radius);
    count_ray(count + 2 * params[1], params[2] == 0 ? h.type == intersection_type::none
                                                    : h.type == intersection_type::curve && abs(h.distance - want) <= 0.02f * radius);
}
