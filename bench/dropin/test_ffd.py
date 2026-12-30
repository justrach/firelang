"""Strict differential conformance suite for ffd (drop-in replacement for fd)."""
import argparse
import datetime
import grp
import os
from pathlib import Path
import platform
import pty
import pwd
import random
import re
import resource
import select
import shutil
import socket
import stat
import subprocess
import tempfile
import time
import tty


def resolve_bin(arg):
    path = Path(arg)
    if path.exists() or os.sep in arg:
        return path.resolve()
    found = shutil.which(arg)
    if not found:
        raise SystemExit(f'candidate binary not found: {arg}')
    return Path(found).resolve()


def find_ref_fd():
    found = shutil.which('fd')
    if not found:
        raise SystemExit('reference fd binary not found on PATH')
    return Path(found).resolve()


def make_env(empty_home):
    return {
        'PATH': '/usr/bin:/bin:/opt/homebrew/bin',
        'HOME': str(empty_home),
        'XDG_CONFIG_HOME': str(empty_home),
        'LC_ALL': 'C',
        'LANG': 'C',
        'NO_COLOR': '1',
    }


def run_tool(binary, args, cwd, env):
    return subprocess.run(
        [str(binary), *args],
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=30,
    )


def deadline_reference(ref_fd, args, place, env, buffered=None):
    """Establish the requested order before invoking the candidate.

    fd 10.5.2 can sort a small result even with a zero deadline if its
    receiver starts after the traversal ends. Retry only that exact buffered
    output. A reference error or failure to exercise the mode fails the test.
    """
    for attempt in range(10):
        ref = run_tool(ref_fd, args, place, env)
        if ref.returncode or ref.stderr or not ref.stdout:
            raise AssertionError(f'fd buffering {args!r}: {ref!r}')
        if ref.stdout != buffered:
            if attempt:
                print(f'fd returned the buffered order {attempt} times before streaming with {args!r}')
            return ref
    raise AssertionError(f'fd did not exercise streaming in 10 runs with {args!r}')


def build_fixtures(root):
    (root / '.git').mkdir()
    (root / '.gitignore').write_text(
        '*.ignored\n'
        'build/\n'
        '/top_only.log\n'
        '!keep.ignored\n'
    )
    (root / 'foo.jpg').write_text('jpg\n')
    (root / 'foo.jpg.bak').write_text('bak\n')
    (root / 'bar.JPG').write_text('upper\n')
    (root / 'keep.ignored').write_text('keep\n')
    (root / 'drop.ignored').write_text('drop\n')
    (root / 'top_only.log').write_text('ignored at root\n')

    (root / '.hidden_file').write_text('secret\n')
    (root / '.hidden_dir').mkdir()
    (root / '.hidden_dir' / 'inside.txt').write_text('inside\n')

    (root / 'build').mkdir()
    (root / 'build' / 'artifact.o').write_text('obj\n')
    (root / 'build' / 'nested').mkdir()
    (root / 'build' / 'nested' / 'gen.c').write_text('c\n')

    src = root / 'src'
    src.mkdir()
    (src / '.gitignore').write_text('*.tmp\n!keep.tmp\n')
    (src / 'main.rs').write_text('fn main() {}\n')
    (src / 'lib.rs').write_text('pub fn lib() {}\n')
    (src / 'CamelCase.TXT').write_text('camel\n')
    (src / 'a[1].txt').write_text('bracket\n')
    (src / 'a1.txt').write_text('plain\n')
    (src / 'drop.tmp').write_text('tmp\n')
    (src / 'keep.tmp').write_text('keep tmp\n')
    (src / 'top_only.log').write_text('not ignored in subdir\n')
    (src / 'deep').mkdir()
    (src / 'deep' / 'leaf_42.py').write_text('print(42)\n')

    links = root / 'links'
    links.mkdir()
    os.symlink('../foo.jpg', links / 'sym.jpg')
    os.symlink('../src', links / 'sym_dir')
    os.symlink('missing_target', links / 'broken_link')


def write_odd(path):
    """An empty file, unless the system wants names in UTF-8, as macOS does, and this one is not."""
    try:
        write(path, '')
    except OSError:
        if platform.system() != 'Darwin' or os.fsencode(path).decode(errors='ignore') == str(path):
            raise


def write(path, data='x\n'):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode())


def build_ignore_fixtures(root, home):
    """Ignore files of every kind, above and inside the directory `root` the tools run in."""
    up = root.parent
    write(up / '.gitignore', f'/{root.name}/from_up.txt\n*.upper\n{root.name}/sub/deep_up.txt\n')
    write(up / '.ignore', '*.igup\n!*.keepup\n')
    write(up / '.fdignore', 'fdup*\n')
    write(up / '.git/info/exclude', '*.excl\n')
    for name in ('from_up.txt', 'sub/from_up.txt', 'a.upper', 'b.igup', 'c.keepup', 'fdup1', 'sub/deep_up.txt', 'sub/x/deep_up.txt', 'z.excl'):
        write(root / name)
    write(root / '.gitignore', '*.o\n!keep.o\nbuild/\n/anch.txt\nsrc/gen/*.go\n**/deepstar/x*\nfoo/**\nbar/**/baz\n\\!bang\n\\#hash\n# comment\n'
          'trail   \ntrail2\\ \n*.py[cod]\n[ab]c?\n{p,q{r,s}}.alt\n.hid\n!.shown\n!.shown2/\n\n*~\nx[!y]z\nunclosed[ab\nonly/\n')
    for name in ('m.o', 'keep.o', 'sub/m.o', 'sub/keep.o', 'build/x', 'sub/build/y', 'sub/build2', 'anch.txt', 'sub/anch.txt', 'src/gen/a.go',
                 'src/gen/sub/b.go', 'src/gen/a.txt', 'deepstar/x1', 'q/deepstar/x2', 'q/deepstar/y', 'foo/a/b', 'sub/foo/a', 'bar/baz', 'bar/1/baz',
                 'bar/1/2/baz', 'bar/bazz', '!bang', '#hash', 'trail', 'trail2 ', 'a.pyc', 'a.pyd', 'a.py', 'a.pyx', 'ac1', 'bc2', 'cc3', 'p.alt', 'qr.alt',
                 'q.alt', '.hid', '.shown', '.shown2/a', '.other', 'back~', 'xaz', 'xyz', 'unclosed[ab', 'only/z', 'sub/only', 'UPPER.TXT', 'Mixed.Txt',
                 'lower.txt', '-dash', '-dd/file', 'é.txt', '日本語.txt', 'sp ace.txt', 'new\nline.txt', 'dots/...', 'dots/..a', '.jj/x', 'g.gglob', 'f.fglob'):
        write(root / name)
    # A repository inside the repository, a worktree whose .git is a file, and rules at each level.
    write(root / 'nested/.git/HEAD')
    write(root / 'nested/.gitignore', 'inner.txt\n')
    for name in ('nested/inner.txt', 'nested/outer.txt', 'nested/m.o', 'nested/sub/inner.txt', 'nested/a.igup'):
        write(root / name)
    write(root / 'sub/.gitignore', '!m.o\nlocal*\n')
    write(root / 'sub/.ignore', 'igl*\n!local2\n')
    write(root / 'sub/.fdignore', '!igl2\nfdl\n')
    for name in ('sub/local1', 'sub/local2', 'sub/igl1', 'sub/igl2', 'sub/fdl', 'q/q1', 'q/sub/q1'):
        write(root / name)
    write(root / 'q/.fdignore', 'q1\n')
    write(root / 'main_repo/.git/info/exclude', '*.wtx\n')
    write(root / 'main_repo/.git/worktrees/wt/commondir', '../..\n')
    write(root / 'wt/.git', f'gitdir: {root}/main_repo/.git/worktrees/wt\n')
    write(root / 'wt/a.wtx')
    write(root / 'wt/b.txt')
    # A link that leads nowhere does not make a repository; one that leads to something does.
    for name, link, target in (('lost_git', '.git', 'missing'), ('lost_jj', '.jj', 'missing'), ('own_git', '.git', 'x'), ('own_jj', '.jj', 'm.o'), ('wt_link', '.git', '../wt/.git')):
        for file in ('m.o', 'x/m.o', 'x/a.wtx'):
            write(root / name / file)
        os.symlink(target, root / name / link)
    write(home / 'git/ignore', '*.gglob\n')
    write(home / 'fd/ignore', '*.fglob\n')
    # Patterns with a class that takes a slash, with an escaped slash, and with nothing in them.
    write(root / 'odd/.gitignore', 'a[!x]*\nb[.-0]c*\nd\\/e\n')
    write(root / 'none/.ignore', '*\n!\n')
    write(root / 'dirs/.ignore', '**//\n')
    write(root / 'mores/.ignore', '**/**//\n')
    write(root / 'mores/in/f')
    write(root / 'mores/f')
    write(root / 'tied/.fdignore', '/in\nf/x\n')
    for name in ('in/a', 'f/x', 'f/in/x', 'g/f/x'):
        write(root / 'tied' / name)
    # `**/` as the first alternative of a group, after something else than a slash.
    write(root / 'mids/.ignore', 'a{**/,x}c\n[bd]{**/b}\ne{**/**}/*\n')
    write(root / 'stars/.ignore', '**\n!/{b,*}*\n!{x,**}/k**\n')
    for name in ('odd/a/q', 'odd/ab/q', 'odd/ax/q', 'odd/b/c1', 'odd/b.c', 'odd/d/e', 'odd/d/f', 'odd/q/a/z', 'none/f', 'none/g/h',
                 'dirs/f', 'dirs/g/h', 'stars/f', 'stars/bf', 'stars/a/f', 'stars/a/k', 'stars/a/b/k', 'stars/k',
                 'mids/ac', 'mids/axc', 'mids/a/c', 'mids/a/b/c', 'mids/ab/x/c', 'mids/ab/x/d', 'mids/bb', 'mids/b/b', 'mids/d/x/b', 'mids/dx/b', 'mids/e/f', 'mids/ex/y/f'):
        write(root / name)
    for name in (',dir/f', '.-dir/f', '..dir/f'):
        write(root / name)
    write(root / 'extra.ign', 'ex1*\n/sub/x\n!g.gglob\nsub/keep.o\n')
    write(root / 'extra2.ign', '!ex1a\n')
    write(root / 'ex1')
    write(root / 'sub/ex1a')


def build_filter_fixtures(root):
    """Entries that differ in size, time, mode and type."""
    for name, size in (('s0', 0), ('s1', 999), ('s2', 1000), ('s3', 1024), ('s4', 5000), ('big', 3000000)):
        write(root / 'sizes' / name, b'a' * size)
    for name, when in (('t1', 1000000000), ('t2', 1577836800), ('t3', 1893456000), ('t4', 0)):
        write(root / 'times' / name)
        os.utime(root / 'times' / name, (0, when))
    (root / 'emptydir').mkdir()
    for name, mode in (('run', 0o755), ('run_o', 0o601), ('no', 0o644)):
        write(root / 'exec' / name)
        (root / 'exec' / name).chmod(mode)
    os.mkfifo(root / 'fifo')
    links = root / 'links'
    links.mkdir()
    for name, target in (('ld', '../sizes'), ('lf', '../sizes/s1'), ('lb', 'missing'), ('loop', '..'), ('.hb', 'missing'), ('lx', '../exec/run'), ('self', 'self'), ('thru', '../sizes/s1/..')):
        os.symlink(target, links / name)
    for name in ('exts/a.OBS', 'exts/a.keep', 'exts/a.masS', 'exts/a.mas\u00df', 'marked/CACHEDIR.TAG', 'marked/in', 'marked/s/in2', 'm2/.keep', 'm2/f', 'exts/.foo', 'exts/a.foo', 'exts/a.BAR', 'exts/a.tar.gz', 'exts/foo'):
        write(root / name)
    for name in ('a', 'a-b', 'a.b', 'a/b', 'a b'):
        write(root / 'order' / name / 'f')
    # 120 directories, one in the other. macOS allows no path of more than 1024 bytes.
    level = 'level' if os.pathconf(root, 'PC_PATH_MAX') > 1024 else 'l'
    deep = root / 'deep'
    for i in range(120):
        deep = deep / f'{level}{i}'
    write(deep / 'bottom')
    for i in range(1100):
        write(root / 'many' / f'f{i:04d}')
    for i in range(1001):
        write(root / 'most' / f'g{i:04d}')
    for name in ('\u2018q\u2019 \u2013 b', '\u2026', 'a\u20acb', '\u65e5a\u672c'):
        write(root / 'marks' / name)
    # Letters, digits, blanks and other characters of several scripts.
    for name in ('说明：test', '用・途', '१२', '៣', '\U0001d7d7', '№ 1', '™', 'a\u3000b', '٪', '…', '״', '\u2104', '\u200d', '\xa0', 'ª', '²', '٣a', '：'):
        write(root / 'scripts' / name)
    for name in (b'caf\xe9.txt', b'stray/a\x84sa', b'stray/\xc3\xa9\x84sa', b'stray/-\x84sa', b'stray/a\x84\x84\x84\x84sa', b'stray/a\xff', b'stray/s\xaa.\xaa', b'stray/sa\xe2\x82'):
        try:
            write(Path(os.fsdecode(bytes(root) + b'/' + name)))
        except OSError:
            pass  # macOS only allows names in UTF-8


# Options that select what ignore files count, each tried from several places.
IGNORE_OPTIONS = [
    [], ['-H'], ['-I'], ['-u'], ['--no-ignore-vcs'], ['--no-ignore-parent'], ['--no-require-git'], ['--no-ignore-parent', '--no-require-git'],
    ['--no-global-ignore-file'], ['-H', '--no-hidden'], ['--no-ignore-vcs', '--ignore-vcs'], ['--no-ignore', '--no-ignore-vcs'],
    ['--ignore-file', 'extra.ign'], ['--ignore-file', 'extra.ign', '--ignore-file', 'extra2.ign'], ['-I', '--ignore-file', 'extra.ign'],
]
IGNORE_PLACES = [
    ('.', []), ('.', ['.', '.']), ('.', ['.', 'sub']), ('.', ['.', './sub/']), ('.', ['.', 'nested', 'wt', 'sub/x']), ('sub', []), ('sub', ['.', '..']),
    ('.', ['.', 'links/ld', 'nested/../sub']), ('nested/sub', ['']), ('.', ['-L']), ('.', ['-a', '.', 'links/ld', 'sub/..']), ('.', ['-0']), ('..', []),
]
EXCLUDES = [
    ['*.txt'], ['sub'], ['sub/'], ['/sub'], ['sub/*.txt'], ['/s*'], ['**/x'], ['x/'], ['{a,b}*'], ['{sub,order}/{**}/f'], ['{sub/**,order/**}/f'], ['{order,sub}/**{,/x}'], ['{*,}*.{o,txt}'], ['*.t[xy]t', '!keep*'], ['sizes/s?'], ['order/**'], ['a{**/,x}c1', 's{**/f,ub}'],
    ['*[é-é].txt', '[日-本]*'], ['*[!é-é].txt'], ['c[à-é]*', '[+-é-a]c?'], ['*[^本-語]*.txt'], ['a{}'], ['m{,}.o', '{}ac1'], ['a{,{}}c1', 's{}{}2'], ['{{}}*.txt'], ['*{}*c?'], ['{}**.o'], ['sub{,}/x'], ['{}'], ['{,sub,{}}/x'],
    ['**/**//'], ['/**/**/**//'], ['**/**/'], ['sub/**/**//'], ['!**/**//'],
    [''], [' '], ['!'], ['#hash'], ['!bang'], ['-dash'], ['sub/x/deep_up.txt'], ['*[ab]'], ['a{b'], ['[ab'], ['*'], ['.git'],
]
REGEXES = [
    'a', '^a', 'txt$', 'UPPER', 'upper', r'^[a-z]+\.txt$', '^.{4}$', '^.$', '[[:upper:]]', r'\d+', r'^\D+$', r'\w\.\w', r'\W', r'\bsp\b', 'é', '^é', '日',
    r'^...\.txt$', '(foo|bar)', '^(a|b)*c', 'a{2}', 'x{0,1}z', '(?i)UPPER', '(?i:up)PER', '(?-i)a', r'^\.h', '[^a-z]', '^[^a-z]', '(?P<n>a)c',
    '(?x) a c # hi', '(?s)new.line', 'new.line', '^', '', 'a|', '(|a)c', 'a??c', r'\S+ \S+', r'[\w]c', '[a-e&&b-z]c', '[a-c--b]c', '^[a-f~~c-z]', r'\<sp\>',
    r'\Aa', r'c\z', '[]a]', r'[a\]]', r'[\d-]', 'a/b', r'\.pyc?$', '[à-ü]', '[^é]', '^[^é]+$', r'[^\x00-\x7F]', r'\x{e9}', '[[:^alpha:]]', '[^[:alpha:]]',
    '(a|ab)(c|bcd)(d*)', '((((a))))', 'a{0}c', '(?U)a+', r'\d{1,2}', 'a$$', 'f0001$', '[^A]', 'a\nb', r'caf.\.txt',
    r'\b', r'\B', r'^\B', r'\W\b', r'\>.', r'\<é', r'é\b', r'.\Bb', r'\b\W+\b', '(?m:$)', r'\b{start}a',
    r'\btest', r'^\d+$', r'^[\d]$', r'^\w$', r'^\W$', r'^\D$', r'\w\W\w', r'^[\w\s]+$', r'^[^\w\s]$', r'^[^\d\s]+$', r'\d\b', r'^[\w.-]+$', r'\w[^\W\d]$',
    r'[\d٪]$', r'^[\w--ª]$', r'^\w{2,30}$', r'^(\d|\W)+$', r'^\w\b\W', r'\D\B\W',
    r'\bsa', r'\Bsa', r'\b$', r'\B$', r'a\b', 'a{ 1 }c', 'a{1, 2}c', 'a{0 ,}c1', '(?x)[ a ]c1', '(?x)^[ ^ a ]c', '(?x)[a - b # d\n]c', '(?x)[ ]a]c', '(?x)[[: alpha:]]c1',
    '(?x)( ?:a)c', '(?x)a{ 1 , }c', '(?x)[a-z && [^ a ]]c', r'(?x)[\ ]a',
]
BAD_REGEXES = ['[a-', '(a', 'a)', '*a', 'a{3,1}', '\\', r'\q', '[z-a]', r'[\d-z]', '(?=a)', '(?<n', '(?', r'\1', '[a[b]', 'a{', '^\\.', 'a{1, }', 'a{1 1}', '(?x)[ ]', '(?x)[a#]']
GLOBS = [
    '*.txt', '*.{txt,o}', '?c?', '[ab]c*', '**/*.txt', 'sub/**', '**/sub/**', '*/x', '{,a}c1', '[!a]*', '[^a]c*', '*.TXT', '.h*', r'\*', '{a,{b,c}}*', '**',
    '*', 's**4', '*[0-4]', 'keep.?', '[a-]*', '[]a]*', 'É*', '??.txt', '{sub,q}/**/*', '**/work/**/s1', 'a**/b', '{**/s1,s2}',
    '{x,**}b', 'a{**/,x}c1', 's{**/**}f', '{x,**}?[!]]b', '**/', '{}', 'a{}', '{,}a', '{{},{,}}a', 'a{c1,,}', 'a{c1,{}}', 'a{{},c1}', 'a{,,,c1,,,}', '{a,{b,},{}}c?', 'a{}*', '*{}*c1',
    '*[é-é].txt', '*[!é-é].txt', 'c[à-é]*', '?[a-é]*', '[+-é-a]*', '[日-日-z]*', '[é-日]*', '*[^本-語]*.txt',
]
BAD_GLOBS = ['[é-à]', '[é-a]', '[a-é-Z]', '[a', '{a', 'a}', 'a\\']
SIZES = ['1k', '+1k', '-1k', '1ki', '+1ki', '-1kb', '+0b', '0b', '+1m', '+2MB', '-2mib', '999B', '+1g', '-1t']
BAD_SIZES = ['+1', '1', 'k', '1x', '', '1kbb']
TIMES = [
    '2001-09-09', '@1000000000', '@999999999', '2001-09-09 01:46:40', '2001-09-09T01:46:40Z', '2001-09-09 03:46:41+02:00', '2001-09-08T23:46:39-02:00',
    '2020-01-01', '2020-01-01T00:00:00.5', '1d', '2weeks', '1d 2h', '1h30m', '20y', '5y6mo', '400d', '2100-01-01', '10min', '3 weeks, 2 days',
]
# Values of TZ, and dates near which clocks change in some of them or do not exist.
ZONES = [
    None, '', 'UTC', 'UTC0', 'EST5', ':Europe/London', 'America/New_York', 'Asia/Kolkata', 'Australia/Lord_Howe', 'Europe/Dublin',
    '/usr/share/zoneinfo/Asia/Tokyo', 'No/Such_Place', 'EST5EDT,M3.2.0,M11.1.0', '<-02>2<-01>,M3.5.0/-1,M10.5.0/0',
]
ZONE_DATES = [
    '1971-01-01', '2007-03-11 02:30', '2019-07-01T12:00:00', '2024-03-10', '2024-03-10 02:30', '2024-03-31 01:30', '2024-10-27 01:30',
    '2024-11-03 01:30', '2024-04-07 01:45', '2024-10-06 02:15', '2045-03-12 02:30', '2045-11-05 01:30', '2045-12-01',
]
BAD_TIMES = ['2020-13-01', '2020-02-30', 'bogus', '1', '', '@x', '1M']
# One command line each.
OTHERS = [
    ['-u', '-t', 'x'], ['-u', '-t', 'e'], ['-u', '-t', 's'], ['-u', '-t', 'p'], ['-u', '-t', 'executable', '-t', 'l'], ['-u', '-t', 'empty', '-t', 'd'],
    ['-u', '-L', '-t', 'l'], ['-u', '-L', '-t', 'f'], ['-u', '-L', '-t', 'x'], ['-u', '-L', '-t', 'e'], ['-tf', '-e', 'foo'], ['-u', '-e', '.foo'],
    ['-u', '-e', 'tar.gz'], ['-u', '-e', 'bar'], ['-u', '-e', 'é'], ['-e', 'txt', '-E', 'm*'],
    ['-u', '-e', 'ob\u017f'], ['-u', '-e', '\u212aeep'], ['-u', '-e', 'ma\u017f\u017f'], ['-u', '-e', 'mas\u1e9e'], ['-u', '-e', 'mass', '-e', '\u017f'],
    ['-u', '-d', '1'], ['-u', '-d2'], ['-u', '--min-depth', '2'], ['-u', '--exact-depth', '2'], ['-u', '-d', '3', '--min-depth', '3'], ['-u', '--maxdepth=2'],
    ['-u', '-d', '1', '--min-depth', '2'], ['-d', '1', '.', 'sub', 'nested'], ['-u', '--min-depth', '118', '.', 'deep'],
    ['--prune'], ['--prune', 'sub'], ['--prune', '-td'], ['--prune', '-S', '1k'], ['--prune', '--min-depth', '2'],
    ['--and', 'a', '--and', 'c', '1'], ['--and', r'\.', '--', 't'], ['-F', '--and', 'x', 't'], ['-F', '-i', 'uPPer'], ['-F', '-s', 'upper'],
    ['-C', 'sub'], ['-C', 'sub', '.', 'x'], ['-C', 'sub', '-a'], ['-C', 'sub', '-p', 'sub/k'], ['--base-directory=q', '-I'],
    ['--path-separator', '::'], ['--path-separator=|', '-0'], ['--search-path', 'sub'], ['--search-path', 'sub', '--search-path', 'q', 'x'],
    ['--strip-cwd-prefix'], ['--strip-cwd-prefix=never'], ['--strip-cwd-prefix=always', '-0'], ['--strip-cwd-prefix', '.', 'sub'],
    ['--one-file-system'], ['--xdev', '-u'], ['-u', '--ignore-contain', 'CACHEDIR.TAG'], ['-u', '--ignore-contain', '.keep', '--ignore-contain', 'in'],
    ['-j', '2', 's1'], ['-j4'], ['-c', 'never', 's1'], ['--color=auto', 's1'], ['--hyperlink=never', 's1'], ['--no-follow', '-L'], ['-L', '--no-follow'],
    ['-a', 's1'], ['--relative-path', '-a', 's1'], ['-a', '--relative-path', 's1'], ['--', '-dash'], ['.', './-dd'], ['--max-buffer-time', '10', 's1'],
    ['-0', 's1'], ['-0', '.', 'sub'], ['-p', '^/'], ['-p', 'work/sub/x', '.', './sub'], ['-a', '-p', 'work/s'], ['--full-path', '-g', '**/sub/*.o'],
    ['-u', '.', 'many'], ['-u', '.', 'most'], ['-u', '--max-results=1001', '.', 'most'], ['-0', '.', 'most'], ['.', 'many', 'sub'], ['.', 'sub', 'sub/x'], ['--unrestricted'], ['.', 'links/loop', '-d1'], ['-L', '.', 'links/loop', '-d', '2'],
    ['-q'], ['-q', 'nothing_here'], ['-q', 's1', '-t', 'd'], ['--has-results', 's1'], ['--regex', '-g', '^s1$'], ['-g', '--regex', '^s1$'],
    ['-u', '.', 'deep'], ['-1', '^s1$'], ['--max-results=1', '^s1$'], ['--max-results', '1', '-1', '^s1$'],
    ['.', './.'], ['.', './/.//', 'sub'], ['.', './sub/.'], ['-a', '.', 'links/ld/..', '-d1'], ['-a', '.', 'links/loop/links/ld'], ['.', 'links/loop/./links/ld/../order/a/'], ['-a', '.', 'links/loop/sub'],
    ['.', '././tied'], ['.', './/././tied/.'], ['.', './tied'], ['-E', '/x', '.', '././sub'], ['-E', 'sub/x', '.', './././/sub/', './order'], ['-p', '-F', '.', '././/./sub', '-tf'], ['-p', '^/.*/work/sub/x', '.', '././/sub/./x/'],
    ['-d', '+2'], ['--min-depth=+3'], ['--max-results', '+3', '^s[0-2]$'], ['-j+2', 's1'], ['--changed-within', '+1d'], ['--changed-before', '+20y', '-u'],
]
BAD_COMMAND_LINES = [
    ['-d', '+'], ['-d', '++2'], ['-d', 'x'], ['-d'], ['-j', '0'], ['--threads', 'x'], ['--color', 'x'], ['-C', 'nope'], ['--bogus'], ['-Z'], ['--and'], ['-E'], ['--hidden=x'],
    ['--strip-cwd-prefix=x'], ['-t', 'q'], ['-d', '1', '--exact-depth', '1'], ['.', 'sizes/s1'], ['-dash'], ['--exact-depth', '2', '--min-depth', '1'],
]
# What fd does differently, or not at all, before 10.5.2.
SINCE_10_5_2 = [
    ['--exact', 's1'], ['--exact', 'S1'], ['--exact', '-i', 'S1'], ['--exact', 'a[1]'], ['-H', '--no-ignore-parent', '--ignore-parent'],
    ['-u', '--ignore'], ['-u', '--no-hidden'], ['--min-depth', '2', '-L', '-t', 'l', '-u'], ['(?i)upper', '--and', 'txt'], ['.', '-'],
]


