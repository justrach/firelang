"""Random programs and inputs for fawk, compared with an awk of the host.

    python3 bench/dropin/fuzz_fawk.py path/to/fawk [--cases N] [--seed S] [--kind NAME] [--case I] [--reference AWK]

Case number I of seed S is always the same. Standard output and exit status have to be
the same; a program that prints in the order of `for (k in a)` has its lines sorted first, because that order
is unspecified. The awk that decides is the first of these that the host has: gawk, original-awk (the BSD
awk), /usr/bin/awk. The first line of the output names it with its version.

A case in which the deciding awk writes to standard error (but for its warning that bytes are no character),
takes more than TIMEOUT seconds or prints more than 20 MB says nothing and is left out. Awks also differ where
POSIX leaves room and where one of them has a fault. A difference is known, and does not fail the run, exactly
if

  1. it is of one of the kinds in AGREED below, each with its reason. That holds for the smallest part of the program and
     the input that still differs: it looks like that kind, another awk of the host, out of original-awk and mawk, exits
     with the same status as fawk and prints the same bytes, and the difference is gone when the program is changed so
     that the reason is (where GNU awk does not decide, another awk is enough, and no other awk is asked about a
     program with IGNORECASE, RT, BEGINFILE and the like, which only GNU awk has),
  2. the deciding awk prints a NUL byte although neither the program nor the input has one: GNU awk 5.2.1 shows
     freed memory after some assignments to $0 inside an expression, or
  3. the lines that differ are as long as those of fawk, which have a +inf, -inf, +nan or -nan, and begin with the
     same bytes without that: GNU awk 5.2.1 leaves the text of a field out that became such a number when it puts
     $0 together, but not its length, so that the line ends with bytes that are not defined.

If an awk of the BSDs decides, as on macOS, fawk has to be the one for macOS, which does as that awk where it and GNU
awk differ. Before the first case each of FAULTS below is looked for in that awk. The programs do without those that it
has, and without the kinds in NOT_BSD; the run says which and why.

Everything else fails. So that these rules cannot hide a fault, the run fails too if more than 3 % of the cases
are known differences. What the generators leave out on purpose, because the awks do not agree and more than one
is right: "nan" and "inf" as input, sub() and getline on a field after the last one, a number assigned to $0,
a number assigned to NF that is no integer, which GNU awk 5.2.1 leaves there for the next record if that has as many
whole fields, printf of 0 with the precision 0, %c of 0 or of more than a byte, escapes other than \\. in a dynamic regex, and
a[249999.875] next to a[250000], which are one element by CONVFMT but two in GNU awk 5.2.1, and \\B in all but
simple patterns, because the C library of GNU misses some of these. In a UTF-8 locale also patterns that match
nothing, where GNU awk 5.2.1 cuts characters into bytes, loses some in split() and counts bytes in match(), the
order of texts with IGNORECASE, for which it cuts the longer one after the bytes of the shorter one, be it in a character, a
width or precision for a text with bytes that are no character, which it cuts off there, index() of such bytes,
which are all the same to it, and surrogates as three bytes, which are one character for "." in some of its
patterns. With several files:
  - "getline $2", for which GNU awk 5.2.1 keeps the place of the field while a BEGINFILE rule empties the record;
  - with RS = "" assignments to RT and of RT itself: it only makes the text there shorter for the next record, and
    so that of a variable that got it;
  - a field as the argument of a function that calls getline: if an ENDFILE rule has set a field, its text
    changes with the buffer of GNU awk 5.2.1.
If the BSD awk decides, also numbers above 2^53, a minus before zero, texts compared after use as a
number, an OFMT other than CONVFMT, and assignments inside of an expression that uses the variable twice; so a
case is the same only on hosts where the same sort of awk decides.

A failing case is made smaller, then printed as an entry for `cases` in test_fawk.py.
"""
import argparse
from collections import Counter, namedtuple
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time

from test_fawk import make_env, resolve_bin

TIMEOUT = 10
GNU = True  # GNU awk decides
BROKEN = b'warning: Invalid multibyte data detected. There may be a mismatch between your data and your locale\n'

# The program is before + glue.join(body) + after; body holds the parts that can be left out one by one.
Case = namedtuple('Case', 'options before body glue after data unordered locale operands', defaults=(False, 'C', ('-',)))
# What the operands can name besides the input. test_fawk.py has the same files.
FILES = {'key1.txt': 'k1 11\nx y\n', 'half.txt': 'u v\nw', 'none.txt': ''}


def program(case):
    return case.before + case.glue.join(case.body) + case.after


def arguments(case):
    return [*case.options, program(case), *case.operands]


def encoded(text):
    """The bytes of a text, in which a byte that is no character stands as in the names of files."""
    return text.encode('utf-8', 'surrogateescape')


# ----------------------------------------------------------------------------------------------
# Texts, numbers and patterns
# ----------------------------------------------------------------------------------------------

EDGES = [0, 1, 2, 3, 7, 8, 9, 15, 16, 17, 31, 32, 33, 63, 64, 65, 127, 128, 129]


def digits(r, n):
    return ''.join(r.choice('0123456789') for _ in range(n))


def number(r):
    """A text that is a number, or nearly one."""
    if not GNU:
        return r.choice([str(r.randint(-20, 20)), digits(r, r.randint(1, 9)), '%.*f' % (r.randint(1, 5), r.uniform(-1000, 1000)), '%d.5' % r.randint(0, 99), 'x', '12x', '1.2.3', 'abc', '007', '1e3', '2E-2', '0x10'])
    return r.choice([
        lambda: str(r.randint(-20, 20)),
        lambda: r.choice(['', '-', '+']) + digits(r, r.randint(1, 9)),
        lambda: r.choice(['', '-']) + digits(r, r.randint(0, 9)) + '.' + digits(r, r.randint(1, 9)),
        lambda: r.choice(['', '-']) + digits(r, r.randint(8, 24)),
        lambda: r.choice(['', '-']) + digits(r, r.randint(1, 18)) + '.' + digits(r, r.randint(0, 18)),
        lambda: digits(r, r.randint(1, 4)) + r.choice('eE') + r.choice(['', '-', '+']) + digits(r, r.randint(0, 2)),
        lambda: r.choice(['-', '+', '.', '-.', '0', '-0', '00', '0.0', '.0', '1.', 'x', '12x', '1.2.3', '--1', '1-', '0x10', 'abc', '1e', '1e+', '007']),
        lambda: digits(r, r.randint(1, 3)) + r.choice('abx;:') + digits(r, r.randint(1, 3)),
        lambda: repr(r.uniform(-1000, 1000)),
    ])()


def word(r):
    return r.choice(['a', 'b', 'abc', 'ab12', '12', '0', '-3.5', '007', 'x9y8', 'aaaa', '1e3' if GNU else '1.5', 'foo', '0x1', 'k1', 'z' * 40, 'longer than eight', '']
                    + [''.join(r.choice('ab01') for _ in range(r.randrange(70)))])


def text(r):
    """A line of some length around the sizes of blocks and words."""
    letters = r.choice(['ab', 'abc0123 ', 'a', '0123456789', 'ab \t', 'abcxyz.,-_019 \t', 'aeioubcdfg', 'ABCabc09', 'ab.,;:!', 'abcdex1 ', 'ab 01,.x'])
    n = r.choice(EDGES + [60, 100, 200, 300])
    if r.random() < .5:
        return ''.join(r.choice(letters) for _ in range(n))
    s = ''
    while len(s) < n:
        s += r.choice(letters) * r.choice([1, 1, 2, 5, 30, 64, 70])
    return s[:n + r.randrange(3)]


def lines(r, make, *sizes):
    return ''.join(make() + '\n' for _ in range(r.choice(sizes)))


def table(r, sep, cell, *sizes):
    """Records of up to 12 fields."""
    return lines(r, lambda: sep.join(cell(r) for _ in range(r.choice([0, 1, 2, 3, 3, 4, 6, 12]))), *sizes)


def separator(r):
    return r.choice([' ', ' ', '\t', ',', '|', ':'])


# In a third of the cases some letters become other characters, in the input and in patterns, texts and replacements,
# and the locale has UTF-8. Of 1 to 4 bytes, with and without another case, letters, marks, digits, blanks and signs.
OTHERS = 'éÉßçñøžſıİаЯжшΣσςאعभा日本語あア한ǆẞȺⱥ€…–“\u00a0\u3000\u2028\u0301\u20dd①٣𝄞𝐀😀𐐷\u00ad«½ªº'
SWAPS = {}


def swapped(x):
    return x.translate(SWAPS)


def byte_class(r):
    if SWAPS and r.random() < .3:
        c = r.choice(list(SWAPS.values()))
        return r.choice([c, c, '[%s]' % c, '[^%s]' % c, '[%sab]' % c, '[%s-\U0010ffff]' % c, '[\u0080-%s]' % c, '[[:upper:]]', '[[:lower:]]', '[[:alpha:]%s]' % c, '[^[:punct:]]', '[[:blank:]]', '[^[:cntrl:]]',
                         '[[:print:]]', '[[:graph:]]', '\\w', '\\W', '\\s', '\\S', '.'])
    x = plain_class(r)
    return x if '-' in x or ':' in x else swapped(x)


def plain_class(r):
    return r.choice(['[0-9]', '[a-c]', '[ab]', '[^a]', '[^0-9]', '[ \\t]', '[[:space:]]', '[[:alpha:]]', '[[:alnum:]_]', '[aeiou]', '[a-zA-Z0-9]', '[.x]', '.',
                     '[[:punct:]]', '[^ab \\t0-9]', '[acegikmoqsuwy]', '[^[:alnum:]]', '[b-d5-7]', 'a', 'b', 'c', 'd', 'e', '0', '1', 'x', ' ', '\\.', '-', ','])


def regex(r, depth=0):
    if depth < 2 and r.random() < .15:  # a plain text that can follow or overlap itself
        return swapped(r.choice(['a', 'ab', 'aab', 'ab0', '01'])[:r.randint(1, 3)] * r.choice([1, 2, 2, 3, 5]))
    def item():
        atom = byte_class(r) if depth > 1 or r.random() < .78 else '(' + regex(r, depth + 1) + ')'
        return atom + (r.choice(['+', '+', '*', '?', '{2}', '{1,3}', '{2,}']) if r.random() < .45 else '')
    x = '|'.join(''.join(item() for _ in range(r.choice([1, 1, 2, 2, 3, 4]))) for _ in range(r.choice([1, 1, 1, 2, 3])))
    if depth == 0 and r.random() < .2:
        x = r.choice(['^(%s)', '^(%s)$', '(%s)$', '^[ \\t]+|%s', '%s|[ \\t]+$']) % x
    return x


def solid(x):
    """The pattern, or in a UTF-8 locale one that cannot match nothing."""
    plain = re.sub(r'\\.', 'q', re.sub(r'\[\^?(\[:\w+:\]|[^]])+\]', 'q', x))
    return f'({x})[^,]' if SWAPS and re.search(f'^(?:{plain})$', '') else x


def replacement(r):
    return swapped(r.choice(['', '', 'X', '#', '&', '[&]', '&x', 'x&', "'&'", 'x&12345', '1234567&', '&1234567', '&-&', '&&', '\\\\&', '<longer than a word>', '<&:&:long text&>', 'ab',
                     '0123456', '01234567', '012345678']))


