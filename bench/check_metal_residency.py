#!/usr/bin/env python3
"""Check what keeps a resource usable that a shader reaches through an id.

Such a shader binds nothing, so only the residency set makes the access valid. With unified memory the read
can work without it, so no shader test can tell. A small program looks at the set and at the ids themselves
and dispatches no shader. After that the tests of ids and of texture formats run.
"""
import platform
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

HARNESS = r'''
#include "sys_metal_internal.h"
#include <stdio.h>
#include <stdlib.h>

#define CHECK(x) do { if (!(x)) { fprintf(stderr, "line %d: %s\n", __LINE__, #x); exit(1); } } while (0)
enum { N = 4096 };

// The size of the set once nothing is recorded or running. Metal reports the
// size at the last commit. Every resource here is larger than a page, so it
// shows up there.
static uint64_t settled(FireMetalCtx *c) {
    CHECK(fire_metal_settle(c) && fire_metal_commit(c) && !c->residency_dirty);
    return c->residency.allocatedSize;
}

// The set holds the resource by the time the next work is submitted.
static void joined(FireMetalCtx *c, id<MTLAllocation> a, uint64_t before) {
    CHECK(fire_metal_commit(c) && !c->residency_dirty);
    CHECK([c->residency containsAllocation:a] && c->residency.allocatedSize >= before + a.allocatedSize);
}

static void left(FireMetalCtx *c, id<MTLAllocation> a, uint64_t before) {
    uint64_t now = settled(c);
    CHECK(![c->residency containsAllocation:a] && now + a.allocatedSize <= before);
}

int main(void) {
    @autoreleasepool {
        uint64_t ctx = fire_sys_metal_open();
        FireMetalCtx *c = fire_metal_get_ctx(ctx);
        CHECK(c);
        uint64_t vb = fire_sys_metal_alloc(ctx, N * 36), ib = fire_sys_metal_alloc(ctx, N * 12);
        uint64_t inst = fire_sys_metal_alloc(ctx, N * sizeof(MTLAccelerationStructureInstanceDescriptor));
        uint64_t hidden = fire_sys_metal_alloc_private(ctx, N);
        CHECK(vb && ib && inst && hidden);
        float *corner = c->bufs[vb].contents;
        uint32_t *order = c->bufs[ib].contents;
        MTLAccelerationStructureInstanceDescriptor *copy = c->bufs[inst].contents;
        for (uint32_t i = 0; i < N * 3; ++i) {
            order[i] = i;
            corner[i * 3] = i % 97; corner[i * 3 + 1] = i % 89; corner[i * 3 + 2] = i % 83;
        }
        for (uint32_t i = 0; i < N; ++i) {
            for (int k = 0; k < 3; ++k) copy[i].transformationMatrix.columns[k].elements[k] = 1;
            copy[i].mask = 0xFF;
        }

        uint64_t size = settled(c);
        uint64_t first = fire_sys_metal_tex_alloc_rgba8(ctx, 256, 256);
        CHECK(first && fire_sys_metal_tex_id(ctx, first) == c->texs[first].gpuResourceID._impl);
        joined(c, c->texs[first], size);
        // One more while a command buffer is open and nothing is submitted yet.
        size = settled(c);
        CHECK(fire_metal_ensure_encoder(c));
        uint64_t second = fire_sys_metal_tex_alloc_rgba8(ctx, 256, 256);
        CHECK(second);
        joined(c, c->texs[second], size);

        // Compact every new structure, as in a context that holds large ones.
        // The id has to be that of the copy, and later ones must not change it.
        c->kept_bytes = FIRE_METAL_KEEP_BYTES;
        size = settled(c);
        uint64_t mesh = fire_sys_metal_accel_build_triangles(ctx, vb, 12, ib, N);
        CHECK(mesh);
        id<MTLAllocation> built = c->accels[mesh];
        uint64_t mesh_id = fire_sys_metal_accel_id(ctx, mesh);
        CHECK(mesh_id && c->accels[mesh] != built && c->accels[mesh].gpuResourceID._impl == mesh_id);
        joined(c, c->accels[mesh], size);
        left(c, built, c->residency.allocatedSize);
        uint64_t other = fire_sys_metal_accel_build_triangles(ctx, vb, 12, ib, N);
        CHECK(other && fire_sys_metal_accel_id(ctx, other) == c->accels[other].gpuResourceID._impl);
        CHECK(fire_sys_metal_accel_id(ctx, mesh) == mesh_id && c->accels[mesh].gpuResourceID._impl == mesh_id);

        uint64_t list = fire_sys_store_alloc(8);
        fire_sys_store_set_word(list, 0, mesh);
        size = settled(c);
        uint64_t scene = fire_sys_metal_accel_build_instances(ctx, inst, N, list, 1);
        CHECK(scene && fire_sys_metal_accel_id(ctx, scene) == c->accels[scene].gpuResourceID._impl);
        joined(c, c->accels[scene], size);

        size = settled(c);
        id<MTLAllocation> gone = c->texs[first];
        CHECK(fire_sys_metal_tex_free(ctx, first) && !fire_sys_metal_tex_id(ctx, first));
        left(c, gone, size);
        size = settled(c);
        gone = c->accels[scene];
        CHECK(fire_sys_metal_accel_free(ctx, scene) && !fire_sys_metal_accel_id(ctx, scene));
        left(c, gone, size);

        // A build that is only recorded reads the mesh. Both stay until it has finished.
        scene = fire_sys_metal_accel_build_instances(ctx, inst, N, list, 1);
        CHECK(scene && c->encoder);
        id<MTLAllocation> read = c->accels[mesh], written = c->accels[scene];
        CHECK(fire_sys_metal_accel_free(ctx, scene) && fire_sys_metal_accel_free(ctx, mesh) && c->encoder);
        CHECK([c->residency containsAllocation:read] && [c->residency containsAllocation:written]);
        CHECK(fire_metal_commit(c));
        size = c->residency.allocatedSize;
        left(c, read, size);
        left(c, written, size);

        // A command of the program may have read any resource by its id, so a free waits for it.
        CHECK(fire_sys_metal_zero(ctx, hidden, 0, N) && c->program_seq > c->seq);
        CHECK(fire_sys_metal_tex_free(ctx, second) && c->event.signaledValue >= c->program_seq);
        CHECK(fire_sys_metal_zero(ctx, hidden, 0, N) && c->program_seq > c->seq);
        CHECK(fire_sys_metal_accel_free(ctx, other) && c->event.signaledValue >= c->program_seq);
        fire_sys_metal_close(ctx);
    }
    return 0;
}
'''


