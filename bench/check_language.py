#!/usr/bin/env python3
"""Tests for every part of the language, with a list of what they cover.

tests/language/*.fire          one program per subject: `#eval E  -- = V` lines, with the value that E must have
tests/language/programs/*.fire programs with a main(); lines at the top say what goes in and what must come out:
                               -- stdin: "a b\\n"   -- args: "x" "y"   -- stdout: "..."   -- stderr: "..."   -- status: 0
tests/language/rejected/*.txt  programs that must not compile, each below `### LINE:COLUMN MESSAGE`; the place and the
                               whole message must match. `### - MESSAGE` for a message without a place, and
                               `### LINE:COLUMN [--lib] MESSAGE` for one that needs options.

The accepted programs run as x86-64 or ARM64 code of this machine, as the slow `--reference` code without
optimizations, and with --arm64 as Linux ARM64 code under qemu-aarch64. All of them see the standard library.

Coverage is not a guess: operators, statements, types and built-in functions are listed here and in std/builtins.txt,
the functions of the library come from std/std.fire, and the messages from the source of the compiler. What has no
test fails the check, unless tests/language/untested.txt has it with the reason: `REASON` in a line that begins with
`#`, and below it one name or message per line. An entry there that has a test fails too.
"""
import argparse
import ast
import os
import platform
import re
import socket
import struct
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / 'tests/language'
FIREC = ROOT / '.fire-build/firec'
RUNTIME = [ROOT / 'runtime' / f'{n}.c' for n in ('os', 'heap', 'float')]
# What bootstrap/link.sh adds for programs with these services.
MORE = {b'fire_sys_console_': ('sys_io', 'sys_store'), b'fire_disk_': ('disk',)}
STD = '\n#std\n' + (ROOT / 'std/std.fire').read_text()
ARM = platform.machine() in ('arm64', 'aarch64')

# What the parser reads besides names and numbers.
WORDS = '''def fn partial theorem type where uses throws requires ensures decreases checks by decide let mut if then else while for in break
continue return throw try catch with lock true false self result _ true'''.split()
SIGNS = '+ - * / % +% -% *% & | ^ << >> = == != < <= > >= && || ! -> := += -= *= /= %= .. [ ] { } ; : ,'.split()
TYPES = '''u64 nat bool Bytes ByteBuf MutBytes MutByteBuf Buffer View Words MutWords Atomics AtomicWords Stat MutStat'''.split()
SERVICES = 'Io Cli Dir Proc Clock Files.Read Disk.Read Disk.Write Disk.Test Lock Atomic Console.Write Console.Read'.split()
# The functions of the compiler that take a message, as their last text or all of it.
SAYS = 'aC pNeed qN bD faNam svPc maNee smGoal ZS parPre'.split()


def tokens(text):
    return re.findall(r'"(?:[^"\\\n]|\\.)*"|\'(?:[^\'\\\n]|\\.)+\'|--[^\n]*|#\w+|[A-Za-z_][\w.]*|0x[0-9a-fA-F_]+|\d[\d_]*'
                      r'|\+%|-%|\*%|[-+*/%:<>=!]=|->|&&|\|\||<<|>>|\.\.|\S', text)


def messages():
    """The parts of messages in the source of the compiler: {text: file}."""
    out = {}
    for path in sorted((ROOT / 'bootstrap').glob('*.fire')):
        text = ''.join(line for line in path.read_text().splitlines(True) if not line.startswith('--'))
        stack, i = [], 0
        while i < len(text):
            c = text[i]
            if c == '"':
                j = text.index('"', i + 1)
                said, inside = text[i + 1:j], next((x for x in reversed(stack) if x), '')
                if inside in SAYS and re.search(r'[a-z]{3}.* |[a-z]{3}$', said) and ' proved' not in said and ' ' in said.strip():
                    out.setdefault(said, path.name)
                i = j
            elif c == '(':
                m = re.search(r'(\w+)$', text[max(0, i - 40):i])
                stack.append(m.group(1) if m and m.group(1) not in ('then', 'else', 'if') else '')
            elif c == ')' and stack:
                stack.pop()
            elif text.startswith('\ndef ', i):
                stack = []
            i += 1
    return out


def compile_(text, flags, work, name, arm):
    r = subprocess.run([FIREC, *flags], input=(text + STD).encode(), capture_output=True)
    if r.returncode:
        return None, 'does not compile: ' + r.stderr.decode(errors='replace')[:400]
    (work / f'{name}.o').write_bytes(r.stdout)
    if arm and not ARM and b'__gmpz' in r.stdout:
        return None, 'nat needs the ARM64 build of GMP'
    cc = ['aarch64-linux-gnu-gcc', '-static'] if arm and not ARM else ['cc']
    more = {ROOT / 'runtime' / f'{n}.c' for symbol, names in MORE.items() if symbol in r.stdout for n in names}
    if b'__gmpz' in r.stdout:
        # As in bootstrap/link.sh: on macOS, GMP lies outside the paths of the linker.
        place = platform.system() == 'Darwin' and subprocess.check_output(['pkg-config', '--variable=libdir', 'gmp'], text=True).strip()
        more |= {f'-L{place}'} if place else set()
    gmp = ['-lgmp'] if b'__gmpz' in r.stdout else []
    subprocess.run([*cc, work / f'{name}.o', *RUNTIME, *sorted(map(str, more)), *gmp, '-lm', '-pthread', '-o', work / name], check=True)
    return ([] if ARM or not arm else ['qemu-aarch64']) + [str(work / name)], ''


