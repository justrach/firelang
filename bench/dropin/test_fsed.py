"""Differential sed tests. Compare the exact output, exit status and resulting files."""
import argparse
import os
from pathlib import Path
import random
import shutil
import stat
import subprocess
import sys
import tempfile

if __package__:
    from .pipe_run import run_with_input
else:
    from pipe_run import run_with_input


LINES = b'alpha\nbeta\nSTART\nalpha 2\nEND\n\nSTART\nlast 810\nEND\nomega\n'
WORDS = b'aa abb a\n\naaaa\nabc123\nABA-Aba\nword and two words\n123 40\nx/y-z\nno newline'


def binary(name):
    path = str(Path(name).absolute()) if Path(name).is_file() else shutil.which(name)
    if not path or not os.access(path, os.X_OK):
        raise SystemExit(f'no executable {name!r}')
    return Path(path).absolute()


def snapshot(root):
    """Include extra backups, temporary files, link targets and permission changes."""
    files = {}
    for path in root.rglob('*'):
        info = path.lstat()
        if path.is_symlink():
            value = os.readlink(path)
        elif path.is_file():
            value = path.read_bytes()
        else:
            value = None
        files[str(path.relative_to(root))] = (info.st_mode, value)
    return files


def invoke(tool, args, data, work, files, links, locale):
    work.mkdir()
    for name, content in files.items():
        path = work / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        if name.endswith('.sh'):
            path.chmod(0o751)
    for name, target in links.items():
        (work / name).symlink_to(target)
    env = {'PATH': '/usr/bin:/bin', 'HOME': str(work), 'LC_ALL': locale, 'LANG': locale}
    proc = run_with_input([str(tool), *args], input=data, cwd=work, env=env,
                          capture_output=True, timeout=30)
    return proc, snapshot(work)


def byte_difference(a, b):
    i = next((i for i, pair in enumerate(zip(a, b)) if pair[0] != pair[1]), min(len(a), len(b)))
    return f'byte {i}, sed ({len(a)}) {a[i:i+70]!r}, candidate ({len(b)}) {b[i:i+70]!r}'


def file_difference(expected, actual):
    for name in sorted(expected.keys() | actual.keys()):
        if name not in actual:
            return f'missing file {name!r}'
        if name not in expected:
            return f'unexpected file {name!r}'
        a, b = expected[name], actual[name]
        if a[0] != b[0]:
            return f'{name!r} mode sed {a[0]:o}, candidate {b[0]:o}'
        if a[1] != b[1]:
            if stat.S_ISREG(a[0]):
                return f'{name!r} ' + byte_difference(a[1], b[1])
            return f'{name!r} target sed {a[1]!r}, candidate {b[1]!r}'
    return ''


class Suite:
    def __init__(self, candidate, reference, root, gnu, first):
        self.candidate = candidate
        self.reference = reference
        self.root = root
        self.gnu = gnu
        self.first = first
        self.total = self.failed = 0

    def check(self, args, data=LINES, *, files=None, links=None, locale='C', status=0):
        self.total += 1
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            where = f'{self.group} #{self.total} {args!r}, stdin {data[:90]!r}'
            ref, expected = invoke(self.reference, args, data, Path(tmp) / 'ref', files or {}, links or {}, locale)
            if ref.returncode < 0 or (ref.returncode != status if status is not None else ref.returncode == 0):
                raise SystemExit(f'bad reference case {where}, exit {ref.returncode}, stderr {ref.stderr[:240]!r}')
            try:
                cand, actual = invoke(self.candidate, args, data, Path(tmp) / 'cand', files or {}, links or {}, locale)
            except subprocess.TimeoutExpired:
                raise SystemExit(f'candidate timed out on {where}') from None
            differences = []
            if cand.returncode != ref.returncode:
                differences.append(f'exit sed {ref.returncode}, candidate {cand.returncode}')
            if ref.stdout != cand.stdout:
                differences.append('stdout ' + byte_difference(ref.stdout, cand.stdout))
            if expected != actual:
                differences.append(file_difference(expected, actual))
            if differences:
                self.failed += 1
                if self.failed <= 30:
                    print(f'DIFFERENT {where}\n  ' + '\n  '.join(differences) +
                          f'\n  stderr sed {ref.stderr[:160]!r}, candidate {cand.stderr[:160]!r}', file=sys.stderr)
                if self.first:
                    raise SystemExit(1)


def options(s):
    for args in ([''], ['# just a comment'], ['#n\n2p'], ['-n', ''], ['-n', 'p'],
                 ['-ne', 'p'], ['-u', 's/alpha/A/'], ['--', 'p'],
                 ['-e', '1d', '-e', 's/a/A/g', '-e', '$p'], ['-e', '', '-e', 's/x/y/'],
                 ['-nE', '/^(alpha|beta)$/p'], ['-rn', '/^(alpha|beta)$/p'],
                 ['-n', '  2 , 5  ! p '], ['-n', '2p;# rest of the line\n$p']):
        s.check(args)
    scripts = {'edit.sed': b'# comment\ns/alpha/ALPHA/g\n2d\n', 'sub file': b'/START/,/END/s/[0-9]/#/g'}
    for args in (['-f', 'edit.sed'], ['-n', '-f', 'edit.sed', '-e', '/ALPHA/p'],
                 ['-e', '1d', '-f', 'sub file', '-e', '='], ['-f', 'edit.sed', '-f', 'sub file']):
        s.check(args, files=scripts)
    s.check(['-f', '-', 'records'], b'2,4p\n$d\n', files={'records': LINES})
    s.check(['-e', '1,3{', '-e', 's/[ae]/X/g', '-e', '}'])
    for expr in ('a\\', 'a\\\n'):
        s.check(['-e', expr, '-e', 'p'], b'line\n')
    if not s.gnu:
        # On older Apple releases the final newline depends on whether
        # text came from a positional argument, an expression or a file.
        for command in ('a', 'i', 'c'):
            script = '1' + command + '\\\ntext'
            for ending in ('', '\n'):
                source = script + ending
                s.check([source], b'one\ntwo\n')
                s.check(['-e', source], b'one\ntwo\n')
                s.check(['-f', 'edit.sed'], b'one\ntwo\n', files={'edit.sed': source.encode()})
        s.check(['-l', '2,4d'])
        s.check(['-H', r's/a\+/Z/g'], WORDS)


def addresses(s):
    for address in ('1', '$', '2,4', '2,$', '4,2', '3,3', '12,20', '2,+0', '3,+2',
                    '/^$/', '/^alpha/', '/ALPHA/I', '/START/,/END/', '/START/,/START/',
                    '/START/,+1', '1,/alpha/', '3,/START/', '/alpha/,2', '/absent/,$',
                    '/START/,/missing/', '/[[:digit:]]/', r'\|^alpha|', r'\#END#'):
        for negate in ('', '!'):
            s.check(['-n', address + negate + 'p'])
    s.check(['-n', '1p;$p;='], b'one')
    s.check(['-n', '1p;$p;='], b'')
    s.check(['-n', r'\|x\|y|p'], b'x|y\nx/y\n')
    s.check(['-n', '2,$!{\np\n=\n}'])
    s.check(['-n', '1,5{\n/alpha/{\n=\ns//ok/p\n}\n}'])
    s.check(['-n', '/START/,/END/{\n/END/b\np\n}'])
    s.check(['-n', '/^alpha/s//item/p;/^item/p'])


def edit(s):
    for script in ('p', 'P', 'd', 'D', 'q', 'n', 'N', '2d;4q', '1!d', '1,3d;=',
                   's/a/A/', 's/a/A/g', 's/a/A/2', 's/a/A/12', 's/a/A/p', 's/a/A/gp',
                   's/a/A/Ig', 's#[a-z]#<&>#g', 's/[0-9]//g', 's|/|::|g',
                   r's/x\/y/path/', r's#x/y#x\#y#', r's/a/\&/g', r's/a/\\/g',
                   's/a/first\\\nsecond/', 'y/abc/XYZ/', 'y#abc#bca#', r'y/x\//A:/',
                   '1a\\\nafter', '2i\\\nbefore', '2c\\\nchanged', '1,3c\\\nsection',
                   '2,$c\\\nrest', '1a\\\nfirst\\\nsecond\n3d', '2a\\\nqueued\n2d'):
        s.check([script], WORDS)
    for script in ('s/a/&&/gp', 's/abc/ABC/p;s/ABC/DONE/p', '2p;2p', '2=', '2,4p;3q',
                   'l', '1a\\\nafter', '2i\\\nbefore', '1,3c\\\nsection'):
        s.check(['-n', script], WORDS)
    s.check(['-n', 'l'], b'\a\b\t\r\v\f\\$\x01\x1b\x7f\n' + b'abcdefghijklmnopqrstuvwxyz' * 6 + b'\n')
    s.check(['-n', 'l'], ('中' * 30 + '\n' + 'a\u0301' * 59 + '\n' + 'a' * 52 + '\u0080\n').encode(),
            locale='en_US.UTF-8' if sys.platform == 'darwin' else 'C.UTF-8')
    s.check(['y/abc/bca/'], b'abcab\n\nabc')
    s.check(['1a\\\nqueued\n1q'])
    s.check(['1a\\\nqueued\n1N\nP'])
    s.check(['2,4!c\\\nother'])


