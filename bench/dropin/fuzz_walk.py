"""Random trees and random flags: ffd against fd, and fdu against du, with one and with several threads.

    python3 bench/dropin/fuzz_walk.py path/to/ffd path/to/fdu [--trees N] [--seed S] [--threads 1,4] [--fd FD] [--du DU]

One of the two may be left out. A tree and its commands follow from the seed and the number of the tree
alone, so `--tree K` runs one of them again. Some cases run with few open files allowed, which must not be seen.
A failing case is made smaller as long as it still fails, and printed as shell commands that build the tree, with
the command and what differs. Only unordered parallel fd output beyond the sort buffer is compared as
sorted records. With -j 1 both have to print the same bytes, and fdu always has to. On macOS the stock
du is used in place. GNU-only cases require GNU coreutils du (gdu or --du), and are counted separately
when it is unavailable.
"""
import argparse
import os
from pathlib import Path
import random
import resource
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

from test_fdu import find_mac_du, reasons, reference

NOBODY = 65534

NAMES = [b'a', b'b', b'ab', b'ba', b'A', b'.a', b'.b', b'a.b', b'b.a', b'a-b', b'src', b'build', b'x.go', b'x.GO', b'lib.rs',
         b'm.c', b'a.tar.gz', b'log', b'.hid', b'n1', b'n2', b'f10', b'node_modules']
ODD = [b'a b', b' a', b'a ', b'new\nline', b'\n', b'tab\t', b'\x01', b'bad\xff\xfe', b'\xc3(', 'é'.encode(), 'É.go'.encode(),
       '\u212a'.encode(), b'-', b'-dash', b'--', b'*', b'a*', b'[a]', b'{a', b'a,b', b'a\\b', b'\\', b'#a', b'!a', b"q'q", b'"',
       b'...', b'..a', b'end.', b'n' * 255, b'long' * 20, b'thirty-one-bytes-thirty-one-byt', b'thirty-two-bytes-thirty-two-byte']
IGNORES = [b'.gitignore', b'.ignore', b'.fdignore']


def pattern(r, depth=2):
    """A glob as ignore files have them, over the letters that names are made of."""
    out = ''
    for _ in range(r.randint(1, 4)):
        k = r.random()
        if k < .45: out += r.choice(['a', 'b', 'a', 'b', '.', 'A', '-', 'é', ' ', 'x.go', 'n'])
        elif k < .58: out += '/'
        elif k < .72: out += '*'
        elif k < .77: out += '**'
        elif k < .82: out += '?'
        elif k < .89: out += '[' + r.choice(['', '!', '^']) + r.choice(['ab', 'b', 'a-c', '.-0', ']', 'é', '-a']) + ']'
        elif k < .93: out += '\\' + r.choice(['a', '*', '?', ' ', '#', '!', '['])
        elif depth: out += '{' + ','.join(pattern(r, depth - 1) if r.random() < .85 else '' for _ in range(r.randint(1, 3))) + '}'
    return out


def rule(r):
    text = pattern(r)
    if r.random() < .25: text = '!' + text
    if r.random() < .15: text = '/' + text
    if r.random() < .15: text += '/'
    if r.random() < .1: text = '**/' + text
    if r.random() < .1: text += r.choice(['/**', ' ', '\\ ', '\r'])
    return '#' + text if r.random() < .03 else text


def rules(r, most):
    return '\n'.join(rule(r) for _ in range(r.randint(1, most))) + r.choice(['\n', ''])