def main() -> int:
    if sys.platform != 'darwin' or platform.machine() != 'arm64':
        print('SKIP: check_metal_residency requires Apple Silicon macOS')
        return 0
    with tempfile.TemporaryDirectory(prefix='fire-residency-') as td:
        source, program = Path(td) / 'residency.m', Path(td) / 'residency'
        source.write_text(HARNESS)
        runtime = sorted((ROOT / 'runtime').glob('sys_metal_*.[cm]'))
        runtime += [ROOT / 'runtime' / name for name in ('sys_store.c', 'sys_io.c', 'os.c')]
        subprocess.run(
            ['xcrun', 'clang', '-O1', '-fobjc-arc', '-Wall', f'-I{ROOT / "runtime"}', str(source), *map(str, runtime),
             '-framework', 'Foundation', '-framework', 'Metal', '-framework', 'CoreML', '-framework', 'CoreVideo', '-framework', 'IOSurface',
             '-o', str(program)],
            check=True,
        )
        if subprocess.run([str(program)], timeout=60).returncode != 0:
            print('[FAIL] residency and ids', file=sys.stderr)
            return 1
        print('[PASS] residency and ids')
        for name in ('bindless', 'textures'):
            test = Path(td) / name
            subprocess.run([str(ROOT / 'firec'), 'build', str(ROOT / f'tests/metal_{name}.fire'), '-o', str(test)], check=True, stdout=subprocess.DEVNULL)
            out = subprocess.run([str(test)], cwd=ROOT, capture_output=True, text=True, timeout=60)
            if out.stdout.strip() != f'{name}() = 42':
                print(f'[FAIL] tests/metal_{name}.fire: {out.stdout.strip()} {out.stderr.strip()}', file=sys.stderr)
                return 1
            print(f'[PASS] tests/metal_{name}.fire')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