def field(r):
    return '$' + r.choice(['1', '2', '3', '1', '2', '4', '6', 'NF', '0', '(1 + 1)', '9'])


def substitution(r, targets):
    """sub or gsub; on a field only if the record has it."""
    f, to = r.choice(['sub', 'gsub', 'gsub', 'gsub']), r.choice(targets)
    call = '%s(/%s/, "%s"%s)' % (f, solid(regex(r, 1)), replacement(r), to and ', ' + to)
    return '(NF >= %s && %s)' % (to[1:], call) if to[1:].isdigit() and to != '$0' else call


# ----------------------------------------------------------------------------------------------
# Kinds of cases
# ----------------------------------------------------------------------------------------------

def fields(r):
    """Fields that are assigned, edited, printed and put together again."""
    value = lambda: r.choice(['5', '-1.5', '""', '"abc"', '"a b c"', '"007"', '$1', '$2 $3', '$1 "x"', 'NR', 's', 'length($2)', '"%s"' % ('z' * r.choice([1, 7, 8, 30, 300])),
                              'substr($0, 2)', 'toupper($1)', '$1 + 1', '1e6', 'none', '$1 * 2', '1.25', '$3 - 1'])
    def one(depth=0):
        return r.choice([
            lambda: 'n += ' + substitution(r, ['$1', '$2', '$3', '$4', '']),
            lambda: 'if (%s) print "hit", NF' % substitution(r, ['$1', '$2', '$6', '$0']),
            lambda: '%s = %s' % (r.choice(['$1', '$2', '$3', '$7', '$NF', '$(1 + 1)', '$60', '$62']), value()),
            lambda: '%s = %s' % (r.choice(['$1', '$2', '$3']), value()),
            lambda: '$0 = ' + r.choice(['$2 " " $1', 'substr($0, 2)', '$1', 's', '"a b  c"']),
            lambda: 'print ' + ', '.join(field(r) for _ in range(r.choice([1, 1, 2, 3]))),
            lambda: 'print',
            lambda: 'NF = ' + r.choice(['2', 'NF', '4', 'NF + 1', '1'] + ['NF / 2', '2.5'] * GNU),
            lambda: 'if (NF > 1) NF--; print NF',
            lambda: 's = s %s; if (length(s) > 200) s = ""' % field(r),
            lambda: 'print NF, (%s == %s), (%s < 5)' % (field(r), field(r), field(r)),
            lambda: '$%d %s= %s' % (r.randint(1, 4), r.choice('+-*'), r.choice(['1', '$2', '2.5'])),
            lambda: 'printf "%%s|%%d|%%s\\n", %s, %s, %s' % (field(r), field(r), field(r)),
            lambda: 'if ((getline) > 0) print "got", $1, NF',
            lambda: 'k = split(%s, z, /%s/); print k, z[1], z[k]' % (field(r), r.choice(['a', '[0-9]+', ' '])),
            lambda: 'print f(%s)' % field(r),
            lambda: one() if depth else 'if (%s) { %s } else { %s }' % (r.choice(['NR % 2', '$1 ~ /a/', 'NF > 3', '$2 > 3']), one(1), one(1)),
        ])()
    fs = separator(r)
    before = 'function f(a) { sub(/a/, "F", a); $1 = a; return $2 a }\n' + r.choice(['', '', 'BEGIN { OFS = "%s" }\n' % r.choice(['-', '', '::', ',', '\\t'])])
    before += r.choice(['', '', 'NR % 2 ', '/a/ ', '$2 ~ /1/ ', '$1 == "a" ', 'NF > 2 ']) + '{ '
    return Case(['-F', fs], before, [one() for _ in range(r.randint(1, 8))], '; ', ' }\n{ print NF ":" $0 }\nEND { print NR, n, s }', table(r, fs, word, 1, 5, 40))


def record(r):
    """Chains of substitutions in the record between other uses of it, also by functions."""
    value = lambda: r.choice(['$0', '$1', '$2', 'NF', 'length($0)', 'substr($0, 2, 4)', 'v', 'a[1]', '$NF', 'toupper($0)', 'index($0, "b")', '($0 == 12)', '($0 < 5)', 'substr($0, 1, 9) + 0', '(s ~ /a/)',
                              's', 'w', 't', '($0 ~ /x/)'])
    any_text = ['', '', '$0', '$1', '$2', 'v', 'a[1]']
    def one():
        return r.choice([
            lambda: 'n = %s; print n' % substitution(r, any_text),
            lambda: 'n = %s; print n' % substitution(r, any_text),
            lambda: 'if (%s) print "y", $0' % substitution(r, any_text),
            lambda: 'print ' + ', '.join(value() for _ in range(r.randint(1, 3))),
            lambda: 'print %s %s' % (value(), value()),
            lambda: 's = $0',
            lambda: 'v = ' + value(),
            lambda: 'w = substr($0, 3)',
            lambda: 't = $1',
            lambda: 'print f(%s, %s)' % (r.choice(['s', 't', 'v']), value()),
            lambda: '$0 = ' + r.choice(['s', 't', '$1', '$2', 'substr($0, 2)', 'toupper($0)', '$0 "z"']),
            lambda: '$1 = ' + value(),
            lambda: '$2 = $2 "q"',
            lambda: 'a[1] = $0',
            lambda: 'if (NR % 5 == 2) getline',
            lambda: 'if (NR % 7 == 3) getline v',
            lambda: 'c[$0]++',
            lambda: 'while (sub(/a/, "e")) n++',
            lambda: 'k = split($0, q); print k, q[1]',
        ])()
    inner = lambda: r.choice(['gsub(/a/, "A", x)', 'gsub(/a/, "A")', '$0 = x "z"', 'y = $0', 'sub(/b/, "BB")', '$0 = y', 'gsub(/[0-9]/, "#")', 'x = x $1', '$1 = "o"', 'n++', 'x = $0 x'])
    before = 'function f(x, y) { %s; %s; return x "|" y }\n{ ' % (inner(), inner())
    return Case([], before, [one() for _ in range(r.randint(1, 9))], '; ', '; print }\nEND { print; print NF, length(c); print %s, $0 }' % substitution(r, ['', '$0']),
                lines(r, lambda: text(r), 1, 5, 40))


def numbers(r):
    """Texts like numbers, from many sources, in comparisons, sums and ++ or -- of elements."""
    source = r.choice(['a = $1; b = $2', 'a = substr($0, 1, length($1)); b = substr($0, length($1) + 2, length($2))', 'split($0, q); a = q[1]; b = q[2]', 'a = $1 ""; b = $2',
                       'a = $1; b = $2 ""', 'e["x"] = $1; e["y"] = $2; a = e["x"]; b = e["y"]', 'a = $1; gsub(/x/, "", a); b = $2; sub(/1/, "9", b)', '$3 = $1; a = $3; $1 = $2; b = $1',
                       'a = toupper($1); b = $2', 'split($0, q); $0 = q[2] FS q[1]; a = $1; b = $2'])
    uses = ['print (a < b), (a == b), (a >= b), (a != b)', 'print a + b, a - b, -a, +b', 'print (a < 5), (5 < b), (a == "1")', 'if (a) print "t"; if (!b) print "f"', 's += a; t -= b; print s, t',
            'print x[a]++, ++x[a], x[a]--, --x[b], x[b]', 'v[NR % 3] = a; print v[NR % 3]++, v[NR % 3]; print --v[NR % 3]', 'if (!seen[a]++) print "new", a',
            'if (seen[b]-- == 0) print "z", b; print length(seen)', 'v[a] = a; v[a]++; print v[a]; ++v[a]; print v[a]; v[a]--; --v[a]; print v[a]', 'm = a > m ? a : m; n = b < n ? b : n; print m, n',
            'print a * 1, b / 3, int(a), a % 7', 'w[a] = w[a] a; print w[a]++; print w[a]']
    body = r.sample(uses, r.randint(1, 5))
    if not GNU:  # comparisons before the texts are used as numbers, and no long numbers
        body = sorted((x for x in body if 'w[a]' not in x), key=lambda x: '<' not in x and '==' not in x and 'if (a)' not in x) or uses[:1]
    fs = r.choice(['\t', ',', '|'])
    pool = [number(r) for _ in range(6)]
    cell = (lambda r: r.choice(pool)) if r.random() < .3 else number
    return Case(['-F', fs], '{ ' + source + ' }\n{ ', body, '; ', ' }',
                lines(r, lambda: cell(r) + fs + cell(r) + r.choice(['', '', fs + cell(r)]), 1, 5, 40, 200))


def comparisons(r):
    """Conditions on fields: which records a rule takes."""
    constant = lambda: r.choice([str(r.randrange(0, 2000)), str(r.randrange(-50, 50)), '0', '-1', '0.5', '1e3', '12345678', '1000', '3.25'])
    def test():
        f = '$%d' % r.choice([1, 1, 2, 2, 3, 4, 5, 7, 12])
        o = r.choice(['<', '<=', '==', '!=', '>', '>='])
        x = r.choice([constant(), constant(), constant(), '"%s"' % r.choice(['5', 'abc', '10', '', 'needle', 'longer than eight']), '$%d' % r.randrange(1, 6), 'v', 'NF', 'length($1)'])
        a, b = (f, x) if r.random() < .65 else (x, f)
        return r.choice(['%s %s %s', '%s %s %s', '!(%s %s %s)', '(%s %s %s)']) % (a, o, b)
    def condition():
        c = test()
        for _ in range(r.choice([0, 0, 1, 1, 2])):
            c += r.choice([' && ', ' || ']) + r.choice([test(), test(), '/%s/' % r.choice(['a', '1', 'needle', '[0-9]x']), '$%d ~ /%s/' % (r.randrange(4), r.choice(['a', '^1', 'needle'])), 'NR % 3'])
        return c
    action = lambda: r.choice(['print $%d, $%d' % (r.randrange(0, 8), r.randrange(1, 14)), 'print NF', 's += $%d' % r.randrange(1, 9), 'n++', 'print', 'v = $%d' % r.randrange(1, 5),
                               'print (%s) ? "y" : "n"' % test(), 'if (%s) print "i", $%d; else k++' % (condition(), r.randrange(1, 6)), 'c[$%d]++' % r.randrange(1, 4), 'next'])
    fs = separator(r)
    cell = lambda r: number(r) if r.random() < .6 else r.choice(['needle', 'a' * r.randrange(70), 'b' * r.choice(EDGES), 'x y', ''])
    rules = [r.choice(['%s { %s }' % (condition(), action()), condition(), '{ %s }' % action()]) for _ in range(r.randint(1, 5))]
    return Case(['-F', fs], 'BEGIN { v = "%s" }\n' % number(r), rules, '\n', '\nEND { print n, s, NR, k, v, length(c); print $1, NF }', table(r, fs, cell, 1, 3, 20, 60, 300))