def make_tree(r):
    """The entries of a tree in the order they are made: (kind, path, more)."""
    shape = r.choice(['mixed', 'mixed', 'mixed', 'deep', 'wide', 'bushy', 'large'])
    tree, dirs, files, used = [], [b'.'], [], {b'./.git'}
    shut = .08 if r.random() < .4 else 0  # how many directories lack a permission
    if r.random() < .7:
        tree += [('dir', b'./.git', 0o755), ('dir', b'./.git/info', 0o755)]
        if r.random() < .4: tree.append(('text', b'./.git/info/exclude', rules(r, 2)))

    def new(parent, pre, numbers=60):
        k = r.random() * numbers / 60
        name = r.choice(NAMES) if k < .5 else r.choice(ODD) if k < .65 else pre + b'%d' % r.randrange(numbers)
        path = parent + b'/' + name
        if path in used or len(path) > 900: return None
        used.add(path)
        return path

    def fill(parent, count):
        for _ in range(count):
            path = new(parent, r.choice([b'f', b'n', b'.f', b'file-with-a-name-that-is-long-']), max(60, count))
            if path is None: continue
            k = r.random()
            if k < .72:
                files.append(path)
                tree.append(('file', path, r.choice([0, 0, 1, 999, 1000, 1024, 1025, 4096, 5000, 70000, r.randrange(20000)])))
            elif k < .75: tree.append(('hole', path, r.randrange(1 << 38)))
            elif k < .83 and files: tree.append(('hard', path, r.choice(files)))
            elif k < .85: tree.append(('fifo', path, None))
            else:
                to = r.choice([b'missing', b'.', b'..', b'../..', b'a', b'x.go/no', path.rsplit(b'/', 1)[1]])
                if r.random() < .5: to = os.path.relpath(r.choice(dirs + files), parent)
                tree.append(('link', path, to))
        for name in IGNORES:
            if r.random() < .09: tree.append(('text', parent + b'/' + name, rules(r, 5)))

    fill(b'.', r.randint(0, 8))
    for _ in range(r.randint(1, {'mixed': 60, 'deep': 45, 'wide': 25, 'bushy': 250, 'large': 8}[shape])):
        parent = dirs[-1] if shape == 'deep' and r.random() < .9 else r.choice(dirs)
        path = new(parent, b'd')
        if path is None: continue
        mode = r.choice([0, 0o111, 0o333, 0o444, 0o555]) if r.random() < shut else 0o755
        tree.append(('dir', path, mode))
        dirs.append(path)
        fill(path, r.choice([0, 0, 1, 2, 3, 6]))
        if shape == 'wide' and r.random() < .2 or shape == 'large' and r.random() < .4:
            fill(path, r.choice([40, 300, 700]) if shape == 'wide' else r.choice([1100, 2600]))
    return tree


def build(tree, top):
    subprocess.run(['chmod', '-R', 'u+rwx', str(top)], stderr=subprocess.DEVNULL)
    shutil.rmtree(top, ignore_errors=True)
    os.makedirs(top)
    base = os.fsencode(top) + b'/'
    for kind, path, more in tree:
        at = base + path
        try:
            if kind == 'dir': os.mkdir(at)
            elif kind == 'link': os.symlink(more, at)
            elif kind == 'hard': os.link(base + more, at)
            elif kind == 'fifo': os.mkfifo(at)
            else:
                # Distinct names can alias on a case-insensitive volume. Opening
                # an existing FIFO to write a file would wait for a reader.
                with open(at, 'xb') as f:
                    if kind == 'file': f.write(b'x' * more)
                    elif kind == 'text': f.write(more.encode())
                    else: f.truncate(more)
        except OSError: pass  # a name collided or a directory or hard link target was left out
    if os.geteuid() == 0: subprocess.run(['chown', '-R', '-h', f'{NOBODY}:{NOBODY}', str(top)], check=True)
    for kind, path, more in reversed(tree):
        if kind == 'dir' and more != 0o755 and os.path.isdir(base + path): os.chmod(base + path, more)


def script(tree):
    """The tree as shell commands."""
    out = []
    q = lambda b: "$'" + ''.join(chr(c) if 32 <= c < 127 and c not in b"'\\" else f'\\x{c:02x}' for c in b) + "'"
    for kind, path, more in tree:
        # Match exclusive creation in build(), including dangling symlinks.
        create = f'test -e {q(path)} || test -L {q(path)} || '
        if kind == 'dir': out.append(f'mkdir {q(path)}')
        elif kind == 'file': out.append(create + f'head -c {more} /dev/zero > {q(path)}')
        elif kind == 'text': out.append(create + f'printf %s {q(more.encode())} > {q(path)}')
        elif kind == 'link': out.append(f'ln -s -- {q(more)} {q(path)}')
        elif kind == 'hard': out.append(f'ln -- {q(more)} {q(path)}')
        elif kind == 'fifo': out.append(f'mkfifo {q(path)}')
        else: out.append(create + f'truncate -s {more} {q(path)}')
    return out + [f'chmod {more:o} {q(path)}' for kind, path, more in reversed(tree) if kind == 'dir' and more != 0o755]


