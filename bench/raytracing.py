"""Time acceleration structure builds and traced rays. Python only builds, runs and reports."""

import platform
import sys
from pathlib import Path
from statistics import median
from subprocess import run
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
SCENES, ROUNDS, SAMPLES, BOUNCES, RAYS = ('mixed', 'small'), 5, 6, 4, 1280 * 720


def main():
    if sys.platform != 'darwin' or platform.machine() != 'arm64':
        raise SystemExit('raytracing needs Apple Silicon macOS')
    build = ROOT / '.fire-build'
    build.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix='raytracing-', dir=build) as tmp:
        exe = Path(tmp) / 'raytracing'
        run([ROOT / 'fire', 'build', Path(__file__).with_suffix('.fire'), '--release', '-o', exe], check=True)
        result = run([exe], cwd=ROOT, capture_output=True, text=True)
    if result.returncode:
        raise SystemExit(f'exit {result.returncode}: {result.stderr.strip() or "Metal 4 ray tracing unavailable"}')
    words = [int(line) for line in result.stdout.split()]
    size = 3 + ROUNDS * 6
    if len(words) != len(SCENES) * size:
        raise SystemExit(f'expected {len(SCENES) * size} numbers, got {len(words)}')
    for i, name in enumerate(SCENES):
        meshes, instances, triangles, *rest = words[i * size:(i + 1) * size]
        resident, loaded, primary, later, *sums = zip(*(rest[r * 6:r * 6 + 6] for r in range(ROUNDS)))
        sums = {x for column in sums for x in column}
        if len(sums) != 1:
            raise SystemExit(f'{name}: hits differ between builds: {sorted(sums)}')
        print(f'{name}: {meshes} meshes, {triangles} triangles, {instances} instances; hits {sums.pop():016x}')
        for label, times in (('build from resident buffers', resident), ('upload, build, free inputs', loaded)):
            print(f'  {label:28} median {median(times) / 1e6:8.3f} ms   min {min(times) / 1e6:8.3f} ms')
        for label, times, bounces in (('primary rays', primary, 1), ('bounce rays', later, BOUNCES)):
            rate = [RAYS * SAMPLES * bounces / ns * 1e3 if ns else 0 for ns in times]
            print(f'  {label:28} median {median(rate):8.1f} M/s  max {max(rate):8.1f} M/s')


if __name__ == '__main__':
    main()
