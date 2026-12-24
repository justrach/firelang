#!/usr/bin/env python3
"""The standard library, the newer parts of the language, and the help that goes with errors.

- bench/language/library.fire prints what the library makes of its input. The same is computed here in Python.
- Every other program in bench/language ends with 42, on the native target and with --reference code.
- Each message in std/help.txt is a message of the compiler, and each entry of std/builtins.txt compiles.
- The programs in std/guide.md work, and the guide names only functions that exist.
"""
from pathlib import Path
import os
import random
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FIREC = str(ROOT / ('firec.cmd' if os.name == 'nt' else 'firec'))
M = 2**64


def fire(*args: str, **options: object) -> subprocess.CompletedProcess:
    return subprocess.run([FIREC, *args], capture_output=True, **options)


def join(items: object) -> bytes:
    return b''.join(b'%s ' % x if isinstance(x, bytes) else b'%d ' % x for x in items) + b'\n'


def signed(x: int) -> int:
    return x - M if x >= M // 2 else x


def rows(xs: list, w: int) -> list:
    n = len(xs) // w * w
    return [x for row in sorted(xs[i:i + w] for i in range(0, n, w)) for x in row] + xs[n:]


def number(s: bytes, i: int) -> int:
    return int(re.match(rb'[0-9]*', s[i:]).group() or b'0') % M


def parse(word: bytes) -> tuple:
    value = 0
    for i, c in enumerate(word):
        if not 48 <= c <= 57 or value * 10 + c - 48 >= M:
            return b'!', i
        value = value * 10 + c - 48
    return b'=', value


def expected(s: bytes) -> bytes:
    xs = [int(x) % M for x in re.findall(rb'[0-9]+', s)]
    out = [join(xs)]
    out.append(b''.join(b'%12d|%04x|%d|' % (x, x, min(x, max(7, i))) for i, x in enumerate(xs)) + b'\n')
    out.append(join(signed(int(x) % M) for x in re.findall(rb'-?[0-9]+', s)))
    out.append(join(x * 2 % M for x in xs))
    out += [join(sorted(xs)), join(rows(xs, 2)), join(rows(xs, 3))]
    out.append(join((xs[::-1] + [0] * 5)[:5]))
    lines = s.split(b'\n')
    if lines[-1] == b'':
        lines.pop()
    out += [line + b'\n' for line in sorted(lines)]
    sums, places = {}, {}
    words = [(m.start(), m.group()) for m in re.finditer(rb'[^ \t-\r]+', s)]
    for at, word in words:
        sums[word] = sums.get(word, 0) + len(word)
        places[word] = at
    show = lambda pairs: join(b'%s=%d' % pair for pair in pairs)
    out += [b'%d\n' % len(sums), join(sums), show(sorted(sums.items())),
            show(sorted(sums.items(), key=lambda p: (-p[1], p[0]))), show(sorted(places.items())),
            b'%d %d\n' % (places.get(b'12', 0), 0)]
    out.append(b''.join(b'%s%d ' % parse(word) for _, word in words) + b'\n')
    case = bytearray()
    for c in s:
        letter = bytes([c]).isalpha()
        case += bytes([c]).upper() if letter else bytes([c]).lower()
        case += b'#' if 48 <= c <= 57 else b'_' if c in b' \t\n\v\f\r' else bytes([c]).lower()
    out.append(bytes(case) + b'\n')
    n = len(s)
    where = lambda t, i: n if s.find(t, i) < 0 else s.find(t, i)
    row = []
    for i in range(41):
        end = i + len(re.match(rb'[0-9]*', s[i:]).group()) if i <= n else i
        sign = i < n and s[i] == 45
        value = -number(s, i + 1) if sign else number(s, i)
        row += [where(b'1', i), where(b'1 ', i), min(i, n), end if i <= n else None, number(s, i),
                signed(value % M), s[i] if i < n else 0]
    out.append((n, row))
    order = bytearray()
    parts = s.split(b'\n')
    for a, b in zip(parts, parts[1:]):
        order += b'0' if a < b else b'1' if a == b else b'2'
        order += (b'=' if a == b else b'#') + (b'<' if a.startswith(b) else b'-')
    out.append(bytes(order) + b'\n')
    out.append(b'=====\n')
    return out


