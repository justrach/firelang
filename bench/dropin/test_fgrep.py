"""Strict differential conformance suite for fgrep (drop-in replacement for grep).

Known differences from GNU grep 3.11, found by fuzzing. No check here covers them, so a pass does not mean
that these cases agree:

- GNU grep reuses its enlarged input buffer across files. On Linux fgrep models GNU grep 3.11's default
  C-locale page offset on glibc 2.39. A different allocator or pattern can change that offset. Near a page
  boundary this can change how much text precedes a binary match in a later file.
- -w with -o and several patterns, one of them with a back-reference: when a match is not a whole word, GNU
  measures the next try from where the search began and can skip a later match. `grep -w -o -E -e '(c) \\1b'
  -e 'a.' -e .` prints C and _ for the line "C.a._"; fgrep prints a, too.
- A back-reference to a group that may repeat zero times: `grep -E '(ab){0,2}\\1'` finds nothing in "abab",
  where fgrep, as POSIX describes it, finds "abab". The same with a group that has to repeat, if its text can be
  empty: `grep -E '(a*){2}x\\1'` finds nothing in "x", but `(a*)(a*)x\\2` does. And with a group that has such a
  one in it: `((a*)+)x\\1` finds nothing in "x" either.
- Two back-references to a group that may repeat: `printf 'b1b\\n' | grep -E '^(b*)*1\\1\\1$'` finds "b1b", though the line would
  have to end with twice the text of the group. GNU grep takes b for one of them and nothing for the other.
- In a UTF-8 locale: a range with an end that is not ASCII, like [а-я], goes by code point; GNU grep sorts by the
  locale or reports an invalid collation character. A UTF-8 locale that is not installed is UTF-8 all the same, not C.
  U+1C80 to U+1C88, old forms of Cyrillic letters, stand for themselves only, also with -i. GNU grep does not select
  a line for them either, but in a line that is selected -o prints them as a match for the letter.
- An assertion in a repeated group: `printf 'b bsb\\n' | grep -o -E '(b+\\>.){2}'` prints "b bs" in a UTF-8 locale, but nothing
  with the group written twice, or in the locale C.
- In a UTF-8 locale GNU grep can find a match for a pattern with a back-reference in a line only because of the lines
  before it: `printf 'b\\n-\\n' | grep -E '(x*).\\1\\>'` selects both lines, but `-` alone does not match.
- Trailing context after a line that is not printed because a part of it is no character starts behind the last line
  that was printed. Where GNU grep forgets that line, at the end of a buffer, it starts from there.
- Numbers above U+10FFFF, which are no characters: GNU grep does not select a line for them where the pattern has a dot,
  but prints them as a match for it once the line is selected. So does fgrep. The two differ about some of these
  lines if there is a back-reference, or something like \\W next to the dot.
- With -q, -l and -L GNU grep leaves standard input where the last of its reads has ended. It reads 96 KiB at a time,
  but behind a line of several KiB that a read has cut it can be less, depending on where malloc has put the buffer.
  fgrep leaves it at the end of a block of 96 KiB.
- -z and a file in which one of GNU grep's reads brings nothing but NUL bytes: it drops them all, though the first one may
  end a line, and that line then goes on behind them. Its reads have different sizes, so this comes and goes.

-P follows PCRE2 10.42, which GNU grep 3.11 uses in Ubuntu 24.04. There \\w, \\d, \\s, \\b and [[:alpha:]] know
only ASCII in a UTF-8 locale as well, and -i knows all letters; later versions differ. The known differences:

- \\p and \\P use Unicode 14.0.0 as in PCRE2 10.42, including scripts, general categories, binary properties and bidi classes.
- Refused with exit code 2 and a message that names it: \\G, \\C, recursion and calls of groups with
  the conditions about them, (?(DEFINE)...) and (?(VERSION...)...), verbs like (*FAIL) or (*UCP), callouts, (?J), (?xx), a
  back-reference inside its own group or in a group that looks behind, and the interval {65535}.
- Where GNU grep gives up with "exceeded PCRE's backtracking limit" and exit code 2, as for (a+)+$ and a line of 60 KB,
  fgrep has the answer. The same with patterns of some 10,000 characters for which GNU grep says "regular
  expression is too large".
- `printf 'cb\\n' | grep -P '(?=cb)x?c'` finds nothing, because PCRE2 looks for the last c behind the first one, which the
  group that looks ahead has named already. With (*NO_START_OPT) before it the pattern is found, and so it is by fgrep.
- `printf xxccb | grep -P '(?>.+b|)cc'` finds "cc", though the group has taken "ccb" and does not give it back. That is the
  machine code of PCRE2. With (*NO_JIT) before the pattern its interpreter finds nothing, and neither does fgrep.
- `printf xbb | grep -P 'x(?:b*(?>|cc))b'` finds nothing, because PCRE2 thinks that b* need not give anything back there.
  With (*NO_AUTO_POSSESS) before it the pattern is found, and so it is by fgrep.
"""
import argparse
import itertools
import os
from pathlib import Path
import random
import re
import resource
import shutil
import subprocess
import sys
import tempfile
import termios
import time
import unicodedata

if __package__:
    from .pipe_run import run_with_input
else:
    from pipe_run import run_with_input


def resolve_bin(arg):
    path = Path(arg)
    if path.exists() or os.sep in arg:
        return path.resolve()
    found = shutil.which(arg)
    if not found:
        raise SystemExit(f'candidate binary not found: {arg}')
    return Path(found).resolve()


def find_ref_grep():
    for candidate in ('/usr/bin/grep', 'grep'):
        found = shutil.which(candidate)
        if found:
            return Path(found).resolve()
    raise SystemExit('reference grep binary not found')


def is_ripgrep(candidate):
    for name in ('/opt/homebrew/bin/rg', 'rg'):
        found = shutil.which(name)
        if found and os.path.samefile(candidate, found):
            return True
    return False


def is_gnu(grep):
    version = subprocess.run([str(grep), '--version'], capture_output=True).stdout
    return b'GNU grep' in version


def make_env(empty_home):
    return {
        'PATH': '/usr/bin:/bin:/opt/homebrew/bin',
        'HOME': str(empty_home),
        'XDG_CONFIG_HOME': str(empty_home),
        'RIPGREP_CONFIG_PATH': '/dev/null',
        'LC_ALL': 'C',
        'LANG': 'C',
        'NO_COLOR': '1',
    }


def run_tool(binary, args, cwd, env, stdin_data=None):
    return run_with_input(
        [str(binary), *args],
        cwd=cwd,
        env=env,
        input=stdin_data if stdin_data is not None else b'',
        capture_output=True,
        timeout=30,
    )


# A few words among many empty lines.
EMPTY = b'a a\nxyz\nab\nb b\n' + b'\n' * 7 + b'_x9k\n' + b'\n' * 3

# Cases of the kind that fuzz_fgrep.py prints for a difference: 'how' is file, stdin or pipe, and `files` is what to
# search. Standard input is read from 'start' on, if there is one. Each of these has told a broken fgrep from a right one. The searches for places that stand out are only
# planned for more than 8 KiB, and only what is well before the end of the file is searched with them.
FOUND = [
    # what selects lines may leave out the beginning of a match, but -o prints all of it
    {'args': ['-E', '-o', '-e', 'a+bc'], 'names': ['f'], 'how': 'file', 'threads': '1',
     'files': {'f': b'the quick, brown fox; 3 dogs. a1 b_2 ab ba\n' * 205 + b'xaaabc aabc\n' + b'the quick, brown fox; 3 dogs. a1 b_2 ab ba\n' * 205}},
    {'args': ['-E', '-o', '-e', '[0-9]?_(ab|x)*'], 'names': ['f'], 'how': 'file', 'threads': '2',
     'files': {'f': b'- , ; :\n' * 1200 + b'a 9_abxab 77_x\n' + b'- , ; :\n' * 1200}},
    {'args': ['-E', '-o', '-e', 'needle[0-9]*'], 'names': ['f'], 'how': 'pipe', 'threads': '1',
     'files': {'f': b'0 12 345. 6789, 01 a\n' * 450 + b'a needle12 needle3\n' + b'0 12 345. 6789, 01 a\n' * 450}},
    # runs of one class: their length, and what else they are made of
    {'args': ['-E', '-e', '[ab]{20}_'], 'names': ['f'], 'how': 'file', 'threads': '1',
     'files': {'f': b'ab b a aab x abba\n' * 500 + b'a' * 20 + b'_\n' + b'ab b a aab x abba\n' * 500}},
    {'args': ['-E', '-o', '-e', '[0-9]{20}[ab]'], 'names': ['f'], 'how': 'file', 'threads': '1',
     'files': {'f': b'0 12 345. 6789, 01 a\n' * 450 + b'01' * 10 + b'a\n' + b'0 12 345. 6789, 01 a\n' * 450}},
    {'args': ['-E', '-c', '-e', '[0-9]{8}[a-z0-9]{8}'], 'names': ['f'], 'how': 'file', 'threads': '1',
     'files': {'f': b'0 12 345. 6789, 01 a\n' * 450 + b'abcdefgh12345678\n12345678abcdefgh\n' + b'0 12 345. 6789, 01 a\n' * 450}},
    {'args': ['-E', '-o', '-e', '[a-c]{3}'], 'names': ['f'], 'how': 'file', 'threads': '1',
     'files': {'f': b'- , ; :\n' * 1200 + b'abcabcab Q abc\n' + b'- , ; :\n' * 1200}},
    # -w: no match begins inside a word, and an empty one counts, although it is not printed
    {'args': ['-E', '-o', '-w', '-e', '[ab]+1?'], 'names': ['f'], 'how': 'file', 'threads': '1',
     'files': {'f': b'xab ab1 1ab a_ab ab\n'}},
    {'args': ['-E', '-o', '-w', '-e', 'b?\\.?'], 'names': ['f'], 'how': 'file', 'threads': '1', 'files': {'f': b'a  b.a\n'}},
    # a hit of one word is not the end of the search for the other
    {'args': ['-F', '-i', '-e', 'abcabcabd', '-e', 'Zq'], 'names': ['f'], 'how': 'file', 'threads': '1',
     'files': {'f': b'a' * 1149 + b'Zq' + b'a' * 2115 + b'\n' + b'a' * 863 + b'\n' + b'a' * 629 + b'\n' + b'a' * 163 + b'\n'
                    + b'a' * 303 + b'\n' + b'a' * 698}},
    # a back-reference repeats the text of its group in any case, and not the assertions in it
    {'args': ['-E', '-i', '-e', '(a|b)\\1'], 'names': ['f'], 'how': 'file', 'threads': '1', 'files': {'f': b'aA\nab\nxBb\n'}},
    {'args': ['-E', '-e', '(\\<a|b)\\1'], 'names': ['f'], 'how': 'file', 'threads': '1', 'files': {'f': b'aa\nab\nxaa\nbb\n'}},
    # a loop in front of or behind a back-reference: it may end at each place that lets the rest go on, it ends where
    # a byte does not belong to it, and it may take the line to its end
    {'args': ['-E', '-e', '(a\\w*).\\1'], 'names': ['f'], 'how': 'file', 'threads': '1', 'files': {'f': b'axa\nabxab\nax\n'}},
    {'args': ['-E', '-e', '^([ab])c*\\1'], 'names': ['f'], 'how': 'file', 'threads': '1', 'files': {'f': b'abxa\naccca\nacb\n'}},
    {'args': ['-E', '-e', '(a)\\1b*$'], 'names': ['f'], 'how': 'file', 'threads': '1', 'files': {'f': b'aabb\naab x\naa\n'}},
    {'args': ['-E', '-o', '-e', '(a)\\1b*'], 'names': ['f'], 'how': 'file', 'threads': '1', 'files': {'f': b'aabb\n'}},
    # two bytes may be all of a word, but not where its line begins or ends
    *({'args': args, 'names': ['f'], 'how': 'file', 'threads': '1',
       'files': {'f': EMPTY * 600 + b'xab\nabx\n' + EMPTY * 600}}
      for args in (['-c', '-x', '-e', 'ab', '-e', '_x9k'], ['-c', '-e', '^ab', '-e', '_x9k'], ['-c', '-e', 'ab$', '-e', '_x9k'])),
]


def write_found(case, work):
    for name, data in case['files'].items():
        path = work / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def run_found(binary, case, work, env, threads):
    """Exit code, output, messages, and the place where standard input is left if that is a file, for one case.
    `threads` is None for the reference."""
    argv = [str(binary), *([] if threads is None else ['-j', threads]), *case['args']]
    data = case['files'][case['names'][0]] if case['how'] == 'pipe' else None
    source = open(work / case['names'][0], 'rb', buffering=0) if case['how'] == 'stdin' else subprocess.DEVNULL if data is None else None
    place = None
    try:
        if case['how'] == 'stdin':
            source.seek(case.get('start', 0))
        done = subprocess.run(argv + case['names'] if case['how'] == 'file' else argv, cwd=work, env=env, timeout=30,
                              capture_output=True, **({'stdin': source} if data is None else {'input': data}))
        if case['how'] == 'stdin':
            place = source.tell()
    finally:
        if case['how'] == 'stdin':
            source.close()
    return done.returncode, done.stdout, done.stderr, place


def check_found(candidate, ref_grep, root, env):
    for number, case in enumerate(FOUND):
        work = root / f'found{number}'
        work.mkdir()
        write_found(case, work)
        place = {**env, 'LC_ALL': case.get('locale', 'C')}
        want = run_found(ref_grep, case, work, place, None)
        for threads in dict.fromkeys(('1', case['threads'])):
            got = run_found(candidate, case, work, place, threads)
            if got[:2] != want[:2] or (got[2] == b'') != (want[2] == b'') or got[3] != want[3]:
                raise AssertionError(f'FOUND[{number}], threads {threads}, {case["args"]}: exit {got[0]} for {want[0]}, '
                                     f'{got[1][:200]!r} for {want[1][:200]!r}, messages {got[2][:80]!r} for {want[2][:80]!r}, '
                                     f'standard input left at {got[3]} for {want[3]}')
    return len(FOUND)


def check_nul_bytes(candidate, ref_grep, root, env):
    """NUL bytes that end lines, next to every other byte, at every place in a word and with every length of the rest.
    `-c ''` counts them, so one byte too many or too few changes the number; `-c -x` counts the lines whose other bytes
    are all as they were."""
    place = root / 'nul_bytes'
    place.mkdir()
    files = {}
    for value in range(256):  # each byte value at each place of a word, alone and after a NUL byte
        byte = bytes([value])
        files[f'v{value:03}'] = b'\0' + b''.join(before + byte + b'a' * (23 - at) for before in (b'', b'\0') for at in range(8)
                                               for before in [b'b' * at + before])
    for length in range(40):  # the rest behind the last whole word
        files[f'n{length:02}'] = b'\0' * length
        files[f'r{length:02}'] = b'\0' + bytes(0 if at * 7 % 5 < 2 else 0x80 | at for at in range(length))
    for name, data in files.items():
        (place / name).write_bytes(data)
    passed = 0
    for args in (['-c', ''], ['-c', '^$'], ['-c', 'a$'], ['-a', '-c', ''], ['-a', '-n', '-o', 'a$'], ['-z', '-c', '']):
        names = sorted(files)
        want = run_threads(ref_grep, [*args, *names], None, place, env)[:2]
        got = run_threads(candidate, [*args, *names], None, place, env)[:2]
        if got != want:
            bad = [line for line, right in zip(got[1].splitlines(), want[1].splitlines()) if line != right]
            raise AssertionError(f'NUL bytes {args}: exit {got[0]} for {want[0]}, first wrong {bad[:3]}')
        passed += len(names)
    for value in range(1, 256):
        if value != 10:
            byte = b'\\^' if value == 94 else b'[' + bytes([value]) + b']'
            args = ['-c', '-x', '-E', b'b*(' + byte + b'a*)?', f'v{value:03}']
            want = run_threads(ref_grep, args, None, place, env)[:2]
            got = run_threads(candidate, args, None, place, env)[:2]
            if got != want or want[0] != 0:
                raise AssertionError(f'NUL bytes next to byte {value}: {got} for {want}')
            passed += 1
    return passed


