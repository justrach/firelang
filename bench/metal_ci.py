#!/usr/bin/env python3
"""Require the Metal SDK and run the device tests supported by this Apple Silicon host."""
import argparse
import os
import platform
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]

# Check the OS directly. A failing Metal.open in Fire must never masquerade as missing hardware.
PROBE = r'''
#import <Metal/Metal.h>
#include <stdio.h>
int main(void) {
    @autoreleasepool {
        id<MTLDevice> device = MTLCreateSystemDefaultDevice();
        if (!device || ![device newMTL4CommandQueue]) { puts("unavailable"); return 0; }
        puts([device supportsRaytracing] ? "raytracing" : "compute");
#if defined(__MAC_27_0)
        if (@available(macOS 27.0, *)) {
            if ([device supportsFamily:MTLGPUFamilyApple10]) puts("fp4");
        }
#endif
    }
}
'''


def run(*argv, **kwargs):
    return subprocess.run(argv, cwd=ROOT, check=True, text=True, **kwargs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--require-apple10', action='store_true',
                        help='fail unless the Apple10 FP4 test executes on MSL 4.1')
    parser.add_argument('--require-ane', action='store_true',
                        help='require the Core ML plan and GPU/ANE job rollover tests on a physical Mac')
    args = parser.parse_args()
    if sys.platform != 'darwin' or platform.machine() != 'arm64':
        raise SystemExit('Metal CI requires Apple Silicon')
    sdk = run('xcrun', '--sdk', 'macosx', '--show-sdk-version', stdout=subprocess.PIPE).stdout.strip()
    if int(sdk.split('.')[0]) < 26 or int(platform.mac_ver()[0].split('.')[0]) < 26:
        raise SystemExit(f'Metal CI requires macOS 26 and SDK 26 or newer (SDK {sdk})')
    print(f'macOS {platform.mac_ver()[0]}, SDK {sdk}', flush=True)
    # This builds all Metal services with and without the cache, even on a VM without a GPU.
    run(sys.executable, '-B', 'bench/check_build_cache.py')
    run(sys.executable, '-B', 'bench/check_metal_includes.py')
    run(sys.executable, '-B', 'bench/check_metal_ane_stamp.py')
    with tempfile.TemporaryDirectory(prefix='fire-metal-ci-') as tmp:
        device, program = Path(tmp) / 'device', Path(tmp) / 'fp4'
        run('xcrun', 'clang', '-x', 'objective-c', '-fobjc-arc', '-mmacosx-version-min=26.0',
            '-framework', 'Metal', '-framework', 'Foundation', '-', '-o', device, input=PROBE)
        features = run(device, stdout=subprocess.PIPE).stdout.splitlines()
        run('./firec', 'build', 'tests/metal_msl41_fp4.fire', '-o', program)
        search, ane = Path(tmp) / 'count', Path(tmp) / 'ane'
        run('./firec', 'build', '--release', 'examples/metal-search/count.fire', '-o', search)
        run('./firec', 'build', '--release', 'tests/metal_ane.fire', '-o', ane)
        if features == ['unavailable']:
            if args.require_ane:
                raise SystemExit('ANE test requires a Metal 4 queue')
            if args.require_apple10:
                raise SystemExit('Apple10 required but no Metal 4 device found')
            print('SKIP: no Metal 4 queue. Device tests and FP4 execution require GPU access.')
            return
        run(sys.executable, '-B', 'bench/check_metal4_primitives.py')
        run(sys.executable, '-B', 'examples/metal-search/check.py', search)
        if args.require_ane:
            result = run(ane, Path(tmp) / 'cache', stdout=subprocess.PIPE, timeout=180)
            if result.stdout.strip() != 'testAne() = 42':
                raise SystemExit(f'ANE execution failed: {result.stdout!r}')
            print('PASS: ANE plan, job rollover and GPU waits')
        if 'raytracing' in features:
            for name in ('accel', 'residency'):
                run(sys.executable, '-B', f'bench/check_metal_{name}.py')
        else:
            print('SKIP: acceleration and residency tests need ray tracing')
        native = 'fp4' in features
        if args.require_apple10 and not native:
            raise SystemExit('Apple10 and macOS 27 with SDK 27 required for MSL 4.1')
        env = dict(os.environ, FIRE_METAL_MSL40='0')
        expected = 'probe() = 42' if native else 'probe() = 142'
        result = run(program, env=env, stdout=subprocess.PIPE, timeout=120)
        if result.stdout.strip() != expected:
            raise SystemExit(f'FP4 expected {expected}, got {result.stdout!r}')
        print('PASS: Apple10 FP4 executed' if native else 'PASS: MSL 4.0 fallback only')
        if native:
            env['FIRE_METAL_MSL40'] = '1'
            result = run(program, env=env, stdout=subprocess.PIPE, timeout=120)
            if result.stdout.strip() != 'probe() = 142':
                raise SystemExit(f'Forced MSL 4.0 fallback failed: {result.stdout!r}')


if __name__ == '__main__':
    main()