def ways(arm64):
    out = [('machine code', [], False)]
    if not arm64:
        return out + [('reference', ['--reference'], False)]
    return [('ARM64', ['--linux-arm64'], True)]


def accepted(path, work, arm64):
    text = path.read_text()
    want = re.findall(r'^#eval (.*?)\s+-- = (.*)$', text, re.M)
    assert len(want) == len(re.findall(r'^#eval', text, re.M)) > 0, f'{path.name}: each #eval needs `-- = VALUE` in its line'
    for way, flags, arm in ways(arm64):
        name = f'{path.stem}-{way.replace(" ", "")}'
        run, wrong = compile_(text, flags, work, name, arm)
        if run is None:
            if arm and 'nat' in wrong:
                continue
            return f'{path.name}, {way}: {wrong}'
        r = subprocess.run(run, capture_output=True, text=True, timeout=120, cwd=work)
        got = [line.rsplit(' = ', 1)[-1] for line in r.stdout.splitlines()]
        for (expr, value), g in zip(want, got):
            if value.strip() != g:
                return f'{path.name}, {way}: {expr} is {g} instead of {value}'
        if len(got) != len(want) or r.returncode:
            return f'{path.name}, {way}: exit status {r.returncode} after {len(got)} of {len(want)} values {r.stderr[:200]}'
    return None


def header(text, name, default):
    m = re.search(rf'^-- {name}: (.*)$', text, re.M)
    return default if not m else ast.literal_eval(m.group(1)) if name != 'args' else [ast.literal_eval(x) for x in re.findall(r'"(?:[^"\\]|\\.)*"', m.group(1))]


def program(path, work, arm64):
    text = path.read_text()
    for way, flags, arm in ways(arm64):
        run, wrong = compile_(text, flags, work, f'p-{path.stem}-{way.replace(" ", "")}', arm)
        if run is None:
            return f'{path.name}, {way}: {wrong}'
        with tempfile.TemporaryDirectory(dir=work) as here:
            r = subprocess.run(run + header(text, 'args', []), input=header(text, 'stdin', '').encode('latin-1'), capture_output=True, timeout=120, cwd=here)
        got = (r.stdout.decode('latin-1'), r.stderr.decode('latin-1'), r.returncode)
        want = (header(text, 'stdout', ''), header(text, 'stderr', ''), header(text, 'status', 0))
        if got != want:
            return f'{path.name}, {way}: {got} instead of {want}'
    return None


def cases(path):
    parts = re.split(r'^### (.*)\n', path.read_text(), flags=re.M)
    for head, text in zip(parts[1::2], parts[2::2]):
        m = re.fullmatch(r'(-|\d+:\d+) (?:\[(.*?)\] )?(.*)', head)
        assert m, f'{path.name}: {head!r} is not `### LINE:COLUMN MESSAGE`'
        yield path.name, m.group(1), (m.group(2) or '').split(), m.group(3).strip(), text.rstrip('\n') + '\n'


def rejected(case):
    name, place, flags, message, text = case
    r = subprocess.run([FIREC, *(flags or ['--check'])], input=(text + STD).encode(), capture_output=True, timeout=120)
    said = r.stderr.decode(errors='replace')
    if r.returncode != 1:
        return f'{name}: exit status {r.returncode} instead of an error: {message}\n{text}{said[:300]}'
    # A runtime check is disclosed when it is parsed, before later errors.
    # Its exact diagnostic is exercised by check_run_time_checks.py.
    lines = iter(said.splitlines())
    first = next((s for s in lines if not s.startswith('firec: not proved, checked while it runs (byte ')), '')
    m = re.match(r'firec: (?:byte \d+: )?(.*?)(?: \(line (\d+), column (\d+)\).*)?$', first)
    if not m:
        return f'{name}: expected {message}, got {said[:300]}'
    got = (f'{m.group(2)}:{m.group(3)}' if m.group(2) else '-', m.group(1).strip())
    return None if got == (place, message) else f'{name}: `### {got[0]} {got[1]}` instead of `### {place} {message}`\n{text}'


