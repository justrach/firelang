#!/usr/bin/env python3
"""Random searches with fgrep and GNU grep: standard output, exit code, whether there is a message, and the place where
a file is left that was standard input, must agree.

usage: fuzz_fgrep.py CANDIDATE [--cases N] [--seed S] [--kind KIND] [--only NUMBER]

Case number i of a seed is always the same, whatever the other options are. Nine kinds take turns:

  patterns    nested random expressions over a few letters, in short lines, with every option
  matches     what -o prints, for expressions that begin and end with repeated classes, in lines with runs of these
  references  back-references with loops before, in and behind their groups, in short lines
  blocks      hits and line ends on and around the borders of 64-byte blocks and of reads, also through a pipe
  lines       words that stand in most of the lines, among others that are almost the same
  characters  expressions and lines with characters of one to four bytes, some with bytes between them that are no
              characters, in a UTF-8 locale
  trees       directories of files with -r
  large       files of several megabytes, which several threads divide among themselves
  perl        -P with groups that look around, lazy and possessive loops, options inside and back-references, in short
              lines, some with bytes that are no characters

The locale is C, or C.UTF-8 for `characters` and for four in ten of the other cases that are all ASCII. fgrep runs with
-j 1, 2, 4 or 8. Only the reference decides what is right. Ten differences from GNU grep 3.11
are known. They are not passed over because of how a case looks, each has to be proved:

1. GNU grep looks for NUL bytes in blocks of 96 KiB. What a block and a line before it have in common moves the
   border of the next block to an earlier page, depending on where malloc has put the buffer. Lines before the
   block with the first NUL byte are printed, lines after that border are not. `border_moved` accepts a difference
   only if fgrep has printed what belongs before the border that 96 KiB blocks from the start of the file give,
   and GNU grep what belongs before another page border.
2. A back-reference to a group that is repeated, or has a repeated one in it: `grep -E '(ab){0,2}\\1'` finds nothing
   in "abab", and `grep -E '((a*)+)x\\1'` nothing in "x". `backref_missed`
   accepts a difference only if GNU grep selects fewer lines than fgrep, and Python's `re` finds a match in exactly
   the lines that fgrep selects.
3. An assertion in a repeated group: `grep -i -o '.\\(.\\|\\>1[A]\\?[^a-]\\)\\{,2\\}b'` finds ".caB" in "-.caB 1A b", but
   not "1A b", which it does find if that is the whole line. `matches_missed` accepts a difference only if GNU grep
   prints a part of what fgrep prints with -o, and that is what Python's `re` gives when every start is tried from
   the left, and every end from the right.
4. A back-reference in a UTF-8 locale: `printf 'b\\n-\\n' | grep -E '(x*).\\1\\>'` selects both lines, but where
   `-` is the only line GNU grep does not select it. `line_before` accepts a difference only if GNU grep
   selects the lines that fgrep does when it gets every line for itself.
5. An assertion in a repeated group once more: in a UTF-8 locale `grep -E '(b+\\>.){2}'` finds "b bs" in "b bsb", though
   there is no word end before the "s", but `b+\\>.b+\\>.` does not. `assertion_lost` accepts a difference only for such a
   pattern, and if text and pattern are ASCII and GNU grep gives fgrep's result in the locale C. Patterns with other
   characters are not made with an assertion in a group. In the locale C it happens with -o, in a line that has another
   match: `grep -o '.\\|\\S\\(x\\?\\b.\\)\\{2,\\}'` prints all of "xx-.", which `grep '\\S\\(x\\?\\b.\\)\\{2,\\}'` does not select.
   There `matches_missed` accepts it, if Python's `re` gives what fgrep prints.
6. With -q, -l and -L GNU grep leaves standard input where its last read has ended. Reads are 96 KiB, but smaller behind
   a long line that a read has cut, see 1. `read_less` accepts another place only if there is such a line before it.
7. With -P GNU grep gives up with the message that it "exceeded PCRE's backtracking limit", and exit code 2, for a
   pattern like (a+)+$ and a line that it needs too many steps for. fgrep finds the answer. `gave_up` accepts a
   difference only with this message.
8. PCRE2 10.42 looks for the last byte that every match must have only behind the first one, also where a group that
   looks ahead has named that: `grep -P '(?=cb)x?c'` does not find "cb". `start_missed` accepts a difference only if GNU
   grep gives fgrep's result for the pattern with (*NO_START_OPT) before it, which turns that off.
9. The machine code that PCRE2 10.42 makes finds "cc" with `grep -P '(?>.+b|)cc'` in "xxccb", though the group has taken
   "ccb" for good. Its interpreter does not. With `(a)*+(?(1)b|c)` and "ac" it is the other way round.
   `machine_code_wrong` accepts a difference only for a pattern with such a group, or one repeated like (a)*+, and if GNU
   grep gives fgrep's result with (*NO_JIT) before the pattern, which has the interpreter do the work.
10. PCRE2 10.42 lets a loop keep all it has if what follows cannot begin with the same, and is wrong about that before a
   group like (?>|cc): `grep -P 'x(?:b*(?>|cc))b'` does not find "xbb". `loop_keeps` accepts a difference only for a
   pattern with a (?>...) and if GNU grep gives fgrep's result with (*NO_AUTO_POSSESS) before it, which turns that off.

These are not generated, because GNU grep itself has more than one answer, or one that nobody should copy:
-A or -C in a UTF-8 locale and a text of several buffers with bytes that are no characters,
NUL bytes in a pipe or behind the first block of one of several files (the answer depends on timing, or on the
files before), -w with -o and several patterns of which one has a back-reference (see test_fgrep.py), -v with -x,
-o and -m (it forgets -x for the context after the last line), and -z with -o or --color and a ^ or $ inside a
pattern (in a UTF-8 locale -z with such a pattern at all): `printf 'a\\nbbx-' | grep -z -c 'a.^b'` says that ^ is not
the beginning of the second line, but with -E -o 'a.^b|x-' it is, once a match has read the newline.

A case that fails is made smaller and printed as an entry for FOUND in test_fgrep.py.
"""
import argparse
import functools
import itertools
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_fgrep import dense_text, find_ref_grep, is_gnu, resolve_bin, run_found, write_found  # noqa: E402

BLOCK = 98304  # GNU grep looks for NUL bytes in blocks of this size
PAGE = 4096
SAFE = 90000   # a NUL byte before this is in the first block, wherever the buffer is
KINDS = ('patterns', 'matches', 'references', 'blocks', 'lines', 'characters', 'trees', 'large', 'perl')
TURNS = ('patterns', 'characters', 'blocks', 'matches', 'patterns', 'characters', 'lines', 'large', 'patterns', 'matches', 'blocks',
         'characters', 'lines', 'blocks', 'large', 'references', 'lines', 'characters', 'matches', 'patterns', 'references', 'blocks', 'trees',
         'perl', 'perl', 'perl', 'perl')


# ---- Patterns ----------------------------------------------------------------------------------------------------

LETTERS = 'aabbcxyAB_1 -.'
WORDS = ['needle', 'ab', 'a', '_x9.k', 'foo_12.bar', 'Zq', 'return nil', '__', 'xyzzyxyzzy', 'aaaa', 'q', 'license',
         '/usr/bin', 'x', '0', 'T-T', 'abcabcabd', 'j', 'user_42.name', 'the']
ANCHORS = ('^', '$', '\\b', '\\B', '\\<', '\\>', "\\'", '\\`')


def word(rng, longest):
    return ''.join(rng.choice(LETTERS) for _ in range(rng.randint(1, longest)))


def bracket(rng):
    text = '[' + rng.choice(['', '', '^'])
    for _ in range(rng.randint(1, 3)):
        text += rng.choice(['a', 'b', 'x', 'A', 'a-c', 'A-Z', '0-9', '[:alpha:]', '[:digit:]', '[:space:]', '[:upper:]',
                            '[:punct:]', '_', '.', '*', ']' if text in ('[', '[^') else 'y'])
    return text + rng.choice(['', '-']) + ']'