def regex(s):
    for script in (r's/\([a-z]*\)\([0-9][0-9]*\)/\2:\1/g', r's/\(a\)\1/X/g',
                   r's/\([ab]\)\([ab]\)/\2\1/g', r's/[a-z]\{2,4\}/X/g',
                   r's/a\{2\}/X/', r's/[0-9]\{1,\}/X/g', r's/./x/g', r's/[^a-z ]/X/g',
                   r's/[-a]/X/g', r's/[]a]/X/g', r's/[^]]/X/g', r's/[[:space:]][[:space:]]*/_/g',
                   r's/a*/X/g', r's/b*/X/g', r's/[^a]*/Y/g', r's/^/S/g', r's/$/E/g',
                   r's/^$/empty/', r's/.*/<&>/g', r's/a*/X/2', 's/a/foo/;s//z/g'):
        s.check([script], WORDS + b'] -\n')
    for name in ('alpha', 'alnum', 'blank', 'cntrl', 'digit', 'graph', 'lower', 'print',
                 'punct', 'space', 'upper', 'xdigit'):
        s.check([f's/[[:{name}:]]/X/g'], bytes(range(1, 128)) + b'\n')
    for script in (r's/(a|aa)/[\1]/g', r's/([a-z]+)([0-9]+)/\2-\1/g',
                   r's/(a*)(a*)/\2-\1/g', r's/(ab)?b/<\1>/g', r's/^([a-z]+) ([a-z]+).*/\2:\1/',
                   r's/([ab])+/\1/g', r's/(a|b){2,3}/Y/g', r's/^|$/_/g', r's/(ab|a)+/(&)/g',
                   r's/([a-z]+|[0-9]+)/[\1]/g', r's/[^0-9]+/X/g', r's/(ab)?/X/g'):
        s.check(['-E', script], WORDS)
    s.check(['-E', r's/(a)(b)(c)(d)(e)(f)(g)(h)(i)/\9\8\7\6\5\4\3\2\1/'], b'abcdefghi\n')
    for script in (r's/[\]/X/g', r's/[\/]/X/g'):
        s.check([script], b'ab\\/x\n')
    s.check(['-n', r'/^a/s//A/p;s/qq/z/;s//never/p'], WORDS)
    # Bare UTF-8 selects byte matching on macOS, unlike en_US.UTF-8.
    for loc in (('UTF-8', 'en_US.UTF-8') if sys.platform == 'darwin' else ('C.UTF-8',)):
        s.check([r's/./X/g'], 'naïve 猫 café\n'.encode(), locale=loc)


def flow(s):
    for script in ('h;g', 'x', 'H;g', 'G', '1h;2g;3G', 'h;s/a/A/;x;G', '1!G;h;$!d',
                   'N', 'N;P', 'N;P;D', '$!N;P;D', 'N;D', 'n;p', 'n;d',
                   '1h;1!H;$!d;g', 'N;s/\\n/|/', 'N;y/\\n/:/', 'N;/alpha\\nbeta/p',
                   '1b\ns/a/X/g', '2,4b end\ns/a/X/g\n:end\np',
                   's/alpha/A/\nt hit\nb\n:hit\ns/A/changed/',
                   ':join\n$!{\nN\nb join\n}\ns/\\n/:/g',
                   ':loop\ns/aa/a/\nt loop', 's/a/A/\nt\ns/e/E/g'):
        s.check([script], LINES + b'aaaaa\n')
    for script in ('h;n;G;p', 'N;P;D', '$!N;P;D', 'N;=;p', 'p;n', '1!H;1h;${\ng\np\n}',
                   's/a/A/\nt hit\nb\n:hit\nt fail\np\nb\n:fail\n='):
        s.check(['-n', script], WORDS)
    s.check(['-n', 'N;p'], b'alone\n')
    s.check(['N'], b'alone')


def files(s):
    inputs = {'a': b'left\nfirst', 'empty': b'', 'other name': b'right\nlast\n', '-dash': b'--\n'}
    for script in ('', '=', '$p', '2,3d', '1!p', '2N', 'N;P;D', '2q', '3,$s/i/I/g'):
        s.check([script, 'a', 'empty', 'other name', 'empty'], b'', files=inputs)
    s.check(['--', '2d', '-dash', 'a'], b'', files=inputs)
    s.check(['s/i/I/g', 'a', '-', 'other name'], b'stdin\n', files={**inputs, '-': b'dash\n'})
    s.check(['1r more'], files={'more': b'detail 1\ndetail 2\n'})
    s.check(['1r more'], files={'more': b'no newline'})
    s.check(['2r missing'])
    s.check(['-n', '1r more\n2d\n3p'], files={'more': b'a\nb\n'})
    s.check(['-n', '1w first\n$p'])
    s.check(['w new file'])
    s.check(['2,3w target'], files={'target': b'old content\n'})
    s.check(['99w target'], files={'target': b'old content\n'})
    s.check(['-n', 's/alpha/a/gw changed'], WORDS + b'\nalpha alpha')
    s.check(['-n', '1w one\n2w two\n3w one'])
    s.check(['-n', '1r more\n1a\\\ntext\n1p'], files={'more': b'first\n'})
    if s.gnu:
        s.check(['-s', '-n', '1p;$p', 'a', 'empty', 'other name'], b'', files=inputs)
        s.check(['--separate', '=', 'a', 'other name'], b'', files=inputs)
        s.check(['-n', 'F', 'a', 'other name'], b'', files=inputs)
        s.check(['--follow-symlinks', 'F', 'link'], b'', files=inputs, links={'link': 'a'})
        s.check(['R more'], files={'more': b'first\nsecond\nthird'})
        s.check(['N;W first'])
        s.check(['-n', 'p', '-', '-'], WORDS)
    else:
        s.check(['-a', '99w target'], files={'target': b'old content\n'})
        s.check(['-a', '2w target'], files={'target': b'old content\n'})


def inplace(s):
    # Each invocation gets a fresh directory. Compare both the rewritten files
    # and every backup, including the no-change and empty-file cases.
    inputs = {'one.sh': b'alpha\nbeta\n', 'empty': b'', 'two words': b'alpha 2\nend'}
    names = list(inputs)
    bare = ['-i'] if s.gnu else ['-i', '']
    backup = ['-i.orig'] if s.gnu else ['-i', '.orig']
    for script in ('s/alpha/new/g', '2d', '$s/$/!/', 's/not-found/X/', '1,2c\\\nreplaced'):
        s.check([*bare, script, *names], b'', files=inputs)
        s.check([*backup, script, *names], b'', files=inputs)
    s.check(['-n', *backup, '1p', *names], b'', files=inputs)
    s.check([*backup, 's/alpha/NEW/', 'two words'], b'', files={**inputs, 'two words.orig': b'old\n'})
    s.check([*backup, 's/broken/', *names], b'', files=inputs, status=None)
    if s.gnu:
        s.check(['--in-place=.bak', '1q', *names], b'', files=inputs)
        s.check(['-ibackup-*', 's/a/A/g', 'one.sh'], b'', files=inputs)
        s.check(['--follow-symlinks', '-i', 's/a/A/g', 'link'], b'', files=inputs, links={'link': 'one.sh'})
        s.check(['-i', 's/a/A/g', 'link'], b'', files=inputs, links={'link': 'one.sh'})
    else:
        s.check(['-I', '.bak', '2,3d', *names], b'', files=inputs)
        s.check(['-I', '', '$s/$/!/', *names], b'', files=inputs)
        s.check(['-i.bak', 's/beta/B/', 'one.sh'], b'', files=inputs)


