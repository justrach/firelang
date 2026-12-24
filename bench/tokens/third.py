#!/usr/bin/env python3
"""The third twelve snippets (held out): task text, reference and test inputs.

    third.py             print the task text that a model gets
    third.py --check     run the references on their own examples

Every snippet is a small everyday program that reads stdin and writes stdout. The tests are fixed (their seed
is the name of the snippet), so every language and every model gets the same ones.
"""
from __future__ import annotations

import heapq
import random
import re
import sys
from collections import deque

WORDS = 'ash bark coal draft ember flame glow heat ink jet kiln log match oak pine quartz resin smoke torch wick'.split()


def lines(rows) -> str:
    return ''.join(f'{r}\n' for r in rows)


# --- references -------------------------------------------------------------------------------------------

def card_check(t):
    def one(s):
        total = 0
        for i, c in enumerate(reversed(s.replace(' ', ''))):
            d = int(c) * (1 + i % 2)
            total += d - 9 if d > 9 else d
        return 'invalid' if total % 10 else 'valid'
    return lines(one(s) for s in t.splitlines())


def cd(t):
    at, out = [], []
    for s in t.splitlines():
        if s[0] == '/':
            at = []
        for part in s.split('/'):
            if part == '..':
                at = at[:-1]
            elif part not in ('', '.'):
                at = [*at, part]
        out.append('/' + '/'.join(at))
    return lines(out)


def word_wrap(t):
    width, *rows = t.splitlines()
    out, new = [], True
    for s in rows:
        words = s.split()
        for w in words:
            if new:
                out += ['', w] if out else [w]
            elif len(out[-1]) + 1 + len(w) <= int(width):
                out[-1] += ' ' + w
            else:
                out.append(w)
            new = False
        new = new or not words
    return lines(out)


def chmod(t):
    def one(s):
        mode, changes = s.split()
        m = int(mode, 8)
        for c in changes.split(','):
            who, op, what = re.fullmatch('([ugoa]+)([-+=])([rwx]*)', c).groups()
            mask = sum({'u': 0o700, 'g': 0o070, 'o': 0o007}[x] for x in 'ugo' if x in who or 'a' in who)
            bits = mask & sum({'r': 0o444, 'w': 0o222, 'x': 0o111}[x] for x in set(what))
            m = m | bits if op == '+' else m & ~bits if op == '-' else m & ~mask | bits
        return f'{m:03o} ' + ''.join('rwxrwxrwx'[i] if m >> 8 - i & 1 else '-' for i in range(9))
    return lines(one(s) for s in t.splitlines())


def league_table(t):
    teams = {}
    for s in t.splitlines():
        a, x, y, b = re.fullmatch(r'(\w+) (\d+):(\d+) (\w+)', s).groups()
        for name, got, lost in ((a, int(x), int(y)), (b, int(y), int(x))):
            row = teams.setdefault(name, [0, 0, 0, 0])
            row[0] += 1
            row[1] += got
            row[2] += lost
            row[3] += 3 if got > lost else got == lost
    order = sorted(teams.items(), key=lambda p: (-p[1][3], p[1][2] - p[1][1], -p[1][1], p[0]))
    return lines(f'{i} {name} {n} {got}:{lost} {points}' for i, (name, (n, got, lost, points)) in enumerate(order, 1))


def rate_limit(t):
    head, *rows = t.splitlines()
    n, w = map(int, head.split())
    seen, out = {}, []
    for s in rows:
        time, user = s.split()
        q = seen.setdefault(user, deque())
        while q and q[0] + w <= int(time):
            q.popleft()
        if len(q) < n:
            q.append(int(time))
            out.append('ok')
        else:
            out.append(f'wait {q[0] + w - int(time)}')
    return lines(out)


