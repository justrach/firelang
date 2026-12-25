"""Random JSON texts for fjq, whole and broken, compared with the jq of the host.

    python3 bench/dropin/fuzz_fjq.py path/to/fjq [--cases N] [--seed S] [--kind NAME] [--case I]

Case number I of seed S is always the same. A case is a text of several records and a
command line; standard output, standard error and exit status all have to be the same as
those of jq. Nothing is rewritten and nothing is left out.

The texts are made for the tokenizer, which looks at strings in blocks of 64 bytes:
records of every length next to each other, so that a record
lies anywhere in the window, strings and keys that end shortly before, at and after 64,
128 and 192 bytes from the start of the record, escapes and characters of several bytes
across those borders, numbers in every spelling, blanks in every place, duplicate keys,
deep nesting, and then the same texts with bytes changed, dropped, doubled or cut off,
which jq answers with one of its messages.

A failing case is made smaller, record by record, and printed with a command to repeat it.
"""
import argparse
from collections import Counter
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import time

from test_fjq import find_ref_jq, make_env, resolve_bin

TIMEOUT = 20
PROGRAMS = [
    ['-c', '.'], ['.'], ['-c', 'select(.a >= 3)'], ['-r', '.a'], ['-c', '[.a, .name, .b?]'],
    ['-c', 'keys'], ['-c', 'tostring'], ['-S', '-c', '.'], ['-c', 'select(.name != null) | .name'],
    ['-c', '.[0]?, .a?'], ['-c', 'length'], ['-r', 'tojson'], ['-c', '.. | numbers'], ['-s', '-c', 'map(type)'],
    ['-c', '{a, name}'], ['-c', 'to_entries'], ['-c', '.d[]? | select(.k == "x") | .v'],
]
WORDS = ['a', 'b', 'name', 'id', 'status', 'path', 'k', 'v', 'd', 'tags', 'user_agent', 'description_of_it',
         'x' * 8, 'y' * 16, 'z' * 17, 'é', '日本', 'a b', '', 'A', 'null', 'true']
PIECES = ['x', 'ab', ' ', 'é', '日本語', '\U0001f600', '\\"', '\\\\', '\\n', '\\t', '\\/', '\\u0041', '\\u00e9',
          '\\ud83d\\ude00', '\\u0000', '\\u001f', '\\ud800', '\x7f', '/', ':', ',', '{', '}', '[', ']', '0', '-']
NUMBERS = ['0', '1', '-1', '7', '42', '404', '2652', '12345678', '123456789', '1796083200000', '34.746', '-4.34325',
           '0.5', '0.0001', '0.00001', '1.0', '1.10', '1e3', '1E3', '1e-3', '1.5e300', '1e400', '-0', '-0.0', '00',
           '01', '1.', '.5', '+1', '1e', '1e+', '--1', '0x10', '100000000000000000000', '3.141592653589793238462643',
           '9007199254740993', '0.1e1', '12.340', '1e5', '-', 'nan', 'NaN', 'Infinity', '-Infinity', '1_0']
LITERALS = ['true', 'false', 'null', 'tru', 'nul', 'True', 'nulll', 'falsee', 'truefalse']


def text_of(rng, n):
    """A string body of about n bytes, as it stands in the text."""
    out, size = [], 0
    while size < n:
        piece = rng.choice(PIECES) if rng.random() < 0.3 else rng.choice('abcdefghij XYZ0123456789._-')
        out.append(piece)
        size += len(piece.encode())
    return ''.join(out)


def near_border(rng):
    """A length that puts the end of a string next to a block border."""
    return max(0, rng.choice([64, 128, 192, 256]) + rng.randint(-9, 9) - rng.randint(0, 70))


def string(rng):
    kind = rng.random()
    if kind < 0.45:
        return '"' + ''.join(rng.choice('abcdefghij/._- 0123456789') for _ in range(rng.choice([0, 1, 3, 7, 8, 9, 15, 16, 17, 30]))) + '"'
    if kind < 0.75:
        return '"' + ''.join(rng.choice('abcdefgh ') for _ in range(near_border(rng))) + '"'
    return '"' + text_of(rng, rng.choice([1, 5, 20, near_border(rng)])) + '"'