def errors(s):
    # sed and fsed identify themselves differently in diagnostics. stdout,
    # status and files must still agree byte for byte, even on partial output.
    s.check([], status=None if s.gnu else 0)
    for args in (['-e'], ['-f'], ['--no-such-option'], ['-f', 'missing'], ['s/a/'],
                 ['s'], ['s/a/b/u'], ['s/a/b/0'], ['s/a/b/gg'], [r's/a/\1/'],
                 ['s/[a/b/'], ['s/x/y/w'], ['y/ab/z/'], ['y/a/b'], ['{'], ['}'],
                 ['1,2,3d'], ['1,2q'], ['?'], ['//p'], ['s//b/'], ['b missing'],
                 ['t missing'], ['-E', 's/(/X/'], ['1,/notclosed'], ['p', 'absent'],
                 ['p', 'left', 'absent', 'right'], ['p', 'left', 'right', 'absent']):
        s.check(args, files={'left': b'one\n', 'right': b'two\n'}, status=None)
    if s.gnu:
        for args in (['0p'], ['0,3d'], ['s/a/b/22g3'], ['--sandbox', 'w out'],
                     ['--sandbox', 'r file'], ['--sandbox', 'e printf blocked'],
                     ['--follow-symlinks', '-i', 'F', 'missing']):
            s.check(args, status=None)
    else:
        for args in (['1~2p'], ['2,5='], ['s/a/b/2g'], ['s/a/b/g2'], ['-i', '', 's/x/y/']):
            s.check(args, status=None)


def stream(s):
    for data in (b'', b'\n', b'\n\n', b'last', b'one\ntwo', b'one\ntwo\n',
                 b'alpha\r\nbravo\r\nlast\r', b'left\x00right\nnext\n', b'a\xffb\nc\x80'):
        for script in ('', 'p', 's/a/A/g', 's/$/!/', '$d'):
            s.check([script], data)
    for script in ('s/./X/g', 's/.*$/X/', 's/$/!/g', '/left$/p', '/^right/p', '/right/p'):
        s.check([script], b'left\0right\nnext\n')
    for script in ('y/abc/bca/', r'y/\n/:/'):
        s.check([script], b'first\n' + b'abca' * 32767 + b'\nabc\nlast')
    if not s.gnu:
        for script in ('N;s/a*/#&/g', 'N;s/^/#/', 'N;s/a*/#/', 'N;s/.$/!/', 'N;s/a*/+&/2'):
            s.check([script], b'\nmore\na\nnext\naa\nline\n')
    # Check boundaries on either side of common input and output chunk sizes.
    for n in (4095, 4096, 4097, 65535, 65536, 65537, 131071, 131072, 131073, 1048579):
        data = b'x' * (n - 3) + b'end\nmid\nafter end'
        s.check(['s/end/<&>/g'], data)
        s.check(['-n', '1h;3G;3p'], data)
    # Candidates straddle mask blocks and the last bytes of a read.
    # Matching endpoints alone are insufficient. The second start can
    # overlap the first, and replacement bytes must never be searched.
    edges = (0, 1, 62, 63, 64, 65, 126, 127, 128, 131068, 131071, 131072)
    spans = b''.join(b'x' * n + b'aaabaXaba\n' for n in edges) + b'aabaaaba'
    for script in ('s/aba/aba!/g', 's/aba/XYZ/g', 's/aba//g', 's/aba/!/2',
                   's/aa/AAA/g', 's/a/A/g'):
        s.check([script], spans)
    for gap in (62, 63, 64, 65, 127):
        needle = 'a' + 'b' * gap + 'a'
        data = (b'a' * 63 + needle.encode() + b'a' * 130 + b'\n') * 3
        s.check(['s/' + needle + '/hit/g'], data)
    # Exercise both sides of the complete-record batches. The final group
    # is deliberately incomplete and the input crosses multiple reads.
    for size in (131070, 131071, 131072):
        data = b'a' * size + b'\nb\nc\n' + b'd\n' * 66000 + b'e\nf'
        for script in (r'N;s/\n/:/;p', r'N;N;=;P', r'N;P;D',
                       '2,65536p', '/^b/,/^e/!p'):
            s.check(['-n', script, 'large'], b'', files={'large': data})
        for args in (['s/aa/a/g'], ['s/aa/ba/g'], ['s/aa/aaa/g'], ['y/abd/bda/'],
                     ['-e', '/^a/d', '-e', '/^d/d']):
            s.check([*args, 'large'], b'', files={'large': data})
        if s.gnu:
            s.check(['-nz', r'N;N;s/\x00/:/g;p', 'records'], b'',
                    files={'records': data.replace(b'\n', b'\0')})
    rng = random.Random(20261229)
    data = b''.join(b'%s [%06d] %s\t%s \n' % (
        rng.choice([b'warn', b'info', b'crit', b'debug']), i,
        rng.choice([b'/src/util.c', b'/srv/a b/index.html', b'file', b'notes.md']),
        b'x' * rng.randrange(0, 160)) for i in range(12000))
    s.check(['-nE', r'/^(warn|crit) /s/^([^ ]+) \[([0-9]+)\] ([^\t]+).*/\2 \1 \3/p'], data)
    s.check(['-e', '/^debug/d', '-e', 's|/src/|/project/|g', '-e', 's/[[:space:]]*$//'], data)
    s.check(['2q'], data)
    s.check(['-n', '1p;$p', 'events'], b'', files={'events': data})


