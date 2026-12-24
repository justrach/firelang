"""Compare local ARM64 Fire compiler variants. Never install a timing winner."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import platform
from statistics import median
import subprocess as sp
import tempfile

import levenshtein as lev
from check_edit_batches import check

ROOT = lev.ROOT
ARM = ROOT / 'bootstrap/gridarm.fire'
COMPILER = lev.BUILD/'firec'
GATE = 'if gridPairable(body) then gridPacked() else'
START = 'partial def gridPacked() : u64 :='
END = 'def gridSweep('


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def schedule(width):
    # A block always consumes the same number of elements in all six slices.
    # Use 16-lane pairs for the main loop, halving down to a single 8-lane
    # block before handing off the last zero to seven lanes to scalar Fire.
    lines = [START]
    w = width
    while w >= 8:
        def emit(line):
            lines.append('  ' + line + ';')
        emit(f'let compare{w} := emit({0xf10000df + 1024*w})')
        emit(f'let short{w} := emit(0)')
        if w == width:
            emit('let loop := pc()')
        for i in range(max(1, w//16)):
            emit(f'let part{w}i{i} := gridPackedBlock({"true" if w >= 16 else "false"})')
        emit(f'let dec{w} := emit({0xd10000c6 + 1024*w})')
        if w == width:
            emit(f'let more := emit({0xf10000df + 1024*w})')
            emit('let again := emit(1409286146 + (loop - pc()) % 524288 * 32)')
        if w > 8:
            emit(f'let exit{w} := neonExit(short{w})')
        w //= 2
    return '\n'.join(lines) + '\n  neonExit(short8)\n\n'


def source(width):
    src = ARM.read_text()
    if any(src.count(tag) != 1 for tag in (START, END, GATE)):
        raise RuntimeError('Recheck the grid emitter before generating variants')
    if not width:
        return src.replace(GATE, '')
    return src[:src.index(START)] + schedule(width) + src[src.index(END):]


def build(folder, width):
    folder.mkdir()
    parts = [source(width).encode() if p == ARM else p.read_bytes()
             for p in sorted(ARM.parent.glob('*.fire'))]
    driver, obj = folder/'compiler', folder/'compiler.o'
    with obj.open('wb') as dest:
        sp.run([COMPILER, '--system'], cwd=ROOT, input=b''.join(parts), stdout=dest, check=True)
    sp.run(['/bin/sh', 'bootstrap/link.sh', 'compiler', obj, driver], cwd=ROOT, check=True)
    _, vector, _ = lev.build_grid(folder, False, compiler=driver)
    return vector, digest(folder/'grid.o')


def climb(tmp, rounds):
    builds = {}
    data = lev.prepare('current')
    def trial(width):
        if width not in builds:
            builds[width] = build(tmp/f'w{width}',width)
        return builds[width][0]
    results = []
    leader = 0
    for width in [8, 16, 32, 64]:
        pair = {str(w): trial(w) for w in [leader,width]}
        coverage = check(pair)
        samples = lev.measure(data, pair, rounds)
        before, after = [median(ts) for ts in samples.values()]
        # Avoid adopting a larger hot loop on a marginal difference.
        accepted = after < .975 * before
        results.append(dict(parent=leader, candidate=width, accepted=accepted, coverage=coverage,
                            before_ms=before, after_ms=after, samples_ms=samples))
        print(f'{leader} -> {width}    {before:.3f} -> {after:.3f} ms   '
              f'{"advance" if accepted else "retain"}', flush=True)
        if accepted:
            leader = width
    return dict(cpu=sp.check_output(['sysctl','-n','machdep.cpu.brand_string'],text=True).strip(),
                compiler_sha256=digest(COMPILER), emitter_sha256=digest(ARM),
                grid_object_sha256={w:obj for w,(_,obj) in builds.items()},
                corpus='current', pairs=len(data.expected), rounds=rounds, warmups=1,
                required_time_reduction_pct=2.5, width_zero='generic NEON', stages=results,
                selected_width=leader)


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--rounds', type=int, default=24)
    args=parser.parse_args()
    if args.rounds < 2 or args.rounds % 2:
        parser.error('Use a positive even number of rounds')
    if platform.system()!='Darwin' or platform.machine()!='arm64' or not COMPILER.is_file():
        parser.error('Bootstrap native Fire on Apple silicon first')
    with tempfile.TemporaryDirectory(dir=lev.BUILD, prefix='climb-grid-') as t:
        report = climb(Path(t), args.rounds)
    args.out.parent.mkdir(parents=True,exist_ok=True)
    args.out.write_text(json.dumps(report,indent=2)+'\n')
