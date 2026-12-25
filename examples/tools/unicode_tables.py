#!/usr/bin/env python3
"""Writes the Unicode tables of the command-line tools into their source, or checks them.

    unicode_tables.py --ucd DIR FILE.fire ...            writes them
    unicode_tables.py --ucd DIR --check FILE.fire ...    fails if one is not what this script makes
    unicode_tables.py --ucd DIR --libc                   compares what it makes with the C library of this machine
    unicode_tables.py --reread FILE.fire ...             reads the numbers in the tables of the files and writes them again

DIR has the files named in SHA256 of the Unicode Character Database, for example from
https://www.unicode.org/Public/15.1.0/ucd/ or from the package unicode-data of Debian and Ubuntu. Their SHA-256 has
to be the one written down here for the version that a table asks for. GNU awk and GNU grep ask the C library about a
character, so the sets are those of the GNU C library: version 2.39 agrees with 15.1.0 on each character.

A table is the text of the first lit("...") behind a line "-- Unicode VERSION: NAME", with a name from `tables`. It
covers the characters above 127; what holds for the others is code in the tools. A set is a list of ranges, two
numbers each: the distance from the end of the last range, 128 at first, and the size less one. A mapping has four
numbers for each group of characters: the distance from the last character of the group before, how many there are
less one, the step from one to the next less one, and the difference to the other case, doubled, and one more if that
is lower. A step of three stands for pairs of neighbours that change places. A list is its numbers. The table `kinds`
covers all characters from 0 on: runs of characters of one kind, two numbers each: the kind, and how many less one,
with kinds as in KINDS; kind 0 is pairs of a Lu and an Ll, and how many pairs less one. The table `asciiKinds` has
the kinds of the first 128 characters, one byte each, from "0" on. A number is written in base 45,
the highest digit first, with 45 added to all digits but the last. Digit 0 is "!", and the others follow from "#" on,
without the backslash. Each run of the script reads back all it writes and stops if that is something else.

The tables of fjq are those of Oniguruma 6.9.9, the library of jq, as test_fjq.py checks for every character.

Version 14.0.0 is that of PCRE2 10.42, which GNU grep -P asks for \\p. It has tables of its own: `categories` are runs
as in `kinds`, with the general categories as in CATEGORIES. `scripts` are runs, too. Their numbers are those of the
names in `scriptNames`, where a script has all its names in small letters and a bar behind them, and then those of the
sets in `scriptSets`: the number of names, and for each set the script of the characters, how many others use them, and
those. `graphemes` is a list of changes of grapheme break class, each the first code point times 16 plus its class.
Adding 45**4 gives each entry exactly five bytes so the matcher can search it by binary search. `propertyNames` lists
names of binary properties and bidirectional classes. `propertySets` lists their ranges from code point zero, each set
preceded by its encoded length. DIR may have a folder for each version, with the version as its name.
"""
import argparse
import ctypes
import hashlib
import re
import sys
from pathlib import Path

SHA256 = {
    '15.1.0': {
        'UnicodeData.txt': '2fc713e6a31a87c4850a37fe2caffa4218180fadb5de86b43a143ddb4581fb86',
        'DerivedCoreProperties.txt': 'f55d0db69123431a7317868725b1fcbf1eab6b265d756d1bd7f0f6d9f9ee108b',
        'CaseFolding.txt': '4e55acfdc32825a22e87670e9056a3bf94ad7c5400065778e9e10f8314372bcf',
    },
    '14.0.0': {
        'UnicodeData.txt': '36018e68657fdcb3485f636630ffe8c8532e01c977703d2803f5b89d6c5feafb',
        'auxiliary/GraphemeBreakProperty.txt': '97e79f1f8d9cd76d120f2420381a01abc00a7c78a2aa583fa3f9627264a99742',
        'emoji/emoji-data.txt': 'b597836124298b8f7fa076273802840cfc3271a25f5c397a082e120954b82c3c',
        'PropList.txt': '6bddfdb850417a5bee6deff19290fd1b138589909afb50f5a049f343bf2c6722',
        'DerivedCoreProperties.txt': 'e3eddd7d469cd1b0feed7528defad1a1cc7c6a9ceb0ae4446a6d10921ed2e7bc',
        'extracted/DerivedBidiClass.txt': 'e5fe51acc74e3e83b4fb4c7b25f3c34491d6eb8095c9955d0712dafbca7b3c2b',
        'BidiMirroring.txt': '7a5c74cedc1616a9af0a9d22e108ae592d86fe93649c144ae6ba49f193a44122',
        'PropertyAliases.txt': '859d7225f2d2a460b3ccb1d61a7945f8cc219acdf5aa53b66b7a1e4bf6ebfc87',
        'Scripts.txt': '52db475c4ec445e73b0b16915448c357614946ad7062843c563e00d7535c6510',
        'ScriptExtensions.txt': 'd37eedf63ff9c48bac863d5f76862373d6cf5269fd21253d499e2430d638c01d',
        'PropertyValueAliases.txt': 'eb755757e20b72b330b2948df3cf2ff7adb0e31bb060140dc09dafb132ace2cd',
    },
}
# Characters of one kind have the same general category and the same properties behind the +: a alphabetic, u upper
# case, l lower case, t tab, s other white space, 1 a digit of Latin-1 that counts as a word character by itself.
KINDS = ('pairs Lu+au Ll+al Lt+a Lm+a Lm+al Lo+a Lo+al Mn Mn+a Mn+al Mc Mc+a Me Nd Nl+a Nl+au Nl+al No No+1 '
         'Pc Pd Ps Pe Pi Pf Po Sm Sc Sk So So+au So+al Zs+s Zl+s Zp+s Cc Cc+t Cc+s Cf Cs Co Cn').split()
