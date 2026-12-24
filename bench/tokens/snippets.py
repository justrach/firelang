#!/usr/bin/env python3
"""The twelve snippets: task text, reference and test inputs.

    snippets.py             print the task text that a model gets
    snippets.py --check     run the references on their own examples

Every snippet is a small everyday program that reads stdin and writes stdout. The tests are fixed (their seed
is the name of the snippet), so every language and every model gets the same ones.
"""
from __future__ import annotations

import random
import re
import sys

WORDS = 'ash bark coal draft ember flame glow heat ink jet kiln log match oak pine quartz resin smoke torch wick'.split()


def lines(rows) -> str:
    return ''.join(f'{r}\n' for r in rows)


# --- references -------------------------------------------------------------------------------------------

def sum_lines(t):
    return f'{sum(int(x) for x in t.splitlines())}\n'


def top_words(t):
    c = {}
    for w in t.split():
        c[w] = c.get(w, 0) + 1
    return lines(f'{n} {w}' for w, n in sorted(c.items(), key=lambda p: (-p[1], p[0]))[:10])


def run_length(t):
    return lines(''.join(f'{len(m[0])}{m[1]}' for m in re.finditer(r'(.)\1*', s)) for s in t.splitlines())


def csv_max(t):
    name, head, *rows = t.splitlines()
    k = head.split(',').index(name)
    best = max(rows, key=lambda r: int(r.split(',')[k]))
    return best + '\n'


def reverse_words(t):
    return lines(' '.join(reversed(s.split())) for s in t.splitlines())


def hex_dump(t):
    b = t.encode()
    return lines(f'{i:08x}: ' + ' '.join(f'{x:02x}' for x in b[i:i + 16]) for i in range(0, len(b), 16))


def brackets(t):
    def one(s):
        open_, pair = [], {')': '(', ']': '[', '}': '{'}
        for i, c in enumerate(s, 1):
            if c in '([{':
                open_.append((c, i))
            elif c in pair:
                if not open_ or open_.pop()[0] != pair[c]:
                    return i
        return open_[-1][1] if open_ else 'ok'
    return lines(one(s) for s in t.splitlines())


def roman(t):
    def one(n):
        out = ''
        for v, s in zip((1000, 900, 500, 400, 100, 90, 50, 40, 10, 9, 5, 4, 1), 'M CM D CD C XC L XL X IX V IV I'.split()):
            while n >= v:
                out, n = out + s, n - v
        return out
    return lines(one(int(x)) for x in t.splitlines())


def merge_ranges(t):
    out = []
    for a, b in sorted(tuple(map(int, s.split())) for s in t.splitlines()):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return lines(f'{a} {b}' for a, b in out)


def lower_bound(t):
    head, *queries = t.splitlines()
    a = [int(x) for x in head.split()]
    return lines(sum(x < int(q) for x in a) for q in queries)


def config_check(t):
    total = 0
    for i, s in enumerate(t.splitlines(), 1):
        if not s or s[0] == '#':
            continue
        if '=' not in s:
            return f'line {i}: missing =\n'
        key, val = s.split('=', 1)
        if not key:
            return f'line {i}: empty key\n'
        if not re.fullmatch('[0-9]+', val):
            return f'line {i}: not a number: {val}\n'
        if int(val) > 65535:
            return f'line {i}: too large: {val}\n'
        total += int(val)
    return f'ok {total}\n'


def unique_lines(t):
    return lines(dict.fromkeys(t.splitlines()))


# --- test inputs ------------------------------------------------------------------------------------------

def g_sum(r):
    yield '5\n'
    yield '-9000000000000000000\n9000000000000000000\n-7\n'
    for n in (3, 50, 2000):
        yield lines(r.randint(-10 ** r.randint(1, 15), 10 ** r.randint(1, 15)) for _ in range(n))


