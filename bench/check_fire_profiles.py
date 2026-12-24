"""Exercise ordinary native Fire builds. Run python3 -B bench/check_fire_profiles.py."""
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FIRE = ROOT / 'fire'
PROFILES = {'dev': [], 'release': ['--release'], 'fast': ['--fast'], 'small': ['--small']}
# Match the intended diagnostic. A parser error or a failing linker cannot count as a proof.
NEGATIVE = {
    'overflow': ('#eval 18446744073709551615 + 1', 'cannot prove addition fits u64'),
    'possible_overflow': ('def inc(n: u64) : u64 := n + 1\n#eval inc(3)', 'cannot prove addition fits u64'),
    'underflow': ('#eval 0 - 1', 'cannot prove subtraction stays nonnegative'),
    'multiply_overflow': ('#eval 4294967296 * 4294967296', 'cannot prove multiplication fits u64'),
    'division_by_zero': ('#eval 42 / 0', 'cannot prove divisor is nonzero'),
    'array_bounds': ('#eval let a := [10, 20]; get(a, 2)', 'cannot prove array index < length'),
    'slice_bounds': ('#eval let a := [10, 20]; let b := slice(a, 1, 3); get(b, 0)',
                     'cannot prove slice bounds'),
    'precondition': ('def div(n: u64) : u64 requires n > 0 := 42 / n\n#eval div(0)',
                     'cannot prove call requirement'),
    'moved_buffer': ('#eval let a := buffer(2); let b := set(a, 0, 3); get(a, 0)', 'use of moved Buffer'),
    'foreign_call': ('#eval sys_getpid()', 'unknown function'),
    'location': ('def f(lo: u64, hi: u64) : u64 :=\n\tlo + hi',
                 'case.fire:2:5: cannot prove addition fits u64\n      lo + hi\n         ^'),
    'location_unicode': ('def id(n: u64) : u64 := n\ntheorem t(n: u64) : n > 0 → id(n) = 0 := by decide',
                         'case.fire:2:27: cannot prove theorem\n  theorem t(n: u64) : n > 0 → id(n) = 0 := by decide\n'
                         + ' ' * 28 + '^'),
}
SYNTAX = {'zig_saturating_add': ('#eval 18446744073709551615 +| 1', 'expected an expression')}
# draw: Z3 5.5.0 segfaults on this division under its integer bit-vector tactic.
CONTROL = """def inc(n: u64) : u64 requires n < 18446744073709551615 := n + 1
#eval inc(3)
#eval inc(18446744073709551614)
def select(i: u64) : u64 requires i < 2 := let a := [10, 20]; get(a, i)
#eval select(1)
def safe(n: u64) : u64 := if n = 0 then 0 else 42 / n
#eval safe(0)
#eval safe(2)
def draw(a: u64, b: u64) : u64 requires a < 2147483647 && b < 2147483647 := let d := 1 + a % 2048; (a * 2147483648 + b) / d
#eval draw(5, 6)
"""
EXPECTED = """inc(3) = 4
inc(18446744073709551614) = 18446744073709551615
select(1) = 20
safe(0) = 0
safe(2) = 21
draw(5, 6) = 1789569707
"""


def invoke(folder, *command):
    return subprocess.run(command, cwd=folder, capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL, env=dict(os.environ, FIRE_CACHE='0'))


def check_profile(folder, profile, flags):
    src, binary = folder / 'case.fire', folder / 'case'
    command = [FIRE, 'build', src.name, *flags, '-o', binary.name]
    outcomes = {}
    for group, cases in [('safety', NEGATIVE), ('syntax', SYNTAX)]:
        outcomes[group] = {}
        for name, (program, diagnostic) in cases.items():
            src.write_text(program + '\n')
            result = invoke(folder, *command)
            if result.returncode != 1 or diagnostic not in result.stderr or os.path.lexists(binary):
                raise RuntimeError(f'{profile} {name}: expected rejection, got {result!r}')
            outcomes[group][name] = result.stderr.strip()
    src.write_text(CONTROL)
    invoke(folder, *command).check_returncode()
    run = invoke(folder, binary)
    run.check_returncode()
    if run.stdout != EXPECTED:
        raise RuntimeError(f'{profile}: unexpected control output {run.stdout!r}')
    outcomes['control'] = run.stdout.splitlines()
    return outcomes


def main():
    result = {}
    with tempfile.TemporaryDirectory(prefix='fire-profiles-') as temp:
        for profile, flags in PROFILES.items():
            folder = Path(temp) / profile
            folder.mkdir()
            result[profile] = check_profile(folder, profile, flags)
    inputs = ['fire', 'firec', '.fire-build/firec', 'bootstrap/link.sh']
    print(json.dumps(dict(version=subprocess.check_output([FIRE, '--version'], text=True).strip(),
                          machine=platform.machine(), os=platform.system(),
                          sha256={p: sha256((ROOT / p).read_bytes()).hexdigest() for p in inputs},
                          builds=len(PROFILES) * (len(NEGATIVE) + len(SYNTAX) + 1),
                          profiles=result), indent=2))


if __name__ == '__main__':
    main()