def printing(r):
    """print of expressions and of concatenations, with effects of their parts on each other."""
    def value(n):
        if n <= 0 or r.random() < .35:
            return r.choice(['$1', '$2', '$3', '$0', '$NF', 'NF', 'NR', 'x', 'y', '"s"', '"-"', '""', '3.14159265', '17', '0.5', '1e20', 'a["k"]', 'none', '$9', '1e6', '100000.5']).replace('1e20', '1e20' if GNU else '1000').replace('1e6', '1e6' if GNU else '600')
        v = lambda: value(n - 1)
        return '(' + r.choice([
            lambda: v() + ' ' + v(), lambda: v() + ' ' + v(), lambda: '%s %s %s' % (v(), r.choice('+-*/'), r.choice(['2', '3.7', '0.1'])),
            lambda: '%s %s %s' % (v(), r.choice(['<', '==', '>=', '!=']), v()), lambda: 'length(%s)' % v(), lambda: 'substr(%s, %d, %d)' % (v(), r.randrange(-1, 4), r.randrange(0, 5)),
            lambda: 'toupper(%s)' % v(), lambda: 'f(%s)' % v(), lambda: 'x = %s' % v() if GNU else 'x', lambda: 'x++' if GNU else 'x', lambda: '++y' if GNU else 'y', lambda: '%s ~ /%s/' % (v(), r.choice(['a', '1', '^-'])),
            lambda: '%s ? %s : %s' % (v(), v(), v()), lambda: '%s && %s' % (v(), v()), lambda: 'index(%s, "1")' % v(), lambda: 'int(%s)' % v(), lambda: 'a["k"] = %s' % v() if GNU else 'none',
            lambda: 'sprintf("%%d|%%s", %s, %s)' % (v(), v())])() + ')'
    def one():
        to = r.choice(['', '', '', ' > "/dev/stdout"'])
        if r.random() < .5:
            return 'print ' + ', '.join(value(3) for _ in range(r.choice([1, 1, 2, 3]))) + to
        spec = [r.choice(['%s', '%s', '%d', '%i', '%5s', '%.2f', '%-4d', '%.3s', '%5d', '%+d']) for _ in range(r.randrange(1, 5))]
        piece = lambda: r.choice(['', '', ' ', '-', '%%', 'text ', '\\t'])
        return 'printf %s%s' % (', '.join(['"%s\\n"' % (piece() + ''.join(s + piece() for s in spec))] + [value(2) for _ in spec]), to)
    before = 'function f(s) { %s; return s "!" }\n' % r.choice(['n++', 'x = s', 'y = y 1', 'a["k"] = n'] if GNU else ['n++', 'n = s'])
    convfmt, ofmt = r.choice(['%.2g' if GNU else '%.8g', '%.6g', '%.10g']), r.choice(['%.3f', '%.6g', '%.1e'])
    before += r.choice(['', 'BEGIN { CONVFMT = "%s"; OFMT = "%s"; x = 2.71828; y = %s }\n' % (convfmt, ofmt if GNU else convfmt, '"7.5"' if GNU else '7.5')])
    before += r.choice(['', 'BEGIN { OFS = "%s"; ORS = "%s" }\n' % (r.choice(['-', ', ', '']), r.choice(['\\n', ';\\n', '$']))]) + '{ '
    cells = ['12', '-7.9', '3.75', '0', '1e6', '1e30', '0.1', 'abc', 'b', '7x', 'a:b', '1234567.891', '-1e-5', '123456789012']
    if not GNU:
        cells = ['12', '-7.9', '3.75', '0', '600', '0.1', 'abc', 'b', '7x', 'a:b', '1234.891']
    return Case([], before, [one() for _ in range(r.randint(1, 7))], '; ', ' }', lines(r, lambda: ' '.join(r.choice(cells) for _ in range(r.randrange(5))), 1, 3, 8))


def formats(r):
    """Numbers and texts in the conversions of printf, and as OFMT and CONVFMT say."""
    minus = '-' if GNU else '0 - '
    def cell(r):
        if not GNU:
            x = r.choice([str(r.randrange(-100, 100)), str(r.randrange(-10 ** 14, 10 ** 14)), '%.*f' % (r.randrange(0, 7), r.uniform(-1, 1) * 10 ** r.randrange(0, 9)),
                          repr((r.randrange(0, 2000) * 2 + 1) / 2 ** r.randrange(1, 12)), '0.5', '1.5', '2.5', '99999998.5', '9.999995', '999999.5', '0.00009999995'])
            return x if float(x) != 0 else '0'
        return r.choice([
            lambda: str(r.randrange(-100, 100)), lambda: str(r.randrange(-10 ** 15, 10 ** 15)), lambda: '%.*f' % (r.randrange(0, 9), r.uniform(-1, 1) * 10 ** r.randrange(-6, 12)),
            lambda: repr((r.randrange(0, 2000) * 2 + 1) / 2 ** r.randrange(1, 12)), lambda: repr(10.0 ** r.randrange(-8, 18)), lambda: '%d.%s' % (r.randrange(0, 1000), '9' * r.randrange(1, 12)),
            lambda: '%d.%0*d5' % (r.randrange(0, 1000), r.randrange(1, 8), r.randrange(0, 10)), lambda: repr(r.uniform(-1000, 1000)),
            lambda: r.choice(['0', '0.5', '1.5', '2.5', '-0.5', '99999999', '99999998.5', '100000000', '9.999995', '999999.5', '0.00009999995', '4503599627370495.5', '1e15', '1e-300', '1e300', 'abc'])])()
    def spec():
        c = r.choice('dddiiffffffgggssssGeExXouc')
        flags = r.choice(['', '', '', '-', '0', '-0', '+', ' ']) if c not in 'xXoucs' else r.choice(['', '', '-'])
        width = r.choice(['', '', str(r.randrange(1, 14)), str(r.randrange(1, 70))])
        return '%' + flags + width + (r.choice(['', '.%d' % r.randrange(0, 12), '.2'] + ['.%d' % r.choice([17, 40, 309, 767, 1074, 1100, 1101, 4096, 5000])] * (r.random() < .1)) if c in 'fgGeEs' else '') + c
    def one():
        specs = [spec() for _ in range(r.randint(1, 3))]
        piece = lambda: r.choice(['', '', ' ', ':', '|', '%%', 'a', '12345678', '123456789', '\\t'])
        values = [r.choice(['$1 % 1000 + 1000', 'int($1 % 100) + 200', '65']) if s[-1] in 'xXou' else '65 + NR % 26' if s[-1] == 'c' else r.choice(['$1', '$1', '$1 + 0', '$1 * 2', '-$1', '$1 / 3', 'none', '$1 ""']).replace('-', minus)
                  for s in specs]
        return r.choice(['printf "%s\\n", %s', 'x = sprintf("%s", %s); print x', 'printf "%s\\n", %s > "/dev/stdout"']) % (piece() + ''.join(s + piece() for s in specs), ', '.join(values))
    odd = ['%d', '%05.1f', '%-9.3e|', '%+.2f', '%.3d', '<% .3G>', '%.3x', '%%%.2f%5%', '%.70f', '%a'] if GNU else []
    before = r.choice(['', 'BEGIN { OFMT = "%s"; CONVFMT = "%s" }\n' % (r.choice(['%.2f', '%.6g', '%.3g', '%f', '%.1f', '%.8g', '%.10g', '%.9f', '%6.2f'] + odd), r.choice(['%.6g', '%.2f', '%.3f', '%.4g', '%.12g'] + odd))])
    more = ['print $1 / 3, $1 * 1.1', 'y = $1 / 7 "|"; print y', 'x = $1 / 4; if (x "" != int(x)) c[x]++; print length(c)', '$3 = $1 * 1.1; print', 'print $1, %s$1, $1 + 0' % minus]
    return Case([], before + '{ ', [one() for _ in range(r.randint(1, 4))] + r.sample(more, r.randint(0, 3)), '; ', ' }', lines(r, lambda: cell(r), 5, 60, 200))