def library(scratch: Path) -> None:
    exe = scratch / ('library.exe' if os.name == 'nt' else 'library')
    r = fire('build', str(ROOT / 'bench/language/library.fire'), '-o', str(exe))
    assert r.returncode == 0, r.stderr.decode()
    rng = random.Random(20261223)
    big = b'18446744073709551615 18446744073709551616 99999999999999999999 -9223372036854775808 0 00012\n'
    cases = [b'', b'\n', b' ', b'7', b'12', b'12 7 -3 b\nabc 12 1x\n', big, b'a\n\nab\na\na', b'--5 -', bytes(range(256))]
    for size in [3, 10, 40, 41, 300, 3000, 60000]:
        for letters in [b'0123456789 -\n', b'ab \n', b'1 -a\tZ\r\n', bytes(range(256))]:
            cases.append(bytes(rng.choice(letters) for _ in range(size)))
    for data in cases:
        r = subprocess.run([str(exe)], input=data, capture_output=True, timeout=120)
        assert (r.returncode, r.stderr) == (42, b'done\n'), (data[:80], r.returncode, r.stderr)
        rest = r.stdout
        for part in expected(data):
            if isinstance(part, tuple):  # places beyond the end are not specified
                n, row = part
                line, rest = rest.split(b'\n', 1)
                got = [int(x) for x in line.split()]
                for i in range(min(n, 40) + 1):
                    assert got[7 * i:7 * i + 7] == row[7 * i:7 * i + 7], (data[:80], i, got[7 * i:7 * i + 7], row[7 * i:7 * i + 7])
                continue
            assert rest.startswith(part), (data[:80], part[:200], rest[:200])
            rest = rest[len(part):]
        assert rest == b'', rest[:200]
    print(f'library: {len(cases)} inputs OK')


def programs(scratch: Path) -> None:
    compiler = ROOT / '.fire-build' / ('firec.exe' if os.name == 'nt' else 'firec')
    files = sorted(p for p in (ROOT / 'bench/language').glob('*.fire') if p.name != 'library.fire')
    exe = scratch / ('main.exe' if os.name == 'nt' else 'main')
    for file in files:
        r = fire('build', str(file), '-o', str(exe))
        assert r.returncode == 0, (file.name, r.stderr.decode())
        r = subprocess.run([str(exe)], capture_output=True, timeout=60)
        assert r.returncode == 42, (file.name, r.returncode)
        if os.name == 'nt':
            continue
        text = file.read_bytes() + b'\n#std\n' + (ROOT / 'std/std.fire').read_bytes()
        r = subprocess.run([str(compiler), '--reference'], input=text, capture_output=True, timeout=120)
        assert r.returncode == 0, (file.name, r.stderr.decode())
        (scratch / 'main.o').write_bytes(r.stdout)
        subprocess.run(['sh', str(ROOT / 'bootstrap/link.sh'), 'program', str(scratch / 'main.o'), str(exe)], check=True)
        r = subprocess.run([str(exe)], capture_output=True, timeout=60)
        assert r.returncode == 42, (file.name, '--reference', r.returncode)
    print(f'language: {len(files)} programs OK')


