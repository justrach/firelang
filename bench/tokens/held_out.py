#!/usr/bin/env python3
"""The second twelve snippets (held out): task text, reference and test inputs.

    snippets2.py             print the task text that a model gets
    snippets2.py --check     run the references on their own examples

Every snippet is a small everyday program that reads stdin and writes stdout. The tests are fixed (their seed
is the name of the snippet), so every language and every model gets the same ones.
"""
from __future__ import annotations

import random
import re
import sys
from collections import deque

WORDS = 'ash bark coal draft ember flame glow heat ink jet kiln log match oak pine quartz resin smoke torch wick'.split()
LEVELS = 'DEBUG INFO WARN ERROR'.split()


def lines(rows) -> str:
    return ''.join(f'{r}\n' for r in rows)


# --- references -------------------------------------------------------------------------------------------

def duration(t):
    def one(n):
        parts = [(n // 86400, 'd'), (n // 3600 % 24, 'h'), (n // 60 % 60, 'm'), (n % 60, 's')]
        return ' '.join(f'{v}{u}' for v, u in parts if v) or '0s'
    return lines(one(int(x)) for x in t.splitlines())


def log_level(t):
    least, *rows = t.splitlines()
    kept = [s for s in rows if LEVELS.index(s.split(' ')[1]) >= LEVELS.index(least)]
    return lines([*kept, f'{len(kept)} of {len(rows)}'])


def version_sort(t):
    return lines(sorted(t.splitlines(), key=lambda s: [int(x) for x in s.split('.')]))


def subnet(t):
    def dotted(n):
        return '.'.join(str(n >> k & 255) for k in (24, 16, 8, 0))

    def one(s):
        a, b, c, d, n = map(int, re.split('[./]', s))
        size = 1 << 32 - n
        low = (a << 24 | b << 16 | c << 8 | d) & -size
        return f'{dotted(low)} {dotted(low | size - 1)} {size}'
    return lines(one(s) for s in t.splitlines())


def rpn(t):
    def one(s):
        st = []
        for x in s.split():
            if x not in '+-*/':
                st.append(int(x))
                continue
            if len(st) < 2:
                return 'error'
            b, a = st.pop(), st.pop()
            if x == '/':
                if b == 0:
                    return 'error'
                q = abs(a) // abs(b)
                st.append(q if (a < 0) == (b < 0) else -q)
            else:
                st.append(a + b if x == '+' else a - b if x == '-' else a * b)
        return st[0] if len(st) == 1 else 'error'
    return lines(one(s) for s in t.splitlines())


def align_columns(t):
    rows = [s.split(',') for s in t.splitlines()]
    cols = list(zip(*rows))
    width = [max(map(len, c)) for c in cols]
    right = [all(re.fullmatch('[0-9]+', x) for x in c[1:]) for c in cols]
    rows.insert(1, ['-' * w for w in width])
    return lines('  '.join(x.rjust(w) if r else x.ljust(w) for x, w, r in zip(row, width, right)).rstrip() for row in rows)


def calendar(t):
    out = []
    for s in t.splitlines():
        y, m = map(int, s.split('-'))
        leap = y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)
        days = [31, 28 + leap, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
        past = (y - 1) * 365 + (y - 1) // 4 - (y - 1) // 100 + (y - 1) // 400 + sum(days[:m - 1])
        cells = ['  '] * (past % 7) + [f'{d:2}' for d in range(1, days[m - 1] + 1)]
        out += [s, 'Mo Tu We Th Fr Sa Su'] + [' '.join(cells[i:i + 7]) for i in range(0, len(cells), 7)]
    return lines(out)


def life(t):
    n, *rows = t.splitlines()
    h, w = len(rows), len(rows[0])
    live = {(y, x) for y in range(h) for x in range(w) if rows[y][x] == '#'}
    for _ in range(int(n)):
        near = {}
        for y, x in live:
            for a in range(max(y - 1, 0), min(y + 2, h)):
                for b in range(max(x - 1, 0), min(x + 2, w)):
                    if (a, b) != (y, x):
                        near[a, b] = near.get((a, b), 0) + 1
        live = {p for p, k in near.items() if k == 3 or k == 2 and p in live}
    return lines(''.join('.#'[(y, x) in live] for x in range(w)) for y in range(h))


def accounts(t):
    bal, out = {}, []
    for i, s in enumerate(t.splitlines(), 1):
        cmd, *args = s.split()
        if cmd == 'open':
            if args[0] in bal:
                out.append(f'line {i}: account exists: {args[0]}')
            else:
                bal[args[0]] = 0
            continue
        *names, amount = args
        n = int(amount)
        missing = [x for x in names if x not in bal]
        if missing:
            out.append(f'line {i}: no account: {missing[0]}')
        elif cmd != 'deposit' and bal[names[0]] < n:
            out.append(f'line {i}: not enough money: {names[0]}')
        else:
            if cmd != 'deposit':
                bal[names[0]] -= n
            if cmd != 'withdraw':
                bal[names[-1]] += n
    return lines(out + [f'{k} {v}' for k, v in sorted(bal.items())])


def strip_comments(t):
    out, i = [], 0
    while i < len(t):
        if t.startswith('//', i):
            i = t.index('\n', i)
        elif t.startswith('/*', i):
            i = t.index('*/', i + 2) + 2
        else:
            j = i + 1
            if t[i] == '"':
                while t[j] != '"':
                    j += 2 if t[j] == '\\' else 1
                j += 1
            out.append(t[i:j])
            i = j
    return ''.join(out)


def maze(t):
    grid = t.splitlines()
    w = len(grid[0]) + 1
    flat = '#' * w + ''.join(s + '#' for s in grid) + '#' * w
    start = flat.index('S')
    dist, todo = {start: 0}, deque([start])
    while todo:
        p = todo.popleft()
        if flat[p] == 'E':
            return f'{dist[p]}\n'
        for q in (p - w, p - 1, p + 1, p + w):
            if flat[q] != '#' and q not in dist:
                dist[q] = dist[p] + 1
                todo.append(q)
    return 'no path\n'


def machine(t):
    code = [s.split() for s in t.splitlines()]
    reg = dict.fromkeys('abcdefghijklmnopqrstuvwxyz', 0)
    out, at = [], 0
    while 0 <= at < len(code):
        op, x, *rest = code[at]
        v = rest[0] if rest else x
        v = reg[v] if v in reg else int(v)
        if op == 'jnz' and (reg[x] if x in reg else int(x)):
            at += v
            continue
        at += 1
        if op == 'out':
            out.append(v)
        elif op == 'set':
            reg[x] = v
        elif op == 'add':
            reg[x] += v
        elif op == 'sub':
            reg[x] -= v
        elif op == 'mul':
            reg[x] *= v
    return lines(out)


# --- test inputs ------------------------------------------------------------------------------------------

def g_duration(r):
    yield '0\n'
    yield '1\n59\n60\n61\n3599\n3600\n86399\n86400\n86460\n90061\n9223372036854775807\n'
    for n in (5, 100, 9000):
        yield lines(r.randint(0, 10 ** r.randint(1, 13)) * r.choice([1, 1, 1, 60, 3600, 86400]) for _ in range(n))


def g_log(r):
    yield 'INFO\n'
    yield 'ERROR\n00:00:00 WARN ERROR 5 is not an error\n00:00:01 ERROR  two  spaces \n'
    yield 'DEBUG\n23:59:59 DEBUG x\n'
    for n in (6, 80, 4500):
        yield lines([r.choice(LEVELS[1:])] + [f'{r.randint(0, 23):02}:{r.randint(0, 59):02}:{r.randint(0, 59):02} {r.choice(LEVELS)} '
                    + ' '.join(r.choice(WORDS + LEVELS) for _ in range(r.randint(1, 6))) for _ in range(n)])


def g_version(r):
    yield '1\n'
    yield '1.2\n1.10\n1\n1.9\n1.2\n1.2.0\n0\n0.0\n0.1\n10\n2\n'
    yield '9223372036854775807.1\n9223372036854775806.2\n1.9223372036854775807\n'
    for n in (10, 200, 10000):
        yield lines('.'.join(str(r.randint(0, r.choice([2, 12, 12, 300, 10 ** 9]))) for _ in range(r.randint(1, 5))) for _ in range(n))


def g_subnet(r):
    yield '0.0.0.0/0\n'
    yield '255.255.255.255/0\n255.255.255.255/32\n255.255.255.255/1\n127.0.0.1/1\n10.11.12.13/31\n10.11.12.13/8\n1.2.3.4/32\n'
    for n in (5, 100, 9000):
        yield lines('.'.join(str(r.randint(0, 255)) for _ in range(4)) + f'/{r.randint(0, 32)}' for _ in range(n))


def g_rpn(r):
    yield '5\n'
    yield '-5\n8 2 -\n-7 2 /\n7 -2 /\n-7 -2 /\n1 2 3 4 - - -\n9000000000000000000 -1 *\n'
    yield '+\n1 +\n1 2\n1 0 /\n0 1 /\n1 2 + +\n1 + 2\n1 2 3 *\n'
    for n in (10, 100, 5000):
        rows = []
        for _ in range(n):
            count, top = r.choice([(6, 1000), (18, 9)])  # no value can exceed top ** count
            row, depth = [], 0
            for _ in range(r.randint(1, count)):
                row.append(str(r.randint(-top, top)))
                depth += 1
                while depth > 1 and r.random() < .5:
                    row.append(r.choice('+-*/'))
                    depth -= 1
            row += [r.choice('+-*/') for _ in range(depth - 1)]
            if r.random() < .3:
                i = r.randrange(len(row))
                row[i:i + 1] = r.choice([['0'], ['+'], [row[i], '*'], []])
            rows.append(' '.join(row or ['0']))
        yield lines(rows)


def g_align(r):
    yield 'n\n7\n'
    yield 'name,n,x\n,5,\nab,12345,\n'
    yield 'n,m,k\n-5,1,00\n10,,7\n'
    yield 'n\nab\n\nabc\n'
    for n in (3, 50, 4500):
        kinds = [r.choice(['word', 'number', 'number', 'mixed']) for _ in range(r.randint(2, 6))]
        cell = {'word': lambda: r.choice(['', *WORDS]), 'number': lambda: r.randint(0, 10 ** r.randint(1, 9)), 'mixed': lambda: r.choice(['', '-1', '1.5', 'n/a', 7, 80, 900])}
        yield lines(','.join(str(x) for x in row) for row in [r.sample(WORDS, len(kinds))] + [[cell[k]() for k in kinds] for _ in range(n)])


def g_calendar(r):
    yield '2024-02\n'
    yield '1600-02\n1700-02\n1900-02\n1900-03\n2000-02\n2000-03\n2023-02\n9999-12\n'
    yield lines(f'{y}-{m:02}' for y in (2026, 2028) for m in range(1, 13))
    for n in (10, 1500):
        yield lines(f'{r.randint(1600, 9999)}-{r.randint(1, 12):02}' for _ in range(n))


def g_life(r):
    yield '0\n#.\n'
    yield '1\n#\n'
    yield '1\n####\n'
    yield '2\n#\n#\n#\n'
    yield '12\n.#......\n..#.....\n###.....\n........\n........\n........\n'
    for n, h, w in ((3, 8, 12), (20, 45, 30), (100, 80, 125)):
        yield lines([n] + [''.join(r.choice('.#.') for _ in range(w)) for _ in range(h)])


def g_accounts(r):
    yield 'open a\n'
    yield 'deposit a 5\ntransfer b a 5\nwithdraw c 1\n'
    yield 'open a\nopen b\nopen a\ndeposit a 9000000000000000000\ntransfer a b 9000000000000000000\nwithdraw a 1\nwithdraw b 9000000000000000000\nwithdraw b 1\n'
    yield 'open x2\nopen x10\ndeposit x2 10\ntransfer x2 x2 10\ntransfer x2 x2 11\ntransfer x2 y 99\ntransfer y x2 1\ntransfer y z 1\ntransfer x10 x2 1\n'
    for n, m in ((12, 3), (300, 20), (7000, 900)):
        pool = [r.choice(WORDS) + str(r.randint(0, m)) for _ in range(m)]
        rows = []
        for _ in range(n):
            cmd = r.choice(['open', 'deposit', 'deposit', 'withdraw', 'transfer', 'transfer'])
            names = [r.choice(pool) for _ in range(1 + (cmd == 'transfer'))]
            rows.append(' '.join([cmd, *names] + ([] if cmd == 'open' else [str(r.randint(1, r.choice([50, 1000, 10 ** 12])))])))
        yield lines(rows)


def g_strip(r):
    yield 'a = b / c; // half\n'
    yield '// all\n\n/**/\n/***/x/*/ y */z\n/* 1\n // 2\n*/ w /* "*/ v // /*\nu\n'
    yield 's = "// no" + "/* no */"; // "yes\nt = "\\"// no"; // \\\nu = "\\\\"; /* \\*/ v\n"" // ""\n'
    for n in (12, 200, 14000):
        out = []
        for _ in range(n):
            bits = [r.choice([*WORDS[:6], ' ', ' ', '//', '/*', '*', '/', ' = ', '\\\\', '\\"']) for _ in range(r.randint(0, 6))]
            body = ''.join(bits)
            kind = r.choice('ccccs/*')
            if kind == 'c':
                out.append(r.choice([*WORDS, ' ', ' ', '\n', '\n    ', ' = ', '; ', ' * ', ' / ', '(', ')', '2']))
            elif kind == 's':
                out.append(f'"{body}"')
            elif kind == '/':
                out.append(f'//{body}\n')
            else:
                body = (body + r.choice(['', '\n', '\n"'])).replace('*/', '* /')
                out.append(f'/*{body}*/')
        yield ''.join(out) + '\n'


def g_maze(r):
    yield 'SE\n'
    yield 'E\n.\nS\n'
    yield 'S#E\n'
    yield '..S\n.##\n..E\n'
    yield 'S.#..\n..#.E\n##...\n'
    rows = [('.' * 199 if y % 2 == 0 else '#' * 198 + '.' if y % 4 == 1 else '.' + '#' * 198) for y in range(199)]
    yield lines(['S' + rows[0][1:], *rows[1:-1], 'E' + rows[-1][1:]])
    for h, w, part in ((6, 9, .25), (40, 60, .35), (400, 490, .3), (300, 300, .45)):
        flat = ['#' if r.random() < part else '.' for _ in range(h * w)]
        a, b = r.randrange(h * w // 8), r.randrange(h * w - h * w // 8, h * w)
        flat[a], flat[b] = 'SE'
        yield lines(''.join(flat[y * w:y * w + w]) for y in range(h))


def g_machine(r):
    yield 'out 5\n'
    yield 'out a\nset a -3\nout a\njnz a 2\nout 1\nadd a 3\njnz a -4\nsub b a\nout b\njnz 1 -99\n'
    yield 'set n 20\nset f 1\nmul f n\nsub n 1\njnz n -2\nout f\njnz 7 2\nout 0\nout -1\njnz -1 5\nout 0\n'
    yield 'set n 90\nset b 1\nset t a\nadd t b\nset a b\nset b t\nsub n 1\njnz n -5\nout a\n'
    yield 'set i 300\nset j 600\nset t i\nmul t j\nadd p t\nsub j 1\njnz j -4\nsub i 1\njnz i -7\nout p\n'
    for blocks, loops in ((3, 5), (20, 40), (600, 7)):
        rows = []
        for _ in range(blocks):
            rows += [f'set {x} {r.choice([0, 1, r.randint(-1000, 1000)])}' for x in 'abc']
            body = []
            for _ in range(r.randint(1, 4)):
                acc, src, by = r.choice('pqr'), r.choice(['a', 'b', 'c', 'i', 'j', str(r.randint(-9, 99))]), r.choice('abcij')
                body += r.choice([[f'add {acc} {src}'], [f'sub {acc} {src}'], [f'set t {src}', f'mul t {by}', f'add {acc} t'],
                                  [f'jnz {by} 2', f'add {acc} {src}'], [f'jnz {by} 3', f'sub {acc} {src}', 'jnz 1 2', f'add {acc} {by}']])
            inner = [f'set j {r.randint(1, loops)}', *body, 'sub j 1', f'jnz j -{len(body) + 1}']
            rows += [f'set i {r.randint(1, loops)}', *inner, 'sub i 1', f'jnz i -{len(inner) + 1}', f'out {r.choice("pqr")}']
        yield lines(rows)


SNIPPETS = {
    'duration': (duration, g_duration, 'Each line is a number of seconds, from 0 to 2^63 - 1. Print it as days, hours, minutes and seconds, like `1d 2h 3m 4s`. Leave out the parts that are zero, but print `0s` for the number 0.', ['93784\n3600\n0\n']),
    'log-level': (log_level, g_log, 'The levels are, from low to high, `DEBUG`, `INFO`, `WARN` and `ERROR`. The first line is a level; each further line, if there are any, is a log entry `HH:MM:SS LEVEL MESSAGE`. Print the entries with at least the level of the first line, unchanged, and then a line `K of N`: the number of printed entries and of all entries.', ['WARN\n08:00:01 INFO start\n08:00:07 ERROR disk full\n08:01:30 WARN retry in 5 s\n']),
    'version-sort': (version_sort, g_version, 'Each line is a version: one or more numbers below 2^63, without leading zeros, separated by dots. Print the lines in ascending order. Versions are compared number by number from the left; if one ends before there is a difference, it comes first.', ['1.10\n1.9.3\n1.9\n0.12\n']),
    'subnet': (subnet, g_subnet, 'Each line is an IPv4 address (32 bits, 8 for each number) and a prefix length P from 0 to 32, like `192.168.1.77/24`. Print three things, separated by one space: the address with all bits after the first P set to 0, the address with all these bits set to 1, and the number of addresses in this network, 2^(32-P).', ['192.168.1.77/24\n10.0.0.9/30\n']),
    'rpn': (rpn, g_rpn, 'Each line is an expression in reverse Polish notation: integers, possibly negative, and the operators `+`, `-`, `*` and `/`, separated by one space. `8 2 -` is 6, and division rounds toward zero. Print the value, or `error` if an operator has fewer than two values to work on, a division is by zero, or there is not exactly one value left at the end. All values fit into signed 64-bit numbers.', ['3 4 + 2 *\n-7 2 /\n1 +\n']),
    'align-columns': (align_columns, g_align, 'The input is a CSV table without quotes or spaces: a line of column names, then at least one row with the same number of fields, which may be empty. Print it with each column as wide as its longest field or name and two spaces between columns. Below the names add a line with `-` in the full width of each column. A column, with its name, is aligned to the right if all fields below the name are one or more decimal digits, otherwise to the left. No spaces at the end of a line.', ['item,count,unit\nash,5,kg\noak,120,\n']),
    'calendar': (calendar, g_calendar, 'Each line is a month from 1600-01 to 9999-12. Print it, then the line `Mo Tu We Th Fr Sa Su`, then one line per week with the days below their weekdays, aligned to the right. No spaces at the end of a line. A year is a leap year if it is divisible by 4, but not if it is divisible by 100 and not by 400. 2000-01-01 was a Saturday.', ['2024-02\n']),
    'life': (life, g_life, 'The first line is a number N from 0 to 100. The rest is a grid for the Game of Life, all rows of the same length, at most 10,000 cells: `#` is alive, `.` is dead. In each step, for all cells at once, a live cell stays alive if 2 or 3 of its 8 neighbours are alive, and a dead cell becomes alive if exactly 3 are; all others are dead. Cells outside the grid are always dead. Print the grid after N steps.', ['1\n.....\n.###.\n.....\n']),
    'accounts': (accounts, g_accounts, 'Run commands on bank accounts, one per line: `open NAME` (with a balance of 0), `deposit NAME AMOUNT`, `withdraw NAME AMOUNT` and `transfer FROM TO AMOUNT`. Names are lowercase letters and digits, amounts are positive integers, and all numbers are below 2^63. If a command is not possible, skip it and print one of the following, with the number of the line counted from 1. Test in this order.\n- `line N: account exists: NAME`, for `open`\n- `line N: no account: NAME`, for all others; FROM before TO\n- `line N: not enough money: NAME`, if the account that pays has less than AMOUNT\n\nAt the end print all accounts as `NAME BALANCE`, in byte order of the name.', ['open bob\nopen amy\ndeposit bob 50\ntransfer bob amy 20\nwithdraw amy 21\ndeposit joe 5\n']),
    'strip-comments': (strip_comments, g_strip, 'Remove the comments from source code and leave all else unchanged. A comment goes from `//` to the end of the line, without the line break, or from `/*` to the next `*/` after it, possibly on a later line. Nothing else counts within a comment, and no comment begins within a string. A string goes from `"` to the next `"`, but a backslash in it makes the byte after it part of the string. All strings end on their line, and all `/*` comments end.', ['x = 1; // one\ny = "a//b"; /* two\nlines */ z = 2;\n']),
    'maze': (maze, g_maze, 'The input is a maze, all rows of the same length: `#` is a wall, `.` is free, and there is one start `S` and one exit `E`. Each step goes up, down, left or right, never into a wall or out of the maze. Print the smallest number of steps from `S` to `E`, or `no path`.', ['S.#E\n.#..\n....\n', 'S#\n#E\n']),
    'machine': (machine, g_machine, 'Run a program for a machine with the registers `a` to `z`, all 0 at the start. Each line is an instruction. X is a register, V a register or an integer, N an integer.\n- `set X V`, `add X V`, `sub X V`, `mul X V`: X becomes V, X + V, X - V or X * V\n- `out V`: print V on a line\n- `jnz V N`: if V is not 0, go N lines down (up if N is negative) instead of to the next line\n\nThe program ends when it leaves the lines at either end. All values fit into signed 64-bit numbers, and it takes at most 1,000,000 steps.', ['set n 3\nout n\nsub n 1\njnz n -2\nout 100\n']),
}


def tests(name) -> list[tuple[bytes, bytes]]:
    ref, gen, _, examples = SNIPPETS[name]
    return [(t.encode(), ref(t).encode()) for t in [*examples, *gen(random.Random(name))]]


def text() -> str:
    out = ['# Twelve snippets\n\nEach program reads all of stdin and writes to stdout. The input is ASCII. Every line of the input ends with a line break, and there is at least one line. Every line that you print ends with a line break. Inputs have up to 200,000 bytes; a program has 10 seconds.\n']
    for name, (ref, _, spec, examples) in SNIPPETS.items():
        out.append(f'\n## {name}\n\n{spec}\n')
        for e in examples:
            out.append(f'\nInput:\n```\n{e}```\nOutput:\n```\n{ref(e)}```\n')
    return ''.join(out)


if __name__ == '__main__':
    if sys.argv[1:] == ['--check']:
        for n in SNIPPETS:
            t = tests(n)
            assert all(a.isascii() and a.endswith(b'\n') and b.endswith(b'\n') and len(a) <= 200000 for a, b in t), n
            print(n, len(t), 'tests,', max(len(a) for a, _ in t), 'bytes at most')
    else:
        print(text(), end='')
