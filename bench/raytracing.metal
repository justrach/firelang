#include <metal_stdlib>
using namespace metal;
using namespace metal::raytracing;

// Procedural scene for bench/raytracing.fire. Every mesh owns one vertex and
// one index buffer. Shapes: 0 terrain, 1 bumpy sphere, 2 knotted tube, 3 box,
// 4 debris (overlapping triangles), 5 thin blades.

struct Mesh {
    device packed_float3 *verts;
    device uint *indices;
    uint kind, nu, nv, seed;
};

// Matches MTLAccelerationStructureInstanceDescriptor.
struct Instance {
    packed_float3 cols[4];
    uint options, mask, table_offset, mesh;
};

struct Hit { float t; uint instance, primitive, bounce; };
struct Path { packed_float3 origin; uint rng; packed_float3 dir; float unused; };

static uint scramble(uint x) {
    x = (x ^ (x >> 16)) * 0x7feb352du;
    x = (x ^ (x >> 15)) * 0x846ca68bu;
    return x ^ (x >> 16);
}
static float unit(thread uint &s) { s = scramble(s + 0x9e3779b9u); return float(s >> 8) * 0x1p-24f; }
static float3 sphere_dir(thread uint &s) {
    float z = 1.0f - 2.0f * unit(s), a = 2.0f * M_PI_F * unit(s);
    float r = sqrt(max(0.0f, 1.0f - z * z));
    return float3(r * cos(a), r * sin(a), z);
}

static float lattice(int3 p, uint seed) {
    return float(scramble(uint(p.x) * 73856093u ^ uint(p.y) * 19349663u ^ uint(p.z) * 83492791u ^ seed) >> 8) * 0x1p-23f - 1.0f;
}
static float noise(float3 p, uint seed) {
    float3 f = floor(p), w = p - f;
    int3 i = int3(f);
    w = w * w * (3.0f - 2.0f * w);
    float c[8];
    for (int k = 0; k < 8; ++k) c[k] = lattice(i + int3(k & 1, (k >> 1) & 1, k >> 2), seed);
    float4 x = mix(float4(c[0], c[2], c[4], c[6]), float4(c[1], c[3], c[5], c[7]), w.x);
    float2 y = mix(x.xz, x.yw, w.y);
    return mix(y.x, y.y, w.z);
}
static float fbm(float3 p, uint seed) {
    float sum = 0.0f, amp = 0.5f;
    for (int i = 0; i < 6; ++i, p *= 2.03f, amp *= 0.5f) sum += amp * noise(p, seed + uint(i));
    return sum;
}

static float3 grid_point(constant uint *p, float2 uv) {
    uint kind = p[0], seed = p[3];
    if (kind == 0) {
        float2 q = uv * 2.0f - 1.0f;
        return float3(q.x, 0.22f * fbm(float3(q * 5.0f, 0.5f), seed), q.y);
    }
    if (kind == 1) {
        float a = 2.0f * M_PI_F * uv.x, b = M_PI_F * uv.y;
        float3 n = float3(cos(a) * sin(b), cos(b), sin(a) * sin(b));
        return n * (0.75f + 0.35f * fbm(n * 3.0f, seed));
    }
    float a = 2.0f * M_PI_F * uv.x, b = 2.0f * M_PI_F * uv.y;
    // The winding must be coprime with 3 or the tube retraces itself.
    float k = seed % 3u == 0 ? 2.0f : float(3u + seed % 3u);
    float3 c = float3(cos(k * a) * (0.65f + 0.25f * cos(3.0f * a)), 0.3f * sin(3.0f * a), sin(k * a) * (0.65f + 0.25f * cos(3.0f * a)));
    float3 side = normalize(float3(c.x, 0.0f, c.z));
    return c + 0.07f * (cos(b) * side + sin(b) * float3(0, 1, 0));
}