def cache_rejections():
    """Act as a broken helper for the --incremental cases in the options suite."""
    # Use a single declaration without proof queries or the standard library.
    # A write-only pipe gives the compiler no reply when it asks for the batch.
    cmd = [FIREC, '--incremental']
    text = b'def main() : u64 := 1\n'
    short = subprocess.run(cmd, input=text, capture_output=True, timeout=10)
    yield 'bad function cache reply', short
    # After the solver version, the first description identifies the function.
    # Echo its actual ID so the compiler validates the fragment for this build.
    decl, = struct.unpack_from('<Q', short.stdout, 16)
    for message, reply in (
        ('bad batch', struct.pack('<Q', 32 * 1024 * 1024 + 1)),
        ('bad fragment', struct.pack('<4Q', 24, decl, 8, 0)),  # claims 8 text bytes but sends none
    ):
        compiler, helper = socket.socketpair()
        with compiler, helper:
            helper.sendall(reply)
            helper.shutdown(socket.SHUT_WR)
            yield message, subprocess.run(cmd, input=text, stdout=compiler, stderr=subprocess.PIPE, timeout=10)


def coverage(quiet=False, cache_messages=()):
    good = [p.read_text() for p in [*TESTS.glob('*.fire'), *TESTS.glob('programs/*.fire')]]
    used = {re.sub(r'^std\.', '', t) for text in good for t in tokens(text)}
    used |= {part for text in good for t in tokens(text) for part in re.findall(r'\w+', t)}
    bad = '\n'.join(message for p in TESTS.glob('rejected/*.txt') for *_, message, _ in cases(p))
    bad += '\n' + '\n'.join(cache_messages)
    library = {n for n in re.findall(r'^(?:partial )?def std\.(\w+)\(', STD, re.M) if not n.endswith('_')}
    builtins = [x for x in re.findall(r'^([\w.]+)\(', (ROOT / 'std/builtins.txt').read_text(), re.M)]
    groups = {
        'words': {w: w in used for w in WORDS}, 'signs': {s: s in used for s in SIGNS},
        'types': {t: t in used for t in TYPES}, 'services': {s: s in used for s in SERVICES},
        'built-in functions': {b: b in used for b in builtins}, 'library': {n: n in used for n in sorted(library)},
        'messages': {m: m.strip() in bad for m in messages()},
    }
    listed = [line for line in (TESTS / 'untested.txt').read_text().splitlines() if line and not line.startswith('#')] if (TESTS / 'untested.txt').exists() else []
    wrong = []
    for group, all_ in groups.items():
        without = [x for x, done in all_.items() if not done]
        excused = [x for x in without if x.strip() in (line.strip() for line in listed)]
        wrong += [f'{group}: no test for `{x}`' + (f' ({messages()[x]})' if group == 'messages' else '') for x in without if x not in excused]
        if not quiet:
            print(f'  {group}: {len(all_) - len(without)} of {len(all_)} tested' + (f', {len(excused)} listed in untested.txt' if excused else ''))
    known = {x.strip(): done for g in groups.values() for x, done in g.items()}
    wrong += [f'untested.txt: `{line}` ' + ('has a test' if known.get(line.strip()) else 'does not exist') for line in listed if known.get(line.strip()) is not False]
    return wrong


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--arm64', action='store_true', help='run the accepted programs as Linux ARM64 code')
    ap.add_argument('--only', metavar='FILE', help='tests of one file, without the coverage')
    a = ap.parse_args()
    def pick(pattern):
        return [p for p in sorted(TESTS.glob(pattern)) if not a.only or p.name == a.only]
    with tempfile.TemporaryDirectory(prefix='fire-language-') as d, ThreadPoolExecutor(os.cpu_count()) as pool:
        work = Path(d)
        files, programs = pick('*.fire'), pick('programs/*.fire')
        bad = [] if a.arm64 else [c for p in pick('rejected/*.txt') for c in cases(p)]
        wrong = [x for x in [*pool.map(lambda p: accepted(p, work, a.arm64), files), *pool.map(lambda p: program(p, work, a.arm64), programs),
                             *pool.map(rejected, bad)] if x]
    cache_messages = []
    if not a.arm64 and a.only in (None, 'options.txt'):
        for message, r in cache_rejections():
            expected = f'firec: byte 0: {message} (line 1, column 1): def main() : u64 := 1\n'
            if r.returncode != 1 or r.stderr != expected.encode():
                wrong.append(f'options.txt: expected {message}, got status {r.returncode} and {r.stderr!r}')
            cache_messages.append(message)
    print(f'{sum(len(re.findall("^#eval", p.read_text(), re.M)) for p in files)} values in {len(files)} files, {len(programs)} programs, '
          f'{len(bad) + len(cache_messages)} rejected programs: {len(wrong)} wrong')
    if not a.only and not a.arm64:
        wrong += coverage(cache_messages=cache_messages)
    for x in wrong:
        print(x)
    sys.exit(1 if wrong else 0)


if __name__ == '__main__':
    main()
