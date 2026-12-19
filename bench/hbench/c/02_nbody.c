#include <math.h>
#include <stdint.h>
#include <stdio.h>

typedef struct {
    double x, y, z;
} Vec3;

typedef struct {
    Vec3 pos;
    Vec3 vel;
    double mass;
} Body;

static void advance(Body *bodies, size_t n, double dt) {
    for (size_t i = 0; i < n; i++) {
        Body bi = bodies[i];
        for (size_t j = i + 1; j < n; j++) {
            Body bj = bodies[j];
            double dx = bi.pos.x - bj.pos.x;
            double dy = bi.pos.y - bj.pos.y;
            double dz = bi.pos.z - bj.pos.z;
            double dist2 = dx * dx + dy * dy + dz * dz;
            double dist = sqrt(dist2);
            double mag = dt / (dist2 * dist);
            double mj = bj.mass * mag;
            double mi = bi.mass * mag;
            bi.vel.x -= dx * mj;
            bi.vel.y -= dy * mj;
            bi.vel.z -= dz * mj;
            bj.vel.x += dx * mi;
            bj.vel.y += dy * mi;
            bj.vel.z += dz * mi;
            bodies[j] = bj;
        }
        bodies[i] = bi;
    }
    for (size_t i = 0; i < n; i++) {
        bodies[i].pos.x += bodies[i].vel.x * dt;
        bodies[i].pos.y += bodies[i].vel.y * dt;
        bodies[i].pos.z += bodies[i].vel.z * dt;
    }
}

static double energy(const Body *bodies, size_t n) {
    double e = 0.0;
    for (size_t i = 0; i < n; i++) {
        Body bi = bodies[i];
        e += 0.5 * bi.mass * (bi.vel.x * bi.vel.x + bi.vel.y * bi.vel.y + bi.vel.z * bi.vel.z);
        for (size_t j = i + 1; j < n; j++) {
            Body bj = bodies[j];
            double dx = bi.pos.x - bj.pos.x;
            double dy = bi.pos.y - bj.pos.y;
            double dz = bi.pos.z - bj.pos.z;
            e -= (bi.mass * bj.mass) / sqrt(dx * dx + dy * dy + dz * dz);
        }
    }
    return e;
}

int main(void) {
    const double pi = 3.141592653589793;
    const double solar = 4.0 * pi * pi;
    const double days = 365.24;

    Body bs[5] = {
        {{0.0, 0.0, 0.0}, {0.0, 0.0, 0.0}, solar},
        {{4.8414314424647209, -1.16032004402742839, -0.103622044471123109},
         {0.00166007664274403694 * days, 0.00769901118419740425 * days, -0.0000690460016972063023 * days},
         0.000954791938424326609 * solar},
        {{8.34336671824457987, 4.12479856412430479, -0.403523417114321381},
         {-0.00276742510726862411 * days, 0.00499852801234917238 * days, 0.0000230417297573763929 * days},
         0.000285885980666130812 * solar},
        {{12.894369562139131, -15.1111514016986312, -0.223307578892655734},
         {0.00296460137564761618 * days, 0.0023784717395948095 * days, -0.0000296589568540237556 * days},
         0.0000436624404335156298 * solar},
        {{15.3796971148509165, -25.9193146099879641, 0.179258772950371181},
         {0.00268067772490389322 * days, 0.00162824170038242295 * days, -0.000095159225451971587 * days},
         0.0000515138902046611451 * solar},
    };

    double px = 0.0, py = 0.0, pz = 0.0;
    for (int i = 0; i < 5; i++) {
        px += bs[i].vel.x * bs[i].mass;
        py += bs[i].vel.y * bs[i].mass;
        pz += bs[i].vel.z * bs[i].mass;
    }
    bs[0].vel.x = -px / solar;
    bs[0].vel.y = -py / solar;
    bs[0].vel.z = -pz / solar;

    for (long long step = 0; step < 20000000LL; step++) {
        advance(bs, 5, 0.01);
    }

    double e = energy(bs, 5);
    long long scaled = (long long)(e * 1000000000.0 + (e < 0.0 ? -0.5 : 0.5));
    printf("RESULT=%lld\n", scaled);
    return 0;
}