# How many threads: the lines, the messages and the exit code are the same for all of them.
THREADS = [['-j1'], ['-j2'], ['-j3'], ['-j4'], ['-j8'], []]
THREAD_CASES = [
    [], ['-u'], ['-H'], ['-I'], ['-u', '-0'], ['-e', 'go'], ['-e', 'go', '-e', 'TXT', '-u'], ['-t', 'l'], ['-t', 'f', '-t', 'e', '-u'], ['-t', 'x', '-u'],
    ['-t', 'd', '-d', '4'], ['^f[0-9]+$', '-u'], [r'\.(go|rs)$'], ['-g', '*.{go,rs}'], ['-p', 'a/b', '-u'], ['-p', '-g', '**/src/**', '-u'], ['-E', 'build', '-H'],
    ['-E', 'src/**', '-E', '*.go', '-u'], ['--prune', '-t', 'd'], ['--min-depth', '3', '--max-depth', '6', '-u'], ['-S', '+1k', '-u'], ['-a', '-I'],
    ['--one-file-system', '-u'], ['--no-require-git'], ['--no-ignore-vcs'], ['--no-ignore-parent', '.', 'a'], ['.', 'a', 'b', 'src', '-u'], ['.', './a/', '-u'],
    ['--ignore-contain', 'log', '-u'], ['--strip-cwd-prefix=always', '-u'], ['-L'], ['-L', '-u'], ['-L', '-t', 'l', '-u'], ['-L', '-t', 'd', '--no-require-git'],
    ['--changed-within', '1d', '-u'], ['nothing_has_this_name', '-u'], ['-q', '-u'], ['-q', 'nothing_has_this_name'],
    ['-e', '\u00e9t\u00e9', '-u'], ['-e', 'k', '-u'], ['-e', 'ss', '-u'], ['-e', '\u017fs', '-u'], ['-e', '\u212a', '-u'],
    [r'\bn\b', '-u'], [r'\W\b', '-u'], [r'\b\w+\.\w\b$', '-i', '-u'], ['-p', r'\Bt\u00e9\b', '-i', '-u'],
]


def case_suite(agree, work):
    """Letters of all scripts in both cases. A wrong pair shows, as it is in different patterns."""
    place = work / 'cases'
    place.mkdir()
    pairs = {}
    for c in range(128, 0x2c00):
        folded = chr(c).casefold()
        if len(folded) == 1 and folded != chr(c) and not 0x1c80 <= c < 0x1cc0:
            pairs[chr(c)] = folded
    letters = sorted({*pairs, *pairs.values(), *'kKsS', '\u0130', '\u0131', '\u00df', '\u65e5'})
    for c in letters:
        write(place / f'{c}x')
    # Numbered, as a file system may take two cases of a letter for the same name.
    ends = work / 'case_ends'
    ends.mkdir()
    for i, c in enumerate(letters):
        write(ends / f'{i}.{c}')
        write(ends / f'{i}.{c}s')
    passed = 0
    for c in (*'kKsS', '.k', 'ss', *letters[::29]):
        agree('case', 'case_ends', ['-u', '-e', c])
        agree('case', 'case_ends', ['-u', '-e', f'{c}S', '-e', 'none'])
        passed += 2
    for part in (letters[i::23] for i in range(23)):
        agree('case', 'cases', ['-u', '-i', f'^({"|".join(part)})x'])
        agree('case', 'cases', ['-u', '-i', f'^[{"".join(part)}]x'])
        agree('case', 'cases', ['-u', f'{part[7]}x'])
        agree('case', 'cases', ['-u', '-F', f'{part[11]}x'])
        agree('case', 'cases', ['-u', '-i', f'^[{part[3]}-{part[5]}]x'])
        passed += 5
    return passed


def option_cases():
    """(label, directory, arguments) for everything above that has to succeed."""
    for options in IGNORE_OPTIONS:
        for place, rest in IGNORE_PLACES:
            files = [os.path.relpath(x, place) if x.endswith('.ign') else x for x in options]
            yield 'ignore rules', place, [*files, *rest]
    for globs in EXCLUDES:
        chosen = [x for glob in globs for x in ('-E', glob)]
        for more in ([], ['-u'], ['-H', '.', 'sub', 'order'], ['.', './sub']):
            yield 'exclude', '.', [*chosen, *more]
    for regex in REGEXES:
        for more in ([], ['-s'], ['-i'], ['-F'], ['-p'], ['-H', '-e', 'txt'], ['--and', 'a']):
            if '/' not in regex or '-p' in more:
                yield 'regex', '.', [*more, '--', regex]
    for glob in GLOBS:
        for more in (['-g', '-p'], ['-g', '-i', '-p'], ['-g', '-s', '-u', '-p']) + (() if '/' in glob else (['-g'], ['-g', '-u'])):
            yield 'glob', '.', [*more, glob]
    for size in SIZES:
        yield 'size', '.', ['-u', '-S', size]
        yield 'size', '.', ['-u', f'--size={size}', '-L']
        yield 'size', '.', ['-u', '-S', size, '-S', '-3ki']
    for when in TIMES:
        yield 'time', '.', ['-u', '--changed-within', when, '.', 'times']
        yield 'time', '.', ['-u', f'--changed-before={when}', '.', 'times']
        yield 'time', '.', ['-u', '--older', when, '--newer', '@5', '.', 'times']
    for args in OTHERS:
        yield 'options', '.', args


def bad_cases():
    yield from (['--', x] for x in BAD_REGEXES)
    yield from (['-g', '--', x] for x in BAD_GLOBS)
    yield from (['-S', x] for x in BAD_SIZES)
    yield from (['--changed-within', x] for x in BAD_TIMES)
    yield from BAD_COMMAND_LINES


def zone_suite(agree, base):
    """Dates are local time: compare where fd draws the line among files half an hour apart."""
    place = base / 'zones'
    place.mkdir()
    marks = [place / f'{half:+}' for half in range(-32, 33)]
    for mark in marks:
        mark.touch()
    passed = 0
    for date in ZONE_DATES:
        shown = datetime.datetime.fromisoformat(date).replace(tzinfo=datetime.timezone.utc).timestamp()
        for half, mark in enumerate(marks, -32):
            os.utime(mark, (shown + half * 1800 + 7,) * 2)
        for zone in ZONES:
            agree(f'TZ={zone}', place, ['--changed-within', date], {} if zone is None else {'TZ': zone})
            passed += 1
    # Whole days end at the same time of day as now, whether or not clocks have changed since.
    now = time.time()
    for days, span in ((30, '30 days'), (91, '13weeks'), (182, '26w'), (366, '366d')):
        for half, mark in enumerate(marks, -32):
            os.utime(mark, (now - days * 86400 + half * 1800 + 700,) * 2)
        for zone in ZONES:
            agree(f'TZ={zone}', place, ['--changed-within', span], {} if zone is None else {'TZ': zone})
            passed += 1
    return passed


def version_of(ref_fd):
    text = subprocess.run([str(ref_fd), '--version'], capture_output=True, text=True).stdout
    return tuple(int(x) for x in re.findall(r'\d+', text)[:3])


def check_sibling_rules(candidate, ref_fd, base, env):
    """Check full paths, inherited exceptions and root-specific rules after work sharing."""
    place = base / 'sibling-rules'
    roots = [f'root-{i}' for i in range(5)]
    for i, root in enumerate(roots):
        write(place / root / '.ignore', f'private-{i}\n*.tmp\n')
        for j in range(len(roots)):
            write(place / root / f'private-{j}')

    # One busy root gives the others work after their seed stacks empty.
    # The chain crosses the descriptor limit before the fan-out. Most
    # names are longer than the initial space reserved for each child.
    branch = place / roots[-1] / Path(*(['d'] * 17))
    write(branch / '.ignore', 'lc*\n!lc-visible\n')
    widths = (7, 8, 9, 15, 16, 17, 31, 32, 33, *range(224, 255))
    for i, width in enumerate(widths):
        child = branch / (f'{i:02}' + 'n' * (width - 2))
        if i % 3 == 0:
            write(child / '.fdignore', '!keep.tmp\n!.keep/\n')
        for name in ('plain', 'lc-visible', 'lc-hide', 'keep.tmp', 'drop.tmp', '.keep/item'):
            write(child / name)
        # A worker can finish a whole chain before moving to the next
        # sibling. Each level inherits the rules above its closed parent.
        if i % 4 == 0:
            end = child / Path(*(['level'] * (18 + i % 9)))
            write(end / 'kept')
            write(end / 'filtered.tmp')
            write(end / 'lc-hidden')

    def few_files():
        resource.setrlimit(resource.RLIMIT_NOFILE, (16, 16))

    for workers, order, limit in (('-j1', roots, few_files), ('-j4', roots, few_files),
                                  ('-j4', roots[::-1], None)):
        args = [workers, '--max-buffer-time', '100000', '--show-errors', '-0', '-t', 'f', '.', *order]
        ref, cand = (subprocess.run([str(tool), *args], cwd=place, env=env, stdin=subprocess.DEVNULL,
                                    preexec_fn=limit, capture_output=True, timeout=30) for tool in (ref_fd, candidate))
        if (ref.returncode or ref.stderr or ref.stdout.count(b'/plain\0') != len(widths)
                or ref.stdout.count(b'/kept\0') != len(widths[::4])
                or (cand.returncode, cand.stdout, cand.stderr) != (ref.returncode, ref.stdout, ref.stderr)):
            raise AssertionError(f'sibling rules {args!r}: expected rc={ref.returncode}, {len(ref.stdout)} bytes, '
                                 f'err={ref.stderr[:160]!r}; got rc={cand.returncode}, {len(cand.stdout)} bytes, '
                                 f'err={cand.stderr[:160]!r}')
    return 3


def check_linked_excludes(candidate, ref_fd, base, env):
    """Running out of descriptors at .git must not lose the worktree's excludes."""
    admin = base / 'admin'
    write(admin / 'worktrees/w/commondir', '../..\n')
    write(admin / 'info/exclude', 'skip\n')
    root = level = base / 'linked'
    for _ in range(18):
        write(level / '.git', f'gitdir: {admin}/worktrees/w\n')
        write(level / 'keep')
        write(level / 'skip')
        level /= 'd'

    def few_files():
        resource.setrlimit(resource.RLIMIT_NOFILE, (16, 16))

    for limit in (None, few_files):
        args = ['-j1', '--max-buffer-time', '100000', '-tf', '--show-errors']
        ref, cand = (subprocess.run([str(tool), *args], cwd=root, env=env, stdin=subprocess.DEVNULL,
                                    preexec_fn=limit, capture_output=True, timeout=30) for tool in (ref_fd, candidate))
        if (ref.returncode or ref.stderr or ref.stdout.count(b'keep\n') != 18 or b'skip' in ref.stdout
                or (cand.returncode, cand.stdout, cand.stderr) != (ref.returncode, ref.stdout, ref.stderr)):
            raise AssertionError(f'linked excludes (limited={bool(limit)}): {ref!r} vs {cand!r}')
    return 2


def check_discovered_rules(candidate, ref_fd, base):
    """Keep regular rules through links and leave automatically discovered pipes alone."""
    parent = base / 'discovered-rules'
    home, repo = parent / 'home', parent / 'repo'
    env = make_env(home)
    (repo / '.git/info').mkdir(parents=True)
    (home / 'fd').mkdir(parents=True)
    (home / 'git').mkdir()
    write(parent / 'rules', 'drop.txt\n')
    (repo / '.gitignore').symlink_to('../rules')
    write(repo / 'keep.txt')
    for i in range(6):
        write(repo / str(i) / 'drop.txt')
    for workers in ('-j1', '-j4'):
        args = [workers, '-t', 'f']
        for tool in (ref_fd, candidate):
            got = run_tool(tool, args, repo, env)
            if (got.returncode, got.stdout, got.stderr) != (0, b'keep.txt\n', b''):
                raise AssertionError(f'linked ignore rules {tool} {args!r}: {got!r}')

    passed = 2
    if version_of(ref_fd) >= (10, 5, 2):
        write(home / 'rules', 'extra.txt\n')
        write(repo / 'extra.txt')
        for key in ('GIT_CONFIG_GLOBAL', 'GIT_CONFIG_SYSTEM'):
            for tool in (ref_fd, candidate):
                got = subprocess.run([str(tool), '-j1', '-t', 'f'], cwd=repo, env={**env, key: '/dev/stdin'},
                                     input=b'[core]\nexcludesFile = ~/rules\n', capture_output=True, timeout=5)
                if (got.returncode, got.stdout, got.stderr) != (0, b'keep.txt\n', b''):
                    raise AssertionError(f'explicit {key} {tool}: {got!r}')
            passed += 1
        (repo / 'extra.txt').unlink()

    # fd 10.5.2 waits for a writer. This liveness check applies to ffd alone.
    # Leave a pattern in one pipe so a nonblocking open followed by a read
    # would hide keep.txt. The descriptor check must leave the bytes intact.
    pipe = repo / '.fdignore'
    for path in (pipe, parent / '.ignore', repo / '.git/info/exclude',
                 home / 'fd/ignore', home / 'git/ignore', home / '.gitconfig'):
        os.mkfifo(path)
    for i in range(6):
        (repo / str(i) / '.ignore').symlink_to('../.fdignore')
    with os.fdopen(os.open(pipe, os.O_RDONLY | os.O_NONBLOCK), 'rb', buffering=0) as reader:
        pattern = b'keep.txt\n'
        pipe.write_bytes(pattern)
        for workers in ('-j1', '-j4'):
            got = subprocess.run([str(candidate), workers, '-t', 'f'], cwd=repo, env=env,
                                 stdin=subprocess.DEVNULL, capture_output=True, timeout=5)
            if (got.returncode, got.stdout, got.stderr) != (0, b'keep.txt\n', b''):
                raise AssertionError(f'discovered pipe {workers}: {got!r}')
        if reader.read(len(pattern)) != pattern:
            raise AssertionError('a discovered pipe was read as an ignore file')
    return passed + 2


def check_rule_transitions(candidate, ref_fd, base, env):
    """Local rules after ordinary names and similarly sized dotfiles. All outputs fit the sort buffer."""
    place = base / 'local-rules'
    roots = ['left', 'right', 'deep', 'wide', 'jj', 'end']
    for root in roots:
        child = place / root / 'child'
        # The two longer markers share their first eight bytes with
        # ordinary dotfiles. In "end" none of the names adds a rule.
        for name in ('alpha', 'bravo', 'd.name', '.abc', '.aa', '.abcdefghij', '.gitx', '.jjx',
                     '.ignorex', '.gitigno', '.gitignora', '.gitignore2', '.fdignor', '.fdignorex', 'zebra'):
            write(child / name)
        # The probe can finish in plain, which has no dotfiles. Its name
        # misses the suffix but descent must still reach the matching files.
        for name in ('alpha17.rs', 'bravo2.ts', '.x8.rs', 'plain/x7.rs', 'plain/y36.ts',
                     'plain/x7.rsx', 'plain/y36.js', 'plain/a.rs', '.nested/z9.ts'):
            write(child / name)
        write(child / 'sub' / 'thing')
        write(child / '.nested' / 'more')
        write(child / 'sub' / 'old')
        write(child / 'sub' / 'new')
        write(child / 'sub' / '.ignore', 'old\n')
        if root == 'left':
            write(child / '.ignore', 'alpha\nalpha17.rs\n!.x8.rs\n')
        elif root == 'right':
            write(child / '.fdignore', 'bravo\nbravo2.ts\n')
        elif root == 'deep':
            (child / '.git').mkdir()
            write(child / '.gitignore', 'zebra\n')
        elif root == 'wide':
            write(child / '.gitignore', 'sub\n')
        elif root == 'jj':
            (child / '.jj').mkdir()
            write(child / '.gitignore', 'bravo\n')
    count = 0
    # A partial DFA match may resume among names already rejected by the suffix or -e.
    suffix = r'^\.?[a-z]+[0-9]+\.[rt]s$'
    for flags in (['.'], ['-H', '.'], ['--no-require-git', '.'], ['--no-ignore', '.'],
                  ['-E', 'alpha', '.'], ['-L', '.'], ['-H', '-t', 'f', r'^\.'], [suffix], ['-H', suffix],
                  ['-e', 'rs', suffix], ['-H', '-e', 'ts', '-E', 'bravo2.ts', suffix]):
        for jobs in ('1', '4'):
            args = ['-j', jobs, '--max-buffer-time', '100000', '--show-errors', '-0', *flags, *roots]
            ref, cand = (run_tool(tool, args, place, env) for tool in (ref_fd, candidate))
            sep = bytes(1)
            if (ref.returncode or ref.stderr or not ref.stdout or
                    (cand.returncode, cand.stdout, cand.stderr) != (ref.returncode, ref.stdout, ref.stderr)):
                raise AssertionError(f'local rules {args!r}: {cand.stderr[:160]!r}, {ref.stderr[:160]!r}, '
                                     f'missing {set(ref.stdout.split(sep)) - set(cand.stdout.split(sep))}, '
                                     f'extra {set(cand.stdout.split(sep)) - set(ref.stdout.split(sep))}')
            count += 1
    return count