def invoice(t):
    net = {}
    for s in t.splitlines():
        count, price, rate = s.split()
        net[int(rate)] = net.get(int(rate), 0) + int(count) * int(price.replace('.', ''))
    tax = {r: (n * r + 50) // 100 for r, n in sorted(net.items())}
    rows = [('net', sum(net.values())), *((f'tax {r}%', x) for r, x in tax.items()), ('total', sum(net.values()) + sum(tax.values()))]
    return lines(f'{k} {v // 100}.{v % 100:02}' for k, v in rows)


def markdown(t):
    out, state = [], ''
    for s in [*t.splitlines(), '']:
        s = s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
        head = re.match('(#{1,6}) ', s)
        kind = 'head' if head else 'list' if s[:2] == '- ' else 'text' if s else ''
        if state == 'list' != kind:
            out.append('</ul>')
        if state == 'text' != kind:
            out[-1] += '</p>'
        if kind == 'head':
            n = len(head[1])
            out.append(f'<h{n}>{s[n + 1:]}</h{n}>')
        elif kind == 'list':
            out += ['<ul>'] * (state != 'list') + [f'<li>{s[2:]}</li>']
        elif kind == 'text':
            out.append('<p>' * (state != 'text') + s)
        state = kind
    return lines(out)


def options(t):
    def one(args):
        count, output, verbose, files = 1, '-', 'no', []
        rest = deque(args)
        while rest:
            a = rest.popleft()
            if a == '-' or a[0] != '-':
                files.append(a)
            elif a == '--':
                files += rest
                break
            elif a == '-v':
                verbose = 'yes'
            elif a not in ('-n', '-o'):
                return f'unknown option: {a}'
            elif not rest:
                return f'missing value: {a}'
            elif a == '-o':
                output = rest.popleft()
            else:
                n = rest.popleft()
                if not re.fullmatch('[0-9]+', n) or not 1 <= int(n) <= 1000:
                    return f'bad count: {n}'
                count = int(n)
        return f'count={count} output={output} verbose={verbose} files={",".join(files)}' if files else 'no files'
    return lines(one(s.split(' ')) for s in t.splitlines())


def spelling(t):
    def distance(a, b):
        row = list(range(len(b) + 1))
        for i, x in enumerate(a, 1):
            last, row[0] = row[0], i
            for j, y in enumerate(b, 1):
                last, row[j] = row[j], min(last + (x != y), row[j] + 1, row[j - 1] + 1)
        return row[-1]

    def one(s):
        n, _, w = min((distance(s, w), i, w) for i, w in enumerate(known))
        return f'{w} {n}'
    head, *rows = t.splitlines()
    known = head.split()
    return lines(one(s) for s in rows)


def build_order(t):
    need, users = {}, {}
    for s in t.splitlines():
        name, *deps = s.replace(':', '').split()
        need[name] = len(deps)
        for d in deps:
            users.setdefault(d, []).append(name)
    for d in users:
        need.setdefault(d, 0)
    ready = [x for x, n in need.items() if n == 0]
    heapq.heapify(ready)
    out = []
    while ready:
        x = heapq.heappop(ready)
        out.append(x)
        del need[x]
        for u in users.get(x, ()):
            need[u] -= 1
            if need[u] == 0:
                heapq.heappush(ready, u)
    return lines(out + ['cannot build: ' + ' '.join(sorted(need))] * bool(need))


def snake(t):
    size, moves, *food = t.splitlines()
    w, h = map(int, size.split())
    food = deque(tuple(map(int, s.split())) for s in food)
    body, end, made = deque([(0, 0)]), 'done', 0
    for m in moves:
        x, y = body[0]
        x, y = x + (m == 'R') - (m == 'L'), y + (m == 'D') - (m == 'U')
        if not (0 <= x < w and 0 <= y < h):
            end = 'wall'
            break
        eats = bool(food) and food[0] == (x, y)
        if (x, y) in body and (eats or body[-1] != (x, y)):
            end = 'self'
            break
        if eats:
            food.popleft()
        else:
            body.pop()
        body.appendleft((x, y))
        made += 1
    return f'{end} {made} {len(body)}\n'


# --- test inputs ------------------------------------------------------------------------------------------

def g_card(r):
    yield '18\n'
    yield '00\n19\n91\n59\n5 9\n0 0 0\n1 8 2\n'
    for n in (6, 100, 8000):
        rows = []
        for _ in range(n):
            d = [r.randint(0, 9) for _ in range(r.choice([1, 2, 12, 14, 15, 15, 15, 18, 30]))]
            if r.random() < .6:  # add the right last digit
                d.append(-sum(x if i % 2 else x * 2 - 9 * (x > 4) for i, x in enumerate(reversed(d))) % 10)
            else:
                d.append(r.randint(0, 9))
            step = r.choice([1, 4, 4, 99])
            rows.append(' '.join(''.join(map(str, d[i:i + step])) for i in range(0, len(d), step)))
        yield lines(rows)


def g_cd(r):
    yield '/\n'
    yield 'a\n.\nb/\n..\n../..\n..\n/x//y///\n./.././z\n/./..\n'
    yield '...\n..a/.b\nc.\n../../d..\n/a b/-\n/../q\n'
    yield lines(['/' + 'ab/' * 700, '../' * 698, '..', '..', '..', 'k'])
    for n in (8, 150, 9000):
        rows = []
        for _ in range(n):
            parts = [r.choice([*WORDS, '..', '..', '..', '.', '...', '.git']) for _ in range(r.randint(1, 5))]
            rows.append('/' * (r.random() < .15) + ''.join(p + r.choice(['/', '/', '/', '//']) for p in parts))
            if r.random() < .8:
                rows[-1] = rows[-1].rstrip('/')
        yield lines(rows)


def g_wrap(r):
    yield '5\nab\n'
    yield '1\na b\ncd\n\n\ne\n'
    yield '7\n\n\n  abc def  gh\n   \nabcdefgh i\nj abcdefghi abcdefg\nabc abc\n\n'
    for n, w in ((9, 20), (120, 72), (5500, 60), (3000, 1000)):
        rows = [' '.join(r.choice(WORDS) + r.choice(['', '', 's', ',', '.', '-' + r.choice(WORDS)]) for _ in range(r.choice([0, 1, 3, 5, 6, 7, 9]))) for _ in range(n)]
        yield lines([w, *(r.choice(['', '', '', '  ']) + s + r.choice(['', '', ' ']) for s in rows), 'end'])


def g_chmod(r):
    yield '000 a+r\n'
    yield '777 a=\n777 a-rwx\n640 o=\n421 ugo+x\n000 o+x\n777 g-w\n124 u=wr\n'
    yield '644 a=r,u+w,g=\n755 u-x,u+x,a-x\n007 u=rwx,o-rwx,go+r\n351 uo=r,g+xr\n'
    for n in (6, 90, 9000):
        rows = []
        for _ in range(n):
            changes = [r.choice(['a', 'u', 'g', 'o', 'go', 'ug', 'ou', 'ugo']) + r.choice('+-=') + ''.join(r.sample('rwx', r.choice([0, 1, 1, 1, 2, 2, 3])))
                       for _ in range(r.randint(1, 4))]
            rows.append(f'{r.randint(0, 0o777):03o} ' + ','.join(changes))
        yield lines(rows)


def g_league(r):
    yield 'A 0:0 B\n'
    yield 'b 1:0 a\nc 10:9 a\nB 2:2 c\nd 0:1 e\ne 3:4 d\nb 0:9 B\n'
    yield 'Rom 2:0 Ulm\nBonn 3:1 Kiel\nUlm 2:0 Rom\nKiel 3:1 Bonn\nOslo 1:1 Bern\n'
    for n, m in ((6, 4), (300, 18), (9000, 700)):
        pool = sorted({r.choice(WORDS).capitalize() + r.choice(['', str(r.randint(1, m))]) for _ in range(m)})
        yield lines('{} {}:{} {}'.format(a, r.choice([0, 0, 1, 1, 2, 3, 5, 11]), r.choice([0, 0, 1, 1, 2, 4]), b) for a, b in (r.sample(pool, 2) for _ in range(n)))


def g_rate(r):
    yield '1 1\n0 a\n'
    yield '1 1\n0 a\n0 a\n1 a\n1 b\n1 a\n2 a\n'
    yield '2 10\n0 a\n3 a\n4 a\n4 b\n9 a\n10 a\n10 a\n13 a\n13 a\n40 a\n'
    yield '1 4000000000000000000\n5 x\n6 x\n4000000000000000004 x\n4000000000000000005 x\n4000000000000000006 x\n'
    for n, w, users, count in ((2, 5, 2, 12), (3, 60, 8, 300), (50, 300, 5, 9000), (5, 6000, 900, 13500)):
        time, rows, pool = r.randint(0, 9), [], [r.choice(WORDS) + str(i) * (i > 9) for i in range(users)]
        for _ in range(count):
            time += r.choice([0, 0, 0, 1, 1, 2]) if r.random() < .99 else r.randint(0, w)
            rows.append(f'{time} {r.choice(pool)}')
        yield lines([f'{n} {w}', *rows])


def g_invoice(r):
    yield '1 0.00 0\n'
    yield '1 0.05 10\n1 0.04 100\n1 0.09 5\n1 0.10 5\n'
    yield '3 0.10 5\n3 0.03 25\n2 0.03 25\n7 0.01 0\n1 1.00 9\n1 0.50 9\n'
    yield '1000000 49999999.99 100\n1 0.09 7\n'
    for n in (5, 80, 11000):
        rates = r.sample(range(101), r.choice([2, 3, 60]))
        yield lines(f'{r.randint(1, r.choice([1, 12, 5000]))} {r.randint(0, 10 ** r.randint(0, 5))}.{r.randint(0, 99):02} {r.choice(rates)}' for _ in range(n))


def g_markdown(r):
    yield 'x\n'
    yield '# a\n## b # c\n###### d\n####### e\n#f\n#\n\n- g\n-h\n- \n-\n'
    yield '- a\n\n- b\n### c\n- <d>\n- - e\ng\n- h\n\n\n# i\nj\n# \nk\n\nl\n'
    yield '\n\na &amp; b\n  c > d\n - e\n\nf\n\n'
    for n in (12, 150, 9000):
        rows = []
        for _ in range(n):
            s = ' '.join(r.choice([*WORDS, *WORDS, '&', '<b>', 'a<b', '->', '-', '#']) for _ in range(r.randint(1, 6)))
            rows.append(r.choice([s, s, s, f'- {s}', f'- {s}', f'- {s}', '#' * r.randint(1, 7) + ' ' + s, '', '']))
        yield lines([*rows, *r.choice([[], ['end'], ['- end']])])


def g_options(r):
    yield 'a\n'
    yield '-v\n- -\n--\n-- -v --\n-v -- a -- -n\n-o -- b\n-n -v c\n-o\na -n\n-\n-o -v -v\n-o - -o -n -n 5 a -v b\n'
    yield '-n 0 a\n-n 1 a\n-n 1000 a\n-n 1001 a\n-n 007 a\n-n +7 a\n-n -1 a\n-n 99999999999999999999999 a\n-n 1x a\n-n 5 -n 6 a\n'
    yield '-n5 a\n-vv a\n--- a\n-n x -q\n-q -n x\na-b -V\n-v -v\n-n x -n\n--v a\n'
    for n in (8, 100, 7500):
        pool = ['-v', '-n 3', '-n 20', '-n 512', '-o out', '-o log.txt', *WORDS, '-']
        odd = ['--', '-x', '-n 0', '-n 9999', '-n ten', '-n -5', '-o', '-n', '--help']
        yield lines(' '.join(r.choice(pool if r.random() < .93 else odd) for _ in range(r.randint(1, 8))) for _ in range(n))


def g_spelling(r):
    yield 'a\na\n'
    yield 'cat dog\nca\ndo\nxyz\nog\ncatdog\nc\n'
    yield 'kitten sitting saturday sunday\nsitten\nsundae\nsatday\nmitten\nity\n'
    yield lines([' '.join(''.join(r.choice('ab') for _ in range(100)) for _ in range(9))] + [''.join(r.choice('abc') for _ in range(r.randint(1, 100))) for _ in range(20)])
    for n, m in ((8, 10), (60, 80), (250, 400)):
        known = [*dict.fromkeys(r.choice(['', *WORDS]) + r.choice(WORDS) for _ in range(n))]
        rows = []
        for _ in range(m):
            s = r.choice(known)
            for _ in range(r.randint(0, 4)):
                i = r.randint(0, len(s))
                s = s[:i] + r.choice(['', r.choice('aeiorst')]) + s[i + r.randint(0, 1):] or 'e'
            rows.append(s)
        yield lines([' '.join(known), *rows])


def g_build(r):
    yield 'a:\n'
    yield 'a: a\n'
    yield 'c: b\nb: d a\nz:\ne: c z\n'
    yield 'a: b\nb: c\nc: b\nd: e\nf: a d\ng10: g9\ng9: g2\n'
    for n, m, back in ((8, 2, 0), (60, 3, .06), (700, 5, 0), (4500, 6, 0), (4500, 4, .02)):
        pool = [*dict.fromkeys(r.choice(WORDS) + str(r.randint(0, n)) for _ in range(n))]
        rows = []
        for i, x in enumerate(pool):
            deps = r.sample(pool[:i], min(i, r.randint(0, m)))
            if r.random() < back:
                deps = [*{*deps, r.choice(pool[i:])}]
                deps.sort()
            if deps or r.random() < .7:
                rows.append(f'{x}:' + ''.join(f' {d}' for d in deps))
        r.shuffle(rows)
        yield lines(rows)


def g_snake(r):
    yield '1 1\nU\n'
    yield '3 2\nRRDLLU\n'
    yield '3 1\nRLRRL\n1 0\n2 0\n'
    yield '4 3\nRRDLURR\n1 0\n2 0\n2 1\n'
    yield '4 3\nRRDLURRR\n1 0\n2 0\n2 1\n1 1\n'
    yield '4 3\nRRDLU\n1 0\n2 0\n2 1\n1 1\n1 0\n'
    yield '5 4\nRDDRRUL\n3 2\n1 0\n1 1\n'
    yield '2 2\nRDLURDLU\n1 0\n1 1\n0 1\n'
    yield '2 2\nRDLURDLU\n1 0\n1 1\n0 1\n0 0\n'
    for w, h, count, meals in ((6, 5, 40, 5), (12, 9, 300, 12), (30, 20, 2500, 45), (100, 100, 6000, 60)):
        body, moves, food = [(0, 0)], '', [(r.randrange(1, w), r.randrange(1, h))]
        for _ in range(count):  # go toward the food if possible, sometimes elsewhere
            x, y = body[0]
            ways = [(abs(a - food[-1][0]) + abs(b - food[-1][1]) + r.choice([0, 0, 0, 3]), m, (a, b))
                    for m, a, b in (('U', x, y - 1), ('D', x, y + 1), ('L', x - 1, y), ('R', x + 1, y)) if 0 <= a < w and 0 <= b < h and (a, b) not in body]
            if not ways:
                break
            _, m, p = min(ways)
            moves += m
            body.insert(0, p)
            if p == food[-1] and len(food) < meals:
                food.append(r.choice([(a, b) for a in range(w) for b in range(h) if (a, b) not in body]))
            else:
                body.pop()
        yield lines([f'{w} {h}', moves + ''.join(r.choice('UDLR') for _ in range(r.choice([0, 9]))), *(f'{a} {b}' for a, b in food)])
    w, h = 40, 30
    loop = 'R' * (w - 1) + ''.join('D' + 'RL'[y % 2] * (w - 2) for y in range(1, h)) + 'L' + 'U' * (h - 1)
    yield lines([f'{w} {h}', loop * 80 + 'RRRDDLUU', *(f'{r.randrange(w)} {r.randrange(h)}' for _ in range(900))])


SNIPPETS = {
    'card-check': (card_check, g_card, 'Each line is a card number: two or more digits, some of them perhaps separated by one space. Double every second digit from the right, beginning with the second last one, and subtract 9 from each result above 9. Print `valid` if the sum of all digits is then divisible by 10, otherwise `invalid`.', ['4539 1488 0343 6467\n79927398710\n']),
    'cd': (cd, g_cd, 'Each line is a path given to the command `cd`; the current directory is `/` at the start. A path that begins with `/` goes from there, any other from the current directory. Its parts are separated by one or more `/`, and there may be some at the end. `..` goes up one directory (or stays in `/`), `.` stays, and any other part is a directory to enter. Print the current directory after each line, like `/usr/lib`.', ['usr/lib\n..//./bin/\n/etc\n../../var\n']),
    'word-wrap': (word_wrap, g_wrap, 'The first line is a width W from 1 to 1000. The rest is a text of at least one word. Words are separated by spaces and line breaks, paragraphs by one or more lines without words. Print each paragraph with as many words on each line as fit into W bytes, separated by one space; a word longer than W gets its own line. Print one empty line between paragraphs.', ['12\nthe quick brown\nfox  jumps\n\n\nextraordinarily so\n']),
    'chmod': (chmod, g_chmod, 'Each line is a file mode, three octal digits for user, group and others (`r` is 4, `w` is 2, `x` is 1), and a list of changes, separated by commas, which apply from left to right. A change is one or more of `u`, `g`, `o` and `a` (all three), then `+` (add), `-` (remove) or `=` (set to exactly these), then zero or more of `r`, `w` and `x`. Print the new mode in octal and in letters, with `-` for each letter that is not set.', ['644 u+x,go-r\n750 a=r,ug+w\n']),
    'league-table': (league_table, g_league, 'Each line is the result of a match, `TEAM GOALS:GOALS TEAM`; names are letters and digits. A win gives 3 points, a draw 1 point to each team. Print one line per team, `PLACE TEAM MATCHES GOALS:GOALS POINTS`, with its own goals before those against it, and places from 1. Sort by points, then by own goals minus goals against, then by own goals, each from high to low, and last by the name in byte order.', ['Ajax 2:1 Bari\nCork 0:0 Ajax\nBari 3:1 Cork\n']),
    'rate-limit': (rate_limit, g_rate, 'The first line has two integers, N from 1 to 1000 and W from 1. Each further line, at least one, is a request `TIME USER`; the time is in seconds and never lower than on the line before. A request is allowed if fewer than N requests of the same user were allowed less than W seconds before it. Print `ok` if it is allowed, otherwise `wait S`, where S is the smallest number of seconds after which it would be. All numbers are below 2^62.', ['2 10\n1 amy\n5 amy\n5 bob\n8 amy\n11 amy\n']),
    'invoice': (invoice, g_invoice, 'Each line is an item, `QUANTITY PRICE RATE`: a positive integer, the price of one piece with two decimal places, and the tax rate, a whole number of percent from 0 to 100. Print `net AMOUNT`, the price of all items, then for each different rate, in ascending order, `tax RATE% AMOUNT`: the tax on the price of all items with this rate together, rounded to whole cents, half a cent up. Last print `total AMOUNT`, net and all taxes. The total is below 10^14.', ['3 0.99 7\n1 12.50 19\n2 1.20 7\n']),
    'markdown': (markdown, g_markdown, 'Turn simple Markdown into HTML. A line that begins with 1 to 6 `#` and a space is a heading, `<h2>TEXT</h2>` for two `#`. Successive lines that begin with `- ` are a list: a line `<ul>`, a line `<li>TEXT</li>` for each, and a line `</ul>`. Other successive lines that are not empty are a paragraph: print them with `<p>` right before the first and `</p>` right after the last. Empty lines only separate these blocks and are not printed; at least one line is not empty. Replace each `&`, `<` and `>` of the input by `&amp;`, `&lt;` and `&gt;`.', ['# To do\nBuy bread\n& milk.\n- a < b\n- c\n\n- d\n']),
    'options': (options, g_options, 'Each line has the arguments of a command, at least one, separated by one space. From left to right, `-v` means verbose, `-n N` sets the count (otherwise 1), `-o FILE` sets the output (otherwise `-`), and all arguments after `--` are files. The argument after `-n` or `-o` is always its value, and the last value counts. Other arguments are files if they are `-` or do not begin with `-`. Print `count=N output=FILE verbose=no files=FILE,FILE` (or `verbose=yes`), with N without leading zeros, or only the first error:\n- `unknown option: ARGUMENT`\n- `missing value: ARGUMENT`, if the line ends after `-n` or `-o`\n- `bad count: VALUE`, if N is not one or more decimal digits with a value from 1 to 1000\n- `no files`, if there is no other error', ['-v a.txt -n 03 b.txt\n-o out -x\n-n 0 a\n']),
    'spelling': (spelling, g_spelling, 'The first line is a dictionary of different words, separated by one space. Each further line, at least one, is a word. For each print the closest word of the dictionary, or the first of them if several are equally close, and the distance: the smallest number of letters to insert, remove or replace that turns one word into the other. Words have 1 to 100 lowercase letters. The number of lines times the number of words in the dictionary is at most 100,000.', ['house horse mouse\nhorses\nmose\nhouse\n']),
    'build-order': (build_order, g_build, 'Each line is `TARGET: NAME NAME ...`: a target and the different targets, if any, that must be built before it. No target has two lines; one without a line needs nothing, but is built too. Names are lowercase letters and digits. Print all targets, one per line, in the order in which they are built: next is always the first in byte order of all that can be built at that point. If a cycle keeps some from ever being built, print these in a last line `cannot build: NAME NAME ...`, in byte order.', ['app: lib util\nlib: util\ndocs:\n', 'a: b\nb: a\nc: a d\n']),
    'snake': (snake, g_snake, 'Play Snake. The first line has the width and height of the grid, from 1 to 100, and the second the moves, `U`, `D`, `L` and `R` for up, down, left and right. Each further line, if there are any, is a place for food, `X Y`, the column and the row, from `0 0` at the top left. The next food appears only when the one before it is eaten. The snake begins at `0 0` with length 1. Each move takes its head to the next cell. If the food is there, the snake eats it and grows by one, so that the end of its tail stays. Otherwise the end of its tail leaves its cell in the same move, and the head may go there. The game ends if a move would take the head out of the grid (`wall`) or into the snake (`self`), or after the last move (`done`). Print this word, the number of moves that were made and the length of the snake.', ['4 3\nRRDLL\n1 0\n2 1\n', '3 1\nRRR\n']),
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