# The first one stands for pairs of a Lu and an Ll.
CATEGORIES = 'pairs Lu Ll Lt Lm Lo Mn Mc Me Nd Nl No Pc Pd Ps Pe Pi Pf Po Sm Sc Sk So Zs Zl Zp Cc Cf Cs Co Cn'.split()
MARK = re.compile(r'\s*-- Unicode (\d+\.\d+\.\d+): (\w+)$')


def read(folder, version):
    """The files of the database as text, or an error if they are not those of the version."""
    texts = {}
    folder = folder / version if (folder / version).is_dir() else folder
    for name, digest in SHA256[version].items():
        data = (folder / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            sys.exit(f'unicode_tables: {folder / name} is not that of Unicode {version}')
        texts[name] = data.decode()
    return texts


def properties(text):
    """The sets of characters by property from a file with lines "FIRST..LAST ; PROPERTY # comment"."""
    found = {}
    for line in text.splitlines():
        line = line.split('#')[0]
        if line.strip():
            span, name = [part.strip() for part in line.split(';')][:2]
            first, _, last = span.partition('..')
            found.setdefault(name, set()).update(range(int(first, 16), int(last or first, 16) + 1))
    return found


def categories(text):
    """The general category of each character that has one, from UnicodeData.txt."""
    found, first = {}, 0
    for line in text.splitlines():
        field = line.split(';')
        code = int(field[0], 16)
        if field[1].endswith(', First>'):
            first = code
            continue
        found.update(dict.fromkeys(range(first or code, code + 1), field[2]))
        first = 0
    return found


def graphemes(texts):
    """Break classes for extended grapheme clusters as matched by PCRE2 10.42."""
    classes = 'Other CR LF Control Extend ZWJ SpacingMark Prepend L V T LV LVT Regional_Indicator Extended_Pictographic'.split()
    data = properties(texts['auxiliary/GraphemeBreakProperty.txt'])
    data['Extended_Pictographic'] = properties(texts['emoji/emoji-data.txt'])['Extended_Pictographic']
    kinds = bytearray(0x110000)
    for name, points in data.items():
        kind = classes.index(name)
        for point in points:
            kinds[point] = kind
    return [45**4 + point * 16 + kind for point, kind in enumerate(kinds) if not point or kind != kinds[point - 1]]


def property_sets(texts):
    """The binary properties and bidirectional classes of PCRE2 10.42, including their aliases."""
    names, ranges, sets = [], [], {}

    def include(aliases, points):
        names.append(' '.join(dict.fromkeys(a.lower().replace('_', '') for a in aliases)) + '|')
        data, end = [], 0
        for point in sorted(points):
            if data and point == end:
                data[-1] += 1
            else:
                data.extend((point - end, 0))
            end = point + 1
        ranges.append(sum(len(number(n)) for n in data))
        ranges.extend(data)

    for file in ('PropList.txt', 'DerivedCoreProperties.txt', 'emoji/emoji-data.txt'):
        sets.update(properties(texts[file]))
    # PCRE2 10.42 uses the characters with an explicit mirroring partner, a subset of Bidi_Mirrored.
    sets['Bidi_Mirrored'] = set().union(*properties(texts['BidiMirroring.txt']).values())
    for line in texts['PropertyAliases.txt'].partition('# Binary Properties')[2].splitlines():
        fields = [part.strip() for part in line.split('#')[0].split(';')]
        if len(fields) > 1 and fields[1] in sets and not fields[1].startswith('Other_') and fields[1] != 'Hyphen':
            include(fields, sets[fields[1]])
    bidi = properties(texts['extracted/DerivedBidiClass.txt'])
    # The default in DerivedBidiClass.txt for characters not listed is Left_To_Right.
    bidi['L'] = set(range(0x110000)).difference(*(points for name, points in bidi.items() if name != 'L'))
    for name, points in bidi.items():
        include([prefix + name for prefix in ('bc:', 'bc=', 'bidiclass:', 'bidiclass=')], points)
    return {'propertyNames': ''.join(names), 'propertySets': ranges}


def pcre_tables(texts):
    """The tables for the properties of PCRE2."""
    category = categories(texts['UnicodeData.txt'])
    names = {'Unknown': ['zzzz', 'unknown']}
    for line in texts['PropertyValueAliases.txt'].splitlines():
        field = [part.strip() for part in line.split('#')[0].split(';')]
        if field[0] == 'sc' and field[1] not in ('Hrkt', 'Zzzz'):
            names[field[2]] = [re.sub('[-_ ]', '', name.lower()) for name in dict.fromkeys(field[1:])]
    short = {name: script for script, some in names.items() for name in some}
    script, users = ['Unknown'] * 0x110000, [()] * 0x110000
    for name, codes in properties(texts['Scripts.txt']).items():
        for c in codes:
            script[c] = name
    for some, codes in properties(texts['ScriptExtensions.txt']).items():
        for c in codes:
            users[c] = tuple(short[name.lower()] for name in some.split())
    each = [(own, more) if more else own for own, more in zip(script, users)]
    often = {}
    for c, key in enumerate(each):
        often[key] = often.get(key, 0) + (c == 0 or each[c - 1] != key)
    for name in names:
        often.setdefault(name, 0)
    # the sets come last, and what has the most runs gets the shortest numbers
    order = sorted(often, key=lambda key: (isinstance(key, tuple), -often[key], str(key)))
    number_of = {key: i + 1 for i, key in enumerate(order)}
    sets = [key for key in order if isinstance(key, tuple)]
    return {
        **property_sets(texts),
        'graphemes': graphemes(texts),
        'categories': [CATEGORIES.index(category.get(c, 'Cn')) for c in range(0x110000)],
        'scripts': [number_of[key] for key in each],
        'scriptNames': ''.join(' '.join(names[key]) + '|' for key in order if not isinstance(key, tuple)),
        'scriptSets': [len(names)] + [n for own, more in sets for n in (number_of[own], len(more), *(number_of[name] for name in more))],
    }


def tables(texts):
    """All sets and mappings by name."""
    if 'Scripts.txt' in texts:
        return pcre_tables(texts)
    category, blank, to_upper, to_lower, first = {}, set(), {}, {}, 0
    for line in texts['UnicodeData.txt'].splitlines():
        field = line.split(';')
        code = int(field[0], 16)
        if field[1].endswith(', First>'):
            first = code
            continue
        for c in range(first or code, code + 1):
            category[c] = field[2]
        first = 0
        if field[2] == 'Zs' and '<noBreak>' not in field[5]:
            blank.add(code)
        if field[12]:
            to_upper[code] = int(field[12], 16)
        if field[13]:
            to_lower[code] = int(field[13], 16)
    core = properties(texts['DerivedCoreProperties.txt'])
    fold, full = {}, {}
    for line in texts['CaseFolding.txt'].splitlines():
        if line and line[0] != '#':
            code, status, to = [part.strip() for part in line.split(';')][:3]
            to = [int(c, 16) for c in to.split()]
            if status in 'CS':
                fold[int(code, 16)] = to[0]
            elif status == 'F':
                full[int(code, 16)] = to
    alike = {}
    for code, to in fold.items():
        alike.setdefault(to, {to}).add(code)

    def kind(c):
        name = category.get(c, 'Cn')
        marks = 'a' * (c in core['Alphabetic']) + 'u' * (c in core['Uppercase']) + 'l' * (c in core['Lowercase'])
        marks += '1' * (name == 'No' and c < 256)
        marks += 't' if c == 9 else 's' if name in ('Zs', 'Zl', 'Zp') or c in (10, 11, 12, 13, 133) else ''
        return KINDS.index(name + '+' * bool(marks) + marks)

    def of(*names):
        return {c for c, name in category.items() if name in names}

    alpha = core['Alphabetic'] | of('Nd')
    ends = of('Zl', 'Zp')
    return {
        'alpha': alpha,                                  # and alnum
        'punct': set(category) - alpha - blank - ends - of('Cc', 'Cs'),  # graph is alpha and punct, print also blank
        'upperOnly': core['Uppercase'] - set(to_lower),  # upper is this and what toLower changes
        'lowerOnly': core['Lowercase'] - set(to_upper),  # lower is this and what toUpper changes
        'blank': blank,                                  # space is this and U+2028, U+2029
        'cntrl': of('Cc') | ends,
        'toUpper': to_upper,
        'toLower': to_lower,
        'kinds': [kind(c) for c in range(0x110000)],
        'asciiKinds': ''.join(chr(48 + kind(c)) for c in range(128)),
        'fold': fold,                                    # the one character a character folds to
        'nextCase': {c: after for some in alike.values()  # goes round the characters that fold to the same
                     for c, after in zip(sorted(some), sorted(some)[1:] + [min(some)])},
        # The characters that fold to several, each of them once: itself folded, and the two or three, or 0
        'fullFold': [n for code in sorted({fold.get(c, c) for c in full}) for n in [code, *full[code], 0][:4]],
    }


def compare(made):
    """Prints how the C library of this machine differs from the tables, and returns in how many characters."""
    libc = ctypes.CDLL(None)
    if not libc.setlocale(ctypes.c_int(0), b'C.UTF-8'):
        sys.exit('unicode_tables: there is no locale C.UTF-8')
    libc.gnu_get_libc_version.restype = ctypes.c_char_p
    print('GNU C library', libc.gnu_get_libc_version().decode())
    ends = {0x2028, 0x2029}
    classes = {
        'alpha': made['alpha'], 'alnum': made['alpha'], 'punct': made['punct'], 'cntrl': made['cntrl'],
        'upper': made['upperOnly'] | set(made['toLower']), 'lower': made['lowerOnly'] | set(made['toUpper']),
        'blank': made['blank'], 'space': made['blank'] | ends, 'digit': set(), 'xdigit': set(),
        'graph': made['alpha'] | made['punct'], 'print': made['alpha'] | made['punct'] | made['blank'],
    }
    codes, wrong = range(128, 0x110000), 0

    def report(name, table, differ):
        size = sum(c > 127 for c in table)
        print(f'{name}: {size} characters, {len(differ)} differ', *(f'U+{c:04X}' for c in differ[:8]))
        return len(differ)

    for name, members in classes.items():
        test = getattr(libc, 'isw' + name)
        wrong += report(name, members, [c for c in codes if bool(test(c)) != (c in members)])
    for name, change in (('toUpper', libc.towupper), ('toLower', libc.towlower)):
        wrong += report(name, made[name], [c for c in codes if change(c) != made[name].get(c, c)])
    return wrong


def number(value):
    digits = [value % 45]
    while value := value // 45:
        digits.append(value % 45 + 45)
    return ''.join('!' if d == 0 else chr(d + 34 + (d + 34 >= 92)) for d in reversed(digits))


def numbers(text):
    """What `number` wrote, read as the tools do it."""
    out, value = [], 0
    for c in text.encode():
        digit = c - 35 if c >= 93 else c - 34 if c >= 35 else 0
        if digit >= 45:
            value = (value + digit - 45) * 45
        else:
            out.append(value + digit)
            value = 0
    return out


def decode(text, like):
    """The table of the text, which has the form of `like`."""
    read = numbers(text)
    if isinstance(like, list) and len(like) < 0x110000:
        return read
    if isinstance(like, list):
        out = []
        for kind, n in zip(read[::2], read[1::2]):
            out += [kind] * (n + 1) if kind else [1, 2] * (n + 1)
        return out
    out, last = {}, 128
    size = 4 if isinstance(like, dict) else 2
    for i in range(0, len(read), size):
        first, n = last + read[i], read[i + 1] + 1
        step, shift = (read[i + 2] + 1, read[i + 3]) if size == 4 else (1, 0)
        for k in range(n):
            c = first + k * (step if step < 3 else 1)
            out[c] = c + (1 - k % 2 * 2 if step == 3 else shift // 2 * (1 - shift % 2 * 2))
        last = c
    return out if size == 4 else set(out)


def reread(paths):
    """The number of tables in the files, after a check that they have nothing but whole numbers."""
    count = 0
    for path in paths:
        name = None
        for line in path.read_text().split('\n'):
            if mark := MARK.match(line):
                name = mark.group(2)
            elif name and (literal := re.search(r'lit\("([^"]*)"\)', line)):
                text = literal.group(1)
                if name not in ('asciiKinds', 'scriptNames', 'propertyNames') and ''.join(map(number, numbers(text))) != text:
                    sys.exit(f'unicode_tables: {path}: {name} is not read as it was written')
                count, name = count + 1, None
    return count


def selftest():
    """Every digit in every place, and numbers of all lengths."""
    text = ''.join(map(number, range(45 ** 2 * 45)))
    if numbers(text) != list(range(45 ** 3)) or len(set(text)) != 90 or set(text) & set('"\\\n'):
        sys.exit('unicode_tables: numbers are not read as they were written')


def encode(table):
    if isinstance(table, str):
        return table
    text = encoded(table)
    want = table if isinstance(table, list) else {c for c in table if c > 127}
    want = {c: table[c] for c in want} if isinstance(table, dict) else want
    if decode(text, table) != want:
        sys.exit('unicode_tables: a table is not read as it was written')
    return text


def encoded(table):
    out, last, i = [], 128, 0
    if isinstance(table, list) and len(table) < 0x110000:
        return ''.join(map(number, table))
    if isinstance(table, list):
        while i < len(table):
            n = 1
            if table[i:i + 2] == [1, 2] and table[i + 1:i + 3] != [2, 2]:
                while table[i + 2 * n:i + 2 * n + 2] == [1, 2] and table[i + 2 * n + 2:i + 2 * n + 3] != [2]:
                    n += 1
                out += [number(0), number(n - 1)]
                i += 2 * n
                continue
            while table[i + n:i + n + 1] == [table[i]]:
                n += 1
            out += [number(table[i]), number(n - 1)]
            i += n
        return ''.join(out)
    codes = sorted(c for c in table if c > 127)
    while i < len(codes):
        first, step, n = codes[i], 1, 1
        if isinstance(table, dict):
            shift = table[first] - first
            for wanted in (1, 2):
                j = i + 1
                while j < len(codes) and codes[j] - codes[j - 1] == wanted and table[codes[j]] - codes[j] == shift:
                    j += 1
                if j - i > n:
                    n, step = j - i, wanted
            j = i
            while table[codes[j]] == codes[j] + 1 and table.get(codes[j] + 1) == codes[j]:
                j += 2
                if j >= len(codes) or codes[j] != codes[j - 1] + 1:
                    break
            if j - i > n:
                n, step, shift = j - i, 3, 0
        else:
            while i + n < len(codes) and codes[i + n] == first + n:
                n += 1
        out += [number(first - last), number(n - 1)]
        if isinstance(table, dict):
            out += [number(step - 1), number(2 * abs(shift) + (shift < 0))]
        last = first + (n - 1) * (step if step < 3 else 1)
        i += n
    return ''.join(out)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--ucd', type=Path, help='folder with the files of the database')
    parser.add_argument('--check', action='store_true', help='write nothing, and fail if a table differs')
    parser.add_argument('--libc', action='store_true', help='compare the tables with the C library of this machine')
    parser.add_argument('--reread', action='store_true', help='check that the numbers in the files are read as written')
    parser.add_argument('files', type=Path, nargs='*')
    args = parser.parse_args()
    made, wrong, count = {}, 0, 0
    selftest()
    if args.reread:
        print(f'unicode_tables: {reread(args.files)} tables are read as they were written')
        return
    if not args.ucd:
        parser.error('--ucd is needed')
    if args.libc:
        raise SystemExit(compare(tables(read(args.ucd, '15.1.0'))) != 0)
    for path in args.files:
        lines, before = path.read_text().split('\n'), wrong
        wanted = None
        for i, line in enumerate(lines):
            if mark := MARK.match(line):
                wanted = mark.groups()
            elif wanted and (literal := re.search(r'lit\("([^"]*)"\)', line)):
                version, name = wanted
                if version not in made:
                    made[version] = tables(read(args.ucd, version))
                text = encode(made[version][name])
                count += 1
                if text != literal.group(1):
                    wrong += 1
                    note = f' is not that of Unicode {version}' if args.check else f': {len(text)} bytes'
                    print(f'{path}:{i + 1}: {name}{note}')
                    lines[i] = line[:literal.start(1)] + text + line[literal.end(1):]
                wanted = None
        if wrong > before and not args.check:
            path.write_text('\n'.join(lines))
    print(f'unicode_tables: {count} tables, {wrong} ' + ('differ' if args.check else 'written'))
    if args.check and (wrong or not count):
        raise SystemExit(1)


if __name__ == '__main__':
    main()