def g_words(r):
    yield 'one\n'
    yield '  b a\n\na   b c \n'
    for n in (30, 400, 20000):
        yield lines(' '.join(r.choice(WORDS) + r.choice(['', '', 's', 'y', str(r.randint(0, 40))]) for _ in range(r.randint(0, 9))) for _ in range(n // 5))


def g_runs(r):
    yield 'a\n'
    yield '\naaaaaaaaaaaa\n11 22\n'
    for n in (5, 60, 900):
        yield lines(''.join(r.choice('ab1 .') * r.choice([1, 1, 2, 3, 11]) for _ in range(r.randint(0, 30))) for _ in range(n))


def g_csv(r):
    yield 'n\nn\n4\n'
    for n in (3, 40, 3000):
        cols = r.sample(['id', 'size', 'age', 'score', 'rank', 'years'], r.randint(2, 6))
        yield lines([r.choice(cols), ','.join(cols)] + [','.join(str(r.randint(0, r.choice([9, 10 ** 6, 10 ** 12]))) for _ in cols) for _ in range(n)])


def g_rev(r):
    yield 'one\n'
    yield '\n  a  b c \n'
    for n in (4, 60, 2000):
        yield lines((' ' * r.randint(1, 3)).join(r.sample(WORDS, r.randint(0, 9))) + ' ' * r.randint(0, 2) for _ in range(n))


def g_hex(r):
    yield 'a'
    yield 'exactly sixteen!'
    for n in (17, 333, 70000):
        yield ''.join(r.choice(' \n\tAZaz09~/') for _ in range(n))


def g_brackets(r):
    yield '()\n(\n)\n\n'
    yield 'a(b]c\n((x)\n{[()]}\n'
    for n in (20, 1500):
        rows = []
        for _ in range(n):
            s = ''
            for _ in range(r.randint(0, 8)):
                a, b = r.choice(['()', '[]', '{}'])
                s = r.choice([a + s + b, s + a + 'x' + b, a + b + s])
            if s and r.random() < .5:
                i = r.randrange(len(s))
                s = s[:i] + r.choice(['', '(', ']', '}', '[']) + s[i + 1:]
            rows.append(s)
        yield lines(rows)


def g_roman(r):
    yield '1\n4\n9\n14\n1994\n3999\n'
    yield lines(range(1, 4000))


def g_ranges(r):
    yield '3 5\n'
    yield '1 2\n2 3\n5 9\n6 7\n'
    for n, m in ((20, 100), (400, 9000), (5000, 10 ** 12)):
        yield lines(f'{a} {a + r.randint(0, m // 10)}' for a in (r.randint(0, m) for _ in range(n)))


def g_bound(r):
    yield '5\n4\n5\n6\n'
    for n in (2, 30, 1000):
        a = sorted(r.randint(0, 3 * n) for _ in range(n))
        yield lines([' '.join(map(str, a))] + [r.randint(0, 3 * n + 2) for _ in range(n)])


def g_config(r):
    yield '# nothing\n\n'
    yield 'a=1\nb\n'
    yield 'a=1\n=5\n'
    yield 'a=65535\nb=65536\n'
    yield 'a=1\nb=-4\n'
    yield 'a=\n'
    yield 'a=b=3\n'
    yield 'a=99999999999999999999999999\n'
    for bad in (None, 'x=1.5', 'no', '=', 'y=70000'):
        rows = [r.choice(['', '# note', f'{r.choice(WORDS)}={r.randint(0, 65535)}', f'{r.choice(WORDS)}=00{r.randint(0, 9)}']) for _ in range(300)]
        if bad:
            rows[r.randrange(300)] = bad
        yield lines(rows)


def g_unique(r):
    yield 'x\n'
    yield 'b\n\na\nb\n\nB\n'
    for n in (30, 900, 12000):
        yield lines(' '.join(r.choice(WORDS) for _ in range(r.randint(0, 3))) for _ in range(n))


SNIPPETS = {
    'sum-lines': (sum_lines, g_sum, 'Each input line is an integer, possibly negative, with at most 19 digits. Print their sum. The sum fits into a signed 64-bit number, and so does the sum of any first part of the lines.', ['12\n-5\n3\n']),
    'top-words': (top_words, g_words, 'Words are separated by spaces and line breaks. Print the 10 most frequent words, or all if there are fewer, one per line as `COUNT WORD`. Higher counts come first; equal counts are in byte order of the word.', ['the cat the dog\na cat\n']),
    'run-length': (run_length, g_runs, 'Encode each line: replace every run of the same byte by the length of the run and the byte. An empty line stays empty.', ['aaab\n\nxx  y\n']),
    'csv-max': (csv_max, g_csv, 'The first line is the name of a column. The rest is a CSV table without quotes: a line of column names, then at least one row of non-negative integers below 2^63. Print the row in which that column is largest, unchanged. If several rows have the largest value, print the first of them.', ['age\nid,age\n1,30\n2,41\n3,41\n']),
    'reverse-words': (reverse_words, g_rev, 'Print each line with its words in reverse order, separated by one space. Words are separated by one or more spaces, and there may be spaces at both ends. A line without words becomes an empty line.', ['one two  three\n\n up \n']),
    'hex-dump': (hex_dump, g_hex, 'Print the bytes of the input in hexadecimal, 16 per line: the offset of the first byte as 8 hexadecimal digits, `: `, and the bytes as two lowercase digits each, separated by one space. No space at the end of a line.', ['Hi there, hex dump\n']),
    'brackets': (brackets, g_brackets, 'For each line print `ok` if its brackets `()`, `[]` and `{}` match, ignoring all other characters. Otherwise print a position, counted from 1: that of the first closing bracket that does not match the last open one (or has none), or if there is no such bracket, that of the last opening bracket that is never closed.', ['a(b)[c]\n(]\n((a)\n']),
    'roman': (roman, g_roman, 'Each line is a number from 1 to 3999. Print it in Roman numerals (4 is IV, 9 is IX, 40 is XL, 90 is XC, 400 is CD, 900 is CM).', ['7\n1994\n']),
    'merge-ranges': (merge_ranges, g_ranges, 'Each line has two integers A and B, 0 <= A <= B < 2^63: the range from A to B. Merge ranges that overlap or share an end point and print the result in the same format, sorted by A.', ['8 10\n1 3\n3 6\n']),
    'lower-bound': (lower_bound, g_bound, 'The first line has integers in ascending order, separated by one space. Each further line is a number. For each of them print how many of the integers in the first line are smaller. All numbers are non-negative and below 2^63.', ['1 3 3 8\n3\n9\n0\n']),
    'config-check': (config_check, g_config, 'Check a configuration file. Skip empty lines and lines that begin with `#`. Every other line must be `KEY=NUMBER`, split at the first `=`, with a key of at least one byte and a number of one or more decimal digits, at most 65535. At the first line that is wrong print one of the following, with the number of the line counted from 1, and stop. Test in this order.\n- `line N: missing =`\n- `line N: empty key`\n- `line N: not a number: TEXT`, with everything after the first `=`\n- `line N: too large: TEXT`\n\nIf all lines are right, print `ok ` and the sum of the numbers. The exit status is 0 in every case.', ['# ports\nweb=80\nssh=22\n', 'web=80\nssh=2x\n']),
    'unique-lines': (unique_lines, g_unique, 'Print each different line once, in the order in which it first appears.', ['b\na\nb\nc\na\n']),
}


def tests(name) -> list[tuple[bytes, bytes]]:
    ref, gen, _, examples = SNIPPETS[name]
    return [(t.encode(), ref(t).encode()) for t in [*examples, *gen(random.Random(name))]]


def text() -> str:
    out = ['# Twelve snippets\n\nEach program reads all of stdin and writes to stdout. The input is ASCII. Every line of the input ends with a line break (except in hex-dump, where the input is any text of at least one byte), and there is at least one line. Every line that you print ends with a line break. Inputs have up to 200,000 bytes; a program has 10 seconds.\n']
    for name, (ref, _, spec, examples) in SNIPPETS.items():
        out.append(f'\n## {name}\n\n{spec}\n')
        for e in examples:
            out.append(f'\nInput:\n```\n{e}```\nOutput:\n```\n{ref(e)}```\n')
    return ''.join(out)


if __name__ == '__main__':
    if sys.argv[1:] == ['--check']:
        for n in SNIPPETS:
            t = tests(n)
            assert all(a.isascii() and (a.endswith(b'\n') or n == 'hex-dump') and b.endswith(b'\n') and len(a) <= 200000 for a, b in t), n
            print(n, len(t), 'tests,', max(len(a) for a, _ in t), 'bytes at most')
    else:
        print(text(), end='')