def fd_flags(r, tree):
    some = lambda p: r.random() < p
    out = [r.choice(['-H', '-I', '-u', '-u', '-HI', '--no-ignore-vcs', '--no-ignore-parent', '--no-require-git'])] if some(.7) else []
    several = lambda flag, some_of: [x for _ in range(r.choice([1, 1, 2, 3])) for x in (flag, some_of())]
    filters = [lambda: several('-t', lambda: r.choice('ffddlxep')), lambda: several('-E', lambda: rule(r).rstrip('\r') or 'a'),
               lambda: several('-e', lambda: r.choice(['go', 'rs', 'GO', 'gz', 'tar.gz', 'b', '.a', 'k'])),
               lambda: ['-S', r.choice(['+1k', '-1k', '1000b', '+0b', '-1b', '+1gi'])],
               lambda: r.choice([['-d', str(r.randint(1, 6))], ['--min-depth', str(r.randint(1, 4))], ['--prune']])]
    for pick in r.sample(filters, r.choice([0, 0, 1, 1, 2])): out += pick()
    out += [flag for flag, p in (('-L', .15), ('-p', .1), ('-a', .08), ('-0', .08), (r.choice(['-s', '-i']), .08)) if some(p)]
    k = r.random()
    if k < .3: text = '.'
    elif k < .55:
        text = r.choice(['^f[0-9]+$', 'a', 'A', 'go$', r'\.(go|rs)$', '^.{1,3}$', r'^\.', 'b$', 'x.*o', '[^a-z]', '^-', r'\s', '^n', '[ab]$',
                         'k', r'\bb', 'é', '(?i)É', r'\d\d$', 'f1|f2', '^$'])
    elif k < .7: out, text = out + ['-g'], r.choice(['*', 'f*', '*.{go,rs}', '?', '[!a-f]*', '*[0-9]', '**']) if some(.5) else pattern(r)
    elif k < .75: out, text = out + ['-F'], r.choice(['.go', 'a', '[a]', '*'])
    else: text = None
    roots = []
    if some(.2):
        dirs = [os.fsdecode(path) for kind, path, _ in tree if kind == 'dir' and all(31 < c < 127 for c in path)]
        roots = [r.choice([d, d[2:], d + '/', '.', './', 'missing']) for d in r.sample(dirs, min(len(dirs), r.randint(1, 2)))]
    if roots and text is None: text = '.'
    return out + (['--', text, *roots] if text is not None else [])


def du_flags(r, tree):
    # A unit always, since that of macOS is another one.
    out = [r.choice(['-k', '-k', '-k', '-b', '-h', '--si', '-B1', '-BM', '--inodes', '--apparent-size'])]
    if out == ['--apparent-size']: out += ['-k']
    some = lambda p: r.random() < p
    if some(.3): out += ['-s']
    elif some(.5): out += ['-a']
    if '-s' not in out and some(.35): out += ['-d', str(r.randrange(5))]
    if some(.2): out += [r.choice(['-L', '-D', '-P'])]
    for flag, p in (('-x', .12), ('-S', .12), ('-c', .15), ('-0', .08)):
        if some(p): out += [flag]
    if '-L' not in out and some(.12): out += ['-l']  # du follows links that lead back up again and again with both
    if some(.12): out += ['-t', r.choice(['1', '10K', '-10K', '-1M', '4096'])]
    if some(.25): out += ['--exclude=' + (r.choice(['f*', '*1', 'a', '*/b', 'd?', '*.go', '*']) if some(.5) else pattern(r))]
    paths = [path for kind, path, _ in tree if kind in ('dir', 'file', 'hard', 'link')]
    if some(.25) and paths:
        return [os.fsencode(x) for x in out] + [b'--', *(r.choice([p, p, p + b'/', p[2:]]) for p in r.choices(paths, k=r.randint(1, 4)))]
    return [os.fsencode(x) for x in out]


# A link to ../.. at the top of a tree must not lead out of the work directory: other programs change what is there.
TREE = Path('above/above/tree')


