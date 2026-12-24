"""Compare new, rebuilt and refitted acceleration structures for a moving scene.

The scene is one deforming mesh with many moving instances. Python only builds the Fire program,
runs it and prints medians. The mesh twists away from its first shape, so the last frames show how
much slower rays become when a structure is only refitted."""

import platform
import sys
from pathlib import Path
from statistics import median
from struct import unpack
from subprocess import run
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
SHADER = Path(__file__).with_suffix('.metal')
MODES = ('new structures', 'rebuild in place', 'refit in place')
FRAMES, ROUNDS, EDGE = 64, 5, 8


def frames(exe, mode):
    out = run([exe, SHADER, str(mode)], check=True, capture_output=True).stdout
    if len(out) != FRAMES * 32:
        raise SystemExit(f'expected {FRAMES * 32} bytes from mode {mode}, got {len(out)}')
    words = unpack(f'<{FRAMES * 4}Q', out)
    return [words[i:i + 4] for i in range(4, len(words), 4)]  # The first frame only warms up.


def main():
    if sys.platform != 'darwin' or platform.machine() != 'arm64':
        raise SystemExit('this benchmark needs Apple Silicon and macOS 26 or later')
    build = ROOT / '.fire-build'
    build.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix='moving-', dir=build) as tmp:
        exe = Path(tmp) / 'moving'
        run([ROOT / 'firec', 'build', Path(__file__).with_suffix('.fire'), '--release', '-o', exe], check=True, capture_output=True)
        rounds = [[frames(exe, mode) for mode in range(3)] for _ in range(ROUNDS)]
    sums = {tuple(frame[3] for frame in result) for each in rounds for result in each}
    if len(sums) != 1 or 0 in next(iter(sums)):
        raise SystemExit('the modes disagree about what the rays hit')
    print(f'{FRAMES - 1} frames, {ROUNDS} rounds, medians in ms. Every mode found the same hits.')
    print(f'{"":18}{"frame":>8}{"update":>8}{f"trace, first {EDGE}":>16}{f"trace, last {EDGE}":>16}')
    for mode, name in enumerate(MODES):
        def ms(word, part=slice(None)):
            return median(frame[word] for each in rounds for frame in each[mode][part]) / 1e6
        print(f'{name:18}{ms(0):8.2f}{ms(1):8.2f}{ms(2, slice(EDGE)):16.2f}{ms(2, slice(-EDGE, None)):16.2f}')
    print('Frames are wall time. Updates and traces are GPU time.')


if __name__ == '__main__':
    main()