def gnu_extensions(s):
    # An empty trip through a repeated nullable group can exit with
    # different captures from the consuming trip at the same offset.
    for pattern, data in ((r'(.(a*)+)+', b'xxa\nxaa\n'),
                          (r'(.(a*)+)*', b'xxa\nxaa\n'),
                          (r'(([ab]?)*|.){1,2}', b' b\n'),
                          (r'^((a?|[ab])?)*[ab]+.', b'abaa\n')):
        s.check(['-E', rf's/{pattern}/(&:\1:\2)/g'], data)
    # A consuming outer star can restore earlier captures on an empty
    # subgroup. Check byte positions as well as the replacement text.
    for pattern, data in ((r'([ab](a*)+.|a+)*', b'aabb\nabbb\naabab\n'),
                          (r'((a*)?b)*', b'abb!aabbb!bb\n'),
                          (r'(.(a*)?)*', b'aabb\nxaa\n'),
                          (r'(.(a*)?)+', b'aabb\nxaa\n'),
                          (r'(.(a*))*', b'aabb\nxaa\n')):
        s.check(['-E', rf's/{pattern}/(&:\1:\2)/g'], data)
    s.check(['--debug', '-E', r's/([ab](a*)+.|a+)*/(&:\1:\2)/g'], b'aabb\nabbb\n')
    s.check([r's/\(.\(a*\)\+.\)*/(&:\1:\2)/g'], b'aabb\nabbb\n')
    s.check(['-E', r's/((((((((.)(a*)?)*))))))/(&:\1:\2:\9)/g'], b'aabb\nxaa\n')
    # With NUL-delimited input, multiline dot and negative brackets
    # exclude LF too. The anchors still use the record separator.
    multi = b'xx\nzz\0ab\ncc\0'
    for pattern in ('.', '[^a]', '^.', '.$', '[[:space:]]'):
        s.check(['-zE', f'N;s/{pattern}/X/gm'], multi)
    s.check(['-zE', 'N;s/./X/g'], multi)
    for pattern in (r'\S', r'\W', r'\x00', r'z\x00a', r'[z\x00a]+', r'[[:cntrl:]]',
                    r'\`', r"\'"):
        s.check(['-zE', f'N;s/{pattern}/X/gm'], multi)
    s.check(['-zE', r'N;s/z\x00a/X/g'], multi)
    s.check(['-E', r'N;s/z\na/X/gm'], b'zz\nab\n')
    # A boolean address can see the join. Reusing the same expression
    # in a substitution must enforce the boundary again.
    s.check(['-nzE', r'N;/z\x00a/Mp'], multi)
    s.check(['-zE', r'N;/z\x00a/Ms//X/'], multi)
    s.check(['-zE', r'N;s/[[:cntrl:]]*/X/gm'], multi)
    # A rejected empty match at the end of a segment must not hide
    # the first match in the next one.
    for mode in ('gm', '2m'):
        s.check(['-zE', rf'N;s/((x*)?y)*\2(.*)/X/{mode}'], b'xxyyxx\0xxyyxxx\0')
    # GNU addresses only need a span. Substitutions must replay the
    # chosen span even when the replacement contains no references.
    data = b'aabb\nbb\naabbaa\n'
    s.check(['-n', '-E', r'/^((a*)?b)*\2$/p'], data)
    s.check(['-n', '-E', r'/^((a*)?b)*\2$/s//(&:\1:\2)/p'], data)
    s.check(['-E', r's/((a*)?b)*\2/X/g'], data)
    s.check(['--debug', '-E', r's/((a*)?b)*\2/(&:\1:\2)/g'], data)
    s.check([r's/\(\(a*\)\?b\)*\2/(&:\1:\2)/g'], data)
    s.check(['-E', r's/((a*)?b)*\2/(&:\1:\2)/gI'], b'aAbb\nbB\naABBaA\n')
    s.check(['-E', r's/()()()()()()()((a*)?b)*\9\9/(&:\8:\9)/g'], data + b'aabbaaaa\n')
    # An empty capture on a sibling branch can select the initial span.
    # An address accepts that span, but substitution needs a valid path.
    starts = b'ab\naab\ncb\nx\n\naba\naaba\nb\nbb\naba aba\n'
    s.check(['-E', r's/((a*)?b)*\2/X/g'], starts)
    s.check(['-n', '-E', r'/((a*)?b)*\2/p'], starts)
    s.check(['--debug', '-E', r's/((a*)b)*\2/(&:\1:\2)/g'], starts)
    s.check([r's/\(\(a*\)\?b\)*\2/X/g'], starts)
    s.check(['-E', r's/()()()()()()()((a*)?b)*\9\9/(&:\8:\9)/g'], starts)
    # The rest of the expression must still match. A consuming prefix
    # ends the opportunity to use a sibling capture. A zero-width
    # assertion still leaves the group structurally reachable.
    s.check(['-E', r's/((a*)?b)*\2$/[&]/'], starts)
    s.check(['-E', r's/x((a*)?b)*\2/[&]/g'], b'xxb\nxa\nxaxba\nxxaba\n')
    s.check(['-n', '-E', r'/((^)b)*\2x/p'], b'x\nzx\nzxx\nbx\n')
    # Check GNU references to nonempty groups at both ends of a finite
    # interval. Intermediate copies can still supply replacement text.
    extensions = b'report.csv.csv\narchive.tar.gz.gz\nindex.html\n'
    for mode in ([], ['--posix']):
        s.check([*mode, '-E', r's/(([.][^.]+){0,2})\2$/\1/'], extensions)
    s.check([r's/\(\([.][^.]\+\)\{0,2\}\)\2$/\1/'], extensions)
    paths = b'src/src/file\nsrc/lib/lib/file\nsrc/lib/gen/gen/file\nsrc/lib/file\n'
    s.check(['-E', r's#^(([^/]+/){1,3})\2#\1#'], paths)
    s.check(['-nE', r'\#^(([^/]+)/){1,3}\2/#p'], paths)
    s.check(['-E', r's/^([a-z]){0,2}(\1|z)$/[\1:\2]/'], b'aa\nabb\naz\nz\nbaz\n')
    s.check(['-E', r's/^([a-z]){0,2}([0-9])\2$/[\1:\2]/'], b'a11\nab22\n')
    s.check(['-E', r's/^([a-z]){0,2}$/[\1]/'], b'a\nab\nabc\n')
    s.check(['-E', r's/^(([a-z]){0,2}:)*\2$/[\1:\2]/'], b'a:a\nab:b\na:bc:c\nab:c:c\n')
    s.check(['-E', r's/^()()()()()()()()([a-z]){0,3}\9$/[\9]/'], b'aa\nabb\nabcc\n')
    # A skipped alternative keeps the preceding capture. The second case
    # exercises the final packed slot alongside raw and replay histories.
    s.check(['-E', r's/^(([ab])|c){1,4}\2$/[\1:\2]/'], b'aa\naca\nacca\nabcb\naccca\n')
    s.check(['-E', r's/^((a*)?b)*\2()()()()()()([xy]){0,3}\9$/[\1:\2:\9]/'],
            b'bbxyyy\nbxxyy\nbxx\nabaxyxx\nabbaxxyy\n')
    # Several copies can close at the same byte. GNU can use only the
    # first such close to validate a reference on the selected span.
    initials = b'\na\naa\nabb\nabba\nccc\nz\naz\naaz\n'
    for mode in ([], ['--posix']):
        s.check([*mode, '-E', r's/^([[:alpha:]]?){0,2}\1$/[\1]/'], initials)
    s.check([r's/^\([[:alpha:]]\?\)\{0,2\}\1$/[\1]/'], initials)
    s.check(['-E', r's/^([ab]?){0,2}\1$|^z$/[\1]/'], initials)
    # An empty initial reference can select an address without yielding
    # a valid capture history for the substitution using that address.
    s.check(['-nE', r'/^([ab]?){2}\1$/p'], initials)
    s.check(['-E', r's/^([ab]?){2}\1$/[&:\1]/'], initials)
    labels = b':\na:\na:a\nab:b\nabb:b\naa:aa\naaa:a\naaa:aa\naaaa:aa\nab:b:b\n'
    s.check(['-E', r's/^(a{0,2}){2}:\1$/[\1]/'], labels)
    s.check(['-E', r's/^([ab]+){0,2}:\1$/[\1]/'], labels)
    s.check(['-E', r's/^(([ab]?){0,2}:)*\2$/[\1:\2]/'], labels)
    s.check(['-E', r's/^()()()()()()()()([ab]?){0,3}:\9$/[\9]/'], labels)
    # The search may visit a later start at the same byte.
    s.check(['-E', r's/([ab]?){0,2}\1/[&:\1]/g'], b'aa bbb aaa zabb\nababa\n')
    s.check(['-E', r's/^([ab]?){0,2}$/[\1]/'], initials)
    # These outer captures also retain nested histories across copies.
    s.check(['-E', r's/^(((a?)|b){0,2}b)+\2$/[&:\1]/g'], b'baba\nbabba\nbbbbb\n')
    s.check(['-E', r's/^((a?){1,3}b|a)*\2$/[&:\1]/g'], b'aba\nbab\nabab\n')
    # The length of a subsequent capture may vary during replay.
    s.check(['-E', r's/^(b?a+){1,2}\1(.+)/[&:\1]/g'], b'aaaabbb\n')
    s.check(['-E', r's/^b((a*){1,2}a){1,2}\2(a*)/[&:\1]/g'], b'baaa\n')
    # A local bypass for a required copy restores the original offsets.
    s.check(['-E', r's/((a*){1,2}b)*\2/(&:\1:\2)/g'], b'abab\nbabab\n')
    s.check(['-E', r's/((a*)?b)*(a*){1,2}\3/(&:\1:\2:\3)/g'], b'aba\nbababa\n')
    # Empty copies can also restore a preceding outer group. Keep
    # these distinct from an immediately preceding consuming copy.
    bounds = b'bb\nbba\nbbb\nbaab\nabab\nbabab\n'
    s.check(['-E', r's/((a*){1,2}b)*\2/(&:\1:\2)/g'], bounds)
    s.check(['-E', r's/((a*){1,2}b)*\2/(&:\1:\2)/gI'], bounds.upper())
    s.check([r's/\(\(a*\)\{1,2\}b\)*\2/(&:\1:\2)/g'], bounds)
    s.check(['-nE', r'/^(($)X)?\2b/p'], b'b\nx\n')
    s.check(['-nE', r'/(^()X)?\2b/p'], b'ab\nx\n')
    # A single required copy and its optional successor can close
    # at the same byte. Only the required copy may supply a suffix
    # to a backreference. Empty copies retain their rollback.
    pair = b'aaba\naaaba\naabaa\naabaaba\nbaab\nbb\nbba\nbbb\n'
    s.check(['-E', r's/((a*){1,2}b)*\2/(&:\1:\2)/g'], pair)
    s.check([r's/\(\(a*\)\{1,2\}b\)*\2/(&:\1:\2)/g'], pair)
    s.check(['-E', r's/((a*){1,2}b)*\2/(&:\1:\2)/gI'], pair.upper())
    s.check(['-nE', r'/((a*){1,2}b)*\2$/p'], pair)
    fields = (b':\n::\nA:\nA:A\nAA:A\nAB:B\nAB:AB\nABC:BC\nAA:AA\n'
              b'AB:CD:D\nAB:BC:BC\nAB:CD::\nABC:DEFG:FG\nAA:A-tail\nAB:B-tail\nAB:ABC:BC\n')
    for mode in ([], ['--posix']):
        s.check([*mode, '-E', r's/^(([A-Z]*){1,2}:)*\2$/[&:\1:\2]/'], fields)
    s.check(['--debug', '-E', r's/^(([A-Z]{0,2}){1,2}:)*\2$/[&:\1:\2]/'], fields)
    s.check(['-E', r's/^(([A-Z]*){1,2}:)*\2(.*)$/[&:\1:\2:\3]/'], fields)
    s.check(['-E', r's/^()()()()()()()(([A-Z]*){1,2}:)*\9$/[&:\8:\9]/'], fields)
    s.check(['-E', r's/^(([A-Z]*){1,2}::)*\2$/[&:\1:\2]/'], fields.replace(b':', b'::'))
    # Ambiguous separators, an alternate arm, or a suffix that can
    # change length may transfer bytes to a different iteration.
    s.check(['-E', r's/(([ab]*){1,2}b)*\2/[&:\1:\2]/g'], b'baba\nbabab\n')
    s.check(['-E', r's/((a*){1,2}b|a)*\2/[&:\1:\2]/g'], b'aaba\n')
    s.check(['-E', r's/b*((a{0,2}){1,2}b[ab]*)*b?\2$/[&:\1:\2]/g'], b'baaba\n')
    s.check(['-E', r's/b*((([1a]{0,2}){1,2}b[ac])*b)?a?\3$/[&:\1:\2]/g'], b'baabcba\n')
    # A raw empty capture may already have a valid path to the selected
    # end. A longer replay must be able to resume its continuation.
    rolled = b'abba\nabbaa\naabbaa\nabbba\nabb\nbb\nbba\naaba\nabaaba\n'
    for mode in ([], ['--posix']):
        s.check([*mode, '-E', r's/((a*){1,2}b)*\2(a*)/(&:\1:\2:\3)/g'], rolled)
    s.check([r's/\(\(a*\)\{1,2\}b\)*\2\(a*\)/(&:\1:\2:\3)/g'], rolled)
    s.check(['-E', r's/((a*){1,2}b)*\2(.*)/(&:\1:\2:\3)/gI'], rolled.upper())
    s.check(['--debug', '-E', r's/((a*){1,2}b)*\2(.?)/(&:\1:\2:\3)/g'], rolled)
    s.check(['-nE', r'/((a*){1,2}b)*\2(.*)/s//(&:\1:\2:\3)/p'], rolled)
    s.check(['-zE', r's/((a*){1,2}b)*\2(a*)/(&:\1:\2:\3)/g'], rolled.replace(b'\n', b'\0'))
    s.check(['-E', r's/()()()()()()()((a*){1,2}b)*\9a?/[&:\8:\9]/g'], rolled)
    # A character loop can absorb a replay if it accepts the whole
    # prefix. Returning only its first byte to the loop is insufficient.
    fields = (b'ab::ab\nab::abbb\na::ab\nba::ba\nba::baa\nb::b\nab::aa\nbb::ab\n'
              b'ab::abX\nbb::bb\nba::bba\nabab::abab\nab::abab\nab::aab\n')
    for tail in ('a*b*', 'a*b*.*', 'a*(.*)', '[ab]*', '.*', 'b*a*', 'a?b*'):
        s.check(['-E', rf's/^(([ab]*){{1,2}}:)*\2{tail}/[&:\1:\2]/'], fields)
    # A grouped character loop may return to its split. A skippable
    # group has no back edge even when its first atom repeats.
    for tail in ('(a)*b*', '(a*)?.*'):
        s.check(['-E', rf's/^(([ab]*){{1,2}}:)*\2{tail}/[&:\1:\2]/'], fields)
    # Intervening and preceding variable terms can reach the same byte.
    s.check(['-E', r's/((a*){1,2}b)*a*\2(a*)/(&:\1:\2:\3)/g'], b'abba\n')
    s.check(['-E', r's/^b*(([ab]{0,2}){1,2}b)*\2(a?)/[&:\1:\2]/g'], b'babba\n')
    s.check(['-E', r's/^(([^:]*){1,2}:)*\2(.*)/[&:\1:\2:\3]/'],
            'ång::ång\nΣ::Σ\n'.encode(),
            locale='en_US.UTF-8' if sys.platform == 'darwin' else 'C.UTF-8')
    # An earlier match with a nonempty capture remains eligible.
    s.check(['-E', r's/((a*)?b)*\2(a*)/(&:\1:\2:\3)/g'], rolled)
    # A suffix may absorb a change in the length of an empty reference.
    # Use the new captures only if the winning span is unchanged.
    replay = b'xxyyxx\nxxyyxxx\nxyyxxyy\nxyy\nyy\nxxyy\nyxy\n'
    for tail in (r'(.*)', r'(xx)?', r'(.?)', r'(.*)\1'):
        s.check(['-E', rf's/((x*)?y)*\2{tail}/(\2:&:\1:\3)/g'], replay)
    s.check(['--debug', '-E', r's/((a*)?b)*\2.*/\1/'], b'abba\naabb\naabbaa\n')
    s.check(['-nE', r'/((x*)?y)*\2(.*)/s//(\2:&:\1:\3)/p'], replay)
    s.check(['-E', r's/()()()()()()()((x*)?y)*\9.*/(\8:&:\9)/g'], replay)
    # The preferred path closes a later optional capture empty.
    # Its restored range can validate an earlier reference on the
    # selected span. The shorter inputs lack that later close.
    optional = (b'abbabb\nabbab\nabba\nabbba\nabbabbb\nabbabbbb\naabbaabb\n'
                b'aaabbaaabb\nabbabbabb\nabbbabb\nbabbabb\nabbabba\nabbabbab\n')
    for tail in ('(b*)', '(b+)', '(bb)?', '(b{0,2})', '(b*)$'):
        s.check(['-E', rf's/((a*)?b)*\2{tail}/(&:\1:\2:\3)/g'], optional)
    s.check([r's/\(\(a*\)\?b\)*\2\(b*\)/(&:\1:\2:\3)/g'], optional)
    s.check(['--posix', '-E', r's/((a*)?b)*\2(b*)/(&:\1:\2:\3)/g'], optional)
    s.check(['-nE', r'/((a*)?b)*\2(b*)/s//(&:\1:\2:\3)/p'], optional)
    s.check(['--debug', '-E', r's/((a*)?b)*\2(b*)/(&:\1:\2:\3)/gI'], optional.upper())
    s.check(['-zE', r's/((a*)?b)*\2(b*)/(&:\1:\2:\3)/g'], optional.replace(b'\n', b'\0'))
    s.check(['-E', r's/()()()()()()()((a*)?b)*\9b*/(&:\8:\9)/g'], optional)
    s.check(['-E', r's/^(([a-z]{0,4})?::)*\2(:*)$/[&:\1:\2:\3]/'],
            b'foo::::foo::::\na::::a::\nx::::::x::::\nbar::::bar::::::\nabc::::xy::::\n')
    s.check(['-E', r's/^(([^:]*)?:)*\2(:*)$/[&:\1:\2:\3]/'],
            'ång::ång::\nΣ::Σ::\nΣ::Σ:\n'.encode(),
            locale='en_US.UTF-8' if sys.platform == 'darwin' else 'C.UTF-8')
    # A shifted outer capture, a different branch or a position test
    # can leave the same span without validating the earlier reference.
    s.check(['-E', r's/(b(a*)?b?b)*\2b*b?/[&:\1:\2]/g'], b'abbbabbbabbb\n')
    s.check(['-E', r's/((a|b|)?b|a)*.?\2b*(a*)/[&:\1:\2:\3]/g'], b'aabbaabb\n')
    s.check(['-E', r's/((a*)?b)*\2(b+|$)/[&:\1:\2:\3]/g'], b'abbabb\n')
    s.check(['-E', r's/((a*)?b)*\2\B(b*)/[&:\1:\2:\3]/g'], b'abbabbX\n')
    s.check(['-E', r's/((a*)?b)*\2b.*/[&:\1:\2]/g'], b'abbbab\n')
    # The restored reference itself fits. It can still use a character
    # required by the next term. Retain the earlier capture as well.
    continuation = (b'abbabba\nabbabbabb\nabbabbabbabb\nabba\nabbabb\nabbba\n'
                    b'abbbabbba\nabbabbba\nabbabbbabb\naabbaabbaa\n'
                    b'aabbaabbaabb\nabbabbX\nabbabbababa\nbb\nab\n')
    for mode in ([], ['--posix']):
        s.check([*mode, '-E', r's/((a*)?b)*\2b*ab*/(&:\1:\2)/g'], continuation)
    s.check([r's/\(\(a*\)\?b\)*\2b*ab*/(&:\1:\2)/g'], continuation)
    s.check(['-E', r's/((a*)?b)*\2(b*)a(b*)/[&:\1:\2:\3:\4]/g'], continuation)
    s.check(['-E', r's/((a?)?b)*\2b{0,3}(a+)/[&:\1:\2:\3]/g'], continuation)
    s.check(['-E', r's/((a|)?b)*\2b*(a|aa)/[&:\1:\2:\3]/g'], continuation)
    s.check(['-nE', r'/((a*)?b)*\2(b*ab*)/s//[&:\1:\2:\3]/p'], continuation)
    s.check(['--debug', '-E', r's/((a*)?b)*\2(b*ab*)/[&:\1:\2:\3]/gI'], continuation.upper())
    s.check(['-zE', r's/((a*)?b)*\2b*ab*/[&:\1:\2]/g'], continuation.replace(b'\n', b'\0'))
    s.check(['-E', r's/()()()()()()()((a*)?b)*\9b*a+/[&:\8:\9]/g'], continuation)
    s.check(['-E', r's/^(([^:]*)?:)*\2(:*)([^:]+):*$/[&:\1:\2:\3:\4]/'],
            'ång::ång::ång\nΣ::Σ::Σ::\nΣ::Σ:\nx:::x::x:\n'.encode(),
            locale='en_US.UTF-8' if sys.platform == 'darwin' else 'C.UTF-8')
    # A successful positional retry still wins. Multiple references
    # cannot be identified from the visit number alone.
    s.check(['-E', r's/((a*)?b)*\2(.*)/[&:\1:\2:\3]/g'], continuation)
    s.check(['-E', r's/((a*)?b)*\2b*(a+)/[&:\1:\2:\3]/g'], b'abbabbaa\n')
    s.check(['-E', r's/((a*)?b)*\2(.+)\2/[&:\1:\2:\3]/g'], b'abba\nabbb\nbb\nbaba\n')
    # In a consuming star, two mandatory copies can close at the
    # same offset before the optional tail. A later copy cannot
    # rescue a rejected reference, even with a variable suffix.
    labels = b':\nA:\nA:A\nAB:B\nABC:C\nABCD:CD\nABCDE:E\nABCDEF:EF\nAB:CD:D\nAB:XYZ:Z\n'
    for mode in ([], ['--posix']):
        s.check([*mode, '-E', r's/^(([A-Z]{0,2}){2,3}:)*\2$/[&:\1:\2]/'], labels)
    s.check(['-nE', r'/^(([A-Z]{0,2}){2,3}:)*\2$/p'], labels)
    s.check([r's/^\(\([A-Z]\{0,2\}\)\{2,3\}:\)*\2$/[&:\1:\2]/'], labels)
    s.check(['-E', r's/^(([A-Z]{0,2}){2,4}:)*\2$/[&:\1:\2]/'], labels)
    for copies in ('{0,2}', '{2}', '{2,3}'):
        s.check(['-E', rf's/^(([A-Z]{{0,2}}){copies}:)*\2(.*)$/[&:\1:\2:\3]/'], labels)
    s.check(['-E', r's/^()()()()()()()(([A-Z]{0,2}){2,3}:)*\9$/[&:\8:\9]/'], labels)
    # A conditionally empty arm cannot skip its assertion. A lone
    # required copy can still restore a capture via a local bypass.
    s.check(['-E', r's/^((^a?){0,2}a?b)*\2\2|ba/[&:\1:\2]/g'], b'bb\nbbb\nbba\n')
    s.check(['-E', r's/((a*){1,2}b)*\2.*/[&:\1:\2]/g'], b'bb\nbba\nbbb\n')
    # The final empty alternative can skip a region prefix. Two copies
    # may close at the same byte. Only the first close can supply the
    # reference, even when the file name can absorb the remaining bytes.
    paths = (b'node/\nus-node/us-\nus-eu-node/eu-\neu-us-node/us-\neu-eu-us-node/us-\n'
             b'us-node/us-cache\nus-eu-node/eu-cache\nus-eu-node/us-log\neu-node/us-eu-node/eu-\n')
    for mode in ([], ['--posix']):
        s.check([*mode, '-E', r's#^((eu-|us-|){2,3}node/)*\2$#[\1|\2]#'], paths)
    s.check([r's#^\(\(eu-\|us-\|\)\{2,3\}node/\)*\2$#[\1|\2]#'], paths)
    s.check(['-nE', r'\#^((eu-|us-|){2,3}node/)*\2$#p'], paths)
    for copies in ('{0,2}', '{2}', '{2,3}'):
        s.check(['-E', rf's#^((eu-|us-|){copies}node/)*\2(.*)$#[\1|\2|\3]#'], paths)
    s.check(['--debug', '-E', r's#^(([a-z]{2}-|){2,3}node/)*\2(.*)$#[\1|\2|\3]#'], paths)
    s.check(['-E', r's#^()()()()()()()((eu-|us-|){2,3}node/)*\9$#[\8|\9]#'], paths)
    # A lone required copy keeps its rollback path. An alternative
    # that consumes bytes cannot act as an unconditional bypass.
    s.check(['-E', r's#^((eu-|us-|){1,2}node/)*\2(.*)$#[\1|\2|\3]#'], paths)
    s.check(['-E', r's#^((eu-|us-){2,3}node/)*\2(.*)$#[\1|\2|\3]#'], paths)
    for body in ('a|ab|', 'a|ab'):
        s.check(['-E', rf's/^(({body}){{0,2}}a?b)*\2\2|ba/[&:\1:\2]/g'], b'bb\nbba\nab\nba\naaba\n')
    # An optional next character can transfer bytes between iterations.
    # The outer capture on baaba is baab, including the initial b.
    for body in ('a|b|', '[ab]|'):
        s.check(['-E', rf's/(({body}){{2,4}}b?b)*\2$/[&:\1:\2]/g'], b'baaba\nbaab\nabba\n')
    # A leading or interior empty branch lets a later copy close first.
    # The earlier copy can reach the same position by skipping that branch.
    for prefixes in ('|eu-|us-', 'eu-||us-'):
        for copies in ('{0,2}', '{2}', '{2,3}'):
            s.check(['-E', rf's#^(({prefixes}){copies}node/)*\2(.*)$#[\1|\2|\3]#'], paths)
        s.check(['-nE', rf'\#^(({prefixes}){{2,3}}node/)*\2$#p'], paths)
    s.check(['--posix', '-E', r's#^((|eu-|us-){2,3}node/)*\2$#[\1|\2]#'], paths)
    s.check([r's#^\(\(\|eu-\|us-\)\{2,3\}node/\)*\2$#[\1|\2]#'], paths)
    s.check(['--debug', '-E', r's#^((|eu-|us-){2,3}node/)*\2(.*)$#[\1|\2|\3]#'], paths)
    s.check(['-E', r's#^()()()()()()()((|eu-|us-){2,3}node/)*\9$#[\8|\9]#'], paths)
    # Reset history on a new iteration. A single required copy keeps
    # its existing rollback path.
    s.check(['-E', r's/^((|a){3,4}b)*b?\2\2/[&:\1:\2]/g'], b'ab\naab\nabb\naaaab\nbabba\n')
    s.check(['-E', r's#^((|eu-|us-){1,2}node/)*\2(.*)$#[\1|\2|\3]#'], paths)
    # An assertion consumes no bytes only when the branch succeeds.
    # A failed assertion must leave the previous captures alone.
    for prefixes in ('^|eu-|us-', 'eu-|^|us-'):
        for copies in ('{2}', '{2,3}'):
            s.check(['-E', rf's#^(({prefixes}){copies}node/)*\2(.*)$#[\1|\2|\3]#'], paths)
        s.check(['-nE', rf'\#^(({prefixes}){{2,3}}node/)*\2$#p'], paths)
    s.check(['--posix', '-E', r's#^((^|eu-|us-){2,3}node/)*\2$#[\1|\2]#'], paths)
    s.check([r's#^\(\(^\|eu-\|us-\)\{2,3\}node/\)*\2$#[\1|\2]#'], paths)
    s.check(['--debug', '-E', r's#^((^|eu-|us-){2,3}node/)*\2(.*)$#[\1|\2|\3]#'], paths)
    s.check(['-E', r's#^()()()()()()()((^|eu-|us-){2,3}node/)*\9$#[\8|\9]#'], paths)
    s.check(['-E', r's#^((\x5e|eu-|us-){2,3}node/)*\2(.*)$#[\1|\2|\3]#'], paths)
    s.check(['-E', r's#^((\^|eu-|us-){2,3}node/)*\2(.*)$#[\1|\2|\3]#'], paths + b'^us-node/us-cache\n')
    s.check(['-E', r's#^x((^|eu-|us-){2,3}node/)*\2(.*)$#[\1|\2|\3]#'],
            b'xnode/\nxus-node/us-cache\nxeu-us-node/us-cache\n')
    # If an arm and the next literal overlap, replay may move a byte
    # between the repeated capture and the suffix.
    s.check(['-E', r's/^((^|a|b){2,3}b)*\2(.*)$/[&:\1:\2:\3]/g'], b'abbbb\n')
    # A repeated capture inside a required outer loop can close at
    # the same byte in two sibling copies. Only the first close can
    # supply the reference. Replacement captures still follow the path.
    codes = b':\nA:\nA:A\nAB:B\nABC:C\nABCD:CD\nA:BC:B\nAB:CD:D\nAB:XYZ:Z\n'
    for mode in ([], ['--posix']):
        s.check([*mode, '-E', r's/^(([A-Z]{0,2}){2}:)+\2$/[&:\1:\2]/'], codes)
    s.check(['-nE', r'/^(([A-Z]{0,2}){2}:)+\2$/p'], codes)
    s.check([r's/^\(\([A-Z]\{0,2\}\)\{2\}:\)\+\2$/[&:\1:\2]/'], codes)
    s.check(['-E', r's/^(([A-Z]{0,2}){0,2}:){1,}\2$/[&:\1:\2]/'], codes)
    s.check(['-E', r's/^(([A-Z]{0,2}){2}:){2,}\2$/[&:\1:\2]/'], codes)
    s.check(['-E', r's/^()()()()()()()(([A-Z]{0,2}){2}:)+\9$/[&:\8:\9]/'], codes)
    s.check(['-E', r's/^(([A-Z]{0,2}){2}:)+$/[&:\1:\2]/'], codes)
    # Alternatives can reach the same position through another
    # iteration. A variable suffix can absorb a different reference.
    # Preserve separate histories in both cases.
    s.check(['-E', r's/^ab?((b?|a){2}b?a){1,}\2/[&:\1:\2]/g'], b'aabab\n')
    s.check(['-E', r's/a((b*|a){0,2}b?a)+\2$/[&:\1:\2]/g'], b'aabab\n')
    s.check(['-E', r's/a*((ab?){2}.|b){1,}.?\2b$/[&:\1:\2]/g'], b'abaaab\n')
    s.check(['-E', r's/^(b|([ab]?){2}b)+\2$/[&:\1:\2]/g'], b'baba\nbabba\nbabbba\n')
    s.check(['-E', r's/^b*((b?|a){2}b?a)+\2a?$/[&:\1:\2]/g'], b'abab\nbabab\n')
    s.check(['-E', r's/^(b(a?){2}|a)+\2$/[&:\1:\2]/g'], b'b\nba\nbab\nbaba\nbababa\n')
    s.check(['-E', r's/^(a(a?){2}b)+\2b$/[&:\1:\2]/g'], b'abb\naabb\nababb\naaaabab\n')
    # Different iterations of a required outer repeat can close the
    # same nested capture at one offset. Preserve the earlier split.
    repeats = b'baba\nababa\nbabaa\nbbaba\nabbababa\n'
    for count in ('+', '{1,}'):
        s.check(['-E', rf's/^((a?){{1,2}}b|a){count}\2$/[&:\1:\2]/g'], repeats)
    s.check(['-E', r's/^((a*){1,3}b|a)+\2$/[&:\1:\2]/g'], repeats + b'baaba\nbaabaa\nabaaba\n')
    s.check(['-E', r's/^((a|ab){0,2}b)+\2$/[&:\1:\2]/g'], b'ababba\n')
    s.check(['-E', r's/^((a|ab){0,2}b){2,}\2$/[&:\1:\2]/g'], b'ababba\n')
    # Several empty references can select the same match. If the
    # preferred one leaves no room for its suffix, an earlier capture
    # can still fit. The chosen start and end must not change.
    forks = b'xyyxyyx\nxyyxyyyx\nyxyyxyyx\nxyyxxx\nxxyy\nxy\n'
    for suffix in (r'(.+)', r'(.*)\2', r'(x|y)+'):
        s.check(['-E', rf's/((x*)?y)*\2{suffix}/(&:\1:\2:\3)/g'], forks)
    s.check([r's/\(\(x*\)\?y\)*\2\(.\+\)/(&:\1:\2:\3)/g'], forks)
    s.check(['--debug', '-E', r's/((x*)?y)*\2(.+)/(&:\1:\2:\3)/g'], forks)
    # Exercise growth and reuse of the retry list across lines.
    long_tail = b'xyy' + b'x' * 32 + b'\nxyyxxxx\nxyyx\nxxyy\nxxyyxx\nxxyyxxx\n'
    s.check(['-E', r's/((x*)?y)*x*\2(.+)/(&:\1:\2:\3)/g'], long_tail)
    # A bypass that was valid before replay outranks later corrections.
    # An unrelated history cannot become eligible just by fitting the span.
    s.check(['-E', r's/((x*)?y?x)*\2(x+)/(&:\1:\2:\3)/g'],
            b'xxxxxx\nxxxxxxx\nxxxxxxy\nxyxxxxx\n')
    s.check(['-E', r's/(b(a{0,2})?)*a?\2(.?)\2/(&:\1:\2:\3)/g'],
            b'bababa\nbabbaba\nbbbbb\nbaabaaba\n')
    s.check(['-E', r's/b?((a?)?b)*.\2(aa)?/(&:\1:\2:\3)/g'], b'abbbaa\nbabbbaa\nabbbaab\n')
    # A retry ends on the original boundary. Word tests still see
    # the following character even though it lies outside the match.
    for assertion in (r'\b', r'\B'):
        s.check(['-E', rf's/((x*)?y)*\2(x*){assertion}/(\2:&:\1:\3)/g'],
                b'xyyxxyy!\nxxyyxx!\nxxyyxxxz\n')
    # A backreference to an empty group is itself nullable. Its
    # alternative can roll captures back, even if the match spans a line.
    for initial in ('()', '(x?)', '(x*)', '(x+)'):
        s.check(['-E', rf's/^{initial}(a(b|\1)?)*$/[\1][\2][\3]/'],
                b'aba\naaba\nabaa\nabab\nxaba\nxaaba\nabax\n')
    s.check(['-E', r's/^()(a(b|)?)*\1$/[\2][\3]/'], b'aba\n')
    s.check(['-E', r's/^()(a(b|\1)?)*\1$/[\2][\3]/'], b'aba\n')
    # A replacement must never reuse captures from an earlier regex.
    s.check(['-E', r's/(a)/a/;s/a/a/;s//\1/'], b'ab\n')
    s.check(['--posix', '-E', r's/(a)/a/;s/a/\1/'], b'ab\n')
    s.check(['--file=edits'], files={'edits': b'#n\n2p\n4p\n'})
    s.check(['--line-length=8', '-n', 'l'], b'abc\t123\ndefghijklmno')
    for args in (['--silent', '2p'], ['--quiet', '1,3p'], ['--expression=s/a/Z/g'],
                 ['--regexp-extended', 's/(a|b)+/_/g'], ['--posix', 's/a/A/'],
                 ['--unbuffered', '2d'], ['-b', 's/a/b/'], ['-s', '$p'], ['-n', '0,/alpha/p'],
                 ['-n', '0~2p'], ['-n', '2~3p'], ['-n', '3,~4p'], ['-n', '3,+0p'],
                 ['-n', '1~3,+1p'], ['-n', '0,/START/{p;}'], ['-n', '/alpha/Ip'],
                 ['-n', '1,3{p;b;};='], ['-n', 's/a/A/;T skip;p;:skip'], ['z'], ['2z;3d'],
                 ['2a after'], ['2i before'], ['2,5c changed'], ['-n', 'v 4.0;p'],
                 ['-n', 'N;P;D'], ['--sandbox', 's/a/A/g']):
        s.check(args)
    for script in (r's/\<a\>/X/g', r's/\bword\b/X/g', r's/\w\+/W/g', r's/\s\+/ /g',
                   r's/a\|b/&!/g', r's/.\+/X/g', r's/\([a-z]\+\) \([a-z]\+\)/\u\1:\U\2\E/g',
                   r's/aba/\L&\E/Ig', r's/aa/\u&/', r's/AA/\l&/Ig', r's/a/\x41/g',
                   r's/a/\n/g', r's/a/\t/g', r's/a/X/2g', r's/a/X/g2', r's/./X/3g',
                   r'N;s/^/!/gm', r'N;s/$/!/gm', r'N;s/./_/gM', r'N;/^a/Mp'):
        s.check([script], WORDS)
    for args, code in ((['2q 23'], 23), (['2Q 17'], 17), (['-n', '1Q'], 0), (['$Q'], 0)):
        s.check(args, status=code)
    for args in (['-n', 'l 0'], ['-n', 'l 12'], ['-l', '8', '-n', 'l']):
        s.check(args, b'\t0123456789\n' + b'abc' * 90 + b'\n')
    for args in (['-z', 'p'], ['--null-data', 's/a/A/g'], ['-nz', '$p'], ['-z', 'N;P;D'],
                 ['-z', '1h;2G'], ['-z', '1d;=']):
        s.check(args, b'a\nb\0\0ab\0last record')
    # Only constant printf commands, never commands derived from files.
    s.check(['1e printf hello'], b'one\ntwo\n')
    s.check(['e'], b'printf hello\nprintf world\n')
    s.check(['s/^./printf replaced/e'], b'x\n')
    s.check(['s/^./printf replaced/pe'], b'x\n')
    s.check(['s/^./printf replaced/ep'], b'x\n')