static float3 loose_point(constant uint *p, uint vertex_id) {
    uint kind = p[0], tri = vertex_id / 3u, corner = vertex_id % 3u;
    if (kind == 3) {
        uint axis = tri / 4u, side = (tri >> 1) & 1u, half_ = tri & 1u;
        uint q = half_ == 0 ? corner : (corner == 0 ? 2u : corner == 1 ? 1u : 3u);
        float3 v; v[axis] = side ? 0.6f : -0.6f;
        v[(axis + 1) % 3] = (q & 1u) ? 0.6f : -0.6f;
        v[(axis + 2) % 3] = (q & 2u) ? 0.6f : -0.6f;
        return v;
    }
    uint s = scramble(p[3] * 7919u + tri);
    if (kind == 4) {
        float3 c = sphere_dir(s) * pow(unit(s), 0.4f);
        float size = 0.015f + 0.12f * pow(unit(s), 4.0f);
        for (uint i = 0; i < corner; ++i) (void)sphere_dir(s);
        return c + size * sphere_dir(s);
    }
    float a = 2.0f * M_PI_F * unit(s), r = sqrt(unit(s)), lean = 0.35f * (unit(s) - 0.5f);
    float h = 0.35f + 0.65f * unit(s), turn = 2.0f * M_PI_F * unit(s), width = 0.012f;
    float3 root = float3(r * cos(a), 0.0f, r * sin(a)), across = float3(cos(turn), 0.0f, sin(turn));
    return corner == 2 ? root + float3(lean, h, lean) : root + across * (corner == 0 ? -width : width);
}

// params: kind, nu, nv, seed
kernel void make_vertices(device packed_float3 *out [[buffer(0)]], constant uint *p [[buffer(11)]],
                          uint i [[thread_position_in_grid]]) {
    if (p[0] >= 3) { if (i < p[1] * p[2] * 6) out[i] = loose_point(p, i); return; }
    uint w = p[1] + 1u;
    if (i >= w * (p[2] + 1u)) return;
    out[i] = grid_point(p, float2(float(i % w) / float(p[1]), float(i / w) / float(p[2])));
}

kernel void make_indices(device uint *out [[buffer(0)]], constant uint *p [[buffer(11)]],
                         uint i [[thread_position_in_grid]]) {
    if (i >= p[1] * p[2] * 6) return;
    if (p[0] >= 3) { out[i] = i; return; }
    const uint order[6] = { 0, 1, 2, 2, 1, 3 };
    uint quad = i / 6u, c = order[i % 6u], w = p[1] + 1u;
    out[i] = (quad / p[1] + (c >> 1)) * w + quad % p[1] + (c & 1u);
}

// params: instance count, mesh count. Instance 0 is the ground.
kernel void make_instances(device Instance *out [[buffer(0)]], device const Mesh *meshes [[buffer(1)]],
                           constant uint *p [[buffer(11)]], uint i [[thread_position_in_grid]]) {
    if (i >= p[0]) return;
    float3x3 m = float3x3(1.0f);
    float3 at = float3(0.0f);
    float scale = 24.0f;
    uint mesh = 0;
    if (i > 0) {
        uint s = scramble(i * 2654435761u), side = uint(ceil(sqrt(float(p[0]))));
        mesh = 1u + (i - 1u) % (p[1] - 1u);
        float3 n = sphere_dir(s);
        float a = 2.0f * M_PI_F * unit(s), c = cos(a), d = 1.0f - c, e = sin(a);
        if (meshes[mesh].kind == 5) n = float3(0, 1, 0);
        m = float3x3(float3(c + n.x * n.x * d, n.y * n.x * d + n.z * e, n.z * n.x * d - n.y * e),
                     float3(n.x * n.y * d - n.z * e, c + n.y * n.y * d, n.z * n.y * d + n.x * e),
                     float3(n.x * n.z * d + n.y * e, n.y * n.z * d - n.x * e, c + n.z * n.z * d));
        scale = 0.6f + 1.4f * unit(s) * unit(s);
        float2 cell = (float2(i % side, i / side) + float2(unit(s), unit(s))) / float(side) * 2.0f - 1.0f;
        at = float3(cell.x * 22.0f, 0.4f + 4.0f * unit(s) * unit(s), cell.y * 22.0f);
    }
    for (int k = 0; k < 3; ++k) out[i].cols[k] = packed_float3(m[k] * scale);
    out[i].cols[3] = packed_float3(at);
    out[i].options = 4u; out[i].mask = 0xffu; out[i].table_offset = 0; out[i].mesh = mesh;
}

