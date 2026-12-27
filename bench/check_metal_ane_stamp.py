#!/usr/bin/env python3
"""Check FANE artifact stamps on the CPU without loading a model or opening Metal."""
from pathlib import Path
import platform
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
HARNESS = r'''
int main(int argc, char **argv) {
    @autoreleasepool {
        for (int i = 1; i < argc; i++) {
            FireAneArtifactStamp stamp = {0};
            int ok = capture_artifact_stamp_dir([NSString stringWithUTF8String:argv[i]], &stamp);
            printf("%d %d\n", ok, stamp.valid);
        }
    }
}
'''


def main():
    if sys.platform != 'darwin' or platform.machine() != 'arm64':
        print('SKIP: requires Apple Silicon and the macOS SDK')
        return
    cases = [('missing', 'weight.bin', None, 0), ('empty', 'weight.bin', b'', 0),
             ('present', 'weight.bin', b'weights', 1), ('suffix', 'weight.bin.extra', b'weights', 1),
             ('inline', None, None, 1)]
    with tempfile.TemporaryDirectory(prefix='fire-ane-stamp-') as tmp:
        root = Path(tmp)
        program = root / 'stamp'
        # Strip unused runtime entry points so the harness needs no Fire or device stubs.
        source = (ROOT / 'runtime/sys_metal_ane.m').read_text() + HARNESS
        subprocess.run(['xcrun', 'clang', '-O2', '-fobjc-arc', '-Wl,-dead_strip', '-I', ROOT / 'runtime',
                        '-x', 'objective-c', '-', '-framework', 'Foundation', '-framework', 'CoreML',
                        '-o', program], input=source, text=True, check=True)
        for name, blob, data, _ in cases:
            model = root / name
            model.mkdir()
            (model / 'coremldata.bin').write_bytes(b'fixture')
            mil = f'BLOBFILE(path = string("@model_path/weights/{blob}"), offset = uint64(0))' if blob else 'int32(1)'
            (model / 'model.mil').write_text(mil)
            if data is not None:
                (model / 'weights').mkdir()
                (model / 'weights' / blob).write_bytes(data)
        lines = subprocess.check_output([program, *(root / case[0] for case in cases)], text=True).splitlines()
        if len(lines) != len(cases):
            raise SystemExit(f'Unexpected stamp output: {lines}')
        failures = [name for (name, _, _, ok), line in zip(cases, lines) if line != f'{ok} {ok}']
        if failures:
            raise SystemExit('Wrong ANE artifact stamp: ' + ', '.join(failures))
        print(f'PASS: {len(cases)} ANE artifact stamps')


if __name__ == '__main__':
    main()