def check_size_batches(candidate, ref_fd, base, env):
    """Use no pattern or extension so only metadata, type and ignore rules filter entries."""
    place = base / 'size-batches'
    write(place / '.ignore', 'ignored\n')
    sizes = (0, 1, 999, 1023, 1024, 1025)
    for i in range(8):
        folder = place / f'group-{i}' / ('nested/' * (i % 3))
        for size in sizes:
            write(folder / f's{size}', b'x' * size)
        write(folder / 'ignored', b'')
        write(folder / 'secret/.hidden', b'')
        (folder / 'vacant').mkdir()
        (folder / 'alias').symlink_to('s0')
        (folder / 'dir-link').symlink_to('vacant')
        (folder / 'broken').symlink_to('missing')

    # Interleave all six sizes across several metadata batches. No
    # assumption about which files the filesystem returns together.
    wide = place / 'group-5/nested/nested'
    repeats = 77
    for i in range(repeats * len(sizes)):
        name = f'item-{i:03}-' + 'w' * (7 + i * 17 % 67)
        write(wide / name, b'x' * sizes[i % len(sizes)])
    each = 8 + repeats
    cases = [
        (each, ['-S0b']),
        (each, ['-t', 'f', '-S1ki']),
        (each + 8, ['-t', 'e']),
        (8, ['-t', 'e', '-t', 'd']),
        (each + 8, ['-H', '-t', 'e', '-t', 'f']),
        (each + 16, ['-H', '-I', '--size', '0b']),
        (each * 4, ['-t', 'f', '-S+1b', '-S-1ki']),
        (0, ['-t', 'f', '-t', 'e', '-S+1b']),
        # The link to s0 has a two-byte target name. Its own size is
        # distinct from the target's zero and from all regular files.
        (8, ['-S2b']),
        # A file link, directory link and broken link per group. Owner
        # and time use the link itself. Size still checks the target.
        (24, ['-tl', '--changed-within=1d']),
        (24, ['-tl', '--owner', str(os.getuid())]),
        (8, ['-tl', '--changed-within=1d', '-S2b']),
        (each * 4 + 8, ['-S+1b', '-S-1ki']),
    ]
    for workers in ('-j1', '-j4'):
        for count, opts in cases:
            args = [workers, '--max-buffer-time', '100000', '-0', *opts]
            ref, cand = (run_tool(tool, args, place, env) for tool in (ref_fd, candidate))
            if ref.returncode or ref.stderr or ref.stdout.count(b'\0') != count:
                raise AssertionError(f'bad size reference for {args!r}, expected {count} records')
            if (cand.returncode, cand.stdout, cand.stderr) != (ref.returncode, ref.stdout, ref.stderr):
                raise AssertionError(f'size batch mismatch for {args!r}')
    return 2 * len(cases)


def check_empty_siblings(candidate, ref_fd, base, env):
    """Skipping descent must keep directory output and every live child."""
    place = base / 'empty-siblings'
    write(place / '.ignore', 'ignored/\n')
    # Each worker gets several listings after the initial fork. Visiting
    # one group reveals empty leaves before later groups need a decision.
    widths = (1, 7, 8, 9, 15, 16, 17, 31, 32, 33, 127, 255)
    groups = 0
    for i in range(8):
        for j in range(4):
            folder = place / f'parent-{i}' / f'group-{j}'
            write(folder / 'busy/branch/hit')
            write(folder / 'secret/.hit')
            write(folder / 'ignored/hit')
            # A one-byte file and link can have the same size field
            # as a directory reported empty by Darwin.
            write(folder / 'plain', 'x')
            (folder / 'alias').symlink_to('busy')
            for width in widths:
                (folder / ('q' * width)).mkdir()
            (folder / 'one').symlink_to('q')
            groups += 1

    cases = [
        (len(widths) + 4, ['^(q+|one|plain|alias|hit)$']),
        (len(widths), ['-t', 'd', '^q+$']),
        (len(widths), ['-t', 'd', '-t', 'e', '.']),
        (2, ['-t', 'l', '.']),
        (1, ['-t', 'f', '^hit$']),
        (2, ['-H', '-t', 'f', 'hit$']),
        (3, ['-H', '-I', '-t', 'f', 'hit$']),
        (2, ['-L', '-t', 'f', '^hit$']),
        (1, ['--show-errors', '-t', 'f', '^hit$']),
    ]

    passed = 0

    def compare(count, opts, status=0, error=False):
        nonlocal passed
        args = ['-j4', '--max-buffer-time', '100000', '-0', *opts]
        ref, cand = (run_tool(tool, args, place, env) for tool in (ref_fd, candidate))
        sizes = [result.stdout.count(b'\0') for result in (ref, cand)]
        if (ref.returncode != status or bool(ref.stderr) != error or sizes[0] != count
                or (cand.returncode, cand.stdout, cand.stderr) != (ref.returncode, ref.stdout, ref.stderr)):
            raise AssertionError(f'empty siblings {args!r}: expected {count} records, '
                                 f'fd {sizes[0]}, ffd {sizes[1]}')
        passed += 1

    for count, opts in cases:
        compare(groups * count, opts)

    # An open failure can also leave zero entries. Keep the diagnostic.
    closed = place / 'parent-5/group-3/q'
    mode = stat.S_IMODE(closed.stat().st_mode)
    try:
        closed.chmod(0)
        if not os.access(closed, os.R_OK):
            compare(groups, ['--show-errors', '-t', 'd', '^q$'], error=True)
    finally:
        closed.chmod(mode)

    # One listing exceeds a 32 KiB APFS metadata batch. Interleave empty
    # and populated directories without assuming where a batch will end.
    wide = 'parent-3/group-1/wide'
    (place / wide).mkdir()
    for i in range(512):
        child = place / wide / (f'item-{i:03}-' + 'x' * 44)
        child.mkdir()
        if i % 2:
            write(child / ('visible.seq' if i % 4 == 1 else '.hidden.seq'))
    compare(512, ['-t', 'd', '^item-'])
    compare(128, ['-t', 'f', '-e', 'seq'])
    compare(256, ['-H', '-t', 'f', '-e', 'seq'])
    # Put the inner root first so -E also applies when visiting it from outside.
    compare(256, ['-H', '-E', '.hidden.seq', '-t', 'f', 'seq$', './' + wide, '.'])
    compare(0, ['--quiet', '-t', 'f', r'hidden\.seq$'], status=1)
    # A nonempty directory cannot match -t e. Its descendants still
    # can, even when the other entry is hidden or the search prunes hits.
    root = ['--search-path', './' + wide]
    compare(256, ['-te', *root])
    for i in range(1, 512, 4):
        child = place / wide / (f'item-{i:03}-' + 'x' * 44)
        if i % 8 == 1:
            write(child / 'zero', b'')
        else:
            (child / 'vacant').mkdir()
    compare(384, ['-te', *root])
    compare(384, ['-te', '-H', '--prune', *root])
    compare(256, ['-te', '-d1', *root])
    compare(128, ['-te', '--min-depth', '2', *root])
    compare(320, ['-td', '-te', *root])
    compare(64, ['-tf', '-te', *root])
    return passed


def check_small_siblings(candidate, ref_fd, base, env):
    """Two or three child directories, some empty, with matches at either end."""
    place = base / 'small-siblings'
    per = 16
    for i in range(per):
        group = place / f'parent-{i}'
        for side in ('a', 'z'):
            for width in (2, 3):
                folder = group / f'group-{side}-{width}'
                write(folder / side / 'hit')
                for sibling in ('k', 'middle-name')[:width-1]:
                    (folder / sibling).mkdir()
        for sibling in ('a', 'z'):
            (group / 'empty-pair' / sibling).mkdir(parents=True)
        write(group / 'busy-pair/a/.ignore', 'skip\n')
        write(group / 'busy-pair/a/skip')
        write(group / 'busy-pair/z/hit')

    queries = [
        (5, ['-t', 'f', '^(hit|skip)$']),
        (6, ['-I', '-t', 'f', '^(hit|skip)$']),
        (8, ['-t', 'd', '-t', 'e', '.']),
        (14, ['-t', 'd', '--exact-depth', '3', '.']),
        (5, ['-t', 'f', '-p', 'hit$']),
        (5, ['--show-errors', 'hit$']),
        (5, ['-L', 'hit$']),
    ]
    for count, opts in queries:
        args = ['-j4', '--max-buffer-time', '100000', '-0', *opts]
        ref, cand = (run_tool(tool, args, place, env) for tool in (ref_fd, candidate))
        records = ref.stdout.count(b'\0')
        if ref.returncode or ref.stderr or records != per * count:
            raise AssertionError(f'bad small directory reference for {args!r}, expected {per * count} records, '
                                 f'got {records}, exit {ref.returncode}, {ref.stderr!r}')
        if (ref.returncode, ref.stdout, ref.stderr) != (cand.returncode, cand.stdout, cand.stderr):
            raise AssertionError(f'small directory mismatch for {args!r}')
    return len(queries)


def check_single_descents(candidate, ref_fd, base, env):
    """One empty sibling, then a lone child leading to dense and sparse listings."""
    place = base / 'single-descents'
    write(place / '.ignore', 'ignored/\n')
    groups = 0
    for i in range(8):
        for width in (7, 8, 9):
            parent = place / f'parent-{i}' / f'group-{width}'
            (parent / 'alone' / ('e' * width)).mkdir(parents=True)
            write(parent / 'secret' / ('s' * width) / '.hit.dat')
            # Two successive listings each save exactly one descent.
            (parent / 'pair/free').mkdir(parents=True)
            (parent / 'pair/live/vacant').mkdir(parents=True)
            only = parent / 'pair/live/next' / ('n' * width)
            # Two one-letter directories and one file occupy 128 or
            # 136 packed bytes, on opposite sides of the lookup limit.
            for size in (88, 89):
                folder = only / f'pack-{size}'
                write(folder / ('x' * size))
                (folder / 'a').mkdir()
                for path in ('hit.dat', '.hit.dat', 'ignored/hit.dat'):
                    write(folder / 'b' / path)
            groups += 1

    cases = [
        (5, ['-t', 'd', '^(e+|free|vacant|a)$']),
        (5, ['-t', 'd', '-t', 'e', '.']),
        (2, ['-t', 'f', '-e', 'dat']),
        (5, ['-H', '-t', 'f', '-e', 'dat']),
        (7, ['-H', '-I', '-t', 'f', '-e', 'dat']),
        (1, ['-p', r'pack-89/b/hit\.dat$']),
    ]
    for count, opts in cases:
        args = ['-j4', '--max-buffer-time', '100000', '-0', *opts]
        ref, cand = (run_tool(tool, args, place, env) for tool in (ref_fd, candidate))
        if ref.returncode or ref.stderr or ref.stdout.count(b'\0') != count * groups:
            raise AssertionError(f'bad single descent reference for {args!r}, expected {count * groups} records')
        if (cand.returncode, cand.stdout, cand.stderr) != (ref.returncode, ref.stdout, ref.stderr):
            raise AssertionError(f'single descent mismatch for {args!r}')
    return len(cases)


def check_worker_lines(candidate, ref_fd, base, env):
    """Exercise the aggregate and per-worker sorting thresholds with the same flags."""
    place = base / 'worker-lines'
    roots = ['oak', 'maple', 'lime', 'birch', 'pine']
    passed = 0

    def compare(count, pattern, *options, delay='100000', status=0, paths=roots, jobs=4):
        nonlocal passed
        args = [f'-j{jobs}', '--max-buffer-time', delay, '--show-errors', *options, pattern, *paths]
        ref, cand = (run_tool(tool, args, place, env) for tool in (ref_fd, candidate))
        sep = b'\0' if '-0' in options else b'\n'
        for result in (ref, cand):
            if (result.returncode != status or result.stderr or result.stdout.count(sep) != count
                    or (result.stdout and not result.stdout.endswith(sep))):
                raise AssertionError(f'{result.args!r} expected {count} records and rc={status}, '
                                     f'got {result.stdout.count(sep)}, rc={result.returncode}, err={result.stderr[:160]!r}')
        # Above 1000 both four-worker walks stream in arbitrary order.
        # Split on the actual terminator so embedded newlines survive -0.
        if (ref.stdout != cand.stdout and
                (count <= 1000 or sorted(ref.stdout.split(sep)) != sorted(cand.stdout.split(sep)))):
            raise AssertionError(f'different output for {args!r} with {count} results')
        passed += 1

    # Different prefixes, lengths and alternatives require the local DFA
    # to learn transitions after each worker has opened its first directory.
    pattern = r'^(R|alpha|Ω|Z[0-9]+)-[0-9]+(-[a-z]+)?\.work$'
    for root in roots:
        write(place / root / '.ignore', 'R-9999.work\n')
        write(place / root / 'excluded/R-9999.work')
    for i in range(1001):
        prefix = ('R', 'alpha', 'Ω', f'Z{i % 37}')[i % 4]
        tail = '-' + 'w' * (i % 25) if i % 25 else ''
        leaf = place / roots[i % len(roots)] / f'part-{i % 13}'
        write(leaf / f'{prefix}-{i}{tail}.work')
        if i >= 998:
            compare(i + 1, pattern, '-t', 'f')
            compare(i + 1, pattern, '-0', '-t', 'f')
            compare(i + 1, pattern, '-t', 'f', '--max-results', str(i + 1))

    # Spread matches across short sibling jobs and the root. The sort
    # boundary applies to their total, even after workers split the tree.
    tree = place / 'batches'
    for i in range(32):
        for j in range(31):
            write(tree / f'd{i}/row-{j}.part')
    for n in range(1, 10):
        write(tree / f'root-{n}.part')
        if n >= 7:
            for jobs in (4, 8):
                for extra in ((), ('-0',)):
                    compare(32 * 31 + n, r'\.part$', '-t', 'f', *extra, paths=['batches'], jobs=jobs)

    # The first worker jobs share a partially visited parent. Inside
    # each job, directory records alternate with file records on either
    # side of word boundaries. Count all matches and compare their
    # actual bytes while fd still sorts the entire result.
    widths = (1, 7, 8, 9, 15, 16, 17, 31, 32, 33, 127)
    branch = place / 'handover'
    for k in range(11):
        group = branch / f'group-{k}'
        for width in widths:
            write(group / ('d' * width) / 'hit.keep')
            write(group / ('f' * width))
        write(group / '.ignore', 'ddddddd/\n')
    for jobs in (1, 4, 8):
        for opts, kept in (((), len(widths) - 1), (('-I',), len(widths))):
            compare(11 * kept, r'\.keep$', '-0', '-t', 'f', *opts, paths=['handover'], jobs=jobs)
            compare(11 * (kept + len(widths)), '.', '-t', 'f', *opts, paths=['handover'], jobs=jobs)

    # A single leaf crosses 1000 locally. Its paths fill multiple output
    # buffers and include a newline that must remain inside the NUL record.
    large = place / roots[0] / 'many\npaths'
    for i in range(1207):
        write(large / f'entry-{i}-{"x" * (72 + i % 87)}.data')
    for delay in ('0', '100000'):
        compare(1207, r'^entry-[0-9]+-x+\.data$', '-0', '-t', 'f', delay=delay)

    # A matching directory must be reached before its matching child,
    # so a real early stop has a unique answer even with four workers.
    write(place / roots[1] / 'gate/gate/file')
    compare(1, '^gate$', '-0', '-t', 'd', '--max-results', '1')
    compare(0, pattern, '--quiet')
    compare(0, '^absent$', '--quiet', status=1)

    # With no root operand, fd protects option-like names with ./.
    # Cross both prefix-copy limits, counting that protection and '/'.
    count = 0
    for size in (0, 63, 64, 65, 191, 192, 193):
        directory = place if not size else place / ('-' + 'p' * (size - 4))
        for name in ('a.record', '-b.record', 'y' * 24 + '.record', 'z' * 25 + '.record'):
            write(directory / name)
        write(directory / 'd.record' / 'leaf.record')
        count += 6
    compare(count, r'\.record$', '--strip-cwd-prefix', paths=(), jobs=1)
    compare(count, r'\.record$', '--strip-cwd-prefix', '-0', paths=())
    compare(count, r'\.record$', '--strip-cwd-prefix=never', paths=())
    return passed


def check_serial_output_blocks(candidate, ref_fd, base, env):
    """A directory can interrupt a batch even after a previous block was flushed."""
    place = base / 'serial-output'
    root = 'block-' + 'p' * 114
    count = 0
    # A 121-byte prefix selects the longer copy loop. Keep most names
    # short, crossing its 31-byte limit and descending among siblings.
    for i in range(1400):
        name = f'{i:04d}-row'
        if i % 43 == 14:
            write(place / root / name / 'child')
            count += 2
        else:
            if i % 97 in (0, 1):
                name = name.ljust(31 + i % 97, 'x')
            if i % 149 == 2:
                name += '\nmore'
            write(place / root / name)
            count += 1

    # Even the limited search exceeds two 64 KiB blocks. Compare the
    # serial traversal order exactly, including every NUL and child.
    cases = [('0', []), ('0', ['--max-results', '1100']), ('100000', [])]
    for delay, limit in cases:
        args = ['-j1', '-0', '--max-buffer-time', delay, *limit, '.', root]
        ref, cand = (run_tool(tool, args, place, env) for tool in (ref_fd, candidate))
        expected = 1100 if limit else count
        if (ref.returncode or ref.stderr or ref.stdout.count(b'\0') != expected
                or not ref.stdout.endswith(b'\0') or len(ref.stdout) <= 2 * 65536):
            raise AssertionError(f'invalid serial output reference for {args!r}')
        if (cand.returncode, cand.stdout, cand.stderr) != (ref.returncode, ref.stdout, ref.stderr):
            raise AssertionError(f'serial output mismatch for {args!r}, expected {expected} records')
    return len(cases)


def check_initial_transitions(candidate, ref_fd, base, env):
    """A first byte can settle one name while another needs more input."""
    place = base / 'first-step'
    roots = ['ash', 'pine', 'cedar', 'oak', 'birch']
    # Repeated prefixes warm the transition table. A directory rejected by
    # the pattern must still be visited for matching children.
    for root in roots:
        for folder in ['under', 'x', 'broad', 'again', 'warm']:
            for name in ['x', 'x.csv', 'x.md', 'be', 'bell.md', 'bad.md',
                         'a', 'bc', 'bcd', 'Ω', 'z', '.x', '\n', '\nx.md']:
                write(place / root / folder / name)
        write(place / root / '.ignore', 'bad.md\n!.x\n')
    passed = 0
    for workers in ('-j1', '-j4'):
        for flags in (['^(x|bell)'], ['-e', 'md', '^(x|bell)'], ['-t', 'd', '^(x|broad)$'],
                      ['-H', '.'], ['-I', '(?s).'], ['^x$'], ['^(a|bc$)'], ['-F', 'be'], ['-g', 'b*'],
                      ['-p', 'x'], ['--and', 'md$', '^(x|bell)'], ['-H', r'\b(x|bell)\b'],
                      # A miss on the first arm must still try the next one.
                      # A hit can still require a suffix or an end assertion.
                      ['-I', 'z|bell'], ['-I', 'x|be$'], ['-I', 'a|Ω'], ['-H', '[a-c]'],
                      ['-s', '[ab]c'], ['-I', '[^x]e'], ['-H', '-I', '(?-s).x'], ['-I', '(?m)^x'],
                      ['-H', '-t', 'd', r'^(x|a|broad|\.x)'], ['-H', '-t', 'f', r'^(\.|b|x)'],
                      ['-i', 'bEL'], ['-I', '--and', 'x|b', 'md$']):
            args = [workers, '-0', '--max-buffer-time', '100000', *flags, *roots]
            ref, cand = (run_tool(tool, args, place, env) for tool in (ref_fd, candidate))
            if ref.returncode or ref.stderr or not ref.stdout:
                raise AssertionError(f'invalid reference for {args!r} {ref.stderr!r}')
            if (cand.stdout, cand.stderr, cand.returncode) != (ref.stdout, ref.stderr, ref.returncode):
                raise AssertionError(f'initial transition mismatch for {args!r}')
            passed += 1
    return passed


