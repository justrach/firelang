#include <math.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

#define WIDTH 1024
#define HEIGHT 1024
#define AA 4
#define THREADS 16

typedef struct {
    double x, y, z;
} Vec3;

typedef struct {
    Vec3 center;
    double radius;
    Vec3 color;
    double refl;
} Sphere;

static inline Vec3 vadd(Vec3 a, Vec3 b) { return (Vec3){a.x + b.x, a.y + b.y, a.z + b.z}; }
static inline Vec3 vsub(Vec3 a, Vec3 b) { return (Vec3){a.x - b.x, a.y - b.y, a.z - b.z}; }
static inline Vec3 vmul(Vec3 a, double s) { return (Vec3){a.x * s, a.y * s, a.z * s}; }
static inline double vdot(Vec3 a, Vec3 b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
static inline Vec3 vnorm(Vec3 a) { return vmul(a, 1.0 / sqrt(vdot(a, a))); }

static const Sphere SPHERES[6] = {
    { {  0.0,  0.0, -4.5 }, 1.0,  { 0.90, 0.25, 0.20 }, 0.35 },
    { { -2.1, -0.2, -5.2 }, 0.8,  { 0.20, 0.85, 0.30 }, 0.25 },
    { {  2.0,  0.1, -5.0 }, 0.9,  { 0.20, 0.45, 0.95 }, 0.45 },
    { { -0.8,  1.2, -6.2 }, 0.7,  { 0.95, 0.85, 0.20 }, 0.30 },
    { {  1.1, -0.4, -3.2 }, 0.45, { 0.85, 0.30, 0.90 }, 0.50 },
    { { -1.2, -0.55, -3.4 }, 0.35, { 0.25, 0.90, 0.90 }, 0.40 },
};

static int intersect_scene(Vec3 ro, Vec3 rd, double *out_t, Vec3 *out_n, Vec3 *out_col, double *out_refl) {
    double best_t = 1e30;
    int hit = 0;

    for (int i = 0; i < 6; i++) {
        Vec3 oc = vsub(ro, SPHERES[i].center);
        double b = vdot(oc, rd);
        double c = vdot(oc, oc) - SPHERES[i].radius * SPHERES[i].radius;
        double disc = b * b - c;
        if (disc > 0.0) {
            double s = sqrt(disc);
            double t = -b - s;
            if (t < 1e-4) t = -b + s;
            if (t > 1e-4 && t < best_t) {
                best_t = t;
                Vec3 p = vadd(ro, vmul(rd, t));
                *out_n = vmul(vsub(p, SPHERES[i].center), 1.0 / SPHERES[i].radius);
                *out_col = SPHERES[i].color;
                *out_refl = SPHERES[i].refl;
                hit = 1;
            }
        }
    }

    if (rd.y < -1e-6 || rd.y > 1e-6) {
        double t = (-1.0 - ro.y) / rd.y;
        if (t > 1e-4 && t < best_t) {
            best_t = t;
            Vec3 p = vadd(ro, vmul(rd, t));
            int cx = (int)floor(p.x * 1.5);
            int cz = (int)floor(p.z * 1.5);
            int chk = (cx + cz) & 1;
            *out_n = (Vec3){0.0, 1.0, 0.0};
            *out_col = chk ? (Vec3){0.85, 0.85, 0.85} : (Vec3){0.20, 0.22, 0.26};
            *out_refl = 0.20;
            hit = 1;
        }
    }

    *out_t = best_t;
    return hit;
}

static int in_shadow(Vec3 p, Vec3 ldir, double max_d) {
    for (int i = 0; i < 6; i++) {
        Vec3 oc = vsub(p, SPHERES[i].center);
        double b = vdot(oc, ldir);
        double c = vdot(oc, oc) - SPHERES[i].radius * SPHERES[i].radius;
        double disc = b * b - c;
        if (disc > 0.0) {
            double s = sqrt(disc);
            double t = -b - s;
            if (t > 1e-4 && t < max_d) return 1;
        }
    }
    return 0;
}

static Vec3 trace_ray(Vec3 ro, Vec3 rd) {
    const Vec3 light_pos = {4.0, 6.0, -1.0};
    Vec3 accum = {0.0, 0.0, 0.0};
    double weight = 1.0;

    for (int bounce = 0; bounce < 4; bounce++) {
        double t, refl;
        Vec3 n, col;
        if (!intersect_scene(ro, rd, &t, &n, &col, &refl)) {
            double sky = 0.5 * (rd.y + 1.0);
            Vec3 bg = {0.15 + 0.35 * sky, 0.25 + 0.45 * sky, 0.45 + 0.50 * sky};
            accum = vadd(accum, vmul(bg, weight));
            break;
        }

        Vec3 p = vadd(ro, vmul(rd, t));
        Vec3 to_l = vsub(light_pos, p);
        double ldist = sqrt(vdot(to_l, to_l));
        Vec3 ldir = vmul(to_l, 1.0 / ldist);

        double diff = 0.0;
        double spec = 0.0;
        if (!in_shadow(vadd(p, vmul(n, 1e-4)), ldir, ldist)) {
            double ndl = vdot(n, ldir);
            if (ndl > 0.0) {
                diff = ndl;
                Vec3 hvec = vnorm(vsub(ldir, rd));
                double ndh = vdot(n, hvec);
                if (ndh > 0.0) {
                    double p2 = ndh * ndh;
                    double p4 = p2 * p2;
                    double p8 = p4 * p4;
                    double p16 = p8 * p8;
                    spec = p16 * p16 * 0.6;
                }
            }
        }

        double shade = 0.14 + 0.86 * diff;
        Vec3 local_c = {
            col.x * shade + spec,
            col.y * shade + spec,
            col.z * shade + spec
        };
        accum = vadd(accum, vmul(local_c, weight * (1.0 - refl)));
        weight *= refl;
        if (weight < 0.01) break;

        double rdn = vdot(rd, n);
        rd = vnorm(vsub(rd, vmul(n, 2.0 * rdn)));
        ro = vadd(p, vmul(n, 1e-4));
    }
    return accum;
}

typedef struct {
    int tid;
    double *row_r;
    double *row_g;
    double *row_b;
} WorkerArgs;

static void *worker(void *arg) {
    WorkerArgs *w = (WorkerArgs *)arg;
    Vec3 cam = {0.0, 0.35, 1.2};
    const double inv_aa = 1.0 / (double)(AA * AA);

    for (int y = w->tid; y < HEIGHT; y += THREADS) {
        double rr = 0.0;
        double rg = 0.0;
        double rb = 0.0;
        for (int x = 0; x < WIDTH; x++) {
            double pr = 0.0;
            double pg = 0.0;
            double pb = 0.0;
            for (int sy = 0; sy < AA; sy++) {
                double v = 1.0 - 2.0 * ((double)y + ((double)sy + 0.5) / (double)AA) / (double)HEIGHT;
                for (int sx = 0; sx < AA; sx++) {
                    double u = 2.0 * ((double)x + ((double)sx + 0.5) / (double)AA) / (double)WIDTH - 1.0;
                    Vec3 rd = vnorm((Vec3){u, v, -1.6});
                    Vec3 c = trace_ray(cam, rd);
                    pr += c.x > 1.0 ? 1.0 : (c.x < 0.0 ? 0.0 : c.x);
                    pg += c.y > 1.0 ? 1.0 : (c.y < 0.0 ? 0.0 : c.y);
                    pb += c.z > 1.0 ? 1.0 : (c.z < 0.0 ? 0.0 : c.z);
                }
            }
            rr += pr * inv_aa;
            rg += pg * inv_aa;
            rb += pb * inv_aa;
        }
        w->row_r[y] = rr;
        w->row_g[y] = rg;
        w->row_b[y] = rb;
    }
    return NULL;
}

int main(void) {
    double *rr = (double *)malloc((size_t)HEIGHT * sizeof(double));
    double *rg = (double *)malloc((size_t)HEIGHT * sizeof(double));
    double *rb = (double *)malloc((size_t)HEIGHT * sizeof(double));
    if (!rr || !rg || !rb) abort();

    pthread_t th[THREADS];
    WorkerArgs args[THREADS];
    for (int t = 0; t < THREADS; t++) {
        args[t].tid = t;
        args[t].row_r = rr;
        args[t].row_g = rg;
        args[t].row_b = rb;
        if (pthread_create(&th[t], NULL, worker, &args[t]) != 0) abort();
    }
    for (int t = 0; t < THREADS; t++) {
        pthread_join(th[t], NULL);
    }

    double sum_r = 0.0;
    double sum_g = 0.0;
    double sum_b = 0.0;
    for (int y = 0; y < HEIGHT; y++) {
        sum_r += rr[y];
        sum_g += rg[y];
        sum_b += rb[y];
    }

    free(rr);
    free(rg);
    free(rb);

    long long qr = (long long)(sum_r * 100.0 + 0.5);
    long long qg = (long long)(sum_g * 100.0 + 0.5);
    long long qb = (long long)(sum_b * 100.0 + 0.5);
    printf("RESULT=%lld:%lld:%lld\n", qr, qg, qb);
    return 0;
}
