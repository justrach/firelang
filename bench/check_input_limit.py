"""Compile 1 MiB of checked source and 8 MiB of trusted system source, and refuse one byte more.
Expressions that are too deep for the passes of the compiler are refused as well."""
from pathlib import Path
import hashlib
import json
import platform
import resource
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
COMPILER = ROOT / '.fire-build/firec'
LIMIT = 1 << 20
SYSTEM_LIMIT = 8 << 20
MODES = ['', '--check', '--explain', '--reference', '--linux-x64', '--linux-arm64',
         '--windows-x64', '--windows-arm64', '--macos-x64', '--macos-arm64']
FIRST = 'def first(x: u64) : u64 := x / 2\n'
LAST = 'def last(x: u64) : u64 := first(x) % 100\n#eval last(85)\n'


def padded(head, tail, size):
    """A comment between both parts makes the source `size` bytes long."""
    return head + '-- ' + '.' * (size - len(head) - len(tail) - 4) + '\n' + tail


def filled(head, line, tail):
    """As many numbered lines as fit, then the comment for the rest."""
    lines, n, size = [head], 0, len(head) + len(tail(LIMIT)) + 4
    while size + len(line(n)) <= LIMIT:
        lines.append(line(n))
        size += len(lines[-1])
        n += 1
    return padded(''.join(lines), tail(n), LIMIT), n


def run(*args, source=None, stack=None):
    limit = stack and (lambda: resource.setrlimit(resource.RLIMIT_STACK, (stack, stack)))
    return subprocess.run([str(a) for a in args], input=source and source.encode(), cwd=ROOT, preexec_fn=limit,
                          stdin=None if source else subprocess.DEVNULL, capture_output=True, timeout=120)


def chain():
    """Real declarations up to the end, each calling the one before."""
    return filled('def f0(x: u64) : u64 := x\n', lambda i: f'def f{i + 1}(x: u64) : u64 := f{i}(x)\n',
                  lambda n: f'#eval f{n}(42)\n')


def expect(result, name, error=None, output=None):
    message = result.stderr.decode(errors='replace').strip()
    if (error is None) != (result.returncode == 0) or (error or '') not in message:
        raise SystemExit(f'FAIL: {name}: exit {result.returncode}, {message[:200] or "no message"}')
    if output is not None and result.stdout.decode().strip().splitlines()[-1:] != [output]:
        raise SystemExit(f'FAIL: {name}: expected {output}, got {result.stdout[-200:]}')


def copies():
    """The wrapper copies a source, and caches a build, only in some cases. Compare those numbers here."""
    whole = LIMIT + (64 << 10)  # with the standard library, which the wrapper has put behind the source
    for name, text in ('firec', f'head -c {whole + 1} '), ('bootstrap/build-cache.sh', f'-le {whole} ]'):
        if text not in (ROOT / name).read_text():
            raise SystemExit(f'FAIL: {name} does not contain {text!r}')


def system_and_library_limits():
    """Check that the compiler sees the final definition and emits the same object with or without padding."""
    main = 'def main(a: u64, b: u64) : u64 := first(a)\n'
    for mode in '--system', '--system-scalar', '--system entry', '--lib entry', '--lib-reference entry':
        limit = SYSTEM_LIMIT if mode.startswith('--system') else LIMIT
        small = run(COMPILER, *mode.split(), source=FIRST + main)
        full = run(COMPILER, *mode.split(), source=padded(FIRST, main, limit))
        expect(small, mode)
        expect(full, f'{limit} bytes {mode}')
        if not full.stdout or full.stdout != small.stdout:
            raise SystemExit(f'FAIL: {mode} emitted a different or empty object at {limit} bytes')
        # Exercise both the source-size check and the reader's 64 KiB allowance.
        for extra in 1, (64 << 10) + 1:
            over = padded(FIRST, main, limit + extra)
            expect(run(COMPILER, *mode.split(), source=over), f'{limit + extra} bytes {mode}',
                   f'source exceeds {limit >> 20} MiB')


