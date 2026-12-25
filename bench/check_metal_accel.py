#!/usr/bin/env python3
"""Verify recorded acceleration structure builds, updates and mipmaps, bounded waits and failure reports of the Metal runtime."""
import platform
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNTIME = ROOT / 'runtime'

# Both failures are simulated on the CPU. Nothing invalid reaches the GPU.
DRIVER = r"""
#include "sys_metal_internal.h"
#include <stdio.h>
#include <string.h>
#include <time.h>

static int expect(const char *what, uint64_t got, uint64_t want) {
    if (got != want) fprintf(stderr, "%s: got %llu, expected %llu\n", what, got, want);
    return got == want;
}

static int error_has(const char *text) {
    uint64_t h = fire_sys_metal_error_store(), n = fire_sys_store_len(h);
    const char *p = fire_sys_store_ptr(h, 0, n, 0);
    int found = n >= strlen(text) && memmem(p, n, text, strlen(text)) != NULL;
    if (!found) fprintf(stderr, "error is '%.*s', expected '%s'\n", (int)n, p, text);
    return found;
}

int main(void) {
    if (@available(macOS 26.0, *)) {
        uint64_t ctx = fire_sys_metal_open();
        if (!ctx) return 2;
        FireMetalCtx *c = fire_metal_get_ctx(ctx);
        uint64_t buf = fire_sys_metal_alloc_private(ctx, 4096);
        int ok = expect("fill", fire_sys_metal_zero(ctx, buf, 0, 4096), 1);
        ok &= expect("sync", fire_sys_metal_sync(ctx), 1);
        for (int i = 0; i < 3; ++i) ok &= fire_sys_metal_zero(ctx, buf, 0, 4096) && fire_sys_metal_sync(ctx);
        ok &= expect("command buffers without a report", dispatch_group_wait(c->reports, dispatch_time(DISPATCH_TIME_NOW, NSEC_PER_SEC)), 0);

        // Simulate feedback still pending at the end of a batch. The
        // deadline must expire even if no other thread can finish the report.
        dispatch_group_enter(c->reports);
        c->unchecked_ns = clock_gettime_nsec_np(CLOCK_UPTIME_RAW) - 32 * NSEC_PER_MSEC;
        ok &= expect("pending feedback", fire_sys_metal_sync(ctx), 1);
        @synchronized (c->faults) { [c->faults addObject:@"late report"]; }
        dispatch_group_leave(c->reports);
        ok &= expect("late feedback", fire_sys_metal_sync(ctx), 0) && error_has("late report");
        ok &= expect("late feedback cleared once", fire_sys_metal_sync(ctx), 1);

        // The driver reports that a command buffer failed.
        @synchronized (c->faults) { [c->faults addObject:@"simulated"]; }
        ok &= expect("sync after a failure", fire_sys_metal_sync(ctx), 0) && error_has("simulated");
        ok &= expect("fill after a failure", fire_sys_metal_zero(ctx, buf, 0, 4096), 1);
        ok &= expect("next sync", fire_sys_metal_sync(ctx), 1);

        // A command buffer that never finishes: its number is taken, but nothing was submitted.
        c->seq++;
        uint64_t start = clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
        ok &= expect("sync without a signal", fire_sys_metal_sync(ctx), 0) && error_has("stopped responding");
        ok &= expect("seconds until it gave up", (clock_gettime_nsec_np(CLOCK_UPTIME_RAW) - start) / 2000000000ull, 0);
        ok &= expect("fill on a lost context", fire_sys_metal_zero(ctx, buf, 0, 4096), 0);
        fire_sys_metal_close(ctx);
        return ok ? 0 : 1;
    }
    return 2;
}
"""


def main() -> int:
    if sys.platform != 'darwin' or platform.machine() != 'arm64':
        print('SKIP: check_metal_accel requires Apple Silicon macOS')
        return 0
    with tempfile.TemporaryDirectory(prefix='fire-metal-accel-') as tmp:
        driver, exe = Path(tmp) / 'driver.m', Path(tmp) / 'driver'
        driver.write_text(DRIVER)
        sources = [RUNTIME / name for name in ('sys_metal_core.m', 'sys_metal_queue.m', 'sys_metal_buf.m', 'sys_metal_src.m', 'sys_store.c', 'sys_io.c', 'os.c')]
        subprocess.run(['xcrun', 'clang', '-arch', 'arm64', '-O2', '-fobjc-arc', '-Wall', '-DFIRE_METAL_STALL_MS=300',
                        f'-I{RUNTIME}', str(driver), *map(str, sources), '-framework', 'Foundation', '-framework', 'Metal',
                        '-o', str(exe)], check=True)
        code = subprocess.run([str(exe)], timeout=60).returncode
        if code == 2:
            print('SKIP: no Metal 4 device')
            return 0
        if code:
            print('[FAIL] bounded waits and failure reports', file=sys.stderr)
            return 1
        print('[PASS] bounded waits and failure reports')
        for name in ('accel', 'mipmaps', 'refit', 'mixed', 'motion', 'curves'):
            test = Path(tmp) / name
            subprocess.run([str(ROOT / 'firec'), 'build', str(ROOT / f'tests/metal_{name}.fire'), '-o', str(test)], check=True, stdout=subprocess.DEVNULL)
            out = subprocess.run([str(test)], cwd=ROOT, capture_output=True, text=True, timeout=120)
            if out.stdout.strip() != f'{name}() = 42':
                print(f'[FAIL] tests/metal_{name}.fire: {out.stdout.strip()} {out.stderr.strip()}', file=sys.stderr)
                return 1
            print(f'[PASS] tests/metal_{name}.fire')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