def check_first_match(candidate, ref_grep, root, env):
    """Which files have a match, where the first one can be before, behind or across NUL bytes, in lines of any length."""
    place = root / 'first_match'
    place.mkdir()
    rng = random.Random(23)
    pieces = [b'ab', b'a\0b', b'xab', b'abx', b'a', b'b', b'\0', b'\0\0\0', b'\n', b'\n', b' ', b'the quick brown fox', b'\n\nab\n', b'\0ab\0', b'\0ab', b'ab\0',
              b'\na\0b\n', b'\na\0b\n', b'\nxa\0b\0-a\0bx\n', b'a\nb', b'\xe9', b'-' * 70]
    names = []
    for number in range(120):
        few = rng.sample(pieces, rng.randint(1, 5))
        size = rng.choice([0, 1, 5, 60, 700, 9000, 9000, 100000, 400000, 450000])
        fill = rng.choice([b'x', b'x\n', b'lorem ipsum\n', b'x\0', b'\0', b'lorem \0 ipsum \n', b'lorem ipsum '])
        data = bytearray((fill * (size // len(fill) + 1))[:size])
        for _ in range(rng.choice([0, 1, 1, 2, 6])):
            at = rng.choice([0, size, 98304, 196608, 393216, rng.randint(0, size)]) + rng.randint(-3, 3)
            at = max(0, min(size, at))
            data[at:at] = b''.join(rng.choice(few) for _ in range(rng.randint(1, 4)))
        names.append(f'f{number:03}')
        (place / names[-1]).write_bytes(data)
    for number, lines in enumerate((10, 5000, 5400, 5600, 7500, 8100, 8300, 17000)):  # a match first, and a NUL byte 12 bytes a line later
        names.append(f'g{number}')
        (place / names[-1]).write_bytes(b'ab a.b\n' + b'lorem ipsum\n' * lines + b'\0\n' + b'lorem ipsum\n' * 9000)
    passed = 0
    patterns = [['ab'], ['a.b'], ['a[^x]b'], ['-w', 'ab'], ['-x', 'ab'], ['^ab'], ['ab$'], ['-i', 'AB'], ['-v', 'x'], ['-v', '-e', 'x', '-e', '^$'], ['-e', 'ab', '-e', 'fox'],
                ['-E', '(a|b)\\1|bab'], ['-E', 'a+b*'], ['x$'], ['']]
    for pattern in patterns:
        for flags in (['-l'], ['-L', '-c'], ['-l', '-a'], ['-l', '-z'], ['-l', '-n', '-A', '2']):
            args = [*flags, *pattern, *names]
            want = run_threads(ref_grep, args, None, place, env)
            for threads in ('1', '4'):
                got = run_threads(candidate, args, threads, place, env)
                if got != want:
                    raise AssertionError(f'first match {flags} {pattern}, threads {threads}: exit {got[0]} for {want[0]}, files that differ: '
                                         f'{sorted(set(got[1].split()) ^ set(want[1].split()))[:5]}')
                passed += len(names)
        # what GNU grep says with -I about a NUL byte behind the first block depends on the files before
        for flags in (['-q'], ['-l', '-I']):
            for name in names[::9] + names[-8:]:
                args = [*flags, *pattern, name]
                want, got = (run_threads(tool, args, None, place, env) for tool in (ref_grep, candidate))
                if got != want:
                    raise AssertionError(f'first match {args}: {got} for {want}')
                passed += 1
    return passed


def check_vain_starts(candidate, root, env):
    """A line where -o could begin at every byte takes no longer for that. GNU grep would need more than ten minutes."""
    (root / 'starts.txt').write_bytes(b'a' * 400000 + b' ab\n')
    got = run_tool(candidate, ['-o', '-E', 'a+b', 'starts.txt'], root, env)
    if (got.returncode, got.stdout, got.stderr) != (0, b'ab\n', b''):
        raise AssertionError(f'starts.txt: exit {got.returncode}, {got.stdout[:60]!r}, {got.stderr[:80]!r}')
    return 1


def check_long_references(candidate, ref_grep, root, env):
    """Back-references in lines of some hundred characters: how many ways there are to try must not decide about the time.

    Each of these takes GNU grep about a second at most. Tried one after the other, the ways to match the first pattern
    in 800 bytes take 19 seconds, in twice as many more than a minute.
    """
    rng = random.Random(11)

    def text(size, letters):
        return ''.join(rng.choice(letters) for _ in range(size))

    letters = 'abcdefghijklmnopqrstuvw'
    lines = [text(1500, 'abcdefgh xyz_'), text(400, 'ab'), 'a' * 300, text(700, letters[:16]) + 'Z', ' '.join(text(rng.randint(2, 6), letters[:10]) for _ in range(250)),
             f'{text(300, letters)} needle {text(900, letters)} neeDle {text(300, letters)} NEEDLE', 'é'.join(text(9, 'abcdef') for _ in range(80)),
             'x\u212a' + text(200, 'kK\u212as\u017f ') + 'x', text(200, 'aéàb') + 'é' + text(300, 'éà bA')]
    words = [text(rng.randint(2, 6), letters[:10]) for _ in range(60)]
    lines += [' '.join([*words, words[-1], 'end']), text(20, letters[:10]) + 'ZZ%' + text(700, letters[:10])]
    (root / 'references.txt').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    patterns = ['\\b([^a].*b?).*\\1{2}$', '(a*)*b\\1c', '(.+).*\\1.*\\1Z', '([a-z]+) .* \\1$', '^(.*)\\1$', '(.)(.)(.).*\\3\\2\\1!', '([a-z]{6}).*\\1.*\\1$',
                '( [a-z]+ ).*\\1', '(b(c|d*)e?)+.*\\2f\\1', '((a|b)*c).*\\1\\2', '([a-f]*)é[a-f]*é\\1$', '(.{4,}).*\\1', '(\\w+)\\W+(\\w+)\\W+\\2 \\1', '(\\w{3,}).*[^é]*\\1', '^([a-z]+ )+\\1end$', '^(([a-z]+) )+\\2 end$',
                '^(.*)(\\w)\\2%', '(.){2}[ab]{1,2}(..*.*)\\1a']
    passed = 0
    known = subprocess.run([str(ref_grep), '-o', '.'], env={**env, 'LC_ALL': 'C.UTF-8'}, input='é'.encode(), capture_output=True).stdout == 'é\n'.encode()
    for locale in ('C', 'C.UTF-8') if known else ('C',):
        for flags in (['-n'], ['-o', '-n'], ['-i', '-n'], ['-i', '-o', '-b'], ['-w', '-n'], ['-w', '-o', '-b']):
            for pattern in patterns:
                if '-w' in flags and ',}' in pattern:
                    continue  # GNU grep takes up to 14 seconds for these
                args = [*flags, '-E', pattern, 'references.txt']
                want, got = (subprocess.run([str(binary), *args], cwd=root, env={**env, 'LC_ALL': locale}, stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
                             for binary in (ref_grep, candidate))
                if (got.returncode, got.stdout, got.stderr) != (want.returncode, want.stdout, want.stderr):
                    raise AssertionError(f'{args} in {locale}: exit {got.returncode} for {want.returncode}, {got.stdout[:200]!r} for {want.stdout[:200]!r}, {got.stderr[:80]!r}')
                passed += 1
    return passed


def run_redirected(binary, args, cwd, env, redirect):
    """Run with a shell redirection such as `<&-`."""
    return subprocess.run(['/bin/sh', '-c', f'exec "$0" "$@" {redirect}', str(binary), *args],
                          cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=30)


def build_fixtures(root):
    # Variable line lengths including 1B, 3B, 12B, 32B literal hits and buffer crossings.
    lines = [
        b'alpha beta gamma',
        b'ALPHA BETA GAMMA',
        b'alphabet soup and q',
        b'xyz abc xyz',
        b'needle_12_xy middle',
        b'prefix needle_32_bytes_exact_match_0123 suffix',
        b'-leading_dash_option',
        b'L1',
        b'CTX_HIT_ONE',
        b'L3',
        b'L4',
        b'L5',
        b'CTX_HIT_TWO',
        b'L7',
        b'foo bar foo baz foo',
        b'exact_line',
        b'exact_line_extra',
        b'item42 value99',
        b'col1 col22 col333',
    ]
    (root / 'sample.txt').write_bytes(b'\n'.join(lines) + b'\n')

    # Large file crossing 64 KiB read buffers with long line and unterminated final line.
    big_chunk = (b'skip line one\n'
                 b'hit abc and needle_12_xy\n'
                 b'skip line two with q\n') * 3000
    long_line = (b'p' * 70000 + b'needle_32_bytes_exact_match_0123' + b's' * 19 + b'\n'
                 + b'final_no_eol_needle_32_bytes_exact')
    (root / 'large.txt').write_bytes(big_chunk + long_line)

    (root / 'miss.txt').write_bytes(b'nothing interesting here\nsecond quiet line\n')
    (root / 'multi_a.txt').write_bytes(b'foo 1\nbar 2\nfoo 3\n')
    (root / 'multi_b.txt').write_bytes(b'baz 4\nfoo 5\n')
    (root / 'nine.txt').write_bytes(b'foo bar\n\n')  # offsets have one digit, line numbers may need two
    (root / 'empty.txt').write_bytes(b'')

    sub = root / 'tree' / 'nested'
    sub.mkdir(parents=True)
    (root / 'tree' / 'top.txt').write_bytes(b'rec_hit top\nmiss\n')
    (sub / 'deep.txt').write_bytes(b'miss\nrec_hit deep\n')
    (sub / 'other.txt').write_bytes(b'no match here\n')

    # A full first read, a confirmed EOF, and a last line without its newline.
    small = root / 'small'
    small.mkdir()
    for size in (512, 65535, 65536, 65537, 98303, 98304):
        tail = b'\nseen here\nmiss\nseen again\n'
        (small / str(size)).write_bytes(b'x' * (size - len(tail)) + tail)
    (small / 'tail').write_bytes(b'miss\nseen at EOF')
    (small / 'miss').write_bytes(b'no hit\n')

    # Existence searches may start with a 64 KiB read. Split a literal at
    # its last byte, split a near miss, then let an unfinished line grow
    # beyond another complete read before the real match at EOF.
    prefix = b'x' * (65536 - 5)
    (root / 'cross').write_bytes(prefix + b'needle' + b'x' * 20000)
    (root / 'partial').write_bytes(prefix + b'needlz' + b'x' * 520000 + b'needl')
    (root / 'late').write_bytes(prefix + b'needlz' + b'x' * 520000 + b'needle')
    (root / 'splitnul').write_bytes(prefix + b'xxne\0edle' + b'x' * 98000)
    (root / 'beforenul').write_bytes(prefix + b'xxneedle' + b'x' * 98000 + b'\0')
    (root / 'afternul').write_bytes(b'0\0' + prefix + b'needle' + b'x' * 98000)

    # Non-overlapping matches, different spellings under -i and enough
    # output to flush while a line is still being searched.
    spans = b''.join(b' ' * (i * 23 % 71) + b'ababa ABa abcdefghi ABCDEFGHI\n' for i in range(1800))
    spans += b'abcdefghijklmnopQ abcdefghijklmnopq aba\n'
    (root / 'spans').write_bytes(spans + b'aba' * 20000 + b'abcdefghi')
    (root / 'spans.nul').write_bytes(spans.replace(b'\n', b'\0') + b'aba')
    (root / 'delimiter.pat').write_bytes(b'\0\n')
    (root / 'double.pat').write_bytes(b'\0\0\n')
    (root / 'cross.pat').write_bytes(b'a\0b\n')
    (root / 'unequal.pat').write_bytes(b'a\0\nb\n')
    (root / 'choices.pat').write_bytes(b'\0\na\n')
    (root / 'directions.pat').write_bytes(b'a\0b\nb\0a\n')
    (root / 'with_empty.pat').write_bytes(b'\0\n\n')
    (root / 'suffix.pat').write_bytes(b'a\0\n')
    (root / 'prefix.pat').write_bytes(b'\0b\n')
    # The separator ends a GNU grep read, or belongs to the unfinished
    # record carried into the next read.
    for shift in (0, 1):
        (root / f'cross{shift}.nul').write_bytes(bytes(filler(96 * 1024 - 2 + shift)) + b'a\0b\0')

    # Binary input: NUL bytes before, after and far from the matches.
    (root / 'nul_first.bin').write_bytes(b'\0\0head\nneedle one\nneedle two\n')
    (root / 'nul_last.bin').write_bytes(b'needle one\nplain\nneedle two\n' + b'x\0y needle\n')
    (root / 'nul_far.bin').write_bytes(b'needle near\n' + b'filler line\n' * 40000 + b'needle\0far needle\nneedle last\n')
    (root / 'nul_only.bin').write_bytes(b'one\0two\0three\nfour\n')
    # GNU grep reads 98304 bytes at a time: a NUL byte in the second block leaves the first one text.
    (root / 'nul_second.bin').write_bytes(b'needle near\n' + b'filler line\n' * 8200 + b'needle\0far\nneedle last\n')
    (root / 'nul_quiet.bin').write_bytes(b'needle near\n' + b'filler line\n' * 30000 + b'odd\0line\n')
    # The match ends the first block; its context is in the second one, which has a NUL byte further on.
    (root / 'nul_owed.bin').write_bytes(b'filler line\n' * 8191 + b'xxxx needle\n' + b'filler line\n' * 100 + b'\0\nlast\n')
    (root / 'records.nul').write_bytes(b'rec one\nmore\0rec two\0other\0rec three')

    # Text for -w, -o and the regex corners.
    (root / 'words.txt').write_bytes(
        b'1  ba  a.\nba a\n a  \nxba  \n b yaaA1a\nfoo_bar foo-bar foo\nabab abcabc aa bb\n'
        b'abAB aBab xX\na{1}b a+b a|b (a) [a] a\\b\n\n^start$ end$\n\ttab here\nx1y2z3\ncafe\xcc\x81 \xff end\n')
    # Dense matches, long lines and lines that cross every buffer boundary.
    (root / 'dense.txt').write_bytes(b''.join(b'%d foo,foo;bar%s\n' % (i, b'.' * (i % 97)) for i in range(20000)))
    (root / 'long.txt').write_bytes(b'ab ' * 300000 + b'needle\n' + b'c' * 700000 + b'\nneedle' + b'd' * 5)
    (root / 'longer.txt').write_bytes(b'xab ab ' * 400000 + b'end\nab\n')
    (root / 'crlf.txt').write_bytes(b'one\r\ntwo\r\n')
    (root / 'patterns').write_bytes(b'foo\nneedle\n')
    (root / 'no_patterns').write_bytes(b'')
    # Long pattern lists
    rng = random.Random(7)
    words = [''.join(rng.choice('abcdefghijklmnopqrstuvwxyz') for _ in range(rng.randint(3, 9))) for _ in range(60000)]
    (root / 'dictionary').write_text('\n'.join(words) + '\n')
    (root / 'dictionary_part').write_text('\n'.join(words[:3000]) + '\n')
    (root / 'letters').write_text('a\n \nb\n' * 3000)
    (root / 'prose.txt').write_text('\n'.join(' '.join(rng.choice(words) for _ in range(rng.randint(1, 12))) for _ in range(4000)) + '\n')

    src = root / 'proj'
    (src / 'lib' / 'gen').mkdir(parents=True)
    (src / '.hidden').mkdir()
    (src / 'build').mkdir()
    (src / 'main.c').write_bytes(b'int hit;\nint miss;\n')
    (src / 'main.h').write_bytes(b'extern int hit;\n')
    (src / 'README').write_bytes(b'nothing\n')
    (src / 'lib' / 'util.c').write_bytes(b'hit();\n')
    (src / 'lib' / 'gen' / 'util.c.bak').write_bytes(b'hit bak\n')
    (src / '.hidden' / 'x.c').write_bytes(b'hidden hit\n')
    (src / 'build' / 'main.o').write_bytes(b'\x7fELF\0hit\n')
    (src / 'link.c').symlink_to('main.c')
    (src / 'lib' / 'loop').symlink_to('..')

    # Names for the --include patterns, and links that lead nowhere or back.
    names = root / 'names'
    names.mkdir()
    for name in ('Upper.c', 'lower.c', '9.c', ']x.c', '-x.c', 'a]b', '[x]', 'x\\'):
        (names / name).write_bytes(b'hit\n')
    links = root / 'links'
    links.mkdir()
    (links / 'here').symlink_to('.')
    (links / 'file').write_bytes(b'hit\n')
    (root / 'devices').mkdir()
    (root / 'devices' / 'null').symlink_to('/dev/null')
    broken = root / 'broken'
    broken.mkdir()
    (broken / 'self.c').symlink_to('self.c')
    (broken / 'gone.c').symlink_to('nowhere')
    (broken / 'file.h').write_bytes(b'hit\n')


# Sizes at which a grep may switch buffers, and what stands across each of them.
READS = (32768, 65536, 98304, 131072, 196608, 262144, 393216)
AT_READS = (-7, -6, -5, -1, 0, 1)
WORD = b'abcdefghijklmnopqrstuvwxyz'


def filler(size):
    """Lines of uneven length without the needles used below."""
    out, i = bytearray(), 0
    while len(out) < size:
        i += 1
        out += b'the %d line of some plain text, no %s hits' % (i, b'.' * (i * 7 % 61)) + b'\n'
    return out[:size]


def build_block_fixtures(root):
    """Hits, line starts and line ends on and around the borders of blocks of 64 bytes and of reads."""
    # The needle and a run of ranges at each offset in a block, each once near its line end and once far from it.
    out = bytearray()
    for word in (b'needle', b'ab_12.cd ', b'q'):
        for after in (b'\n', b' tail of the line\n', b'x' * 70 + b'\n'):
            for offset in range(64):
                out += b'.' * ((offset - len(out)) % 64) + word + after
    (root / 'borders.txt').write_bytes(out)
    # Line ends at each offset, with short lines between them.
    out = bytearray()
    for offset in range(64):
        out += b'-' * ((offset - len(out)) % 64) + b'\n' + b'a' * (offset % 5) + b'\n'
    (root / 'line_ends.txt').write_bytes(out * 12)
    for shift in AT_READS:
        out = filler(400000)
        for border in READS:
            out[border + shift:border + shift + 6] = b'needle'
        (root / f'read{shift}.txt').write_bytes(out)
        # a line end, and a CR LF, across the border
        for border in READS:
            out[border + shift - 1:border + shift + 1] = b'\r\n'
        (root / f'read_crlf{shift}.txt').write_bytes(out)
    for size in (*range(0, 9), 63, 64, 65, 127, 128, 129, 98303, 98304, 98305, 196607, 196608, 196609):
        (root / f'size{size}').write_bytes(bytes(filler(size)))
        (root / f'newlines{size}').write_bytes(b'\n' * size)
        (root / f'one_line{size}').write_bytes(b'ab' * (size // 2) + b'a' * (size % 2))
    # Literals of every length next to near misses: a wrong last byte, and bytes that differ only in the bit
    # that tells the cases of a letter apart.
    # They come after enough text for a grep to choose its method by.
    out = bytearray(filler(40000))
    for length in range(1, 25):
        word = WORD[:length]
        for text in (word, word.upper(), word[:-1] + b'#', b'#' + word[1:], word[:-1] + b'\n' + word[-1:]):
            out += b' ' * (length * 5 % 64) + text + b'\n'
    for text in (b'T-T_[x]@', b'T\rT_[x]@', b'T-T\x7f[x]@', b'T-T_{x}@', b'T-T_[x]`', b't-t_[X]@'):
        out += text + b'\n'
    # the same with one wrong byte at each place in turn
    for length in (5, 8, 9, 13, 16, 17):
        for at in range(length):
            out += b' ' * (at % 7) + WORD[:at] + b'#' + WORD[at + 1:length] + b'\n'
    (root / 'lengths.txt').write_bytes(out)
    # each byte in turn after the same text, for sets
    (root / 'sets.txt').write_bytes(filler(40000) + b''.join(b'word_%c end\n' % c for c in range(1, 256) if c != 10))
    # What is rare at the start of the input is common later, and the other way round.
    out = filler(200000) + b'zq_7 zq zq_ xzqy\n' * 40000 + filler(200000) + b'the zq_77.end\nEND zq'
    (root / 'changes.txt').write_bytes(out)
    # Lines that a search from each hit to the line end would read again and again.
    (root / 'pairs.txt').write_bytes(b'ab' * 125000 + b'\n' + b'a-' * 60000 + b'x\n')
    # matches much longer than most lines, and the same without their last byte
    (root / 'long_match.txt').write_bytes(filler(70000) + b''.join(
        b'start_' + b'x y' * size + end + b'\n' + filler(300) + b'\n' for size in (1, 330, 339, 340, 341, 342, 345, 5000) for end in (b'.', b'')))
    for count in (4, 5, 17, 40, 300):
        words = [b'zq_%d' % (i * 7) for i in range(count - 2)] + [b'needle', b'line 9']
        (root / f'patterns{count}').write_bytes(b'\n'.join(words) + b'\n')
    # one pattern with every byte in it, so that the automata have as many classes of bytes as they can have
    every = b''.join(b'%c' % c for c in range(1, 256) if c != 10)
    (root / 'every.txt').write_bytes(b''.join(b'text ' + every[:i] + every + b' text\n' for i in range(0, 254, 9)) + every[::-1] + b'\n')
    (root / 'every.pattern').write_bytes(re.sub(rb'[][\\.*^$]', rb'\\\g<0>', every) + b'\n')
    for at in (0, 63, 64, 98303, 98304):
        out = bytearray(b'needle here\n' * 9000)
        out[at] = 0
        (root / f'nul{at}.bin').write_bytes(out[:90000] if at < 90000 else out)
    # a NUL byte at the very end
    for name, data in (('word', b'c\0'), ('two', b'a\nb c\0'), ('nuls', b'c\0\0'), ('only', b'\0'), ('line', b'c\0\n')):
        (root / f'nul_end_{name}.bin').write_bytes(data)
    # Files with different lines at the same offsets, for what a grep remembers about an offset and a line.
    x = 7
    for k in range(4):
        out = bytearray()
        for _ in range(300):
            for _ in range(k + 1 + x % 9):
                x = (x * 1103515245 + 12345) % 2 ** 31
                out.append(b'abcxy5'[(x >> 16) % 6])
            out += b'\n'
        (root / f'refs{k}.txt').write_bytes(out)
    # Text in which one pattern has every byte of a very long line to try, and another matches it at the end.
    x, words = 7, []
    for _ in range(9000):
        x = (x * 1103515245 + 12345) % 2 ** 31
        words.append(b'abcdeffgh01'[(x >> 16) % 11:][:1] * (1 + (x >> 20) % 3) + b'xyz'[(x >> 18) % 3:][:1])
    (root / 'refs_long.txt').write_bytes(b' '.join(words) + b' 7d needle\nshort 7d_ needle\n')
    # what patterns with an odd syntax can match
    (root / 'syntax.txt').write_bytes(
        b'a\nb\nab\naa\nabab\n1\n12\n a_b 1-2\nA\nZ_z\n{\n}\na{\n{a}\n{ab} {b} x{a}\n{{\na{1}\n{1}\n1}\na{1,2,3}\na{x\n[a]\n(a)\n(\n)\n*)\n|\n'
        b'*\n*a\na*\n+\n?\n^a$\n\\\nx\\\n2x\n-\n:\n=\n\n]\n`~\naaaa\nabaab ba\nd1 t\n')
    # a pattern with more kinds of bytes than any text has
    every = bytes(c for c in range(1, 256) if c != 10)
    (root / 'patterns_bytes').write_bytes(every + b'\nq\n')
    (root / 'every_byte.txt').write_bytes(b'q ' + every + b' q\n' + every[:200] + b'\n')
    # Hits in one, some and all places of a block, and more of them in one read than fit in 8 or 16 bits.
    for name, unit in (('all', b'q'), ('lines', b'q\n'), ('last', b'x' * 63 + b'q'), ('ends', b'q' * 31 + b'\n'), ('pairs', b'qq\n\n')):
        (root / f'count_{name}.txt').write_bytes((b'-\n' + unit * 200000)[:200001])
    # Text in which one method after the other is the best: a hit in every line, in none, in each word, on
    # lines of a few bytes, and a line that does not end for a long time.
    plain = filler(210000)
    (root / 'phases.txt').write_bytes(b''.join((
        plain, b'THE NAME_7 OF Every HEADER (IS) eleven\n' * 6000, plain, b'a\n\nQ\n(b\n' * 24000, plain.replace(b'\n', b' ') + b'HEADER\n',
        b'x' * 90 + b'\n' + b'never ever\n' * 20000, b'A b C d EF gh IJK lm NOPQ rs\n' * 7000, plain, b'LAST(')))


def block_cases():
    """Cases on the block fixtures, as in run_suite."""
    cases = []

    def add(args, stdin_data=None):
        cases.append((' '.join(args), args, stdin_data, False, True))

    # A literal NUL from -f can be both match text and a record separator.
    add(['-F', '-o', '-z', '-b', 'aba', 'spans.nul'])
    add(['-F', '-o', '-z', '-b', '-f', 'delimiter.pat', 'spans.nul'])
    # Include empty records and an unterminated final record. A match can
    # consume a separator, so -b and -n can advance at different rates.
    records = b'\0a\0b\0\0z'
    for flags in ('-Fozb', '-Fozn', '-Fzc', '-Fzom1'):
        add([flags, '-f', 'delimiter.pat'], records)
    add(['-Fozb', '-f', 'delimiter.pat'], b'')
    add(['-Fozb', '-f', 'double.pat'], b'\0\0')
    add(['-Fozb', '-f', 'double.pat'], records)
    add(['-Fizob', '-f', 'suffix.pat'], records)
    add(['-Fozb', '-f', 'prefix.pat'], records)
    add(['-Fzxo', '-f', 'cross.pat'], records)
    add(['-Fzxobn', '-f', 'delimiter.pat'], b'head\0\0\0\0tail\0')
    add(['-Fzv', '-f', 'cross.pat'], records)
    add(['-Fozb', '-f', 'cross.pat'], b'a\0b')
    # The first selected match determines the record span. A later hit in
    # that span keeps its line number but gets its own byte offset.
    for flags in ('-Fozb', '-Fozn', '-Fzc', '-Fzom1'):
        add([flags, '-f', 'choices.pat'], records)
    add(['-Fizob', '-f', 'choices.pat'], b'A\0b')
    for flags in ('-Fzxo', '-Fzv', '-Fzom1'):
        add([flags, '-f', 'directions.pat'], records)
    add(['-Fizob', '-f', 'directions.pat'], b'a\0B\0')
    add(['-Fozb', '-f', 'directions.pat'], b'aa\0bb\0a\0b\0')
    for flags in ('-Fzc', '-Fozn', '-Fzom1', '-Fzv'):
        add([flags, '-f', 'with_empty.pat'], records)
    add(['-Fozn', '-f', 'unequal.pat'], b'\0b\0\0')
    for name in ('cross0.nul', 'cross1.nul'):
        add(['-Fozb', '-f', 'cross.pat', name])
        add(['-Fzc', '-f', 'delimiter.pat', name])

    ranges = r'[a-z]+_[0-9]+\.[a-z]+[[:space:]]'
    for args in (['-c', 'needle'], ['-n', 'needle'], ['-c', '-v', 'needle'], ['-n', '-v', 'needle'], ['-b', '-o', 'needle'],
                 ['-c', '-w', 'needle'], ['-c', '-x', 'needle'], ['-n', '-i', 'NEEDLE'], ['-n', 'q'], ['-c', '-v', 'q'], ['-n', '-E', ranges],
                 ['-c', '-E', ranges], ['-o', '-b', '-E', 'needle|q'], ['-c', '-E', 'needle$|^q'], ['-n', '-E', 'e[^ ]*q|d[a-z]+x'],
                 ['-n', '-m', '70', 'needle'], ['-A', '1', '-n', 'needle'], ['-c', '-E', '[a-z]{6}$'], ['-c', '-E', '[0-9]'],
                 ['-n', '-E', '[^.a-z]{2}'], ['-c', '-F', '-e', 'needle', '-e', 'ab_', '-e', 'q'], ['-c', '-f', 'patterns17']):
        add([*args, 'borders.txt'])
    for args in (['-c', ''], ['-c', '^$'], ['-c', '-v', '^$'], ['-n', '^$'], ['-c', 'a'], ['-n', 'aa*$'], ['-c', '-v', 'a'], ['-n', '-v', '-e', '-'],
                 ['-c', '-x', 'aaa'], ['-o', '-n', 'a'], ['-n', '-E', '^a{2,3}$'], ['-c', '-E', '-e', '-$'], ['-c', '[a-c]'], ['-B', '1', '-n', '-x', 'aaaa']):
        add([*args, 'line_ends.txt'])
    for shift in AT_READS:
        for args in (['-n', 'needle'], ['-c', 'needle'], ['-o', '-b', 'needle'], ['-c', '-v', 'needle'], ['-n', '-w', 'needle'], ['-n', '-i', 'nEEdle'],
                     ['-n', '-E', 'n[a-e]+[[:lower:]]e'], ['-n', '-m', '3', '-C', '2', 'needle'], ['-c', '-f', 'patterns40']):
            add([*args, f'read{shift}.txt'])
        for args in (['-c', '\r$'], ['-n', '\r'], ['-c', '-E', '[^\r]$'], ['-n', '-v', '-E', 'text|hits']):
            add([*args, f'read_crlf{shift}.txt'])
    sizes = [*range(0, 9), 63, 64, 65, 127, 128, 129, 98303, 98304, 98305, 196607, 196608, 196609]
    for args in (['-c', ''], ['-c', '-v', 'e'], ['-c', 'e'], ['-c', '-E', '[0-9] l'], ['-c', '-x', ''], ['-c', '-E', 'e$|s$']):
        add(['-H', *args, *(f'size{size}' for size in sizes)])
    for args in (['-c', ''], ['-c', '^$'], ['-c', '-v', 'x'], ['-c', 'x'], ['-c', '-m', '65', '']):
        add(['-H', *args, *(f'newlines{size}' for size in sizes)])
    for args in (['-c', 'b'], ['-c', 'ab$'], ['-c', '-v', 'b'], ['-c', 'ba'], ['-c', '-E', 'a$'], ['-l', 'aba'], ['-c', '-w', 'ab']):
        add(['-H', *args, *(f'one_line{size}' for size in sizes)])
    for length in range(1, 25):
        word = WORD[:length].decode()
        add(['-n', '-F', word, 'lengths.txt'])
        add(['-n', '-i', word, 'lengths.txt'])
        add(['-o', '-b', word[:-1] + '[#' + word[-1] + ']', 'lengths.txt'])
    for text in ('T-T_[x]@', '[x]@', '_[X', 'T-T', '@'):
        add(['-n', '-i', '-F', text, 'lengths.txt'])
    for last in ('[#f]', '[fgh]', '[@-G]', '[a-p]', '[0-9]', '[[:upper:]]', '[^a-z]', '[[]', '[5e]', '[pqrstuvw]', '.', '[^ -~]'):
        for flags in ([], ['-i']):
            add(['-a', '-n', *flags, 'word_' + last, 'sets.txt'])
            add(['-a', '-n', *flags, last + ' end', 'sets.txt'])
    for args in (['-c', 'zq'], ['-c', 'zq_7'], ['-c', '-w', 'zq'], ['-c', '-E', 'zq_[0-9]+'], ['-n', '-E', 'zq_[0-9]+\\.end'], ['-n', 'END'],
                 ['-c', '-i', 'ZQ'], ['-c', '-E', 'plain|xzq'], ['-c', '-f', 'patterns300'], ['-n', '-E', '[A-Z]+ z'], ['-c', '-v', 'zq']):
        add([*args, 'changes.txt'])
    for args in (['-c', 'ab.*xy'], ['-c', '-E', 'a.+.x|zq|-'], ['-o', '-c', 'b.*ax'], ['-l', '-E', '(ab)+x|-x$']):
        add([*args, 'pairs.txt'])
        # the search chosen for the first file must do for the second
        add([*args, 'multi_a.txt', 'pairs.txt', 'changes.txt'])
    for args in (['-n', 'start_[^.]*[.]'], ['-c', 'start_.*y[.]'], ['-o', '-b', '-E', 'start_[xy ]+[.]?'], ['-c', '-v', 'start_[^.]*[.]'], ['-c', '-x', 'start_[^.]*[.]']):
        add([*args, 'long_match.txt'])
    for args in ([], ['-c'], ['-o'], ['-o', '-b'], ['-i', '-o'], ['-c', '-v'], ['-w', '-o'], ['-x']):
        add(['-a', *args, '-f', 'every.pattern', 'every.txt'])
    for count in (4, 5, 17, 40, 300):
        for args in ([], ['-c'], ['-i', '-n'], ['-o', '-b'], ['-w'], ['-v', '-c'], ['-x', '-c'], ['-F', '-c']):
            add([*args, '-f', f'patterns{count}', 'large.txt', 'read0.txt', 'lengths.txt'])
    for at in (0, 63, 64, 98303, 98304):
        for args in (['-c', 'needle'], ['needle'], ['-a', '-n', 'needle'], ['-c', '-v', 'needle'], ['-c', 'here$'], ['-q', 'needle']):
            add([*args, f'nul{at}.bin'])
    for name in ('word', 'two', 'nuls', 'only', 'line'):
        for args in (['-c', '-w', ''], ['-w', ''], ['-c', ''], ['-c', '-v', 'x'], ['-c', 'c$'], ['-c', '-x', ''], ['-a', '-c', '-w', ''], ['-l', '-w', 'c']):
            add([*args, f'nul_end_{name}.bin'])
    refs = [r'\([a-c]\)[a-c]*\1$', '^b', 'b$', r'\(a\|b\)*c', r'a\|0']
    for patterns in (refs, [r'\(a*\)b\1', '^b', '5', 'cc*a'], [r'\(a\)\1', r'\(a\|b\)*c', '5']):
        for args in (['-c'], ['-n'], ['-c', '-v'], ['-o', '-b'], ['-i', '-c', '-x']):
            add([*args, *(x for pattern in patterns for x in ('-e', pattern)), *(f'refs{k}.txt' for k in (0, 1, 2, 3, 1, 0))])
    # GNU grep looks for a shorter word as if the line ended there
    for tail in (b'h+/GNAT', b'h+//GNAT', b'h+///GNAT', b'h+a//GNAT h', b' ha-a/GNAT', b'ha-aa+aGNAT'):
        for head in (b'', b't: ', b'h t:   '):
            for pattern in (r't:|h[^ T]+\B', r't:|h[^ T]+\b', r't:|h[^ T]+', r'[!-~][^ ]+\B', r't:|h.*(\>|\B)', r'h|t:|h[^ T]+$'):
                add(['-o', '-w', '-E', pattern], head + tail + b'\n')
    for args in (['-o', '-b'], ['-c'], ['-n', '-x'], ['-o', '-i'], ['-o', '-w']):
        add(['-a', *args, '-F', '-f', 'patterns_bytes', 'every_byte.txt'])
    for name in ('all', 'lines', 'last', 'ends', 'pairs'):
        for args in (['-c', 'q'], ['-c', '-v', 'q'], ['-c', ''], ['-c', '-m', '65537', 'q'], ['-n', '-v', '-E', 'q|^$'], ['-b', '-n', '-x', 'q*'], ['-z', '-c', 'q']):
            add([*args, f'count_{name}.txt'])
    # The automaton of GNU grep, which selects the lines, and regcomp, which finds the matches in them, read some patterns differently.
    ways = (['-c'], ['-o'], ['-o', '-b', '-i'], ['--color=always'], ['-o', '-w'], ['-n', '-v'])
    for pattern in (r'{[a-z]+}', r'{', r'{{', r'({a)', r'(({a))', r'a|{b', r'^{a', r'{1}', r'{1}a', r'{1,2}a', r'{,2}', r'{}a', r'{,,x}', r'{2,1}', r'{x}', r'a{}', r'a{1,2,3}',
                    r'a{,2,}', r'a{2,1}', r'a{x', r'a{x}', r'a{1', r'*a', r'**a', r'*{1}a', r'{1}*', r'(*a)', r'(*)', r'(*))', r'(^*)', r'(|*b)', r'a|*b', r'+|?', r'^*a', r'$+', r'\<*a',
                    r'a^*b', r'a\b{1}', r'a$*|b', r'(a)\1{1}|{b'):
        for args in ways:
            add([*args, '-E', pattern, 'syntax.txt'])
    for pattern in (r'a\>*', r'\(*a\)', r'*a', r'\{1\}', r'^*a', r'\<\{1\}', r'\+a', r'a\{,2\}', r'a\{x', r'a\{1,2,3\}', r'a\{\}'):
        for args in ways:
            add([*args, pattern, 'syntax.txt'])
    for pattern in (r'[A-z]*', r'[a-Z]', r'[Z-a]', r'[_-b]', r'[^2-b]', r'[[-~]', r'[!-~]*', r'[B-b]', r'[X-_]', r'[^A-z]', r'\d', r'\a', r'\A', r'a\b', r'[[=a=]-z]', r'[[.a.]-c]', r'[a-[.c.]]'):
        for args in (['-i'], ['-i', '-o'], ['-i', '-o', '-b', '-w'], ['-o'], ['-i', '--color=always']):
            add([*args, pattern, 'syntax.txt'])
    # a backslash that ends the last of several plain strings stands for itself
    for patterns in (['2x', 'x\\'], ['x\\', '2x'], ['\\', '\\'], ['2x', '2x\\'], ['a*', 'x\\'], ['2x', '\\']):
        for args in (['-c'], ['-o'], ['-i', '-E'], ['-w']):
            add([*args, *(x for pattern in patterns for x in ('-e', pattern)), 'syntax.txt'])
    # one pattern would take hours for this line, but another selects it
    add(['-c', '-E', '-e', r'((\<|xy|\S[^ ]+))+.*[0-9]x*d_\2', '-e', 'needle', 'refs_long.txt'])
    for pattern in ('$', '^', '^$', '^.{80,}$', '[A-Z]{5}', '[a-z_]+\\(', 'e[a-z]*e[a-z]*e', 'NAME|HEADER|never', 'NAME.*ele', 'ver$', '[A-Z]+_[0-9]', 'x', 'LAST|EF|Q'):
        for args in (['-c'], ['-n'], ['-c', '-i'], ['-c', '-v'], ['-c', '-w'], ['-o', '-n', '-m', '40000']):
            add([*args, '-E', pattern, 'phases.txt'])
    return cases


# Standard input that arrives in small pieces: what arrives, bytes per piece, and the options.
SLOW = [
    (b'one needle\ntwo\nthree needle\r\n\nneedle', step, args)
    for step in (1, 2, 5, 7) for args in (['needle'], ['-c', ''], ['-n', '-v', 'needle'], ['-o', '-b', 'e'], ['-n', 'needle$'])
] + [
    (b'some text here\n' * 5000 + b'a needle\n' + b'z' * 150000 + b'needle\nlast', step, args)
    for step in (4096, 65536, 99999) for args in (['-n', 'needle'], ['-c', 'e'], ['-c', '-v', 'needle'], ['-n', 'last'], ['-A', '1', '-b', 'a n'])
]


def run_slow(binary, args, cwd, env, data, step):
    with subprocess.Popen([str(binary), *args], cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
        # the program reads all input before it is done, and its output fits in a pipe
        for start in range(0, len(data), step):
            child.stdin.write(data[start:start + step])
            child.stdin.flush()
        out, err = child.communicate(timeout=30)
        return child.returncode, out, err


def messages(stderr):
    """The messages without the name of the program that each one starts with, and without the usage hint, which repeats it."""
    return [line.partition(b': ')[2] for line in stderr.splitlines() if not line.startswith((b'Usage: ', b"Try '"))]


def more_cases():
    """GNU grep features beyond the portable subset, as (label, args, stdin, recursive, grep_only)."""
    one = [
        # Binary input: `FILE: binary file matches` goes to stderr.
        ['needle', 'nul_first.bin'], ['needle', 'nul_last.bin'], ['needle', 'nul_far.bin'],
        ['-n', 'needle', 'nul_far.bin'], ['-c', 'needle', 'nul_far.bin'], ['-c', 'needle', 'nul_last.bin'],
        ['-c', 'far', 'nul_far.bin'], ['-c', '^far', 'nul_far.bin'], ['-c', 'needle$', 'nul_far.bin'],
        ['-c', '-v', 'needle', 'nul_far.bin'], ['-v', 'needle', 'nul_last.bin'], ['-o', 'needle', 'nul_last.bin'],
        ['-c', 'one.two', 'nul_only.bin'], ['-l', 'three', 'nul_only.bin'], ['-q', 'three', 'nul_only.bin'],
        ['-l', 'one.two', 'nul_only.bin'], ['-l', '-E', 'one.two|four', 'nul_only.bin'],
        ['-n', 'one.two', 'nul_only.bin'], ['-I', '-l', 'needle', 'nul_last.bin'],
        ['-a', 'needle', 'nul_far.bin'], ['--text', '-n', 'e', 'nul_only.bin'], ['-a', '-o', 'e.t', 'nul_only.bin'],
        ['-I', 'needle', 'nul_first.bin', 'multi_a.txt'], ['-I', '-c', 'needle', 'nul_last.bin'],
        ['--binary-files=without-match', 'foo', 'nul_first.bin', 'multi_a.txt'],
        ['--binary-files=text', 'needle', 'nul_last.bin'], ['--binary-files=binary', 'four', 'nul_only.bin'],
        ['--binary-files=other', 'four', 'nul_only.bin'], ['-m', '1', 'needle', 'nul_last.bin'],
        ['-L', 'needle', 'nul_far.bin', 'multi_a.txt'], ['-I', '-L', 'needle', 'nul_far.bin', 'multi_a.txt'],
        ['-I', 'needle', 'nul_second.bin'], ['-I', '-c', 'needle', 'nul_second.bin'], ['-I', '-l', 'needle', 'nul_second.bin'],
        ['-I', '-L', 'needle', 'nul_second.bin'], ['-I', '-q', 'needle', 'nul_second.bin'], ['-I', '-m', '1', 'needle', 'nul_second.bin'],
        ['-I', '-n', '-o', 'needle', 'nul_second.bin'], ['-I', '-v', '-c', 'needle', 'nul_second.bin'], ['needle', 'nul_second.bin'],
        ['-I', 'needle', 'nul_quiet.bin'], ['-I', '-c', 'needle', 'nul_quiet.bin'], ['-c', 'needle', 'nul_quiet.bin'], ['needle', 'nul_quiet.bin'],
        ['-A', '3', 'needle', 'nul_owed.bin'], ['-C', '1', '-n', 'needle', 'nul_owed.bin'], ['-I', '-A', '3', 'needle', 'nul_owed.bin'],
        ['-A', '9', 'needle$', 'nul_owed.bin'], ['-B', '1', 'needle', 'nul_owed.bin'],
        # NUL-terminated records and names
        ['-z', 'rec', 'records.nul'], ['-z', '-c', '^more', 'records.nul'], ['-z', '-o', 'rec t[a-z]*', 'records.nul'],
        ['-z', '-v', 'rec', 'records.nul'], ['-l', '-Z', 'foo', 'multi_a.txt', 'multi_b.txt'],
        ['-Z', '-n', 'foo', 'multi_a.txt', 'multi_b.txt'], ['--null', '-c', 'foo', 'multi_a.txt', 'miss.txt'],
        # File lists and names
        ['-L', 'foo', 'multi_a.txt', 'miss.txt', 'multi_b.txt'], ['-L', 'never', 'miss.txt'],
        ['-L', '-q', 'foo', 'miss.txt'], ['-c', '-l', 'foo', 'multi_a.txt', 'miss.txt'], ['-L', '-l', 'foo', 'multi_a.txt', 'miss.txt'],
        ['-h', 'foo', 'multi_a.txt', 'multi_b.txt'], ['-H', 'foo', 'multi_a.txt'], ['-H', '-c', 'foo', 'multi_a.txt'],
        ['-H', '-h', 'foo', 'multi_a.txt'], ['--with-filename', '-n', 'foo', 'multi_a.txt'],
        ['--no-filename', 'foo', 'multi_a.txt', 'multi_b.txt'],
        # Messages
        ['-s', 'foo', 'no_such_file', 'multi_a.txt'], ['-s', '-q', 'foo', 'no_such_file', 'multi_a.txt'],
        ['-q', 'foo', 'no_such_file', 'multi_a.txt'], ['foo', 'proj'], ['-s', 'foo', 'proj'],
        # Offsets, tabs, limits
        ['-b', 'foo', 'multi_a.txt'], ['-b', '-o', 'foo', 'sample.txt'], ['-b', '-n', '-H', 'needle', 'large.txt'],
        ['-T', 'foo', 'multi_a.txt', 'multi_b.txt'], ['-T', '-n', '-b', 'foo', 'multi_a.txt'], ['--initial-tab', 'foo', 'sample.txt'],
        ['-T', '-b', 'foo', 'nine.txt'], ['-T', '-n', 'foo', 'nine.txt'], ['-T', '-n', '-b', 'foo', 'nine.txt'], ['-T', '-b', '-o', 'o', 'nine.txt'],
        ['-m', '0', 'foo', 'multi_a.txt'], ['-m', '2', '-c', 'foo', 'multi_a.txt'], ['-m', '1', '-A', '1', 'foo', 'multi_a.txt'],
        ['-m', '1', '-v', 'foo', 'multi_a.txt'], ['--max-count=2', '-o', 'foo', 'sample.txt'], ['-m', 'x', 'foo', 'multi_a.txt'],
        # Context
        ['-2', 'CTX_HIT_ONE', 'sample.txt'], ['-A', '1', '--group-separator=##', 'CTX_HIT', 'sample.txt'],
        ['-A', '1', '--no-group-separator', 'CTX_HIT', 'sample.txt'], ['-C', '1', '-v', 'foo', 'multi_a.txt', 'multi_b.txt'],
        ['-A', '1', '-o', 'CTX', 'sample.txt'], ['-B', '1', '-c', 'CTX', 'sample.txt'], ['-C', '2', '-n', '-b', '-H', 'q$', 'sample.txt'],
        ['-A', '3', 'needle', 'long.txt', 'multi_a.txt'], ['-A', '-1', 'foo', 'multi_a.txt'], ['-B', '1000000', '-m', '1', 'item42', 'sample.txt'],
        # Long forms
        ['--fixed-strings', '--ignore-case', '--line-number', 'ALPHA', 'sample.txt'], ['--extended-regexp', '--count', 'a|b', 'sample.txt'],
        ['--basic-regexp', '--invert-match', 'a', 'sample.txt'], ['--word-regexp', '--only-matching', 'foo', 'sample.txt'],
        ['--line-regexp', '--regexp=exact_line', 'sample.txt'], ['--files-with-matches', 'foo', 'multi_a.txt', 'miss.txt'],
        ['--files-without-match', 'foo', 'multi_a.txt', 'miss.txt'], ['--quiet', 'foo', 'multi_a.txt'], ['--silent', 'zz', 'multi_a.txt'],
        ['--no-messages', 'foo', 'no_such_file'], ['--after-context=1', '--before-context=1', 'CTX_HIT_ONE', 'sample.txt'],
        ['--context=1', 'CTX_HIT', 'sample.txt'], ['--byte-offset', 'foo', 'multi_b.txt'], ['--no-ignore-case', '-i', 'ALPHA', 'sample.txt'],
        ['-i', '--no-ignore-case', 'ALPHA', 'sample.txt'], ['--ignore', 'ALPHA', 'sample.txt'], ['--file=patterns', 'multi_a.txt', 'large.txt'],
        ['-f', 'no_patterns', 'multi_a.txt'], ['-v', '-f', 'no_patterns', 'multi_a.txt'], ['-f', 'patterns', '-e', 'baz', 'multi_b.txt'],
        ['-f', 'no_such_patterns', 'multi_b.txt'], ['foo', '-n', 'multi_a.txt'], ['-nie', 'FOO', 'multi_a.txt'], ['-cv', 'foo', 'multi_a.txt'],
        ['--line-buffered', 'foo', 'multi_a.txt'], ['--color=never', 'foo', 'multi_a.txt'], ['-U', 'one', 'crlf.txt'], ['-e', 'one$', 'crlf.txt'],
        ['-c', '-f', 'no_patterns', 'multi_a.txt'], ['-L', '-f', 'no_patterns', 'multi_a.txt'], ['-f', 'proj', 'multi_a.txt'],
        ['-d', 'other', 'foo', 'multi_a.txt'], ['-R', '-c', 'hit', 'devices/null'],
        # Color
        ['--color=always', 'foo', 'multi_a.txt'], ['--color=always', '-n', '-b', '-H', '-T', 'foo', 'sample.txt'], ['--colour=always', '-o', '-b', 'foo', 'sample.txt'],
        ['--color=always', '-i', 'alpha', 'sample.txt'], ['--color=always', '-v', 'foo', 'multi_a.txt'], ['--color=always', '-c', 'foo', 'multi_a.txt', 'miss.txt'],
        ['--color=always', '-l', 'foo', 'multi_a.txt', 'miss.txt'], ['--color=always', '-Z', 'foo', 'multi_a.txt', 'multi_b.txt'],
        ['--color=always', '-n', '-C', '1', 'CTX', 'sample.txt'], ['--color=always', '-v', '-n', '-C', '1', 'CTX', 'sample.txt'],
        ['--color=always', '-w', 'ba', 'words.txt'], ['--color=always', '-x', 'exact_line', 'sample.txt'], ['--color=always', '-w', '-x', 'ba a', 'words.txt'],
        ['--color=always', '-E', 'x*', 'words.txt'], ['--color=always', '-E', '^|a$', 'words.txt'], ['--color=always', '-c', '', 'words.txt'],
        # Long pattern lists
        ['-c', '-F', '-f', 'dictionary_part', 'prose.txt'], ['-o', '-F', '-f', 'dictionary_part', 'prose.txt'], ['-w', '-F', '-f', 'dictionary_part', 'prose.txt'],
        ['-x', '-n', '-F', '-f', 'dictionary_part', 'prose.txt'], ['-i', '-c', '-f', 'dictionary_part', 'prose.txt'], ['-v', '-E', '-f', 'dictionary_part', 'prose.txt'],
        ['-o', '-b', '-w', '-E', '-f', 'dictionary_part', 'prose.txt'], ['-c', '-E', '-f', 'dictionary', 'prose.txt'], ['-c', '-F', '-f', 'dictionary', 'prose.txt'],
        ['-o', '-w', '-F', '-f', 'letters', 'words.txt'], ['-o', '-x', '-F', '-f', 'letters', 'words.txt'],
        # Patterns
        ['', 'multi_a.txt'], ['-F', '', 'multi_a.txt'], ['-w', '', 'words.txt'], ['-x', '', 'words.txt'], ['-c', '^$', 'words.txt'],
        ['-e', 'foo', '-e', '', 'multi_a.txt'], ['foo\nbar', 'multi_a.txt'], ['-F', 'foo\nbaz', 'multi_a.txt', 'multi_b.txt'],
        [r'\(ab\)\1', 'words.txt'], [r'\(a\)\(b\)\1\2', 'words.txt'], ['-E', r'(abc|ab)\1', 'words.txt'], ['-o', r'\(.\)\1', 'words.txt'],
        ['-E', '-w', r'(a)\1', 'words.txt'], ['-E', '-x', r'(.*)\1', 'words.txt'], ['-E', '-i', r'(a)\1', 'words.txt'],
        ['-i', '-o', r'\(ab\)\1', 'words.txt'], ['-o', r'\(ab\)\1', 'words.txt'], ['-E', '-i', '-o', r'(.)\1', 'words.txt'], [r'\(a\)\2', 'words.txt'],
        [r'a\+b', 'words.txt'], ['a+b', 'words.txt'], ['-E', 'a+b', 'words.txt'], ['-E', r'a\+b', 'words.txt'], [r'a\|b', 'words.txt'], ['a|b', 'words.txt'],
        [r'a\{2\}', 'words.txt'], ['a{1}', 'words.txt'], ['-E', 'a{1}b', 'words.txt'], ['-E', 'a{,2}b', 'words.txt'], ['-E', 'a{2,}', 'words.txt'],
        ['-E', 'a{2,1}', 'words.txt'], ['-E', 'a{', 'words.txt'], ['-E', '(a', 'words.txt'], ['-E', 'a)', 'words.txt'], [r'\(a', 'words.txt'], [r'a\)', 'words.txt'],
        ['-E', '()', 'words.txt'], ['-E', 'a||b', 'words.txt'], ['*a', 'words.txt'], ['-E', '*a', 'words.txt'], ['-E', '(^a|b$)', 'words.txt'],
        ['a^b', 'words.txt'], ['a$b', 'words.txt'], ['^^start', 'words.txt'], [r'\^start\$', 'words.txt'], ['end$$', 'words.txt'],
        [r'\bfoo\b', 'words.txt'], [r'\Bba', 'words.txt'], [r'\<foo\>', 'words.txt'], [r'foo\>-', 'words.txt'], [r'\w\W\w', 'words.txt'], [r'\s\S', 'words.txt'],
        ['[]a]', 'words.txt'], ['[^]a]', 'words.txt'], ['[a-]', 'words.txt'], ['[[:alpha:][:digit:]]*$', 'words.txt'], ['[[:upper:]]', 'words.txt'],
        ['[:alpha:]', 'words.txt'], ['[[:nope:]]', 'words.txt'], ['[z-a]', 'words.txt'], [r'[\\]', 'words.txt'], ['[[.a.]]', 'words.txt'], ['[[=a=]]', 'words.txt'],
        ['-E', '[0-9][a-z]', '-o', 'words.txt'], ['.', '-c', 'words.txt'], ['-F', 'a+b', 'words.txt'], ['-F', '-x', 'ba a', 'words.txt'], ['a\\', 'words.txt'],
        ['-P', 'foo(?=-)', 'no_such_file'],
        # -w and -o together
        ['-w', '-o', '-b', '-e', 'ba', '-e', ' ', 'words.txt'], ['-w', '-o', '-b', '-E', 'ba| ', 'words.txt'], ['-w', '-o', '-b', '-E', 'b |.?', 'words.txt'],
        ['-w', '-o', '-F', '-i', '-e', 'A', '-e', ' ', 'words.txt'], ['-w', '-x', '-o', 'ba a', 'words.txt'], ['-w', '-x', '-o', '-b', '-e', 'ba a', '-e', 'bb', 'words.txt'],
        ['-w', '-x', '-o', '-E', '-e', 'ba (a|b)', '-e', 'bb', 'words.txt'], ['-o', '-v', 'foo', 'words.txt'],
        ['-o', 'x*', 'words.txt'], ['-o', '-i', 'A', 'words.txt'], ['-w', 'foo', 'words.txt'], ['-w', '-c', 'a', 'words.txt'],
        # Dense matches, long lines, buffer boundaries
        ['-c', 'foo', 'dense.txt'], ['-c', '-v', 'foo', 'dense.txt'], ['-n', 'foo', 'dense.txt'], ['-o', 'foo', 'dense.txt'], ['-c', '-v', '7', 'dense.txt'],
        ['-n', '-v', '-E', '[13579] foo', 'dense.txt'], ['-c', '-w', 'bar', 'dense.txt'], ['-c', '-i', 'FOO;BAR', 'dense.txt'],
        ['-c', '-E', '^1.*9 foo|,foo;bar$', 'dense.txt'], ['-n', '-E', '[0-9]+9999 |bar$', 'dense.txt'], ['-c', 'bar.$', 'dense.txt'],
        ['-c', 'needle', 'long.txt'], ['-b', '-o', 'needle', 'long.txt'], ['-c', '-E', '^c+$', 'long.txt'], ['-n', 'needled*$', 'long.txt'],
        ['-m', '3', '-n', 'needle', 'large.txt'], ['-c', '-E', 'q$|exact$', 'large.txt'],
        # Lines of more than a megabyte
        ['-o', '-b', '-w', 'ab', 'longer.txt'], ['-o', '-b', 'end', 'longer.txt'], ['-o', '-b', '-E', 'b end|^x|b xab ab xab ab end$', 'longer.txt'],
    ]
    cases = [(' '.join(repr(a) if '\n' in a or not a else a for a in args), args, None, False, True) for args in one]

    tree = [
        ['-r', 'hit', 'proj'], ['-R', 'hit', 'proj'], ['-r', '-l', 'hit', 'proj'], ['-r', '-L', 'hit', 'proj'], ['-r', '-c', 'hit', 'proj'],
        ['-r', '-n', '-I', 'hit', 'proj'], ['-r', '-h', 'hit', 'proj'], ['-r', 'hit'], ['-r', 'hit', '.'], ['-r', 'hit', 'proj/', 'multi_a.txt'],
        ['-r', '--include=*.c', 'hit', 'proj'], ['-r', '--include=*.c', '--include=*.h', 'hit', 'proj'], ['-r', '--include', 'main.*', 'hit', 'proj'],
        ['-r', '--exclude=*.c', 'hit', 'proj'], ['-r', '--exclude=main*', '--include=*.c', 'hit', 'proj'], ['-r', '--exclude=lib', 'hit', 'proj'],
        ['-r', '--exclude-dir=lib', 'hit', 'proj'], ['-r', '--exclude-dir=.hidden', '--exclude-dir=build', 'hit', 'proj'],
        ['-r', '--exclude-dir=gen', 'hit', 'proj'], ['-r', '--exclude-dir=proj', 'hit', 'proj'], ['-r', '--exclude-dir=l*', 'hit', 'proj'],
        ['-r', '--exclude-dir=/', 'hit', 'proj/'], ['-r', '--exclude-dir=lib//', 'hit', 'proj/'],
        ['--include=*.c', 'hit', 'proj/main.c', 'proj/main.h'], ['--exclude=*.c', 'hit', 'proj/main.c', 'proj/main.h'],
        ['-d', 'recurse', 'hit', 'proj'], ['-d', 'skip', 'foo', 'proj', 'multi_a.txt'], ['--directories=recurse', '-w', 'hit', 'proj'],
        ['-r', 'hit', 'proj/link.c', 'proj/lib/loop'], ['--recursive', '--files-with-matches', '--null', 'hit', 'proj/lib'],
        ['-r', '--include=[[:upper:]]*', 'hit', 'names'], ['-r', '--include=[[:lower:][:digit:]]*.c', 'hit', 'names'], ['-r', '--exclude=[[:upper:]l]*', 'hit', 'names'],
        ['-r', '--include=[[=l=]]*', 'hit', 'names'], ['-r', '--include=[[.-.]]*', 'hit', 'names'], ['-r', r'--include=[\]]*', 'hit', 'names'],
        ['-r', '--include=[]a]*', 'hit', 'names'], ['-r', '--include=[!]a]*', 'hit', 'names'], ['-r', '--include=[[]x]', 'hit', 'names'], ['-r', '--include=[x', 'hit', 'names'],
        ['-r', '--include=*\\', 'hit', 'names'], ['-r', '--include=x\\', 'hit', 'names'],
        ['-R', 'hit', 'links'], ['-R', '-c', 'hit', 'links'], ['-R', '-c', 'hit', 'devices'], ['-r', '-c', 'hit', 'devices'], ['-R', '-D', 'skip', '-c', 'hit', 'devices'], ['-R', 'hit', 'broken'], ['-r', 'hit', 'broken'], ['-R', '-s', 'hit', 'broken'],
        ['-R', '--include=*.h', 'hit', 'broken'],
        ['--dereference-recursive', '-l', 'bak', 'proj/lib/gen'], ['-r', 'never', 'proj'], ['-r', '-q', 'hit', 'proj'],
    ]
    cases += [(' '.join(args), args, None, True, True) for args in tree]

    stdin = [
        (['-c', 'x'], b'x\ny\nx'), (['-H', 'x'], b'x\n'), (['--label=in', '-H', 'x'], b'x\n'), (['--label=in', '-c', 'x', '-', 'multi_a.txt'], b'x\n'),
        (['x'], b'a\0x\n'), (['-l', 'x'], b'x\n'), (['-n', 'x', '-'], b'q\n' * 100000 + b'x\n'), (['-f', '-', 'multi_a.txt'], b'bar\n'),
        (['-r', 'x', '-'], b'x\n'), (['x', '-', '-'], b'x\n'),
        # a NUL byte that ends the input ends its last line: there is no empty line after it
        (['-c', '-w', ''], b'foo bar\0'), (['-n', '-w', ''], b'a\nfoo\0'), (['-l', '-w', ''], b'foo\0'), (['-I', '-c', '-w', ''], b'foo\0'), (['-c', '-w', ''], b'\0a\n\0b\0'), ([], b''), (['-E'], b''), (['-A', '1', 'x'], b'x\ny'),
    ]
    cases += [('stdin: ' + ' '.join(args), args, data, False, True) for args, data in stdin]
    return cases


def check_messages(ref_grep, candidate, work, env):
    """What is said about wrong options and patterns."""
    names = ('after-context', 'binary', 'binary-files', 'color', 'count', 'directories', 'exclude-dir', 'extended-regexp', 'files-with-matches', 'fixed-strings',
             'include', 'invert-match', 'line-regexp', 'no-ignore-case', 'null-data', 'recursive', 'silent', 'text', 'word-regexp', 'nonsense')
    cases = [[f'--{name[:n]}{end}', 'foo', 'multi_a.txt'] for name in names for n in (1, 2, 3, 6, len(name)) for end in ('', '=x')]
    cases = [args for args in cases if not args[0].startswith(('--c', '--t'))]  # the usage message, --threads
    cases += [['foo', f'--{name}'] for name in ('context', 'regexp', 'max-count', 'include')]
    cases += [['-d', value, 'foo', 'multi_a.txt', 'proj'] for value in ('s', 'sk', 'skip', 'skipx', 'r', 're', 'rea', 'rec', '', 'Read')]
    cases += [[kind, '-e', pattern, 'multi_a.txt'] for kind in ('-G', '-E', '-iE') for pattern in (
        '[', '[^', '[]', '[^]', '[a', 'a[', '[a-', '[--', '[a-z-', '[[:', '[[:a', '[[:alpha:]', '[[:foo:]]', '[:alpha:]', '[[=', '[[=a=]', '[[=a=]-', '[[=ab=]]', '[[.a.]', '[[.a.]-', '[[.ab.]]',
        '[[.ab.]', '[z-a]', '[a-[=b=]]', '[a-[=', '[a-[.b', '[a-[:alpha:]]', '\\', '(', ')', '\\(', '\\)', 'a{', 'a{1', 'a{}', 'a{1,2,3}', 'a{2,1}', 'a{99999}', 'a\\{', 'a\\{1', 'a\\{x', 'a\\{1,x',
        'a\\{x\\}', 'a\\{2,1\\}', 'a\\{99999\\}', '\\1', '\\(a\\)\\2', '*{1}a', '**a')]
    # every wrong pattern is named, but each only once, and none is warned about
    cases += [['-E', *(x for pattern in patterns for x in ('-e', pattern)), 'multi_a.txt'] for patterns in (
        ['[', 'a', '(', '[a'], ['*a', '(', '(', '*b'], ['*a', '*a', '*b'], ['[:space:]', '['], ['*a', '[:space:]', '*b'], ['a\\', '\\1'])]
    for args in cases:
        ref, cand = run_tool(ref_grep, args, work, env), run_tool(candidate, args, work, env)
        want, got = ((run.returncode, run.stdout, messages(run.stderr)) for run in (ref, cand))
        if want != got:
            raise AssertionError(f'{args}: expected {want}, got {got}')
    return len(cases)


def check_redirected(ref_grep, candidate, work, env):
    """Closed standard streams and a full disk. Error texts vary, so only their number is compared."""
    cases = [(['foo', 'multi_a.txt', '-'], '<&-'), (['foo', '-', 'multi_a.txt'], '<&-'), (['foo'], '<&-'), (['-r', 'hit', 'proj/lib/gen'], '<&-'),
             (['-c', 'foo', 'multi_a.txt', 'multi_b.txt'], '<&-'), (['foo', 'multi_a.txt'], '>&-'), (['-q', 'foo', 'multi_a.txt'], '>&-'),
             (['zzz', 'multi_a.txt'], '>&-'), (['foo', 'no_such_file'], '2>&-')]
    if os.path.exists('/dev/full'):
        cases += [(['foo', 'multi_a.txt'], '>/dev/full'), (['-n', 'foo', 'dense.txt', 'multi_a.txt'], '>/dev/full'), (['-l', 'foo', 'multi_a.txt', 'multi_b.txt'], '>/dev/full')]
    for args, redirect in cases:
        ref = run_redirected(ref_grep, args, work, env, redirect)
        cand = run_redirected(candidate, args, work, env, redirect)
        want = (ref.returncode, ref.stdout, len(ref.stderr.splitlines()))
        got = (cand.returncode, cand.stdout, len(cand.stderr.splitlines()))
        if want != got:
            raise AssertionError(f'{args} {redirect}: expected {want}, got {got}\nref_err={ref.stderr[:200]!r}\ncand_err={cand.stderr[:200]!r}')
    return len(cases)


def check_left_input(ref_grep, candidate, work, env):
    """What the next program finds in the same standard input: `(grep -m1 5; head -1) < file` goes on behind the line."""
    numbers = b''.join(b'%d\n' % i for i in range(1, 200001))
    files = {'numbers': numbers, 'few': numbers[:5000], 'open_end': b'a\n5\nb\n5', 'nul': b'x\n5\n\0\n5\n' + numbers, 'none': b'',
             'letters': b'q\n' * 90000 + b'5 k\n' + b'k\n' * 9000}
    for name, data in files.items():
        (work / f'in_{name}').write_bytes(data)

    def left(binary, args, name, start, null):
        with open(work / f'in_{name}', 'rb', buffering=0) as source, open(os.devnull, 'wb') as nowhere:
            source.seek(start)
            done = subprocess.run([str(binary), *args], cwd=work, env=env, stdin=source, timeout=30,
                                  stdout=nowhere if null else subprocess.PIPE, stderr=subprocess.PIPE)
            return done.returncode, done.stdout, messages(done.stderr), source.tell()

    def writer(binary, args, name, null):
        # what becomes of the program that writes the pipe: 0, or SIGPIPE if nobody has read all of it
        with subprocess.Popen(['cat', f'in_{name}'], cwd=work, stdout=subprocess.PIPE) as cat, open(os.devnull, 'wb') as nowhere:
            done = subprocess.run([str(binary), *args], cwd=work, env=env, stdin=cat.stdout, timeout=30,
                                  stdout=nowhere if null else subprocess.PIPE, stderr=subprocess.PIPE)
            cat.stdout.close()
            return done.returncode, done.stdout, messages(done.stderr), cat.wait(30)
    cases = [args.split() for args in (
        '5', '-m1 5', '-m2 5', '-m3 -c 5', '-m1 -A2 5', '-m2 -C1 5', '-m1 -v 5', '-m1 -v -o 5', '-m2 -v 5', '-m5000 -v 5', '-m1 -n -o 5', '-m1 -b 5', '-m2 -v 7', '-m1 -z 5',
        '-m1 k', '-m9000 k', '-m9001 k', '-m1 zz', '-m9 -A1 1999[89]', '-m300000 5', '-m0 5', '-m0 -L 5', '-m0 -c 5', '-c 5', '-c -v 5', '-a -m2 5', '-I 5', '-I -m1 5', '-q 5', '-l 5', '-L 5',
        '-q -m1 5', '-l -m2 5', '-l -v 5', '-L zz', '-q k', '-l k', '-L -m1 k', '-q 199999', '-l 98766', '-m1 5 - -', '-m2 -H 5 - in_few', '-l 5 - -', '-m1 -f in_open_end')]
    passed = 0
    # A literal can span several records. GNU grep resumes a seekable
    # stream after the selected span, including when -v skips the match.
    (work / 'in_cross').write_bytes(b'a\0b\0ok\0next\0a\0b\0last\0')
    for flags in ('-Fzm1', '-Fzom1', '-Fzvm1', '-Fzvm2', '-Fzvcm1', '-Fzvom1'):
        args = [flags, '-f', 'cross.pat']
        want, got = (left(binary, args, 'cross', 0, False) for binary in (ref_grep, candidate))
        if got != want:
            raise AssertionError(f'{args} on seekable input with NUL separators expected {want}, got {got}')
        passed += 1
    (work / 'in_choices').write_bytes(b'a\0b\0a\0b\0' * 3)
    for flags in ('-Fzm1', '-Fzom1', '-Fzvm1', '-Fzcm1'):
        args = [flags, '-f', 'directions.pat']
        want, got = (left(binary, args, 'choices', 3, False) for binary in (ref_grep, candidate))
        if got != want:
            raise AssertionError(f'{args} on seekable input from byte 3 expected {want}, got {got}')
        passed += 1
    for args in cases:
        for name in files:
            for start, null in ((0, False), (3, False), (0, True)):
                want = left(ref_grep, args, name, start, null)
                for more in ([], ['-j4']) if name in ('numbers', 'letters') else ([],):
                    got = left(candidate, more + args, name, start, null)
                    if got != want:
                        raise AssertionError(f'{more + args} < {name} from {start}{" > /dev/null" * null}: standard input left at {got[3]} for {want[3]}, '
                                             f'exit {got[0]} for {want[0]}, {str(got[1])[:100]} for {str(want[1])[:100]}, {got[2]} for {want[2]}')
                    passed += 1
        for name in ('numbers', 'nul'):
            for null in (False, True):
                want, got = writer(ref_grep, args, name, null), writer(candidate, args, name, null)
                if got != want:
                    raise AssertionError(f'cat {name} | {args}{" > /dev/null" * null}: cat ends with {got[3]} for {want[3]}, exit {got[0]} for {want[0]}, '
                                         f'{str(got[1])[:100]} for {str(want[1])[:100]}, {got[2]} for {want[2]}')
                passed += 1
    # lines, runs of lines for -v and NUL bytes at the borders of the blocks that GNU grep reads
    for border in (98304, 196608):
        for off in (-2, 0, 2):
            at = border + off
            lines, runs = b'q\n' * ((at - 4) // 2), b'k\n' * (at // 2 - 2)
            shapes = ((lines + b'5 k\n' + b'q\n' * 70000, ('-q k', '-l k', '-L k', '-m1 k', '-q -v q')),
                      (lines + b'\0\n5\n' + b'q\n' * 70000, ('-I -q 5', '-I -l 5', '-I -L 5', '-I 5', '-I -m1 5')),
                      (runs + b'q\n' * 5 + b'k\n' + b'q\n' * 7 + b'k\n' * 70000, ('-v -m1 k', '-v -m2 k', '-v -m3 k', '-v -m4 k', '-v -m7 k')))
            for data, some in shapes:
                (work / 'in_border').write_bytes(data)
                for args, null in [(args, null) for args in some for null in (False, True)]:
                    want, got = (left(binary, args.split(), 'border', 0, null) for binary in (ref_grep, candidate))
                    if got != want:
                        raise AssertionError(f'{args}{" > /dev/null" * null}, a line that ends at {at}: standard input left at {got[3]} for {want[3]}, exit {got[0]} for {want[0]}, '
                                             f'{str(got[1])[:100]} for {str(want[1])[:100]}')
                    passed += 1
    for script in ('"$0" -m1 5; head -1', '"$0" -m2 -A3 7; "$0" -m1 7; tail -n 1', 'n=0; while "$0" -m1 1; do n=$((n+1)); done; echo $n',
                   'while "$0" -m1 "1$"; do read x; echo "then $x"; done', '"$0" -c 5; cat', '"$0" -q 5; cat', '"$0" 9 > /dev/null; cat', 'cat in_few | ("$0" -m1 5; cat >/dev/null)'):
        want, got = (subprocess.run(['/bin/sh', '-c', script, str(binary)], cwd=work, env=env, stdin=source, capture_output=True, timeout=60)
                     for binary in (ref_grep, candidate) for source in [open(work / 'in_few', 'rb')])
        if (got.returncode, got.stdout) != (want.returncode, want.stdout):
            raise AssertionError(f'{script}: exit {got.returncode} for {want.returncode}, {got.stdout[:200]!r} for {want.stdout[:200]!r}')
        passed += 1
    return passed


def check_denied(ref_grep, candidate, root, env):
    """Files and directories without read permission; as root the tools run as another user."""
    root.chmod(0o755)
    work = root / 'denied'
    work.mkdir()
    tool = root / 'candidate'
    shutil.copy(candidate, tool)
    tool.chmod(0o755)
    (work / 'closed').mkdir()
    (work / 'closed' / 'file').write_bytes(b'hit\n')
    (work / 'open').write_bytes(b'hit\n')
    (work / 'secret').write_bytes(b'hit\n')
    (work / 'secret').chmod(0)
    (work / 'link').symlink_to('closed/file')
    # names can be listed but not examined
    (work / 'listed' / 'sub').mkdir(parents=True)
    (work / 'listed' / 'file').write_bytes(b'hit\n')
    (work / 'listed' / 'link').symlink_to('file')
    (work / 'listed').chmod(0o444)
    (work / 'closed').chmod(0)
    other = {'user': 65534, 'group': 65534, 'extra_groups': []} if os.geteuid() == 0 else {}
    cases = [['-R', 'hit', '.'], ['-r', 'hit', '.'], ['-R', '-s', 'hit', '.'], ['hit', 'link', 'open', 'secret'], ['-R', '--exclude=link', 'hit', '.'],
             ['-R', '--exclude=secret', '--exclude-dir=closed', 'hit', '.'], ['-R', '-c', '--include=open', 'hit', '.'], ['-l', '-r', 'hit', 'closed', 'open'],
             ['-r', '--include=file', 'hit', 'listed'], ['-r', '--exclude-dir=sub', 'hit', 'listed'], ['-R', '--exclude-dir=sub', 'hit', 'listed']]
    try:
        for args in cases:
            results = []
            for binary in (ref_grep, tool):
                run = subprocess.run([str(binary), *args], cwd=work, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=30, **other)
                results.append((run.returncode, run.stdout, messages(run.stderr)))
            if results[0] != results[1]:
                raise AssertionError(f'{args} without permission: expected {results[0]}, got {results[1]}')
    finally:
        (work / 'closed').chmod(0o700)
        (work / 'listed').chmod(0o700)
    return len(cases)


def is_gnu_grep(ref_grep):
    version = subprocess.run([str(ref_grep), '--version'], capture_output=True, timeout=30)
    return b'GNU grep' in version.stdout


EDGE_TEXT = b"""foo bar foobar

bar-foo _foo foo_
  b\\n a.b fox fx
x1 b^a {1}a +a *a a{1
the aa then other
 end-
foo
"""

# What GNU grep defines and other greps do not, or do in another way.
GNU_CASES = [
    # Word assertions
    *[(f'assertion {mode or "BRE"} {pat}', [*([mode] if mode else []), *flags, pat], EDGE_TEXT)
      for mode in ('', '-E')
      for flags in ([], ['-o', '-b'], ['-c', '-v'])
      for pat in (r'\bfoo\b', r'\<foo', r'foo\>', r'\Bfoo', r'foo\B', r'\<', r'\>', r'\b', r'\B', r'\bfoo\B',
                  r'\<[a-z]*\>', r'\W\<.', r'.\>\W', r'\b\b', r'\b\B', r'^\b', r'\b$', r'\B$', r'x\>1', r'\<\>')],
    ('assertions beside -w and -i', ['-w', '-i', '-n', r'FOO\>'], EDGE_TEXT),
    ('assertion between literals', ['-c', r'bar\b-\bfoo'], EDGE_TEXT),
    ('buffer anchors', ['-n', '-e', r'\`foo\>', '-e', r"end-\'"], EDGE_TEXT),
    ('repeated group of assertions', ['-E', '-n', r'(\<foo\>.?)+$'], EDGE_TEXT),

    # One byte named inside brackets
    *[(f'bracket {pat}', ['-n', pat], EDGE_TEXT) for pat in
      ('[[=a=]]', '[[.a.]b]*b', '[^[=a=]]', '[[=]=]a]', '[[.ab.]]', '[[=a]', '[[=a=]-c]', '[[.-.]]')],

    # Empty alternatives
    *[(f'empty alternative {" ".join(args)}', args, EDGE_TEXT) for args in (
        ['-E', 'zz|'], ['-E', '|zz'], ['-E', 'foo(x|)bar'], ['-E', '(|x)1'], ['-E', 'a||zz'], ['-E', '(|)'], ['-E', '-o', '(foo|)(bar|)'],
        [r'zz\|'], [r'\|zz'], [r'foo\(x\|\)bar'], ['-E', '-x', 'foo|'], ['-E', '-w', '-n', 'foo|'], ['-E', '-v', '-c', 'foo|'])],

    # Quantifiers: several in a row, without an atom, {,n}, and `{` as a literal
    *[(f'quantifier {" ".join(args)}', args, EDGE_TEXT) for args in (
        [r'fo\?x'], [r'fo\+x'], [r'a\{1'], [r'\+a'], [r'\{1\}a'], ['*a'], [r'\(*a\)'], ['^*a'], [r'o\{,1\}x'],
        ['-E', '-o', 'o+*x'], ['-E', '-o', 'o+?x'], ['-E', '-o', 'fo**'], ['-E', 'o{,1}x'], ['-E', 'o{,}x'], ['-E', 'o{2}{0}x'],
        ['-E', 'a{1'], ['-E', 'a{1,x}'], ['-E', 'zz{x|fx'], ['-E', '*fx'], ['-E', 'a{2,1}'], [r'a\{2,1\}'], ['-E', 'a{}'])],

    # -b and --byte-offset, also for context lines, -o and input read in pieces
    ('-b', ['-b', 'foo'], EDGE_TEXT),
    ('-b -n -H', ['-b', '-n', '-H', 'foo'], EDGE_TEXT),
    ('--byte-offset -o', ['--byte-offset', '-o', '-F', 'foo'], EDGE_TEXT),
    ('-b -v', ['-b', '-v', 'foo'], EDGE_TEXT),
    ('-b -c', ['-b', '-c', 'foo'], EDGE_TEXT),
    ('-b -C 1', ['-b', '-n', '-C', '1', 'fx'], EDGE_TEXT),
    ('-b -A 1 -m 1', ['-b', '-A', '1', '-m', '1', '-F', 'foo'], EDGE_TEXT),
    ('-b in two files', ['-b', '-F', 'foo', 'multi_a.txt', 'multi_b.txt'], None),
    *[(f'-b in a big {place} {" ".join(args)}', ['-b', *args, *(['blocks.txt'] if place == 'file' else [])], place)
      for place in ('file', 'pipe')
      for args in (['-F', 'needle_32'], ['-F', '-n', '-o', 'final'], ['-E', '-c', 'q$'], ['-E', '[a-z]+_no_eol'], ['-B', '1', 'needle_3'])],

    # -o prints matches, and with -v the only lines that have any are context
    ('-v -o', ['-v', '-o', '-F', 'foo'], EDGE_TEXT),
    ('-v -o, no line selected', ['-v', '-o', ''], EDGE_TEXT),
    ('-v -o -C 1', ['-v', '-o', '-n', '-b', '-C', '1', 'foo'], EDGE_TEXT),
    ('-v -o -c', ['-v', '-o', '-c', 'foo'], EDGE_TEXT),
    *[('inverted output ' + ' '.join(args), ['-v', '-n', '-b', *args, 'aa'], b'aa\nb\naa aa\nc\n')
      for args in (['-o'], ['-o', '-m1'], ['-o', '--color=always'], ['--color=always'],
                   ['-o', '-A1'], ['-o', '-B1'], ['-o', '-C1'], ['-o', '-C0'], ['--color=always', '-C1'])],
    ('-v -o zero records', ['-v', '-o', '-z', 'aa'], b'aa\0b\0aa\0c\0'),
    ('-v -o binary', ['-v', '-o', 'aa'], b'aa\nb\0c\naa\n'),
    ('-o -A 1', ['-o', '-A', '1', 'foo'], EDGE_TEXT),
    ('-o -B 2', ['-o', '-B', '2', 'fx'], EDGE_TEXT),
    ('-o of an empty match', ['-o', '-n', 'q*'], EDGE_TEXT),

    # Context of no lines still separates groups
    ('-A 0', ['-A', '0', 'foo'], EDGE_TEXT),
    ('-B 0', ['-B', '0', '-n', '-F', 'foo'], EDGE_TEXT),
    ('-C 0 -o', ['-C', '0', '-o', '-F', 'foo'], EDGE_TEXT),
    ('--context=0', ['--context=0', '-F', 'foo'], EDGE_TEXT),
    ('-A 0 in two files', ['-A', '0', '-F', 'foo', 'multi_a.txt', 'multi_b.txt'], None),
    ('-A wins over a later -C', ['-A', '0', '-C', '1', '-n', 'fx'], EDGE_TEXT),
    ('-B wins over an earlier -C', ['-C', '1', '-B', '0', '-n', 'fx'], EDGE_TEXT),
    ('-C 1 -c', ['-C', '1', '-c', 'foo'], EDGE_TEXT),
    ('-C 1 -l', ['-C', '1', '-l', 'foo'], EDGE_TEXT),

    # The last one of -h and -H counts; -m 0 and an inverted empty pattern
    ('-h -H', ['-h', '-H', 'foo'], EDGE_TEXT),
    ('-H -h', ['-H', '-h', 'foo'], EDGE_TEXT),
    ('-m 0', ['-m', '0', '-c', 'foo'], EDGE_TEXT),
    ('-m 0 before a bad pattern', ['-m', '0', '['], EDGE_TEXT),
    ('-m 0 -L', ['-m', '0', '-L', 'foo'], EDGE_TEXT),
    ('-v -c with an empty pattern', ['-v', '-c', ''], EDGE_TEXT),
    ('-v -c -w with an empty pattern', ['-v', '-c', '-w', ''], EDGE_TEXT),
    ('-F -w with an empty pattern', ['-F', '-w', '-n', ''], EDGE_TEXT),
    ('-F -x -w with an empty pattern', ['-F', '-x', '-w', '-n', ''], EDGE_TEXT),
]


def random_pattern(rng, ere):
    anchors = ('^', '$', r'\b', r'\<', r'\>', r'\B')
    atoms = ('foo', 'bar', 'a', 'b', 'x', '[ab]', '[^a]', '.', r'\.', '[a-z]', '[[:digit:]]', r'\w', r'\W', '_', 'aa', ' ', *anchors)
    quantifiers = ('*', '+', '?', '{1,2}') if ere else ('*', r'\+', r'\?', r'\{1,2\}')
    out = ''
    for _ in range(rng.randint(1, 4)):
        atom = rng.choice(atoms)
        out += atom
        if rng.random() < .25 and atom not in anchors:
            out += rng.choice(quantifiers)
        if rng.random() < .1:
            out += '|' if ere else r'\|'
    if rng.random() < .15:
        out = f'({out})' if ere else rf'\({out}\)'
    return out


def random_case(rng):
    words = ('foo', 'bar', 'foobar', 'a', 'ab', 'a_b', 'x1', 'foo-bar', '', 'error', 'Error', 'the', 'aa', 'aaa', 'b', ' ',
             'foo bar', 'a.b', '(x)', 'end.', '_a')
    lines = [' '.join(rng.choice(words) for _ in range(rng.randint(0, 5))) for _ in range(rng.randint(1, 12))]
    text = '\n'.join(lines) + ('\n' if rng.random() < .9 else '')
    mode = rng.choice(('-E', '-E', '', '-F'))
    pattern = rng.choice(words) if mode == '-F' else random_pattern(rng, mode == '-E')
    flags = [flag for flag in ('-i', '-v', '-w', '-x', '-c', '-n', '-o', '-q', '-b', '-h', '-H') if rng.random() < .13]
    # GNU grep 3.11 has two bugs where -o meets -w, so these are not generated.
    # `echo foo | grep -owx foo` prints an empty line after the match, and
    # `echo foo aa the | grep -ow '[a-z].\{1,2\}'` misses `aa`, which it finds
    # without `foo`: a shorter match is only tried for the first one of a line.
    if '-o' in flags and '-w' in flags:
        flags.remove('-w' if mode != '-F' or '-x' in flags else '-o')
    if rng.random() < .2:
        flags += [rng.choice(('-A', '-B', '-C')), str(rng.randint(0, 2))]
    if rng.random() < .08:
        flags += ['-m', str(rng.randint(1, 3))]
    return [*([mode] if mode else []), *flags, '-e', pattern], text.encode()


def check_random(candidate, ref_grep, work, env, count, seed):
    """Random options, patterns and lines; stdout and exit status must agree."""
    rng = random.Random(seed)
    failures = []
    for _ in range(count):
        args, text = random_case(rng)
        ref = run_tool(ref_grep, args, work, env, text)
        cand = run_tool(candidate, args, work, env, text)
        if (cand.stdout, cand.returncode) != (ref.stdout, ref.returncode):
            failures.append(f'args={args!r} input={text!r}\n  expected={ref.stdout[:300]!r}, {ref.returncode}\n'
                            f'  got     ={cand.stdout[:300]!r}, {cand.returncode} {cand.stderr[:200]!r}')
    if failures:
        raise AssertionError(f'{len(failures)} of {count} random cases differ (seed {seed})\n' + '\n'.join(failures[:5]))


def check_pattern_scaling(candidate):
    """32 times the patterns must not take anywhere near 32 times as long.

    Half a second is allowed on top, so a loaded machine cannot fail the check;
    searching for one pattern after another takes several seconds."""
    rng = random.Random(11)
    words = [''.join(rng.choice('abcdefghijklmnopqrstuvwxyz') for _ in range(7)) for _ in range(1600)]
    text = '\n'.join(' '.join(rng.choice(words)[:6] for _ in range(8)) for _ in range(20000)).encode()
    for mode, suffix in (('-F', 'q'), ('-E', 'q+')):
        best = {}
        for count in (50, 1600):
            args = [str(candidate), mode, '-c'] + [arg for word in words[:count] for arg in ('-e', word + suffix)]
            for _ in range(3):
                start = time.perf_counter()
                result = subprocess.run(args, input=text, capture_output=True, timeout=60)
                elapsed = time.perf_counter() - start
                best[count] = min(best.get(count, elapsed), elapsed)
                if result.returncode not in (0, 1) or result.stderr:
                    raise AssertionError(f'{mode} with {count} patterns: rc {result.returncode} {result.stderr[:200]!r}')
        if best[1600] > 12 * best[50] + 0.5:
            raise AssertionError(f'{mode}: 1600 patterns took {best[1600]:.2f} s, 50 took {best[50]:.2f} s')


def run_suite(candidate, random_cases, seed):
    ref_grep = find_ref_grep()
    gnu = is_gnu_grep(ref_grep)
    rg_mode = is_ripgrep(candidate)

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        work = root / 'work'
        home = root / 'home'
        work.mkdir()
        home.mkdir()
        build_fixtures(work)
        build_block_fixtures(work)
        settle(work)
        env = make_env(home)

        # Tuple: (label, args, stdin_data, recursive, grep_only)
        rng = random.Random(7)
        words = [''.join(rng.choice('abcdef') for _ in range(rng.randint(2, 6))) + rng.choice(['', '', '1']) for _ in range(400)]
        (work / 'words.txt').write_text('\n'.join(' '.join(rng.choice(words) + rng.choice(['', 'Q', '_'])
                                                           for _ in range(rng.randint(0, 6))) for _ in range(600)) + '\n')
        (work / 'edges.txt').write_text('ab b\nabb bb\nb_b\na b c\nabc\nc c\n\nbbb\n-b-\nca\nb c')
        (work / 'dense.txt').write_text('\n'.join(''.join(rng.choice('abcdefghijklmnopqrstuvwxyz') for _ in range(300)) + rng.choice(['', ' xy'])
                                                  for _ in range(200)) + '\n')
        blocks = (work / 'large.txt').read_bytes() * 3  # more than one 256 KiB read
        (work / 'blocks.txt').write_bytes(blocks)
        many_fixed = [arg for word in words[:120] for arg in ('-e', word[:4])]
        many_regex = [arg for word in words[:120] for arg in ('-e', word[:3] + '[0-9_]+')]

        cases = [
            # Fixed-string needles: 1B, 3B, 12B, 32B + large buffer / no-EOL
            ('-F 1B needle', ['-F', 'q', 'sample.txt'], None, False, False),
            ('-F 3B needle', ['-F', 'abc', 'sample.txt'], None, False, False),
            ('-F 12B needle', ['-F', 'needle_12_xy', 'sample.txt'], None, False, False),
            ('-F 32B needle', ['-F', 'needle_32_bytes_exact_match_0123', 'sample.txt'], None, False, False),
            ('-F 1B large + count', ['-F', '-c', 'q', 'large.txt'], None, False, False),
            ('-F 3B large + line numbers', ['-F', '-n', 'abc', 'large.txt'], None, False, False),
            ('-F 12B large', ['-F', 'needle_12_xy', 'large.txt'], None, False, False),
            ('-F 32B across >64KiB line', ['-F', 'needle_32_bytes_exact_match_0123', 'large.txt'], None, False, False),
            ('-F 32B unterminated final line', ['-F', 'final_no_eol_needle_32_bytes_exact', 'large.txt'], None, False, False),

            *[(f'literal tail {args} {name}', [*args, name], None, False, True)
              for name in ('cross', 'partial', 'late')
              for args in (['-F', '-q', 'needle'], ['-F', '-l', '-e', 'absent', '-e', 'needle'],
                           ['-F', '-L', 'needle'], ['-F', '-l', 'needle!'], ['-F', '-v', '-l', 'needle'],
                           ['-F', '--binary', '-l', 'needle'], ['-F', '-w', '-l', 'needle'])],

            *[(f'literal with NUL {name}', ['-F', '--binary', '-l', 'needle', name], None, False, True)
              for name in ('splitnul', 'beforenul', 'afternul')],

            *[(f'fixed spans {args}', ['-F', '-o', *args, 'spans'], None, False, True)
              for args in (['a'], ['aba'], ['-i', 'aba'], ['-b', 'aba'], ['-n', '-H', 'aba'], ['abcdefghi'],
                           ['-i', 'abcdefghi'], ['abcdefghijklmnopq'], ['-e', 'aba', '-e', 'abcdefghi'],
                           ['-w', 'aba'])],

            # Regex (default portable BRE/ERE subset + explicit -E ERE)
            ('regex default anchors & classes', [r'^item[0-9][0-9]* value[0-9][0-9]*$', 'sample.txt'], None, False, False),
            ('regex default dot star', [r'alpha.*soup', 'sample.txt'], None, False, False),
            ('-E alternation and +/?', ['-E', r'(CTX_HIT_ONE|col[0-9]+) ?(col22)?', 'sample.txt'], None, False, True),
            ('-E multi-file', ['-E', r'foo [15]|baz', 'multi_a.txt', 'multi_b.txt'], None, False, True),

            # Case, invert, word, whole-line
            ('-i case insensitive', ['-i', 'alpha', 'sample.txt'], None, False, False),
            ('-i -F case insensitive fixed', ['-i', '-F', 'alpha beta', 'sample.txt'], None, False, False),
            ('-v invert match', ['-v', '-F', 'foo', 'multi_a.txt'], None, False, False),
            ('-v -c invert count', ['-v', '-c', '-F', 'foo', 'multi_a.txt'], None, False, False),
            ('-w word boundary', ['-w', 'alpha', 'sample.txt'], None, False, False),
            ('-w -F fixed word boundary', ['-w', '-F', 'foo', 'sample.txt'], None, False, False),
            ('-x whole line', ['-x', 'exact_line', 'sample.txt'], None, False, False),
            ('-x -F whole line fixed', ['-x', '-F', 'exact_line', 'sample.txt'], None, False, False),

            # Output modes: -c, -l, -n, -o, -q, -m N
            ('-c single file match', ['-c', '-F', 'foo', 'multi_a.txt'], None, False, False),
            ('-c single file zero match -> exit 1', ['-c', '-F', 'zzz', 'multi_a.txt'], None, False, True),
            ('-c multi-file with zero count', ['-c', '-F', 'foo', 'multi_a.txt', 'miss.txt', 'multi_b.txt'], None, False, True),
            ('-c multi-file all matching', ['-c', '-F', 'foo', 'multi_a.txt', 'multi_b.txt'], None, False, False),
            ('-l matching files', ['-l', '-F', 'foo', 'multi_a.txt', 'miss.txt', 'multi_b.txt'], None, False, False),
            ('-l no matching files -> exit 1', ['-l', '-F', 'never_here', 'multi_a.txt', 'miss.txt'], None, False, False),
            ('-n numbered multi-file', ['-n', '-F', 'foo', 'multi_a.txt', 'multi_b.txt'], None, False, False),
            ('-o only matching multiple per line', ['-o', '-F', 'foo', 'sample.txt'], None, False, False),
            ('-o -n with regex', ['-o', '-n', r'col[0-9][0-9]*', 'sample.txt'], None, False, False),
            ('-q match -> empty stdout, exit 0', ['-q', '-F', 'foo', 'multi_a.txt'], None, False, False),
            ('-q no match -> empty stdout, exit 1', ['-q', '-F', 'never_here', 'multi_a.txt'], None, False, False),
            ('-m 1 max count', ['-m', '1', '-F', 'foo', 'multi_a.txt'], None, False, False),
            ('-m 1 multi-file', ['-m', '1', '-n', '-F', 'foo', 'multi_a.txt', 'multi_b.txt'], None, False, False),

            # Context lines: -A, -B, -C + group separator -- + -n context
            ('-A 1 after context', ['-A', '1', '-F', 'CTX_HIT', 'sample.txt'], None, False, False),
            ('-B 1 before context', ['-B', '1', '-F', 'CTX_HIT', 'sample.txt'], None, False, False),
            ('-C 1 -n around context with separator', ['-C', '1', '-n', '-F', 'CTX_HIT', 'sample.txt'], None, False, False),
            ('-A 2 -B 1 asymmetric context', ['-A', '2', '-B', '1', '-F', 'CTX_HIT_ONE', 'sample.txt'], None, False, False),

            # Recursive -r
            ('-r recursive fixed', ['-r', '-F', 'rec_hit', 'tree'], None, True, True),
            ('-r -n recursive regex', ['-r', '-n', r'rec_hit (top|deep)', 'tree'], None, True, True),
            ('-r -l first read', ['-r', '-l', '-F', 'seen', 'small'], None, True, True),
            ('-r -n first read', ['-r', '-n', 'see[n]', 'small'], None, True, True),

            # Multiple -e and --
            ('-e multiple patterns', ['-F', '-e', 'bar 2', '-e', 'baz 4', 'multi_a.txt', 'multi_b.txt'], None, False, False),
            ('-- pattern starting with dash', ['-F', '--', '-leading_dash_option', 'sample.txt'], None, False, False),
            ('-e pattern starting with dash', ['-F', '-e', '-leading_dash_option', 'sample.txt'], None, False, False),

            # One automaton searches for every pattern at once
            ('-F many patterns', ['-F', '-n', *many_fixed, 'words.txt'], None, False, False),
            ('-F many patterns -o', ['-F', '-o', *many_fixed, 'words.txt'], None, False, False),
            ('-F many patterns -w', ['-F', '-w', *many_fixed, 'words.txt'], None, False, False),
            ('-F many patterns -i -v', ['-F', '-i', '-v', '-c', *many_fixed, 'words.txt'], None, False, False),
            ('-F with an empty pattern', ['-F', '-c', '-e', 'zzzz', '-e', '', 'words.txt'], None, False, False),
            ('-F -x with several patterns', ['-F', '-x', '-n', '-e', words[3], '-e', words[70], 'words.txt'], None, False, False),
            ('-E many patterns', ['-E', '-n', *many_regex, 'words.txt'], None, False, True),
            ('-E many patterns -o', ['-E', '-o', *many_regex, 'words.txt'], None, False, True),
            ('-w regex', ['-E', '-w', '-n', '[a-f]+[0-9]?', 'words.txt'], None, False, True),
            ('end anchor before start anchor', ['-E', '-n', 'zz|$^', 'edges.txt'], None, False, True),
            ('-w after a longer word', ['-E', '-w', '-c', 'b+', 'edges.txt'], None, False, True),
            ('-w -o next to other matches', ['-E', '-w', '-o', '-n', 'a+|b', 'edges.txt'], None, False, True),
            ('-w at the end of a line', ['-E', '-w', '-n', 'c$|^a', 'edges.txt'], None, False, True),
            ('anchors inside alternatives', ['-E', '-o', '-n', '^a|b$|c c', 'edges.txt'], None, False, True),
            ('-o prefers the longest match', ['-E', '-o', 'a|ab|abc|b c', 'edges.txt'], None, False, True),
            # More states than the automaton can hold at once
            ('state table refills', ['-E', '-c', '[a-m][a-z]{11}[n-z]', 'dense.txt'], None, False, True),
            ('state table refills -o', ['-E', '-o', '[a-m][a-z]{11}[n-z]', 'dense.txt'], None, False, True),
            ('state table refills -w', ['-E', '-w', '-c', '([a-m][a-z]{9}[n-z] ?)+', 'dense.txt'], None, False, True),

            # Stdin & empty file
            ('stdin implicit', ['-F', 'needle'], b'miss\nneedle one\nmiss2\nneedle two\n', False, False),
            ('stdin explicit -', ['-n', '-F', 'needle', '-'], b'first\nneedle line\n', False, False),
            ('stdin - mixed with file', ['-F', 'foo', 'multi_a.txt', '-'], b'foo from stdin\nmiss\n', False, True),
            ('empty file -> exit 1', ['-F', 'a', 'empty.txt'], None, False, False),

            # Error cases (exit 2 + stderr)
            ('missing file -> exit 2', ['-F', 'foo', 'no_such_file.txt'], None, False, False),
            ('match + missing file -> exit 2', ['-F', 'foo', 'multi_a.txt', 'no_such_file.txt'], None, False, False),
            ('invalid regex -> exit 2', ['[unclosed', 'sample.txt'], None, False, False),
            ('invalid flag -> exit 2', ['--bogus-fgrep-flag-xyz', 'sample.txt'], None, False, False),
        ]
        gnu = is_gnu(ref_grep)
        if gnu:
            cases += more_cases() + block_cases()

        if gnu:
            cases += [(label, args, blocks if text == 'pipe' else None if text == 'file' else text, False, True)
                      for label, args, text in GNU_CASES]

        passed = 0
        skipped_rg = 0
        for label, args, stdin_data, recursive, grep_only in cases:
            if rg_mode and grep_only:
                skipped_rg += 1
                continue

            ref = run_tool(ref_grep, args, work, env, stdin_data)
            # Optional rg self-check uses one worker like the host grep. Its
            # default worker pool may emit explicit file operands out of order.
            cand = run_tool(candidate, ['-j', '1', *args] if rg_mode else args, work, env, stdin_data)

            if cand.returncode != ref.returncode:
                raise AssertionError(
                    f'{label}: exit code mismatch (expected {ref.returncode}, got {cand.returncode})\n'
                    f'args={args!r}\nref_err={ref.stderr[:200]!r}\ncand_err={cand.stderr[:200]!r}'
                )

            if ref.returncode == 2:
                # -s reports the error by the exit code alone
                if bool(cand.stderr) != bool(ref.stderr):
                    raise AssertionError(f'{label}: stderr on exit 2: expected {ref.stderr[:200]!r}, got {cand.stderr[:200]!r}')
            elif messages(cand.stderr) != messages(ref.stderr):
                raise AssertionError(f'{label}: stderr on rc={cand.returncode}: expected {ref.stderr[:200]!r}, got {cand.stderr[:200]!r}')

            if cand.stdout != ref.stdout:
                raise AssertionError(
                    f'{label}: stdout mismatch\nargs={args!r}\n'
                    f'expected={ref.stdout[:300]!r}\ngot     ={cand.stdout[:300]!r}'
                )
            passed += 1
            if recursive and not candidate.samefile(ref_grep):
                parallel = run_tool(candidate, ['-j', '4', *args], work, env, stdin_data)
                if (parallel.returncode, parallel.stdout, parallel.stderr) != (cand.returncode, cand.stdout, cand.stderr):
                    raise AssertionError(f'{label}: -j 4 differs from default for {args!r}')
                passed += 1

        if gnu and not rg_mode:
            check_random(candidate, ref_grep, work, env, random_cases, seed)
            passed += random_cases
            for data, step, args in SLOW:
                ref = run_slow(ref_grep, args, work, env, data, step)
                cand = run_slow(candidate, args, work, env, data, step)
                if ref != cand:
                    raise AssertionError(f'stdin in pieces of {step} bytes, {args!r}: expected {str(ref)[:300]}, got {str(cand)[:300]}')
                passed += 1
            passed += check_messages(ref_grep, candidate, work, env)
            passed += check_redirected(ref_grep, candidate, work, env)
            passed += check_left_input(ref_grep, candidate, work, env)
            passed += check_denied(ref_grep, candidate, root, env)

    if not candidate.samefile(ref_grep):  # BSD grep takes 32 times as long
        check_pattern_scaling(candidate)
        passed += 1

    if not gnu:
        print(f'NOTE: {ref_grep} is not GNU grep; skipped the {len(GNU_CASES) + len(more_cases() + block_cases())} cases about GNU features and the random ones.')
    if rg_mode:
        print(f'NOTE: candidate is ripgrep (rg); skipped {skipped_rg} POSIX-grep-only cases '
              '(-E, -r, 0-count -c, multi-file <stdin> prefix); run against /usr/bin/grep for 100% grep-flag coverage.')
        print(f'test_fgrep: {passed}/{passed} checks passed for {candidate}')
        return
    with tempfile.TemporaryDirectory(prefix='test_fgrep_') as tmp:
        root = Path(tmp).resolve()
        home = root / 'home'
        home.mkdir()
        # another reference does not have all the options: then the thread counts are compared with each other
        count = check_threads(candidate, ref_grep if gnu else candidate, root, make_env(home))
    print(f'test_fgrep: {passed + count}/{passed + count} checks passed for {candidate}, {count} of them with several threads')


THREADS = ('1', '2', '3', '4', '8', None)  # None: without -j, so the tool chooses


def build_tree(root):
    """A tree that is large enough for several threads and awkward in many ways."""
    tree = root / 'tree'
    tree.mkdir()

    def put(name, data):
        path = tree / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    state = 12345
    def rnd(n):
        nonlocal state
        state = (state * 1103515245 + 12345) & 0x7fffffff
        return (state >> 8) % n

    words = [b'alpha', b'beta', b'gamma', b'delta', b'needle', b'Needle', b'x', b'', b'return nil', b'needles', b'zz']
    def text(lines):
        return b''.join(b' '.join(words[rnd(len(words))] for _ in range(rnd(7))) + b'\n' for _ in range(lines))

    for i in range(300):
        put(f'many/f{i}.txt', text(rnd(40)))
    for i in range(90):
        put(f'd{i % 9}/e{i % 5}/g{i}.c', text(rnd(60)))
        put(f'd{i % 9}/h{i}.h', b'nothing here\n' * rnd(50))
    deep = 'deep'
    for i in range(60):
        deep += f'/n{i}'
        put(f'{deep}/file{i}', b'needle at %d\n' % i)
    put('empty/a', b'')
    put('noeol/a', b'needle without an end')
    put('binary/early', b'\0\1\2 needle\nneedle\n')
    # Include late NULs both in the recursive tree (where a long line may come first)
    # and in a separate operand (where we can control which one is searched first).
    put('binary/late', b'needle in text\n' * 9000 + b'\0\n' + b'needle in binary\n' * 10)
    put('../late/text', b'needle in text\n' * 9000 + b'\0\n' + b'needle in binary\n' * 10)
    put('binary/quiet', b'\0 nothing\n' * 100)
    # more output than a thread can hold back, a long file without a match, a long line
    put('big/all.txt', b''.join(b'%07d needle in a line of a long file, all lines are selected\n' % i for i in range(60000)))
    put('big/none.txt', b'the quick brown fox jumps over the lazy dog\n' * 80000)
    put('big/oneline.txt', b'a' * 1500000 + b'needle' + b'b' * 700000 + b'\n')
    put('big/some.txt', b''.join(text(3) + b'filler filler filler\n' * 40 for _ in range(1500)))
    # files with a little output around some with more than a thread can hold back, in whatever order they are listed
    for i in range(120):
        put(f'mixed/f{i}.txt', b'needle in small file %d\n' % i * (i % 7 + 1))
        if i % 40 == 20:
            put(f'mixed/large{i}.txt', b'eeeeeeee needle\n' * 20000)
    # small results, then more output from one read than a thread can hold back
    for i in range(6):
        for j in range(12):
            put(f'burst{i}/a-long-name-that-makes-the-output-larger-than-the-input-{j:02}.txt', b'needle %d %d\n' % (i, j) * 9)
        put(f'burst{i}/{"b" * 200}.txt', b'needle\n' * 14000)
    put('last/z.txt', b'needle\n')
    os.symlink('nowhere', tree / 'many/dangling')
    os.symlink('..', tree / 'd1/up')
    os.symlink('../d2', tree / 'd3/other')
    os.symlink('self', tree / 'd4/self')
    (tree / 'devices').mkdir()
    os.symlink('/dev/null', tree / 'devices/null')
    os.mkfifo(tree / 'd5/pipe')
    return tree


def run_threads(candidate, args, threads, cwd, env, stdin_data=b'', stdout=None, merged=False):
    argv = [str(candidate), *([] if threads is None else ['-j', threads]), *args]
    done = run_with_input(argv, cwd=cwd, env=env, input=stdin_data, timeout=60,
                          stdout=subprocess.PIPE if stdout is None else stdout,
                          stderr=subprocess.STDOUT if merged else subprocess.PIPE)
    return done.returncode, done.stdout or b'', done.stderr or b''


def on_terminal(argv, cwd, env):
    """Run with stdout and stderr on a pseudo terminal; returns the exit code and what appeared there."""
    here, there = os.openpty()
    modes = termios.tcgetattr(there)
    modes[1] &= ~termios.OPOST  # or macOS writes some line ends as \r\r\n, for cat as well
    termios.tcsetattr(there, termios.TCSANOW, modes)
    child = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=there, stderr=there)
    os.close(there)
    shown = b''
    while True:
        try:
            piece = os.read(here, 65536)
        except OSError:  # Linux reports the closed other end this way
            break
        if not piece:
            break
        shown += piece
    os.close(here)
    return child.wait(timeout=60), shown


def check_long_paths(candidate, ref_grep, root, env):
    """Whole paths that are longer than the system takes: only names relative to an open directory work."""
    (root / 'long').mkdir()
    here = os.open(root / 'long', os.O_RDONLY)
    for level in range(60):
        name = f'long{level}' + 'x' * 100
        os.mkdir(name, dir_fd=here)
        below = os.open(name, os.O_RDONLY, dir_fd=here)
        os.close(here)
        here = below
        with os.fdopen(os.open('f', os.O_WRONLY | os.O_CREAT, 0o644, dir_fd=here), 'wb') as out:
            out.write(b'needle in level %d\n' % level)
    os.close(here)
    args = ['-r', '-n', 'needle', 'long']
    want = subprocess.run([str(ref_grep), *args], cwd=root, env=env, capture_output=True, timeout=60)
    for threads in THREADS:
        argv = [str(candidate), *([] if threads is None else ['-j', threads]), *args]
        got = subprocess.run(argv, cwd=root, env=env, capture_output=True, timeout=60)
        if (got.returncode, got.stdout, got.stderr) != (want.returncode, want.stdout, want.stderr):
            raise AssertionError(f'threads {threads}, long paths: exit {got.returncode}, '
                                 f'{len(got.stdout)} of {len(want.stdout)} bytes, {got.stderr[-200:]!r}')
    return len(THREADS)


def check_limits(candidate, ref_grep, root, env):
    """Few descriptors and little address space change nothing for any thread count."""
    chains = root / 'chains'
    for i in range(12):
        path = chains / f'c{i}'
        for level in range(45):
            path = path / f'n{level}'
            path.mkdir(parents=True)
            for j in range(3):
                (path / f'f{j}').write_bytes(b'needle %d %d %d\nnothing\n' % (i, level, j))
    args = ['-r', '-n', 'needle', 'chains']
    want = subprocess.run([str(ref_grep), *args], cwd=root, env=env, capture_output=True, timeout=60)
    limits = [(resource.RLIMIT_NOFILE, n) for n in (20, 40, 64, 100, 256)]
    if os.uname().sysname == 'Linux':  # which tells a process about the others in /proc/self/limits
        limits += [(resource.RLIMIT_AS, n << 20) for n in (400, 700, 1000, 2000, 4000)]
        if is_emulated(candidate):
            limits.remove((resource.RLIMIT_AS, 400 << 20))
            print('test_fgrep: left out the address space limit of 400 MB, because the emulator itself uses most of it')
        limits += [(resource.RLIMIT_DATA, n << 20) for n in (400, 1000)]
    # files that the caller has left open count as well, and no table tells about those
    cases = [(kind, value, 0) for kind, value in limits]
    cases += [(resource.RLIMIT_NOFILE, value, left) for value, left in ((40, 30), (64, 20), (256, 235))]
    passed = 0
    for kind, value, left in cases:
        def prepare():
            for _ in range(left):
                os.set_inheritable(os.open('/', os.O_RDONLY), True)
            resource.setrlimit(kind, (value, value))
        for threads in (*THREADS, '40', '512'):
            argv = [str(candidate), *([] if threads is None else ['-j', threads]), *args]
            got = subprocess.run(argv, cwd=root, env=env, capture_output=True, timeout=60, close_fds=left == 0,
                                 preexec_fn=prepare)
            if (got.returncode, got.stdout, got.stderr) != (want.returncode, want.stdout, b''):
                raise AssertionError(f'threads {threads}, limit {kind} of {value}, {left} open: exit {got.returncode}, '
                                     f'{len(got.stdout)} of {len(want.stdout)} bytes, {got.stderr[:200]!r}')
            passed += 1
    return passed


def large_text(seed, size):
    """Lines of many lengths, most of them short, that differ from place to place."""
    rng = random.Random(seed)
    words = ['return', 'nil', 'needle', 'foo', 'bar', 'x', 'Foo', '12', '0x1f', 'a_b', '--', 'data.x', 'the']
    pool = [' '.join(rng.choice(words) for _ in range(rng.randint(0, 14))).encode() for _ in range(3000)]
    lines = []
    left = size
    while left > 0:
        line = rng.choice(pool)
        lines.append(line)
        left -= len(line) + 1
    return b'\n'.join(lines)


def settle(folder):
    """Have the large files in the folder on the disk. GNU grep and fgrep ask the file system whether a file goes on with a
    hole behind the first 96 KiB. While new bytes are on their way to the disk some systems take them for one."""
    for path in folder.rglob('*'):
        if path.is_file() and not path.is_symlink() and path.stat().st_size > 98304 and os.access(path, os.R_OK):
            with open(path, 'rb') as file:
                os.fsync(file.fileno())


def check_holes(candidate, ref_grep, root, env):
    """A file with a hole behind its first 96 KiB is binary from its first line on, before anybody has read a NUL byte."""
    work = root / 'holes'
    (work / 'tree').mkdir(parents=True)
    block, line = 98304, b'needle in text\n'

    def lines(size):
        return (line * (size // len(line) + 1))[:size - 1] + b'\n'
    files = {
        'middle': (lines(135000), 200000, b'\nneedle after\n' * 20), 'end': (lines(135000), 300000), 'small': (line * 10, 32768, b'\nneedle\n'),
        'none': (lines(200000),), 'late': (lines(1400000), 200000, b'\nneedle x\n'), 'border': (lines(block), 8192, b'\nneedle\n'),
        'behind_border': (lines(block + 1), 8192, b'\nneedle\n'), 'one_block': (lines(block),), 'vain': (b'nothing\n' * 30000, 65536, b'x\n'),
        'only_behind': (b'nothing\n' * 30000, 65536, b'\nneedle\n'), 'large': (lines(6000000), 1048576, b'\nneedle z\n'),
        'nul_first': (b'\0' + lines(150000), 65536, line), 'all': (400000,), 'first': (200000, line * 3)}
    for name, parts in files.items():
        for path in (work / name, work / 'tree' / name):
            with open(path, 'wb') as out:
                for part in parts:
                    if isinstance(part, int):
                        out.seek(part, os.SEEK_CUR)
                    else:
                        out.write(part)
                out.truncate()
    settle(work)

    def from_input(tool, args, name, start):
        with open(work / name, 'rb', buffering=0) as source:
            source.seek(start)
            done = subprocess.run([str(tool), *args], cwd=work, env=env, stdin=source, capture_output=True, timeout=60)
            return done.returncode, done.stdout, messages(done.stderr), source.tell()
    passed = 0
    for args in ([], ['-n', '-m3'], ['-c'], ['-v'], ['-I'], ['-I', '-c'], ['-I', '-l'], ['-L'], ['-l'], ['-I', '-L'], ['-I', '-m1'], ['-a', '-m2', '-b'], ['-o', '-m2'], ['-A2', '-m2'], ['-q'],
                 ['-z', '-l'], ['-v', '-m2'], ['-m1'], ['-P', '-n']):
        for number, name in enumerate(files):
            want = run_threads(ref_grep, [*args, 'needle', name], None, work, env)
            for threads in ('1', '4'):
                got = run_threads(candidate, [*args, 'needle', name], threads, work, env)
                if got[:2] != want[:2] or messages(got[2]) != messages(want[2]):
                    raise AssertionError(f'threads {threads}, {args} of a file with holes, {name}: exit {got[0]} for {want[0]}, {len(got[1])} for {len(want[1])} bytes, '
                                         f'{got[1][:80]} for {want[1][:80]}, {got[2][:80]} for {want[2][:80]}')
                passed += 1
            if '-z' in args:  # behind long records the place depends on GNU grep's buffer
                continue
            start = (0, 7, block)[number % 3]
            want, got = (from_input(tool, [*args, 'needle'], name, start) for tool in (ref_grep, candidate))
            if got != want:
                raise AssertionError(f'{args} < {name} with holes, from {start}: left at {got[3]} for {want[3]}, exit {got[0]} for {want[0]}, {got[1][:80]} for {want[1][:80]}')
            passed += 1
        want = run_threads(ref_grep, [*args, '-r', 'needle', 'tree'], None, work, env)
        for threads in ('1', '4'):
            got = run_threads(candidate, [*args, '-r', 'needle', 'tree'], threads, work, env)
            if got[:2] != want[:2] or messages(got[2]) != messages(want[2]):
                raise AssertionError(f'threads {threads}, {args} -r of files with holes: exit {got[0]} for {want[0]}, {len(got[1])} for {len(want[1])} bytes')
            passed += 1
    shutil.rmtree(work)
    return passed


def check_large_files(candidate, ref_grep, root, env):
    """One file that several threads divide among themselves gives the same result as on one thread."""
    work = root / 'large'
    work.mkdir()
    block = 98304  # GNU grep looks for NUL bytes in blocks of this size
    text = large_text(1, 6_300_000)
    files = {'text': text + b'\n', 'open_end': text, 'second': large_text(2, 5_000_000) + b'\n', 'small': b'needle\nx\n'}
    line_at = text.index(b'\n', 24 * block) + 1
    # no matter how far a line reaches, it belongs to one part
    files['long_line'] = text[:line_at] + b'long ' * 150_000 + b'needle\n' + text[line_at:] + b'\n'
    files['long_end'] = text + b' end' * 200_000
    files['one_line'] = text.replace(b'\n', b' ')
    files['zeros'] = text.replace(b'\n', b'\0')
    for name, places in {'nul_start': [70], 'nul_soon': [7 * block + 7], 'nul_early': [13 * block + 300], 'nul_late': [40 * block + 5000], 'nul_inside': [29 * block + 90000], 'nul_border': [36 * block],
                         'nul_before': [36 * block - 1], 'nul_block': [37 * block - 1], 'nul_two': [30 * block + 9, 50 * block + 9],
                         'nul_end': [len(text)]}.items():
        data = bytearray(text + b'\n')
        for place in places:
            data[place] = 0
        files[name] = bytes(data)
    for name, data in files.items():
        (work / name).write_bytes(data)
    settle(work)

    options = [
        ['-n'], ['-b'], ['-nb'], ['-c'], ['-v'], ['-vn'], ['-vc'], ['-o'], ['-on'], ['-ob'], ['-l'], ['-L'], ['-q'], ['-H', '-n'], ['-h'],
        ['-m', '3'], ['-m', '3', '-n'], ['-m', '40000', '-n'], ['-m', '40000', '-c'], ['-m', '1000000', '-c'], ['-m', '0'],
        ['-A', '1', '-n'], ['-B', '2', '-n'], ['-C', '1', '-b'], ['-i', '-n'], ['-w', '-n'], ['-x', '-n'], ['-a', '-n'], ['-I', '-n'], ['-T', '-n'],
        ['-z', '-c'], ['-z', '-l'], ['-s'], ['--line-buffered', '-n'], ['--color=always', '-n'], ['-Z', '-c', '-H'],
    ]
    cases = [([*option, pattern], [name]) for option in options for pattern, name in (('needle', 'text'), ('foo 12$', 'open_end'))]
    cases += [([option, 'needle'], [name]) for name in files for option in ('-n', '-c', '-vb', '-oI', '-l')]
    # little output, and so a thread takes several parts in a row
    cases += [([option, 'Foo nil x nil', '-e', ' end'], [name]) for name in files for option in ('-b', '-oH', '-A1')]
    cases += [(['-n', pattern], ['text']) for pattern in ('^$', '', 'nothing like this', '^Foo', '\\(x\\) \\1', 'nil return nil return nil')]
    cases += [([option, 'needle', '-e', 'return nil'], ['small', 'text', 'nul_late', 'missing', 'second', 'small'])
              for option in ('-n', '-c', '-l', '-m2', '-A1', '-L')]
    cases += [(['-r', option, 'needle'], ['.']) for option in ('-c', '-l')]
    passed = 0
    for number, (args, names) in enumerate(cases):
        def shape(result):
            code, out, err = result
            return code, out, len(err.splitlines())
        want = shape(run_threads(ref_grep, [*args, *names], None, work, env))
        for threads in ('2', '4', '8') if number % 2 else ('1', '3', '4'):
            got = shape(run_threads(candidate, [*args, *names], threads, work, env))
            if got != want:
                raise AssertionError(f'threads {threads}, {args} {names}: exit {got[0]} for {want[0]}, '
                                     f'{len(got[1])} for {len(want[1])} bytes, messages {got[2]} for {want[2]}')
            passed += 1
    for args, redirect in ((['-n', 'needle', 'text'], '<&-'), (['-c', 'needle', '-', 'text'], '<&-'), (['-q', 'needle', 'text'], '>&-')):
        want = run_redirected(ref_grep, args, work, env, redirect)
        got = run_redirected(candidate, ['-j', '4', *args], work, env, redirect)
        if (got.returncode, got.stdout) != (want.returncode, want.stdout):
            raise AssertionError(f'threads 4, large {args} {redirect}: exit {got.returncode} for {want.returncode}, '
                                 f'{len(got.stdout)} for {len(want.stdout)} bytes, {got.stderr[:200]!r}')
        passed += 1
    return passed + check_early_end(candidate, work, env) + check_changing_file(candidate, ref_grep, work, env) + check_exhausted(candidate, root, env)


def check_early_end(candidate, work, env):
    """Once the first match is found, no thread goes on with the rest of a large file."""
    if is_emulated(candidate) or not shutil.which('strace') or subprocess.run(['strace', '-qq', '-o', os.devnull, 'true'], capture_output=True).returncode != 0:
        return 0
    path = work / 'early'
    path.write_bytes(b'nothing to be found here\n' * 80_000 + b'needle\n' + b'nothing to be found here\n' * 2_400_000)
    size = path.stat().st_size
    log = work / 'calls'
    passed = 0
    for args in (['-l'], ['-q'], ['-L']):
        for threads in ('1', '2', '4', '8'):
            done = subprocess.run(['strace', '-f', '-qq', '-e', 'trace=read,pread64', '-o', str(log), str(candidate), '-j', threads, *args, 'needle', 'early'],
                                  cwd=work, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=120)
            read = sum(int(line.rsplit('= ', 1)[1]) for line in log.read_text(errors='replace').splitlines() if line.rsplit('= ', 1)[-1].isdigit())
            if done.stderr or not 2_000_000 < read < size / 3:
                raise AssertionError(f'threads {threads}, {args}: read {read} of {size} bytes, and the first match is behind 2000000: {done.stderr[:200]!r}')
            passed += 1
    path.unlink()
    return passed


def check_exhausted(candidate, root, env):
    """A back-reference that needs more memory than there is ends the run with a message and exit code 2.

    GNU grep takes minutes for such a line, so this looks for what it documents for an error, not at its output.
    The line comes last: a thread that finds the end of the list must not take that for the end of a good run.
    """
    work = root / 'exhausted'
    work.mkdir()
    names = [f'small{i:03}' for i in range(300)]
    for name in names:
        (work / name).write_bytes(b'one line\nab ab\n')
    (work / 'long').write_bytes(b'a' * 4_000_000 + b'bz\n')
    for threads in ('1', '2', '4', '4', '8'):
        code, out, err = run_threads(candidate, ['-c', '-E', '^(.)*\\1z$', *names, 'long'], threads, work, env)
        if code != 2 or not err.endswith(b': memory exhausted\n') or not out.startswith(b'small000:0\n'):
            raise AssertionError(f'threads {threads}, a line that needs too much memory: exit {code}, {len(out)} bytes, {err[:200]!r}')
    return 5


def check_changing_file(candidate, ref_grep, work, env):
    """A file that grows or shrinks while it is searched. The search stands still once the pipe is full."""
    text = large_text(3, 9_000_000) + b'\n'
    path = work / 'changing'
    more = b'needle at the new end\n' * 3
    keep = text.index(b'\n', 5_000_000) + 1
    passed = 0
    for grows in (True, False):
        for threads in ('1', '2', '4', '8'):
            path.write_bytes(text)
            before = run_threads(ref_grep, ['-n', 'needle', 'changing'], None, work, env)[1]
            child = subprocess.Popen([str(candidate), '-j', threads, '-n', 'needle', 'changing'], cwd=work, env=env, bufsize=0,
                                     stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            first = child.stdout.read(1)
            time.sleep(0.05)
            if grows:
                with open(path, 'ab') as out:
                    out.write(more)
            else:
                os.truncate(path, keep)
            out, err = child.communicate(timeout=60)
            out = first + out
            after = run_threads(ref_grep, ['-n', 'needle', 'changing'], None, work, env)[1]
            # several threads may be through with the file while the output waits for the pipe
            good = (out == after or (out == before and threads != '1')) if grows else out.startswith(after) and before.startswith(out)
            if child.returncode != 0 or err or not good:
                raise AssertionError(f'threads {threads}, file that {"grows" if grows else "shrinks"}: exit {child.returncode}, '
                                     f'{len(out)} bytes, {len(before)} before and {len(after)} after, {err[:200]!r}')
            passed += 1
    return passed


def other_places(root):
    """Directories to repeat a check in: one on the file system of root, and one on a file system without a disk."""
    yield root / 'place'
    if os.path.isdir('/dev/shm') and os.access('/dev/shm', os.W_OK) and os.stat('/dev/shm').st_dev != os.stat(root).st_dev:
        with tempfile.TemporaryDirectory(prefix='test_fgrep_', dir='/dev/shm') as tmp:
            yield Path(tmp) / 'place'


def elf_machine(path):
    with open(path, 'rb') as fh:
        head = fh.read(20)
    return head[18:20] if head[:4] == b'\x7fELF' else None


def machines(candidate):
    """The processors that the candidate, or the programs which it names if it is a script, are made for."""
    own = elf_machine(candidate)
    if own is not None:
        return {own}
    text = Path(candidate).read_bytes()
    names = [os.fsdecode(word) for word in text.split()] if text[:2] == b'#!' else []
    return {elf_machine(name) for name in names if os.path.isfile(name)} - {None}


def is_emulated(candidate):
    """Is the candidate, or a program that this script starts, made for another processor than Python here?

    FIRE_EMULATED=1 says so where it does not show: for x64 programs under qemu on an x64 host, to test an old CPU.
    """
    if os.environ.get('FIRE_EMULATED') == '1':
        return True
    native = elf_machine(sys.executable)
    return native is not None and bool(machines(candidate) - {native})


def check_read_error(candidate, ref_grep, root, env):
    """A read that fails is reported, also when the one before it brought less than it could.

    On a disk that can only happen at the start of a block. Elsewhere it can happen anywhere, so there a file
    ends only where a read brings nothing.
    """
    if not shutil.which('strace') or subprocess.run(['strace', '-qq', '-o', os.devnull, 'true'], capture_output=True).returncode != 0:
        return 0
    passed = 0
    for place in other_places(root):
        place.mkdir()
        disk = os.major(place.stat().st_dev) != 0
        for i in range(40):
            (place / f'f{i}').write_bytes(b'0123456789abcde\n' * (32 * (i % 5)) + b'an end\n' * (i % 3))
        for size in (512, 4096, 36864, 200704, 397312, 1 << 20):
            (place / f'blocks{size}').write_bytes(b'0123456789abcde\n' * (size // 16))
        # which read of which file fails first: the last one, which brings nothing, or one in the middle
        trials = [('f3', 2), ('blocks512', 2), ('blocks4096', 2), ('blocks36864', 2), ('blocks200704', 2), ('blocks397312', 3),
                  ('blocks1048576', 2)]
        if b'\xb7\0' not in machines(candidate):  # on ARM64 two reads are enough for this one, so no third can fail
            trials.append(('blocks200704', 3))
        for name, when in trials if disk else [*trials, ('f1', 2), ('f4', 2), ('f12', 2)]:
            broken = place / name
            strace = ['strace', '-f', '-qq', '-o', os.devnull, '-P', str(broken), '-e', f'inject=read:error=EIO:when={when}+']
            for text in ('no such text', 'cde') if broken.stat().st_size < 98304 else ('no such text',):
                args = ['-r', '-c', text, str(place)]
                want, *found = [
                    subprocess.run([*strace, *argv], cwd=root, env=env, capture_output=True, timeout=60)
                    for argv in ([str(ref_grep), *args], *([str(candidate), *([] if t is None else ['-j', t]), *args] for t in THREADS))]
                for threads, got in zip(THREADS, found):
                    if (got.returncode, got.stdout) != (want.returncode, want.stdout) or messages(got.stderr) != messages(want.stderr) or not want.stderr:
                        raise AssertionError(f'threads {threads}, read error in {broken}, {text}: exit {got.returncode}, {got.stderr[:200]!r}; '
                                             f'expected {want.returncode}, {want.stderr[:200]!r}')
                    passed += 1
    return passed


def check_unread_directory(candidate, ref_grep, root, env):
    """A directory whose names cannot be read is reported by its name; one that is removed once it is open is empty."""
    if not shutil.which('strace') or subprocess.run(['strace', '-qq', '-o', os.devnull, 'true'], capture_output=True).returncode != 0:
        return 0
    top = root / 'unread'
    (top / 'one' / 'two').mkdir(parents=True)
    for place in (top, top / 'one', top / 'one' / 'two'):
        (place / 'file').write_bytes(b'needle\n')
    passed = 0
    # two calls for each directory: the second one brings nothing
    for names in ([], ['.'], ['./'], ['one'], ['one/'], ['one//', 'file'], ['../unread///']):
        for when in range(1, 5 if names and names[0].startswith('one') else 7):
            strace = ['strace', '-f', '-qq', '-o', os.devnull, '-e', f'inject=getdents64:error=EIO:when={when}']
            args = ['-r', 'needle', *names]
            want, *found = [
                subprocess.run([*strace, *argv], cwd=top, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
                for argv in ([str(ref_grep), *args], *([str(candidate), *([] if t is None else ['-j', t]), *args] for t in THREADS))]
            for threads, got in zip(THREADS, found):
                if (got.returncode, got.stdout, messages(got.stderr)) != (
                        want.returncode, want.stdout, messages(want.stderr)) or not want.stderr:
                    raise AssertionError(f'threads {threads}, error {when} in a directory, {args}: exit {got.returncode}, {got.stderr[:200]!r}; '
                                         f'expected {want.returncode}, {want.stderr[:200]!r}')
                passed += 1
    outer = root / 'removed'
    gone = outer / 'gone'
    for argv in ([str(ref_grep)], *([str(candidate), *([] if t is None else ['-j', t])] for t in THREADS)):
        gone.mkdir(parents=True)
        strace = ['strace', '-f', '-qq', '-o', os.devnull, '-e', 'inject=getdents64:delay_enter=300000:when=3']
        child = subprocess.Popen([*strace, *argv, '-r', 'needle', '.'], cwd=outer, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        while child.poll() is None and not is_open(child.pid, gone):
            time.sleep(0.005)
        gone.rmdir()
        out, err = child.communicate(timeout=60)
        if (child.returncode, out, err) != (1, b'', b''):
            raise AssertionError(f'{argv}, a directory that is removed: exit {child.returncode}, {out[:200]!r}, {err[:200]!r}; expected 1 and nothing')
        passed += 1
    return passed


def is_open(parent, path):
    """Whether a child of this process has the file or directory open."""
    try:
        for child in Path(f'/proc/{parent}/task/{parent}/children').read_text().split():
            if any(os.readlink(entry) == str(path) for entry in Path(f'/proc/{child}/fd').iterdir()):
                return True
    except OSError:
        pass
    return False


def check_output_file(candidate, ref_grep, root, env):
    """The file that output goes to is not searched, whatever its name and wherever it is, and that is reported."""
    passed = 0
    for place in other_places(root / 'out'):
        place.parent.mkdir(exist_ok=True)
        tree = place / 'tree'
        for i in range(60):
            path = tree / f'd{i % 7}' / f'f{i}'
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'a needle\nand more\n' * (i % 4) + b'nothing\n' * i)
        for where in ('tree/d3/out', 'out'):
            for start in (None, b'', b'old text\n', b'old needle\nanother\n', b'old needle\n' * 30000):
                for args in (['-r', 'needle', 'tree'], ['-r', 'no such text', 'tree'], ['-r', '-n', '-v', 'more', 'tree'], ['-r', '-s', 'needle', 'tree'],
                             ['-r', '-l', 'needle', 'tree'], ['-r', '-c', 'needle', 'tree'], ['-r', '-L', 'needle', 'tree'], ['-r', '-T', 'needle', 'tree'],
                             ['-r', 'needle', 'tree/d3'], ['needle', 'tree/d3/f3', 'tree/d3/out'], ['-r', '-m1', 'needle', 'tree'], ['-r', '--include=o*', 'needle', 'tree']):
                    results = []
                    for argv in ([str(ref_grep), *args], *([str(candidate), *([] if t is None else ['-j', t]), *args] for t in THREADS)):
                        target = place / where
                        target.unlink(missing_ok=True)
                        (tree / 'd3/out').unlink(missing_ok=True)
                        if start is not None:
                            target.write_bytes(start)
                        with open(target, 'wb' if start is None else 'ab') as out:
                            if where == 'out':  # a second name of the file
                                os.link(target, tree / 'd3/out')
                            done = subprocess.run(argv, cwd=place, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.PIPE, timeout=60)
                        results.append((done.returncode, target.read_bytes(), messages(done.stderr)))
                    for threads, got in zip(THREADS, results[1:]):
                        if got != results[0]:
                            raise AssertionError(f'threads {threads}, {args} with output to {place / where}, which held {start!r:.30}: '
                                                 f'{got!r:.600}; expected {results[0]!r:.600}')
                        passed += 1
    return passed


def check_scans(candidate, ref_grep, root, env):
    """Input long enough for a search plan, and patterns whose plans use every kind of scan, alone and together."""
    state = 99
    def rnd(n):
        nonlocal state
        state = (state * 1103515245 + 12345) & 0x7fffffff
        return (state >> 8) % n

    letters = b'aaabcdeeeefghiiijklmnnnoooprrrsssttttuvwxyz      '
    words = [b'license', b'License', b'LICENSE', b'liCense', b'end_of_file', b'x@y', b'job[1]', b'42', b'K-9', b'zebra {']
    def flipped(word):  # one byte with the bit 32 changed: another case, or no letter at all
        at = rnd(len(word))
        return word[:at] + bytes([word[at] ^ 32]) + word[at + 1:]

    def text(lines, rare):
        out = []
        for _ in range(lines):
            line = bytes(letters[rnd(len(letters))] for _ in range(rnd(50)))
            if rnd(rare) == 0:
                word = words[rnd(len(words))]
                line += (word if rnd(3) else flipped(word)) + bytes(letters[rnd(len(letters))] for _ in range(rnd(9)))
            if rnd(rare * 3) == 0:
                line += str(rnd(1000)).encode()
            if rnd(rare * 3) == 0:
                line += bytes([1 + rnd(6)]) + b'.'
            out.append(line.replace(b'\n', b' ').replace(b'\0', b' '))
        return b'\n'.join(out) + b'\n'

    (root / 'scan_few').write_bytes(text(9000, 90))
    (root / 'scan_many').write_bytes(text(9000, 4))
    # the second half looks different, so that the plan changes
    (root / 'scan_turn').write_bytes(text(5000, 200) + text(9000, 2).upper() + text(3000, 9))
    cases = [['-i', x] for x in ('license', 'LICENSE', 'end_of', 'x@y', 'job\\[1', 'k-9', 'zebra {', '42', 'zq', 'e', 'li.ense', 'lic[a-f]nse')]
    cases += [['-i', '-w', 'license'], ['-i', '-x', 'zebra {'], ['-i', '-E', 'license|zebra'], ['-i', '-E', 'license|x@|k-9|42'], ['-i', '-F', '-e', 'licen', '-e', 'EBRA']]
    cases += [['-E', x] for x in ('[Ll]icen', '[Ll][Ii][Cc]', '[Zz]e[Bb]ra', '[@`]y', 'x[@`]', '[_\x7f]o[fF]', '[Kk][-\r]9', '[Jj]ob[[{]', '([Ll]icen|42)', '[lL]i[cC]e|[kK]-')]
    # scans for two ranges beside one for a single byte, which may be the number of masks they take
    cases += [['-E', f'{x}|{chr(c)}'] for x in ('[0-9][0-9]', '[0-9][0-9][0-9]', '[0-9][a-f]', 'q[0-9]') for c in range(1, 7)]
    passed = 0
    for args in cases:
        for option in ('-c', '-n', '-ob'):
            argv = ['-a', option, *args, 'scan_few', 'scan_many', 'scan_turn']
            want = subprocess.run([str(ref_grep), *argv], cwd=root, env=env, capture_output=True, timeout=60)
            got = subprocess.run([str(candidate), *argv], cwd=root, env=env, capture_output=True, timeout=60)
            if (got.returncode, got.stdout, messages(got.stderr)) != (want.returncode, want.stdout, messages(want.stderr)):
                raise AssertionError(f'scans {argv}: exit {got.returncode}, {len(got.stdout)} of {len(want.stdout)} bytes, {got.stdout[:60]!r} for {want.stdout[:60]!r}')
            passed += 1
    return passed


def near(word):
    """The word, and what is almost it."""
    return [word, word, word, word.swapcase(), word[:-1], word[1:], word + b'x', b'_' + word, word + b'9', b'/' + word,
            word[:1] + b'~' + word[1:]]


def dense_text(rng, words, size, mean, share):
    """Lines of `mean` tokens on average, of which about `share` are one of the words or almost."""
    close = [token for word in words for token in near(word)]
    junk = [b'lorem', b'ipsum', b'12', b'.', b'-', b'zz', b'', b'aa', b'oo oo', *(b'e' * n for n in (60, 63, 64, 65, 130))]
    pool = []
    for _ in range(400):
        tokens = [rng.choice(close) if rng.random() < share else rng.choice(junk[:9] if rng.random() < .97 else junk)
                  for _ in range(int(rng.expovariate(1 / mean)))]
        pool.append(rng.choice([b' ', b' ', b'']).join(tokens) + b'\n')
    data = bytearray()
    while len(data) < size:
        data += rng.choice(pool)
    return data


def check_dense(candidate, ref_grep, root, env):
    """Matches in so many lines that they are looked for in blocks of 64 bytes, and all that is printed from there."""
    rng = random.Random(20)
    words = [b'INFO', b'the', b'status=200', b'ab', b'x@y', b'request-id-12345']
    short = dense_text(rng, words, 90000, 5, .7)
    files = {'dense_short': short + b'the last line has no end: INFO',
             'dense_long': dense_text(rng, words, 200000, 60, .5),
             'dense_even': b''.join((rng.choice(near(rng.choice(words))) + b' ').ljust(rng.choice([62, 63, 64, 127]), b'.') + b'\n' for _ in range(1500)),
             'dense_wide': b''.join(bytes(line) for _ in range(12) for line in (
                 short[:9000], b'\n' * 70, b'INFO ' + b'-' * rng.choice([3990, 3995, 4090, 4096, 70000]) + b' the\n', b'-' * 4500 + b'\n')),
             'dense_words': dense_text(rng, words, 60000, 1, .9),
             'dense_nul': short[:70001] + b'\0' + short[70001:]}
    for name, data in files.items():
        (root / name).write_bytes(data)
    patterns = [['INFO'], ['-i', 'info'], ['-w', 'the'], ['-i', '-w', 'THE'], ['status=200'], ['ab'], ['-i', 'x@y'], ['request-id-12345'], ['e'],
                ['[eo]'], ['-i', 'n'], ['-e', 'INFO', '-e', 'status=200'], ['-E', 'INFO|the|ab'], ['-E', '-w', 'the|ab'],
                ['-E', '(a|b|e|t|o)\\1'], ['-E', '(the|INFO)[^.]* \\1'], ['\\([a-z]\\)\\1\\1'], ['-E', '\\b(INFO|ab)\\b.*\\1$'], ['-x', 'the'], ['-i', '-x', 'info'], ['^x@y$'],
                ['-x', '-e', 'the', '-e', 'INFO'],
                ['^ab'], ['-i', 'the$']]
    modes = [[], ['-c'], ['-n'], ['-v'], ['-n', '-v'], ['-c', '-v'], ['-H', '-n'], ['-m', '7'], ['-n', '-m', '500'], ['-v', '-m', '300'], ['-o', '-b']]
    passed = 0
    for pattern in patterns:
        for mode in modes:
            for name in files:
                argv = [*mode, *pattern, name]
                want = subprocess.run([str(ref_grep), *argv], cwd=root, env=env, capture_output=True, timeout=60)
                got = subprocess.run([str(candidate), *argv], cwd=root, env=env, capture_output=True, timeout=60)
                if (got.returncode, got.stdout, messages(got.stderr)) != (want.returncode, want.stdout, messages(want.stderr)):
                    raise AssertionError(f'dense {argv}: exit {got.returncode}, {len(got.stdout)} of {len(want.stdout)} bytes, '
                                         f'{got.stdout[:60]!r} for {want.stdout[:60]!r}')
                passed += 1
    # Exhaust the low six position bits with a dense pair, leave the
    # matching line open over several blocks and include empty lines.
    # Overlapping starts must count once, even with inverted selection.
    part = b'.' * 63 + b'abab\na\nb\n\naab\nab\naaaba\nAB\nab' + b'x' * 202 + b'ab\n' + b'a' * 64 + b'\n'
    pairs = part * 103 + b'\nlast ab'
    path = root / 'dense_pairs'
    for tail in (b'', b'\n' * 130, b'\0ab\n'):
        path.write_bytes(pairs + tail)
        for args in (['-Fac', 'ab'], ['-Favc', 'ab'], ['-Fac', 'aa'], ['-Favc', 'aa'],
                     ['-Fac', 'abc'], ['-Fawc', 'ab'], ['-Faxc', 'ab'], ['-Faic', 'ab']):
            argv = [*args, path.name]
            want = run_tool(ref_grep, argv, root, env)
            got = run_tool(candidate, argv, root, env)
            if (got.returncode, got.stdout, got.stderr) != (want.returncode, want.stdout, want.stderr):
                raise AssertionError(f'dense pairs {argv} tail={len(tail)}: {got!r} vs {want!r}')
            passed += 1
    return passed


# Characters of one to four bytes, with letters whose case pairs have another length, are three, or are ASCII.
CHARACTERS = '''é
É
aéb
xéy
a
ab
aa
éé
ééé
naïve café
Привет мир
ПРИВЕТ МИР
straße STRASSE ẞ
\u017fun sun SUN
\u0131i I i \u0130
\u212a k K
日本語 テキスト
ελληνικά Σίσυφος ς
a b
a\u3000b
a\u00a0b
x😀y
😀😀
ǅ ǆ Ǆ
\u212b å Å
€ 5
\u00b5 \u03bc \u039c
\u1c80 в В [\u1c80] ⱥ Ⱥ ა Ა
١٢٣ 123
x^y \u0085 \u2028 \u200b \u0301 \U0010ffff

'''.encode()
CHARACTER_CASES = [
    *(['-o', p] for p in ('.', '..', '[é]', '[^a]', '[[:alpha:]]*', '\\w*', '\\W*', '\\s', '\\S*', '😀*', 'é*')),
    *(['-i', p] for p in ('é', 'É', 'привет', 'straße', 'ẞ', 'sun', '\u017f', '\u0131', '\u1c80', 'в', 'ⱥ', 'Ა', '\u212a')),
    *(['-i', '-o', p] for p in ('s', 'i', 'k', '\u0130', 'ǆ', 'ǅ', 'Ǆ', '\u00b5', '\u03bc', 'ς', 'å', '\u212b', '[s]*', '[^s]*', '[\u017f]', '[^\u017f]*',
                                '[\u0131]', '[σ]*', '[ς]', '[^σ]*', '[a-z]*', '[^a-z]*', '[[:upper:]]*', '[[:lower:]]*', '[^s ]*')),
    *(['-E', '-o', p] for p in ('é{2}|^.$', '.{3}', '😀+', '(é|a)+', 'x.y', 'x[^a]y', '[[:upper:]]+', '[[:lower:]]+', '[[:punct:]]', '[[:digit:]]', '[[:space:]]',
                                '[[:blank:]]', '[[:cntrl:]]', '[[:graph:]]+', '[[:print:]]+', '[^[:print:]]', '[é😀]', '[é日]+', '(.)\\1', 'a|é|日本',
                                '[[:alpha:]é]+x*', '\\w{3,5}', '^.{2,4}', '.*b', 'é.*', '(é|É)?b', '[^[:alpha:]]+', '[^[:punct:]a-z]+', '[^😀]+', '[€]',
                                '[[:digit:][:cntrl:]]+')),
    *([*flags, p] for p in ('^a.b$', '^.$', '^..$', '[[:alpha:]]', 'é') for flags in ([], ['-c'], ['-v'], ['-n', '-A', '1'])),
    ['-x', '.'], ['-x', '..'], ['-E', '-x', '.*'], ['-E', '(.)\\1'], ['-E', '^\\w{5}'], ['-E', '\\w{50}'], ['-E', 'é.*b'], ['-c', ''],
    ['-F', 'é'], ['-F', '-i', 'é'], ['-F', '-i', '-e', 'é', '-e', 'сир'], ['-F', '-i', '-o', '-e', 'ПРИ', '-e', 'мир'], ['-F', '-x', '-i', 'éé'],
    ['-o', '-b', 'é'], ['-o', '-b', '.b'], ['--color=always', 'é.'], ['--color=always', '-i', 'É'], ['-l', '-i', 'STRASSE'], ['-q', 'É'], ['-L', '日本'],
    ['-e', 'é', '-e', '日.', '-e', 'x', '-o'], ['-i', '-e', 'k', '-e', 'ПРИВЕТ', '-n'], ['-m', '2', 'é'], ['-z', '-c', 'é']]
# The assertions about words and -w, with the characters on either side of a match.
WORD_CASES = [
    *(['-o', '-b', p] for p in ('\\bé', 'é\\b', '\\Bé', 'é\\B', '\\<.', '.\\>', '\\b.', '.\\B', '\\B.\\B', '\\<[[:alpha:]]*\\>', '\\<\\w', 'a\\b.', '.\\<é',
                                      '\\bм', 'р\\b', '^\\B', '\\B$', '\\b..\\b', 'e\\>.')),
    *(['-c', p] for p in ('\\b', '\\B', '\\<', '\\>', '^\\b', '\\b$', '\\<\\>', '\\w\\b\\W', 'é\\b', '\\bé')),
    *(['-w', *flags, p] for p in ('y', 'é', 'a', 'éé', 'мир', '.', '..', 'a.', '[^a]', '\\W', '本', 'テ.*', 'sun', '123', '😀') for flags in ([], ['-o', '-b'])),
    *(['-w', *flags, '-E', p] for p in ('a*', 'é*', '.{0,2}', ' {0,2}', '\\.*', '(é|)', 'a?é?', '.{1,3}', '(a|aé)', '(é|ééé)', '(.)\\1', '(a*)\\1', '\\w*', '\\W*',
                                        '^.*', '.*$', '[[:lower:]]?', 'x*y?') for flags in ([], ['-o'], ['-c', '-v'])),
    ['-w', '-i', 'É'], ['-w', '-i', 's'], ['-w', '-F', 'y'], ['-w', '-F', '-i', 'éé'], ['-w', '-F', '-e', 'a', '-e', 'é'], ['-w', '-x', '.*'],
    ['-w', '-n', '-e', 'é', '-e', 'мир'], ['-w', '--color=always', 'é.*'], ['-w', '-m', '2', 'a'], ['-w', '-z', '-c', 'é'], ['-w', ''], ['-w', '-v', ''],
    *([*flags, '-E', p] for p in ('(é)\\1', '(.)\\1\\b', '\\b(.).*\\1', '(k|\u212a).*\\1', '(s).*\\1', '(σ).*\\1', '(п).*\\1', '(ß)\\1', '(ǆ).*\\1', '([^a])\\1',
                                  '(ⱥ) \\1', '(.)(.)\\2\\1') for flags in ([], ['-i'], ['-i', '-o'])),
    # what the C library needs for one of several patterns, or for all of them
    *([*flags, '-e', p, '-e', q] for p, q in (('\\bé*', 'a'), ('\\w*', 'a'), ('[[:alpha:]]', 'é'), ('[^a]', 'y'), ('\\W', '.y'), ('.', '\\<a'), ('\\(.\\)\\1', 'é*'), ('x*', '[[:punct:]]'))
      for p, q in ((p, q), (q, p)) for flags in ([], ['-o', '-b'], ['-w'], ['-w', '-o', '-b'], ['-c', '-v'])),
    *([*flags, '-E', p] for p in ('()', '()x*', '(()|é)', 'x*()') for flags in (['-w'], ['-w', '-o', '-b'], ['-w', '-c', '-v'])),
    *(['-c', *flags, p] for p in ('a\\b\\{1\\}', 'é\\b\\{1\\}', '\\ba', 'a\\b') for flags in ([], ['-v']))]
# Lines with bytes that belong to no character, between others.
TORN = CHARACTERS + (b'\xc3\naa\n\xe9\xc3\xa9\na\xc3\nx\xc3\xa9\xffy\n\xe4\xb8\n\xff\xfe\n\xe9 y\xaa y \xd7y\nk\xf4\x90\x80\x80k\n\xed\xa0\x80\n\xf0\x9f\x98 \xf0\x9f\x98\x80\n'
                     b'\x80\x80\x80 a\nab\n\xc3\xa9\n\nword\xc3 word\naa b\naa\n\xc0\x80\n\xf8\x88\x80\x80\x80\nxay\n'
                     b'\xf4\x90\x80\x80\n\xf4\x8f\xbf\xbf\na\xed\xa0\x80b\n\xc3\xa9\xc9 \xc3\xa9\xe9\n\xed\xa0\x80 \xc3\xa9 \xed\xa0\x80\n\xc3\xa9b\xe6\x97\xa5\xe6\x97\xa5 a\n')
TORN_CASES = [
    *([*flags, p] for p in ('.', '^.$', 'a', '^a', '$', 'é', '[^a]', '^..$', '\\W', '\\w', '\\s', 'y', '\\by', '\\By', 'y\\>', '.y', 'k.k', 'word') for flags in (
        [], ['-c'], ['-n'], ['-o'], ['-o', '-b'], ['-v'], ['-a'], ['-a', '-o', '-b'], ['-a', '-w'], ['-w'], ['-w', '-o'], ['-m', '3'], ['-l'], ['-I'],
        ['-A', '1'], ['-B', '1', '-n'], ['-C', '1', '-n'], ['--color=always'], ['-a', '--color=always'], ['-x'], ['-i', '-o', '-b'], ['-i', '-a', '-o'])),
    *([*flags, '-E', p] for p in ('.*', 'a*', '.{0,2}', '(.)\\1', '(a).*\\1', '.*y', '[[:alpha:]]+', '[^[:alpha:]]+') for flags in ([], ['-o'], ['-a', '-o'], ['-a', '-w'], ['-v'])),
    ['-F', 'a'], ['-F', '-n', '-v', 'a'], ['-F', '-o', 'é'], ['-F', '-i', 'É'], ['-F', '-c', ''], ['-F', ''], ['-F', '-n', '-b', ''], ['-q', 'word'], ['-s', '-n', 'y'],
    ['-z', 'word'], ['-z', '-c', '.'], ['-L', 'zz'], ['--binary-files=text', '.y'], ['--binary-files=without-match', 'y'], ['-F', '-x', 'aa'],
    ['-n', '-A', '2', '-m', '2', 'word'],
    *([*flags, '-e', '\\bé\\b', '-e', '.'] for flags in ([], ['-c'], ['-o'], ['-w'], ['-w', '-c'], ['-w', '-o', '-b'])),
    *([*flags, '-E', '-e', 'x*', '-e', '.*.{2}\\<'] for flags in ([], ['-o'], ['-w'], ['-w', '-a'], ['-w', '-c'], ['-w', '-o', '-b'])),
    *(['-i', *flags, '-E', p] for p in ('(.)\\1', '(é)\\1', '.{2,}', '.b', '.*b') for flags in ([], ['-c'], ['-o'], ['-a', '-o', '-b']))]
# Patterns with such bytes; they match nothing but themselves, and in brackets nothing.
TORN_PATTERNS = [b'\xff', b'y\xaa', b'\xc3', b'[\xff]', b'[a\xc3]', b'\xffy', b'(\xff)', b'\xff*', b'\xe9', b'^\xc3$', b'\xc3\xa9\xff', b'[^\xff]', b'.\xff', b'\xff+y',
                 b'\xff|ab', b'\\\xff']
# What decides about the locale: the first of these names that is set and not empty.
LOCALES = [{'LC_ALL': 'C.UTF-8'}, {'LC_ALL': 'C.utf8'}, {'LC_ALL': 'C.UTF8'}, {'LC_ALL': 'C.utf-8'}, {'LC_ALL': 'C'}, {'LC_ALL': 'POSIX'}, {},
           {'LANG': 'C.UTF-8'}, {'LC_CTYPE': 'C.UTF-8'}, {'LC_CTYPE': 'C.UTF-8', 'LANG': 'C'}, {'LC_CTYPE': 'C', 'LANG': 'C.UTF-8'},
           {'LC_ALL': 'C', 'LC_CTYPE': 'C.UTF-8', 'LANG': 'C.UTF-8'}, {'LC_ALL': 'C.UTF-8', 'LC_CTYPE': 'C', 'LANG': 'C'},
           {'LC_ALL': '', 'LC_CTYPE': 'C.UTF-8'}, {'LC_ALL': '', 'LC_CTYPE': '', 'LANG': 'C.UTF-8'}, {'LC_ALL': '', 'LC_CTYPE': 'C', 'LANG': 'C.UTF-8'},
           {'LC_COLLATE': 'C.UTF-8'}]


def character_files():
    """Text whose blocks, reads and parts end inside of characters, and ASCII text with few other lines."""
    rng = random.Random(22)
    wide = ['é', 'É', 'Ж', 'ж', '日', '本', '😀', '𐐀', '𐐨', '\u212a', '\u017f', ' ']
    words = ['this', 'string', 'STRING', 'License', 'return', 'reXurn', 'kick', 'call(this)', 'if', 'VERSION', '12.5', 'a_1', '']
    plain = [' '.join(rng.choice(words) for _ in range(rng.randint(0, 9))) for _ in range(300)]
    other = ['ſtring', '\u017fTRING', 'thi\u017f', '\u212aic\u212a', 'reéurn', 'é(ж)', 'жcall(это)', 'ВЕРСИЯ', 'this é', '日本 string 日本']
    mixed = [rng.choice(plain) if rng.random() < .995 else rng.choice(other) for _ in range(24000)]
    for i in range(9000, 9400):  # all in one place, too
        mixed[i] = rng.choice(other)
    # bytes that are no characters, first behind three parts of the file
    torn = '\n'.join(rng.choice(plain) for _ in range(150000)).encode() + b'\nthis \xc3 string\n' + '\n'.join(
        rng.choice(plain if rng.random() < .999 else other) for _ in range(30000)).encode() + b'\n\xe9string this\nkick\n'
    turns = [rng.choice(plain) for _ in range(5000)] + [rng.choice(other) for _ in range(150000)] + [rng.choice(plain) for _ in range(5000)]
    return {**{f'wide{n}': 'a' * n + '\n' + '\n'.join(''.join(rng.choice(wide) for _ in range(rng.choice([1, 2, 5, 40, 40, 3000])))
                                                    for _ in range(1500)) for n in range(4)},
            'mixed': '\n'.join(mixed) + '\n', 'torn': torn, 'turns': '\n'.join(turns) + '\n', 'last': '\n'.join(plain * 60 + ['a \u017fTRing']), 'first': '\n'.join(['reéurn'] + plain * 60) + '\n'}


CLASS_PATTERNS = (
    '[0-9]', '[a-c]', '[0-9a-f]', '[[:alnum:]_]', '[[:alpha:]]', '[[:space:]]', '[[:punct:]]', '[xyzq]', '[bdfh]', '[bdfhj]', '[^ -~]', '[^a]', '[^0-9]', '[^0-9a-f]',
    '[^[:alnum:]_ .]', '[\t-\r]', '[\x01-\x08]', '[!-~]', '[~]', '[z-~]', '[\x7f]', '[}-\x7f]', '(a|b|[0-9])', '[ac]|[eg]', '[a-c]|x|[0-9]', '.', '[0-9]|',
    # lines without any other byte, and some that are not quite that
    '^$', '^ *$', '^k*$', '^[[:space:]]*$', '^[k-m ]*$', '^[^k]*$', '^[^0-9]*$', '^[0-9a-fk]*$', '^(k|z)*$', '^[bdfhj]*$', '^[^bdfhj]*$', '^k+$', '^(k*)$', '^k*', 'k*$', '^k{0,9}$', '^k*z$',
    '^ *$|^k', '^$|^#', '[^\x7f]', '[^~\x7f]', '^[}-\x7f]*$',
    # lines that begin with one of them, and some that are not quite that
    '^k', '^0', '^[0-9]', '^[a-j0-9]', '^[^k]', '^[^\x7f]', '^[bdf]', '^k.*', '^[0-9]k*[a-z]*', '^k?0', '^k|^0', '^kk', '^0$', '^[[:space:]]', '^(k)', '^\\bk', '^[^ ]*k')


def check_classes(candidate, ref_grep, root, env):
    """Lines that have a byte of a class, begin with one, or have no other byte. They are told in blocks of 64 bytes: ranges
    of bytes, their ends, and lines that begin or end at every place of a block."""
    work = root / 'classes'
    work.mkdir()
    rng = random.Random(1291)
    common = b'abcdefghijklmnopqrstuvwxyz .,_'
    rare = bytes(range(1, 10)) + bytes(range(11, 128))
    files = {}
    for number, (share, high) in enumerate(((.02, False), (.2, False), (.01, True), (0, False))):
        lines = []
        for i in range(2600):
            size = rng.choice((0, 0, 1, 2, 63, 64, 65, rng.randrange(20), rng.randrange(90), rng.randrange(260)))
            letters = rng.choice((common, common, b'gijklm ', b'k'))
            one = bytearray(rng.choice(rare if rng.random() < share else letters) for _ in range(size))
            if high and size and i % 9 == 0:
                one[rng.randrange(size)] = rng.randrange(128, 256)
            lines.append(bytes(one))
        files[f'mixed{number}'] = b'\n'.join(lines) + (b'' if number % 2 else b'\n')
    # one member of a class in a line, at every place, and lines that end at every place
    files['places'] = b''.join(b'k' * before + byte + b'k' * after + b'\n' + b'k' * 9 + b'\n' for before in range(66) for after in (0, 1, 70) for byte in (b'0', b'9', b'/', b':', b'a', b'\x7f')) + b'\x7f\xe9\x7f\n\xff\n~\x7f\n\x80\x7f\n'
    files['short'] = b'k\n0\n\nz~'
    files['empty lines'] = b'\n' * 300
    # a NUL byte behind the first lines, and many blocks
    files['nul'] = files['mixed0'][:70000] + b'k0k\n' * 9000 + b'\0k\n' + files['mixed0'][:5000]
    files['large'] = (files['mixed0'] + files['mixed1'] + b'\n') * 4
    for name, data in files.items():
        (work / name).write_bytes(data)
    settle(work)
    passed = 0
    for locale in ('C', 'C.UTF-8'):
        here = {**env, 'LC_ALL': locale}
        for pattern in CLASS_PATTERNS:
            for flags in (['-c'], ['-c', '-v'], ['-c', '-m', '900'], ['-c', '-a'], ['-c', '-v', '-a'], ['-c', '-x'], ['-c', '-z'], ['-n', '-a'], ['-b', '-v', '-a'],
                          ['-n', '-a', '-m', '70', '-A', '1']):
                args = [*flags, '-E', '-e', pattern, *files]
                want = subprocess.run([ref_grep, *args], cwd=work, env=here, capture_output=True)
                for threads in ('1', '4'):
                    got = subprocess.run([candidate, '-j', threads, *args], cwd=work, env=here, capture_output=True)
                    if (got.returncode, got.stdout) != (want.returncode, want.stdout):
                        raise AssertionError(f'{args} with {threads} threads in the locale {locale}: {got.stdout[:400]!r} for {want.stdout[:400]!r}')
                    passed += 1
    return passed


def check_sequences(candidate, ref_grep, work, env):
    """Which bytes are characters: a line with others is not printed as text. fgrep looks at 64 bytes at a time, from
    the first byte above 127 on, so the sequences of all kinds, whole and cut, stand at the borders of these."""
    place = work / 'sequences'
    place.mkdir()
    leads = bytes.fromhex('7f 80 bf c0 c1 c2 df e0 e1 ec ed ee ef f0 f1 f3 f4 f5 f7 f8 fb fc fd fe ff')
    seconds, others = bytes.fromhex('41 7f 80 87 88 8f 90 9f a0 bf c0 c2'), bytes.fromhex('41 80 bf c2')
    sequences = [bytes(x) for sets in ([leads], [leads, seconds], [leads, seconds, others], [leads[7:], seconds, others, others])
                 for x in itertools.product(*sets)]
    passed = 0
    for front in ('', 'é' + 'x' * 59, 'é' + 'x' * 60, 'é' + 'x' * 61, 'é' + 'x' * 62, 'x' + 'é' * 31, '日' * 21, 'xxx' + '😀' * 31):
        for tail in (b'', b'z' * 70):
            for number, sequence in enumerate(sequences):
                (place / str(number)).write_bytes(front.encode() + sequence + tail + b'\n')
            for first in range(0, len(sequences), 2500):
                argv = ['-n', '', *map(str, range(first, min(first + 2500, len(sequences))))]
                want, got = (subprocess.run([str(tool), *argv], cwd=place, env=env, capture_output=True, timeout=120) for tool in (ref_grep, candidate))
                got_lines, want_lines = (out.stdout.split(b'\n') + messages(out.stderr) for out in (got, want))
                if (got.returncode, got_lines) != (want.returncode, want_lines):
                    wrong = next((pair for pair in itertools.zip_longest(got_lines, want_lines) if pair[0] != pair[1]), (got.returncode, want.returncode))
                    raise AssertionError(f'sequences behind {front!r}, before {tail[:1]!r}: {wrong[0]!r} for {wrong[1]!r}')
                passed += 1
    shutil.rmtree(place)
    return passed


def check_characters(candidate, ref_grep, root, env):
    """In a UTF-8 locale a pattern is about characters."""
    work = root / 'characters'
    work.mkdir()
    (work / 'f').write_bytes(CHARACTERS)
    utf8 = {**env, 'LC_ALL': 'C.UTF-8'}

    def same(argv, place, stdin_data=None, threads=None, ref_argv=None, known=None):
        want = (known or {}).get(tuple(argv)) or subprocess.run([str(ref_grep), *(ref_argv or argv)], cwd=work, env=place, input=stdin_data,
                                                                capture_output=True, timeout=120)
        if known is not None:
            known[tuple(argv)] = want
        got = subprocess.run([str(candidate), *(['-j', threads] if threads else []), *argv], cwd=work, env=place, input=stdin_data,
                             capture_output=True, timeout=120)
        if (got.returncode, got.stdout, messages(got.stderr)) != (want.returncode, want.stdout, messages(want.stderr)):
            raise AssertionError(f'characters {argv}, threads {threads}, {[place.get(name) for name in ("LC_ALL", "LC_CTYPE", "LANG")]}: '
                                 f'exit {got.returncode} for {want.returncode}, {got.stdout[:200]!r} for {want.stdout[:200]!r}, {got.stderr[:80]!r}')
        return 1

    # The tables follow the Unicode version of glibc; another C library knows other letters.
    probe = subprocess.run([str(ref_grep), '-o', '-i', '[[:upper:]ა]'], input='éⱥ\u1c80𐐨აᲐ1'.encode(), env=utf8, capture_output=True).stdout
    if probe.decode(errors='replace').split() != ['é', 'ⱥ', '\u1c80', '𐐨', 'ა', 'Ა']:
        print(f'NOTE: {ref_grep} has other tables of characters, or no locale C.UTF-8; skipped the cases about characters.')
        return 0
    passed = sum(same([*args, 'f'], utf8) for args in CHARACTER_CASES)
    passed += sum(same(args, utf8, CHARACTERS) for args in CHARACTER_CASES[::7])
    (work / 'torn-lines').write_bytes(TORN)
    passed += sum(same([*args, name], place) for args in WORD_CASES + TORN_CASES for name in ('f', 'torn-lines') for place in (utf8, {**env, 'LC_ALL': 'C'}))
    passed += sum(same(args, utf8, TORN) for args in TORN_CASES[::7])
    passed += sum(same([*flags, '-e', pattern, 'torn-lines'], utf8) for pattern in TORN_PATTERNS for flags in (
        ['-E'], ['-F'], ['-E', '-a'], ['-E', '-a', '-o'], ['-E', '-a', '-w'], ['-E', '-a', '-i'], ['-F', '-a', '-i'], ['-E', '-a', '-x'], ['-F', '-a', '-o'], ['-E', '-c', '-v']))
    passed += check_sequences(candidate, ref_grep, work, utf8)
    # Whether a range may have ends that are not ASCII depends on the locale of the reference; here it goes by number.
    for ends, first, last in (('а-я', 0x430, 0x44f), ('à-ö', 0xe0, 0xf6), ('Z-é', 0x5a, 0xe9), ('😀-😂', 0x1f600, 0x1f602), ('\u2028-日', 0x2028, 0x65e5)):
        spelled = ''.join(chr(c) for c in range(first, last + 1) if chr(c) not in '[]\\^')
        if ends == 'Z-é':
            spelled = ']' + spelled.replace('-', '') + '\\[^'
        for start, flags in (('[', ['-o']), ('[^', ['-o']), *([('[', ['-o', '-i'])] if ends == 'à-ö' else [])):
            passed += same([*flags, f'{start}{ends}]', 'f'], utf8, None, None, [*flags, f'{start}{spelled}]', 'f'])
    # With -w and a pattern that can match nothing the locales differ: found by fuzzing.
    passed += sum(same(['-E', '-w', '-e', pattern], place, b'x .x\n') for place in (utf8, {**env, 'LC_ALL': 'C'})
                  for pattern in ('\\.?', '\\.?|zz', '\\.?|[^a]{1,2}\\w{1,2}(ab|a){2}'))
    passed += sum(same(['-w', *flags, '-E', '-e', '[[:print:]ⱥ日]', '-e', 'x*', '-e', '.*.{2}\\<'], utf8, 'bⱥba日日 ⱥa\ue000\ue000日ⱥba\n'.encode())
                  for flags in ([], ['-a'], ['-o'], ['-c', '-v']))
    bare = {name: value for name, value in env.items() if name not in ('LC_ALL', 'LANG')}
    passed += sum(same(args, {**bare, **names}) for names in LOCALES for args in (['-o', '.', 'f'], ['-c', '-i', 'é', 'f']))
    (work / 'patterns').write_bytes('é\nПРИВЕТ\n\u212a\n'.encode())
    passed += sum(same([*args, '-f', 'patterns', 'f'], utf8) for args in ([], ['-i'], ['-F', '-i'], ['-o', '-i']))
    large, known = character_files(), {}
    for name, text in large.items():
        (work / name).write_bytes(text if name == 'torn' else text.encode())
        for args in ([['-c', '.'], ['-o', '-b', '日.'], ['-c', '-E', '^.{40}$'], ['-n', '-i', 'éж'], ['-E', '-o', '[^é ]{5}'], ['-c', '\\w\\W'], ['-v', '-c', '😀.*😀']]
                     if name.startswith('wide') else
                     [['-c', '-i', 'string'], ['-n', '-i', 'this'], ['-i', '-o', 'kick'], ['-n', 're.urn'], ['-E', '-n', '\\w+\\(\\w+\\)'], ['-E', '-o', '\\w+\\(\\w+\\)'],
                      ['-n', '-E', '[[:upper:]]{4,}'], ['-c', '-E', '^.{10}$'], ['-v', '-n', '-i', 'string'], ['-m', '3', 're.urn'], ['-i', '-A', '1', 'ſtring'],
                      ['-n', '\\sreturn\\s'], ['-l', '-i', 'string'], ['-c', '[^a-zA-Z0-9 ().]'], ['-c', '[[:punct:]]'],
                      ['-c', '-E', '[[:digit:][:cntrl:]]'], ['-b', '-i', '-e', 'string', '-e', 'kick'],
                      ['-n', '-w', 'string'], ['-c', '-w', 'thi.'], ['-n', '-v', 'a'], ['-n', '-B', '1', 'kick'], ['-E', '-n', '-i', '(k)ic\\1'], ['-n', 'g\\b.*\\<if'],
                      ['-c', '-i', 'k'], ['-n', '-i', 'K'], ['-c', '-v', '-i', 's'], ['-c', '[é(]']]):
            for threads in ('1', '2', '4', '8'):
                passed += same([*args, name], utf8, None, threads, None, known)
    return passed


# ---- -P ----------------------------------------------------------------------------------------------------------

PERL_TEXT = (
    'foo\n'
    'foobar\n'
    'barfoo\n'
    'foo bar baz\n'
    'Foo BAR\n'
    'abcabc\n'
    'abab\n'
    'aaa\n'
    'a\n'
    'ab\n'
    ' b\n'
    '\t tab\n'
    'x=1; y=22; z=333\n'
    '"quoted" and "another" one\n'
    '<b>bold</b><i>it</i>\n'
    '2024-01-15 error: disk 5% full\n'
    'key: value\n'
    'fooKbarK kK\n'
    'straße STRASSE ẞ ſ s S\n'
    'été ÉTÉ naïve\n'
    'Жж привет\n'
    '中文 日本\n'
    'aaaaaaaaaaaaaaaaaaaab\n'
    '(paren) [brack] {brace} a+b a*b a.b a\\b $x ^y\n'
    'FOO fOo aBb ABB cB aBB abb aba ababc\n'
    'aab\nacc\nbcb\nbba\ncac\nbbc\nac\nbc\nc\nb\naacab\nabcba\n1221 abba\n'
    'a\u00a0b\u3000c\u180ed\u2003e\u2028f g\u0301 \u01c5 Ωμέγα १२ Ⅷ² €\n'
    '\n'
    'end\n'
).encode()
# Lines with bytes that are no characters: GNU grep has PCRE2 look at the pieces between them.
PERL_TORN = b'\xc3a\n\x80a\na\x80\nab\xffcd\n\xed\xa0\x80\n\xf5\n\xc3\xa9a\xc3\n\xe4\xb8\n\n a\xffb \naa\xffaa\n\xff\n\xff\xff\nx\xe9y\nx\xe6\x9c\xacx\n'
# Every one goes through PERL_TEXT with -n and with -o -b, and with one of PERL_FLAGS in turn. Many are errors.
PERL_PATTERNS = [
    'foo', 'foo(?=bar)', 'foo(?!bar)', '(?<=foo)bar', '(?<!foo)bar', '(?<=bar)foo', '\\bfoo\\b', '\\Bfoo', 'foo\\B', '^foo', 'foo$',
    '^foo$', '^$', '^', '$', '\\Afoo', 'foo\\z', 'foo\\Z', '\\A\\z', 'a*', 'a*?', 'a+?', 'a??', 'a?', 'a{2}', 'a{2,}', 'a{2,}?',
    'a{1,2}?', 'a{,3}', 'a{1,2', 'a++b', 'a*+a', 'a?+a', '(?>a+)b', '(?>a|ab)c', '(?>ab|a)b', '(ab|a)(bc|c)?', '(a|ab)(c|bcd)?',
    '(?:a|ab)(?:c|bcabc)', '".*?"', '".*"', '"[^"]*"', '<.+?>', '<(\\w)>.*?</\\1>', '(\\w)\\1', '(\\w+)\\s\\1', '(ab)\\1', '(?i)foo',
    '(?i:foo)bar', 'f(?i)oo', 'f(?i:o)o', '(?-i)foo', '((?i)f)oo', '(?i)k', '(?i)[k]', '(?i)[^k]+', '(?i)s', '(?i)[a-z]+', '(?i)ß',
    '(?i)[ß]', '(?i)é', '(?i)É+t', '(?i)ж', '(?i)[а-я]+', '[а-я]+', '\\w+', '\\W+', '\\d+', '\\D+', '\\s+', '\\S+', '\\h+', '\\H+',
    '\\v', '\\V+', '\\N+', '\\R', '.', '..', '.+', '.*', '\\d{4}-\\d{2}-\\d{2}', '(?<y>\\d{4})-(?<m>\\d\\d)', '(?P<w>\\w+) (?P=w)',
    "(?'n'a)\\k'n'", '(?<n>a)\\k<n>', '(?<n>a)\\k{n}', '(?<n>a)\\g{n}', '(a)\\g1', '(a)\\g{1}', '(a)\\g{-1}', '(a)(b)\\g{-2}',
    '\\g{+1}(a)', 'foo\\Kbar', 'foo\\K', '\\K', 'a\\Ka', '(?=foo)', '(?=foo)f', '(?=.*foo)(?=.*bar)', '^(?=.*foo)(?=.*bar).*$',
    '^(?!.*foo)', '^(?!.*foo).*$', '^(?!foo).*', '(?!)', '(?=)', '(?<=)', '(?<!)', '()', '(|a)', '(a|)', '(?:|a)b', '(a*)*', '(a*)+',
    '(a+)+$', '(?:a?)*?b', '(a|b)*?b', '(?:a|b)*', '(?:ab)+', '(?:ab)+?', '(?:ab)*c', '(a*?)*b', '(?:(a)|b)*', '(?:(a)|b\\1)+', 'x|y|z',
    'foo|bar|baz', 'foo|foobar', 'foobar|foo', '[[:alpha:]]+', '[[:^alpha:]]+', '[[:word:]]+', '[[:digit:][:space:]]+', '[[:<:]]foo',
    'foo[[:>:]]', '[]a]', '[^]a]+', '[a\\]b]', '[\\w-]', '[\\w.-]+', '[a-c-e]', '[\\d.]+', '[^\\W\\d_]+', '[\\x41-\\x43]', '[\\Qa-c\\E]',
    '[\\b]', '[a-\\x63]+', '\\x41', '\\x{41}', '\\x{e9}', '\\x{4e2d}', '\\101', '\\o{101}', '\\0', '\\x', '\\x{}', '\\e', '\\cA', '\\t',
    '\\Qa+b\\E', '\\Qa.b', '\\Q\\E', '\\E', 'a\\+b', 'a\\.b', '\\$x', '\\^y', '[$]x', '\\(paren\\)', '(?x) f o o', '(?x) foo # comment',
    '(?x:f o o)bar', '(?x)a\\ b', '(?x)[a b]', '(?s).+', '(?m)^foo', '(?m)foo$', '(?U)a+', '(?U)a+?', '(?n)(a)', '(?^)foo', '(?i-i)foo',
    '(?im-sx)foo', '(?#comment)foo', 'foo(?#c)*', 'fo(?#c)*', 'fo\\E*', 'a|b(?i)c|D', '(a(?i)b|c)B', '(?i)(?-i)Foo',
    '\\bfoo\\b.*\\bbar\\b', '(?<=\\s)\\w+(?=\\s)', '(?<=[ =])\\d+', '(?<=x=|y=)\\d+', '(?<!\\d)\\d(?!\\d)', '(?<=a(?=b))b',
    '(?<=(?<=a)b)c', '(?<=^|\\s)foo', '(?<=^)foo', '(?<=foo\\b) bar', '(?<!^)foo', '(?<=é)t', '(?<=É)T', '(?=a(?=b))ab', '(?!a(?!b))a',
    '(?=(a+))\\1b', '(?=(a+))a*b\\1', '(?!(a)b)\\1', '(a)(?=\\1)', '^(?:(?=x)|a)+', '(?=a)*b', '(?=a)+a', '(?=a){2}a', '(?=a){0}b',
    '(?!a)*b', '(?:(?=a))*a', '(?:(?=a)a)+', '(?<a>.)(?<b>.)\\k<b>\\k<a>', '(.)(.)\\2\\1', '(.)(.).\\1', '([a-c]+)x?\\1', '\\1(a)',
    '(a)|b\\1', '(', ')', '(a', 'a)', '[', '[a', '[a-', '[z-a]', '[\\d-z]', '[a-\\d]', '[[:foo:]]', '[[.a.]]', '[[=a=]]', '[:alpha:]',
    '[\\B]', '[\\N]', '[\\R]', '*', '+', '?', 'a**', 'a{2}{3}', 'a+*', '^*', '$*', '\\b*', '(?i)*', '|*', '(?', '(?a)', '(?z)', '(?<',
    '(?<n', '(?<n>', '(?<1n>a)', '(?<n>a)(?<n>b)', '(?P', '(?P=n)', "(?'n", '(?#', '\\', 'a\\', '\\8', '\\9', '\\11', '\\81', '\\377',
    '\\400', '\\777', '\\x{100}', '\\x{110000}', '\\x{d800}', '\\x{zz}', '\\x{4 1}', '\\xg', '\\o101', '\\o{8}', '\\c', '\\cé',
    '\\N{U+41}', '\\N{U+e9}', '\\N{name}', '\\u0041', '\\L', '\\l', '\\U', '\\F', '\\i', '\\y', '\\g', '\\g{}', '\\g{0}', '\\g0',
    '\\g{-1}', '\\k', '\\k<', '\\k<x>', '\\k{x', '(a)\\2', '(?<=a+)b', '(?<=a|bb)c', '(?<=a(b|cc))', '(?<=(?:a|bb))',
    '(?<=a{2})b', '(?<=a{1,2})b', '(?<=\\R)', '(?<=\\K)', '(?=\\K)', 'a{65536}', 'a{2,1}', 'a{0}', 'a{0}b', '(a){0}b', '(a{0,2}){3}b',
    '(?:a{1,2}){2}b', '(?:a{1,2}?){2}b', 'a{0,}b', 'a{1}', 'a{1}?', 'a{1}+', '{2}', 'x{', 'x{a}', 'x{1,a}', '(?:foo|bar)+?baz',
    '(?:foo|bar)++', '\\w++\\W', '[a-z]++\\d', '\\d+(?=%)', '\\d++(?!%)', '\\d+(?!%)', '(?:(?:a|b)|c)+', '((a)|(b))+', '(?=((a)|b))\\1',
    'error:?\\s+(\\w+)', '^\\s*$', '^\\s*\\S', '\\s*$', '(?<!\\w)foo(?!\\w)', '(?<!\\w)(?:a|ab)(?!\\w)', '(?<=\\w)(?=\\W)',
    '(?<=\\W)(?=\\w)', '\\w+(?<!o)', '\\w+(?<=o)', '\\b\\w{3}\\b', '\\b(\\w)\\w*\\1\\b', '[^\\x00-\\x7F]', '[^\\x00-\\x7F]+',
    '[\\x80-\\xff]', '[\\x{4e00}-\\x{9fff}]+', '[é-ï]', '[^é]+', '(?i)[é-ï]+', '(?i)[^é]+', '(?i)[\\w]+', '(?i)[\\W]+', '(?i)\\w+',
    '(?i)[[:upper:]]+', '[[:upper:]]+', '(?i)[[:^upper:]]+', '(?i)[^[:upper:]]+', '(?i)\\x{212a}', '(?i)[\\x{212a}]', '(?i)[^\\x{212a}]',
    '(?i)\\x{17f}', '(?i)ẞ', '(?i)(k)\\1', '(?i)(é)\\1', '(?i)(\\w+) \\1', '((?i)a)\\1', '\\bé', 'é\\b', 'é\\w', '\\wé', '\\N{2}',
    '\\N{1,2}Ba', '\\N{2,}b', '\\N{2', '(?=c\\B)|\\Bx', '(?<=a)(?=b)', 'x*+x', '(?=.*bar)f\\w+', '(?!.*bar)f\\w+', '(?=\\w*?o)\\w', '(?>\\w+)\\s',
    '\\B(?!x)', '(?<!\\w)(?!\\w)', '\\ci', '\\cI', '(?i)(?^)foo', '(?iU)(?^)a+', '(?i)(?^)foo|x', '(?n)(\\w)(?<d>\\w)\\1', '(?<ab>a)(?<a>b)\\k<a>',
    '(x)?(?:\\g{+1}c|(ab))+', '(?=a){2}b', '(?!a){3}a', '(?:(?i)f)oo', '(?:(?i)a|b)B', '\\p{L}+', '\\pL\\d', '\\p{Lu}\\p{Ll}+', '(?i)\\p{Lu}', '(?i)[\\p{Lu}]+',
    '(?i)[^\\p{Lu}]+', '[\\p{L}\\p{N}]+', '[^\\p{L}\\s]+', '\\P{L}+', '\\p{^L}+', '\\P{^L}+', '\\p{Han}+', '\\p{Cyrillic}+', '\\p{script=greek}+', '[\\P{L}]+',
    '[\\p{Lu}-z]', '[a-\\p{Lu}]', '[\\p{Lu}-]+', '\\p', '\\p{', '\\p{L', '\\p1', '\\pé', '\\p{L&}{2}', '(?<=\\p{Lu})\\w', '\\p{Xps}+', '\\P{Xsp}+', '\\p{Xwd}+',
    '\\p{ L _u- }', '(?x)\\p{ Lu } x', '\\p{Any}+', '\\P{Any}', '\\p{L}++\\P{L}', '\\pLu', '\\p{' + 'x' * 60 + '}', '\\p{L}*+a', '\\p{Mn}', '\\p{Nd}+', '\\p{No}|\\p{Nl}',
    '\\p{Sc}', '\\p{Lt}', '[[:alpha:]\\p{Han}]+', '\\p{Xan}+', '\\p{Xuc}+', '\\p{Common}+', '\\p{sc:Latin}+\\b', '(\\p{L})\\1', '(?i)(\\p{L})\\1',
    # the first way through the pattern is not the longest
    'a+(?:ab)*', 'a*(?:ab)?', '(?i)a+(?:ab|c)*', '\\w+(?: b)?', 'a?(?:ab)*', '(?:a|b)*(?:bc)?', '(?:ab)*(?:abc)?', 'a+(?:b?ab)*', '[ab]+(?:bcd?)*(?:a|$)*',
    # a kind like \\D takes the characters above 255 along, unless one like \\d or [:alpha:] comes later
    '[\\D[:alpha:]]+', '[^\\D[:alpha:]]+', '[[:alpha:]\\D]+', '[^[:alpha:]\\D]+', '[\\W[:^digit:]]+', '[[:^digit:][:alpha:]]+', '[^\\W\\p{Lu}]+', '[\\S\\p{Lu}]+',
    '[^\\S\\P{L}]+', '[\\D\\w]+', '[^\\D\\w]+', '[\\D[:word:]Ж]+', '(?i)[^\\D[:alpha:]ж]+', '[^\\D\\x{4e2d}]+', '[^[:^alpha:]\\H]+',
    # alternatives with the same groups, and conditions
    '(?|(a)|(b))\\1', '(?|(a)|(b)|(c))\\1', '(?|(a)|b)\\1', '(?|a|(b))\\1', '(?|(a)(b)|(c))\\2', '(?|(a)(b)|(c))\\2(a)\\3', '(?|(a)|(b))(c)\\2',
    '(?|(a)|(b)(c))(a)\\3', '(?|(a)|(b)(c))(a)\\2', '(?|(a)|(b))+\\1', '(?|(a)|(b))*c\\1', '(?|(?<n>a)|(?<n>b))\\k<n>', '(?|(?<n>a)|(?<m>b))\\k<n>',
    '(?|(?<n>a)|(b))\\k<n>', '(?<n>a)(?|(?<n>b)|c)', '(?|(?|(a)|(b))|(c))\\1', '(?|(?|(a)|(b))(c)|(c))\\2', '(?|(a)|(?:(b)|(c)))\\1',
    '(?|(a)|(?:(b)|(c)))\\2', '(?|a|b)c', '(?|)a', '(?||a)', '(?|(a)|(b)\\g{-1})', '(?|(a)|(b))\\g{-1}', '(?|(a)|(b))\\g{+1}(c)', '(?|((?i)a)|(b))\\1',
    '(?i)(?|(a)|(b))\\1', '(?|a', '(?|(a)|(b){2})\\1', '(?<!(?|a|b))c', '(?<=(?|(a)|(b)))\\1', '(?=(?|(a)|(b)))\\1c', '(a)?(?(1)b|c)', '(a)?(?(1)b)',
    '(a)?(?(1)b|)c', '(a)?(?(1)|b)c', '(a)?(?(1)b|c|a)', '(a)?(?(1)b|(?:c|a))', '(a)?(?(2)b|c)', '(a)?(?(0)b|c)', '(a)?(?(-1)b|c)', '(a)?(?(-2)b|c)',
    '(a)?(?(+1)b|c)', '(a)?(?(+1)b|(c))', '(?:(?(+1)b|(c)))+', '(a)?(?(+0)b|c)', '(a)?(?(1b|c)', '(a)?(?(1 )b|c)', '(a)?(?(1)b|c', '(a)?(?(1', '(a)?(?(',
    '(a)?(?()b)', '(?<n>a)?(?(<n>)b|c)', "(?<n>a)?(?('n')b|c)", '(?<n>a)?(?(n)b|c)', '(?<n>a)?(?(m)b|c)', '(?<n>a)?(?(<n)b|c)', '(?<n>a)?(?(<n>b|c)',
    '(?<n>a)?(?(<n> )b|c)', '(?<n>a)?(?(n>)b|c)', '(?(<n>)b|(?<n>c))+', '(?(99999999)a)', '(?(70000)a)', '(?(-)a)', '(?(+)a)', '(?(a)b|(?<a>c))',
    '(?(?=a)ab|c)', '(?(?=a)ab|b)', '(?(?!a)b|ac)', '(?(?=(a))\\1b|c)', '(?(?!(a))b|a\\1)', '(?(?!(a))b|\\1c)', '(?(?!(a))(?:b|c\\1)|.\\1)', '(?(?<=a)b|c)',
    '(?(?<!a)b|c)', '(?(?<=(a))b\\1|c)', '(?(?<!(a))b|c\\1)', '(?(?=\\w)a|b)', '(?(?!\\w)|b)', '(?(?<!\\w)a|b)', '(?(?<!\\w)a|b)+', '(?(?=.*c)a|b)',
    '(?(?=.*c)a|b)+', '(?(?=.*c)a)', '(?(?=.*c)a)*b', '(?(?=a)*b|c)', '(?(?=a){2}ab|c)', '(?(?:a)b|c)', '(?(?>a)b|c)', '(?(?i)b|c)', '(?(?a)b|c)', '(?(?=a)',
    '(?(?=a', '(?(?=', '(?(?', '(?(?<a)b)', '(?(?=a)a|b|c)', '(?(?=a)(?(?=ab)ab|a)|c)', '(?(?=a)(?(?=ab)ab|a)|(?(?=b)bc|ca))', '(?(?=(?(?=a)ab|b))..|c)',
    '(a)?(b)?(?(1)(?(2)c|a)|(?(2)b|c))', '^(a)?(b)?(?(1)(?(2)c|a)|(?(2)b|c))$', '^(?:(a)|b)*(?(1)c|a)$', '^(?:(a)|b)*?(?(1)c|a)$', '(a(?(1)b|c))+',
    '((?(1)b|a))+', '((?(1)b|a)c?)+', '(?:(a)|(?(1)b|c))+', '(?:(a)|(b))+(?(1)c)(?(2)c)', '(?:(a)|(b))+(?(1)(?(2)c|b)|a)', '(a)*(?(1)a)', '(a)+(?(1)a)',
    '(a)??(?(1)b|a)', '(?>(a)?)(?(1)b|c)', '(?>(a)?)(?(1)a|b)', '(?=(a)?)(?(1)a|b)', '(?=(a)?)(?(1)ab|ba)', '(?!(a))(?(1)a|b)', '(?:(a)b|a(b))(?(1)c|a)',
    '(?(1)a|b)(c)', '(?:(?(1)a|b)(c))+', '(?<=(?(1)a|b)(c)', '(?<=(?(?=a)a|b))c', '(?<=(?(?=a)a|bc))c', '(a)?.(?<=(?(1)b|c))', '(a)?.(?<=(?(1)b))',
    '(a)?.(?<=(?(1)b))c', '(a)?.(?<=(?(1)bc))', '(?(1)b)', '(?(?=a)b)', '(?(?=a)b)c', '(?(?=a))', '(?(?=a)|)', '(?x)(?( ?=a)a|b)', '(?x)(?(?=a) a | b )',
    '(?i)(?(?=A)A|b)', '(a)?(?(1)\\Kb|\\Kc)', '(?(?=a)\\Ka|b)', '(?(?=\\Ka)a|b)', '(a)?(?(1)b|c){2}', '(a)?(?(1)b|c)*', '(a)?(?(1)b|c)+?c', '(a)?(?(1)b|c)++',
    '(a)?(?:(?(1)b|c)|a)*', '(?:(a)|b)(?(1)b|c)*$', '(?:(a)|(b)|c)*(?(1)b|(?(2)c|a))$', '^(?(?=.*c$)a|b)', '(?|(a)|(b))(?(1)c)', '(?|(a)|b)(?(1)c|b)',
    '(?|(a)|b)(?(1)c|b)+', '(?x)(?|(a) | b ) \\1', '(?|(?i)(a)|(b))\\1', '(a)(?|(b)|(c))(?(2)a|b)', '(?(?=.*b)\\w+|c)', '(?(?<=\\bfoo)bar|\\bfoo)',
    '^(?(?=.*foo).*bar|.*x)$', '(")?\\w+(?(1)")', '(<)?\\w+(?(1)>|\\b)', '(?|\\"([^\\"]*)\\"|\'([^\']*)\'|(\\w+))', '(?|(\\w)(\\w)|(\\d)(\\d))\\2\\1',
    '(?(?!^)x|f)', '(?|(a)|(b))(?(-1)c)', '(?|(a)|b(?|(c)|(d)(e)))\\2?f',
]
# The names of all general categories, of what stands for several, and of the scripts, as \\p has them.
PERL_CATEGORIES = 'Lu Ll Lt Lm Lo Mn Mc Me Nd Nl No Pc Pd Ps Pe Pi Pf Po Sm Sc Sk So Zs Zl Zp Cc Cf Cs Co Cn L M N P S Z C LC L& Any Xan Xps Xsp Xwd Xuc'.split()
PERL_SCRIPTS = '''
    Adlm Aghb Ahom Arab Armi Armn Avst Bali Bamu Bass Batk Beng Bhks Bopo Brah Brai Bugi Buhd Cakm Cans Cari Cham Cher Chrs Copt Cpmn Cprt Cyrl Deva Diak
    Dogr Dsrt Dupl Egyp Elba Elym Ethi Geor Glag Gong Gonm Goth Gran Grek Gujr Guru Hang Hani Hano Hatr Hebr Hira Hluw Hmng Hmnp Hung Ital Java Kali Kana
    Khar Khmr Khoj Kits Knda Kthi Lana Laoo Latn Lepc Limb Lina Linb Lisu Lyci Lydi Mahj Maka Mand Mani Marc Medf Mend Merc Mero Mlym Modi Mong Mroo Mtei
    Mult Mymr Nand Narb Nbat Newa Nkoo Nshu Ogam Olck Orkh Orya Osge Osma Ougr Palm Pauc Perm Phag Phli Phlp Phnx Plrd Prti Rjng Rohg Runr Samr Sarb Saur
    Sgnw Shaw Shrd Sidd Sind Sinh Sogd Sogo Sora Soyo Sund Sylo Syrc Tagb Takr Tale Talu Taml Tang Tavt Telu Tfng Tglg Thaa Thai Tibt Tirh Tnsa Toto Ugar
    Vaii Vith Wara Wcho Xpeo Xsux Yezi Yiii Zanb Zinh Zyyy Zzzz Qaai Qaac Latin Old_Italic SignWriting nko Phags-Pa'''.split()
PERL_BINARY = '''
    AHex Alpha Bidi_C Bidi_M Cased CI CWCF CWCM CWL CWT CWU Dash Dep DI Dia EBase EComp EMod Emoji EPres Ext ExtPict Gr_Base Gr_Ext Gr_Link
    Hex IDC Ideo IDS IDSB IDST Join_C LOE Lower Math NChar Pat_Syn Pat_WS PCM QMark Radical RI SD STerm Term UIdeo Upper VS WSpace XIDC XIDS
    Alphabetic Bidi_Mirrored Changes_When_Casemapped Grapheme_Extend Extended_Pictographic
    Pattern_Syntax Regional_Indicator Sentence_Terminal Variation_Selector White_Space space
    bc:L bc:R bc:EN bc:ES bc:ET bc:AN bc:CS bc:B bc:S bc:WS bc:ON bc:BN bc:NSM bc:AL bc:LRO bc:RLO bc:LRE bc:RLE bc:PDF bc:LRI bc:RLI bc:FSI bc:PDI
    Bidi_Class=AL Bidi_Class:L bc=R'''.split()
PERL_FLAGS = [['--color=always'], ['-c', '-i'], ['-o', '-i'], ['-o', '-w'], ['-o', '-x'], ['-n', '-v'], ['-z', '-o'], ['-o', '-w', '-i'], ['-z', '-c'],
              ['-x', '-n'], ['-l'], ['-q'], ['-m2', '-A1', '-n']]
PERL_TORN_PATTERNS = [
    '^', '$', '^$', '^a*$', '\\A', '\\z', '\\Z', '\\Aa*', 'a*\\z', 'a*', 'a+', 'a', '.', '^.', '.$', '^.$', '.*', '^.*$', '(?<=a)b?',
    '(?<!a)b', '(?<=^)a', '(?=a)', '(?!a)', '\\b', '\\B', '\\ba', 'a\\b', '\\W', '\\w', '[^a]', '\\N', '\\R', '(?s).', '(a)\\1', 'a\\K',
    '\\Ka', 'foo(?=bar)', 'foo.*?bar', '(?<=\\0)b', '\\x00', '\\r$', '\\r?$', '\\s*$', '(?m)$', '(?m)^', 'é', '\\xe9', '\\x{e9}',
    '\\X', '\\X+$', '(?>a+)b', '(?=\\z)', 'a(?!\\z)', '(foo|bar)+$', '(?:ab )+', '(\\w+) \\1',
]
PERL_TORN_FLAGS = [['-n'], ['-o', '-b'], ['-c', '-v'], ['-w', '-o'], ['-x', '-n'], ['-z', '-n'], ['-z', '-o'], ['-z', '-x', '-c'], ['-a', '-o'], ['-a', '-n'],
                   ['-a', '-c', '-v'], ['-a', '--color=always'], ['-a', '-w'], ['-a', '-x'], ['-a', '-i', '-o'], ['--binary-files=without-match', '-c']]
# Patterns that fgrep refuses, with what it says after "-P does not support ". GNU grep has an answer for them.
PERL_REFUSED = {
    '(?1)(a)': 'recursion and calls of groups, like (?R), (?1) and \\g<1>',
    '(*FAIL)': 'verbs, like (*FAIL)',
    '(*atomic:a)': 'verbs, like (*FAIL)',
    '\\G': '\\G',
    '\\C': '\\C',
    '(?C)': 'callouts, (?C)',
    '(?J)a': '(?J)',
    '(?xx)a': '(?xx)',
    '(a\\1)': 'a back-reference within its own group',
    '(?<=(a)\\1)b': 'a back-reference in a lookbehind assertion',
    '(?R)': 'recursion and calls of groups, like (?R), (?1) and \\g<1>',
    '(?P>n)(?<n>a)': 'recursion and calls of groups, like (?R), (?1) and \\g<1>',
    '(?&n)(?<n>a)': 'recursion and calls of groups, like (?R), (?1) and \\g<1>',
    '\\g<1>(a)': 'recursion and calls of groups, like (?R), (?1) and \\g<1>',
    '(?(R)a|b)': 'the conditions (?(DEFINE)...), (?(VERSION>=10)...), (?(R)...) and their like',
    '(?(R1)a|b)': 'the conditions (?(DEFINE)...), (?(VERSION>=10)...), (?(R)...) and their like',
    '(?(R&n)a|b)': 'the conditions (?(DEFINE)...), (?(VERSION>=10)...), (?(R)...) and their like',
    '(?(DEFINE)a)': 'the conditions (?(DEFINE)...), (?(VERSION>=10)...), (?(R)...) and their like',
    '(?(VERSION>=10.4)a|b)': 'the conditions (?(DEFINE)...), (?(VERSION>=10)...), (?(R)...) and their like',
    '(?(*pla:a)a|b)': 'verbs, like (*FAIL)',
    '(?(?C1)(?=a)a|b)': 'callouts, (?C)',
    '(a(?(1)\\1|c))+': 'a back-reference within its own group',
    '(*UCP)\\w': 'verbs, like (*FAIL)',
}
# Properties and spellings absent from PCRE2 10.42.
PERL_UNKNOWN = ['\\p{Hyphen}', '\\p{bc:Left_To_Right}', '\\p{Other_Alphabetic}', '\\P{Letter}', '\\p{}', '\\p{^}', '\\p{sc:L}', '\\p{ ^Lu}', '\\p{L:Greek}', '\\p{sc:}', '\\p{:Greek}', '\\p{Hrkt}']
# Each tries the same again and again if nothing is remembered: in seconds for GNU grep's limit, or in years.
PERL_LONG = [(r'(a+)+$', 'a!'), (r'(a|a)*b', 'a'), (r'(?:a*)*b', 'a'), (r'(?>a+)+b', 'a'), (r'(?=(a+)+b)a', 'a'), (r'(?!(a+)+b)c', 'a'), (r'(?<=a)(a+)+b', 'a'),
             (r'a*+a', 'a'), (r'a*+[ab]', 'a'), (r'(?:a+?)+?b', 'a'), (r'(?:(?=a+b)|a)*b', 'a'), (r'(?:(?!a+b)a)*b', 'a'), (r'(?=(a*))(?=(a*))\1\2b', 'a'),
             (r'(?=(a+)+b)a|(?=a*c)a', 'a'), (r'(?:(?=(?:(?!b)a)*c)a|a)*d', 'a'), (r'(?=.*foo)[^a]z', 'x foo'), (r'(?!.*foo)[^a]q', 'x bar '),
             (r'(?=.*?foo)[^a]z', 'x foo'), (r'(?<=\w)(?=\s)(?!.*foo)x', 'the quick brown fox '), (r'(?=\w)(?=(?:\w|\s)*foo)x', 'the quick brown fox '),
             (r'(?>.*)z', 'x '), (r'(?:(a)|(b)|(?(1)a|b))*z', 'ab'), (r'(?(?=(a+)+b)a|a)*z', 'a'), (r'(?|(a)+|(a)+)*\1z', 'a'),
             (r'(?:(?=(a))?(?(1)a|a))*z', 'a'), ('(?(?=' * 12 + 'x' + ')a|b)' * 12, 'ab'), ('(?(?!' * 12 + 'x' + ')a|b)' * 12, 'ba'), (r'x*yz', 'x'), (r'.*?.*?.*?q', 'x y')]


def check_perl(candidate, ref_grep, root, env):
    """Patterns for -P: the results of PCRE2, or a message that says what is missing."""
    version = subprocess.run([str(ref_grep), '-V'], capture_output=True).stdout
    probe = subprocess.run([str(ref_grep), '-P', '-o', '^.$'], input='é'.encode(), env={**env, 'LC_ALL': 'C.UTF-8'}, capture_output=True).stdout
    if b'PCRE2 10.42' not in version or probe != 'é\n'.encode():
        print(f'NOTE: {ref_grep} does not have PCRE2 10.42, whose rules -P follows; skipped the cases about -P.')
        return 0
    work = root / 'perl'
    work.mkdir()
    (work / 'text').write_bytes(PERL_TEXT)
    (work / 'torn').write_bytes(PERL_TORN)
    (work / 'none').write_bytes(b'')

    def run(tool, argv, locale, limit=120):
        r = subprocess.run([str(tool), *argv], cwd=work, env={**env, 'LC_ALL': locale}, stdin=subprocess.DEVNULL, capture_output=True, timeout=limit)
        return r.returncode, r.stdout, messages(r.stderr)

    def same(argv, locale):
        want, got = run(ref_grep, argv, locale), run(candidate, argv, locale)
        if got != want:
            raise AssertionError(f'-P {argv} in {locale}: exit {got[0]} for {want[0]}, {got[1][:200]!r} for {want[1][:200]!r}, {got[2]!r} for {want[2]!r}')
        return 1

    few = 7 if is_emulated(candidate) else 1
    passed = 0
    for i, pattern in enumerate(PERL_PATTERNS):
        for k, locale in enumerate(('C.UTF-8', 'C')):
            for flags in (['-n'], ['-o', '-b'], PERL_FLAGS[(i + 7 * k) % len(PERL_FLAGS)]):
                if (i + k) % few == 0:
                    passed += same(['-P', *flags, '-e', pattern, 'text'], locale)
    for i, pattern in enumerate(PERL_TORN_PATTERNS):
        for k, flags in enumerate(PERL_TORN_FLAGS):
            if (i + k) % few == 0:
                passed += same(['-P', *flags, '-e', pattern, 'torn'], 'C.UTF-8')
    for argv in (['-P', '-e', 'a', '-e', 'b'], ['-P', '-e', 'a', '-e', 'a'], ['-P', 'a\nb'], ['-P', '-E', 'a'], ['-F', '-P', 'a'], ['-G', '-P', '-P', 'a'], ['-P', '-f', 'none'],
                 ['-P', '-v', '-c', '-f', 'none'], ['-P', ''], ['-P', '-w', ''], ['-P', '-x', ''], ['--perl-regexp', 'fo(?=o)'], ['-P', '-x', '-w', 'a|ab'], ['-P', '-w', 'b|ab(?!c)']):
        passed += same([*argv, 'text'], 'C.UTF-8')
    # Graphemes use the host PCRE2 break rules, including consecutive pictographs and
    # indicator pairs. Compare byte offsets as well as bytes, and keep CRLF intact with -z.
    clusters = ('e\u0301e\u0301a\u0301\u0302\n\u0600x\u0903\n(\u2140\u223f)\n\u1100\u1161\u11a8 각\n'
                '👩🏾\u200d💻⚽🏀 🌈\ufe0f\n🇵🇱🇦🇺🇳\n🇧🇷🇵🇹🇱🇹🇲🇽\n\u0301\u0302\n\r\nA\rB\n')
    (work / 'clusters').write_bytes(clusters.encode())
    for locale in ('C', 'C.UTF-8'):
        for pattern in (r'\X', r'^\X$', r'\X{2}', r'\X+?', r'\X\K\X', r'(\X)\1', r'(?<=\X)a',
                        r'\X(?=a)', r'\X\x{301}', r'\X+$', r'.\K\X', r'\X*+a'):
            for flags in (['-o', '-b'], ['-n', '--color=always'], ['-z', '-o']):
                passed += same(['-P', *flags, '-e', pattern, 'clusters'], locale)
    for pattern in (r'\p{Alphabetic}', r'\p{Bidi_Mirrored}', r'\p{Emoji}', r'[\p{Emoji}]', r'\p{bc:L}', r'[\p{RI}\p{Emoji_Modifier}]',
                    r'\p{Extended_Pictographic}\X?', r'\p{^ASCII_Hex_Digit}', r'\P{Bidi Class = R}', r'[\p{Alpha}&&\p{Space}]'):
        passed += same(['-P', '-o', '-b', '-e', pattern, 'clusters'], 'C.UTF-8')
    for pattern, said in PERL_REFUSED.items():
        got = run(candidate, ['-P', '-e', pattern, 'text'], 'C.UTF-8')
        if got != (2, b'', messages(f'fgrep: -P does not support {said}\n'.encode())):
            raise AssertionError(f'-P {pattern}: {got}, not a message that {said} is missing')
        passed += 1
    for pattern in PERL_UNKNOWN:
        got = run(candidate, ['-P', '-e', pattern, 'text'], 'C.UTF-8')
        if got != (2, b'', messages(b'fgrep: unknown property after \\P or \\p, or one that -P does not support\n')):
            raise AssertionError(f'-P {pattern}: {got}')
        passed += 1
    # characters next to others of another category, and every 16th one, each on a line
    kinds = [unicodedata.category(chr(c)) for c in range(0x110000)]
    some = [c for c in range(1, 0x110000) if c != 10 and not 0xd800 <= c < 0xe000 and (kinds[c] != kinds[c - 1] or kinds[c] != kinds[min(c + 1, 0x10ffff)] or c % 16 == 0 and c < 0x20000)]
    (work / 'signs').write_text(''.join(chr(c) + '\n' for c in some), encoding='utf-8')
    (work / 'bytes').write_bytes(b''.join(b'%c\n' % c for c in range(256) if c != 10))
    for i, name in enumerate(PERL_CATEGORIES + PERL_SCRIPTS + PERL_BINARY):
        if i % few == 0:
            passed += same(['-P', '-a', '-n', '-e', f'\\p{{{name}}}', 'signs'], 'C.UTF-8')
            passed += same(['-P', '-a', '-n', '-e', f'[^\\p{{sc:{name}}}]' if name in PERL_SCRIPTS else f'\\P{{{name}}}', 'signs'], 'C.UTF-8')
            passed += same(['-P', '-a', '-n', '-e', f'\\p{{{name}}}', 'bytes'], 'C')
    for pattern, unit in PERL_LONG:
        (work / 'long').write_text((unit * (20000 // len(unit) + 1))[:20000] + '\nfoo\n')
        for flags in (['-c'], ['-o']):
            try:
                got = run(candidate, ['-P', *flags, '-e', pattern, 'long'], 'C.UTF-8', 600 if few > 1 else 20)
            except subprocess.TimeoutExpired:
                raise AssertionError(f'-P {pattern} takes more than 20 s for a line of 20,000 bytes') from None
            want = run(ref_grep, ['-P', *flags, '-e', pattern, 'long'], 'C.UTF-8')
            if got != want and not any('backtracking limit' in str(line) for line in want[2]):
                raise AssertionError(f'-P {flags} {pattern} in a long line: {str(got)[:200]} for {str(want)[:200]}')
            passed += 1
    return passed


def check_threads(candidate, ref_grep, root, env):
    """Every thread count prints the same bytes, in the same order, and exits alike."""
    build_tree(root)
    settle(root)
    files = [f'tree/many/f{i}.txt' for i in range(300)]
    (root / 'long-unmatched').write_bytes(b'a' * 158291 + b'\n')
    # The saved tail covers different numbers of pages with these two starts of a long line.
    for offset in (1024, 3584):
        prefix = b'a\n' * (21 * 2048) + b'b' * (offset - 1) + b'\n'
        (root / f'prefix-{offset}').write_bytes(prefix + b'a' * (96 * 1024) + b'\n')
    (root / 'binary-on-next-page').write_bytes(b'x\n' + b'a\n' * 50000 + b'\0x\n')
    (root / 'patterns').write_bytes(b''.join(b'word%d\n' % i for i in range(400)) + b'needles\n')
    (root / 'many_patterns').write_bytes(b''.join(b'%dneed\nword%d\n' % (i, i) for i in range(3000)) + b'needle\nzz\n')
    # label, arguments
    cases = [
        # GNU grep 3.11 keeps the larger read buffer after an unterminated block. Check both
        # operand orders explicitly, since the filesystem may visit either directory first.
        *((f'partial first page {offset}, {flags}', [*flags, 'x', f'prefix-{offset}', 'binary-on-next-page'])
          for offset in (1024, 3584) for flags in (['-n'], ['-I', '-m', '1'], ['-B', '1'])),
        ('long line before NUL', ['-H', 'needle in text', 'tree/big/oneline.txt', 'tree/binary/late']),
        ('NUL before long line', ['-H', 'needle in text', 'tree/binary/late', 'tree/big/oneline.txt']),
        ('no match in one read before NUL', ['-H', 'needle in text', 'long-unmatched', 'tree/binary/late']),
        ('ordered across worker batches', ['-H', 'needle in text', *files, 'long-unmatched', *files[:64], 'tree/binary/late']),
        ('skip binary after long line', ['-I', '-l', 'needle', 'tree/big/oneline.txt', 'tree/binary/late']),
        ('limited lines after long line', ['-m', '1', 'needle in text', 'tree/big/oneline.txt', 'tree/binary/late']),
        ('lines', ['-r', 'needle', 'tree']),
        ('lines of the working directory', ['-r', 'needle']),
        ('fixed string', ['-r', '-F', 'return nil', 'tree']),
        ('no match', ['-r', 'no such text', 'tree']),
        ('-l', ['-r', '-l', 'needle', 'tree']),
        ('-L', ['-r', '-L', 'needle', 'tree']),
        ('-l -Z', ['-r', '-l', '-Z', 'needle', 'tree']),
        ('more lines than can be held back', ['-r', '-n', 'needle', *(f'tree/burst{i}' for i in range(6)), 'tree/many']),
        ('-c', ['-r', '-c', 'needle', 'tree']),
        ('-c -v', ['-r', '-c', '-v', 'needle', 'tree']),
        ('-n -b -H', ['-r', '-n', '-b', '-H', 'needle', 'tree']),
        ('-h -o', ['-r', '-h', '-o', 'need[a-z]*', 'tree']),
        ('-i', ['-r', '-i', 'needle', 'tree']),
        ('-w', ['-r', '-w', 'needle', 'tree']),
        ('-x', ['-r', '-x', 'needle', 'tree']),
        ('-v', ['-r', '-v', '-e', 'e', 'tree/many', 'tree/d1']),
        ('-m 1', ['-r', '-m', '1', 'needle', 'tree']),
        ('-m 3 -A 1', ['-r', '-m', '3', '-A', '1', 'needle', 'tree']),
        ('context', ['-r', '-C', '2', 'gamma needle', 'tree']),
        ('context, own separator', ['-r', '-B', '1', '--group-separator=%%', 'gamma needle', 'tree']),
        ('context, no separator', ['-r', '-A', '1', '--no-group-separator', 'gamma needle', 'tree']),
        ('context, one small group', ['-r', '-A', '1', 'needle at 5', 'tree']),
        ('-T -Z', ['-r', '-T', '-Z', '-n', 'needle', 'tree']),
        ('-a', ['-r', '-a', 'needle', 'tree']),
        ('-I', ['-r', '-I', 'needle', 'tree']),
        ('-z', ['-r', '-z', '-c', 'needle', 'tree']),
        ('--line-buffered', ['-r', '--line-buffered', '-m', '2', 'needle', 'tree']),
        ('--include', ['-r', '--include=*.c', 'needle', 'tree']),
        ('--exclude', ['-r', '--exclude=f*', '-l', 'needle', 'tree']),
        ('--exclude-dir', ['-r', '--exclude-dir=many', '--exclude-dir=big', 'needle', 'tree']),
        ('extended expression', ['-r', '-E', '(alpha|beta) +need.*s', 'tree']),
        ('back reference', ['-r', '-E', '(alpha|beta) \\1', 'tree']),
        ('pattern file', ['-r', '-f', 'patterns', 'tree']),
        ('warning about the pattern', ['-r', '-E', '*needle', 'tree/many']),
        ('color', ['-r', '--color=always', '-n', '-i', 'needle', 'tree']),
        ('color and context', ['-r', '--color=always', '-C', '2', 'gamma needle', 'tree']),
        ('color, names', ['-r', '--color=always', '-l', 'needle', 'tree']),
        ('--include with a class', ['-r', '--include=[[:lower:]][[:digit:]]*.[ch]', 'needle', 'tree']),
        ('-I and context', ['-r', '-I', '-A', '1', 'needle', 'tree']),
        ('-I -c', ['-r', '-I', '-c', 'needle', 'tree']),
        ('context into binary input', ['-r', '-A', '9', 'needle', 'tree/binary', 'tree/many']),
        ('context after late NUL', ['-r', '-A', '9', 'needle', 'late', 'tree/binary', 'tree/many']),
        ('long pattern list', ['-r', '-c', '-F', '-f', 'many_patterns', 'tree']),
        ('long pattern list, words', ['-r', '-o', '-w', '-F', '-f', 'many_patterns', 'tree/many', 'tree/d1']),
        # NUL bytes behind the first 96 KiB: the lines before them are printed, if the file comes before a long line
        *((f'late NUL bytes {" ".join(flags)}', ['-r', *flags, 'needle', 'late', 'tree']) for flags in
          ([], ['-c'], ['-l'], ['-n', '-b', '-H'], ['-h', '-o'], ['-c', '-v'], ['-m', '3', '-A', '1'], ['-A', '9'], ['-a'], ['-I'], ['-I', '-c'],
           ['-z', '-c'], ['-i'], ['-w'], ['--color=always', '-n'], ['-q'])),
        ('late NUL bytes among files', ['needle', *files[:90], 'late/text', *files[90:200], 'late/text', 'tree/binary/early']),
        ('-R --include', ['-R', '-D', 'skip', '--include=*.c', '-c', 'needle', 'tree']),
        ('-R', ['-R', '-D', 'skip', 'needle', 'tree']),
        ('-R -s', ['-R', '-D', 'skip', '-s', '-l', 'needle', 'tree']),
        ('-R below a loop', ['-R', '-D', 'skip', '-c', 'needle', 'tree/d1', 'tree/d3', 'tree/d4']),
        ('-R and a device', ['-R', '-c', 'needle', 'tree/devices', 'tree/many']),
        ('-q', ['-r', '-q', 'needle', 'tree']),
        ('-q, last file', ['-r', '-q', 'fox jumps', 'tree']),
        ('-q, no match', ['-r', '-q', 'no such text', 'tree']),
        ('-q after an error', ['-r', '-q', 'needle', 'missing', 'tree']),
        ('-q -s after an error', ['-r', '-q', '-s', 'needle', 'missing', 'tree']),
        ('-q before an error', ['-r', '-q', 'needle', 'tree', 'missing']),
        ('-q, no match and an error', ['-r', '-q', 'no such text', 'tree', 'missing']),
        ('-R -q', ['-R', '-D', 'skip', '-q', 'no such text', 'tree']),
        ('files', ['needle', *files]),
        ('files -c', ['-c', 'needle', *files]),
        ('files, some missing', ['needle', *files[:100], 'missing1', *files[100:], 'missing2']),
        ('files, missing and -s', ['-s', '-l', 'needle', *files[:100], 'missing1', *files[100:]]),
        ('files and directories', ['-r', '-l', 'needle', *files[:90], 'tree/big', *files[90:200], 'tree/d2', 'tree/d2']),
        ('directories without -r', ['needle', 'tree/many', *files[:90], 'tree/d1']),
        ('directories skipped', ['-d', 'skip', 'needle', 'tree/many', *files[:90], 'tree/d1']),
        ('large files', ['-c', 'needle', 'tree/big/all.txt', 'tree/big/none.txt', 'tree/big/some.txt', 'tree/big/oneline.txt']),
        ('large files, lines', ['needle', 'tree/big/some.txt', 'tree/big/all.txt', 'tree/big/some.txt', 'tree/big/all.txt']),
        ('standard input among files', ['needle', *files[:120], '-', *files[120:], '-']),
        ('standard input with a label', ['-r', '--label=typed', '-c', 'needle', *files[:120], '-', 'tree/d1']),
        # each thread makes its own plan for the vector search, from the files that it happens to see first
        ('one common byte', ['-r', '-c', '-F', 'n', 'tree']),
        ('lines without a common byte', ['-r', '-c', '-v', '-F', 'n', 'tree']),
        ('lines with a common byte', ['-r', '-n', '-F', 'e', 'tree']),
        ('ranges of bytes', ['-r', '-n', '-E', '[a-z]+ [0-9]+ [a-z]', 'tree']),
        ('ranges of bytes, matches', ['-r', '-o', '-b', '-E', '[a-z]+ [0-9]+', 'tree']),
        ('ranges of bytes, inverted', ['-r', '-c', '-v', '-E', '[g-m][a-f]+', 'tree']),
        ('several strings', ['-r', '-n', '-E', 'needle|return|gamma', 'tree']),
        ('several strings, -i', ['-r', '-c', '-i', '-e', 'NEEDLE', '-e', 'Return', '-e', 'gamma', 'tree']),
        ('several strings, -x -w -o', ['-r', '-x', '-w', '-o', '-F', '-e', 'needle', '-e', 'fox jumps', '-e', '', 'tree']),
        ('word with context', ['-r', '-w', '-n', '-C', '1', 'needle', 'tree']),
        ('a little output before much', ['-r', '-n', '-o', 'e', 'tree/many', 'tree/mixed', 'tree/last']),
        ('large files, common matches', ['-n', '-o', '-F', 'e', 'tree/big/some.txt', 'tree/big/all.txt', 'tree/big/some.txt']),
        ('large files, ranges', ['-n', '-E', '[a-z]+ [0-9]+', 'tree/big/some.txt', 'tree/big/all.txt', 'tree/big/some.txt']),
    ]
    typed = b'typed needle\nnothing\n' * 3000
    passed = 0

    def expect(label, threads, got, want):
        for what, g, w in zip(('exit code', 'stdout', 'stderr'), got, want):
            if g != w:
                at = 0 if isinstance(g, int) else next((i for i, (x, y) in enumerate(zip(g, w)) if x != y), min(len(g), len(w)))
                show = (g, w) if isinstance(g, int) else (len(g), len(w), at, g[max(at - 80, 0):at + 80], w[max(at - 80, 0):at + 80])
                path = root / 'tree/binary/late'
                try:
                    with path.open('rb') as source:
                        hole = os.lseek(source.fileno(), 0, os.SEEK_HOLE)
                except (AttributeError, OSError) as error:
                    hole = str(error)
                raise AssertionError(f'threads {threads or "automatic"}, {label}: {what} differs: {show!r}; '
                                     f'tree/binary/late size={path.stat().st_size}, SEEK_HOLE={hole}')

    for label, args in cases:
        ref = run_threads(ref_grep, args, None, root, env, typed)
        first = run_threads(candidate, args, '1', root, env, typed)
        expect(f'{label}, against {ref_grep}', '1', first[:2], ref[:2])
        # the names of the programs differ, the messages do not
        tail = lambda err: [line.split(b': ', 1)[1] for line in err.splitlines()]
        expect(f'{label}, messages', '1', (0, b'\n'.join(tail(first[2]))), (0, b'\n'.join(tail(ref[2]))))
        both = run_threads(candidate, args, '1', root, env, typed, merged=True)
        for threads in THREADS[1:]:
            expect(label, threads, run_threads(candidate, args, threads, root, env, typed), first)
            expect(f'{label}, both streams', threads, run_threads(candidate, args, threads, root, env, typed, merged=True), both)
            passed += 2

    # Keep the same inode across runs. The -c listing includes the output
    # file itself, so deleting and recreating it can change traversal order.
    target = root / 'tree/many/output.txt'
    for args in (['-r', 'needle', 'tree'], ['-r', '-s', '-n', 'needle', 'tree'], ['-r', '-c', 'needle', 'tree']):
        want = None
        for threads in THREADS:
            with open(target, 'wb') as out:
                done = run_threads(candidate, args, threads, root, env, stdout=out)
            got = (done[0], target.read_bytes(), done[2])
            want = want or got
            expect(f'output inside the tree {args}', threads, got, want)
            passed += 1
    target.unlink()

    # nobody reads the output, or it cannot be written
    for args in (['-r', 'needle', 'tree'], ['-r', '-l', 'needle', 'tree']):
        for threads in THREADS:
            back, front = os.pipe()
            os.close(back)
            done = run_threads(candidate, args, threads, root, env, stdout=front)
            os.close(front)
            expect(f'closed pipe {args}', threads, done, (-13, b'', b''))
            if os.path.exists('/dev/full'):
                with open('/dev/full', 'wb') as full:
                    code, _, err = run_threads(candidate, args, threads, root, env, stdout=full)
                if code != 2 or err.count(b'write error') != 1:
                    raise AssertionError(f'threads {threads}, full device {args}: exit {code}, {err!r}')
            passed += 1

    # closed standard streams: their numbers must not go to an input file or a directory
    for args, redirect in ((['-r', '-c', 'needle', 'tree', '-'], '<&-'), (['needle', *files[:150], '-', *files[150:]], '<&-'),
                           # little output: GNU grep does not notice when more than a stdio buffer of it is lost
                           (['-r', '-l', 'fox jumps', 'tree'], '>&-'), (['-r', '-q', 'needle', 'tree'], '>&-')):
        want = run_redirected(ref_grep, args, root, env, redirect)
        for threads in THREADS:
            got = run_redirected(candidate, [*(['-j', threads] if threads else []), *args], root, env, redirect)
            expect(f'{args[:3]} {redirect}', threads, (got.returncode, got.stdout, len(got.stderr.splitlines())),
                   (want.returncode, want.stdout, len(want.stderr.splitlines())))
            passed += 1

    passed += check_scans(candidate, ref_grep, root, env)
    passed += check_dense(candidate, ref_grep, root, env)
    passed += check_found(candidate, ref_grep, root, env)
    passed += check_first_match(candidate, ref_grep, root, env)
    passed += check_characters(candidate, ref_grep, root, env)
    passed += check_perl(candidate, ref_grep, root, env)
    passed += check_nul_bytes(candidate, ref_grep, root, env)
    passed += check_vain_starts(candidate, root, env)
    passed += check_long_references(candidate, ref_grep, root, env)
    passed += check_read_error(candidate, ref_grep, root, env)
    passed += check_unread_directory(candidate, ref_grep, root, env)
    passed += check_output_file(candidate, ref_grep, root, env)
    passed += check_large_files(candidate, ref_grep, root, env)
    passed += check_holes(candidate, ref_grep, root, env)
    passed += check_classes(candidate, ref_grep, root, env)
    passed += check_limits(candidate, ref_grep, root, env)
    passed += check_long_paths(candidate, ref_grep, root, env)

    # a terminal gets the same bytes, line by line
    for args in (['-r', '-n', 'needle', 'tree/many', 'tree/d1', 'missing'], ['-r', '-l', 'needle', 'tree/many']):
        want = on_terminal([str(ref_grep), *args], root, env)
        for threads in THREADS:
            got = on_terminal([str(candidate), *(['-j', threads] if threads else []), *args], root, env)
            tail = lambda out: [line.split(b': ', 1)[-1] if b'missing' in line else line for line in out.splitlines(True)]
            expect(f'terminal {args}', threads, (got[0], b''.join(tail(got[1]))), (want[0], b''.join(tail(want[1]))))
            passed += 1

    # the other spellings of the option, and values it does not take
    want = run_threads(ref_grep, ['-r', 'needle', 'tree'], None, root, env)
    for option in (['-j4'], ['-j', '0'], ['--threads', '3'], ['--threads=2'], ['-rj2'], ['-j', '100']):
        expect(str(option), None, run_threads(candidate, [*option, '-r', 'needle', 'tree'], None, root, env)[:2], want[:2])
        passed += 1
    for option in (['-j', 'x'], ['--threads='], ['-j', '-1']):
        code, out, err = run_threads(candidate, [*option, '-r', 'needle', 'tree'], None, root, env)
        if code != 2 or out or not err:
            raise AssertionError(f'{option}: exit {code}, {err!r}')
        passed += 1
    return passed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('candidate', help='Path or name of candidate grep/fgrep binary')
    parser.add_argument('--random', type=int, default=600, metavar='N', help='number of random cases (default 600)')
    parser.add_argument('--seed', type=int, default=1, help='seed of the random cases (default 1)')
    args = parser.parse_args()
    run_suite(resolve_bin(args.candidate), args.random, args.seed)


if __name__ == '__main__':
    main()