def keys(r):
    """Arrays with keys of every length that nearly collide."""
    def base():
        s = ''.join(r.choice(letters) for _ in range(r.choice(EDGES[1:] + [10, 18, 19, 23, 24, 25, 40, r.randrange(1, 100)])))
        return r.choice([s, s, '-' + s, '+' + s, '0' + s])
    def near(s):
        i = r.choice([0, len(s) - 1, len(s) // 2, min(7, len(s) - 1), min(8, len(s) - 1)])
        return r.choice([s[:i] + r.choice('01ab9-') + s[i + 1:], s[:-1] or 'a', s + r.choice('0a1'), s[1:] or '0', s, s])
    letters = r.choice(['ab', '0123456789', '01', 'abcdefghijklmnopqrstuvwxyz:./-', '-0123456789'])
    pool = [base() for _ in range(r.choice([1, 3, 10, 60]))]
    pool += [near(r.choice(pool)) for _ in range(len(pool) * 4)]
    body = r.sample(['c[$1]++', 'c[$2]++', 'd[$2] += NR', 'if ($2 in c) n++', 'if ($1 in d) m++', 'b[$1] = b[$1] $2', 'a[$1] = NR', 'if (!s[$0]++) n++', 'if (NR % 3 == 0) delete c[$2]', 'c[$1 $2]++', 'c[$1 + 0]++',
                     'c[$1, $2]++', 'if (($2, $1) in c) m++', 'x = $1; c[x]++; x = $2; c[x]++', 'c[substr($0, 2, 20)]++', 'k = split($0, q, /[: ]/); for (i = 1; i <= k; i++) c[q[i]]++', 'getline l; c[l]++',
                     'c[toupper($1)]--', '--c[$2]', 'a[$2] = $1', 'a[$1] = a[$2]', 't += c[$1]'], r.randint(1, 6))
    if not GNU:
        body = [x for x in body if '+ 0' not in x] or ['c[$1]++']
    return Case([], '{ ', body, '; ', ' }\nEND { for (i in a) print "a", i, a[i]; for (i in b) print "b", i, b[i]; for (i in c) print "c", i, c[i], (i in d); for (i in d) print "d", i, d[i]; print n + 0, m + 0, t + 0, length(c) }',
                lines(r, lambda: r.choice(pool) + ' ' + r.choice(pool), 3, 30, 400), True)


def regexes(r):
    """Which records and fields match."""
    rules = []
    for i in range(r.randint(1, 14)):
        x = regex(r).replace('/', '\\/')
        rules.append(r.choice(['/%s/ { printf "%d," }', '$1 ~ /%s/ { printf "f%d," }', '$2 !~ /%s/ { printf "g%d," }', '$0 ~ "%s" { printf "d%d," }' if '\\' not in x else '/%s/ { printf "%d," }']) % (x, i))
    return Case([], '', rules, '\n', '\n{ print "" }', lines(r, lambda: text(r), 3, 60, 200))


def substitutions(r):
    """sub, gsub, match and split with one pattern each."""
    def one():
        x = solid(regex(r))
        return r.choice([
            lambda: 't = $0; n = %s(/%s/, "%s", t); print n, t, length(t)' % (r.choice(['sub', 'gsub', 'gsub', 'gsub']), x, replacement(r)),
            lambda: 't = $0; n = %s(/%s/, "%s", t); print n, t, length(t)' % (r.choice(['sub', 'gsub', 'gsub', 'gsub']), x, replacement(r)),
            lambda: 's = $0; n = %s(/%s/, "%s"); print n, $0, $1; $0 = s' % (r.choice(['sub', 'gsub']), x, replacement(r)),
            lambda: 'if (NF > 1) { s = $0; n = %s(/%s/, "%s", $2); print n, $0; $0 = s }' % (r.choice(['sub', 'gsub']), x, replacement(r)),
            lambda: 's = $0; $%d = "%s"; n = %s(/%s/, "%s"); print n, $0, $1, NF; $0 = s' % (r.randint(1, 4), r.choice(['', '', 'a', 'xyz']), r.choice(['sub', 'gsub']), x, replacement(r)),
            lambda: 'n = match($0, /%s/); print n, RSTART, RLENGTH' % x,
            lambda: 'n = split($0, a, /%s/); printf "%%d:", n; for (i = 1; i <= n; i++) printf "<%%s>", a[i]; print ""' % x])()
    return Case([], '{ ', [one() for _ in range(r.randint(1, 10))], '; ', ' }', lines(r, lambda: text(r), 3, 60))


def splitting(r):
    """Texts that are split again and again into the same arrays, with other uses of these between."""
    seps = ['', ', ","', ', ":"', ', " "', ', "\\t"', ', "|"', ', "."', ', ""', ', "ab"', ', /[,:]/', ', /,+/', ', FS']
    source = lambda: r.choice(['$0', '$0', '$0', '$1', '$2', 'a[1]', 'a[2]', 'a[1] "," a[2]', '$0 $0', '""', 'substr($0, 3)', 'NR', '1.5'])
    cut = lambda: 'n = split(%s, %s%s)' % (source(), r.choice('aab'), r.choice(seps[:6] + seps))
    uses = ['print n, a[1], a[n]', 'for (i = 1; i <= n; i++) s = s "<" a[i] ">"; print s; s = ""', 'print length(a), length(b)', 'for (i = 1; i in a; i++) printf "%s;", a[i]; print ""',
            'print (n in a), ((n + 1) in a), (0 in a), ("x" in a)', 'print a[1] + 0, (a[1] < a[2]), (a[1] == "a")', 'm[a[1]]++; print length(m), m[a[1]]', 'print b[1], b[2], length(b)',
            'a[1] = "own " NR', 'a[n + 1] = "more"', 'a["x"] = 1', 'delete a[1]', 'delete a[n]', 'delete a', 'a[2]++', 'a[1] = a[2]', 'sub(/a/, "ZZ", a[1])', 'a[n] = 5', 'delete b',
            'b[a[1]] = a[1]', 'for (j = n; j < n + 9; j++) a[j] = j', '$2 = a[1]', 'k = h($0); print k, a[1]', 'print split($0, a, ","), a[1]']
    fs = separator(r)
    cell = lambda r: r.choice(['a', 'b', '12', '7', 'x', '0.5', ' ', '', ',', ':', '.', '|', 'longer than eight', '-3'])
    body = [x for _ in range(r.randint(1, 5)) for x in (cut(), *r.sample(uses, r.randint(1, 3)))]
    if r.random() < .3:
        r.shuffle(body)
    if r.random() < .3:  # the first use in the text is not a split; for GNU awk the split has to be the first one that runs
        body.insert(0, 'if (NR > 1) print length(a), length(b)')
    return Case(['-F', fs], r.choice(['', 'BEGIN { split("", a); split("", b) }\n']) + 'function h(x) { return split(x, a, ",") }\n{ ', body, '; ', ' }\nEND { print length(a), length(b), length(m) }',
                lines(r, lambda: r.choice([',', ':', fs]).join(cell(r) for _ in range(r.choice([0, 1, 2, 3, 5, 9, 17, 40, 100]))), 3, 20, 60))


def appending(r):
    """Texts that grow in elements and in variables."""
    key = lambda: r.choice(['$1', '$2', '1', '"k"', 'k', 'k "" 1', '$1 $2', '$1, $2', 'NR % 3', 'n + 1', 'length($1)', 'a[1]', 'c[$1]', '(k)', '"1"'])
    piece = lambda: r.choice(['" "', '$1', '$2', '$3', '","', 'NR', 'k', 'x', 'a[1]', '1.5', '1e6', 'n', 'substr($2, 1, 3)', 'toupper($1)', 'length($0)', 'index($0, "a")', 'f(k)', '(NR in a)', '$0', 'b[1]',
                              'length(a)', '"a longer piece of text for this"', '(k " " x)', '(1 < 2)', 'substr(a[1], 1, 5)'])
    pieces = lambda: ' '.join(piece() for _ in range(r.choice([1, 1, 2, 2, 3, 5])))
    def one():
        place, name = '%s[%s]' % (r.choice('aaab'), key()), r.choice('xyk')
        return r.choice([lambda: '%s = %s %s' % (place, place, pieces()), lambda: '%s = %s %s' % (place, place, pieces()), lambda: '%s = %s %s' % (name, name, pieces()),
                         lambda: '%s = %s[%s] %s' % (place, r.choice('ab'), key(), pieces()),
                         lambda: r.choice(['print a[1], a["k"]', 'print a[$1]', 'print length(a), length(b)', 'print x', 'print $1, $2, NF', 'print (a[1] < 5), (a[$1] == $1)', 't += a[1]; print t' if GNU else 'print a[2]',
                                           'delete a[$1]', 'delete a', 'x = ""', 'a[1] = 5', 'a[$1] = $2', 'a[1]++' if GNU else 'a[1] = NR', 'a["k"] += 2' if GNU else 'a["k"] = 2', 'k = $1', 'b[1] = a[1]', 'x = a[$1]', 'sub(/a/, "ZZ", a[1])', 'g(b, 1)'])])()
    cap = 'function cap(i) { if (length(x) > 500) x = ""; if (length(y) > 500) y = ""; if (length(k) > 500) k = ""; for (i in a) if (length(a[i]) > 500) a[i] = ""; for (i in b) if (length(b[i]) > 500) b[i] = "" }\n'
    before = r.choice(['', 'BEGIN { split("", a); split("", b) }\n']) + cap + 'function f(v) { a[1] = a[1] "+"; return v "!" }\nfunction g(z, i) { z[i] = z[i] "+" i; return i }\n{ '
    return Case([], before, ['cap(); ' + one() for _ in range(r.randint(1, 8))], '; ', ' }\nEND { for (i in a) print "a", i, a[i]; for (i in b) print "b", i, b[i]; print x, y, k }', table(r, ' ', word, 3, 20, 60), True)


def searches(r):
    """Rules that few records of a larger input take, because these need a text."""
    texts = ['needle', 'if', 'return', '"name":', 'zq', 'the longest text to look for', 'x', '-->']
    t, u = r.sample(texts, 2)
    plain = lambda s: '/%s/' % s
    def loose(s):  # a pattern without a text that each match has
        return ''.join(x if x in ' "' else r.choice(['[%s%s]' % (x, r.choice('aeqz')) if x != '-' else '[-+]', '(%s|%s)' % (x, r.choice('aeqz')), '[^0-9]', '.', '[a-z:"]' if x not in '->' else '[->]']) for x in s[:r.randint(2, 9)])
    rest = r.random() < .3  # the program sees something of the other records too: their number, or the next one
    def rule(t, u):
        when = r.choice([plain(t), plain(t) + ' && ' + plain(u), plain(t) + ' && $2 > 5', '$1 == "%s"' % t.replace('"', '\\"'), '$2 ~ ' + plain(t), 'NF > 2 && ' + plain(t), '/%s.*%s/' % (t, u), '/^%s/' % t, '/%s$/' % t,
                         '!' + plain(t) + ' && ' + plain(u), plain(t) + ' || ' + plain(u), '/%s|%s/' % (t, u), '/%s/' % loose(t), '/%s|[0-9]%s/' % (loose(t), u), '$1 ~ /%s|%s$/' % (t, loose(u)), '(%s || $2 == "9") && NF' % plain(t)])
        acts = ['print', 'print $1, $NF', 'n++', 'gsub(/[a-e]/, "", $2); print $2', 'gsub(/%s/, "<&>"); print' % t, 's += $2', 'c[$1]++', 'print length($0)']
        acts += ['print NR', 'if ((getline) > 0) print "after:", $0'] * rest
        swap = '%s(%s, %s%s)' % (r.choice(['gsub', 'gsub', 'sub']), r.choice([plain(t), plain(t), '"%s"' % t.replace('"', '\\"'), '/%s[ a-z]*/' % t]), r.choice(['""', '"&"', '"-"', '"%s&"' % u.replace('"', '\\"'), '$1', 'NF']), r.choice(['', '', '', ', $0', ', $2']))
        adds = ['n += ' + swap, 'n += ' + swap, 'n -= ' + swap, swap, 'if (%s) k++' % swap, 'if (%s) print' % plain(t), 'if (%s) n++' % when, 'if (%s) print; else k++' % plain(t), 'm += ' + swap]
        if adding:
            return r.choice(['', '', '', when + ' ', 'NF ']) + '{ ' + '; '.join(r.sample(adds, r.choice([1, 1, 1, 2]))) + r.choice([''] * 6 + ['; n = n ""', '; if (n > 9) n = "x"', '; print n']) + ' }'
        return when + ' { ' + '; '.join(r.sample(acts, r.randint(1, 3))) + ' }'
    adding = r.random() < .4
    rules = [rule(*r.choice([(t, u), (u, t)])) for _ in range(r.choice([1, 1, 1, 2, 3]))]
    if r.random() < .4:  # and the others are printed as they are, or almost
        prints = ['1', '{ print }', '{ print $0 }', '{ gsub(%s, "<&>"); print }' % plain(t), '{ sub(%s, ""); print }' % plain(t), '{ sub(%s, "Z", $2); print }' % plain(t), '{ if (%s) { print "-"; next } print }' % plain(t)]
        prints = r.choice([prints] * 5 + [['NF', '{ print $1 }', '{ print; print }', '{ print "" }', '!%s' % plain(t), '0', '{ print $0, 1 }', '{ printf $0 }', '{ print > "/dev/stdout" }', '{ $1 = $1; print }', '{ print; n += NF }']])
        few = [plain(t) + r.choice([' { $2 = "x" }', ' { next }', ' { print "found" }', ' { if (n++ > 3) exit }', ' { k++; print; next }', '', ' { $0 = "a needle" }', ' { ORS = "+\\n" }', ' { n = n "" }', ' { printf "no end" }', ' { nextfile }' * GNU])]
        rules = r.choice([[], few, few, rules, rules]) + [r.choice(prints)] + r.choice([[], [], [], few])
    filler = [' '.join(r.choice(['a', 'bc', 'def', 'nee', 'dle', 'i', 'f', '12', '7', 'some words', '=', '"name"', 'ret urn']) for _ in range(r.randrange(12))) for _ in range(20)]
    hits = [' '.join(r.sample([t, u, t + ' ' + u, 'a' + t + 'b', '9', 'word', t.upper()], r.randint(1, 4))) for _ in range(8)]
    out, rare = [], r.choice([.5, .05, .005, .0005])
    for _ in range(r.choice([5, 60, 600, 6000] + [20000] * adding)):
        out += [r.choice(hits)] if r.random() < rare else [r.choice(filler)] * r.choice([1, 1, 3, 20])
    first = r.choice(['', 'BEGIN { n = 0 }\n', 'BEGIN { n = m = 0 }\n', 'BEGIN { n = "007" }\n', 'BEGIN { n = -0 }\n', 'BEGIN { n = 1.5 }\n', 'function f() { n = "f" }\nBEGIN { n = 1 }\n']) if adding else ''
    first += r.choice([''] * 9 + ['BEGIN { ORS = "" }\n', 'BEGIN { ORS = ";" }\n', 'BEGIN { RS = ORS = " " }\n', 'BEGIN { RS = " " }\n'])
    return Case(r.choice([[], [], ['-v', 'n=007']]) if adding else [], first, rules, '\n', '\nEND { print n, s, length(c)%s }' % r.choice(['', ', NR', ', $0'] if rest else ['']), '\n'.join(out) + r.choice(['\n', '\n', '']))


def counting(r):
    """Programs that look at no record but the last, or at none; record separators; inputs of several buffers."""
    after = r.choice(['END { print NR, FNR, NF, $0 }', 'BEGIN { NR = 5 }\nEND { print NR, FNR; print $1, $NF }', 'BEGIN { NR = -%d }\nNR %% 2 == 0 { s = s NR ";" }\nEND { print NR, FNR, substr(s, 1, 99) }' % r.choice([1, 2, 7, 30]), 'END { print NR; getline; print NR, $0 }', 'BEGIN { RS = "%s" }\nEND { print NR, NF, $2 }' % r.choice([';', 'a', '\\n', '', ' ']),
                      'BEGIN { getline; print }\nEND { print NR, $0 }', 'BEGIN { FS = "," }\nEND { print NR, $2 }', 'function f() { return NR }\nEND { print f(), $1 }', '{ n++ }\nEND { print n, NR, $1 }',
                      'NR % 1000 == 1\nEND { print NR }', '{ w += NF; c += length($0) + 1 }\nEND { print NR, w, c }', 'length($0) > m { m = length($0); at = NR }\nEND { print m, at }'])
    n, out, size, longest = r.choice([0, 1, 50, 63, 64, 65, 1000, 30000, 524288, 600000, 1500000]), [], 0, r.choice([1, 5, 40, 63, 64, 200, 5000, 700000])
    while size < n:
        line = (r.choice(['a', 'b c', 'x,y', ';']) * r.randrange(0, longest // 2 + 1))[:n] + r.choice(['\n'] * 6 + ['\n\n', '\n\n\n\n', ';'])
        times = r.choice([1, 1, 2, 9]) if len(line) < 5000 else 1
        out.append(line * times)
        size += len(line) * times
    data = ''.join(out)
    return Case(r.choice([[], [], ['-F,'], ['-v', 'RS=;']]), '', [], '', after, data if r.random() < .7 else data.rstrip('\n'))


def separators(r):
    """Fields between texts, bytes of a set and runs of such bytes, that lie across the borders of blocks of 64 bytes."""
    fs = r.choice([', ', ', ', '::', '=>', '-->', 'abab', 'a||a', '\\t\\t', '\\|', '\\.', '12345678', '123456789', '[,;]', '[a-c]', '[^x,;]', '[,\\n]', '[ \\n]+', '[,;]+', ' +', '[ \\t]+', '[0-9]+', '[^x,;]+', ',+', '[][ ":]+',
                   '[aceg-ik-mo-qsu-wy0246 ]+', '(,|;)', ',|;;', ', *', '^,', ',$'])
    end = r.choice(['\\n'] * 5 + [';', ',', 'a', ' ', ''] + [c for c in fs if c not in '\\[]^$()*+']) or ''
    parts = {'\\t\\t': '\t', '\\|': '|', '\\.': '.'}.get(fs, fs.strip('[]+^$()*\\') if fs[0] in '[(^' else fs) or ','
    noise = r.choice([.02, .1, .1, .4])
    def cell(r):
        n = r.choice([0, 1, 1, 2, 3, 5, 8, r.choice(EDGES), r.randrange(70)])
        return ''.join(r.choice(parts) if r.random() < noise else r.choice('xyz') for _ in range(n))
    between = r.choice([parts, parts, parts * 2, parts[0], parts[-1], ', ', ' '])
    use = lambda: r.choice(['print $%d' % r.choice([1, 2, 3, 5, 9]), 'print NF', 'print $NF', 'print $1 "<" $2 ">"', 'print $%d, $%d' % (r.randint(1, 4), r.randint(1, 12)), 'n += NF', 'for (i = 1; i <= NF; i++) printf "%s|", $i; print ""',
                            'if ($2 != "") print $4', '$2 = "new"; print', 'if (NR % 5 == 0) print $7', 'if ((getline t) > 0) print t, $2', 'if ((getline) > 0) print $3', 'k = split($0, p, FS); print k, p[2]', '$0 = $2 $1; print $1, NF',
                            'if (NR == 7) FS = "%s"' % r.choice([',', ' ', ', ', '[,;]+']), 'if (NR == 9) RS = "%s"' % r.choice([';', ',', '\\n', 'xy']), 'print length($3), length', 'if (/yy/) next', 'print ($1 ~ /x/), $3'])
    data = ''.join(between.join(cell(r) for _ in range(r.choice([0, 1, 2, 3, 5, 12, 40]))) + r.choice(['\n'] * 9 + ['\n\n', ';', ',']) for _ in range(r.choice([3, 20, 60])))
    return Case(['-F', fs] if r.random() < .7 else ['-v', 'FS=' + fs], r.choice(['', 'BEGIN { RS = "%s" }\n' % end]) + '{ ', [use() for _ in range(r.randint(1, 4))], '; ', ' }\nEND { print NR, n, $2 }', data)


def tallies(r):
    """Substitutions of which often nobody sees the text, so that they need only count, and where something does see it.
    Rules that do the same with several records at once, or almost."""
    regexes = r.choice([1, 2]) * ['the', 'x', 'a', 'aa', 'abc', '[a-c]', '[a-c]+', '[^a-c\\n]+', 'a|the', 't[a-h]e'] + ['the', 'aa', 'aba', 'abab', 'abc', 'x', 'a', ';', '12345678', '123456789', '[a-c]', '[a-c]+', '[^a-c]', '[^a-c\\n]', '[^a-c;\\n]+', '[^a-c]+', '[ab]c', '[a-c]*', 'a|the', '^a', 'a$', '^the', 'c+', '.', '[ ;]+', '\\n', '[\\n]',
               't.e', '[02468acegikmoqsuw]', '[02468acegikmoqsuw]+', '(ab)+', '$', '', 'x*', '(ab|a)*', 'c?', '^', '^a', 'a$']
    def swap(target=''):
        x = r.choice(regexes)
        return '%s(%s, %s%s)' % (r.choice(['gsub', 'gsub', 'gsub', 'sub']), r.choice(['/%s/' % x] * 5 + ['"%s"' % x]), r.choice(['""'] * 4 + ['"&"', '"-"', '"a longer text&"', 'n', 'x++', '$1', 'f()']), target or r.choice([''] * 6 + [', $0', ', v']))
    simple = lambda: r.choice(['n += %s', 'n += %s', 'n += %s', 'm += %s', 'n -= %s', 'n = %s', 'NR += %s', 's = s %s', '%s', 'c[NR %% 3] += %s', 'n += 2 * %s', 'n = n + %s', 'n = m + %s', 'n = 5 + %s']) % swap()
    def other():
        return r.choice([simple, simple,
                         lambda: 'if (%s) k++' % swap(), lambda: 'if (%s) print' % swap(), lambda: 'for (i = 0; i < 2; i++) n += ' + swap(),
                         lambda: 'k += length($0)', lambda: 'k += NF', lambda: 'w = $1', lambda: 'print $2', lambda: 'k++', lambda: 'v = "a the"', lambda: 'v = $0', lambda: 'f()', lambda: 'if (NR %% %d == 0) print n' % r.choice([3, 50]),
                         lambda: 'if (/a/) next', lambda: 'if (n > %d) exit' % r.choice([5, 500]), lambda: 'if ((getline) > 0) ' + simple(), lambda: 'if ((getline t) > 0) k++', lambda: 'n = n ""', lambda: '$0 = "the " NR', lambda: '$2 = "a"',
                         lambda: 'RS = "%s"' % r.choice([';', 'a', '\\n'])])()
    rule = lambda: r.choice(['', '', '', '', '/a/ ', 'NR > 3 ', '%s ' % swap(), 'NF ']) + '{ ' + '; '.join(other() for _ in range(r.randint(1, 3))) + ' }'
    plain = lambda: r.choice(['gsub(/%s/, %s)' % (r.choice(regexes), r.choice(['""', '"&"', '"a"', '"<&>"', '"a longer text"', '"\\n"', '";"', '"aa&aa&aa"', 'n'])), 'print', 'print', 'print $0', 'n += gsub(/%s/, "a")' % r.choice(regexes), simple()])
    many = r.random()
    if many < .6:  # often the same statements for every record
        rules = ['{ %s }' % simple()] if many < .2 else ['{ ' + '; '.join(plain() for _ in range(r.randint(1, 3))) + ' }' for _ in range(r.choice([1, 1, 2]))] + r.choice([[], [], ['1'], ['0'], ['NF'], ['""'], ['"a"'], ['-0']])
    else:
        rules = [rule() for _ in range(r.choice([1, 1, 2, 3]))]
    first = 'function f() { return %s }\n' % r.choice(['"f"', '$0', 'NF', '++y']) * ('f()' in ''.join(rules)) + r.choice(['', '', 'BEGIN { n = 0 }\n', 'BEGIN { n = -0 }\n', 'BEGIN { getline }\n', 'BEGIN { getline s; n = 0 }\n', 'BEGIN { n = 0.1 }\n', 'BEGIN { n = 1e15 }\n', 'BEGIN { n = 2 ^ 53 - 3 }\n', 'BEGIN { n = "7x" }\n', 'BEGIN { n = -5 }\n', 'BEGIN { getline }\n'])
    first += r.choice([''] * 5 + ['BEGIN { RS = "%s" }\n' % c for c in (';', ' ', '', 'a')]) + r.choice([''] * 5 + ['BEGIN { ORS = "%s" }\n' % c for c in (';', '', '--', 'a')] + ['BEGIN { ORS = RS }\n'])
    word = lambda: r.choice(['a', 'aa', 'aaa', 'aba', 'ababa', 'abc', 'the', 'then', 'xyz', '12345678', '1234567890', ';', ' ', ' ', ' ', 'c', '-', 'x' * r.randrange(70)])
    data = ''.join(''.join(word() for _ in range(r.randrange(12))) + r.choice(['\n'] * 6 + ['\n\n', ';']) for _ in range(r.choice([1, 5, 40, 400]))) * r.choice([1, 1, 1, 9, 50])
    if r.random() < .05:
        data += word() * 40000 + '\nthe\n'
    if r.random() < .3 and '()' not in ''.join(rules):  # few records that do anything among many that do not; f() may put all of a long one in many places
        data = 'no word\n' * r.choice([1, 2000]) + data[:300] + '\n' + 'no word\n' * r.choice([0, 1, 4000])
    return Case(r.choice([[], [], [], ['-v', 'n=3']]), first, rules, '\n', '\nEND { printf "%%.17g %%s %%s %%s %%d\\n", n, m, k, s, %s }' % r.choice(['NR', 'NR', 'FNR', '0', 'c[0]', 'length($0)', 'NF']), data if r.random() < .6 else data.rstrip('\n'))


def commands(r):
    """Pipes to and from commands, and system(). What is written to goes to commands that say nothing before the end
    of their input, since it is chance which of two that run at once is first. The output is short, because it goes
    out in parts when it does not fit the buffer, and these differ in size. Commands that are read write once, since
    a second time can be too late if the pipe is closed after the first line."""
    status = lambda: r.choice(['0', '1', '3', '42', '127', '255'])
    sinks = r.sample(['sort', 'sort -r', 'sort -n', 'tail -n 2', "sed -n '$p'", 'cat > /dev/null; exit ' + status(), 'cat > /dev/null; echo end; exit ' + status(), 'sort | uniq -c | sort -rn | tail -n 3'], r.randint(1, 3))
    sources = r.sample(['echo one', "printf 'a b\\\\nc d e\\\\n'", "printf '5\\\\n6\\\\n'; exit " + status(), 'exit ' + status(), "echo ' x  y '", 'printf last', "printf '\\\\n\\\\nq r\\\\n'", 'yes | head -n 40'], 2)
    sink, source = lambda: '"%s"' % r.choice(sinks), lambda: r.choice(['"%s"' % r.choice(sources), '"%s"' % r.choice(sources), '("echo " NR " " %s)' % r.choice(['NF', 'n', '"x"'])])
    value = lambda: r.choice(['$1', '$2', '$0', 'NR', 'n', 'v', '"text"', 'length($0)', '$1 " " NR', 'k'])
    result = (lambda c: 'print "r", %s' % c) if GNU else (lambda c: c)  # the BSD awk of 2020 says 0 for any status
    def one():
        return r.choice([
            lambda: 'print %s | %s' % (', '.join(value() for _ in range(r.choice([1, 1, 2]))), sink()),
            lambda: 'print %s | %s' % (value(), sink()),
            lambda: 'printf "%%s-%%d\\n", %s, %s | %s' % (value(), value(), sink()),
            lambda: result('close(%s)' % sink()),
            lambda: 'n = close(%s)' % r.choice([sink(), source()]) if GNU else 'close(%s)' % source(),
            lambda: 'print %s; printf "%%s;", %s' % (value(), value()),
            lambda: 'print %s > "/dev/stdout"' % value(),
            lambda: result('system("%s")' % r.choice(['echo s1; exit ' + status(), 'exit ' + status(), 'echo s2', ''])),
            lambda: 'k = (%s | getline v); print k, v, NR' % source(),
            lambda: 'k = (%s | getline); print k, $0, $1, NF, NR' % source(),
            lambda: 'while (("%s" | getline v) > 0) n++; close(%s); print n' % (r.choice(sources), source()),
            lambda: 'c = %s; if (NF > 1 && (c | getline $2) > 0) print; close(c)' % source(),
            lambda: 'fflush()' if r.random() < .5 or not GNU else 'fflush(%s)' % sink(),
            lambda: 'if (NR == %d) exit %s' % (r.randrange(1, 9), status()),
            lambda: 'f(%s, %s)' % (value(), sink()),
        ])()
    before = 'function f(s, c) { print s | c; %s }\n' % r.choice(['close(c)', '"echo f" | getline s; print s', 'n++']) + r.choice(['', '', 'BEGIN { RS = "" }\n', 'BEGIN { ORS = "|\\n"; OFS = "-" }\n', 'BEGIN { "echo 1 2" | getline; print $2 }\n']) + '{ '
    end = r.choice(['print "end"', 'print "end"; close(%s); print "more"' % sink(), 'print "end"; print "z" | %s' % sink(), 'print | %s; exit %s' % (sink(), status())])
    return Case([], before, [one() for _ in range(r.randint(1, 6))], '; ', ' }\nEND { ' + end + ' }', table(r, ' ', word, 1, 2, 4, 9))


def characters(r):
    """Whatever counts characters or changes their case, on texts around the sizes of blocks, some with broken bytes."""
    few = r.choice(['abcXYZ 019', 'ab', 'é', 'éÈaB ', 'жШяЁ ', '日本語 ', '𝄞😀a', 'ßſıİǆǅǄ', 'ΣσςαΆ', 'e\u0301o\u0308 n\u0303', 'ȺⱥꭰᏸẞK Å', OTHERS, OTHERS + 'abc ', '\u00a0\u3000\u2028 \t', '𐐷𐐏𞤢𞤀'])
    bad = r.choice(['', '', '', '\udcff', '\udcc3', '\udca9', '\udce2\udc82', '\udcf0\udc9d\udc84', '\udcc0\udc80', '\udcf8\udc88\udc80\udc80\udc80', '\udce9'])
    def line():
        n = r.choice(EDGES + [5, 20, 100, 200])
        if r.random() < .4:  # one other character at an edge
            t = 'x' * n + r.choice(few) + 'y' * r.choice(EDGES)
        else:
            t = ''.join(r.choice(few) for _ in range(min(n, 80)))
        for _ in range(r.randrange(3) if bad else 0):
            i = r.randrange(len(t) + 1)
            t = t[:i] + bad + t[i:]
        return t
    source = lambda: r.choice(['$0', '$0', '$0', '$1', '$2', 'x', '$0 $1', 'substr($0, 2)', 'toupper($0)', 'NR', '"%s"' % r.choice(few), '"a%sb"' % r.choice(few)])
    place = lambda: r.choice(['1', '2', '0', '-1', '3', '1.5', '7', '8', '9', '16', '63', '64', '65', 'NR', 'length($0)', 'length($0) - 1', 'length($0) / 2', 'n', '1e9'])
    c = lambda: r.choice(few)
    def one():
        return r.choice([
            lambda: 'print length(%s)' % source(),
            lambda: 'n = length; print n, length($1), length(x)',
            lambda: 'x = substr(%s, %s); print x' % (source(), place()),
            lambda: 'x = substr(%s, %s, %s); print x, length(x)' % (source(), place(), place()),
            lambda: 'print index(%s, %s)' % (source(), r.choice(['"%s"' % c(), '"%s%s"' % (c(), c()), '"y"', '""', *([] if bad else ['$2', 'substr($0, 5, 2)'])])),
            lambda: 'print %s(%s)' % (r.choice(['toupper', 'tolower']), source()),
            lambda: 'print match(%s, /%s/), RSTART, RLENGTH; print substr($0, RSTART, RLENGTH)' % (source(), r.choice([c() + '+', '[^%s]+' % c(), '.$', '^..', '[[:upper:]]', '[[:space:]]+', '\\w+', '\\W', '\\y.', '%s|y' % c()])),
            lambda: 'k = split(%s, a, ""); printf "%%d", k; for (i = 1; i <= k; i++) printf " %%s", a[i]; print ""' % source(),
            lambda: 'k = split(%s, a, %s); print k, a[1], a[k]' % (source(), r.choice(['"%s"' % c(), '/%s/' % c(), '/[%s,]/' % c(), '/[^%s]/' % c(), '" "'])),
            lambda: 'printf "%%%s%ss|\\n", %s' % (r.choice(['', '-']), r.choice(['1', '3', '10', '70', '.1', '.3', '5.2', '.0', '80.64', ''] if not bad else ['', '.0']), source()),
            lambda: 'printf "%%c%%%dc|%%-3c|\\n", %s, %s, "%s"' % (r.randrange(1, 5), r.choice(['233', '8364', '256', '65 + NR', '127', '128', '55295', '57344', '119070', '1114111']), source() + ' "z"', c()),
            lambda: 'y = $0; k = %s(/%s/, "<&>", y); print k, y' % (r.choice(['sub', 'gsub', 'gsub']), r.choice([c(), '.', '[^%s]' % c(), '[[:alpha:]]+', '[[:lower:]]', '\\s', '[%sx]+' % c(), '%s.' % c(), '\\<', '[[:punct:]]', '..'])),
            lambda: 'print (%s < %s), (%s == $0), (x ~ /%s/), ($0 ~ x)' % (source(), source(), source(), c()) if not set(few) & set('\\[') else 'print',
            lambda: '$2 = %s; print; print NF' % source(),
            lambda: 'm[%s]++; print length(m), m[$1]' % source(),
        ])()
    before = r.choice(['', '', 'BEGIN { FS = "" }\n', 'BEGIN { FS = "%s" }\n' % c(), 'BEGIN { FS = "[%s]" }\n' % c(), 'BEGIN { RS = "%s" }\n' % c(), 'BEGIN { RS = "[%sy]|\\n" }\n' % c()]).replace('" "', '","')
    return Case([], before + '{ ', [one() for _ in range(r.randint(1, 6))], '; ', ' }', lines(r, line, 1, 2, 5, 20), False, 'C' if r.random() < .15 else 'C.UTF-8')


def ignoring(r):
    """Programs of the other kinds that ignore case, always or for some records, with letters of the input in the other case."""
    case = r.choice([record, regexes, substitutions, splitting, appending, searches] + [fields, comparisons, keys, separators, tallies] * (not SWAPS))(r)
    if SWAPS:  # see above: no order of texts
        case = everywhere(lambda t: re.sub(r' (?:<|[<>]=|>(?= [$\d])) ', ' == ', t))(case)
        # Nor ranges that run backwards in upper case. fawk finds them when IGNORECASE is set, GNU awk not before they are used.
        upper = lambda x: x.upper() if len(x.upper()) == 1 else x
        case = everywhere(lambda t: re.sub(r'([^\x00-\x7f])-(.)|(.)-([^\x00-\x7f])', lambda m: m[0] if upper(m[0][0]) <= upper(m[0][2]) else m[0][0], t, flags=re.S))(case)
    often = r.choice([.03, .3, .5])
    data = ''.join(x.swapcase() if x.isascii() and r.random() < often else x for x in case.data)
    options, rule = r.choice([(['-v', 'IGNORECASE=1'], ''), ([], 'BEGIN { IGNORECASE = 1 }\n'), ([], 'BEGIN { IGNORECASE = 1 }\n'), ([], '{ IGNORECASE = NR % 2 }\n'), ([], 'NR == 5 { IGNORECASE = !IGNORECASE }\n'),
                              (['-v', 'IGNORECASE=1'], 'NR == 5 { IGNORECASE = 0 }\n'), (['-v', 'IGNORECASE=0'], '')])
    return case._replace(options=[*options, *case.options], before=rule + case.before, data=data)


def files(r):
    """Several files, rules that run before and after each, and what GNU awk says about them: RT, ERRNO and ARGIND."""
    separator = r.choice(['\\n', '\\n', '\\n', '', ' ', 'a', '[ab]+', '\\n+', '1|\\n'])
    names = ['key1.txt', 'half.txt', 'none.txt', 'key1.txt', 'half.txt']
    rt = 'RT' if separator else '(RT "")'
    value = lambda: r.choice(['$0', '$1', '$2', 'NF', 'NR', 'FNR', 'FILENAME', 'ARGIND', rt, 'length(RT)', 'ERRNO', 'n', 'v', '(RT == "\\n")', '(NR > 3)', '(RT < 5)', 'a[ARGIND]', 'length(s)', '"t"'])
    def some():
        name = r.choice(names + ['nothing', 'place', 'half.txt/x'])
        return r.choice([
            lambda: 'print ' + ', '.join(value() for _ in range(r.randint(1, 4))),
            lambda: 'print ' + ', '.join(value() for _ in range(r.randint(1, 4))),
            lambda: 'printf "%%s;", %s' % value(),
            lambda: 'v = ' + value(),
            lambda: 's = s ' + value(),
            lambda: 'a[%s]++' % r.choice(['ARGIND', 'FILENAME', rt]),
            lambda: 'n = n + ' + r.choice(['1', 'FNR', 'ARGIND', 'length(RT)', 'f(NR)']),
            lambda: 'print f(%s)' % value(),
            lambda: 'k = (getline v < "%s"); print k, v, ERRNO, RT' % name,
            lambda: 'k = ("printf \'a b\\\\nc\'" | getline); print k, $0, RT, NR',
            lambda: 'print close("%s"), ERRNO' % name,
            lambda: '$%d = %s' % (r.randint(1, 3), value()),
            lambda: '$0 = %s "a b c"' % r.choice(['', 'FILENAME " "', 'n']),
            lambda: r.choice(['ERRNO = "e"', 'ARGIND += 10', 'FILENAME = "o"'] + ['RT = "+" RT', 'RT = 5'] * (separator != '')),
            lambda: 'if (%s) %s' % (r.choice(['ARGIND % 2', 'FNR == 1', 'NR == 4', 'RT', 'ERRNO', 'n > 9']), r.choice(['print "i", FILENAME', 'n = 0', 's = ""', 'exit 3', 'exit'] if r.random() < .3 else ['print "i", FILENAME', 'v = "w"'])),
        ])()
    def reading():
        return r.choice([lambda: 'getline', lambda: 'getline v', lambda: 'k = getline; print k, $0, FILENAME, FNR', lambda: 'k = (getline v); print k, v, FILENAME', lambda: 'print g("" %s)' % value(),
                         lambda: 'print n + getline + n, n', lambda: 'x = v (getline v) v; print x', lambda: 'if (NR %% 5 == %d) while ((getline v) > 0) n++' % r.randrange(5), lambda: 'if (FNR == %d) nextfile' % r.randint(1, 3),
                         lambda: 'if (NR %% 4 == %d) next' % r.randrange(4)])()
    several = lambda make, most: '; '.join(make() for _ in range(r.randint(1, most)))
    operands = [r.choice(names) for _ in range(r.randint(0, 4))]
    operands.insert(r.randint(0, len(operands)), '-')
    guard = ''
    if r.random() < .4:  # Without this rule a file that cannot be read ends the program, and a directory gives a warning.
        operands.insert(r.randint(0, len(operands)), r.choice(['nothing', 'place', 'half.txt/x']))
        guard = 'BEGINFILE { if (ERRNO) { %s; nextfile } }\n' % r.choice(['print FILENAME, ERRNO, ARGIND', 'n++', 'print NR, FNR, NF, $0, RT'])
    if r.random() < .3:
        operands.insert(r.randint(0, len(operands)), r.choice(['v=7', 'n=3', '', 'RS=a', 'FS=1', 'ERRNO=q'] + ['RT=2'] * (separator != '')))
    rules = []
    for _ in range(r.randint(1, 6)):
        rules.append(r.choice([
            lambda: '%s{ %s }' % (r.choice(['', '', 'FNR == 1 ', 'NR % 3 == 1 ', '/a/ ', 'ARGIND > 1 ', 'FNR == 1, /1/ ']), several(lambda: some() if r.random() < .6 else reading(), 3)),
            lambda: '%s{ %s }' % (r.choice(['', '', 'FNR == 1 ', 'NR % 3 == 1 ', '/a/ ', 'ARGIND > 1 ', 'FNR == 1, /1/ ']), several(lambda: some() if r.random() < .6 else reading(), 3)),
            lambda: 'BEGINFILE { %s }' % several(some, 3),
            lambda: 'BEGINFILE { %s }' % r.choice(['FS = ARGIND % 2 ? "1" : " "', 'if (ARGIND == 2) nextfile', 'RS = ARGIND % 2 ? "\\n" : "[ab]"', 'delete a', 's = ""', 'n = f(n)']),
            lambda: 'ENDFILE { %s }' % several(some, 3),
            lambda: 'ENDFILE { %s }' % r.choice(['FNR = 0', 'NR += 100', 'print FILENAME, FNR', 'n = f(NR)', 's = s "|"']),
            lambda: 'BEGIN { %s }' % (several(some, 2) if r.random() < .6 else reading()),
        ])())
    before = 'function f(x, y) { y = x; %s; return y "/" x }\nfunction g(x, y) { y = x; getline; return y $0 x }\n' % r.choice(['n++', 'v = x', 'if (n < 3) { n++; y = f(x + 1) y }', 's = s x'])
    return Case(['-v', 'RS=' + separator], before + guard, rules, '\n', '\nEND { print NR, FNR, NF, ARGIND, FILENAME, n, v; print length(s), length(a), "[" RT "]", ERRNO }',
                table(r, ' ', word, 0, 1, 3, 9, 40), operands=tuple(operands))


KINDS = [fields, record, numbers, comparisons, printing, formats, keys, regexes, substitutions, splitting, appending, searches, counting, separators, tallies, commands, characters, ignoring, files]


WITH_OTHERS = [record, regexes, substitutions, splitting, appending, searches, keys, ignoring]


# ----------------------------------------------------------------------------------------------
# Running and judging
# ----------------------------------------------------------------------------------------------

INFINITY = re.compile(rb'[+-](?:inf|nan)')


def only_gnu(case):
    """True if no other awk can say what is right: the case has to be the same without the reason then."""
    return any(re.search(r'IGNORECASE|\b(?:RT|ERRNO|ARGIND|BEGINFILE|ENDFILE)\b', x) for x in arguments(case))


def lost_infinity(want, got):
    """The third rule above."""
    lines, others = got.split(b'\n'), want.split(b'\n')
    return len(lines) == len(others) and all(x == y or INFINITY.search(x) and len(x) == len(y) and y.startswith(INFINITY.sub(b'', x)) for x, y in zip(lines, others))


# An element, and what may stand before it and cannot be one or has to stay one.
ELEMENT = re.compile(r'"(?:\\.|[^"\\])*"|(?<=[(,~{;&|!])\s*/(?:\\.|\[\^?\]?[^]\n]*\]|[^/\\\n])+/|(?<![\w"])(?P<array>[a-z]\w*)\[(?P<index>[^][]*)\](?!\s*(?:\+\+|--|(?:[-+*/%^]|)=(?!=)))')
PLACE = re.compile(r'(?:\+\+|--|\bdelete|\bgetline|\bg?sub\([^;\n]*,)\s*$')


def valued_elements(text):
    """The program, in which each element without a value gets the value "" just before it is used."""
    def value(g):
        return g[0] if not g['array'] or PLACE.search(text, 0, g.start()) else f'valued_({g["array"]}, {g["index"]})'
    return ELEMENT.sub(value, text) + '\nfunction valued_(x, i) { if (x[i] == 0 && x[i] == "") x[i] = ""; return x[i] }'


def made_elements(text):
    """The program, in which sub() and gsub() find an element that does not exist with the value ""."""
    return re.sub(r'(\bg?sub\([^;\n]*?, *)("(?:\\.|[^"\\])*"|\$?\w+(?:\+\+)?)(, *(\w+)\[([^][]*)\] *\))', r'\1made_(\4, \5) \2\3', text) \
        + '\nfunction made_(x, i) { if (x[i] == 0 && x[i] == "") x[i] = ""; return "" }'


def made_fields(text):
    """The program, in which sub() and gsub() find a field that does not exist with the value ""."""
    return re.sub(r'(\bg?sub\([^;\n]*?, *)("(?:\\.|[^"\\])*"|\$?\w+(?:\+\+)?)(, *\$(\w+|\([^()]*\)) *\))', r'\1made_(\4) \2\3', text) \
        + '\nfunction made_(i) { if (i > NF) $i = ""; return "" }'


def split_records(text):
    """The program, in which a record is split into fields before RS changes."""
    return re.sub(r'\bRS = ', 'RS = split_(NF) ', text) + '\nfunction split_(n) { return "" }'


def copied_fields(text):
    """The program, in which functions get a copy of a field."""
    names = '|'.join(re.findall(r'\bfunction (\w+)\(', text))
    return re.sub(r'(?<!function )\b(?:%s)\([^()]*\)' % names, lambda g: re.sub(r'\$\w+', r'copy_(\g<0>)', g[0]), text) + '\nfunction copy_(s) { return s "" }'


def everywhere(change, data=False):
    """The same change to all of a case's program, and to its input."""
    def changed(case):
        return case._replace(options=[change(x) for x in case.options], before=change(case.before), body=[change(x) for x in case.body], after=change(case.after), data=change(case.data) if data else case.data)
    return changed


# What an awk of the BSDs, as macOS has one, may have wrong, and what the cases have in place of it then: the reason, a
# program with its input that shows it, what comes out if the awk has it right, and the change to a case. Only what the
# deciding awk of this host has wrong is left out.
FAULTS = [
    ('at the end of the input "getline x" changes x', ['{ getline x; print x }'], 'a\nb\nc\n', b'b\nb\n',
     everywhere(lambda t: re.sub(r'(?<![(|] )(?<![(|])\bgetline ([a-z])\b', r'if ((getline getl) > 0) \1 = getl', t))),
    ('0x10 is 16', ['{ print $1 + 0 }'], '0x10\n', b'0\n', everywhere(lambda t: t.replace('0x', '1x'), data=True)),
    ('-0 is 0', ['BEGIN { n = -0; printf "%.17g\\n", n }'], '', b'-0\n', everywhere(lambda t: re.sub(r'\bint\(', '0 + int(', re.sub(r'(= |^)-0\b', r'\g<1>0', t)))),
    ('split() at a single character splits at the ends of lines too', ['BEGIN { print split("a\\nb", p, "|") }'], '', b'1\n', everywhere(lambda t: t.replace('split($0, p, FS)', 'gsub(/\\n/, "_"); k = split($0, p, FS)').replace('k = gsub', 'gsub'))),
    ('getline at the end of the input has the record as it was read again', ['{ $2 = "x"; getline; print }'], 'a b\n', b'a x\n', everywhere(lambda t: re.sub(r'(?<!\| )\bgetline(?= *(?:[;})]|$))', 'getline getl', t))),
    ('NF = NF does not put $0 together', ['{ OFS = "-"; NF = NF; print }'], 'a b\n', b'a-b\n', everywhere(lambda t: re.sub(r'\bNF = NF\b(?! \+)', '$1 = $1', t))),
    ('a[1] f() has the a[1] that f() leaves', ['function f() { a[1] = a[1] "+"; return "!" } BEGIN { print a[1] f() }'], '', b'!\n', everywhere(lambda t: t.replace('a[1] = a[1] "+"; return', 'return'))),
    ('END has the last record as it was read, not as a rule left it', ['{ $0 = "b"; $1 = "c" } END { print; print $1 }'], 'a\n', b'c\nc\n', everywhere(lambda t: t.replace('END { ', 'END { $0 = "a b c d"; '))),
    ('END has no fields if a rule has set RS to a regex', ['NR == 1 { RS = "xy" } END { print $2 }'], 'a b\nc d\n', b'd\n', everywhere(lambda t: t.replace('RS = "xy"', 'RS = "x"'))),
    ('empty lines after the last paragraph are records if a rule has set RS to the end of a line', ['BEGIN { RS = "" } { RS = "\\n" } END { print NR }'], 'a\n\n\n', b'1\n',
     everywhere(lambda t: t.replace('if (NR == 9) RS = "\\n"', 'if (NR == 9) sep = "\\n"'))),
    ('FS that a rule sets splits the present record already', ['{ FS = ","; print $1 }'], 'a,b c\n', b'a,b\n', everywhere(lambda t: t.replace('if (NR == 7) FS = ', 'if (NR == 7) sep = '))),
    ('"" is in "" at 0, not at 1', ['BEGIN { print index("", "") }'], '', b'1\n', everywhere(lambda t: re.sub(r'\bindex\((?!f?\()((?:[^(),"]|"[^"]*"|\([^()]*\))*), ', r'index(\1 "+", ', t))),
]

# Kinds of programs that say nothing if an awk of the BSDs decides.
NOT_BSD = {
    characters: 'the awk of macOS (version 20200816) counts bytes in length() and substr() in UTF-8 too, where fawk counts characters, as POSIX and the later versions have it; and '
                'these have match(), split(), classes and bytes that are no character wrong there (20231127)',
    ignoring: 'only GNU awk has IGNORECASE',
    files: 'only GNU awk has BEGINFILE, ENDFILE, RT, ERRNO and ARGIND',
}

# Where fawk does not do as GNU awk 5.2.1, and another awk does as fawk: what it is and why, how such a program looks, and
# the program without the reason, with which fawk has to do as GNU awk. That another awk does as fawk is no reason by
# itself: fawk would become a mixture of all of them.
AGREED = [
    ('sub() and gsub() without a match leave their target alone, as POSIX has it; GNU awk makes the text "" of an element of an array that does not exist',
     re.compile(r'\bg?sub\([^;\n]*, *\w+\['), made_elements),
    ('sub() and gsub() without a match leave their target alone, as POSIX has it; GNU awk makes all fields up to one that does not exist',
     re.compile(r'\bg?sub\([^;\n]*, *\$'), made_fields),
    ('split() at a match of no bytes at the start of the text leaves all of the text; GNU awk 5.2.1 loses its first character',
     re.compile(r'\bsplit\([^/]*/\^'), lambda text: re.sub(r'(\bsplit\([^/]*/)\^', r'\1', text)),
    ('an element of an array that was never given a value is 0 and "" at once; GNU awk 5.2.1 makes one of the two of it when it is printed or given to a function',
     re.compile(r'\bprint[^;\n]*\w\[|function (\w+)\(.*\b\1\(\w+\[', re.S), valued_elements),
    ('a function that gets a field and changes the record with sub() or gsub() still has the field; GNU awk 5.2.1 shows freed memory then',
     re.compile(r'\bfunction (\w+)\(.*\bg?sub\(.*\b\1\([^()]*\$', re.S), copied_fields),
    ('a record is split as it was read, also if a rule sets RS before it uses a field; GNU awk splits a paragraph as if RS had been the new one',
     re.compile(r'\bRS = "".*\bRS = "[^"]', re.S), split_records),
]


class Host:
    def __init__(self, candidate, reference, home):
        self.candidate, self.env, self.home = candidate, make_env(home), home
        for name, content in FILES.items():
            Path(home, name).write_text(content)
        Path(home, 'place').mkdir()
        found = [shutil.which(name) for name in ('gawk', 'original-awk', 'mawk')]
        self.judge = Path(reference or next((p for p in (found[0], found[1], '/usr/bin/awk') if p and os.path.exists(p)), '/usr/bin/awk')).resolve()
        self.others = [p for p in {Path(p).resolve() for p in found if p} if p != self.judge]
        self.why = self.reason = ''
        self.faults = []

    def look(self):
        """Finds out which of FAULTS the deciding awk has."""
        for fault in FAULTS:
            why, arguments, data, right, _ = fault
            done = self.run(self.judge, Case(arguments, '', [], '', '', data))
            if done is None or done[:2] != (0, right):
                self.faults.append(fault)

    def version(self):
        for flag in ('--version', '-W version'):
            p = subprocess.run([str(self.judge), *flag.split()], capture_output=True, stdin=subprocess.DEVNULL, env=self.env)
            if p.returncode == 0 and p.stdout + p.stderr:
                return (p.stdout + p.stderr).decode(errors='replace').split('\n')[0]
        return 'unknown version'

    def run(self, awk, case):
        """(exit status, output to compare, standard error), or None if it takes too long."""
        try:
            p = subprocess.run([str(awk), *map(encoded, arguments(case))], input=encoded(case.data), capture_output=True, cwd=self.home, env={**self.env, 'LC_ALL': case.locale}, timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            return None
        said = b''.join(x for x in p.stderr.splitlines(keepends=True) if not x.endswith(BROKEN))
        return p.returncode, b'\n'.join(sorted(p.stdout.split(b'\n'))) if case.unordered else p.stdout, said

    def verdict(self, case):
        """'same', 'known', 'nothing' or 'FAIL' by the rules above; self.why says what differs."""
        want = self.run(self.judge, case)
        if want is None or want[2] or len(want[1]) > 20000000:
            return 'nothing'
        got = self.run(self.candidate, case)
        if got == want:
            return 'same'
        if got is None:
            self.why = f'fawk takes more than {TIMEOUT} seconds'
            return 'FAIL'
        self.reason = ''
        if not got[2]:
            self.reason = next((why for why, pattern, _ in AGREED if GNU and pattern.search(program(case))), '')
            if self.reason and only_gnu(case) or (self.reason or not GNU) and any((o := self.run(awk, case)) is not None and o[:2] == got[:2] for awk in self.others):
                return 'known'
            if b'\0' in want[1] and '\0' not in case.data and '\\0' not in program(case):
                return 'known'
            if want[0] == got[0] and lost_infinity(want[1], got[1]):
                return 'known'
        at = next((i for i, (a, b) in enumerate(zip(want[1], got[1])) if a != b), min(len(want[1]), len(got[1])))
        self.why = f'exit status {want[0]} and {got[0]}, stderr {got[2][:200]!r}, output differs at byte {at}:\n  expected {want[1][max(0, at - 40):at + 80]!r}\n  got      {got[1][max(0, at - 40):at + 80]!r}'
        return 'FAIL'

    def judged(self, case):
        """The verdict. If the case may be of a kind in AGREED, the smallest such case that still differs decides: the
        other awks may do something else in another part of the program. It has to be the same without the reason."""
        verdict = self.verdict(case)
        if not self.reason or verdict not in ('known', 'FAIL'):
            return verdict
        case = self.smaller(case, alike=('known', 'FAIL'))
        verdict, why = self.verdict(case), self.why
        if verdict == 'known':
            for reason, pattern, without in AGREED:
                if pattern.search(program(case)) and self.verdict(case._replace(before=without(program(case)), body=[], after='')) == 'same':
                    self.reason = reason
                    return 'known'
        self.why = 'the smallest part that differs is of no known kind, or no other awk does as fawk; ' + why
        return 'FAIL'

    def smaller(self, case, seconds=20, alike=('FAIL',)):
        """The case with fewer statements and lines that still has such a verdict."""
        end = time.monotonic() + seconds
        def shrink(items, build):
            nonlocal case
            step = max(1, len(items) // 2)
            while items and time.monotonic() < end:
                i, found = 0, False
                while i < len(items) and time.monotonic() < end:
                    fewer = items[:i] + items[i + step:]
                    if self.verdict(build(fewer)) in alike:
                        items, case, found = fewer, build(fewer), True
                    else:
                        i += step
                if step == 1 and not found:
                    break
                step = max(1, step // 2)
        shrink(case.data.splitlines(keepends=True), lambda x: case._replace(data=''.join(x)))
        shrink(case.body, lambda x: case._replace(body=x))
        shrink(case.data.splitlines(keepends=True), lambda x: case._replace(data=''.join(x)))
        self.verdict(case)
        return case


def literal(data):
    """Python for the input; equal lines after each other are counted."""
    runs = []
    for line in data.splitlines(keepends=True):
        if runs and runs[-1][0] == line:
            runs[-1][1] += 1
        else:
            runs.append([line, 1])
    if all(n < 4 for _, n in runs):
        return repr(encoded(data))
    return ' + '.join(repr(encoded(line)) + (f' * {n}' if n > 1 else '') for line, n in runs)


def generate(seed, i, kinds):
    r, s = random.Random(f'{seed}:{i}'), random.Random(f'{seed}:{i}:characters')
    kind = kinds[i % len(kinds)]
    SWAPS.clear()
    if GNU and kind in WITH_OTHERS and s.random() < .34:
        letters = s.sample('abcdefoxyz01.', s.randint(1, 5))
        SWAPS.update({ord(x): s.choice(OTHERS) for x in letters})
    case = kind(r)
    return kind.__name__, case._replace(data=swapped(case.data), locale='C.UTF-8') if SWAPS else case


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('candidate', help='path or name of fawk')
    parser.add_argument('--cases', type=int, default=4000, help='number of cases (default: %(default)s, about a minute)')
    parser.add_argument('--seed', type=int, default=1, help='default: %(default)s')
    parser.add_argument('--kind', choices=[k.__name__ for k in KINDS], help='only cases of this kind')
    parser.add_argument('--case', type=int, help='only the case with this number')
    parser.add_argument('--reference', help='awk that decides')
    parser.add_argument('--failures', type=int, default=5, help='stop after this many (default: %(default)s)')
    args = parser.parse_args()

    global GNU
    kinds = [k for k in KINDS if args.kind in (None, k.__name__)]
    count, reasons, failed, start = {k.__name__: Counter() for k in kinds}, Counter(), 0, time.monotonic()
    left_out = Counter()
    with tempfile.TemporaryDirectory(prefix='fuzz-fawk-') as home:
        host = Host(resolve_bin(args.candidate), args.reference and resolve_bin(args.reference), home)
        version = host.version()
        GNU = 'GNU' in version
        print(f'fuzz_fawk: {host.judge} decides ({version}); others: {", ".join(map(str, sorted(host.others))) or "none"}', flush=True)
        if not GNU:
            host.look()
            for kind in kinds if len(kinds) > 1 else []:
                if kind in NOT_BSD:
                    print(f'fuzz_fawk: no programs of the kind {kind.__name__}: {NOT_BSD[kind]}')
            kinds = [k for k in kinds if k not in NOT_BSD] or kinds
        for i in range(args.cases) if args.case is None else [args.case]:
            name, case = generate(args.seed, i, kinds)
            for why, _, _, _, change in host.faults:
                without = change(case)
                left_out[why] += without != case
                case = without
            verdict = host.judged(case)
            count[name][verdict] += 1
            if verdict == 'known':
                reasons[host.reason or ('as another awk has it' if not GNU else 'a fault of GNU awk 5.2.1: rule 2 or 3 above')] += 1
            if verdict == 'FAIL':
                failed += 1
                case = host.smaller(case)
                print(f'\nFAIL: case {i} of seed {args.seed} in the locale {case.locale}: {host.why}\nFor `cases` in test_fawk.py{", with the lines of the output sorted" if case.unordered else ""}:\n'
                      f'            ({f"fuzz: {name}, seed {args.seed}, case {i}"!r}, {arguments(case)!r},\n             {literal(case.data)}),', flush=True)
                if failed >= args.failures:
                    break
    total = sum(count.values(), Counter())
    for name, c in count.items():
        if c:
            print(f'  {name:14} ' + ', '.join(f'{c[v]} {v}' for v in ('same', 'known', 'nothing', 'FAIL') if c[v]))
    for why, *_ in host.faults:
        print(f'  left out in {left_out[why]} cases, because the deciding awk has it otherwise: {why}')
    for reason, n in reasons.most_common():
        print(f'  known: {n} x {reason}')
    judged = total['same'] + total['known'] + total['FAIL']
    hidden = total['known'] > 0.03 * judged and args.case is None and judged >= 100
    if hidden:
        print('fuzz_fawk: too many known differences')
    print(f'fuzz_fawk: {judged} cases judged, {total["FAIL"]} failed, {total["known"]} known differences, {total["nothing"]} say nothing, seed {args.seed}, {time.monotonic() - start:.0f} s')
    return 1 if failed or hidden or not judged else 0


if __name__ == '__main__':
    sys.exit(main())