def arena_limits():
    """Exercise the arena independently of the byte limits, with many small expression trees."""
    def dense(n):
        defs = ''.join(f'def f{i}(x:u64):u64:=x' + '+0' * 384 + '\n' for i in range(n))
        return defs + f'def main(a:u64,b:u64):u64:=f{n - 1}(a)\n'

    full = dense(1200)
    assert len(full) < LIMIT
    for mode in '--check', '--lib entry':
        expect(run(COMPILER, *mode.split(), source=full), mode, 'compiler arena exhausted')
    for mode in '--system', '--system-scalar', '--linux-x64-v3 --system entry':
        built = run(COMPILER, *mode.split(), source=full)
        expect(built, mode)
        if not built.stdout:
            raise SystemExit(f'FAIL: {mode} emitted an empty object')
    over = dense(5000)
    assert len(over) < SYSTEM_LIMIT
    expect(run(COMPILER, '--system', source=over), 'system arena limit', 'compiler arena exhausted')


def compiler():
    full, over = (padded(FIRST, LAST, LIMIT + extra) for extra in (0, 1))
    for mode in MODES:
        expect(run(COMPILER, *mode.split(), source=full), f'1 MiB {mode}')
        expect(run(COMPILER, *mode.split(), source=over), f'1 MiB and a byte {mode}', 'source exceeds 1 MiB')
    # The parser makes up two names for each of these loops, and allows 10,000 names.
    loops = ''.join(f'partial def f{i}(x) := while x > 0 {{ x := x / 2 }}; x\n' for i in range(5000))
    main = 'partial def main(a: u64, b: u64) : u64 := f4999(a)\n'
    expect(run(COMPILER, '--system', source=padded(loops, main, LIMIT)), '5,000 loops in 1 MiB')
    # No step of the compiler may need stack for each declaration. 1 MiB is an eighth of what is usual.
    library = '\n#std\n' + (ROOT / 'std/std.fire').read_text()
    for mode in MODES:
        expect(run(COMPILER, *mode.split(), source=chain()[0] + library, stack=1 << 20), f'functions {mode}, small stack')
    evals = '#eval 1\n' * (LIMIT // 8 - 1)
    expect(run(COMPILER, '--check', source=evals + library, stack=1 << 20), '131,071 examples, small stack')


def drivers(folder):
    file, program = folder / 'large.fire', folder / 'large'
    calls, n = chain()
    file.write_text(calls)
    result = f'f{n}(42) = 42'
    expect(run(ROOT / 'fire', 'check', file), 'fire check')
    expect(run(ROOT / 'fire', 'run', file), 'fire run', output=result)
    for name in 'fire build', 'fire build over a program':
        expect(run(ROOT / 'fire', 'build', file, '-o', program), name)
        expect(run(program), name, output=result)
    file.write_text(padded('', FIRST + LAST, LIMIT))
    expect(run(sys.executable, ROOT / 'fire', 'check', file), 'portable check')
    file.write_text(padded('', FIRST + LAST, LIMIT + 1))
    for action in ('check', 'run', 'build'):
        expect(run(ROOT / 'fire', action, file, *(['-o', program] if action == 'build' else [])),
               f'fire {action}, too large', 'source exceeds 1 MiB')
    expect(run(sys.executable, ROOT / 'fire', 'check', file), 'portable check, too large', 'source exceeds 1 Mi characters')


def project(folder):
    """The limit holds for the libraries of a project and its main program together, as the compiler gets them."""
    if not shutil.which('go') and not (ROOT / '.fire-build/firepkg').exists():
        print('SKIP a project with a library (needs go)')
        return
    library = 'def halfkit.half(x: u64) : u64 := x / 2\n\ntheorem halfkit.bounded(x: u64) : halfkit.half(x) <= x := by decide\n'
    (folder / 'src').mkdir()
    (folder / 'fire.toml').write_text('[package]\nname = "demo"\nversion = "0.1.0"\nedition = "2026"\n')
    (folder / 'fire.lock').write_text(json.dumps({'format': 1, 'libraries': [{
        'name': 'halfkit', 'version': '0.1.0', 'description': 'Halve', 'example': '#eval halfkit.half(84)',
        'source': library, 'sha256': hashlib.sha256(library.encode()).hexdigest()}]}))
    room = LIMIT - len(library) - 2
    for size, error in (room, None), (room + 1, 'libraries and main exceed 1 MiB'):
        (folder / 'src/main.fire').write_text(padded('', 'def main() : u64 := halfkit.half(1)\n', size))
        name = f'project of {size - room + LIMIT} bytes'
        expect(run(ROOT / 'fire', '-C', folder, 'pkg', 'verify'), name, error)
        expect(run(ROOT / 'fire', '-C', folder, 'run'), name, error)  # the result of main is the exit status


CHAINS = {
    # Each is a tree as deep as it is long.
    'assignments': ('def f(y: u64) : u64 := { ', 'y = y; ', 'y }\n#eval f(1)\n'),
    'remainders': ('def f(x: u64) : u64 := x', ' % 7', '\n#eval f(1)\n'),
    'conjunction': ('def f(x: u64) : u64 := if x < 9', ' && x < 9', ' then 1 else 0\n#eval f(1)\n'),
    'behind parentheses': ('def f(x: u64) : u64 := ((((x', ' % 7', ' / 2) % 7) / 2) % 7)\n#eval f(1)\n'),
}


def depth():
    """Later passes call themselves for each level of an expression, so one that is too deep is refused, not a crash."""
    for name, (head, link, tail) in CHAINS.items():
        for mode in '--check', '--linux-x64', '--linux-arm64', '--reference':
            expect(run(COMPILER, mode, source=head + link * 2100 + tail), f'{name}, 2,100 {mode}', 'expression nesting too deep')
            expect(run(COMPILER, mode, source=head + link * 100000 + tail), f'{name}, 100,000 {mode}', 'expression nesting too deep')
        # The proof of a chain takes a time that grows with the square of its length.
        expect(run(COMPILER, '--linux-x64', source=head + link * 500 + tail), f'{name}, 500')
    # The reported inputs crashed before either a proof error or an ordinary diagnostic.
    for name, source in [
        ('addition', 'x' + '+x' * 10000),
        ('assignment', '{ ' + 'x = x; ' * 10156 + 'x }'),
        ('calls', '{ ' + 'id(x); ' * 10156 + 'x }'),
        ('else-if', 'if x = 1 { 0 } else ' * 10000 + '{ 1 }'),
    ]:
        text = 'def id(x: u64) : u64 := x\ndef f(x: u64) : u64 := ' + source + '\n#eval f(1)\n'
        expect(run(COMPILER, '--check', source=text, stack=1 << 20), name + ', small stack', 'expression nesting too deep')
    chain = 'def f(x) := x' + ' % 7' * 2000 + '\ndef main(a: u64, b: u64) : u64 := f(a)\n'
    for mode in '', '--linux-x64', '--linux-arm64':
        expect(run(COMPILER, *mode.split(), '--system', source=chain), f'2,000 remainders {mode} --system')


def main():
    if platform.system() not in ('Darwin', 'Linux'):
        raise SystemExit('check_input_limit requires macOS or Linux')
    copies()
    if (ROOT / 'std/std.fire').stat().st_size > 60000:
        raise SystemExit('FAIL: std/std.fire no longer fits into the 64 KiB behind a source')
    compiler()
    system_and_library_limits()
    arena_limits()
    with tempfile.TemporaryDirectory(prefix='input-limit-') as folder:
        drivers(Path(folder))
    with tempfile.TemporaryDirectory(prefix='input-limit-project-') as folder:
        project(Path(folder))
    depth()
    print('PASS: 1 MiB checked and 8 MiB trusted system sources compile. Oversized and overly deep inputs are refused.')


if __name__ == '__main__':
    main()