static Hit trace(ray r, instance_acceleration_structure scene, uint bounce) {
    intersector<triangle_data, instancing> it;
    it.assume_geometry_type(geometry_type::triangle);
    it.force_opacity(forced_opacity::opaque);
    auto h = it.intersect(r, scene, 0xff);
    if (h.type == intersection_type::none) return Hit{ -1.0f, ~0u, ~0u, bounce };
    return Hit{ h.distance, h.instance_id, h.primitive_id, bounce };
}

// params: width, height, sample
kernel void primary(device Hit *hits [[buffer(0)]], device Path *paths [[buffer(1)]],
                    instance_acceleration_structure scene [[buffer(9)]], constant uint *p [[buffer(11)]],
                    uint2 g [[thread_position_in_grid]]) {
    if (g.x >= p[0] || g.y >= p[1]) return;
    uint i = g.y * p[0] + g.x, s = scramble(i * 1664525u + p[2] * 1013904223u);
    float2 q = (float2(g) + float2(unit(s), unit(s))) / float2(p[0], p[1]) * 2.0f - 1.0f;
    float3 f = normalize(float3(0.15f, -0.45f, 1.0f)), rt = normalize(cross(float3(0, 1, 0), f)), up = cross(f, rt);
    ray r;
    r.origin = float3(-3.0f, 11.0f, -25.0f);
    r.direction = normalize(f + rt * q.x * 0.75f * float(p[0]) / float(p[1]) - up * q.y * 0.75f);
    r.min_distance = 0.0f; r.max_distance = 1000.0f;
    hits[i] = trace(r, scene, 0);
    paths[i] = Path{ packed_float3(r.origin), s, packed_float3(r.direction), 0.0f };
}

// Continue every path in a random direction on the visible side of the surface.
// A path that left the scene restarts at a random point, so the count is fixed.
kernel void bounce(device Hit *hits [[buffer(0)]], device Path *paths [[buffer(1)]],
                   device const Mesh *meshes [[buffer(2)]], device const Instance *instances [[buffer(3)]],
                   instance_acceleration_structure scene [[buffer(9)]], constant uint *p [[buffer(11)]],
                   uint2 g [[thread_position_in_grid]]) {
    if (g.x >= p[0] || g.y >= p[1]) return;
    uint i = g.y * p[0] + g.x;
    Hit h = hits[i];
    Path path = paths[i];
    uint s = path.rng;
    float3 d = sphere_dir(s), o;
    if (h.instance == ~0u) {
        o = float3(unit(s) * 40.0f - 20.0f, 0.5f + 6.0f * unit(s), unit(s) * 40.0f - 20.0f);
    } else {
        device const Instance &inst = instances[h.instance];
        device const Mesh &mesh = meshes[inst.mesh];
        device const uint *tri = mesh.indices + h.primitive * 3u;
        float3 a = mesh.verts[tri[0]], b = mesh.verts[tri[1]], c = mesh.verts[tri[2]];
        float3x3 m = float3x3(float3(inst.cols[0]), float3(inst.cols[1]), float3(inst.cols[2]));
        float3 n = normalize(m * cross(b - a, c - a)), dir = float3(path.dir);
        if (dot(n, dir) > 0.0f) n = -n;
        if (dot(n, d) < 0.0f) d = -d;
        o = float3(path.origin) + dir * h.t + n * 2e-4f;
    }
    ray r;
    r.origin = o; r.direction = d; r.min_distance = 1e-4f; r.max_distance = 1000.0f;
    hits[i] = trace(r, scene, h.bounce + 1u);
    paths[i] = Path{ packed_float3(o), s, packed_float3(d), 0.0f };
}
