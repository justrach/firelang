"""Compile sources of exactly 1 MiB in every mode and through both drivers, and refuse one byte more."""
from pathlib import Path
import platform
import resource
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
COMPILER = ROOT / '.fire-build/firec'
LIMIT = 1 << 20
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


def main():
    if platform.system() not in ('Darwin', 'Linux'):
        raise SystemExit('check_input_limit requires macOS or Linux')
    copies()
    if (ROOT / 'std/std.fire').stat().st_size > 60000:
        raise SystemExit('FAIL: std/std.fire no longer fits into the 64 KiB behind a source')
    compiler()
    with tempfile.TemporaryDirectory(prefix='input-limit-') as folder:
        drivers(Path(folder))
    print('PASS: sources of 1 MiB compile in every mode and through both drivers, and larger ones are refused')


if __name__ == '__main__':
    main()