def debug(s):
    # GNU prints the compiled program, command execution, register offsets,
    # buffer contents and normal sed output on the same channel.
    for args in ([''], ['-n', '2p'], ['s/a/X/g'], ['1,2!p;2d;3q'], ['2{p;=;};$d'],
                 ['h;H;g;G;x;z'], ['s/a/A/;t hit;p;:hit;='], ['1b end;=;:end;p'],
                 ['1c foo'], ['n;p'], ['N;P;D'], ['y|b/a|ead|'], ['s#a/b#x/y#2imgp'],
                 ['-E', r's/(a)(b)?/\2&\1/g'], [r's/\(a\)/[\1]/gp'], [r'/a/I!s/x/\U&\E/'],
                 ['-n', '0,/a/{1~2p;};1,+1!d'], ['s/a/A/w saved']):
        s.check(['--debug', *args], b'ab\na/b\nb')
    s.check(['--debug', '-n', r's/.*/<&>/'], b"q'\\\a\b\t\v\f\r\0\x02\x7f\x80\xff\n")
    s.check(['--debug', 'y/bac/dff/;y/猫a/aé/'], '猫 café\n'.encode(),
            locale='en_US.UTF-8' if sys.platform == 'darwin' else 'C.UTF-8')
    s.check(['--debug', '-z', 'N;P;D'], b'first\nline\0second\0third')
    s.check(['--debug', '1,+0p;2,~0p'], b'a\nb\n')
    s.check(['--debug', r's/a/\u\&literal \U&\E/g'], b'a\n')
    s.check(['--debug', 'e printf hello'], b'one\ntwo\n')
    s.check(['--debug', 's//X/'], b'text\n', status=None)
    s.check(['--debug', 'p', 'one', 'two'], b'', files={'one': b'a\n', 'two': b'b\nc'})
    s.check(['--debug', '-i.orig', 's/a/X/g', 'one'], b'', files={'one': b'a\nb'})
    for name, links in (('link', {'link': 'one.sh'}), ('dir/link', {'dir/link': '../one.sh'}), ('one.sh', {})):
        s.check(['--debug', '--follow-symlinks', '-i', 'F', name], b'',
                files={'one.sh': b'alpha\nbeta\n', 'dir/other': b'unchanged\n'}, links=links)
    s.check(['--debug', '--follow-symlinks', '-i', 'F', 'link'], b'',
            files={'src': b'one\n', 'src\n': b'two\n'}, links={'link': 'src\n'})