# A program, the line and column of its error, the message, and a part of the help.
REJECTED = [
    ('partial def main() : u64 := println("hi")', '1:29: unknown function `println`', 'print("text\\n") writes a text'),
    ('partial def main() : u64 := prnt("hi")', '1:29: unknown function `prnt`', 'print(s: Bytes) : u64 uses [Io]'),
    ('def total(x: u64) : u64 := x\ndef g(x: u64) : u64 := totl(x)', '2:24: unknown function `totl`', 'total(x: u64) : u64'),
    ('partial def main() : u64 := frobnicate(1)', '1:29: unknown function `frobnicate`', '`fire std` lists'),
    ('def f(count: u64) : u64 := coumt', '1:28: unknown variable', '  count'),
    ('def f(x: u64) : u64 := x + 1', '1:26: cannot prove addition fits u64', 'write a +% b'),
    ('partial def main() : u64 := print("hi")', "1:29: missing service in caller's uses list", 'uses [Io]'),
    ('def f(s: Bytes) : u64 := number(s, 0)\ntheorem t(s: Bytes) : f(s) < 5 := by decide', '2:23: a theorem, a contract or a package cannot call `f`', 'always ends'),
    ('def f(x: u64) : u64 := let y := x;\ndef main() : u64 := f(1)', '2:1: `def` begins a definition, but the one before it is not complete', 'a ; or an operator too much'),
    ('partial def main() : u64 uses [Io] := print(5)', '1:45: expected Bytes', 'print(s: Bytes) : u64 uses [Io]'),
    ('partial def main() : u64 uses [Io] := let i := find("abc", 98); i', '1:48: too few arguments', 'find(s: Bytes, i: u64, c: u64) : u64'),
    ('partial def main() : u64 := let b := byteBuf(0); let c := push(b, 1); len(b)', '1:75: use of moved', 'takes the buffer away'),
    ('partial def main() : u64 := let i := 5', ": expected ';', at the end of the file", 'let x := 1; x + 1'),
    ('def f(x: u64) : u64 throws [A] := if x = 1 then throw A else x\ndef g(x: u64) : u64 := f(x)', '2:24: ', 'try'),
    ('def f(x: u64) : u64 throws [A] := if x = 1 then throw A else x\ndef g(x: u64) : u64 := try f(x) catch B then 1 catch A then 2',
     '2:28: this call does not throw `B`', 'f(x: u64) : u64 throws [A]'),
    ('def f(x: u64) : u64 throws [A] := if x = 1 then throw A else x\ndef g(x: u64) : u64 := try f(x)', '2:28: unhandled error A', 'throws [Bad]'),
    ('def f(x: u64) : u64 throws [A] := if x = 1 then throw A else x\ndef g(x: u64) : u64 ensures result != 1 := try f(x) catch _ then 1',
     '2:36: cannot prove postcondition', 'every path'),
    ('def f(x: u64) : u64 := let y: bool := x; x', '1:39: expected bool', 'x != 0'),
    ('def f(x: u64, x: u64) : u64 := x', '1:15: reserved or duplicate binding', 'different names'),
    ('def f(c: bool): u64 := { let s: Bytes := if c then byteBuf(3) else "b"; len(s) }\ndef main(): u64 := f(true)',
     '1:42: expected Bytes; give this ByteBuf a name', 'let b := ...;'),
    ('def f(b: ByteBuf): u64 := len(push(b, 1))\ndef main(): u64 := let b := byteBuf(0); let n := f(b); len(b)', '2:60: use of moved', 'takes the buffer away'),
    ('def main(): u64 := { let x := 1; }', '1:34: the function ends here without a value', 'is its value'),
    ('def main(): u64 := { for i in 0..3 { let t := i; } t }', '1:52: unknown variable', 'Begin it before: let t := 0;'),
    ('def f(b: ByteBuf): ByteBuf := { b[0] := 1; b }', '1:38: only a name can change', 'setAt(b, i, c)'),
    ('def f(s: Bytes): u64 := { let t := 0; for i in 0..=len(s) { t += 1; } t }', '1:', 'for i in 0..n goes'),
    ('def f(x: u64): u64 := { while x > 0 { x := x - 2; } x }', '1:46: cannot prove subtraction stays nonnegative', 'a -% b'),
    ('def f(' + ', '.join(f'a{i}: u64' for i in range(32)) + '): u64 := { let t := 0; for i in 0..a0 { t += ' + ' *% '.join(f'a{i}' for i in range(32)) + '; } t }',
     '1:339: this loop needs more than 32 variables', 'into a function'),
    ('partial def main() : u64 uses [Io] := print("a") +', ": expected an expression, at the end of the file", 'Operators'),
]