def check_batch_transitions(candidate, ref_fd, base, env):
    """A cold transition late in a directory cannot erase an earlier match."""
    place = base / 'learn-edges'
    # A single broad root gives the workers a mix of empty, unmatched and
    # matching siblings. Keep the results below fd's sorting threshold.
    for n in range(17):
        leaf = place / ('group-' + str(n) + '-' + 'x' * (n * 3))
        leaf.mkdir(parents=True)
        if n % 4 == 0:
            continue
        for name in ('alpha.rs', 'also.txt', '.alpha.rs', 'alpine.rs', 'Ω.go', 'zzzzzzzzzz.rs'):
            write(leaf / name)
        if n % 4 == 1:
            write(leaf / 'a-123.rs')
            write(leaf / 'z-rare.rs')
    write(place / '.ignore', 'group-3-*/\n')
    write(place / 'group-2-xxxxxx/.ignore', 'alpha.rs\n')
    cases = (
        ['-t', 'f', '-e', 'rs', r'^(alpha|z-rare|a-[0-9]+)\.rs$'],
        ['-H', '-p', r'/group-[1-9]-x+/(\.alpha|z-rare)\.rs$'],
        ['--and', r'^(a|Ω)', r'\.(rs|go)$'],
        ['-p', '--and', '/group-', r'/(a-123|Ω)\.(rs|go)$'],
    )
    passed = 0

    def compare(args, empty=False):
        ref, cand = (run_tool(tool, ['-0', '--max-buffer-time', '100000', *args], place, env)
                     for tool in (ref_fd, candidate))
        if ref.returncode or ref.stderr or bool(ref.stdout) == empty:
            raise AssertionError(f'invalid batch reference for {args!r}: {ref!r}')
        if (cand.stdout, cand.stderr, cand.returncode) != (ref.stdout, ref.stderr, ref.returncode):
            raise AssertionError(f'batch mismatch for {args!r}: expected {ref!r}, got {cand!r}')

    for jobs in ('-j1', '-j4'):
        for flags in cases:
            compare([jobs, *flags])
            passed += 1
        compare([jobs, '-t', 'f', '-I', '-e', 'rs', r'^(never|other)\.rs$'], empty=True)
        passed += 1

    # Retry a cold transition between names excluded by type, suffix,
    # extension and ignore rules. Include both ASCII slices and names
    # that need Unicode marks, and hit end-of-name at word boundaries.
    roots = [f'cold-{k}' for k in range(5)]
    for k, root in enumerate(roots):
        directory = place / root
        write(directory / '.ignore', 'ignored.rs\n')
        for n in (7, 8, 9, 15, 16, 17, 31, 32, 33):
            base_name = chr(97 + k) * (n - 3)
            for name in (base_name + '.rs', base_name + '.rt', base_name + 'π.rs'):
                write(directory / name)
        write(directory / 'ignored.rs')
        write(directory / 'child.rs' / 'leaf.rs')
    for jobs in ('-j1', '-j4'):
        for query in (['-e', 'rs', r'^[a-e]+\.rs$'], [r'^\w+\.rs$'],
                      ['--and', r'^[a-e]+', r'π\.rs$'], ['-p', r'/child\.rs/leaf\.rs$']):
            compare([jobs, '-t', 'f', *query, *roots])
            passed += 1

    # The thirteenth byte from the end determines the answer. Enough
    # distinct suffixes fill the DFA, so learning must resume after a reset.
    rng = random.Random(1921)
    for _ in range(96):
        write(place / 'many-states' / ''.join(rng.choices('ab', k=80)))
    for jobs in ('-j1', '-j4'):
        compare([jobs, '-s', r'^[ab]*a[ab]{12}$'])
        passed += 1
    return passed


def check_full_path_prefixes(candidate, ref_fd, base, env):
    """A directory prefix includes its slash but never an end-of-input marker."""
    cwd = base / 'full-prefix'
    roots = ('././ash', './birch', 'elm', 'oak')
    for root in roots:
        write(cwd / root / '.ignore', 'ignored.rs\n!.one.rs\n')
        for folder in ('live', 'accept', 'Ω'):
            for name in ('one.rs', 'two.rs', 'ones.rs', 'one.go', '.one.rs', 'ignored.rs', 'βeta.rs'):
                write(cwd / root / folder / name)

    start = '^' + re.escape(str(cwd.resolve()))
    cases = (
        # The absolute subject must lose ././ while the displayed path keeps it.
        ('-j1', '-p', start + r'/ash/live/(one|two)\.rs$'),
        # Ending the prefix early would accept every file under live.
        ('-j4', '--full-path', r'/live/($|one\.rs$)'),
        # One prefix accepts, the others fail. Hidden, ignored and extension checks still apply.
        ('-j4', '-p', '-H', '-e', 'rs', start + '/elm/accept/'),
        # Negation can restore a hidden entry despite the default dotfile filter.
        ('-j1', '-p', start + '/elm/accept/'),
        ('-j4', '-p', start + '/elm/accept/'),
        ('-j1', '-p', '--and', '/live/', r'/one\.rs$'),
        ('-j4', '-p', '-a', r'/Ω/\bβ\w+\.rs$'),
        ('-j1', '--full-path', r'/Ω/βeta\.rs$'),
    )
    for case in cases:
        args = ['-0', '--max-buffer-time', '100000', *case, *roots]
        ref, cand = (run_tool(tool, args, cwd, env) for tool in (ref_fd, candidate))
        if ref.returncode or ref.stderr or not ref.stdout:
            raise AssertionError(f'invalid full-path reference for {args!r}: {ref!r}')
        if (cand.returncode, cand.stdout, cand.stderr) != (ref.returncode, ref.stdout, ref.stderr):
            raise AssertionError(f'full-path mismatch for {args!r}: expected {ref!r}, got {cand!r}')
    return len(cases)


def check_extension_lists(candidate, ref_fd, base, env):
    """A final byte can rule out an extension, but can never establish a match."""
    tree = base / 'extension-lists'
    for name in ('src/file.C', 'lib/file.h', 'lib/wrong.hhc', 'file.', 'file.c.more',
                 'other.TAR.GZ', 'file.longextension', 'file.ongextension', '.hidden.c',
                 'tiny.k', 'kelvin.K', 'ascii.S', 'long.ſ', 'both.Z', 'stray.:',
                 'dir.c/nested.h', 'ignored.c', 'file.0', 'file.p', 'file.?', 'file._'):
        write(tree / name)
    write(tree / '.ignore', 'ignored.c\n')
    write_odd(tree / os.fsdecode(b'odd.\xff'))
    # Siblings with no matching file may still have a matching descendant.
    # Include leaves where only case folding or a symlink can supply a hit.
    for i in range(9):
        child = tree / f'branch-{i}'
        write(child / 'mismatch.txt')
        if i % 3 == 1:
            write(child / 'below' / 'leaf.K')
        elif i % 3 == 2:
            (child / 'link.K').symlink_to('mismatch.txt')
    count = 0
    for suffixes in (('k',), ('C', 'h'), ('tar.gz', 'longextension'), ('k', 'S'),
                     ('K', 'ſ'), ('Z', '0', '?'), ('.', 'c', 'c')):
        flags = [part for suffix in suffixes for part in ('-e', suffix)]
        for options in ([], ['-H', '-L', '-t', 'f']):
            for jobs in ('1', '4'):
                args = ['-j', jobs, '--max-buffer-time', '100000', '-0', *options, *flags]
                ref, cand = (run_tool(tool, args, tree, env) for tool in (ref_fd, candidate))
                if (ref.returncode or not ref.stdout or
                        (cand.returncode, cand.stdout, cand.stderr) != (ref.returncode, ref.stdout, ref.stderr)):
                    raise AssertionError(f'extensions {args!r}: expected {ref!r}, got {cand!r}')
                count += 1
    for flags in (['-tl'], ['-tl', '-ek'], ['-td', '-d1'], ['-H', '-I', '-ek']):
        args = ['-j4', '--max-buffer-time', '100000', '-0', *flags]
        ref, cand = (run_tool(tool, args, tree, env) for tool in (ref_fd, candidate))
        if (ref.returncode or not ref.stdout or
                (cand.returncode, cand.stdout, cand.stderr) != (ref.returncode, ref.stdout, ref.stderr)):
            raise AssertionError(f'leaf filter {args!r}: expected {ref!r}, got {cand!r}')
        count += 1
    return count


def check_git_excludes(candidate, ref_fd, base):
    """Match fd's config token and fallback rules with an isolated HOME."""
    home, xdg, repo = (base / ('git-excludes-' + name) for name in ('home', 'xdg', 'repo'))
    (repo / '.git').mkdir(parents=True)
    for name in ('default', 'custom', 'visible'):
        write(repo / name)
    write(home / 'custom', 'custom\n')
    write(home / 'with spaces', 'custom\n')
    passed = 0

    def compare(text):
        nonlocal passed
        write(home / '.gitconfig', text)
        for workers in ('-j1', '-j4'):
            args = [workers, '--max-buffer-time', '100000']
            ref, got = (run_tool(t, args, repo, env) for t in (ref_fd, candidate))
            if (ref.returncode or ref.stderr or b'visible\n' not in ref.stdout or
                    (got.returncode, got.stdout, got.stderr) != (ref.returncode, ref.stdout, ref.stderr)):
                raise AssertionError(f'git excludes {text!r}, {args!r}: {ref!r}, {got!r}')
            passed += 1

    for config in (xdg, home / '.config'):
        env = make_env(home)
        env['GIT_CONFIG_SYSTEM'] = str(home / 'unused')
        if config == xdg:
            env['XDG_CONFIG_HOME'] = str(xdg)
        else:
            del env['XDG_CONFIG_HOME']
        write(config / 'git/ignore', 'default\n')
        for text in ('[user]\nname = Test\n', '[core]\nexcludesFile =\n',
                     '[core]\nexcludesFile = ""\n', '\ufeff[core]\nexcludesFile = ""',
                     '[core]\nexcludesFile = "" ""\n', '[core]\nexcludesFile = " " ',
                     '[core]\nexcludesFileBackup = ~/custom\n',
                     '[core]\nexcludesFile = "~/with spaces"\n',
                     '[core]\nexcludesFile = ~/custom # comment\n',
                     '\ufeff[core]\r\n EXCLUDESFILE = " ~/custom "  \r\n',
                     '[core]\nexcludesFile =\nexcludesFile=~/custom\n',
                     '[core]\nexcludesFile =\n  ~/custom\n'):
            compare(text)
        write(config / 'git/config', '[core]\nexcludesFile = ~/custom\n')
        compare('[core]\nexcludesFile = ""\n')
        compare('[core]\nexcludesFile =\n')
    if os.name != 'nt':
        # fd expands embedded tildes too. A literal path must not win.
        write(repo / 'x~y~z', 'default\n')
        write(repo / f'x{home}y{home}z', 'custom\n')
        compare('[core]\nexcludesFile = x~y~z\n')
        write(repo / '"', 'custom\n')
        compare('[core]\nexcludesFile = ""\n')
    return passed


def check_nested_rules(candidate, ref_fd, base, env):
    """Sibling directories have the same rule names but different contents."""
    cwd = base / 'nested-rules'
    # Four waiting roots let -j4 start all workers before loading any of their rules.
    sides = ('left', 'right', 'north', 'south')
    for side, other in zip(sides, sides[1:] + sides[:1]):
        repo = cwd / 'tree' / side / 'repo'
        for rule, kind in (('.git/info/exclude', 'exclude'), ('.gitignore', 'git'),
                           ('.fdignore', 'fd'), ('.ignore', 'plain')):
            write(repo / rule, f'{side}-{kind}.txt\n')
            for prefix in (side, other):
                write(repo / 'deep' / f'{prefix}-{kind}.txt')
        write(repo / 'more-rules', 'via-link.txt\n')
        (repo / 'deep/.ignore').symlink_to('../more-rules')
        write(repo / 'deep/via-link.txt')
    (cwd / 'alias').symlink_to('tree/left', target_is_directory=True)

    # Empty rule files keep both inherited lists. A nested repository
    # drops outer Git rules even if its own exclude file is missing.
    admin = cwd / 'admin'
    write(admin / 'worktrees/wt/commondir', '../..\n')
    write(admin / 'info/exclude', 'linked.txt\n')
    # With a ././ prefix, fd no longer applies the anchored /sub/local.txt rule.
    roots = [f'repos/{side}' for side in sides]
    for root in roots:
        outer = cwd / root
        (outer / '.git').mkdir(parents=True)
        write(outer / '.gitignore', 'outer.txt\n')
        write(outer / '.ignore', '/sub/local.txt\nplain.txt\n')
        inner = outer / 'sub'
        write(inner / '.fdignore', '')
        write(inner / '.ignore', '# no rules\n')
        for name in ('outer.txt', 'plain.txt', 'local.txt', 'linked.txt', 'visible.txt'):
            write(inner / name)
    (cwd / 'repos/right/sub/.git').mkdir()
    write(cwd / 'repos/north/sub/.git', f'gitdir: {admin}/worktrees/wt\n')
    (cwd / 'repos/south/sub/.git').symlink_to('../../north/sub/.git')

    passed = 0
    for j in ('-j1', '-j4'):
        for paths in (['.', 'tree'], ['.', *(f'tree/{s}' for s in sides)],
                      ['--base-directory', 'tree', '.', *sides],
                      ['.', *roots], ['.', *(f'././{root}' for root in roots)],
                      ['-L', '.', 'alias'], ['--no-require-git', '.', 'tree'], ['-I', '.', 'tree']):
            args = [j, '--max-buffer-time', '100000', '--show-errors', '-0', '-e', 'txt', *paths]
            ref, cand = (run_tool(tool, args, cwd, env) for tool in (ref_fd, candidate))
            if (ref.returncode or ref.stderr or not ref.stdout or
                    (ref.returncode, ref.stdout, ref.stderr) != (cand.returncode, cand.stdout, cand.stderr)):
                raise AssertionError(f'nested rules {args!r}: expected {ref!r}, got {cand!r}')
            passed += 1
    return passed


def check_parent_handoff(candidate, ref_fd, base, env):
    # The last local sibling may close its parent as soon as it opens.
    # Interleave long chains with branches that still have unread siblings.
    # Each branch must retain its own ignore rules and descriptor.
    cwd = base / 'handoff'
    chains = [f'chain-{i}' for i in range(6)]
    for root in chains:
        cursor = cwd / root
        for depth in range(6):
            write(cursor / 'left/leaf.txt')
            write(cursor / 'right/leaf.txt')
            write(cursor / '.ignore', 'left/\n' if depth % 2 else 'right/\n')
            cursor /= 'next'
        write(cursor / 'bottom.txt')
    # Both short and long single children appear among non-directory
    # results. Their siblings must keep the correct prefix and rule list.
    for root in chains:
        cursor = cwd / root / 'single'
        write(cursor / '.ignore', '*.skip\n')
        for depth, width in enumerate((1, 175, 8, 17, 32)):
            for name in ('first.txt', 'second.txt', 'discard.skip', 'other.bin'):
                write(cursor / name)
            cursor /= chr(97 + depth) * width
        write(cursor / 'bottom.txt')
        write(cursor / 'discard.skip')
    passed = 0
    for workers in ('-j1', '-j4', '-j8'):
        for options in ([], ['-I'], ['-L']):
            args = [workers, '--max-buffer-time', '100000', '--show-errors', *options, '-t', 'f', '.', *chains]
            ref, cand = (run_tool(tool, args, cwd, env) for tool in (ref_fd, candidate))
            if (ref.returncode or ref.stderr or not ref.stdout or
                    (ref.returncode, ref.stdout, ref.stderr) != (cand.returncode, cand.stdout, cand.stderr)):
                raise AssertionError(f'parent handoff {args!r}: expected {ref!r}, got {cand!r}')
            passed += 1
    return passed


def check_inherited_masks(candidate, ref_fd, base, env):
    """Add rules twice below a repository, with and without a change of repository."""
    cwd = base / 'inherited-masks'
    admin = cwd / 'admin'
    write(admin / 'worktrees/wt/commondir', '../..\n')
    write(admin / 'info/exclude', '*.wt\n')
    roots = ['ordinary', 'general', 'nested', 'linked']
    for root in roots:
        outer = cwd / root
        # 'lc' occupies bucket 63 in both tables. Only the Git rule
        # should disappear on crossing into another repository.
        write(outer / '.ignore', 'lc*\n/mid/leaf/pinned.key\n')
        write(outer / '.gitignore', '*.lc\n')
        write(outer / '.git/info/exclude', '*.gx\n')
        mid = outer / 'mid'
        write(mid / '.ignore', 'zz*\n!lc-keep\n' + ('*m?d*\n' if root == 'general' else ''))
        write(mid / '.gitignore', '*.rd\n')
        if root == 'nested':
            write(mid / '.git/info/exclude', '*.ns\n')
        elif root == 'linked':
            write(mid / '.git', f'gitdir: {admin}/worktrees/wt\n')
        write(mid / 'leaftail')
        leaf = mid / 'leaf'
        write(leaf / '.fdignore', '*.du\n!save*\n')
        for name in ('lc-hide', 'lc-keep', 'zz-hide', 'report.lc', 'outer.gx', 'nested.ns', 'linked.wt',
                     'drop.rd', 'save.rd', 'local.du', 'middle', 'pinned.key', 'below/pinned.key', 'visible'):
            write(leaf / name)

    passed = 0
    for jobs in ('-j1', '-j4'):
        # In the enclosing root -E sees just 'tail' in 'leaftail'. Test
        # both the common suffix and a prefix different from 'le'.
        # The split list is inherited by leaf, which adds its own block.
        for paths in (['.', *roots], ['--no-ignore-vcs', '.', *roots],
                      ['-E', '/tail', '.', 'ordinary/mid/leaf', *roots],
                      ['-E', '/ta*', '.', 'ordinary/mid/leaf', *roots]):
            args = [jobs, '--max-buffer-time', '100000', '--show-errors', '-0', *paths]
            ref, cand = (run_tool(tool, args, cwd, env) for tool in (ref_fd, candidate))
            if (ref.returncode or ref.stderr or not ref.stdout or
                    (cand.returncode, cand.stdout, cand.stderr) != (ref.returncode, ref.stdout, ref.stderr)):
                raise AssertionError(f'inherited masks {args!r}: expected {ref!r}, got {cand!r}')
            passed += 1
    return passed


def check_child_path_limit(candidate, ref_fd, base, env):
    """The walker may add a slash for display, but the lookup must still fit."""
    cwd = base / 'child-path-limit'
    cwd.mkdir()
    # Each child path, counted from cwd, occupies PATH_MAX - 1 bytes.
    # Create it one component at a time so the temporary path doesn't count.
    limit = os.pathconf(cwd, 'PC_PATH_MAX')
    count = (limit + 199) // 200
    span, extra = divmod(limit - 1 - len('top/tree/a'), count)
    chain = ['top', 'tree', *('n' * (span - 1 + (i < extra)) for i in range(count))]
    parent = os.open(cwd, os.O_RDONLY)
    try:
        for name in chain:
            os.mkdir(name, dir_fd=parent)
            child = os.open(name, os.O_RDONLY, dir_fd=parent)
            os.close(parent)
            parent = child
        for name in 'abcd':
            os.mkdir(name, dir_fd=parent)
            os.close(os.open(name + '/match', os.O_WRONLY | os.O_CREAT, dir_fd=parent))
    finally:
        os.close(parent)

    # Four waiting siblings trigger worker startup. A full-path open must
    # omit the generated slash. A base directory must not consume space in
    # paths relative to it, and can itself reach the same limit.
    root = '/'.join(chain + ['a'])
    passed = 0
    for workers in ('-j1', '-j4'):
        for start, paths, count in ((cwd, ['.', 'top/tree'], 4), (cwd, ['.', root], 1),
                                    (cwd, ['--base-directory', 'top', '.', 'tree'], 4),
                                    (base, ['--base-directory', cwd.name, '.', 'top/tree'], 4),
                                    (base, ['--base-directory', cwd.name, '.', root], 1),
                                    (cwd, ['--base-directory', root, '.', '../a'], 1)):
            args = [workers, '--max-buffer-time', '100000', '--show-errors', '-0', '-I', '-t', 'f', *paths]
            ref, cand = (run_tool(tool, args, start, env) for tool in (ref_fd, candidate))
            if (ref.returncode or ref.stderr or ref.stdout.count(b'/match\0') != count or
                    (cand.returncode, cand.stdout, cand.stderr) != (ref.returncode, ref.stdout, ref.stderr)):
                raise AssertionError(f'child path limit {workers} {paths[0]} {paths[-1][-20:]}: '
                                     f'fd rc={ref.returncode} {len(ref.stdout)} bytes {ref.stderr[-100:]!r}, '
                                     f'ffd rc={cand.returncode} {len(cand.stdout)} bytes {cand.stderr[-100:]!r}')
            passed += 1
        # Darwin cannot resolve "." when the absolute path of the new
        # current directory exceeds PATH_MAX. A named root above still works.
        args = [workers, '--base-directory', root, '-I', '-0', '.', '.']
        ref, cand = (run_tool(tool, args, cwd, env) for tool in (ref_fd, candidate))
        if ((ref.returncode, ref.stdout, ref.stderr) != (cand.returncode, cand.stdout, cand.stderr)
                or ref.returncode != int(platform.system() == 'Darwin')):
            raise AssertionError(f'base path limit {workers}: expected {ref!r}, got {cand!r}')
        passed += 1
    return passed