def generated(s):
    rng = random.Random(98701)
    commands = ['p', 'd', '=', 'h', 'H', 'g', 'G', 'x', 'n', 'N', 'P', 's/a/A/g', 's/ab//',
                's/[[:digit:]]/num/2', 's/^/</', 's/$/>/', 'y/ab/ba/', 's/a*/#&/g']
    addresses = ['', '1', '$', '2', '/a/', '/^$/', '/[0-9]/', '3,$', '2,5', '/a/,/b/', '1,/a/']
    for _ in range(150):
        data = b'\n'.join(rng.choice([b'', b'a', b'aaa', b'abc', b'bb', b'9x08', b'more words', b' b '])
                          for _ in range(rng.randrange(1, 12))) + rng.choice([b'\n', b''])
        script = []
        for _ in range(rng.randrange(1, 6)):
            cmd = rng.choice(commands)
            addr = rng.choice(addresses[:7] if cmd == '=' else addresses)
            script.append(addr + rng.choice(['', '', '!']) + cmd)
        args = rng.choice([[], ['-n']]) + [';'.join(script)]
        s.check(args, data)


def stretches(s):
    # Long inputs in which few records matter, so that whole stretches of
    # records pass together. They cross several reads.
    rng = random.Random(20270103)
    lines = []
    for i in range(9000):
        roll = rng.randrange(100)
        body = b'plain words ' * rng.randrange(1, 6)
        if roll == 0:
            body = b'Name: item%d' % i
        elif roll == 1:
            body = b'Version: %d' % i
        elif roll == 2:
            body += b'needle in the middle'
        elif roll == 3:
            body += b'not a Name: here'
        lines.append(body)
    data = b'\n'.join(lines) + b'\n'
    files = {'long': data, 'cut': data[:-1], 'empty': b''}
    for span in ('1', '2', '1,2', '2,3', '100,101', '100,102', '3000,7000', '500,400', '8999,9500', '20000'):
        s.check(['-n', span + 'p', 'long'], b'', files=files)
        s.check([span + 'd', 'long'], b'', files=files)
    for args in (['-n', '4000,6000!p'], ['4000,6000!d'], ['-n', '77p']):
        s.check([*args, 'cut', 'long'], b'', files=files)
        s.check(args, data)
    s.check(['-n', '5,9p', 'long', 'empty'], b'', files=files)
    s.check(['-n', '5,9p', 'long', 'absent'], b'', files=files, status=None)
    for args in (['-n', '/needle/p'], ['-n', '/^Name: /p'], ['/needle/d'], ['/^Name: /d;/needle/d'],
                 ['-n', '/^Name: /h\n/^Version: /!b\nH\nx\np'], ['-n', '/needle/=\n/^Name: /=\n/^Version: /p'],
                 ['s/needle/pin/g\n/^Version: /d'], ['-n', '/^Name: /{\n=\np\n}'],
                 ['s/needle/pin/\nt done\n/^Name: /d\n:done'], ['/^Name: /!{\n/needle/d\n}'],
                 ['-n', '/needle/!d\np'], ['/needle/s//thread/']):
        s.check([*args, 'long'], b'', files=files)
        s.check(args, data)
    s.check(['/needle/d', 'cut', 'long'], b'', files=files)
    s.check(['s/needle/pin/', 'cut', 'long'], b'', files=files)
    # Dense stretches between sparse ones.
    mixed = data[:150000] + b'needle\n' * 30000 + data
    s.check(['/needle/d'], mixed)
    s.check(['-n', '/needle/='], mixed)
    every = bytes(c for c in range(256) if c not in (0, 10)) * 700 + b'\n'
    lower, upper = 'abcdefghijklmnopqrstuvwxyz', 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'
    for a, b in ((lower, upper), (upper, lower), ('0123456789', 'abcdefghij'), ('abcd', 'wxyz'),
                 ('<=>?@', 'ABCDE'), ('mnop', 'MNOP'), ('pqrs', '0123'), ('abc', 'xyz')):
        s.check([f'y/{a}/{b}/'], every)
    if s.gnu:
        s.check(['-n', 's/needle/pin/\nT\np', 'long'], b'', files=files)
        s.check(['-s', '-n', '10,20p', 'long', 'cut'], b'', files=files)
        s.check(['-nz', '10,20p'], data.replace(b'\n', b'\0'))
        s.check(['-z', '/needle/d'], data.replace(b'\n', b'\0'))