def atom(rng, extended, depth):
    r = rng.random()
    if r < .5:
        return rng.choice(['a', 'b', 'c', 'x', 'y', 'A', 'B', '_', '1', ' ', '-', 'ab', 'ba', 'xy'])
    if r < .6:
        return '.'
    if r < .72:
        return bracket(rng)
    if r < .8:
        return rng.choice(['\\w', '\\W', '\\s', '\\S', '\\b', '\\B', '\\<', '\\>', '\\.', '\\*', "\\'", '\\`'])
    if r < .84:
        return rng.choice(['^', '$'])
    if depth < 3:
        return ('({})' if extended else '\\({}\\)').format(expression(rng, extended, depth + 1))
    return 'a'


def expression(rng, extended, depth=0):
    branches = []
    for _ in range(1 if rng.random() < .7 else rng.randint(2, 3)):
        text = ''
        for _ in range(rng.randint(1, 4) if rng.random() < .95 else 0):
            part = atom(rng, extended, depth)
            text += part
            if rng.random() < (.01 if part in ANCHORS else .3):
                times = rng.choice(['*', '*', '+', '?', '{2}', '{1,2}', '{0,1}', '{2,}', '{,2}'])
                text += times if extended or times == '*' else re.sub(r'([+?{}])', r'\\\1', times)
            if depth == 0 and rng.random() < .02:
                text += '\\1'
        branches.append(text)
    return ('|' if extended else '\\|').join(branches)


def quoted(text, extended):
    return ''.join('\\' + c if c in '.[*^$\\' or (extended and c in '+?(){}|') else c for c in text)


def word_expression(rng, words):
    """An extended expression around one of the words that the text has."""
    text, r = rng.choice(words), rng.random()
    if r < .3:
        return rng.choice(['[a-z]+_[0-9]+\\.[a-z]+', '[a-z]_[0-9]', '[A-Z][a-z]', '[0-9]{2}', '[^a-z ]{3}', '_[^ ]', '[0-9]+\\.',
                           '[[:upper:]][[:lower:]]+ ', 'x[a-z]*y', '[a-c][a-c]$', '^[a-z]+ ?$', '^$', 'a*b$', '[a-z]+[[:space:]]',
                           '.{70}', '^.{64}$', '(ab)+', 'n.l', '[^ ]*_', '[_.][0-9k]', '[0-9a-c]{8}', '[a-z]{20,}', '(a|b)\\1'])
    whole, i = quoted(text, True), rng.randrange(len(text))
    if r < .5:
        return whole + rng.choice(['[a-z]', '.', '.*', ' *', '$', '\\b'])
    if r < .6:
        return '^' + whole
    if r < .7:
        return whole + '|' + quoted(rng.choice(WORDS), True)
    if r < .8:
        return f'({whole}|{quoted(rng.choice(WORDS), True)})' + rng.choice(['', '+', '[a-z]*'])
    if r < .9:
        return quoted(text[:i], True) + '.' + quoted(text[i + 1:], True)
    return '[a-z]*' + whole


PARTS = {'a': b'a', 'b': b'b', 'x': b'x', '1': b'1', '_': b'_', '\\.': b'.', '[ab]': b'ab', '[01]': b'01', '[a-x]': b'abcdex', '[a-z]': b'abxyz',
         '[a-z0-9]': b'abxz0189', '\\w': b'abAB_019', '[0-9]': b'0123456789', '[0-9.]': b'01289.', '[ab01_]': b'ab01_', '[^ ]': b'ab._0',
         '[^a]': b'b0 _', '[[:alpha:]_]': b'abAB_', '(a|b)': b'ab', '.': b'ab0 ._'}
TIMES = [('+', 1, 60), ('*', 0, 20), ('?', 0, 1), ('{2}', 2, 2), ('{3}', 3, 3), ('{2,}', 2, 40), ('{1,3}', 1, 3), ('{5}', 5, 5), ('{9,}', 9, 30),
         ('{19}', 19, 19), ('{20}', 20, 20), ('{20,}', 20, 70), ('{24}', 24, 24), ('{70}', 70, 70), ('{3,40}', 3, 40)]


def run_expression(rng):
    """An extended expression of classes, of which the first and the last are often repeated, and a few texts that match."""
    fixed, count = rng.random() < .4, rng.choice([1, 2, 2, 3, 3, 4])
    parts = []
    for i in range(count):
        times = rng.choice([t for t in TIMES if t[1] == t[2]] if fixed else TIMES)
        parts.append((rng.choice(sorted(PARTS)), times if rng.random() < (.7 if i in (0, count - 1) else .25) else ('', 1, 1)))
    text = ''.join(part + times[0] for part, times in parts)
    if rng.random() < .15:
        text = rng.choice(['\\b', '\\<', '^']) + text
    if rng.random() < .15:
        text += rng.choice(['\\b', '\\>', '$'])
    return text, [b''.join(bytes(rng.choices(PARTS[part], k=rng.randint(times[1], times[2]))) for part, times in parts) for _ in range(4)]


def small_expression(rng):
    parts = ['a', 'b', '[ab]', '.', ' ', '\\w', '\\W', '(ab|a)', '(a|ab)', '[^a]', '\\.']
    return '|'.join(''.join(rng.choice(parts) + rng.choice(['', '*', '?', '+', '{2}', '{1,2}', '{0,2}']) for _ in range(rng.randint(1, 3)))
                    for _ in range(rng.choice([1, 1, 1, 2])))


def reference_expression(rng):
    """An extended expression with one to three groups and a back-reference to one of them or two, mostly with loops around it."""
    def branch():
        return ''.join(rng.choice(['a', 'b', '[ab]', '.', '[a-z]', '\\w', '[^a]', 'x']) + rng.choice(['', '', '', '*', '+', '?', '{2}', '{1,3}'])
                       for _ in range(rng.randint(1, 3)))
    count, text = rng.choice([1, 1, 1, 2, 2, 2, 3]), ''
    for _ in range(count):
        text += rng.choice(['', '', 'a', 'x', '\\b', '^']) + '(' + '|'.join(branch() for _ in range(rng.choice([1, 1, 1, 2]))) + ')'
        text += rng.choice(['', '', '', '+', '?'])
    for _ in range(rng.choice([1, 1, 1, 2])):
        text += rng.choice(['', '', ' ', 'b', '[ab]*', '.*', '.*', '.', 'x?', 'b*', '[a-z]+']) + f'\\{rng.randint(1, count)}'
    return text + rng.choice(['', '', '', '+', '{2}', '?']) + rng.choice(['', '', 'b', '\\b', '$', '.', '[ab]*', '[a-z]*x'])


# With -i, some of these have more than one other case, or one of another length. Then letters without cases, spaces, signs, what
# is no letter to a UTF-8 locale but has a high number, and the first and last characters of each length.
CHARACTERS = ['é', 'É', 'ж', 'Ж', 'ſ', 's', 'S', 'k', 'K', '\u212a', 'i', 'I', 'ı', 'İ', 'ß', 'ẞ', 'σ', 'ς', 'Σ', 'ǆ', 'ǅ', 'Ǆ', 'µ', 'μ', 'Μ',
              'В', 'в', 'Ⱥ', 'ⱥ', 'ა', 'Ა', '𐐀', '𐐨', '日', '本', 'ア', 'ª', '٣', '²', '\u0301', '\xa0', '\u2003', '\u2028', '\x85', '\xad',
              '\u200b', '—', '“', '€', '😀', '\x7f', '\x80', '\u07ff', '\u0800', '\uffff', '\U00010000', '\U0010ffff', '\ue000', 'a', 'b', 'x', '_',
              '1', ' ', '-', '.']


def character_bracket(rng, letters):
    text, letters, last = '[' + rng.choice(['', '', '^']), [c for c in letters if c != '-'] or ['a'], '-' in letters and rng.random() < .1
    for _ in range(rng.randint(1, 3)):
        text += rng.choice(letters) if rng.random() < .6 else rng.choice(
            ['a-c', 'A-Z', 'a-z', '0-9', '_', *(f'[:{name}:]' for name in ('alpha', 'alnum', 'upper', 'lower', 'space', 'blank', 'punct',
                                                                          'print', 'graph', 'cntrl', 'digit'))])
    return text + ('-]' if last else ']')


# Bytes that are no characters: a letter and others of Latin-1, a character cut short, a surrogate, a zero too long.
# Numbers above U+10FFFF are only in test_fgrep.py, which says why.
BROKEN = [b'\xe9', b'\x80', b'\xc3', b'\xe4\xb8', b'\xff', b'\xd7', b'\xaa', b'\xf0\x9f\x98', b'\xed\xa0\x80', b'\xc0\x80']