def gnu_du(explicit):
    """A du that speaks GNU options, never a second copy of BSD du."""
    for name in ([explicit] if explicit else ['gdu', 'du']):
        found = shutil.which(name)
        if not found:
            continue
        probe = subprocess.run([found, '--version'], capture_output=True, timeout=10)
        if probe.returncode == 0 and b'GNU coreutils' in probe.stdout:
            return Path(found).absolute()
    if explicit:
        raise SystemExit(f'fuzz_walk: --du needs GNU coreutils du, got {explicit!r}; use --mac-du for BSD du')
    return None


class Tools:
    def __init__(self, args, work):
        self.work, self.threads, self.files = work, args.threads.split(','), None
        self.env = {'PATH': '/usr/bin:/bin', 'HOME': f'{work}/home', 'XDG_CONFIG_HOME': f'{work}/home', 'LC_ALL': 'C', 'NO_COLOR': '1'}
        os.makedirs(work / 'bin')
        os.makedirs(work / 'home')
        os.makedirs((work / TREE).parent)
        self.path = {}
        self.checked = self.no_gnu = 0
        for tool in args.tools:
            name = next((name for name in ('ffd', 'fdu') if name in os.path.basename(tool)), None)
            if not name or name in self.path: raise SystemExit(f'one ffd and one fdu, not {tool}')
            self.path[name] = shutil.copy(tool, work / 'bin' / name)
        # A copy of a signed system executable can be killed by Darwin before main.
        # Keep host references at their installed paths, including multicall symlinks.
        if 'ffd' in self.path:
            found = shutil.which(args.fd or 'fd')
            if not found: raise SystemExit('fd not found: use --fd')
            self.path['fd'] = Path(found).absolute()
        if 'fdu' in self.path:
            self.path['mac'] = Path(args.mac_du).absolute() if args.mac_du else find_mac_du()
            self.path['du'] = gnu_du(args.du)
            if not self.path['du'] and not self.path['mac']:
                raise SystemExit('GNU coreutils du not found: use --du')
        # Root reads every directory, so somebody else has to run the tools, if he can get here.
        self.user = {}
        if os.geteuid() == 0:
            self.user = {'user': NOBODY, 'group': NOBODY, 'extra_groups': []}
            try: subprocess.run(['/bin/sh', '-c', ':'], cwd=work, check=True, **self.user)
            except (OSError, subprocess.SubprocessError):
                print('note: nobody cannot get into the work directory; as root, directories without permission are read')
                self.user = {}

    def run(self, name, flags, seconds=30):
        few = {'preexec_fn': lambda: resource.setrlimit(resource.RLIMIT_NOFILE, (self.files,) * 2)} if self.files and name in ('ffd', 'fdu') else {}
        try:
            done = subprocess.run([self.path[name], *flags], cwd=self.work / TREE, env=self.env, stdin=subprocess.DEVNULL,
                                  capture_output=True, timeout=seconds, **self.user, **few)
        except subprocess.TimeoutExpired: return f'none after {seconds} s', b'', b''
        return done.returncode, done.stdout, done.stderr

    def reference(self, name, flags):
        # On a busy machine fd was once not done after 30 seconds. That says nothing about ffd, which then
        # gets as much time as fd did.
        for self.seconds in 30, 300:
            answer = self.run(name, flags, self.seconds)
            if isinstance(answer[0], int):
                if answer[0] < 0:
                    raise SystemExit(f'fuzz_walk: reference {self.path[name]} terminated by signal {-answer[0]}')
                return answer
        raise SystemExit(f'fuzz_walk: {name} {b" ".join(map(os.fsencode, flags))!r} was not done after five minutes')

    def differs(self, name, flags):
        """How `name` differs from its reference, as (threads, text), or None."""
        ours = {'ffd': self.fd, 'fdu': self.du}[name](flags)
        return next(ours, None)

    def fd(self, flags):
        # A long time for collecting what is sorted, since fd's 100 ms are over early on a busy machine.
        for j in self.threads:
            args = [f'-j{j}', '--max-buffer-time', '100000', *flags]
            # A filename can contain a newline. NUL keeps each unordered parallel
            # record whole, with exactly the same invocation on both sides.
            if j != '1' and '-0' not in flags:
                args.insert(1, '-0')
            end = b'\0' if '-0' in args else b'\n'
            code, out, _ = self.reference('fd', args)
            got = self.run('ffd', args, self.seconds)
            self.checked += 1
            ours, want = got[1], out
            if j != '1' and ours.count(end) > 1000 and want.count(end) > 1000:
                ours, want = sorted(ours.split(end)), sorted(want.split(end))
            if (got[0], ours) == (code, want): continue
            a, b = set(out.split(end)), set(got[1].split(end))
            text = f'exit {got[0]} for {code}, missing {sorted(a - b)[:5]}, too many {sorted(b - a)[:5]}'
            yield j, text if a != b or got[0] != code else 'another order'

    def du(self, flags):
        ref = reference(flags, 'mac' if self.path['mac'] else None, 'du' if self.path['du'] else None,
                        lambda name: self.reference(name, flags))
        if ref is None:
            self.no_gnu += 1
            return
        code, out, err = ref
        for j in self.threads:
            got = self.run('fdu', [f'-j{j}', *flags], self.seconds)
            self.checked += 1
            if (got[0], got[1], bool(got[2]), reasons(got[2])) == (code, out, bool(err), reasons(err)): continue
            a, b = out.split(b'\n'), got[1].split(b'\n')
            text = f'exit {got[0]} for {code}, missing {[x for x in a if x not in b][:4]}, too many {[x for x in b if x not in a][:4]}'
            yield j, text + f', errors {got[2][:200]!r} for {err[:200]!r}'