def check_rule_roots(candidate, ref_fd, base):
    """Check raw output on small result sets, including threaded searches."""
    home = base / 'rule-home'
    home.mkdir()
    env = make_env(home)
    passed = check_sibling_rules(candidate, ref_fd, base, env)
    with tempfile.TemporaryDirectory(dir=base) as scratch:
        passed += check_linked_excludes(candidate, ref_fd, Path(scratch), env)
        passed += check_discovered_rules(candidate, ref_fd, Path(scratch))
    passed += check_extension_lists(candidate, ref_fd, base, env)
    passed += check_size_batches(candidate, ref_fd, base, env)
    passed += check_empty_siblings(candidate, ref_fd, base, env)
    passed += check_small_siblings(candidate, ref_fd, base, env)
    passed += check_single_descents(candidate, ref_fd, base, env)
    passed += check_worker_lines(candidate, ref_fd, base, env)
    passed += check_serial_output_blocks(candidate, ref_fd, base, env)
    passed += check_initial_transitions(candidate, ref_fd, base, env)
    passed += check_batch_transitions(candidate, ref_fd, base, env)
    passed += check_full_path_prefixes(candidate, ref_fd, base, env)
    passed += check_rule_transitions(candidate, ref_fd, base, env)
    passed += check_git_excludes(candidate, ref_fd, base)
    passed += check_nested_rules(candidate, ref_fd, base, env)
    passed += check_parent_handoff(candidate, ref_fd, base, env)
    passed += check_inherited_masks(candidate, ref_fd, base, env)
    passed += check_child_path_limit(candidate, ref_fd, base, env)

    def compare(args):
        nonlocal passed
        ref = run_tool(ref_fd, args, buckets, env)
        cand = run_tool(candidate, args, buckets, env)
        if ref.returncode or not ref.stdout or cand.returncode or cand.stdout != ref.stdout:
            raise AssertionError(f'rule roots {args}: expected {ref.stdout!r}, got {cand.stdout!r}')
        passed += 1

    # 'lc' hashes to bucket 63, the final prefix bucket. Verify the
    # complete, ordered output including a later exception to that rule.
    buckets = base / 'buckets'
    for name in ('lcov.info', 'sub/lcov.info', 'sub/lc-keep', 'sub/other', 'l', 'report.lc'):
        write(buckets / name)
    write(buckets / '.ignore', 'lc*\n!lc-keep\n')
    for options in ([], ['-I', '-E', 'lc*'], ['-I', '-E', '*lc'], ['-E', '*lc']):
        for workers in ('-j1', '-j4'):
            compare([workers, *options, '.'])

    # Enough search roots to fork before opening any of them. Split the
    # uneven queue with fewer workers than roots and at the cap. A hidden
    # directory can be included by a rule even if its own name fails -e.
    roots = [f'root-{i}' for i in range(13)]
    for i, root in enumerate(roots):
        directory = buckets / root
        write(directory / '.ignore', '!.keep/\n*.log\n' + ('!ok.log\n' if i % 2 else ''))
        for name in ('.keep/match.txt', '.skip/no.txt', 'sub/ok.log', 'sub/z.log', 'sub/ok.txt'):
            write(directory / name)
    for options in ([], ['-e', 'txt'], ['-t', 'd'], ['--min-depth', '2', '-e', 'log']):
        for workers in ('-j1', '-j4', '-j16'):
            compare([workers, '--max-buffer-time', '100000', *options, 'match|ok|sub', *roots])
    # Reading one parent first lets the walker start an extra worker
    # without a queue of its own. It should wake on donation or completion.
    compare(['-j16', '--max-buffer-time', '100000', '-e', 'txt', 'match|ok'])

    # An extension match can still be hidden or of the wrong type. A
    # directory without eligible lines can still have matching descendants.
    # Four child directories also exercise the shared path for -j4.
    for name in ('left/empty.bin', 'right/other.bin', '.first.txt', 'dir.txt/other', 'dir.bin/sub/unseen', 'a.bin', 'tail.TXT',
                 'dir.bin/sub/élève.txt', 'dir.bin/sub/file.longextension', 'dir.bin/sub/a.Å'):
        write(buckets / 'ends' / name)
    for workers in ('-j1', '-j4'):
        for options in (['-e', 'txt', ''], ['-e', 'txt', '-t', 'd', ''],
                        ['-e', 'txt', '-t', 'f', 'tail|élève'], ['-e', 'longextension', '-e', 'å', 'file|a']):
            compare([workers, '--max-buffer-time', '100000', *options, 'ends'])

    # The last exception has no newline. It can finish just before a read
    # boundary, at it or on the next read. Reuse the arena across siblings
    # with empty and nonempty rule blocks and uneven work to share.
    tail = b'*.tmp\n!keep.tmp'
    for idx, size in enumerate((0, 17, 8191, 8192, 8193, 16384, 16387)):
        directory = buckets / 'blocks' / str(size)
        data = b'#' + b'x' * (size - len(tail) - 2) + b'\n' + tail if size else b''
        write(directory / '.ignore', data)
        for j in range(1 + idx * idx):
            for name in ('keep.tmp', 'drop.tmp', 'plain'):
                write(directory / str(j) / name)
    for workers in ('-j1', '-j4'):
        compare([workers, '--max-buffer-time', '100000', '-t', 'f', '.', 'blocks'])

    # Mix relative roots with and without ./, each entering a repository
    # under a directory with its own rules. Global patterns are relative
    # to the working directory in both argument orders.
    write(home / 'git/ignore', '/alpha/sub/hide\n/beta/sub/hide\n')
    for root in ('alpha', 'beta'):
        write(buckets / root / '.ignore', 'something-else\n')
        write(buckets / root / 'sub/.git/HEAD')
        for name in ('show', 'hide'):
            write(buckets / root / 'sub' / name)
    for paths in (['./alpha', 'beta'], ['beta', './alpha']):
        for workers in ('-j1', '-j4'):
            compare([workers, '-t', 'f', 'show|hide', *paths, *roots])

    # An inherited prefix, a local suffix and an exception in a third
    # block. 'kh' and 'lc' collide at slot 63. A one-byte rule has no
    # prefix or suffix key and must still be considered in its subtree.
    inner = buckets / 'masks' / 'inner'
    write(buckets / 'masks/.ignore', '*.zz\ncache/\n')
    write(inner / '.fdignore', '!keep.zz\n!.keep/\n')
    write(inner / 'general/.ignore', '?\n!z\n')
    for name in ('lc-skip', 'kh-show', 'keep.zz', 'skip.zz', 'x', 'general/x', 'general/z',
                 'cache/item', 'general/skip.zz', '.keep/hit', '.skip/not-visible'):
        write(inner / name)
    for workers in ('-j1', '-j4'):
        for options in ([], ['-H'], ['-E', '*kh*'], ['-t', 'f', '-e', 'zz']):
            compare([workers, '--max-buffer-time', '100000', *options, '.', 'masks'])

    # A directory containing only a hidden, ignored or dangling entry
    # is nonempty. Only the exact names "." and ".." are special.
    probe = buckets / 'empty-probe'
    write(probe / '.ignore', '*.skip\n')
    (probe / 'empty').mkdir()
    for name in ('dot/.a', 'dots/...', 'hidden/..more', 'ignored/only.skip', 'regular/é'):
        write(probe / name)
    (probe / 'link').mkdir()
    (probe / 'link/dangling').symlink_to('missing')
    (probe / 'alias').symlink_to('empty', target_is_directory=True)
    # An empty directory remains a result. Nonempty and name-filtered
    # parents must still be searched, even through a followed link.
    for name in ('parent/leaf', 'parent/.hidden/leaf', 'parent/ignored.skip/leaf', 'other/inner/leaf'):
        (probe / name).mkdir(parents=True)
    write(probe / 'parent/zero', b'')
    (probe / 'via-parent').symlink_to('parent', target_is_directory=True)
    for workers in ('-j1', '-j4'):
        for options in ([], ['-H', '-I'], ['-L'], ['-d', '1']):
            compare([workers, '--max-buffer-time', '100000', '-0', '-t', 'e', '-t', 'd', *options, '.', 'empty-probe'])
        common = [workers, '--max-buffer-time', '100000', '-0']
        for options in (['-t', 'e'], ['-t', 'e', '-t', 'f'], ['-t', 'd', '-t', 'f', '-t', 'e'],
                        ['-t', 'd', '-t', 'f', '--one-file-system'], ['-t', 'e', '-L', '--one-file-system']):
            compare([*common, *options, '.', 'empty-probe'])
        compare([*common, '-H', '-I', '-L', '-t', 'e', '-t', 'd', '^leaf$', 'empty-probe'])
        compare([*common, '--one-file-system', '-t', 'e', '.', 'empty-probe/via-parent', 'empty-probe/other'])

        # Validating a supplied root is independent of recording its device.
        # Include both all-invalid and mixed lists, with one diagnostic per bad root.
        for flags in ([], ['--one-file-system']):
            for paths in (['missing-root'], ['empty-probe/parent/zero', 'empty-probe/other']):
                args = [*common, *flags, '--show-errors', '.', *paths]
                ref, cand = (run_tool(tool, args, buckets, env) for tool in (ref_fd, candidate))
                if (not ref.stderr or (cand.returncode, cand.stdout, cand.stderr) !=
                        (ref.returncode, ref.stdout, ref.stderr)):
                    raise AssertionError(f'root validation {args!r}: expected {ref!r}, got {cand!r}')
                passed += 1

    # Backtracking after a star must still try overlapping starts.
    # A pending end assertion or a word boundary cannot be skipped.
    for name in ('aaab', 'aaabz', 'baaab', 'abaaba', 'bar', 'barrel', 'zoo', 'log~', 'a~b'):
        write(buckets / 'patterns' / name)
    for options in (['-E', '*aab'], ['-E', '*aba*ba'], ['-E', '*~'], ['-E', '*a[ab]?']):
        compare(['-j1', *options, '.', 'patterns'])
    for pattern in (r'(aab|bar)$', r'^(bar|zoo)\b', r'(a+|b)z', r'b|aba', r'^a?$|^z'):
        compare(['-j4', pattern, 'patterns'])

    # One root warms both patterns and loads two levels of rules before
    # nine differently sized directory records split into four batches.
    # Workers reuse alpha transitions and learn gamma in private.
    root = buckets / 'seeds'
    write(root / '.ignore', 'drop-1.rs\n')
    write(root / 'alpha-37.rs')
    write(root / 'branch/.ignore', 'drop-2.rs\n')
    write(root / 'branch/beta-42.rs')
    for i in range(9):
        child = root / 'branch' / ('node' + 'x' * (8 * i))
        for name in ('alpha-37.rs', f'gamma-{i}.rs', 'drop-1.rs', 'drop-2.rs', 'gamma-99.rs', 'gamma-x.rs'):
            write(child / name)
    for workers in ('-j1', '-j4'):
        compare([workers, '--max-buffer-time', '100000', '-0', '-t', 'f', '-E', 'gamma-99.rs',
                 '--and', r'\b[0-9]{1,2}\.rs$', '^(alpha|beta|gamma|drop)-', 'seeds'])
    return passed


def run_option_suite(candidate, ref_fd, base):
    """Compare stdout and exit status on a tree of awkward cases; returns how many agreed."""
    work = base / 'up' / 'work'
    home = base / 'config'
    work.mkdir(parents=True)
    build_ignore_fixtures(work, home)
    build_filter_fixtures(work)
    env = make_env(home)
    passed = 0

    def agree(label, place, args, more={}):
        ref = run_tool(ref_fd, args, work / place, {**env, **more})
        cand = run_tool(candidate, args, work / place, {**env, **more})
        where = f'{label}: {args!r} in {place}'
        if (cand.returncode, bool(cand.stderr)) != (ref.returncode, bool(ref.stderr)):
            raise AssertionError(f'{where}: expected rc={ref.returncode}, err={ref.stderr!r}; got rc={cand.returncode}, err={cand.stderr!r}')
        end = b'\0' if b'\0' in ref.stdout else b'\n'
        if sorted(cand.stdout.split(end)) != sorted(ref.stdout.split(end)):
            missing = set(ref.stdout.split(end)) - set(cand.stdout.split(end))
            extra = set(cand.stdout.split(end)) - set(ref.stdout.split(end))
            raise AssertionError(f'{where}: missing={sorted(missing)[:8]!r} extra={sorted(extra)[:8]!r}')
        return ref

    passed += check_rule_roots(candidate, ref_fd, base)

    # Text that is not UTF-8 is an error, except in paths.
    for args in (['a?'], ['-F', '?'], ['-g', '?a'], ['--and', '?', 'a'], ['-e', '?'], ['-ea?'], ['--extension=?'], ['-E', '?'], ['--exclude=?'],
                 ['--ignore-contain', '?'], ['-e', '?', '--help'], ['-t', '?'], ['--changed-within', '?'], ['--path-separator', '?', 'a'],
                 ['.', '?'], ['a', 'sub', '?'], ['--search-path', '?'], ['--base-directory', '?'], ['--ignore-file', '?'], ['-?'], ['--?'], ['--', '?'], ['-e', '\u65e5?']):
        agree('not UTF-8', '.', [a.replace('?', '\udcff') for a in args])
        passed += 1

    for label, place, args in option_cases():
        agree(label, place, args)
        passed += 1
    for args in bad_cases():
        ref = agree('bad command line', '.', args)
        if ref.returncode == 0:
            raise RuntimeError(f'reference fd accepts {args!r}')
        passed += 1
    if version_of(ref_fd) >= (10, 5, 2):
        for args in SINCE_10_5_2:
            agree('fd 10.5.2', '.', args)
            passed += 1
    else:
        print(f'test_ffd: skipped {len(SINCE_10_5_2)} checks of what fd 10.5.2 added; {ref_fd} is older')

    # An ignore file that can only be read once.
    ends = [subprocess.run([str(x), '-u', '--ignore-file', '/dev/stdin'], cwd=work, env=env, input=b'*.txt\nsub\n', capture_output=True, timeout=30) for x in (ref_fd, candidate)]
    if (ends[0].returncode, sorted(ends[0].stdout.split(b'\n'))) != (ends[1].returncode, sorted(ends[1].stdout.split(b'\n'))):
        raise AssertionError('--ignore-file /dev/stdin: another list than that of fd')
    passed += 1

    passed += zone_suite(agree, base)
    passed += case_suite(agree, work)

    # Output that cannot be written: a full disk is an error, a closed descriptor is not.
    if os.path.exists('/dev/full'):
        for args in ([], ['-1'], ['-u', '.', 'many'], ['-q'], ['nothing_here']):
            for redirect in ('> /dev/full', '>&-'):
                ends = [subprocess.run(['sh', '-c', f'exec "$0" "$@" {redirect}', str(tool), *args], cwd=work, env=env, stderr=subprocess.PIPE) for tool in (ref_fd, candidate)]
                if (ends[0].returncode, ends[0].stderr) != (ends[1].returncode, ends[1].stderr):
                    raise AssertionError(f'{args!r} {redirect}: {ends!r}')
                passed += 1

    # Nobody reads: that is no error to talk about, but one for the exit status.
    for args in ([], ['-j1'], ['-j4', '-u'], ['-u', '.', 'many'], ['-j1', '-u', '.', 'many'], ['-u', '--color=always', '.', 'many'], ['-q'], ['-1'], ['nothing_here'], ['-X', 'echo'], ['-j1', '-d1', '-x', 'echo'], ['-j3', '-d1', '-x', 'echo'], ['-l']):
        ends = []
        for tool in (ref_fd, candidate):
            reader, writer = os.pipe()
            os.close(reader)
            done = subprocess.run([str(tool), *args], cwd=work, env=env, stdin=subprocess.DEVNULL, stdout=writer, stderr=subprocess.PIPE, timeout=60)
            os.close(writer)
            ends.append((done.returncode, done.stderr))
        if ends[0] != ends[1]:
            raise AssertionError(f'{args!r} to a closed pipe: {ends!r}')
        passed += 1

    # Search paths are looked at before patterns. The names of files in messages can be read.
    odd = base / 'odd'
    odd.mkdir()
    for name in (b'tab\there', b'new\nline', b'\x01\x1b[1m\x7f', 'soft\u00adhy\u200bphen\ufeff'.encode(), 'caf\u00e9\u202e'.encode(), '\U000e0041'.encode(), b'not\xffutf\xe2\x82', b'plain'):
        try:
            os.symlink(name, os.path.join(os.fsencode(odd), name))
        except OSError:
            pass    # macOS only allows names in UTF-8
    recent = version_of(ref_fd) >= (10, 5, 2)    # before that, some messages read differently
    checks = [(work, ['^\\.', 'missing']), (work, ['^\\.', 'missing', 'sub']), (work, ['(', 'missing']), (work, ['a/b', 'missing'])]
    newer = [(odd, ['-L', '-u']), (odd, ['-L', '-u', '.', str(odd)])] + [(work, ['--ignore-file', x, '-d1']) for x in ('missing', 'sizes', 'sizes/', 'links/self', 'sizes/s1/x')]
    for place, args in checks + (newer if recent else []):
        ends = [run_tool(x, [*args, '--show-errors'], place, env) for x in (ref_fd, candidate)]
        ref, cand = [(x.returncode, x.stdout, sorted(x.stderr.splitlines()) if recent else x.stderr.count(b'[fd error]')) for x in ends]
        if ref != cand:
            raise AssertionError(f'messages of {args!r}: expected {ref!r}, got {cand!r}')
        passed += 1

    # With a long deadline, up to 1000 results come out in the same sorted order.
    for args in ([], ['-u', '-E', 'm*', '-E', 'case*'], ['-a', '-E', 'm*', '-E', 'case*'], ['-u', '.', 'order', 'sizes'], ['-0', '-u', '.', 'order'], ['-u', '-d', '3', '-E', 'm*', '-E', 'case*', '--', '.', '..', './odd', '-dd', ',dir', '.-dir', '..dir', '../work/odd'],
                 ['-u', '.', './././order', 'order/../sizes/.', './/..//work/./odd/', 'dirs/./', '././none', './stars//.'], ['-u', '.', '/etc/../bin/./', './order', '//bin/.//', '-d1', '-E', 'm*']):
        wait = ['--max-buffer-time', '100000', *args]
        ref = run_tool(ref_fd, wait, work, env)
        cand = run_tool(candidate, wait, work, env)
        if ref.stdout.count(b'\n') < 1000 and cand.stdout != ref.stdout:
            raise AssertionError(f'order of {args!r}: expected={ref.stdout!r}\ngot     ={cand.stdout!r}')
        passed += 1
    return passed


def build_thread_tree(top, seed, count):
    """A tree of about `count` directories with ignore files, links, loops and odd names all over it."""
    draw = random.Random(seed)
    names = ['a', 'b', 'go', 'src', 'build', 'target', 'x.go', 'lib.rs', '.hid', 'node_modules', 'caf\u00e9', 'A b', '-dash', 't.TXT', 'log', 'z~', '.git', '.cfg',
             'm.c', 'n1', 'n2', 'n3', 'deep', 'doc.md', 'n.\u00c9T\u00c9', 'n.\u00e9t\u00e9', 'k.K', 'k.\u212a', 's.SS', 's.\u017fs', 'long' * 40, 'end.']
    rules = ['*.go', 'build', '/target', 'target/', '!lib.rs', 'src/', '**/log', 'a/b', '*.rs', '!*.go', 'log*', 'n[12]', '!n1', '/a', 'deep/**', '*~', '.hid', 'doc.md', '!build/']
    left = [count]
    longest = os.pathconf(top, 'PC_PATH_MAX') - 200    # of a path with room for a name in it

    def some_rules():
        return ''.join(draw.choice(rules) + '\n' for _ in range(draw.randint(1, 3)))

    def fill(place, depth):
        chosen = draw.sample(names, draw.randint(2, 14 if depth < 4 else 7)) + [f'f{draw.randint(0, 99)}' for _ in range(draw.randint(0, 5))]
        for name in dict.fromkeys(chosen):
            path = place / name
            kind = draw.random()
            if os.path.lexists(path):
                continue    # where file names that only differ in case are the same
            if name == '.git':
                (path / 'info').mkdir(parents=True)
                (path / 'info' / 'exclude').write_text(some_rules())
            elif kind < .5 and left[0] > 0 and depth < 14 and len(os.fsencode(path)) < longest:
                left[0] -= 1
                path.mkdir()
                fill(path, depth + 1)
            elif kind < .57:
                path.symlink_to(draw.choice(['..', '.', 'missing', '../..', 'a', 'log']))
            else:
                path.write_text('x' * draw.choice([0, 0, 1, 2000]))
                if draw.random() < .1:
                    path.chmod(0o755)
        for name in ('.gitignore', '.ignore', '.fdignore'):
            if draw.random() < .1:
                (place / name).write_text(some_rules())

    for number in range(10000):
        if left[0] <= 0:
            break
        place = top / f'top{number}'
        place.mkdir()
        left[0] -= 1
        fill(place, 1)


# Where a search begins, for a user who may not look into y and w/shut, nor read the file `ignore`.
ROOT_CASES = [
    ['.', 'y'], ['.', 'y/'], ['.', './y//'], ['.', 'y/.'], ['.', 'ly/'], ['-a', '.', 'y/'], ['-C', 'y'], ['-C', 'y', '.', '.'], ['-C', 'y', '.', './', '../y/'],
    ['-C', 'w/shut'], ['-C', 'nope'], ['-C', 'y/a'], ['-L'], ['-L', '.', '.'], ['-L', '.', 'w'], ['-L', '.', 'w/'], ['-L', '.', './w//'], ['-L', '-a', '.', 'w/'],
    ['-L', '-C', 'w'], ['-L', '-C', 'w/', '.', '../w/'], ['--ignore-file', 'ignore'], ['--ignore-file', 'y'], ['--ignore-file', 'w/shut/x', '--ignore-file', 'nope'],
]