def key(rng):
    if rng.random() < 0.8:
        return '"' + rng.choice(WORDS) + '"'
    return string(rng)


def value(rng, depth):
    r = rng.random()
    if depth > 0 and r < 0.12:
        return '[' + ','.join(value(rng, depth - 1) for _ in range(rng.randint(0, 4))) + ']'
    if depth > 0 and r < 0.24:
        return obj(rng, depth - 1, rng.randint(0, 4))
    if r < 0.55:
        return string(rng)
    if r < 0.85:
        return rng.choice(NUMBERS[:20])
    return rng.choice(LITERALS[:3])


def obj(rng, depth, n):
    return '{' + ','.join(key(rng) + ':' + value(rng, depth) for _ in range(n)) + '}'


def spaced(rng, text):
    """Blanks after some commas and colons that are not in a string."""
    out, inside, skip = [], False, False
    for c in text:
        out.append(c)
        if skip:
            skip = False
        elif c == '\\':
            skip = inside
        elif c == '"':
            inside = not inside
        elif not inside and c in ',:[{' and rng.random() < 0.5:
            out.append(rng.choice([' ', ' ', '  ', '\t', '\n', '\r\n']))
    return ''.join(out)


def flat(rng):
    """Records of one shape, as a log has them."""
    keys = rng.sample(WORDS[:16], rng.randint(1, 9))
    def one():
        parts = []
        for k in keys:
            v = rng.choice([string(rng), rng.choice(NUMBERS[:14]), rng.choice(LITERALS[:3])]) if rng.random() < 0.9 else value(rng, 1)
            parts.append('"' + k + '":' + v)
        if rng.random() < 0.05:
            parts.append(rng.choice(parts))
        return '{' + ','.join(parts) + '}'
    return [one() for _ in range(rng.randint(1, 40))]


def nested(rng):
    return [value(rng, rng.randint(0, 4)) if rng.random() < 0.3 else obj(rng, rng.randint(0, 3), rng.randint(0, 8)) for _ in range(rng.randint(1, 12))]


def blanks(rng):
    return [spaced(rng, r) for r in (flat(rng) if rng.random() < 0.5 else nested(rng))]


def odd(rng):
    """Numbers and words in spellings beyond RFC 8259, most of which jq reads."""
    out = []
    for _ in range(rng.randint(1, 10)):
        v = rng.choice(NUMBERS + LITERALS)
        shape = rng.randint(0, 4)
        out.append(v if shape == 0 else '[' + v + ']' if shape == 1 else '{"a":' + v + '}' if shape == 2 else
                   '{"a":' + v + ',"name":' + string(rng) + '}' if shape == 3 else '[1,' + v + ',' + rng.choice(NUMBERS) + ']')
    return out


def deep(rng):
    n = rng.choice([1, 5, 200, 255, 256, 257, 300, 9999, 10000, 10001])
    open_, close = rng.choice([('[', ']'), ('{"a":', '}')])
    return [open_ * n + rng.choice(['1', '"x"', '', 'null']) + close * rng.choice([n, n, n - 1, 0]), '{"a":1}']


def broken(rng):
    """A whole text with a few bytes changed."""
    data = bytearray('\n'.join(rng.choice([flat, nested, blanks])(rng)).encode('utf-8', 'surrogatepass'))
    for _ in range(rng.randint(1, 3)):
        if not data:
            break
        i = rng.randrange(len(data))
        how = rng.randint(0, 5)
        if how == 0:
            data[i] = rng.choice(b'"\\{}[],:\n \x00\x01\x1f\x7f\x80\xc3\xe6\xf0\xffa0-.eE')
        elif how == 1:
            del data[i]
        elif how == 2:
            data[i:i] = bytes([data[i]])
        elif how == 3:
            del data[i:]
        elif how == 4:
            data[i:i] = rng.choice([b'\\', b'"', b'\\u12', b'\\x', b',', b'\xed\xa0\x80', b'\xc0\xaf', b'\xf4\x90\x80\x80', b'\x00'])
        else:
            del data[i:i + rng.randint(1, 80)]
    return bytes(data)