GNU_GROUPS = (gnu_extensions, debug)
GROUPS = (options, addresses, edit, regex, flow, files, inplace, errors, stream, stretches, *GNU_GROUPS, generated)


def run_suite(candidate, reference=None, gnu=False, only=None, first=False):
    gnu = gnu or sys.platform != 'darwin'
    if reference is None:
        reference = binary('gsed' if gnu and sys.platform == 'darwin' else '/usr/bin/sed')
    if gnu:
        info = subprocess.run([str(reference), '--version'], capture_output=True, timeout=10)
        if info.returncode or b'GNU sed' not in info.stdout:
            raise SystemExit(f'{reference} is not GNU sed')
    if not gnu and only and any(group.__name__ in only for group in GNU_GROUPS):
        raise SystemExit('GNU cases require --gnu on macOS')
    with tempfile.TemporaryDirectory(prefix='fire-sed-') as tmp:
        root = Path(tmp)
        executable = candidate
        if gnu and sys.platform == 'darwin':
            # Select the dialect via argv[0] while keeping the options identical.
            executable = root / 'gsed'
            executable.symlink_to(candidate)
        s = Suite(executable, reference, root, gnu, first)
        for group in GROUPS:
            if (only and group.__name__ not in only) or (not gnu and group in GNU_GROUPS):
                continue
            s.group = group.__name__
            group(s)
        if s.failed:
            raise SystemExit(f'test_fsed: {s.failed}/{s.total} differences for {candidate}')
        print(f'test_fsed: {s.total}/{s.total} checks passed for {candidate}')


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('candidate')
    ap.add_argument('--reference', help='path to the host sed')
    ap.add_argument('--gnu', action='store_true', help='compare the GNU dialect against gsed on macOS')
    ap.add_argument('--only', action='append', choices=[f.__name__ for f in GROUPS])
    ap.add_argument('--first', action='store_true', help='stop after the first difference')
    args = ap.parse_args()
    run_suite(binary(args.candidate), binary(args.reference) if args.reference else None,
              args.gnu, args.only, args.first)


if __name__ == '__main__':
    main()