def thread_suite(candidate, ref_fd, base):
    """Compare lines, messages and exit code of every thread count with fd -j1; returns how many agreed."""
    home = base / 'nothing'
    home.mkdir(parents=True)
    env = make_env(home)
    recent = version_of(ref_fd) >= (10, 5, 2)
    passed = 0
    binaries = {}

    def run(binary, args, place, **more):
        binary = binaries.get(binary, binary)
        done = subprocess.run([str(binary), *args], cwd=place, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=120, **more)
        end = b'\0' if b'\0' in done.stdout else b'\n'
        return done.returncode, done.stdout.split(end), sorted(done.stderr.splitlines())

    def check(args, place, counts=THREADS, wants={}, **more):
        nonlocal passed
        wait = [*args, '--max-buffer-time', '100000', '--show-errors']
        status, lines, messages = run(ref_fd, ['-j1', *wait], place, **wants)
        few = len(lines) <= 1001
        for count in counts:
            got = run(candidate, [*count, *wait], place, **more)
            where = f'threads: {count + args!r} in {place.name}'
            if got[0] != status or got[2] != messages:
                raise AssertionError(f'{where}: expected rc={status}, err={messages[:6]!r}; got rc={got[0]}, err={got[2][:6]!r}')
            if sorted(got[1]) != sorted(lines):
                raise AssertionError(f'{where}: missing={sorted(set(lines) - set(got[1]))[:8]!r} extra={sorted(set(got[1]) - set(lines))[:8]!r}')
            # Up to 1000 results come out sorted. One thread finds things in the order of fd -j1.
            if (few or recent and count == ['-j1']) and got[1] != lines:
                raise AssertionError(f'{where}: another order')
            passed += 1
        return lines

    # Links to `..` lead at most two directories up, which is still inside of `base`.
    place = base / 'threads' / 'one' / 'work'
    place.mkdir(parents=True)
    build_thread_tree(place, 5, 700)
    for name in ('a', 'b', 'src'):
        (place / name).mkdir()
        build_thread_tree(place / name, name, 40)
    for args in THREAD_CASES:
        check(args, place)

    # Exactly as many results as were asked for, all of them different.
    every = {x: set(run(ref_fd, x, place)[1]) for x in (('-u',), ('-e', 'go'))}
    for args, found in every.items():
        for most in (1, 2, 7, 999, 1000, 1001, 1500, 100000):
            for count in THREADS:
                status, lines, messages = run(candidate, [*count, *args, '--max-results', str(most)], place)
                if status or messages or len(lines) != min(most + 1, len(found)) or len(set(lines)) != len(lines) or not set(lines) <= found:
                    raise AssertionError(f'threads: {count + [*args]!r} --max-results {most}: rc={status}, {len(lines) - 1} lines of {len(found) - 1}, err={messages!r}')
                passed += 1

    # Names that end in what a pattern asks for, or in almost that, with and without ignore rules.
    signs = ('a', 'b', 'B', '.', '_', '1', ' ', '\u00e9', '\u017f', 'k')
    names = {x + y for x in ('', *signs) for y in signs} | {x + y for x in ('a.b', '.b1', 'ab_a', 'ba.a.b', 'k\u00e9.a', 'aaaaaaaa') for y in signs}
    for place in (base / 'ends', base / 'ends-rules'):
        for name in names - {'.', '..'}:
            write(place / name)
        for name in (b'a\xff', b'\xffb', b'a\xc3', b'ab\xa9'):
            try:
                open(os.path.join(os.fsencode(place), name), 'wb').close()
            except OSError:
                pass
    (base / 'ends-rules' / '.git').mkdir()
    (base / 'ends-rules' / '.gitignore').write_text('*_\n')
    for args in (['a$'], ['^a$'], ['a.b$'], ['a\\.b$'], ['\\.(a|b1?)$'], ['(a|b)$'], ['a*$'], ['a+$'], ['^a+$'], ['a?b?$'], ['.$'], ['..$'], ['^.$'], ['^..$'], ['[^a]$'],
                 ['[ab]$'], ['[^a-z]$'], ['\\w$'], ['\\W$'], ['\\d$'], ['\\ba$'], ['a\\b$'], ['\\Ba$'], ['a\\b'], ['\u00e9$'], ['(?i)\u00c9$'], ['(?i)s$'], ['(?i)K$'], ['a$|b'],
                 ['a$|b$'], ['(a$)|(^b$)'], ['a(?m:$)'], ['(?m)a$'], ['a\\z'], ['(^|a)b$'], ['$'], ['^$'], ['a$b'], ['a$b*'], ['(a|b$)'], ['a{2}$'], ['(ab){0,2}$'], ['b.{3}$'], ['a[.]b.$'],
                 ['-s', 'B$'], ['-i', 'b$'], ['a$', '--and', '^a'], ['-g', '*a'], ['-g', 'a'], ['-g', '?a'], ['-g', '*.b'], ['-g', '*.b?'], ['-g', '*[ab]'], ['-g', '*[!ab]'],
                 ['-g', '*.{a,b}'], ['-g', '{a,*b}'], ['-g', '*'], ['-g', '**'], ['-g', 'a*'], ['-g', '*\u00e9'], ['--exact', 'ab'], ['-F', 'b'], ['.'], ['..'], ['b'], ['^b'], ['b.']):
        for name in ('ends', 'ends-rules'):
            check([*args, *(['-H'] if name == 'ends-rules' else ['-u'])], base / name, counts=(['-j1'], ['-j4']))

    # More directories in one than are given away at a time, below rules that are read after threads
    # were started, and some with rules of their own.
    place = base / 'wide'
    wide = place / 'first' / 'second' / 'wide'
    wide.mkdir(parents=True)
    (place / '.git').mkdir()
    (wide / '.gitignore').write_text('*.log\nskip*\n')
    for number in range(100):
        (place / f'x{number}' / 'y').mkdir(parents=True)
    for number in range(9000):
        one = wide / f'directory{number}'
        one.mkdir()
        if number % 7 == 0:
            (one / 'a.log').touch()
        if number % 90 == 0:
            (one / '.gitignore').write_text('b\n!a.log\n')
            for name in ('b', 'skipped', 'kept'):
                (one / name / 'in').mkdir(parents=True)
    for args in ([], ['-u'], ['-L', '-e', 'log', '--no-require-git']):
        check(args, place)

    # More workers than open locks, both evenly and unevenly distributed.
    # Each search traverses the wide tree but has few enough matches that
    # both programs sort them. Check the exact order and every duplicate.
    for workers in (5, 8, 16, 17):
        for flags in (['-e', 'log'], ['-u', '^kept$']):
            args = [f'-j{workers}', '--max-buffer-time', '100000', '--show-errors', *flags]
            want = run(ref_fd, args, place)
            got = run(candidate, args, place)
            if want[0] or not 1 < len(want[1]) <= 1001 or got != want:
                raise AssertionError(f'wide directory search {args!r}: expected {len(want[1])-1} lines, rc={want[0]}, got {len(got[1])-1}, rc={got[0]}')
            passed += 1

    # fd 10.5.2 has a separate receiver even at -j1. If the walk has
    # already disconnected when the receiver starts, fd can sort sparse
    # matches even with a zero deadline. Establish the buffered bytes first.
    # Require the reference to exercise streaming before testing ffd once.
    for flags in (['-e', 'log'], ['-0', '-u', '^kept$'], ['--path-separator', '::', '-e', 'log']):
        buffered = None
        for delay in ('100000', '0', '1'):
            args = ['-j1', '--max-buffer-time', delay, *flags]
            ref = deadline_reference(ref_fd, args, place, env, buffered)
            if delay == '100000':
                buffered = ref.stdout
            cand = run_tool(candidate, args, place, env)
            if (cand.returncode, cand.stdout) != (ref.returncode, ref.stdout):
                raise AssertionError(f'buffering {args!r}: expected {ref.stdout[:180]!r}, got {cand.stdout[:180]!r}')
            passed += 1

    # Expiry before the fork applies to the prefix and every worker.
    # Both walks are unordered. Keep the final delimiter, duplicates,
    # embedded newlines in -0 mode and the complete exit status.
    (place / 'early.log').touch()
    (wide / 'directory0' / 'sub\nname.log').touch()
    for delay in ('0', '1'):
        for flags in (['-e', 'log'], ['-0', '-u'], ['--path-separator', '::', '-0', '-e', 'log']):
            args = ['-j4', '--max-buffer-time', delay, *flags]
            ref, cand = (run_tool(x, args, place, env) for x in (ref_fd, candidate))
            sep = b'\0' if '-0' in flags else b'\n'
            if (ref.returncode or not ref.stdout.endswith(sep) or not cand.stdout.endswith(sep)
                    or cand.returncode != ref.returncode or sorted(cand.stdout.split(sep)) != sorted(ref.stdout.split(sep))):
                raise AssertionError(f'parallel buffering {args!r}: expected {len(ref.stdout)} bytes, got {len(cand.stdout)}')
            passed += 1
    if os.path.exists('/dev/full'):
        for count in ('-j1', '-j4'):
            args = [count, '--max-buffer-time', '0', '-u']
            with open('/dev/full', 'wb') as full:
                ref, cand = (subprocess.run([str(x), *args], cwd=place, env=env, stdin=subprocess.DEVNULL,
                                            stdout=full, stderr=subprocess.PIPE, timeout=60) for x in (ref_fd, candidate))
            if ref.returncode != 1 or (cand.returncode, cand.stderr) != (ref.returncode, ref.stderr):
                raise AssertionError(f'buffered output failure {args!r}: expected {ref.stderr!r}, got {cand.stderr!r}')
            passed += 1

    # No thread does most of the work when all the directories are in one.
    place = base / 'flat'
    place.mkdir()
    for number in range(30000):
        os.mkdir(place / f'a_directory_among_many_{number}')
    log = base / 'calls'
    follow = ['strace', '-f', '-qq', '-e', 'trace=openat', '-o', str(log), str(candidate), '-u']
    if shutil.which('strace') and subprocess.run([*follow, '-j1', '-d1'], cwd=place, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
        for _ in range(3):  # a thread that gets no processor for a while opens few of them, so look again
            subprocess.run([*follow, '-j4'], cwd=place, env=env, stdout=subprocess.DEVNULL, check=True, timeout=120)
            opened = {}
            for line in log.read_text(errors='replace').splitlines():
                if 'a_directory_among' in line:
                    opened[line.split()[0]] = opened.get(line.split()[0], 0) + 1
            if sum(opened.values()) != 30000 or max(opened.values()) <= 24000:
                break
        if sum(opened.values()) != 30000 or max(opened.values()) > 24000:
            raise AssertionError(f'threads: 30000 directories in one, opened by each of 4 threads: {sorted(opened.values())}')
        passed += 1

        # Few directories are open at a time, however deep the tree is and however many have nothing to print.
        for depth in range(60):
            (base / 'deep' / '/'.join(['d'] * depth) / 'e' / 'in').mkdir(parents=True)
            (base / 'many' / f'd{depth}' / 'in').mkdir(parents=True)
        for place in ('deep', 'many'):
            for args in (['-j1', '-u'], ['-j1', '-u', '-t', 'l'], ['-j1', 'n'], ['-j4', '-u', '-t', 'f']):
                subprocess.run([*follow[:-1], *args], cwd=base / place, env=env, stdout=subprocess.DEVNULL, check=True, timeout=120)
                highest = max(int(line.rsplit('= ', 1)[1]) for line in log.read_text(errors='replace').splitlines() if line[-1:].isdigit())
                if highest > 40:
                    raise AssertionError(f'open directories: {args} in {place} came to descriptor {highest}')
                passed += 1

        # A directory that can be opened but not read is not passed over in silence.
        broken = ['strace', '-f', '-qq', '-e', 'trace=getdents64', '-o', str(log), '-e', 'inject=getdents64:error=EIO:when=3+4']
        both = [subprocess.run([*broken, str(x), '-j1', '-u', '--show-errors'], cwd=base / 'threads' / 'one' / 'work', env=env, capture_output=True, timeout=120)
                for x in (ref_fd, candidate)]
        if not both[0].stderr or sorted(both[0].stderr.splitlines()) != sorted(both[1].stderr.splitlines()):
            raise AssertionError(f'unreadable directories: expected {both[0].stderr[:300]!r}, got {both[1].stderr[:300]!r}')
        many = subprocess.run([*broken, str(candidate), '-j4', '-u', '--show-errors'], cwd=base / 'threads' / 'one' / 'work', env=env, capture_output=True, timeout=120)
        if many.returncode or b'Input/output error (os error 5)' not in many.stderr:
            raise AssertionError(f'unreadable directories, 4 threads: rc={many.returncode}, err={many.stderr[:300]!r}')
        passed += 2

    # Threads take address space. A search that finds too little of it says so, like fd, and what
    # says that it succeeded is complete.
    place = base / 'threads' / 'one' / 'work'
    if platform.system() == 'Linux':
        want = run(ref_fd, ['-j1', '-u'], place)[1]
        for megabytes in (20, 30, 40, 50, 60, 80, 100, 150, 400):
            for count in THREADS:
                limit = (megabytes << 20,) * 2
                status, lines, messages = run(candidate, [*count, '-u'], place, preexec_fn=lambda: resource.setrlimit(resource.RLIMIT_AS, limit))
                if sorted(lines) != sorted(want) if status == 0 else not messages or megabytes == 400:
                    raise AssertionError(f'threads: {count!r} in {megabytes} MB: rc={status}, {len(lines)} of {len(want)} lines, err={messages[:6]!r}')
                passed += 1

    # Few descriptors: deep down there are more directories open than that. To find out whether a
    # directory is empty takes one more than to read the one it is in.
    place = base / 'descriptors'
    place.mkdir()
    for branch in range(12):
        os.makedirs(place / f'b{branch}' / 'x' / '/'.join(f'd{depth}' for depth in range(40)))
        for depth in range(0, 40, 3):
            for more in ('p', 'q'):
                (place / f'b{branch}' / 'x' / '/'.join(f'd{k}' for k in range(depth)) / more).mkdir()
    for limit in (4, 5, 6, 9, 16, 40):
        for args in (['-u'], [], *([['-u', '-t', 'e']] if limit > 4 else [])):
            check(args, place, preexec_fn=lambda: resource.setrlimit(resource.RLIMIT_NOFILE, (limit, limit)))

    # Paths that are too long for the system, and messages that a pipe does not keep together.
    place = base / 'long'
    place.mkdir()
    for branch in range(40):
        (place / f'b{branch}').mkdir()
        (place / f'b{branch}' / 'file').touch()
    for chain in 'wxyz':
        where = os.open(place, os.O_RDONLY)
        for depth in range(24):
            name = f'{chain}{depth:02}' + 'n' * 200
            os.mkdir(name, dir_fd=where)
            os.close(os.open(f'file{chain}', os.O_WRONLY | os.O_CREAT, dir_fd=where))
            below = os.open(name, os.O_RDONLY, dir_fd=where)
            os.close(where)
            where = below
            for link in range(6 if depth else 0):
                os.symlink('..', f'up{link}', dir_fd=where)
        os.close(where)
    for args in (['-u'], ['file'], ['-u', '-t', 'e'], ['-a', '-u'], ['-L', '-u'], ['-L', '-a', '-t', 'd', '-u']):
        check(args, place)

    # Directories that cannot be read or searched. Nothing is closed to root, so be someone else.
    place = base / 'closed'
    place.mkdir()
    build_thread_tree(place, 11, 300)
    dirs = sorted(Path(x) for x, _, _ in os.walk(place) if Path(x) != place)
    shut = []  # None of them inside of another, where nobody would get to it.
    for k, x in enumerate(reversed(dirs)):
        if k % 5 == 0 and '.git' not in x.parts and not any(x in y.parents for y in shut):
            shut.append(x)
    someone = {}
    if os.geteuid() == 0:
        someone = {'user': 65534, 'group': 65534, 'extra_groups': []}
        base.chmod(0o755)
        base.parent.chmod(0o755)
        for path in (place, *dirs):
            shutil.chown(path, 65534, 65534)
        for name, path in (('ref', ref_fd), ('cand', candidate)):
            binaries[path] = shutil.copy(path, base / name)
            os.chmod(binaries[path], 0o755)
    try:
        for k, path in reversed(list(enumerate(shut))):
            path.chmod((0, 0o444, 0o111)[k % 3])
        for args in (['-u'], [], ['-L', '-u'], ['-t', 'e', '-u'], ['-S', '+1b', '-u'], ['--one-file-system', '-u'], ['-a', '-u'], ['.', 'top0', './top1', '-u'],
                     ['--owner', '65534', '-u'], ['--owner', '!65534', '-u'], ['--owner', ':!0', '-u']):
            check(args, place, wants=someone, **someone)
        # The same for the places a search begins in, which messages name as they were given.
        place = base / 'roots'
        for path in ('w/x/z', 'w/shut', 'y'):
            (place / path).mkdir(parents=True)
        for name, target in (('w/x/up', '..'), ('w/x/z/top', '../..'), ('w/x/z/out', '../../..'), ('ly', 'y')):
            os.symlink(target, place / name)
        for path in (place / 'y/a', place / 'ignore'):
            write(path, 'w\n')
        if someone:
            for path in [Path(x) / name for x, below, files in os.walk(place) for name in below + files] + [place]:
                os.chown(path, 65534, 65534, follow_symlinks=False)
        shut += [place / 'w/shut', place / 'y', place / 'ignore']
        for path, mode in zip(shut[-3:], (0o111, 0o311, 0)):
            path.chmod(mode)
        for args in ROOT_CASES if recent else ():
            check(args, place, counts=(['-j1'], ['-j4']), wants=someone, **someone)
        # Whether this user may run a file or search a directory: more bits than those of the mode decide.
        place = base / 'access'
        for number, mode in enumerate((0o100, 0o010, 0o001, 0o111, 0o500, 0o600, 0o644) * 2):
            write(place / f'file{number}-{mode:o}', 'x' * (number % 3))
            (place / f'dir{number}-{mode:o}').mkdir()
            os.symlink(f'file{number}-{mode:o}', place / f'link{number}')
            for path in (place / f'file{number}-{mode:o}', place / f'dir{number}-{mode:o}'):
                if someone:
                    os.chown(path, 65534 if number < 7 else 0, 65534)
                path.chmod(mode)
                shut.append(path)
        os.symlink('missing', place / 'link')
        for args in (['x'], ['x', 'd'], ['x', 'l'], ['x', 'e'], ['x', 'e', 'd', 'l'], ['x', '-S-1b'], ['x', '--changed-within=1d'], ['x', '-L'], ['x', 'd', 'l', '-L']):
            check(['-u', *(f'-t{x}' if len(x) == 1 else x for x in args)], place, counts=(['-j1'], ['-j4']), wants=someone, **someone)
    finally:
        binaries.clear()
        for path in shut:
            path.chmod(0o755)

    # A current directory that was deleted in the meantime. Give these
    # tiny searches enough time to sort even when a worker is descheduled.
    # thread_suite separately compares streaming and buffered output.
    for args in ([], ['.', '.'], ['.', './', str(base / 'roots/y')], ['-a'], ['-C', '.'], ['-C', 'x/..'], ['-C', str(base / 'roots/w')], ['.', '../roots/w']) if recent else ():
        gone = base / 'gone'
        ends = []
        for binary in (ref_fd, candidate):
            gone.mkdir()
            ends.append(run(binary, ['--max-buffer-time=100000', *args], gone, preexec_fn=lambda: os.rmdir(gone)))
        if ends[0] != ends[1]:
            raise AssertionError(f'deleted directory: {args!r}: expected={ends[0]!r} got={ends[1]!r}')
        passed += 1

    # Output that cannot be written, or that nobody wants. In the second place there is enough of it
    # for a message, but not from each thread.
    place = base / 'threads' / 'one' / 'work'
    small = base / 'small'
    for number in range(300):
        write(small / f'a{number % 30}' / f'dir{number}' / 'file')
        for more in range(3):
            write(small / f'a{number % 30}' / f'dir{number}' / f'file{more}')
    # A reader that is slow to begin: the threads end while one of them is still writing.
    lines = run(ref_fd, ['-u'], small)[1]
    for count in THREADS * 6:
        reader, writer = os.pipe()
        os.set_blocking(writer, False)
        filler = 0
        try:
            while True:
                filler += os.write(writer, b'x' * 4096)
        except BlockingIOError:
            os.set_blocking(writer, True)
        proc = subprocess.Popen([str(candidate), *count, '-u'], cwd=small, env=env, stdin=subprocess.DEVNULL, stdout=writer)
        os.close(writer)
        time.sleep(0.05)
        with os.fdopen(reader, 'rb') as pipe:
            got = pipe.read()[filler:].split(b'\n')
        if proc.wait(timeout=60) != 0 or sorted(got) != sorted(lines):
            raise AssertionError(f'threads: {count!r} with a slow reader: rc={proc.returncode}, {len(got)} of {len(lines)} lines')
        passed += 1
    if os.path.exists('/dev/full'):
        # No file is in the first directories, so all of them are found by threads.
        for count, where in [(x, place) for x in THREADS] + [(x, small) for x in THREADS * 6] + [([*x, 'file'], small) for x in THREADS * 3]:
            with open('/dev/full', 'wb') as full:
                done = subprocess.run([str(candidate), *count, '-u'], cwd=where, env=env, stdin=subprocess.DEVNULL, stdout=full, stderr=subprocess.PIPE, timeout=60)
            if done.returncode != 1 or done.stderr != b'[fd error]: Could not write to output: No space left on device (os error 28)\n':
                raise AssertionError(f'threads: {count!r} to /dev/full in {where.name}: rc={done.returncode}, err={done.stderr!r}')
            passed += 1
    for count in THREADS:
        ends = [subprocess.run([str(x), *count, '-u'], cwd=place, env=env, stdin=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=60, preexec_fn=lambda: os.close(1))
                for x in (ref_fd, candidate)]
        if (ends[0].returncode, ends[0].stderr) != (ends[1].returncode, ends[1].stderr):
            raise AssertionError(f'threads: {count!r} without stdout: rc={ends[1].returncode}, err={ends[1].stderr!r}')
        passed += 1
    return passed


ODD_NAMES = ['..a', '...', 'a..', '.a', '.a.b', 'a.b.c', 'a.', "it's", 'say "hi"', 'sp  ace', ' lead', 'trail ', 'new\nline.txt', 'cr\rtab\t.x', '-rf', '--', '-', ';', '{}', '{/}',
             '$HOME', '`x`', '*', 'back\\slash', 'é.txt', '日本.語', '\udcff.\udcfe', 'a|b&c', '%s%n', '=', '~', '#']
PIECES = ['{}', '{/}', '{//}', '{.}', '{/.}', '{{', '}}', '{', '}', '{{}}', '{x}', '/', '.', 'a', ' ', '"', "'", 'é', '\\', '-', '']


def unicode_suite(candidate, ref_fd, base):
    """Match Unicode properties with their aliases, negations and set operations."""
    env = make_env(base)
    place = base / 'names'
    for name in ('alpha', 'Alpha', 'K', 'ſ', 'ß', 'é', 'Δelta', 'ΑΘ', 'Ж', 'Юля', '東京', 'カナ',
                 'かな', 'उदाहरण', '한', 'Ⅷ', '१६', '١', '↘', '😀', '_', '9x', 'e\u0301', 'x y', 'a-0'):
        write(place / name)
    patterns = [r'^\pL+$', r'^\p{Letter}', r'^\p{gc=Ll}', r'^\p{Uppercase_Letter}',
                r'^\p{IsLatin}', r'^\p{Script:Greek}', r'\P{Latin}', r'\p{Cyrillic}',
                r'^\p{sc=Hani}', r'^\p{scx=Kana}', r'^\pN', r'\p{Nd}', r'\p{digit}',
                r'\p{Mark}', r'\pS', r'\pP', r'\p{Zs}', r'\p{ASCII}', r'^\P{ASCII}',
                r'\p{Alphabetic}', r'\p{Emoji}', r'[\pL\pN]', r'[\p{L}&&\P{ASCII}]',
                r'\p{gc=NotAClass}', r'\P', r'\p{}', r'\p{L', r'[\pL-x]']
    passed = 0
    for pattern in patterns:
        for mode in ([], ['-i'], ['-s']):
            args = ['-j1', *mode, pattern]
            ref, got = (run_tool(tool, args, place, env) for tool in (ref_fd, candidate))
            if (ref.returncode, ref.stdout, bool(ref.stderr)) != (got.returncode, got.stdout, bool(got.stderr)):
                raise AssertionError(f'{args!r}: fd {ref!r}, ffd {got!r}')
            passed += 1
    return passed


def around_suite(candidate, ref_fd, base):
    """-E with several roots: what a pattern is about begins at the first one, also in a root around that. fd takes
    its bytes from the front of each path, so that below `x x2` or `x .` the pattern `/2` is about `x2` too."""
    home = base / 'nothing'
    home.mkdir(parents=True)
    env = make_env(home)
    rng = random.Random(11)
    names = ('x', 'xy', 'y', 'y2', '2', 'k', 'g', '.h', 'a.b')
    passed = 0

    def agree(args, place, delay='100000'):
        nonlocal passed
        # Pin the same deadline on both sides. With fd's default deadline
        # one walk can stream while the other finishes in time to sort.
        args = ['--max-buffer-time', delay, *args]
        def run(binary, count):
            done = subprocess.run([str(binary), count, *args], cwd=place, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=120)
            # Equal paths may be spelled differently, and their relative
            # order varies with scheduling in both parallel walks.
            out = sorted_lines(done.stdout, binary) if count == '-j4' else done.stdout
            return done.returncode, out, done.stderr
        for count in ('-j1', '-j4'):
            if count == '-j1' and delay == '0':
                buffered = deadline_reference(ref_fd, [count, '--max-buffer-time', '100000', *args[2:]], place, env)
                ref = deadline_reference(ref_fd, [count, *args], place, env, buffered.stdout)
                want = ref.returncode, ref.stdout, ref.stderr
            else:
                want = run(ref_fd, count)
            got = run(candidate, count)
            if got != want:
                at = next((i for i, pair in enumerate(zip(want[1], got[1])) if pair[0] != pair[1]), min(len(want[1]), len(got[1])))
                raise AssertionError(f'roots around the first: {count} {args!r} in {place.name}: expected rc={want[0]}, err={want[2][:4]!r}, got rc={got[0]}, '
                                     f'err={got[2][:4]!r}, first difference at {at}: fd {want[1][at:at+80]!r}, ffd {got[1][at:at+80]!r}')
            passed += 1

    # The second one is large enough for several threads.
    for place, count in ((base / 'few' / 'work', 0), (base / 'many' / 'work', 260)):
        dirs = ['x', 'x/y', 'x/y/k', 'x/y2', 'x/y2/k', 'x/z', 'xy', 'xy/k', 'x/z/y']
        for _ in range(count):
            dirs.append(f'{rng.choice(dirs)}/{rng.choice(names)}')
        for path in dirs:
            (place / path).mkdir(parents=True, exist_ok=True)
        for path in dirs:
            for name in ('g', '2') if count == 0 else (rng.choice(('g', 'f')),):
                if not (place / path / name).exists():
                    write(place / path / name)
        for path in ('x/y', 'x/z', 'xy'):
            write(place / path / '.fdignore', 'f\n/k\n')
        for glob in ('/', '/*', '/g', '/2', '/2/g', '2', '/y', '/y/g', '/y/k', 'y/k', '/k/', '!/y', '/z/y', '//', 'x/y', '/x/y/g', '/x/y2/g'):
            for roots in (['x/y', 'x'], ['x/y/', 'x'], ['x/y', './x'], ['x/y', '.'], ['x', '.'], ['x/y', 'x/y2'], ['x/y/', 'x/y2'], ['x/z/y', 'x', '.']):
                agree(['-E', glob, '.', *roots], place)
            agree(['-HI', '-E', glob, '.', 'x/y', 'x'], place)
            agree(['-a', '-E', glob, '.', 'x/y/', '.'], place)
            agree(['-a', '-E', glob, '.', f'{place}/x/y/', 'x'], place)
        everywhere = sorted(set(dirs))
        for _ in range(60):
            globs = [rng.choice(('', '/', '/', '!')) + '/'.join(rng.choice((*names, '*', '?', 'y*', '**', '[xy]', '{x,y2}')) for _ in range(rng.choice((1, 1, 2, 3))))
                     + rng.choice(('', '', '/')) for _ in range(rng.choice((1, 1, 2)))]
            first = rng.choice(everywhere)
            roots = [first, first.rpartition('/')[0] or '.', *(rng.choice(everywhere) for _ in range(rng.choice((0, 0, 1, 2))))]
            roots = [rng.choice(('', '', '', './', '././')) + x + rng.choice(('', '', '/', '/.')) for x in roots]
            agree([*rng.choice(([], [], ['-I'], ['-H'], ['-u'], ['-a'], ['-td'], ['-p'])), *(x for glob in globs for x in ('-E', glob)), '--', rng.choice(('', 'y', 'g')), *roots], place)
        # Give fd's receiver time to start even on the small fixture. The
        # extra directories are only under the last root. Keep the result
        # below fd's 1,000-entry buffer so the two orders remain testable.
        for i in range(160):
            (place / f'sibling-{i}').mkdir()
        agree(['-E', '/x/y/g', '.', 'x/z/y', 'x', '.'], place, delay='0')
    return passed


def command_suite(candidate, ref_fd, base):
    """-x and -X. The commands print their arguments or end with some status; whatever they write goes to `base`."""
    base.mkdir()
    home = base / 'home'
    home.mkdir()
    env = make_env(home)
    rng = random.Random(20261224)
    place = base / 'tree'
    for name in ODD_NAMES:
        write_odd(place / name / 'in.side')
        write_odd(place / 'd.ir' / name)
        write_odd(place / f'.{name}.end')
    few = base / 'few'
    for where in (place, few):
        write(where / 'run/me first', '#!/bin/sh\nprintf "%s\\1" me "$PWD" "$0" "$@"; printf "\\3"\n')
        (where / 'run/me first').chmod(0o755)
        write(where / 'run/plain', 'echo no\n')
        write(where / 'run/text', 'echo no\n')
        (where / 'run/text').chmod(0o755)
    for name in ('d.ir/in.side', 'd.ir/..a', "d.ir/it's\n", 'new\nline.txt', '-rf'):
        write(few / name, '')
    passed = 0

    def run(tool, args, where, **more):
        r = subprocess.run([tool, *args], cwd=where, env=env, capture_output=True, timeout=60, **({'stdin': subprocess.DEVNULL} if 'input' not in more else {}), **more)
        return r.returncode, r.stdout, r.stderr

    def agree(args, where=place, end=b'\3', **more):
        """The same status, and per result the same bytes. One thread also has to keep the order."""
        nonlocal passed
        want, got = run(ref_fd, args, where, **more), run(candidate, args, where, **more)
        if want[0] == 2:  # Usage: the text is not fd's.
            want, got = (want[0], want[1], bool(want[2])), (got[0], got[1], bool(got[2]))
        elif '-j1' not in args:
            # Each successful printf terminates one complete record. Never
            # split on whitespace, which may be part of an argument.
            if '-0' in args and '-x' in args:
                end += b'\0'
            def records(data):
                if not data:
                    return []
                if not data.endswith(end):
                    raise AssertionError(f'incomplete command output: {data[-80:]!r}')
                return sorted(data[:-len(end)].split(end))
            want, got = ((r[0], records(r[1]), r[2]) for r in (want, got))
        if want != got:
            shown = [x if len(x) < 100 else x[:60] + f'... ({len(x)})' for x in args]
            raise AssertionError(f'{shown} in {where}:\n  fd : {str(want)[:3000]}\n  ffd: {str(got)[:3000]}')
        passed += 1
        return got

    def show(count):
        return ['printf', '%s\\1' * count + '\\3']

    every = ['{}', '{/}', '{//}', '{.}', '{/.}']
    for jobs in ('-j1', '-j4'):
        for i, roots in enumerate(([], ['d.ir'], ['./d.ir/'], ['..'], ['../tree//'], [str(place)], ['d.ir/../run', 'd.ir'])):
            for k, more in enumerate(([], ['-H'], ['-a'], ['--path-separator', '+-'], ['--path-separator', '/'], ['--strip-cwd-prefix'], ['--strip-cwd-prefix=never'], ['-0'], ['-t', 'd'])):
                search = [jobs, *more, '.', *roots] if roots else [jobs, *more]
                if i == 0 or k == 0:  # That is a process for each result.
                    agree([*search, '-x', *show(5), *every])
                agree([*search, '-X', 'printf', '%s\\1', ','.join(every)], end=b'\1')
        for args in (['-x', 'echo'], ['-x', 'echo', ';'], ['-xecho'], ['-xecho', 'in'], ['-x=echo', 'in'], ['--exec=echo', 'in'], ['--exec=echo {}'], ['-Hx', 'echo'], ['-HX', 'echo'], ['--exec', 'echo', '{}', ';', 'in'],
                     ['-x'], ['-X'], ['-x', ';'], ['-X', ';'], ['--exec='], ['-x', ''], ['-X', ''], ['-x', 'echo', '--', '-j', '8', '-X'], ['-x', '--', 'echo'], ['-x', 'echo', '\udcff'],
                     ['-x', 'echo', ';;', 'a', ';', 'in'], ['-X', 'echo', ';x', '\\;', ';'], ['-x', 'echo', ';', '-X', 'echo'], ['-X', '{}'], ['-X', 'a{/}', 'b'], ['-X', 'echo', '{}', '{}'], ['-X', 'echo', '{}{/}', 'x'], ['-X', 'echo', '{{}}', '{}'],
                     ['-x', 'echo', ';', '-q'], ['-x', 'echo', ';', '-1'], ['-x', 'echo', ';', '--max-results', '3'], ['-x', 'echo', ';', '--max-results=0'], ['-X', 'echo', ';', '-q'],
                     ['--batch-size', '3'], ['--batch-size', 'x', '-X', 'echo'], ['--batch-size', '-1', '-X', 'echo'], ['--batch-size=3', '-x', 'echo'], ['--batch-size'],
                     ['nothing', '-x', 'false'], ['nothing', '-X', 'false'], ['nothing', '-x', './no/such'], ['nothing', '-0', '-x', 'echo'],
                     ['-x', 'true'], ['-x', 'false'], ['-X', 'true'], ['-X', 'false'], ['-X', 'sh', '-c', 'exit 3'], ['-x', 'sh', '-c', 'kill -9 $$'], ['-X', 'sh', '-c', 'kill -9 $$'],
                     ['-x', 'sh', '-c', 'case $0 in *side) exit 7;; esac; printf "%s\\3" "$0"'], ['-x', 'false', ';', '-x', 'echo', 'never'], ['-x', 'true', ';', '-x', 'echo', '{/}'],
                     ['-X', 'false', ';', '-X', 'echo', 'yes'], ['-X', './no/such', ';', '-X', 'echo', 'never'], ['-X', 'echo', '1', ';', '-X', 'echo', '2'], ['-0', '-x', 'false'], ['-0', '-x', './no/such'],
                     ['-0', '-x', 'printf', 'x\\n'], ['-0', '-x', 'true'], ['-0', '-X', 'echo'], ['-x', 'sh', '-c', 'echo out; echo err >&2; printf last'],
                     ['me first', '-x', '{}'], ['me first', '-x', '{}', '{/.}', 'z'], ['me first', '-a', '-x', '{}'], ['me first', 'run', '-x', '{}'], ['-C', 'run', 'me first', '-x', '{}'], ['-C', 'run', 'me first', '-X', './me first', '{//}'],
                     ['--base-directory', 'run', '.', '..', '-x', *show(5), *every], ['-C', 'run', '-a', '-x', *show(5), *every], ['-C', 'run', '-X', 'sh', '-c', 'pwd'],
                     ['plain', '-x', '{}'], ['text', '-x', '{}'], ['-t', 'd', '^run$', '-x', '{}'], ['text', '-X', './run/text'], ['plain', '-X', './run/plain']):
            # Commands with unframed output (echo, pwd, etc.) need a
            # deterministic walk to compare even filenames containing LF.
            if jobs == '-j1':
                agree([jobs, *args], few)
        # The commands of one result run one after another, and what they write stays together.
        agree([jobs, '-x', 'printf', '1%s\\1', ';', '-x', 'printf', '2%s\\1', '{/}', ';', '-x', 'printf', '3%s\\3', '{.}'], few)
        agree([jobs, '-x', 'sh', '-c', 'echo "1 $0"; sleep 0.002; echo "2 $0"; sleep 0.002; printf "3 %s\\3" "$0"'], few)
        # With one thread a command reads what fd was given, with several nothing.
        for kind in ('-x', '-X'):
            agree([jobs, kind, 'sh', '-c', 'read a; printf "%s\\3" "$a"'], few, input=b''.join(b'line %d\n' % i for i in range(100)))
    # Names of programs that do not exist, in messages.
    for name in ODD_NAMES + ['\u0301e', 'a\u0301', '\x7f', '\x01', '\u200b', '\u00ad', '\U0001f600', '\ue000', '\u2028', '\U000e0001', '\x1b[1m', '\udcc3', '\ufeff', '\u0085', '\u00a0', '\u2003', '\u202f', '\u3000', '\u1680', '\u205f', '\ufffd', '\u200a', '\u2029']:
        if '\udcff' not in name and '\udcc3' not in name:
            for kind in (['-x'], ['-X']):
                agree(['-j1', '^-rf$', *kind, './no/such/' + name], few)
    agree(['-j1', '-x', './no/{/}/{}{.}'], place / 'd.ir')

    # Any arguments, any options.
    for _ in range(60):
        parts = [''.join(rng.choice(PIECES) for _ in range(rng.randrange(1, 5))) for _ in range(rng.choice([1, 1, 1, 2, 3]))]
        size = ['--batch-size', str(rng.randrange(0, 9))] if rng.random() < 0.3 else []
        args = ['-j1', *size]
        for option in (['-H'], ['-a'], ['--path-separator', rng.choice(['\\', '::', 'é', '.', '{}'])], [rng.choice(['--strip-cwd-prefix', '--strip-cwd-prefix=always', '--strip-cwd-prefix=never', '--strip-cwd-prefix=auto'])],
                       ['-t', rng.choice('fdx')], ['-d', str(rng.randrange(1, 4))], ['-0'], ['-C', rng.choice(['d.ir', 'run', '..', '.', str(place)])]):
            if rng.random() < 0.2:
                args += option

        args += ['.', *rng.choice([[], [], ['.'], ['..'], ['./'], ['../tree/d.ir'] if '-C' not in args else ['./'], [str(place / 'd.ir')]])]
        kind = '-X' if size or rng.random() < 0.7 else '-x'
        for _ in range(rng.choice([1, 1, 1, 2])):
            args += [kind, *show(len(parts) + 1), *parts, 'z', ';']
        agree(args, few if kind == '-x' and rng.random() < 0.9 else place)

    # What the system can have against a program: strace says it in place of the system, where it may.
    echo = os.path.realpath(shutil.which('echo'))
    for error in ('EPERM', 'EIO', 'E2BIG', 'ENOEXEC', 'ENOMEM', 'EACCES', 'EFAULT', 'ENOTDIR', 'EISDIR', 'EINVAL', 'ENFILE', 'EMFILE', 'ETXTBSY', 'EAGAIN', 'ENAMETOOLONG', 'ELOOP') if shutil.which('strace') else ():
        want, got = (subprocess.run(['strace', '-f', '-qq', '-o', '/dev/null', '-P', echo, '-e', 'trace=execve', '-e', f'inject=execve:error={error}', str(tool), '-j1', '-X', echo],
                                    cwd=few, capture_output=True, stdin=subprocess.DEVNULL, timeout=60) for tool in (ref_fd, candidate))
        if b'(os error ' not in want.stderr:
            break
        if (want.returncode, want.stdout, want.stderr) != (got.returncode, got.stdout, got.stderr):
            raise AssertionError(f'{error} for a program: fd {want}, ffd {got}')
        passed += 1

    # How many arguments fit into one command.
    many = base / 'many'
    for i in range(3000):
        name = f'{i}' + 'n' * rng.randrange(1, 200)
        write(many / f'{i % 7}' / name, '')
    for limit in (512 << 10, 700_001, 3 << 20, 8 << 20):
        for args in ([], ['-a'], ['--batch-size', '700']):
            for command in (['sh', '-c', 'echo $#'], ['sh', '-c', 'echo $#', 'x', 'pre{}post' * 9, 'after'], ['sh', '-c', 'echo $#', 'x', '{//}', 'y' * 60_000]):
                agree(['-j1', *args, '-X', *command, ';', '-X', 'echo', '{/}'], many, preexec_fn=lambda: resource.setrlimit(resource.RLIMIT_STACK, (limit, resource.getrlimit(resource.RLIMIT_STACK)[1])))
    agree(['-j1', '1n', '-X', 'echo', '{}' * 20_000], many)
    agree(['-j1', '1n', '-X', 'echo', 'x' * 131_071, '{}'], many)
    agree(['-j1', '1n', '-X', 'echo', 'x' * 131_065 + '{}'], many)
    agree(['-j1', '1n', '-X', 'echo', '{}', 'x' * 131_071], many)
    agree(['-j1', '1n', '-x', 'echo', 'x' * 131_071], many)
    agree(['-j1', '1n', '-x', 'echo', 'x' * 131_065 + '{}'], many)
    # Some paths make an argument that is too long. What came before them is still run.
    lengths = base / 'lengths'
    for i in range(1, 7):
        for c in 'abc':
            write(lengths / (c * i), '')
    for more in range(131_063, 131_069):
        for args in (['-X', 'printf', '%.9s|', '{}' + 'x' * more], ['-X', 'printf', '%.9s|', '{}' + 'x' * more, ';', '-X', 'echo', '{}']):
            agree(['-j1', *args], lengths)

    # A long argument, and little memory for the stack.
    agree(['-j1', '-X', 'echo', 'é' * 30_000, '{}'], preexec_fn=lambda: resource.setrlimit(resource.RLIMIT_STACK, (512 << 10, resource.getrlimit(resource.RLIMIT_STACK)[1])))

    # Not more commands at once than -j says, and that many: the first ones wait for each other.
    log = base / 'log'
    env['LOG'] = str(log)
    for jobs in (1, 3, 8):
        write(log, '')
        wait = f'n=0; until [ $(grep -c + "$LOG") -ge {jobs} ] || [ $n -gt 200 ]; do sleep 0.02; n=$((n+1)); done'
        run(candidate, [f'-j{jobs}', '-x', 'sh', '-c', f'echo +1 >> "$LOG"; {wait}; sleep 0.03; echo -1 >> "$LOG"'], place / 'd.ir')
        now = peak = 0
        for step in log.read_text().split():
            now += int(step)
            peak = max(peak, now)
        if now or peak != jobs:
            raise AssertionError(f'-j{jobs}: {peak} commands at once, {now} left')
        passed += 1

    # The path below needs more than Darwin's 1024 byte limit.
    if os.pathconf(base, 'PC_PATH_MAX') < 4096:
        return passed
    # More paths than the threads have memory for to put them together: one does it again.
    deep = base
    for i in range(14):
        deep = deep / (f'{i}' + 'd' * 240)
    for i in range(41_000):
        if i % 1000 == 0:
            part = deep / f'p{i}'
            part.mkdir(parents=True)
        (part / f'{i}').touch()
    for jobs in ('-j4', '-j1'):
        for args in (['-t', 'f'], ['--show-errors', '-tf']):
            code, out, err = run(candidate, [jobs, *args, '.', '/'.join(str(deep).split('/')[:-1]), '-X', 'sh', '-c', 'echo $#', 'x'], base)
            if (code, sum(map(int, out.split())), err) != (0, 41_000, b''):
                raise AssertionError(f'{jobs}: {code}, {out!r}, {err!r}')
            passed += 1
    return passed


KINDS = ['no', 'fi', 'di', 'ln', 'pi', 'so', 'do', 'bd', 'cd', 'or', 'su', 'sg', 'st', 'ow', 'tw', 'ex', 'mi', 'mh', 'ca', 'rs', 'lc', 'xx', '']
ENDINGS = ['*.txt', '*.TXT', '*.Txt', '*txt', '*t', '*', '*.tar.gz', '*.gz', '*.GZ', '*README', '*readme', '*ReadMe', '*\u00e9', '*E', '*.', '*x y', '*.b']


def random_style(rng):
    """A list of codes, mostly a good one."""
    if rng.random() < 0.15:
        return rng.choice(['', '0', '00', '000', '0;0', 'x', '1;', ';1', '256', '+1', '1=2', '-1', '1 ', '38', '38;5', '1;38;5', '38;2;1;2', '48;2;300;1;1', '39', '1;22', '58;5;9'])
    pieces = [str(rng.randrange(0, 110)), '38;5;%d' % rng.randrange(256), '48;5;%d' % rng.randrange(256), '38;2;%d;0;255' % rng.randrange(256), '48;2;1;%d;3' % rng.randrange(256),
              '0%d' % rng.randrange(1, 10), str(rng.randrange(30, 38)), str(rng.randrange(40, 48)), str(rng.randrange(90, 98)), str(rng.randrange(100, 108)), '58;5;%d' % rng.randrange(256)]
    return ';'.join(rng.choice(pieces) for _ in range(rng.randrange(1, 5)))


def look_suite(candidate, ref_fd, base):
    """How results are shown: --color, --hyperlink, --format, -l, and on a terminal. And --owner."""
    base.mkdir()
    home = base / 'home'
    home.mkdir()
    plain = make_env(home)
    del plain['NO_COLOR']
    rng = random.Random(20261225)
    place = base / 'tr\u00e9e x'
    for name in ODD_NAMES + ['soft\u00adhyphen', 'mark\ufeff', 'left\u200eright', 'note\ufffb', 'tag\U000e0041', 'del\x7f', 'c1\u0085', '\x1b[31mred']:
        write_odd(place / name / 'in.side')
        write_odd(place / 'd.ir' / name)
    for name in ('a.txt', 'a.TXT', 'a.Txt', 'b.txt', '.txt', 'txt', 'x.tar.gz', 'x.gz', 'X.GZ', 'README', 'readme', 'ReadMe', 'myREADME', 'caf\u00e9', 'E', 'e', 'end.', 'x y', 'c.b', 'bad\udcff.txt'):
        write_odd(place / 'names' / name)
    kinds = place / 'kinds'
    for mode, name in ((0o4755, 'setuid'), (0o2755, 'setgid'), (0o6644, 'both.txt'), (0o755, 'run'), (0o654, 'group.txt'), (0o645, 'other'), (0o1644, 'sticky')):
        write(kinds / name, '')
        (kinds / name).chmod(mode)
    for mode, name in ((0o1777, 'tw'), (0o777, 'ow'), (0o1755, 'st'), (0o755, 'di'), (0o2775, 'gd')):
        (kinds / name).mkdir()
        (kinds / name).chmod(mode)
    write(kinds / 'two', '')
    os.link(kinds / 'two', kinds / 'names.txt')
    for name, target in (('link', 'run'), ('dirlink', 'di'), ('lost', 'no such'), ('loop', 'loop'), ('lost.txt', '../no'), ('pipelink', 'pipe')):
        (kinds / name).symlink_to(target)
    os.mkfifo(kinds / 'pipe')
    here = os.getcwd()
    os.chdir(kinds)  # The path of a socket has to be short.
    with socket.socket(socket.AF_UNIX) as s:
        s.bind('socket')
    os.chdir(here)
    root = os.geteuid() == 0
    if root:
        try:
            os.mknod(kinds / 'null', stat.S_IFCHR | 0o666, os.makedev(1, 3))
            os.mknod(kinds / 'disk', stat.S_IFBLK | 0o600, os.makedev(7, 200))
        except PermissionError:
            pass
        for name, user, group in (('run', 1, 1), ('two', 1, 2), ('di', 2, 1), ('link', 65534, 65534), ('other', 4294967000, 0)):
            try:
                os.chown(kinds / name, user, group, follow_symlinks=False)
            except OSError:
                pass  # A container may not have all of them.
    passed = 0

    def run(tool, args, where, env):
        r = subprocess.run([tool, *args], cwd=where, env=env, capture_output=True, stdin=subprocess.DEVNULL, timeout=60)
        return r.returncode, r.stdout, r.stderr

    def on_terminal(tool, args, where, env):
        ours, theirs = pty.openpty()
        try:
            # Keep the slave open until all buffered terminal output is read.
            tty.setraw(theirs)
            with subprocess.Popen([tool, *args], cwd=where, env=env, stdin=subprocess.DEVNULL,
                                  stdout=theirs, stderr=subprocess.PIPE) as p:
                # ls can fill stderr before it finishes writing to the PTY.
                streams = {ours: bytearray(), p.stderr.fileno(): bytearray()}
                readers = list(streams)
                deadline = time.monotonic() + 60
                while readers:
                    ended = p.poll() is not None
                    if not ended and time.monotonic() >= deadline:
                        p.kill()
                        raise subprocess.TimeoutExpired(p.args, 60)
                    ready = select.select(readers, [], [], 0 if ended else 0.01)[0]
                    if ended and not ready:
                        break
                    for fd in ready:
                        data = os.read(fd, 65536)
                        if data:
                            streams[fd].extend(data)
                        else:
                            readers.remove(fd)
                return p.wait(timeout=60), bytes(streams[ours]), bytes(streams[p.stderr.fileno()])
        finally:
            os.close(theirs)
            os.close(ours)

    def agree(args, where=place, env=plain, runner=run, unordered=False):
        nonlocal passed
        args = ['--max-buffer-time=5000', *args]
        want, got = runner(ref_fd, args, where, env), runner(candidate, args, where, env)
        if want[0] == 2:
            want, got = (want[0], want[1], bool(want[2])), (got[0], got[1], bool(got[2]))
        elif unordered:
            want, got = ((r[0], sorted_lines(r[1], str(args)), r[2]) for r in (want, got))
        if want != got:
            i = next((k for k, (a, b) in enumerate(zip(want[1], got[1])) if a != b), min(len(want[1]), len(got[1])))
            only = [(len(o[1]), i, o[1][max(0, i - 80):i + 100], o[2][:140]) for o in (want, got)] if want[0] != 2 else ''
            raise AssertionError(f'{args} in {where} with {env.get("LS_COLORS")!r}:\n  {only}\n  fd : {str(want)[:1500]}\n  ffd: {str(got)[:1500]}')
        passed += 1
        return got

    looks = [['--color=always'], ['--hyperlink=always'], ['--color=always', '--hyperlink'], ['--color', 'always', '--hyper=always', '--format', '<{}|{/.}>'], ['--format', '{//}:{/}:{.}:{{}}'], []]
    searches = [[], ['-j1'], ['-j4', '.'], ['.', '.'], ['.', './'], ['.', 'd.ir', 'kinds'], ['.', 'kinds//'], ['.', 'd.ir/../names/.'], ['.', '../' + place.name], ['.', str(place)], ['-a'], ['-H'], ['-0'], ['-L'], ['-j1', '-L', '.', 'kinds'],
                ['--path-separator=+-'], ['--path-separator', '\x1b'], ['--path-separator=/', '.', 'kinds//'], ['--strip-cwd-prefix=never'], ['--strip-cwd-prefix', '-0'], ['-C', 'kinds'], ['-C', 'd.ir', '-a'], ['-t', 'd'], ['-t', 'l'], ['-1', '-j1', 'README'],
                ['nothing'], ['-q']]
    for look in looks:
        for search in searches:
            agree([*look, *search])
            agree([*look, *search], runner=on_terminal)
    for args in (['--color=never'], ['--color=auto'], ['--color'], ['--color='], ['--color=Always'], ['-c', 'always'], ['-calways'], ['--color=always', '--color=never'], ['--hyperlink'], ['--hyperlink=auto'], ['--hyperlink=never'], ['--hyperlink=no'], ['--hyperlink', '--color=never'],
                 ['--format'], ['--format', ''], ['--format='], ['--format', '-{}'], ['--format', '--'], ['--format', 'x', '--format={/}'], ['--format', 'a\nb{}\t'], ['--format', '\udcff'], ['-j1', '--format', '{}', '-x', 'echo'], ['--format', '{}', '-X', 'echo', ';', '-j1'], ['--format', '{}', '-l'],
                 ['-j1', '--color=always', '-x', 'echo'], ['--hyperlink=always', '-X', 'echo', ';', '-j1']):  # with several threads the paths are in any order in the line
        agree(args)
        agree(args, runner=on_terminal)
    for _ in range(60):
        agree(['--format', ''.join(rng.choice(PIECES) for _ in range(rng.randrange(1, 7))), *rng.choice(searches[:-1])])
    for more in ({'NO_COLOR': '1'}, {'NO_COLOR': ''}, {'LS_COLORS': ''}, {'LS_COLORS': 'fi=0'}, {'LS_COLORS': 'no=31'}, {'LS_COLORS': 'di=35:*.txt=\udcff'}, {'TERM': 'dumb'}):
        for args in ([], ['--color=always'], ['--color=never'], ['--hyperlink'], ['-l']):
            agree(args, env={**plain, **more})
            agree(args, env={**plain, **more}, runner=on_terminal)

    # The same trees exercise built-in styles even if LS_COLORS is unset.
    every = base / 'every'
    for ending in ('README', 'LICENSE', 'README.md', 'TODO', 'INSTALL.txt', 'source.rs',
                   'main.c', 'script.py', 'doc.pdf', 'x.xml', 'fig.svg', 'log.gz',
                   'config.toml', 'test.lock', 'text.txt', 'bin.so', 'unknown.data'):
        write(every / ending, '')
        write(every / 'upper' / ending.upper(), '')
    for jobs in ('-j1', '-j4'):
        agree(['--color=always', '-H', jobs], every)

    # Colors of all sorts, one for each file, first with each code after some that it may undo.
    styles = base / 'styles'
    for k in range(400):
        write(styles / f'x.s{k}', '')
    undo = [f'{c};{more}{code}' for c in ('1;2;3;4;5;7;8;9', '6;31', '38;5;1;48;5;2', '1;2;58;5;9', '95;105') for more in ('', '3;') for code in (*range(20, 30), 0, 39, 49, 59)]
    codes = [str(c) for c in range(111)] + ['0' * n for n in range(1, 5)] + ['1;' + ';'.join('38 5 7 48 5 9 58 5 3 4'.split()[:n]) for n in range(1, 11)] + ['4;' + ';'.join('38 2 7 48 8 48 2 1 0 255 4'.split()[:n]) for n in range(1, 12)]
    for k in range(12):
        some = undo + codes if k == 0 else [random_style(rng) for _ in range(400)]
        agree(['--color=always'], styles, {**plain, 'LS_COLORS': ':'.join(f'*.s{i}={style}' for i, style in enumerate(some))})

    # And in any combination. The dangling links and the mode bits count only where they have an entry.
    for k in range(120):
        entries = [rng.choice(KINDS if rng.random() < 0.6 else ENDINGS) + rng.choice(['=', '=', '=', '=', '=', '=', '=', '=', '', '==']) + random_style(rng) for _ in range(rng.randrange(1, 25))]
        if k % 3 == 0:
            entries = ['fi='] + entries
        env = {**plain, 'LS_COLORS': ':'.join(entries) + rng.choice(['', ':', '::'])}
        agree(['--color=always', '.', 'kinds', 'names', rng.choice(['-L', '-H', '-j1'])], env=env)
    env = {**plain, 'LS_COLORS': ':'.join(f'*{k}.txt={k % 9 + 1};{31 + k % 7}' for k in range(3000))}
    agree(['--color=always'], env=env)

    # So many results that they are written while the search goes on.
    many = base / 'many'
    for k in range(30):
        for i in range(120):
            write(many / f'dir{k}' / 'below' / f'file {i}{".txt" if i % 3 else ".gz"}', '')
    for jobs in ('-j1', '-j4', '-j13'):
        for look in looks[:-1]:
            agree([*look, jobs], many, unordered=jobs != '-j1')
            agree([*look, jobs, '--max-results', '3700'], many, unordered=jobs != '-j1')

    # Which results are first, and which two ls gets at a time, is settled with one thread only: fd hands them on as
    # they come. On a terminal ls aligns the names that it gets together.
    # A custom separator makes every ls lookup fail. GNU ls prints errors
    # in argument order. Compare the full list with one worker and a single
    # failing name with default and explicit parallelism.
    for args in ([], ['.'], ['-a'], ['-0'], ['-1', '-j1'], ['-q'], ['--max-results=2', '-j1'], ['-x', 'echo'], ['-X', 'echo'], ['--batch-size=2', '-j1'], ['--color=always'], ['--color=never', '.', 'kinds'], ['--hyperlink=always'], ['nothing'], ['-C', 'kinds'], ['--path-separator=XX', '-j1'],
                 ['--path-separator=XX', '^myREADME$'], ['--path-separator=XX', '-j4', '^myREADME$'],
                 ['-t', 'd'], ['-aT'], ['--strip-cwd-prefix'], ['.', 'kinds', '--list-details']):
        for more in ('-l', '--list-details'):
            agree([more, *args])
        agree(['-l', *args], runner=on_terminal)
    agree(['-l'], many)

    # Owners. Names are those of the machine at hand.
    users = [pwd.getpwuid(0).pw_name, pwd.getpwuid(os.geteuid()).pw_name, *(x.pw_name for x in pwd.getpwall()[:4]), '0', '1', '2', '+1', '65534', '4294967000', '', 'no such user', '4294967296', '-1', '01', '0x1', 'root ', pwd.getpwuid(0).pw_name[:-1]]
    groups = [grp.getgrgid(0).gr_name, *(x.gr_name for x in grp.getgrall()[:4]), '0', '1', '2', '65534', '', 'no such group', grp.getgrgid(0).gr_name[:-1]]
    for user in users:
        for sign in ('', '!'):
            agree(['--owner=' + sign + user])
            agree(['-o', sign + user, '-j4', '-L', '.', 'kinds'])
    for _ in range(80):
        agree(['-o', rng.choice(['', '!']) + rng.choice(users) + ':' + rng.choice(['', '!']) + rng.choice(groups), *rng.choice([[], ['-j4'], ['-td'], ['-S', '-1k'], ['-S+1b'], ['--changed-within=1d'], ['-L'], ['-tl'], ['-tx'], ['-te']])])
    for args in (['-o'], ['-o', ':'], ['-o', '0:0:0'], ['-o', '::'], ['-o', 'no such', '-o', '0'], ['-o', '1', '-o', '0'], ['-o', '1', '-o', ':'], ['-o1'], ['-j1', '--owner', '!1:!1', '-x', 'echo'], ['-o', '0', '-q'], ['-o', '99', '-q'], ['-o', '0', '-1']):
        agree(args)

    return passed


def sorted_lines(data, label):
    if data and not data.endswith(b'\n'):
        raise AssertionError(f'{label}: stdout missing trailing newline: {data[-64:]!r}')
    return sorted(data.splitlines(keepends=True))


def run_suite(candidate, ref_fd):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        work = root / 'work'
        home = root / 'home'
        work.mkdir()
        home.mkdir()
        build_fixtures(work)
        env = make_env(home)

        cases = [
            ('default listing + gitignore + hidden skip', []),
            ('-H hidden', ['-H']),
            ('--hidden long flag', ['--hidden']),
            ('-I no-ignore', ['-I']),
            ('--no-ignore long flag', ['--no-ignore']),
            ('-H -I all', ['-H', '-I']),
            ('-t f files only', ['-t', 'f']),
            ('-t d dirs only', ['-t', 'd']),
            ('-t l symlinks only', ['-t', 'l']),
            ('-t f -t l combined types', ['-t', 'f', '-t', 'l']),
            ('-e jpg excludes foo.jpg.bak', ['-e', 'jpg']),
            ('-e jpg -t f regular jpg only', ['-e', 'jpg', '-t', 'f']),
            ('-e rs -e py multi ext', ['-e', 'rs', '-e', 'py']),
            ('-F fixed bracket literal', ['-F', 'a[1]']),
            ('-F fixed dot literal', ['-F', 'foo.jpg']),
            ('-g glob *.rs', ['-g', '*.rs']),
            ('-g glob *.TXT', ['-g', '*.TXT']),
            ('-i case-insensitive', ['-i', 'camelcase']),
            ('-s case-sensitive miss', ['-s', 'camelcase']),
            ('-s case-sensitive hit', ['-s', 'CamelCase']),
            ('smart-case lowercase', ['camelcase']),
            ('smart-case uppercase', ['Camelcase']),
            ('-d 0 depth zero', ['-d', '0']),
            ('-d 1 depth one', ['-d', '1']),
            ('-d 2 depth two', ['-d', '2']),
            ('-p full path literal', ['-p', 'src/deep/leaf']),
            ('-p full path regex', ['-p', r'src/.*\.rs$']),
            ('regex anchored', [r'^foo\.jpg$']),
            ('regex alternation + digits', [r'(main|leaf_[0-9]+)\.(rs|py)$']),
            ('explicit subpath', ['.', 'src']),
            ('multiple search paths', ['-t', 'f', '.', 'src', 'links']),
            ('-j 1 single thread', ['-j', '1', '-t', 'f']),
            ('no match exit 0', ['pattern_that_never_matches_xyz']),
        ]

        passed = 0
        for label, args in cases:
            ref = run_tool(ref_fd, args, work, env)
            if ref.returncode != 0 or ref.stderr:
                raise RuntimeError(f'reference fd failed on {label}: rc={ref.returncode} err={ref.stderr!r}')
            cand = run_tool(candidate, args, work, env)
            if cand.returncode != 0 or cand.stderr:
                raise AssertionError(f'{label}: expected rc=0, empty stderr; got rc={cand.returncode}, err={cand.stderr!r}')
            c_lines = sorted_lines(cand.stdout, label)
            r_lines = sorted_lines(ref.stdout, label)
            if c_lines != r_lines:
                raise AssertionError(f'{label}: line set mismatch\nexpected={r_lines!r}\ngot     ={c_lines!r}')
            if label == '-e jpg excludes foo.jpg.bak' and any(b'foo.jpg.bak' in x for x in c_lines):
                raise AssertionError(f'{label}: foo.jpg.bak unexpectedly matched -e jpg')
            passed += 1

        error_cases = [
            ('missing search path', ['.', 'no_such_directory_xyz']),
            ('invalid regex', ['[unclosed_char_class']),
            ('invalid flag', ['--not-a-valid-fd-flag-xyz']),
        ]
        for label, args in error_cases:
            ref = run_tool(ref_fd, args, work, env)
            cand = run_tool(candidate, args, work, env)
            if ref.returncode <= 0 or cand.returncode <= 0:
                raise AssertionError(f'{label}: expected rc > 0, got ref={ref.returncode}, cand={cand.returncode}')
            if not cand.stderr:
                raise AssertionError(f'{label}: expected non-empty stderr on error')
            if cand.stdout:
                raise AssertionError(f'{label}: expected empty stdout on error, got {cand.stdout!r}')
            passed += 1

    with tempfile.TemporaryDirectory() as tmp:
        passed += run_option_suite(candidate, ref_fd, Path(tmp).resolve())

    with tempfile.TemporaryDirectory() as tmp:
        passed += thread_suite(candidate, ref_fd, Path(tmp).resolve() / 'base')

    with tempfile.TemporaryDirectory() as tmp:
        passed += unicode_suite(candidate, ref_fd, Path(tmp).resolve() / 'unicode')
        passed += around_suite(candidate, ref_fd, Path(tmp).resolve() / 'base')

    with tempfile.TemporaryDirectory() as tmp:
        passed += command_suite(candidate, ref_fd, Path(tmp).resolve() / 'base')

    with tempfile.TemporaryDirectory() as tmp:
        passed += look_suite(candidate, ref_fd, Path(tmp).resolve() / 'base')

    print(f'test_ffd: {passed}/{passed} checks passed for {candidate}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('candidate', help='Path or name of candidate fd/ffd binary')
    parser.add_argument('--reference', help="fd to compare with instead of the host's")
    args = parser.parse_args()
    run_suite(resolve_bin(args.candidate), resolve_bin(args.reference) if args.reference else find_ref_fd())


if __name__ == '__main__':
    main()