def rejected(scratch: Path) -> None:
    file = scratch / 'main.fire'
    for text, place, help_part in REJECTED:
        file.write_text(text + '\n')
        r = fire('check', str(file))
        said = r.stderr.decode().replace('\r\n', '\n')
        assert r.returncode == 1, (text, r)
        assert f'main.fire:{place}' in said or f'main.fire{place}' in said, (text, said)
        assert help_part in said, (text, said)
    print(f'help: {len(REJECTED)} rejected programs OK')


def words(scratch: Path) -> None:
    compiler = ''.join(p.read_text() for p in sorted((ROOT / 'bootstrap').glob('*.fire')))
    lines = (ROOT / 'std/help.txt').read_text().split('\n')
    missing = [x for x in lines if x.startswith('? ') and x[2:] not in compiler]
    assert not missing, f'std/help.txt explains messages that the compiler does not have: {missing}'
    source = (ROOT / 'std/std.fire').read_text()
    names = set(re.findall(r'^(?:partial )?def std\.(\w+)\(', source, re.M))
    names = {x for x in names if not x.endswith('_')}
    builtins = (ROOT / 'std/builtins.txt').read_text()
    names |= set(re.findall(r'^([\w.]+)\(', builtins, re.M))
    guide = (ROOT / 'std/guide.md').read_text()
    skill = (ROOT / 'web/public/skill.md').read_text()
    assert guide.split('# ', 1)[1] in skill, 'web/public/skill.md does not contain std/guide.md'
    codes = re.findall(r'```fire\n(.*?)```', guide, re.S)
    table = guide[guide.index('| For |'):]
    unknown = [x for x in re.findall(r'(\w+)\(', table[:table.index('\n\n')]) if x not in names]
    assert not unknown, f'std/guide.md names functions that do not exist: {unknown}'
    results = [b'1: b 12 a\n2: b 30\nsum 42\n', b'12 1\n30 1\na 1\nb 2\n']
    assert len(codes) == len(results)
    for text, result in zip(codes, results):
        (scratch / 'guide.fire').write_text(text)
        r = fire('run', str(scratch / 'guide.fire'), input=b'b 12 a\nb 30\n')
        assert (r.returncode, r.stdout.replace(b'\r\n', b'\n')) == (0, result), r
    exe = scratch / ('lines.exe' if os.name == 'nt' else 'lines')
    r = fire('build', str(ROOT / 'examples/lines.fire'), '-o', str(exe))
    assert r.returncode == 0, r.stderr.decode()
    (scratch / 'text').write_bytes(b'a\n\nb c')
    for args, result in ([str(scratch / 'text')], (0, b'     1  a\n     2  \n     3  b c\n', b'')), \
                        ([str(scratch / 'none')], (1, b'', b'cannot open the file\n')), ([], (1, b'', b'usage: lines FILE\n')):
        r = subprocess.run([str(exe), *args], capture_output=True)
        assert (r.returncode, r.stdout, r.stderr) == result, r
    shown = fire('std').stdout.decode()
    for name in sorted(names):
        assert re.search(rf'^  {re.escape(name)}\(', shown, re.M), f'fire std does not show {name}'
    assert '_(' not in shown
    print(f'words: {len(names)} functions, {sum(x[:2] in ("? ", "= ") for x in lines)} keys of the help, guide OK')


def main() -> None:
    with tempfile.TemporaryDirectory(prefix='fire-std-') as name:
        scratch = Path(name)
        words(scratch)
        rejected(scratch)
        programs(scratch)
        library(scratch)


if __name__ == '__main__':
    sys.exit(main())