KINDS = [flat, nested, blanks, odd, deep, broken]


def make(seed, i, only=None):
    rng = random.Random(f'{seed}/{i}')
    kind = rng.choice(KINDS) if only is None else next(k for k in KINDS if k.__name__ == only)
    made = kind(rng)
    if isinstance(made, bytes):
        lines = made.split(b'\n')
    else:
        lines = [r.encode('utf-8', 'surrogatepass') for r in made]
    end = rng.choice([b'\n', b'\n', b'\n', b'', b'\r\n', b'\n\n', b' '])
    return kind.__name__, lines, end, rng.choice(PROGRAMS)


def run(binary, args, data, cwd, env):
    try:
        r = subprocess.run([str(binary), *args], cwd=cwd, env=env, input=data, capture_output=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        return ('timeout', b'', b'')
    return (r.returncode, r.stdout, r.stderr)


def differs(candidate, reference, args, data, cwd, env):
    want = run(reference, args, data, cwd, env)
    got = run(candidate, args, data, cwd, env)
    if got[0] == 'timeout' or got[0] < 0:
        return f'candidate did not finish normally: {got[0]}'
    if want == got:
        return None
    for name, a, b in zip(('status', 'stdout', 'stderr'), want, got):
        if a != b:
            return f'{name}: jq {a if name == "status" else a[:300]!r}, fjq {b if name == "status" else b[:300]!r}'


def smaller(candidate, reference, args, lines, end, cwd, env):
    """Drops records as long as the difference stays."""
    i = 0
    while i < len(lines) and len(lines) > 1:
        rest = lines[:i] + lines[i + 1:]
        if differs(candidate, reference, args, b'\n'.join(rest) + end, cwd, env):
            lines = rest
        else:
            i += 1
    return lines


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('candidate', help='path or name of fjq')
    parser.add_argument('--cases', type=int, default=3000, help='number of cases (default: %(default)s)')
    parser.add_argument('--seed', type=int, default=1, help='default: %(default)s')
    parser.add_argument('--kind', choices=[k.__name__ for k in KINDS], help='only cases of this kind')
    parser.add_argument('--case', type=int, help='only the case with this number')
    parser.add_argument('--failures', type=int, default=5, help='stop after this many (default: %(default)s)')
    args = parser.parse_args()
    candidate, reference = resolve_bin(args.candidate), find_ref_jq()
    version = subprocess.run([str(reference), '--version'], capture_output=True, text=True).stdout.strip()
    print(f'fuzz_fjq: {reference} decides ({version})', flush=True)
    counts, failed, start = Counter(), 0, time.monotonic()
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp) / 'home'
        home.mkdir()
        env = make_env(home)
        for i in ([args.case] if args.case is not None else range(args.cases)):
            name, lines, end, program = make(args.seed, i, args.kind)
            why = differs(candidate, reference, program, b'\n'.join(lines) + end, tmp, env)
            counts[name, 'FAIL' if why else 'same'] += 1
            if why:
                failed += 1
                lines = smaller(candidate, reference, program, lines, end, tmp, env)
                data = b'\n'.join(lines) + end
                why = differs(candidate, reference, program, data, tmp, env) or why
                print(f'\nFAIL: case {i} of seed {args.seed} ({name}), {program}: {why}\n  input: {data[:600]!r}\n'
                      f'  repeat: python3 bench/dropin/fuzz_fjq.py {args.candidate} --seed {args.seed} --case {i}'
                      + (f' --kind {args.kind}' if args.kind else ''), flush=True)
                if failed >= args.failures:
                    break
    for kind in KINDS:
        n = kind.__name__
        if counts[n, 'same'] + counts[n, 'FAIL']:
            print(f'  {n:8} {counts[n, "same"]} same' + (f', {counts[n, "FAIL"]} FAIL' if counts[n, 'FAIL'] else ''))
    print(f'fuzz_fjq: {sum(counts.values())} cases, {failed} failed, seed {args.seed}, {time.monotonic() - start:.0f} s')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