def smaller(tools, tree, name, flags, seconds=40):
    """Leave out halves, quarters and so on down to single entries as long as the case still fails."""
    size, end = max(1, len(tree) // 2), time.monotonic() + seconds
    while time.monotonic() < end:
        i = 0
        while i < len(tree) and time.monotonic() < end:
            less = tree[:i] + tree[i + size:]
            build(less, tools.work / TREE)
            if tools.differs(name, flags): tree = less
            else: i += size
        if size == 1: break
        size //= 2
    build(tree, tools.work / TREE)
    return tree


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('tools', nargs='+', help='ffd or fdu, or both')
    parser.add_argument('--trees', type=int, default=100)
    parser.add_argument('--seed', type=int, default=1)
    parser.add_argument('--tree', type=int, help='only this one')
    parser.add_argument('--threads', default='1,4')
    for name in ('fd', 'du'): parser.add_argument(f'--{name}', help='the reference')
    parser.add_argument('--mac-du', help='the du of macOS, to compare with it on another system')
    args = parser.parse_args()
    work = Path(tempfile.mkdtemp(prefix='fuzz-walk-')).resolve()
    os.chmod(work, 0o755)
    runs = bad = no_gnu = 0
    try:
        tools = Tools(args, work)
        for k in [args.tree] if args.tree is not None else range(args.trees):
            r = random.Random(f'{args.seed}/{k}')
            tree = make_tree(r)
            build(tree, work / TREE)
            cases = [(name, flags(r, tree), r.choice([None] * 6 + [8, 14, 30]))
                     for name, flags, times in (('ffd', fd_flags, 6), ('fdu', du_flags, 4)) for _ in range(times)]
            for name, flags, tools.files in cases:
                if name not in tools.path: continue
                before, skipped = tools.checked, tools.no_gnu
                found = tools.differs(name, flags)
                runs += tools.checked - before
                no_gnu += tools.no_gnu - skipped
                if not found: continue
                bad += 1
                print(f'--seed {args.seed} --tree {k}: {name} -j{found[0]} {shlex.join(os.fsdecode(x) for x in flags)}'
                      + (f' (after ulimit -n {tools.files})' if tools.files else '') + f'\n  {found[1]}', flush=True)
                small = script(smaller(tools, tree, name, flags))
                print('  still so in this tree:' + ('' if tools.differs(name, flags) else ' (but not every time)'))
                print(*(f'    {line}' for line in small[:60]), *(['    ...'] if len(small) > 60 else []), sep='\n', flush=True)
                build(tree, work / TREE)
            if bad >= 5: break
    finally:
        subprocess.run(['chmod', '-R', 'u+rwx', str(work)])
        shutil.rmtree(work)
    if no_gnu:
        print(f'NOTE: {no_gnu} GNU-only du cases skipped (install coreutils or pass --du)')
    if not runs:
        raise SystemExit('fuzz_walk: no comparable cases')
    print(f'fuzz_walk: seed {args.seed}, {runs} runs with {args.threads} threads, {bad} cases differ' + (' (stopped)' if bad >= 5 else ''))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