def character_expression(rng, letters, extended, depth=0):
    branches = []
    for _ in range(1 if rng.random() < .75 else rng.randint(2, 3)):
        text = ''
        for _ in range(rng.randint(1, 4)):
            r = rng.random()
            part = (quoted(rng.choice(letters), extended) if r < .5 else '.' if r < .62 else character_bracket(rng, letters) if r < .78
                    else rng.choice(['\\w', '\\W', '\\s', '\\S']) if r < .84 else rng.choice(['\\b', '\\B', '\\<', '\\>'] if depth == 0 else ['\\w', '\\W']) if r < .88 else (rng.choice(['^', '$']) if depth == 0 else 'a') if r < .91 or depth > 1
                    else ('({})' if extended else '\\({}\\)').format(character_expression(rng, letters, extended, depth + 1)))
            text += part
            if rng.random() < (0 if part in '^$' or part in ('\\b', '\\B', '\\<', '\\>') else .3):
                times = rng.choice(['*', '+', '?', '{2}', '{1,2}', '{2,}', '{,2}', '{4,}'])
                text += times if extended or times == '*' else re.sub(r'([+?{}])', r'\\\1', times)
        branches.append(text)
    return ('|' if extended else '\\|').join(branches)


def character_text(rng, letters):
    """Lines of these characters, or lines of words of which a few have one."""
    size, plain = rng.choice([20, 300, 3000, 30000, 30000, 200000]), rng.random() < .5
    share = rng.choice([0, .0003, .01, .1])
    words = ['this', 'string', 'license', 'return', 'kick', 'Risk', 'x', 'a1', '_b', 'if', '', '  ', 'sIx', 'K', '12.5', 'the', 'aaaa']
    pool = []
    for _ in range(rng.choice([3, 40, 400])):
        line = ' '.join(rng.choice(words) for _ in range(rng.randint(0, 9))) if plain else ''.join(
            rng.choice(letters) for _ in range(rng.choice([0, 1, 2, 5, 9, 30, 90])))
        pool.append(line)
    lines = []
    while size > 0:
        line = rng.choice(pool)
        if plain and rng.random() < share:
            i = rng.randint(0, len(line))
            line = line[:i] + rng.choice(letters) + line[i + rng.randint(0, 1):]
        lines.append(line)
        size -= len(line) + 1
    data = '\n'.join(lines).encode()
    if rng.random() < .35:
        data = bytearray(data)
        for _ in range(rng.choice([1, 2, len(data) // 5000 + 1, len(data) // 100 + 1])):
            i, piece = rng.randint(0, len(data)), rng.choice(BROKEN)
            data[i:i + rng.randint(0, 1)] = piece
        data = bytes(data)
    return data + b'\n' if rng.random() < .85 else data


PROPERTIES = ['\\p{L}', '\\pL', '\\P{L}', '\\p{Lu}', '\\p{^Ll}', '\\p{Xwd}', '\\p{Latin}', '\\p{Cyrillic}', '\\pN', '\\P{Xan}', '\\p{L&}', '\\p{sc:Greek}', '\\p{Any}', '\\p{Emoji}', '\\P{bc:L}', '\\p{Alpha}', '\\p{Math}']


def perl_bracket(rng, letters):
    text = '[' + rng.choice(['', '', '^'])
    for _ in range(rng.randint(1, 3)):
        text += quoted(rng.choice(letters), True).replace('-', '\\-') if rng.random() < .4 else rng.choice(
            ['a-c', 'A-Z', '0-9', '\\w', '\\W', '\\d', '\\D', '\\s', '\\S', '\\h', '\\x41', '\\b', '_', '.', '*', '[:alpha:]', '[:^alpha:]',
             '[:upper:]', '[:^lower:]', '[:punct:]', '[:word:]', '\\Qa-\\E', rng.choice(PROPERTIES), ']' if text in ('[', '[^') else 'y'])
    return text + rng.choice(['', '', '-']) + ']'


def perl_expression(rng, letters, state, depth=0, fixed=False):
    """An expression for -P. state: the numbers of the groups so far, and of those that have ended. fixed: what a group that
    looks behind may hold, of one length in each branch."""
    branches = []
    for _ in range(1 if rng.random() < .75 else rng.randint(2, 3)):
        text = ''
        for _ in range(rng.randint(1, 4 if depth < 2 else 2) if rng.random() < .96 else 0):
            r, loop = rng.random(), .35
            if r < .38:
                part = quoted(rng.choice([*letters, *letters, 'ab', 'a']), True)
                part = part if len(part) == 1 or part[0] == '\\' or fixed else f'(?:{part})'
            elif r < .44:
                part = '.'
            elif r < .52:
                part = perl_bracket(rng, letters)
            elif r < .6:
                part = rng.choice(['\\w', '\\W', '\\d', '\\D', '\\s', '\\S', '\\h', '\\H', '\\V', '\\N', '\\x61', '\\x{41}', *PROPERTIES[::4]] + ['\\R', '\\v', '\\X'] * (not fixed))
            elif r < .68:
                part, loop = rng.choice(['\\b', '\\b', '\\B', '^', '$', '\\A', '\\z', '\\Z']), 0
            elif r < .72 and state['ended'] and not fixed:
                number = rng.choice(state['ended'])
                part = rng.choice([f'\\{number}', f'\\g{{{number}}}'] if number < 10 else [f'\\g{{{number}}}'])
            elif r < .74 and not fixed and not state['around']:
                part, loop = '\\K', 0
            elif r < .77:
                part, loop = rng.choice(['(?i)', '(?-i)', '(?s)', '(?m)', '(?U)', '(?x)', '(?#a)']), 0
            elif depth > 2 or fixed and r > .9:
                part = 'a'
            elif r < .86:
                kind = rng.choice(['=', '!', '<=', '<!'])
                around, state['around'] = state['around'], True
                part, loop = f'(?{kind}{perl_expression(rng, letters, state, depth + 1, fixed or "<" in kind)})', .06
                state['around'] = around
            else:
                kind = rng.choice(['(', '(', '(?:', '(?>', '(?i:', '(?s-i:', '(?<n']) if not fixed else rng.choice(['(?:', '(?>', '(?i:'])
                number = 0
                if kind in ('(', '(?<n'):
                    state['groups'] += 1
                    number = state['groups']
                    kind += f'{number}>' * (kind != '(')
                inner = perl_expression(rng, letters, state, depth + 1, fixed)
                if fixed:   # one length also for all branches together
                    inner = inner.split('|')[0] if inner.count('(') == inner.split('|')[0].count('(') else 'a'
                part = f'{kind}{inner})'
                if number:
                    state['ended'].append(number)
            text += part
            if rng.random() < loop:
                text += rng.choice(['{2}', '{1}']) if fixed else rng.choice(
                    ['*', '*', '+', '+', '?', '{2}', '{1,2}', '{0,1}', '{2,}', '{0}', '{,2}']) + rng.choice(['', '', '', '?', '?', '+'])
        branches.append(text)
    return '|'.join(branches)


def perl_loops(rng, depth=0):
    """Loops and branches over a, b and c. Which match -P finds depends on what they try first."""
    text = ''
    for _ in range(rng.choice([1, 2, 2, 3])):
        r = rng.random()
        if r < .55 or depth > 2:
            text += rng.choice('abc')
        elif r < .65:
            text += rng.choice(['[ab]', '[^a]', '.'])
        elif r < .9:
            text += rng.choice(['(?:', '(?:', '(', '(', '(?>', '(?|'])
            text += '|'.join(perl_loops(rng, depth + 1) for _ in range(rng.choice([1, 1, 2, 3]))) + ')'
        else:
            around = rng.choice(['(?=', '(?!']) + perl_loops(rng, depth + 2)
            text += '(?' + rng.choice(['(1', '(1', '(2', '(-1', around, around, '(?<=a', '(?<!(b)']) + ')'
            text += '|'.join(perl_loops(rng, depth + 1) for _ in range(rng.choice([1, 2, 2]))) + ')'
        text += rng.choice(['', '', '*', '*', '+', '?', '{0,2}', '{1,2}', '*?', '+?', '??', '*+'])
    return text


# every line of up to five of these letters
LOOP_LINES = b''.join(b'%s\n' % ''.join(line).encode() for n in range(1, 6) for line in itertools.product('abc', repeat=n))


def perl_text(rng, letters):
    lines = [''.join(rng.choice(letters) for _ in range(rng.choice([0, 1, 2, 4, 7, 12, 25]))) for _ in range(rng.randint(0, 14))]
    data = '\n'.join(lines).encode() + b'\n' * (rng.random() < .85)
    if rng.random() < .3:
        data = bytearray(data)
        for _ in range(rng.choice([1, 2, 6])):
            i, piece = rng.randint(0, len(data)), rng.choice([*BROKEN, b'\x80', b'\xc3', b'\xe9', b'\r', b'\t', b'\0'])
            data[i:i + rng.randint(0, 1)] = piece
        data = bytes(data)
    return data


# ---- Text --------------------------------------------------------------------------------------------------------

FILLERS = [b'abcdefghijklmnopqrstuvwxyz     ', b'ab', b'a', b'etaoin shrdlu.,_/', b'0123456789.,\t ', b'ABCxyz_019 /-.',
           b'\xe9\xff\x01ab ', b'n', b'nedl ', b'abc123_. ']
CORNERS = [0, 1, 2, 15, 16, 17, 31, 32, 47, 48, 49, 61, 62, 63]


def short_text(rng):
    lines = []
    for _ in range(rng.randint(0, 12)):
        r = rng.random()
        lines.append('' if r < .1 else word(rng, 12) if r < .8 else ' '.join(word(rng, 5) for _ in range(rng.randint(1, 6))))
    data = '\n'.join(lines).encode()
    if lines and rng.random() < .85:
        data += b'\n'
    if rng.random() < .05:
        data = data.replace(b'x', b'\0', 1)
    if rng.random() < .05:
        data = data.replace(b'y', b'\xe9')
    return data * rng.choice([50, 400, 3000]) if rng.random() < .08 and b'\0' not in data else data


def filler(rng, size, mean):
    """Bytes without a meaning, with a line end after `mean` bytes on average."""
    kind = rng.choice(FILLERS)
    unit = bytes(rng.choice(kind) for _ in range(min(size, rng.choice([97, 1021, 8191]))))
    data = bytearray((unit * (size // max(1, len(unit)) + 1))[:size])
    i = -1
    while mean and i < size:
        i += max(1, int(rng.expovariate(1 / mean)))
        if i < size:
            data[i] = 10
    return data


def block_text(rng, words):
    r = rng.random()
    size = (rng.randint(0, 200) if r < .3 else rng.randint(200, 6000) if r < .45 else rng.randint(16000, 500000) if r > .75
            else rng.choice([1, 2, 3, 4]) * BLOCK + rng.choice([-65, -64, -63, -17, -16, -2, -1, 0, 1, 2, 15, 16, 17, 63, 64, 65, 97]))
    r = rng.random()
    data = filler(rng, size, 0 if r < .25 else rng.choice([1, 3, 20, 40, 40, 64, 64, 128, 1000, 30000, 10**9]))
    if r < .05:
        data = bytearray(b'\n' * size)
    elif r < .25:
        for i in range(rng.choice(CORNERS), size, 64):
            if rng.random() < .7:
                data[i] = 10
    for _ in range(rng.choice([1, 3, 3, 30, 300, 3000]) if size else 0):
        hit = bytearray(rng.choice(words).encode())
        if rng.random() < .35:  # a near miss
            i = rng.randrange(len(hit))
            hit[i] = hit[i] ^ 32 if rng.random() < .5 and hit[i] ^ 32 != 10 else rng.choice(b'aZ_#0 x')
        r = rng.random()
        place = (rng.randrange(size // 64 + 1) * 64 + rng.choice(CORNERS) - rng.choice([0, 0, len(hit), 1]) if r < .55
                 else rng.choice([BLOCK, 2 * BLOCK, 4 * BLOCK, size]) + rng.randint(-len(hit) - 2, 3) if r < .75 else rng.randrange(size))
        if 0 <= place <= size - len(hit):
            data[place:place + len(hit)] = hit
    if size and rng.random() < .4:
        data[-1] = 10
    return data


def large_text(rng, size):
    words = ['return', 'nil', 'foo', 'bar', 'x', 'err', 'data', '0x1f', 'A', 'B_1', '--', 'the', 'Foo', '', 'a.b', '12', '99']
    lines = [' '.join(rng.choice(words) for _ in range(rng.randint(0, 14))).encode() for _ in range(rng.choice([5, 60, 900]))]
    if rng.random() < .35:
        lines.append(rng.choice([b'x', b'needle ', b' ']) * rng.choice([3000, 20000, 60000]))
    parts = [b'\n'.join(rng.choice(lines) for _ in range(400)) for _ in range(12)]
    data = bytearray()
    while len(data) < size:
        data += rng.choice(parts) + b'\n'
        if rng.random() < .1:
            data += b'one needle here\n'
    if rng.random() < .4:
        del data[-1]
    return data


def run_text(rng, matches):
    """Lines with runs of bytes from one class each, in which matches stand, whole, without a byte and shuffled."""
    data, size = bytearray(), rng.choice([60, 500, 3000, 30000, 150000])
    longest, ends = rng.choice([3, 12, 30, 90, 900]), rng.choice([.02, .1, .3])
    classes = rng.sample([b'a', b'ab', b'abx', b'abcdefgxyz', b'0123456789', b'01.', b'ab01_', b'ABab_', b' ', b'._-', b'\xe9\xff'], 4)
    pool = [bytes(rng.choices(rng.choice(classes), k=rng.randint(0, longest))) for _ in range(rng.choice([5, 60, 600]))]
    often = rng.choice([0, .01, .1, .3])
    while len(data) < size:
        if rng.random() < often:
            match = rng.choice(matches)
            data += rng.choice([match, match, match[1:], match[:-1], bytes(rng.sample(match, len(match)))])
        else:
            data += rng.choice(pool)
        r = rng.random()
        data += b'\n' if r < ends else b' ' if r < .5 else b''
    if rng.random() < .8:
        data += b'\n'
    return bytes(data)


# ---- Cases -------------------------------------------------------------------------------------------------------

def options(rng, chances):
    chosen = [name for name, chance in chances.items() if rng.random() < chance]
    if rng.random() < .13:
        chosen += ['-m', str(rng.choice([0, 1, 1, 2, 3, 10, 100, 2000, 90000]))]
    for name in ('-A', '-B', '-C'):
        if rng.random() < .07:
            chosen += [name, str(rng.randint(0, 4))]
    return chosen


COMMON = {'-n': .3, '-c': .2, '-i': .3, '-v': .15, '-w': .15, '-x': .07, '-o': .2, '-b': .1, '-a': .12, '-l': .05, '-L': .04, '-q': .04,
          '-H': .08, '-h': .08, '-I': .03, '-z': .04, '-Z': .04, '-T': .05, '-s': .04, '--color=always': .05, '--line-buffered': .02}

MATCHES = {'-a': .9, '-o': .75, '-w': .25, '-i': .1, '-n': .1, '-b': .1, '-c': .05, '-H': .04, '-x': .02, '--color=always': .05}


def without(chosen, *names):
    """The options without these; those that have a value lose it, too."""
    kept, skip = [], False
    for option in chosen:
        if not skip and option not in names:
            kept.append(option)
        skip = not skip and option in names and option in ('-m', '-A', '-B', '-C')
    return kept


def anchored_inside(pattern):
    """Is there a ^ behind the first byte or a $ before the last one, not in brackets and not escaped?"""
    plain = re.sub(r'\\.|\[\^?\]?(?:\[[:.=][^]]*\]|[^]])*\]', lambda m: 'x' * len(m[0]), pattern)
    return '^' in plain[1:] or '$' in plain[:-1]


def broken(data):
    try:
        data.decode()
        return False
    except UnicodeDecodeError:
        return True


def settle(rng, case, far):
    """Leave out what GNU grep has no single answer for (see the top of the file)."""
    chosen, patterns = case['options'], case['patterns']
    syntax = chosen[0]
    if syntax not in ('-F', '-P') and any(refers(p, syntax == '-E') for p in patterns):
        if repeated(patterns, syntax == '-E'):
            chosen = without(chosen, '-o', '--color=always', '-w', '-b', '-m', '-A', '-B', '-C', '-z')
        elif len(patterns) > 1 or '|' in ''.join(patterns):
            chosen = without(chosen, '-w')
    if '-v' in chosen and '-o' in chosen:
        chosen = without(chosen, '-x')
    if '-z' in chosen and ({'-o', '--color=always'} & set(chosen) or case.get('locale')) and syntax not in ('-F', '-P') and any(map(anchored_inside, patterns)):
        chosen = without(chosen, '-z')
    if far:
        chosen = without(chosen, '-A', '-B', '-C', '-T')
    # Behind a line that it does not print GNU grep takes up the context at another place if a buffer has ended there.
    if case.get('locale') and any(broken(data) and (len(data) >= SAFE or data[-1:] != b'\n') for data in case['files'].values()):
        chosen = without(chosen, '-A', '-C')
    case['options'] = chosen
    return case


def generate(seed, number, kind=None):
    rng = random.Random(f'{seed}/{number}')
    kind = kind or TURNS[number % len(TURNS)]
    case = {'names': ['f'], 'how': 'file', 'threads': rng.choice('12448'), 'kind': kind}
    far = looped = False
    if kind == 'patterns':
        syntax = rng.choice(['-E', '-E', '-G', '-G', '-F'])
        case['names'] = ['f', 'g'] if rng.random() < .25 else ['f']
        case['files'] = {name: short_text(rng) for name in case['names']}
        case['patterns'] = [word(rng, 4) if syntax == '-F' or rng.random() < .25 else expression(rng, syntax == '-E')
                            for _ in range(1 if rng.random() < .75 else rng.randint(2, 4))]
        if len(case['names']) == 1 and rng.random() < .15:
            case['how'] = 'stdin' if rng.random() < .5 or b'\0' in case['files']['f'] else 'pipe'
    elif kind == 'matches':
        syntax = '-E'
        count = 1 if rng.random() < .85 else 2
        if rng.random() < .35:
            case['patterns'] = [small_expression(rng) for _ in range(count)]
            case['files'] = {'f': b''.join(bytes(rng.choices(b'ab .', k=rng.randint(0, 9))) + b'\n' for _ in range(rng.choice([30, 400])))}
        else:
            made = [run_expression(rng) for _ in range(count)]
            case['patterns'] = [pattern for pattern, _ in made]
            case['files'] = {'f': run_text(rng, [match for _, matches in made for match in matches])}
        if rng.random() < .15:
            case['how'] = rng.choice(['stdin', 'pipe'])
    elif kind == 'references':
        syntax = '-E'
        case['patterns'] = [reference_expression(rng) for _ in range(rng.choice([1, 1, 1, 1, 2]))]
        letters = rng.choice([b'ab', b'abc x', b'aAbB ', b'abx1 _'])
        # a repeated group with loops in it takes Python's `re` a time that is exponential in the length of a line
        lengths = [0, 2, 5, 9, 14] if repeated(case['patterns'], True) else [0, 2, 5, 9, 20, 90, 200]
        case['files'] = {'f': b''.join(bytes(rng.choices(letters, k=rng.choice(lengths))) + b'\n'
                                       for _ in range(rng.randint(1, 60)))}
    elif kind == 'blocks':
        syntax = rng.choice(['-F', '-F', '-F', '-E', '-E', '-E', '-G'])
        words = rng.sample(WORDS, rng.choice([1, 1, 2, 3]))
        data = block_text(rng, words)
        r = rng.random()
        case['how'] = 'file' if r < .75 else 'stdin' if r < .85 else 'pipe'
        if data and case['how'] != 'pipe' and rng.random() < .1:
            data[rng.choice([0, len(data) - 1, rng.randrange(len(data)), min(len(data), BLOCK) - 1])] = 0
        far = data.find(0) >= SAFE
        case['files'] = {'f': bytes(data)}
        if syntax == '-E' and rng.random() < .8:
            case['patterns'] = [word_expression(rng, words) for _ in range(rng.choice([1, 1, 1, 2]))]
        elif rng.random() < .12:
            case['patterns'] = [rng.choice(WORDS[:8]).replace('.', '') + str(rng.randint(0, 999)) for _ in range(rng.choice([5, 17, 40, 300]))]
        else:
            case['patterns'] = [w if syntax == '-F' else quoted(w, syntax == '-E') for w in words]
    elif kind == 'lines':
        syntax = rng.choice(['-F', '-F', '-E', '-G'])
        words = rng.sample([*WORDS, 'INFO', 'status=200', 'x@y', 'request-id-12345', 'e', 'ed'], rng.choice([1, 1, 2, 3]))
        data = dense_text(rng, [w.encode() for w in words], rng.choice([500, 9000, 40000, 150000, 400000]), rng.choice([1, 3, 10, 40]),
                          rng.choice([.05, .2, .5, .9]))
        if rng.random() < .3:
            del data[-rng.randint(1, 20):]
        if data and rng.random() < .07:
            data[rng.randrange(min(len(data), SAFE))] = 0
        case['how'] = 'file' if rng.random() < .8 else 'stdin' if rng.random() < .5 or 0 in data else 'pipe'
        case['files'] = {'f': bytes(data)}
        case['patterns'] = [word_expression(rng, words)] if syntax == '-E' and rng.random() < .3 else [
            w if syntax == '-F' else quoted(w, syntax == '-E') for w in words]
    elif kind == 'characters':
        syntax = rng.choice(['-E', '-E', '-E', '-G', '-F'])
        letters = rng.sample(CHARACTERS, rng.choice([2, 4, 7]))
        case['locale'] = 'C.UTF-8'
        case['files'] = {'f': character_text(rng, letters)}
        words = [*letters, 'this', 'string', 'is', 'risk', 's', 'if']
        case['patterns'] = [''.join(rng.choice(letters) for _ in range(rng.randint(1, 3))) if syntax == '-F'
                            else character_expression(rng, letters, syntax == '-E') if rng.random() < .65
                            else ('({}){}\\1{}' if syntax == '-E' else '\\({}\\){}\\1{}').format(
                                character_expression(rng, letters, syntax == '-E', 1), rng.choice(['', '.*', '.']),
                                rng.choice(['', '\\b', '\\>', '$'])) if rng.random() < .15
                            else ''.join(quoted(rng.choice(words), syntax == '-E') for _ in range(rng.randint(1, 3)))
                            for _ in range(1 if rng.random() < .8 else 2)]
        if rng.random() < .1:
            case['how'] = rng.choice(['stdin', 'pipe'])
    elif kind == 'perl':
        syntax = '-P'
        letters = [*rng.sample('aabbcxyAB_1 -.', 5), *(rng.sample(CHARACTERS, 3) if rng.random() < .35 else [])]
        if rng.random() < .6:
            case['locale'] = 'C.UTF-8'
        case['names'] = ['f', 'g'] if rng.random() < .1 else ['f']
        case['files'] = {name: perl_text(rng, letters) for name in case['names']}
        case['patterns'] = [perl_expression(rng, letters, {'groups': 0, 'ended': [], 'around': False})]
        if rng.random() < .3:
            case['patterns'], case['files'], case['names'] = [perl_loops(rng)], {'f': LOOP_LINES}, ['f']
            looped = True
    elif kind == 'trees':
        syntax = '-E'
        words = rng.sample(WORDS, rng.choice([1, 1, 2, 3]))
        texts = [filler(rng, rng.choice([0, 50, 2000, 9000, 40000]), rng.choice([3, 20, 40, 64, 128, 1000, 10**9])) for _ in range(10)]
        texts.append(filler(rng, rng.choice([BLOCK, 2 * BLOCK, 300000, 900000]) + rng.randint(-70, 70), 60))
        case['files'] = {}
        for i in range(rng.choice([3, 40, 250])):
            data = bytearray(texts[-1] if rng.random() < .03 else rng.choice(texts[:-1]))
            for _ in range(rng.choice([0, 0, 1, 3, 30, 300]) if data else 0):
                hit, place = rng.choice(words).encode(), rng.randrange(len(data))
                data[place:place + len(hit)] = hit
            if data and rng.random() < .05:
                data[rng.randrange(min(len(data), SAFE))] = 0
            case['files'][f't/d{rng.randrange(9)}/e{rng.randrange(4)}/f{i}{rng.choice([".c", ".h", ".txt"])}'] = bytes(data)
        case['patterns'] = [quoted(w, True) if rng.random() < .5 else word_expression(rng, words) for w in words]
        case['names'] = rng.choice([['t'], ['t'], ['t'], ['t', 'missing'], ['missing', 't'], sorted(case['files']) + ['missing']])
    else:
        syntax = rng.choice(['-E', '-F', '-G'])
        case['names'] = ['f'] if rng.random() < .8 else ['f', 'g']
        case['files'] = {name: large_text(rng, rng.choice([2_000_000, 5_000_000, 7_000_000, 11_000_000])) for name in case['names']}
        if rng.random() < .4:
            for data in case['files'].values():
                data[rng.randrange(len(data) if len(case['names']) == 1 else SAFE)] = 0
        far = any(data.find(0) >= SAFE for data in case['files'].values())
        case['files'] = {name: bytes(data) for name, data in case['files'].items()}
        plain = ['return nil', 'needle', 'foo', 'x', 'err', 'zzz', 'the', '0x1f', 'A B_1', 'nil 12', '99']
        case['patterns'] = [rng.choice(plain if syntax != '-E' else ['ret(urn)? nil', 'fo+', 'needle.*x', '^foo', 'nil$', '[0-9]+', 'x{3,}', '^$',
                                                                     '\\bdata\\b', '(x)\\1', 'err|nil|the', '^(foo|bar) ', '[^a-z ]{3}'])
                            for _ in range(1 if rng.random() < .8 else 2)]
        case['threads'] = rng.choice('12448')
    if rng.random() < .02 and kind != 'perl':
        case['patterns'].append('')
    case['options'] = [syntax, *options(rng, COMMON if kind != 'matches' else MATCHES)]
    if looped and rng.random() < .7:
        case['options'] = [syntax, *rng.choice([['-o', '-n'], ['-o', '-n'], ['-o', '-b'], ['--color=always'], ['-o', '-n', '-w'], ['-o', '-i']])]
    if kind == 'trees' and 't' in case['names']:
        case['options'].append('-r')
    if kind != 'perl' and rng.random() < .4 and all(map(str.isascii, case['patterns'])) and all(map(bytes.isascii, case['files'].values())):
        case['locale'] = 'C.UTF-8'
    if kind == 'characters' and '-i' in case['options'] and rng.random() < .5:
        case['options'].remove('-i')
    case = settle(rng, case, far)
    # The next program goes on in a file that is standard input. Where an early end is, matters most with -m.
    if case['names'] == ['f'] and case['how'] == 'file' and rng.random() < .15:
        case['how'] = 'stdin'
    if case['how'] == 'stdin':
        if '-m' not in case['options'] and rng.random() < .5:
            case['options'] += ['-m', str(rng.choice([1, 1, 2, 5, 40, 1000]))]
            case = settle(rng, case, far)
        if not far and b'\0' not in case['files']['f'] and rng.random() < .2:
            case['start'] = rng.randint(0, len(case['files']['f']) + 2)
    return case


def arguments(case):
    return [*case['options'], *(x for pattern in case['patterns'] for x in ('-e', pattern))]


# ---- Known differences -------------------------------------------------------------------------------------------

def groups(pattern, extended):
    """Numbers of the groups that are repeated, inside a repeated one or around one, and of those that are referred to."""
    tokens = re.findall(r'\[\^?\]?(?:\[:[a-z]+:\]|[^\]])*\]|\\.|.', pattern, re.S)
    left, right = ('(', ')') if extended else ('\\(', '\\)')
    times = ('*', '+', '?', '{') if extended else ('*', '\\+', '\\?', '\\{')
    number, stack, again, named = 0, [], set(), set()
    for i, token in enumerate(tokens):
        if token == left:
            number += 1
            stack.append(number)
        elif token == right and stack:
            first = stack.pop()
            if tokens[i + 1:i + 2] and tokens[i + 1] in times:
                again.update(range(first, number + 1), stack)
        elif len(token) == 2 and token[0] == '\\' and token[1] in '123456789':
            named.add(int(token[1]))
    return again, named


def refers(pattern, extended):
    return bool(groups(pattern, extended)[1])


def repeated(patterns, extended):
    return any(again & named for again, named in (groups(p, extended) for p in patterns))


CLASSES = {'[:alpha:]': 'a-zA-Z', '[:digit:]': '0-9', '[:space:]': ' \\t\\n\\r\\f\\v', '[:upper:]': 'A-Z',
           '[:punct:]': re.escape('!"#$%&\'()*+,-./:;<=>?@[\\]^_`{|}~'), '[:lower:]': 'a-z'}


def for_python(pattern, extended):
    """The same expression for Python's `re`, as far as this file makes them."""
    out = ''
    for token in re.findall(r'\[\^?\]?(?:\[:[a-z]+:\]|[^\]])*\]|\\.|.', pattern, re.S):
        if token[0] == '[' and len(token) > 1:
            negated = token.startswith('[^')
            inner = token[2 if negated else 1:-1]
            pieces = re.findall(r'\[:[a-z]+:\]|.-(?=.).|.', inner, re.S)
            out += '[' + '^' * negated + ''.join(CLASSES.get(x) or (x if len(x) == 3 else re.escape(x)) for x in pieces) + ']'
        elif token in ('\\<', '\\>', "\\'", '\\`', '$'):
            out += {'\\<': r'\b(?=\w)', '\\>': r'\b(?<=\w)', "\\'": r'\Z', '\\`': r'\A', '$': r'\Z'}[token]
        elif not extended and token in ('\\(', '\\)', '\\|', '\\{', '\\}', '\\+', '\\?'):
            out += token[1]
        else:
            out += '\\' + token if not extended and token in '(){}|+?' else token
    return out.replace('{,', '{0,')


def selected(binary, case, work, env, threads):
    """Numbers of the lines that match, whatever else the options ask for."""
    keep = [x for x in case['options'] if x in ('-E', '-G', '-i', '-x')]
    out = subprocess.run([str(binary), *threads, *keep, *(x for p in case['patterns'] for x in ('-e', p)), '-a', '-n', 'f'],
                         cwd=work, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=60).stdout
    return {int(line.split(b':', 1)[0]) for line in out.split(b'\n') if line}


def backref_missed(case, tools, work, env):
    """Known difference 2, back-references to a repeated group: GNU grep misses a line that matches, or selects one that no text
    of the group fits. Python's `re` tries every way, and has to select the same lines as fgrep."""
    extended = case['options'][0] == '-E'
    if case['options'][0] == '-F' or not repeated(case['patterns'], extended) or list(case['files']) != ['f']:
        return False
    flags = re.I if '-i' in case['options'] else 0
    form = '(?:{})\\Z' if '-x' in case['options'] else '(?:{})'
    ours = selected(tools[0], case, work, env, ['-j', case['threads']])
    theirs = selected(tools[1], case, work, env, [])
    # Characters as in the locale. A dot takes no byte that belongs to none; Python has no such thing, so that both have to agree
    # about lines with such bytes.
    read = (lambda data: data) if env['LC_ALL'] == 'C' else bytes.decode
    lines = case['files']['f'].split(b'\n')
    if lines[-1] == b'':
        lines.pop()
    right = set()
    try:
        tests = [re.compile(read(form.format(for_python(p, extended)).encode()), flags) for p in case['patterns']]
    except re.error:
        return False
    for i, line in enumerate(lines, 1):
        try:
            hit = any((t.match if '-x' in case['options'] else t.search)(read(line)) for t in tests)
        except UnicodeDecodeError:
            hit = i in theirs
        if hit:
            right.add(i)
    return ours == right and theirs != ours


def line_before(case, tools, work, env):
    """Known difference 4: GNU grep selects a line or not, depending on the lines before it."""
    if env['LC_ALL'] == 'C' or list(case['files']) != ['f'] or '-z' in case['options'] or not any(
            refers(p, case['options'][0] == '-E') for p in case['patterns']):
        return False
    lines = case['files']['f'].split(b'\n')
    if lines[-1] == b'':
        lines.pop()
    if len(set(lines)) > 500:
        return False
    keep = [x for x in case['options'] if x in ('-E', '-G', '-i', '-x', '-w')]
    argv = [*keep, *(x for p in case['patterns'] for x in ('-e', p)), '-a', '-q']
    alone = {line: subprocess.run([str(tools[1]), *argv], env=env, input=line + b'\n', capture_output=True, timeout=60).returncode == 0
             for line in set(lines)}
    right = {i for i, line in enumerate(lines, 1) if alone[line]}
    ours = subprocess.run([str(tools[0]), '-j', case['threads'], *argv[:-1], '-n', 'f'], cwd=work, env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, timeout=60).stdout
    theirs = subprocess.run([str(tools[1]), *argv[:-1], '-n', 'f'], cwd=work, env=env, stdin=subprocess.DEVNULL,
                            capture_output=True, timeout=60).stdout
    ours, theirs = ({int(line.split(b':', 1)[0]) for line in out.split(b'\n') if line} for out in (ours, theirs))
    return ours == right and theirs != right


def asserts_again(case):
    """Is there an assertion in a repeated group?"""
    return any(re.search(r'\\[bB<>][^(]*\)[*+?{\\]', p) for p in case['patterns'])


def assertion_lost(case, tools, work, env):
    """Known difference 5: in a UTF-8 locale GNU grep forgets an assertion in a repeated group."""
    if env['LC_ALL'] == 'C' or case['options'][0] == '-F' or not all(map(bytes.isascii, case['files'].values())):
        return False
    if not asserts_again(case):
        return False
    here = {**env, 'LC_ALL': 'C'}
    want, got = run_found(tools[1], {**case, 'args': arguments(case)}, work, here, None), run_found(tools[0], {**case, 'args': arguments(case)}, work, env, case['threads'])
    return want[:2] == got[:2]


def spans(tests, line):
    """Beginnings and ends of the longest matches from left to right. `tests` gives the expressions for a match
    with so many bytes after it."""
    found, i = [], 0
    while i < len(line):
        end = next((end for end in range(len(line), i, -1) if any(t.match(line, i) for t in tests(len(line) - end))), None)
        if end:
            found.append((i, end))
        i = end or i + 1
    return found


def matches_missed(case, tools, work, env):
    """Known difference 3, and 5 with -o: GNU grep prints only some of the matches in a line, or one that is too long."""
    chosen = set(case['options'])
    if not {'-o', '--color=always'} & chosen or {'-F', '-w', '-x', '-z'} & chosen or list(case['files']) != ['f']:
        return False
    data = case['files']['f']
    lines = data.split(b'\n')
    if len(set(lines)) > 2000 or max(map(len, lines)) > 300:
        return False

    @functools.lru_cache(None)
    def tests(after):
        return [re.compile(f'(?:{for_python(p, case["options"][0] == "-E")})(?=(?s:.{{{after}}})\\Z)'.encode(), re.I if '-i' in chosen else 0)
                for p in case['patterns']]

    def printed(binary, threads):
        argv = [str(binary), *threads, case['options'][0], *(['-i'] if '-i' in chosen else []), '-a', '-o', '-b']
        return subprocess.run([*argv, *(x for p in case['patterns'] for x in ('-e', p)), 'f'], cwd=work, env=env,
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=60).stdout.split(b'\n')[:-1]
    try:
        known = {line: spans(tests, line) for line in set(lines)}
    except re.error:
        return False
    right, at = [], 0
    for line in lines:
        right += [b'%d:%s' % (at + a, line[a:b]) for a, b in known[line]]
        at += len(line) + 1
    ours, theirs = printed(tools[0], ['-j', case['threads']]), printed(tools[1], [])
    return ours == right and (set(theirs) < set(ours) or asserts_again(case))


def before_border(case, border, ref, work, env):
    """What GNU grep prints if the block with the first NUL byte starts at `border`: exit code, output, and whether
    it says that the rest matches."""
    data = case['files']['f']
    cut = data.rfind(b'\n', 0, border) + 1
    text, rest = data[:cut], data[cut:].replace(b'\0', b'\n')
    left, chosen = None, case['options']
    if '-m' in chosen:
        left = int(chosen[chosen.index('-m') + 1])
    label = ['--label=f'] if case['how'] == 'file' else ['--label=(standard input)']

    def grep(more, less, data):
        argv = [str(ref), *without(chosen, *less), *(x for p in case['patterns'] for x in ('-e', p)), *more]
        return subprocess.run(argv, cwd=work, env=env, input=data, capture_output=True, timeout=60)
    shown = grep(['-a', *label], (), text).stdout
    if left is not None:
        left -= int(grep(['-a', '-c', '-h'], ('-H', '-o', '-m', '-Z', '--color=always'), text).stdout)
    if '-I' in chosen:
        # the file is passed over from there on, unless the search has ended before
        return (0 if left is not None and left <= 0 and case_hits(grep, text) else 1), shown, False
    more = (left is None or left > 0) and grep(['-a', '-q'], ('-m',), rest).returncode == 0
    return (0 if shown or more or (left is not None and case_hits(grep, text)) else 1), shown, more


def case_hits(grep, text):
    return grep(['-a', '-q'], (), text).returncode == 0


def read_less(case, want, got):
    """Known difference 6: GNU grep has read smaller blocks, because of a line of about a page or more."""
    if not {'-q', '-l', '-L'} & set(case['options']):
        return False
    data, start = case['files'][case['names'][0]], case.get('start', 0)
    if (got[3] - start) % BLOCK and got[3] != len(data) or (want[3] - start) % PAGE and want[3] != len(data):
        return False
    return max(map(len, data[start:max(want[3], got[3])].split(b'\0' if '-z' in case['options'] else b'\n'))) > PAGE - 64


def border_moved(case, want, got, tools, work, env):
    """Known difference 1: GNU grep's block with the first NUL byte starts at another page."""
    data = case['files'].get('f', b'')
    first, chosen = data.find(0), case['options']
    # -I after -a takes it back
    as_text = '-a' in chosen and '-I' not in chosen[chosen.index('-a'):]
    if case['names'] != ['f'] or case['how'] == 'pipe' or first < SAFE or as_text or {'-c', '-l', '-L', '-q', '-z'} & set(chosen):
        return False
    results = {}

    def explained(result, border):
        cut = data.rfind(b'\n', 0, border) + 1
        if cut not in results:
            results[cut] = before_border(case, border, tools[1], work, env)
        code, out, message = results[cut]
        return result[1] == out and (result[2] != b'') == message and result[0] == code
    if not explained(got, first // BLOCK * BLOCK):
        return False
    longest = max(map(len, data[:first].split(b'\n')))
    lowest = max(0, first - 2 * BLOCK - 2 * longest)
    return any(explained(want, border) for border in range(first // PAGE * PAGE, lowest - 1, -PAGE))


# ---- Comparing, and making a failure smaller ---------------------------------------------------------------------

class Slow(Exception):
    pass


def gave_up(case, want):
    """Has GNU grep -P stopped at its limit?"""
    return case['options'][0] == '-P' and want[0] == 2 and b"exceeded PCRE's backtracking limit" in want[2]


def same_with(verb, sign, case, got, tools, work, env):
    """Does GNU grep -P give what fgrep has given for a pattern with this sign in it, once the verb is before it?"""
    options, pattern = case['options'], case['patterns'][0]
    if options[0] != '-P' or not re.search(sign, pattern) or len(case['patterns']) > 1:
        return False
    pattern = f'^(?:{pattern})$' if '-x' in options else f'(?<!\\w)(?:{pattern})(?!\\w)' if '-w' in options else pattern
    plain = {**case, 'options': without(options, '-x', '-w'), 'patterns': [verb + pattern]}
    want = run_found(tools[1], {**plain, 'args': arguments(plain)}, work, env, None)
    return got[:2] == want[:2] and (got[2] == b'') == (want[2] == b'')


def start_missed(*found):
    return same_with('(*NO_START_OPT)', r'\(\?=', *found)


def machine_code_wrong(*found):
    return same_with('(*NO_JIT)', r'\(\?>|\)(?:[*+?]|\{[\d,]+\})\+', *found)


def loop_keeps(*found):
    return same_with('(*NO_AUTO_POSSESS)', r'\(\?>', *found)


def difference(case, tools, work, env, tries=1):
    """None if both agree or the difference is known, else both results. `known` counts the latter."""
    env = {**env, 'LC_ALL': case.get('locale', 'C')}
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    found = {**case, 'args': arguments(case)}
    write_found(found, work)
    try:
        want = run_found(tools[1], found, work, env, None)
    except subprocess.TimeoutExpired:
        raise Slow from None
    for _ in range(tries):
        try:
            got = run_found(tools[0], found, work, env, case['threads'])
        except subprocess.TimeoutExpired:
            return want, ('time limit', b'', b'', None)
        if got[:2] != want[:2] or (got[2] == b'') != (want[2] == b''):
            rules = () if case['options'][0] == '-P' else (backref_missed, matches_missed, line_before, assertion_lost)
            faults = (start_missed, machine_code_wrong, loop_keeps)
            if (gave_up(case, want) or any(fault(case, got, tools, work, env) for fault in faults) or any(rule(case, tools, work, env) for rule in rules)
                    or border_moved(case, want, got, tools, work, env)):
                difference.known += 1
                return None
            return want, got
        if got[3] != want[3]:
            if read_less(case, want, got):
                difference.known += 1
                return None
            return want, got
    return None


difference.known = 0


def valid(case):
    """Is there no half of a character that counts as one?"""
    return 'locale' not in case or not any(map(broken, case['files'].values()))


def smaller(case, tools, work, env, seconds=60):
    """Leave out options, patterns, files and parts of the data as long as the results still differ."""
    end = time.monotonic() + seconds
    tries = 1 if case['threads'] == '1' else 4

    def still(changed):
        nonlocal case
        if time.monotonic() > end or (valid(case) and not valid(changed)):
            return False
        try:
            if difference(changed, tools, work, env, tries) is None:
                return False
        except Slow:
            return False
        case = changed
        return True
    for fewer in ('1', '2', '4'):
        if case['threads'] > fewer and still({**case, 'threads': fewer}):
            break
    if case['how'] != 'file':
        still({**case, 'how': 'file'})
    for name in ('locale', 'start'):
        if name in case:
            still({key: value for key, value in case.items() if key != name})
    for option in [x for x in case['options'][1:] if x.startswith('-') and x != '-r']:
        still({**case, 'options': without(case['options'], option)})
    for i in range(len(case['patterns']) - 1, -1, -1):
        if len(case['patterns']) > 1:
            still({**case, 'patterns': case['patterns'][:i] + case['patterns'][i + 1:]})
    for name in [x for x in case['names'] if x not in ('t', 'missing')]:
        if len(case['names']) > 1:
            rest = {k: v for k, v in case['files'].items() if k != name}
            still({**case, 'files': rest, 'names': [x for x in case['names'] if x != name]})
    names = sorted(case['files'])
    step = len(names) // 2
    while step and 't' in case['names']:
        for i in range(0, len(names), step):
            rest = {k: v for k, v in case['files'].items() if k not in names[i:i + step]}
            if rest and len(rest) < len(case['files']):
                still({**case, 'files': rest})
        names = sorted(case['files'])
        step = step // 2 if step > 1 else 0
    for name in sorted(case['files'], key=lambda name: -len(case['files'][name])):
        # the size of a large file mostly matters, so that is made uniform first
        large = len(case['files'][name]) > 100000
        for replace in ([uniform] if large else []) + [lambda part: b'', lambda part: re.sub(rb'[^\n]', b'x', part), lambda part: b'x' * len(part)]:
            step = len(case['files'][name])
            while step > (64 if replace is uniform else 0) and time.monotonic() < end:
                i = 0
                while i < len(case['files'][name]):
                    data = case['files'][name]
                    part = replace(data[i:i + step])
                    if part == data[i:i + step] or not still({**case, 'files': {**case['files'], name: data[:i] + part + data[i + step:]}}):
                        i += step
                    else:
                        i += len(part)
                step //= 2 if step < 64 else 4
    return case


def uniform(part):
    """As many bytes in lines of 64."""
    return ((b'x' * 63 + b'\n') * (len(part) // 64 + 1))[:len(part)]


def literal(data):
    """Python source for the bytes, with long runs written as a product."""
    parts, last = [], 0
    for run in re.finditer(rb'(x{63}\n)\1{2,}|(.{1,16}?)\2{15,}', data, re.S):
        if run.end() - run.start() < 48:
            continue
        if run.start() > last:
            parts.append(repr(data[last:run.start()]))
        unit = run[1] or run[2]
        shown = "(b'x' * 63 + b'\\n')" if run[1] else repr(unit)
        parts.append(f'{shown} * {(run.end() - run.start()) // len(unit)}')
        last = run.end()
    if last < len(data) or not parts:
        parts.append(repr(data[last:]))
    return ' + '.join(parts)


def entry(case):
    files = ', '.join(f'{name!r}: {literal(data)}' for name, data in case['files'].items())
    locale = ''.join(f"{key!r}: {case[key]!r}, " for key in ('locale', 'start') if key in case)
    return (f"    {{{locale}'args': {arguments(case)!r}, 'names': {case['names']!r}, 'how': {case['how']!r}, "
            f"'threads': {case['threads']!r},\n     'files': {{{files}}}}},")


def gnu_grep():
    """The reference: grep, or what Homebrew calls ggrep where grep is another one."""
    found = find_ref_grep()
    other = shutil.which('ggrep')
    return found if is_gnu(found) or not other else Path(other).resolve()


def other_rules(grep):
    """What this GNU grep judges by other tables than the ones that fgrep follows: {reason: [kind or locale]}."""
    rules = {}
    if sys.platform != 'linux':
        rules['the C library here has its own tables of characters'] = ['characters', 'C.UTF-8']
    if b'PCRE2 10.42' not in subprocess.run([str(grep), '-V'], capture_output=True).stdout:
        rules['-P follows PCRE2 10.42'] = ['perl']
    return rules


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('candidate', help='path or name of the fgrep binary')
    parser.add_argument('--cases', type=int, default=1200, help='how many (default %(default)s, about a minute)')
    parser.add_argument('--seed', type=int, default=1)
    parser.add_argument('--kind', choices=KINDS, help='only this kind')
    parser.add_argument('--only', type=int, metavar='NUMBER', help='only this case')
    parser.add_argument('--ref-grep', type=Path, help='the reference (default: grep, or ggrep if that is not GNU grep)')
    args = parser.parse_args()
    tools = resolve_bin(args.candidate), args.ref_grep or gnu_grep()
    version = subprocess.run([str(tools[1]), '--version'], capture_output=True).stdout.split(b'\n')[0].decode()
    if 'GNU grep' not in version:
        raise SystemExit(f'fuzz_fgrep: the reference has to be GNU grep, not {version or tools[1]}')
    left_out = other_rules(tools[1])
    for reason in left_out:
        print(f'NOTE: left out {" and ".join(left_out[reason])}: {reason}')
    left_out = {kind for kinds in left_out.values() for kind in kinds}
    env = {'PATH': os.environ.get('PATH', ''), 'LC_ALL': 'C'}
    failed = slow = skipped = 0
    numbers = [args.only] if args.only is not None else range(args.cases)
    with tempfile.TemporaryDirectory(prefix='fuzz-fgrep-') as root:
        work = Path(root).resolve() / 'work'
        for number in numbers:
            case = generate(args.seed, number, args.kind)
            if case['kind'] in left_out or 'C.UTF-8' in left_out and case.get('locale') == 'C.UTF-8':
                skipped += 1
                continue
            try:
                results = difference(case, tools, work, env)
            except Slow:
                slow += 1
                continue
            if results is None:
                continue
            failed += 1
            print(f'case {number} of seed {args.seed} ({case["kind"]}) differs: exit {results[1][0]} for {results[0][0]}, '
                  f'{len(results[1][1])} for {len(results[0][1])} bytes, messages {results[1][2][:80]!r} for {results[0][2][:80]!r}, '
                  f'standard input left at {results[1][3]} for {results[0][3]}', flush=True)
            if failed <= 5:
                known = difference.known
                text = entry(smaller(case, tools, work, env))
                if len(text) < 20000:
                    print('for FOUND in test_fgrep.py:\n' + text, flush=True)
                else:
                    print(f'too long for test_fgrep.py; again with --seed {args.seed} --only {number}'
                          + (f' --kind {args.kind}' if args.kind else ''), flush=True)
                difference.known = known
    print(f'fuzz_fgrep: {len(numbers)} cases of seed {args.seed} against {version}: {failed} differ, '
          f'{difference.known} known differences, {slow} without an answer from the reference in time'
          + (f', {skipped} left out' if skipped else ''))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
