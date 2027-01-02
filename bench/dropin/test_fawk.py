"""Strict differential conformance suite for fawk (drop-in replacement for awk).

Each case runs the host's awk and the candidate and compares standard output and exit status, or compares
the candidate with an output written down here where an awk that hosts still ship is known to fail.
"""
import argparse
import hashlib
import os
from pathlib import Path
import resource
import select
import shutil
import stat
import subprocess
import sys
import tempfile

if __package__:
    from .pipe_run import run_with_input
    from .test_fgrep import is_emulated
else:
    from pipe_run import run_with_input
    from test_fgrep import is_emulated

LIMIT = 30  # seconds for one run; an emulator on a busy machine can need more


# Numbers for printf: exact halves, ends of ranges, small and large ones.
PRINTED = (b'0\n1\n-1\n0.5\n1.5\n2.5\n-0.5\n0.125\n0.375\n2.675\n0.00001\n0.000123456\n0.0001\n0.00009999995\n99999999\n99999998.5\n99999999.5\n'
           b'100000000\n123456789012\n-99999999.5\n4503599627370495.5\n4503599627370496\n9.9999995\n999999.5\n99999.95\n1000000\n1e15\n0.1\n0.05\n'
           b'0.005\n1.005\n-0.004\n12345678\n-12345678.12345678\n1e-12\n1e-300\n33554432.5\n16777216.25\n0.24999999999999997\n0.75\n100\n1234.5678\n')


# Lines that start with a pattern, or nearly, with ends on both sides of 8, 64 and 128 bytes.
HEADS = b'\n'.join([b'', b'a', b'ab', b'abe', b'cd', b'cde', b'cdee', b'xab', b'ax', b'cx 1', b'dx', b'ab 12', b'ab 12x', b'-ab 7', b' ', b'\xc3\xa9', b'\t']
                   + [b'a' * n + t for n in (7, 8, 9, 55, 63, 64, 65, 99, 100, 101, 128, 200) for t in (b'', b'b', b'4', b' 4', b'z')]) + b'\n'


# Lines with more and fewer parts than the line before, with long ones and empty ones.
SPLITS = b'\n'.join(b','.join(b'ab 1:2\t'[i % 3:i % 5 + 2] + b'x' * (i * n % 23) for i in range(n)) for n in (3, 3, 2, 5, 0, 1, 8, 9, 7, 2, 17, 4, 40, 40, 3, 100, 6, 2, 2, 1)) + b'\n,,,\n  \n , \n'


# Patterns that fawk matches without an automaton: runs at an end of the text, one of a few texts, and all up to or
# from a text.
DIRECT = [r'^[ \t]+', r'[ \t]+$', r'^[ \t]+|[ \t]+$', r'a$|^a', '^a', 'a+$', '^[ace]+', r'^.+',
          '(server|client|protocol)', 'ab|abc', 'abc|ab', 'server|serv|x|longertext', 'one|two|three|four|five',
          r'^.*\/', r'.*\/', r'\/.*', r'\/.*$', r'^.*::', r'::.*', r'(^.*)::', r'.*::*']
DIRECT_TEXT = b'\n'.join([b'', b' ', b'   ', b'a', b'aaa', b'  ab  ', b'\tace/x/y\t ', b'server client', b'abc ab', b'serv servers',
                          b'xlongertextx', b'one::two::three', b'/', b'::', b'four five protocol']
                         + [b' ' * n + b'client/abc::' + b'q' * n + b' ' * n for n in (7, 8, 63, 64, 65, 101, 130, 300)]) + b'\n'
DIRECT_RARE = b''.join(b'line %d of plain filler text %s\n' % (i, [b'quokka', b'zebra', b'yak', b'wombat'][i % 4] if i % 211 < 4 else b'here')
                       for i in range(20000))


def direct_cases():
    for p in DIRECT:
        yield (f'direct match {p}', ['{ m = match($0, /%s/); l = RLENGTH; x = $0; n = sub(/%s/, "#", x); y = $0; k = gsub(/%s/, "<>", y); '
                                     'z = $0; j = gsub(/%s/, "[&]", z); print ($0 ~ /%s/), m, l, n, x, k, y, j, z }' % ((p,) * 5), '-'], DIRECT_TEXT)
        yield (f'direct replacement {p}', ['{ sub(/%s/, ""); gsub(/%s/, "0123456789"); print }' % (p, p), '-'], DIRECT_TEXT)
    for label, program in [
        ('two replacements in turn', '{ sub(/^[ \\t]+/, ""); sub(/[ \\t]+$/, ""); print "[" $0 "]" }'),
        ('replacements of all kinds in turn', '{ r = NR % 2 ? "u" : "v"; sub(/a/, r); gsub(/[0-9a-c]+/, "#"); gsub(/b/, "B"); gsub(/x/, "<&>"); '
                                              'sub(/^[ \\t]+/, r); gsub(/server|client/, "s"); print }'),
        ('replacements in fields', '{ sub(/^a+/, "", $1); sub(/b+$/, "!", $1); gsub(/a|b/, "-", $2); print $1 "|" $2 }'),
    ]:
        yield label, [program, '-'], DIRECT_TEXT
    for p in ('/(quokka|zebra|yak)/', '/quokka|wombat/', '/zebra/ || /yak/', '/(quokka|zebra)/ || /wombat/'):
        yield f'records with one of {p}', [p + ' { n++ } END { print n }', '-'], DIRECT_RARE
        yield f'records with one of {p}, printed', [p, '-'], DIRECT_RARE
    yield 'replacements in rare records', ['{ gsub(/quokka|yak/, "Q"); print }', '-'], DIRECT_RARE


def resolve_bin(arg):
    path = Path(arg)
    if path.exists() or os.sep in arg:
        return path.resolve()
    found = shutil.which(arg)
    if not found:
        raise SystemExit(f'candidate binary not found: {arg}')
    return Path(found).resolve()


def find_ref_awk():
    for candidate in (('gawk', '/usr/bin/awk', 'awk') if sys.platform.startswith('linux') else ('/usr/bin/awk', 'awk')):
        found = shutil.which(candidate)
        if found:
            return Path(found).resolve()
    raise SystemExit('reference awk binary not found')


def make_env(empty_home):
    return {
        'PATH': '/usr/bin:/bin:/opt/homebrew/bin',
        'HOME': str(empty_home),
        'XDG_CONFIG_HOME': str(empty_home),
        'LC_ALL': 'C',
        'LANG': 'C',
    }


def is_zero(text):
    try:
        return float(text) == 0
    except ValueError:
        return False


def run_tool(binary, args, cwd, env, stdin_data=None):
    return run_with_input(
        [str(binary), *args],
        cwd=cwd,
        env=env,
        input=stdin_data if stdin_data is not None else b'',
        capture_output=True,
        timeout=LIMIT,
    )


def few_files():
    """Leaves the process fewer descriptors than the program below opens files."""
    resource.setrlimit(resource.RLIMIT_NOFILE, (40, 40))


# Everything that a program can nest or chain: its text at depth n, a depth that has to work, and what it
# prints then. GNU awk takes about 5000 to 10000 levels, chains of any length, and fewer statements.
NESTING = {
    '$': (lambda n: 'BEGIN { print ' + '$' * n + '1 }', 20000, ''),
    'unary minus': (lambda n: 'BEGIN { print ' + '- ' * n + '1 }', 20000, '1'),
    'unary plus': (lambda n: 'BEGIN { print ' + '+ ' * n + '1 }', 20000, '1'),
    '!': (lambda n: 'BEGIN { print ' + '!' * n + '1 }', 20000, '1'),
    '$ and -': (lambda n: 'BEGIN { print ' + '$-' * n + '0 }', 9000, ''),
    '$ and ++': (lambda n: 'BEGIN { print ' + '$++' * n + 'x }', 9000, '4500'),
    'parentheses': (lambda n: 'BEGIN { print ' + '(' * n + '1' + ')' * n + ' }', 20000, '1'),
    'parentheses and +': (lambda n: 'BEGIN { print ' + '(1 + ' * n + '1' + ')' * n + ' }', 20000, '20001'),
    'parentheses and !': (lambda n: 'BEGIN { print ' + '!(' * n + '1' + ')' * n + ' }', 20000, '1'),
    'parentheses after print >': (lambda n: 'BEGIN { print 1 > ' + '(' * n + '"/dev/stdout"' + ')' * n + ' }', 20000, '1'),
    '?: in the third part': (lambda n: 'BEGIN { print ' + '0 ? 0 : ' * n + '1 }', 9000, '1'),
    '?: in the second part': (lambda n: 'BEGIN { print (' + '1 ? ' * n + '1' + ' : 0' * n + ') }', 9000, '1'),
    '?: in the first part': (lambda n: 'BEGIN { print ' + '(' * n + '1' + ' ? 1 : 0)' * n + ' }', 9000, '1'),
    'concatenation': (lambda n: 'BEGIN { x = 7; y = x ' + 'x ' * n + '; print length(y) }', 20000, '20001'),
    'a chain of +': (lambda n: 'BEGIN { x = 1; print 0 ' + '+ x ' * n + '}', 20000, '20000'),
    'a chain of -': (lambda n: 'BEGIN { x = 1; print 0 ' + '- x ' * n + '}', 20000, '-20000'),
    'a chain of *': (lambda n: 'BEGIN { x = 1; print 3 ' + '* x ' * n + '}', 20000, '3'),
    'a chain of ^': (lambda n: 'BEGIN { x = 1; print ' + 'x ^ ' * n + '2 }', 9000, '1'),
    '^ and -': (lambda n: 'BEGIN { print ' + '1 ^ -' * n + '1 }', 9000, '1'),
    'a chain of &&': (lambda n: 'BEGIN { x = 1; print ' + 'x && ' * n + '3 }', 20000, '1'),
    'a chain of ||': (lambda n: 'BEGIN { print ' + 'x || ' * n + '3 }', 20000, '1'),
    '&& and ||': (lambda n: 'BEGIN { x = 1; print ' + 'x && 0 || ' * n + '3 }', 9000, '1'),
    '&& in parentheses': (lambda n: 'BEGIN { x = 1; print ' + 'x && (' * n + '3' + ')' * n + ' }', 9000, '1'),
    '&& in a pattern': (lambda n: '/a/ && ' * n + '/b/ { m++ } END { print NR, m + 0 }', 9000, '0 0'),
    'a chain of ~': (lambda n: 'BEGIN { x = 1; print 1 ' + '~ x ' * n + '}', 9000, '1'),
    'a chain of in': (lambda n: 'BEGIN { a[1]; print 1 ' + 'in a ' * n + '}', 9000, '1'),
    'assignment': (lambda n: 'BEGIN { print ' + 'x = ' * n + '1 }', 9000, '1'),
    'assignment with +=': (lambda n: 'BEGIN { print ' + 'x += ' * n + '0 }', 9000, '0'),
    'assignment to fields': (lambda n: 'BEGIN { ' + '$1 = ' * n + '1; print $1 }', 9000, '1'),
    'subscripts in subscripts': (lambda n: 'BEGIN { a[""] = 5; print ' + 'a[' * n + '1' + ']' * n + ' }', 9000, '5'),
    'fields and subscripts': (lambda n: 'BEGIN { print ' + '$a[' * n + '1' + ']' * n + ' }', 9000, ''),
    'calls in arguments': (lambda n: 'function f(x) { return x + 1 } BEGIN { print ' + 'f(' * n + '1' + ')' * n + ' }', 9000, '9001'),
    'length, int, substr': (lambda n: 'BEGIN { print ' + 'length(int(substr(' * n + '1234' + ', 2)))' * n + ' }', 9000, '1'),
    'sprintf': (lambda n: 'BEGIN { print ' + 'sprintf("%d",' * n + '1' + ')' * n + ' }', 9000, '1'),
    'getline': (lambda n: 'BEGIN { print ' + '(getline x < ' * n + '"/no such file"' + ')' * n + ' }', 9000, '-1'),
    'operands of print': (lambda n: 'BEGIN { ORS = ""; print 1' + ', x' * n + ' }', 20000, '1' + ' ' * 20000),
    'arguments of printf': (lambda n: 'BEGIN { printf "%s"' + ', 1' * n + ' }', 20000, '1'),
    'arguments of sprintf': (lambda n: 'BEGIN { print sprintf("%s"' + ', 1' * n + ') }', 20000, '1'),
    'parts of a subscript': (lambda n: 'BEGIN { a[1' + ', 1' * n + ']; for (k in a) print length(k) }', 9000, '18001'),
    'blocks': (lambda n: 'BEGIN ' + '{' * n + ' print 1 ' + '}' * n, 2900, '1'),
    'if': (lambda n: 'BEGIN { ' + 'if (1) ' * n + 'print 1 }', 5900, '1'),
    'if with blocks': (lambda n: 'BEGIN { ' + 'if (1) { ' * n + 'print 1 ' + '} ' * n + '}', 1900, '1'),
    'if and else': (lambda n: 'BEGIN { ' + 'if (1) ' * n + 'print 1; ' + 'else x = 1; ' * n + '}', 5900, '1'),
    'else if': (lambda n: 'BEGIN { ' + 'if (0) x = 1; else ' * n + 'print 1 }', 5900, '1'),
    'while': (lambda n: 'BEGIN { ' + 'while (0) ' * n + 'x = 1; print 1 }', 5900, '1'),
    'do': (lambda n: 'BEGIN { ' + 'do ' * n + 'x++; ' + 'while (0); ' * n + 'print x }', 5900, '1'),
    'for': (lambda n: 'BEGIN { ' + 'for (; !x; ) ' * n + 'x++; print x }', 5900, '1'),
    'for in': (lambda n: 'BEGIN { a[1]; ' + 'for (k in a) ' * n + 'x++; print x }', 5900, '1'),
    'switch': (lambda n: 'BEGIN { ' + 'switch (1) { case 1: ' * n + 'print 1 ' + '} ' * n + '}', 1900, '1'),
    'cases of a switch': (lambda n: 'BEGIN { switch (3) { ' + ''.join(f'case "{i}x": y = 1; ' for i in range(n)) + 'default: print 1 } }', 20000, '1'),
    'statements': (lambda n: 'BEGIN { ' + 'x++; ' * n + 'print x }', 20000, '20000'),
    'rules': (lambda n: 'BEGIN { x++ }\n' * n + 'BEGIN { print x }', 20000, '20000'),
    'parentheses in a regular expression': (lambda n: 'BEGIN { print "a" ~ /' + '(' * n + 'a' + ')' * n + '/ }', 390, '1'),
    'groups with *': (lambda n: 'BEGIN { print "a" ~ /^' + '(' * n + 'a' + ')*' * n + '$/ }', 390, '1'),
    'groups with |': (lambda n: 'BEGIN { print "a" ~ /^' + '(b|' * n + 'a' + ')' * n + '$/ }', 390, '1'),
    'groups in a text used as one': (lambda n: 'BEGIN { for (; i < %d; i++) { r = r "("; s = s ")" } print "a" ~ r "a" s }' % n, 390, '1'),
    '* after *': (lambda n: 'BEGIN { print "b" ~ /^a' + '*' * n + '$/ }', 20000, '0'),
    '{1} after {1}': (lambda n: 'BEGIN { print "b" ~ /^b' + '{1}' * n + '$/ }', 20000, '1'),
    '{2} after {1,}': (lambda n: 'BEGIN { print "bbbb" ~ /^b' + '{1,}{2}' * n + '$/ }', 2, '1'),
    'alternatives': (lambda n: 'BEGIN { print "a" ~ /^(' + 'b|' * n + 'a)$/ }', 20000, '1'),
    'items of a regular expression': (lambda n: 'BEGIN { print "ba" ~ /^' + 'b?' * n + 'a$/ }', 9000, '1'),
    'anchors': (lambda n: 'BEGIN { print "a" ~ /' + '^' * n + 'a/ }', 20000, '1'),
    'copies that can be empty': (lambda n: 'BEGIN { print "ba" ~ /^(b*){0,%d}a$/ }' % min(n, 32767), 9000, '1'),
}


# Programs that fill a table while they are read: each has n different things of a kind. The output is what
# the program prints if it fits.
FILLING = {
    'strings': (lambda n: 'BEGIN { ' + ''.join(f'x = "{i}s"; ' for i in range(n)) + 'print x }', lambda n: f'{n - 1}s'),
    'numbers': (lambda n: 'BEGIN { ' + ''.join(f'x = {i}.5; ' for i in range(n)) + 'print x }', lambda n: f'{n - 1}.5'),
    'variables': (lambda n: 'BEGIN { ' + ''.join(f'v{i} = 7; ' for i in range(n)) + f'print v0 + v{n - 1} }}', lambda n: '14'),
    'variables that are only read': (lambda n: 'BEGIN { x = 1; ' + ''.join(f'x = v{i}; ' for i in range(n)) + 'print x "." }', lambda n: '.'),
    'arrays': (lambda n: 'BEGIN { ' + ''.join(f'a{i}[1] = 7; ' for i in range(n)) + f'print a0[1] + a{n - 1}[1] }}', lambda n: '14'),
    'regular expressions': (lambda n: 'BEGIN { s = "x1y"; ' + ''.join(f'if (s ~ /x{i}y/) c++; ' for i in range(n)) + 'print c }', lambda n: '1'),
    'cases': (lambda n: 'BEGIN { switch (3) { ' + ''.join(f'case "{i}x": y = 1; ' for i in range(n)) + 'default: print 1 } }', lambda n: '1'),
    'cases that are numbers': (lambda n: 'BEGIN { switch (3) { ' + ''.join(f'case {i}: y = {i}; break; ' for i in range(n)) + '} print y }', lambda n: '3'),
    'functions': (lambda n: ''.join(f'function f{i}(a) {{ return a + 1 }}\n' for i in range(n)) + f'BEGIN {{ print f{n - 1}(f0(1)) }}', lambda n: '3'),
    'functions that call the one before': (lambda n: 'function f0(a) { a[1] = 5 }\n' + ''.join(f'function f{i}(a) {{ f{i - 1}(a) }}\n' for i in range(1, n)) + f'BEGIN {{ f{n - 1}(z); print z[1] }}', lambda n: '5'),
    'functions that call the next one': (lambda n: ''.join(f'function f{i}(a) {{ f{i + 1}(a) }}\n' for i in range(n - 1)) + f'function f{n - 1}(a) {{ a[1] = 5 }}\nBEGIN {{ f0(z); print z[1] }}', lambda n: '5'),
    'parameters': (lambda n: 'function f(' + ', '.join(f'p{i}' for i in range(n)) + f') {{ p{n - 1} = 4; return p0 + p{n - 1} }}\nBEGIN {{ print f(3) }}', lambda n: '7'),
    'rules': (lambda n: ''.join(f'{i} == 3 {{ print "r" }}\n' for i in range(n)), lambda n: ''),
    'BEGIN rules': (lambda n: 'BEGIN { x++ }\n' * n + 'BEGIN { print x }', lambda n: str(n)),
    'range rules': (lambda n: ''.join(f'/a{i}/, /b/ {{ x++ }}\n' for i in range(n)) + 'END { print x + 0 }', lambda n: '0'),
    'jumps to one place': (lambda n: 'BEGIN { if (' + ' || '.join(f'x == {i + 1}' for i in range(n)) + ') print 1; else print 2 }', lambda n: '2'),
    'breaks of one loop': (lambda n: 'BEGIN { while (1) { ' + ''.join(f'if (x == {i}) break; ' for i in range(1, n)) + 'break }; print 3 }', lambda n: '3'),
    'long strings': (lambda n: 'BEGIN { ' + ''.join(f'x = "{i}{"-" * 40}"; ' for i in range(n)) + 'print length(x) }', lambda n: str(40 + len(str(n - 1)))),
}


def small_stack():
    """The stack a program usually gets."""
    resource.setrlimit(resource.RLIMIT_STACK, (8 << 20, resource.getrlimit(resource.RLIMIT_STACK)[1]))


def memory(candidate, work, env):
    """Arrays that grow and go away again and again take no more memory than one: (label, passed)."""
    program = 'function f(n,  a, i) { for (i = 0; i < n; i++) a["key" i] = i; return length(a) }\nBEGIN { for (; j < 2500; j++) s += f(3000); print s }'
    with subprocess.Popen([str(candidate), program], cwd=work, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE) as p:
        out = p.stdout.read()
        _, status, usage = os.wait4(p.pid, 0)
        p.returncode = os.waitstatus_to_exitcode(status)
    most = usage.ru_maxrss // (1 << 20 if sys.platform == 'darwin' else 1 << 10)
    yield f'arrays that grow and go away: {p.returncode}, {out!r:.100}, {most} MB', (p.returncode, out) == (0, b'7500000\n') and most < 200


def nesting(candidate, work, env):
    """Programs that nest: (label, passed) at a depth that has to work, and at one where the program may
    end with status 2 and say why, but not with a signal."""
    path = work / 'nested.awk'
    for label, (text, depth, output) in NESTING.items():
        for n in (depth, 100000):
            path.write_text(text(n))
            r = subprocess.run([str(candidate), '-f', str(path)], cwd=work, env=env, input=b'', capture_output=True, timeout=120, preexec_fn=small_stack)
            if n == depth or r.returncode == 0:
                ok = r.returncode == 0 and not r.stderr and (n != depth or r.stdout.rstrip(b'\n') == output.encode())
            else:
                ok = r.returncode == 2 and not r.stdout and (b'too' in r.stderr)
            yield f'{label}, {n} deep: status {r.returncode}, {r.stdout[:60]!r}, {r.stderr[:100]!r}', ok


def filling(candidate, work, env):
    """Programs that fill a table: (label, passed) at sizes that fit, about at the limits of 65536, and past
    them. Each has to end soon, and either prints the right thing or says with status 2 what is too large."""
    path = work / 'filled.awk'
    for label, (text, output) in FILLING.items():
        for n in (1000, 15000, 32700, 50000, 64990, 65432, 65536, 70000, 100000, 150000):
            path.write_text(text(n))
            if path.stat().st_size > 4 << 20:
                continue
            try:
                r = subprocess.run([str(candidate), '-f', str(path)], cwd=work, env=env, input=b'', capture_output=True, timeout=2 * LIMIT, preexec_fn=small_stack)
            except subprocess.TimeoutExpired:
                yield f'{n} {label}: does not end', False
                continue
            if r.returncode == 0:
                ok = not r.stderr and r.stdout.rstrip(b'\n') == output(n).encode()
            else:
                ok = n > 1000 and r.returncode == 2 and not r.stdout and b'too' in r.stderr
            yield f'{n} {label}: status {r.returncode}, {r.stdout[:60]!r}, {r.stderr[:100]!r}', ok


def streams(candidate, as_bsd, work, env):
    """Files, descriptors and failures of the system: (label, passed) for each check. The awks differ in
    messages and in how many files they can keep open, so these follow GNU awk and POSIX."""
    def go(program, *operands, stdin=b'', **more):
        return subprocess.run([str(candidate), program, *operands], cwd=work, env=env, input=stdin, capture_output=True, timeout=LIMIT, **more)

    done = go('BEGIN { for (n = 1; n <= 3; n++) for (i = 0; i < 99; i++) print n, i > ("many" i); '
              'for (i = 0; i < 99; i++) { close("many" i); while ((getline line < ("many" i)) > 0) s = s line ";"; close("many" i) } print length(s); print substr(s, 1, 12) }',
              preexec_fn=few_files)
    yield 'more files than descriptors', (done.returncode, done.stdout) == (0, b'1455\n1 0;2 0;3 0;\n')
    done = go('BEGIN { print "a" > "/dev/stdout"; print "b" > "/dev/stderr"; print "c" > "-"; print "e"; while ((getline x < "/dev/fd/0") > 0) print x; print (getline x < "/dev/fd/77") }', stdin=b'in\n')
    yield 'names of the standard streams', (done.returncode, done.stdout, done.stderr) == (0, b'a\nc\ne\nin\n-1\n', b'b\n')
    (work / 'folder').mkdir()
    done = go('{ print FILENAME, $0 }', 'key1.txt', 'folder', 'key1.txt')
    yield 'a directory among the operands', (done.returncode, done.stdout, bool(done.stderr)) == (0, b'key1.txt k1 11\nkey1.txt x y\n' * 2, True)
    done = go('BEGIN { print (getline x < "folder"), (getline x < "folder") }')
    yield 'getline from a directory', (done.returncode, done.stdout) == (0, b'-1 -1\n')
    done = go('BEGIN { print "x" > "folder/none/file"; print "not reached" }')
    yield 'an output file that cannot be made', (done.returncode, done.stdout, bool(done.stderr)) == (2, b'', True)
    if Path('/dev/full').exists():
        with open('/dev/full', 'wb') as full:
            for program, code in (('BEGIN { print "x" }', 2 if as_bsd else 1), ('BEGIN { for (;;) print "xyzzy" }', 2), ('BEGIN { print "x"; fflush(); print "y" > "/dev/stderr" }', 2)):
                done = subprocess.run([str(candidate), program], cwd=work, env=env, stdin=subprocess.DEVNULL, stdout=full, stderr=subprocess.PIPE, timeout=LIMIT)
                yield f'no space for the output of {program}', done.returncode == code and done.stderr and b'y\n' != done.stderr


# Pipes to and from commands, and system(). An entry is a label, the program, its input, and either None, if any
# awk of the host decides, or False, if GNU awk does and others are not asked, or the output and the exit
# status, if awks of the BSDs differ: that of 2020 has no status from close(). GNU awk has to agree with these.
COMMANDS = [
    ('print to a command', '{ print $2 | "sort -n" } END { print NR }', b'x 30\ny 4\nz 100\n', None),
    ('printf to a command', '{ printf "%s:%d\\n", $1, $2 | "sort -r" }', b'x 30\ny 4\nz 100\n', None),
    ('the order of output around commands', 'BEGIN { printf "a"; system("printf b"); printf "c"; print "d" | "cat"; close("cat"); printf "e"; "printf f" | getline x; printf x; print "g"; system(""); print "h" }', b'', None),
    ('all output is written before a command starts', 'BEGIN { print "1" > "o1.txt"; print "2" | "cat > o2.txt; sleep 0.2"; print "3"; system("cat o1.txt"); close("cat > o2.txt; sleep 0.2"); print "4" > "o1.txt"; print "5" | "cat o1.txt -"; '
     'close("cat o1.txt -"); system("cat o2.txt") }', b'', None),
    ('several pipes at once', '{ print $1 | "sort"; print $2 | "sort -n"; print $3 | "sort -r" } END { close("sort"); print "-"; close("sort -n"); print "-"; close("sort -r"); print "end" }',
     b''.join(b'%d %d %d\n' % (i * 7919 % 997, i * 31 % 100, i * 17 % 89) for i in range(3000)), False),
    ('as many pipes as lines', '{ c = "sort; echo " $1; print $2 | c } END { for (i = 1; i <= NR; i++) close("sort; echo " i); print "end" }', b''.join(b'%d v%d\n' % (i, i) for i in range(1, 41)), None),
    ('a command used again after close', 'BEGIN { for (i = 0; i < 5; i++) { print i, "a" | "cat"; print i, "b" | "cat"; close("cat"); print "-" } while (("echo x" | getline v) > 0) n++; close("echo x"); while (("echo x" | getline v) > 0) n++; '
     '"echo x" | getline v; print n, v }', b'', None),
    ('pipes are closed and waited for at the end', '{ print $0 | "sort; sleep 0.2; echo done" }', b'b\na\n', None),
    ('the end of several commands', 'BEGIN { print "1" | "cat > /dev/null; sleep 0.2; echo one"; print "2" | "cat > /dev/null; echo two"; "echo r; sleep 0.1; echo in" | getline x; print x > "/dev/stdout"; print "last" }', b'', None),
    ('the exit status with open pipes', 'BEGIN { print "x" | "cat; exit 4"; print "y"; exit 3 }', b'', None),
    ('getline from a command', 'BEGIN { while (("printf \'a b\\\\nc d e\\\\n\\\\nlast\'" | getline) > 0) print NF ":" $0 "," $2; print $0, NF }', b'', None),
    ('getline from a command into a variable, a field and an element', 'NR == 1 { "echo 12 3" | getline v; "echo 7" | getline $2; "echo q r" | getline a[$1]; print v, $0, a["l1"], NF, NR, (v > 5), ($2 < 10); $2++; print $2 }', b'l1 x y\nl2\n', None),
    ('getline from a command leaves NR alone', '{ "echo c" NR | getline; print $0, NR, FNR, NF }', b'a b\nc d\n', 'c1 1 1 1\nc2 2 2 1\n', 0),
    ('RS and commands', 'BEGIN { RS = ""; while ("printf \'a b\\\\nc\\\\n\\\\n\\\\nd\\\\n\'" | getline) print NF ":" $0; RS = "x"; while ("printf 1x2x3" | getline z) print z }', b'', None),
    ('much text to and from commands', '{ s += length($0); print | "sort | tail -n 1" } END { close("sort | tail -n 1"); while (("yes 0123456789 | head -n 40000" | getline v) > 0) { n++; s += length(v) } print n, s }', b'some words and more of them\n' * 30000, None),
    ('a long record from a command', 'BEGIN { "yes 0123456789 | head -n 100000 | tr -d \\"\\\\n\\"" | getline v; print length(v), substr(v, 999991) }', b'', None),
    ('a command that is not read to its end', 'BEGIN { "yes" | getline x; close("yes"); print x; "yes" | getline x; print x }', b'', None),
    ('commands and the main input', 'NR % 2 { print | "sort -r"; next } { "echo " $1 | getline v; print v; getline; print "after", $0 } END { print NR }', b''.join(b'%d\n' % i for i in range(1, 12)), None),
    ('commands that read what awk was given', 'BEGIN { system("cat"); print "-" }', b'one\ntwo\n', None),
    ('a file and a command of one name', 'BEGIN { print "echo out" > "sh"; print "echo run" | "sh"; print close("sh"), close("sh") + 0; while ((getline x < "sh") > 0) print x }', b'', 'run\n0 0\necho out\n', 0),
    ('one command that is read and one that is written', 'BEGIN { print "b" | "sort"; r = ("sort" | getline a); print "a" | "sort"; print r, close("sort"); print "mid"; fflush(); print close("sort"); print close("sort") }', b'', '0 0\nmid\na\nb\n0\n-1\n', 0),
    ('the status of system', 'BEGIN { print system("exit 0"), system("exit 3"), system("exit 255"), system("exit 256"), system("/no/such/command 2> /dev/null"), system("true") + system("false"); x = system("echo hi"); print x }', b'', None),
    ('the status after a signal', 'BEGIN { print system("kill -9 $$"), system("kill -15 $$"); c = "cat > /dev/null; kill -9 $$"; print "x" | c; print close(c) }', b'', '265 271\n265\n', 0),
    ('the status of close', 'BEGIN { c = "cat; exit 5"; print "x" | c; print close(c), close(c); d = "echo 1; echo 2; exit 6"; d | getline v; d | getline v; r = (d | getline v); print v, r, close(d), close(d); '
     'print "k" > "o3.txt"; print close("o3.txt"), close("o3.txt"), close("none") }', b'', 'x\n5 -1\n2 0 6 -1\n0 -1 -1\n', 0),
    ('a command that is not there', 'BEGIN { r = ("/no/such/command 2> /dev/null" | getline v); print r, v "."; print close("/no/such/command 2> /dev/null") }', b'', '0 .\n127\n', 0),
    ('fflush', 'BEGIN { system("rm -f o5.txt"); c = "cat > o5.txt"; print "a" | c; print fflush(c); system("i=0; until [ -s o5.txt ] || [ $i = 500 ]; do i=$((i + 1)); sleep 0.02; done; cat o5.txt"); print "b"; print fflush(), fflush(""), fflush("/dev/stdout"); print "c" > "o4.txt"; print fflush("o4.txt"); system("cat o4.txt"); print "d"; close(c); print "e" }', b'', '0\na\nb\n0 0 0\n0\nc\nd\ne\n', 0),
    ('commands that are numbers, or made of parts', 'BEGIN { system("echo " 1 + 1); c = "cat"; print "x", 2 | c " -"; close(c " -"); print "y" | (c); close("cat"); ("echo " "p") | getline v; "echo " "q" | getline w; print v, w }', b'', '2\nx 2\ny\np q\n', 0),
    ('a command of several lines', 'BEGIN { system("echo a\\necho b"); "for i in 1 2 3\\ndo echo $i; done | tail -n 1" | getline x; print x }', b'', None),
    ('a long command', 'BEGIN { s = "x"; while (length(s) < 60000) s = s s; system(": " s "; echo end"); (": " s "; echo two") | getline v; print v }', b'', None),
    ('commands in functions', 'function run(c, l, s) { while ((c | getline l) > 0) s = s "<" l ">"; close(c); return s } function put(x) { print x | "sort"; return x + 1 } { print run("echo " $1 "; echo " $2), put(NR) }', b'a b\nc d\ne f\n', None),
    ('print evaluates its operands before it writes', 'BEGIN { print "a", system("echo b"); print "c" system("echo d") > "/dev/stdout"; print system("echo e"), "f" | "cat"; close("cat") }', b'', 'b\na 0\nd\nc0\ne\n0 f\n', 0),
]


def commands(candidate, ref_awk, gnu, work, env):
    """COMMANDS, and commands that fail, where the message differs: (label, passed) for each."""
    def go(awk, program, stdin=b'', **more):
        for name in ('o1.txt', 'o2.txt', 'o3.txt', 'o4.txt', 'sh'):
            (work / name).unlink(missing_ok=True)
        r = subprocess.run([str(awk), program], cwd=work, env=env, input=stdin, capture_output=True, timeout=LIMIT, **more)
        return r.returncode, r.stdout, r.stderr

    for label, program, stdin, *known in COMMANDS:
        want = go(ref_awk, program, stdin) if gnu or known == [None] else None
        if known == [False] and not gnu:
            continue
        if len(known) == 2:
            text, code = known
            if want and want[:2] != (code, text.encode()):
                yield f'{label}: GNU awk prints {want!r}, not {text!r}', False
            want = code, text.encode(), b''
        got = go(candidate, program, stdin)
        yield f'{label}: {program}\n  expected {want!r:.300}\n  got      {got!r:.300}', got == want

    lines = b''.join(b'line %d\n' % i for i in range(60000))
    for label, program, stdin, code, out in [
        ('a command that ends early', '{ print | "head -n 1" } END { print "not reached" }', lines, 2, b'line 0\n'),
        ('a command that has ended, at close', 'BEGIN { c = "exec <&-; sleep 0.4"; print "x" | c; system("sleep 0.2"); print "y" | c; r = close(c); print "not reached" }', b'', 2, b''),
        ('a command that has ended, at the end', 'BEGIN { c = "exec <&-; sleep 0.4"; print "x" | c; system("sleep 0.2"); print "y" | c; exit 7 }', b'', 2, b''),
        ('output to an empty command', 'BEGIN { print "a"; print "b" | ""; print "c" }', b'', 2, b'a\n'),
        ('input from an empty command', 'BEGIN { print "a"; "" | getline; print "c" }', b'', 2, b'a\n'),
        ('an error with open pipes', 'BEGIN { print "b" | "cat > o1.txt"; print "a"; print 1 % (x + 0) }', b'', 2, b'a\n'),
    ]:
        got = go(candidate, program, stdin)
        yield f'{label}: {got!r:.300}', got[:2] == (code, out) and got[2]
        if gnu and code == 2:
            want = go(ref_awk, program, stdin)
            yield f'{label}: GNU awk does {want!r:.300}', want[:2] == (code, out)
    got = go(candidate, 'BEGIN { print "a" |& "cat" }')
    yield f'a co-process is refused: {got!r:.300}', got[0] in (1, 2) and not got[1] and b'|&' in got[2]
    got = go(candidate, 'BEGIN { for (i = 0; i < 60; i++) print i > ("many" i); print "x" | "cat"; close("cat"); "echo y" | getline v; print v; for (i = 0; i < 60; i++) print i, i > ("many" i); system("cat many7 many59 | wc -l | tr -d \\" \\"") }',
             preexec_fn=few_files)
    yield f'pipes when files have taken all descriptors: {got!r:.300}', got == (0, b'x\ny\n4\n', b'')

    # With -S, or --sandbox, a program can do nothing but read its operands and write to standard output.
    (work / 'secret.txt').write_text('secret\n')
    for program, code, out in [
        ('{ print "a"; print > "o1.txt" }', 2, b'a\n'), ('{ print >> "o1.txt" }', 2, b''), ('{ print > "/dev/stdout" }', 2, b''), ('{ print | "cat > o1.txt" }', 2, b''), ('{ printf "x" | "cat" }', 2, b''),
        ('BEGIN { print "a"; system("echo b > o1.txt"); print "c" }', 2, b'a\n'), ('BEGIN { "echo b > o1.txt; echo c" | getline; print }', 2, b''), ('BEGIN { getline < "secret.txt"; print }', 2, b''),
        ('BEGIN { ARGV[1] = "secret.txt" } { print }', 2, b''), ('BEGIN { ARGV[ARGC++] = "secret.txt" } END { print NR }', 2, b''), ('BEGIN { ARGV[2] = ARGV[1]; ARGC = 3 } { n++ } END { print n; if (0) system("x"); print close("x") }', 0, b'4\n-1\n'),
        ('{ s = s $1; getline; s = s $2 } END { print s }', 0, b'k1y\n'),
    ]:
        for flag in ('-S', '--sandbox'):
            (work / 'o1.txt').unlink(missing_ok=True)
            for awk in (candidate, ref_awk) if gnu else (candidate,):
                r = subprocess.run([str(awk), flag, program, 'key1.txt'], cwd=work, env=env, input=b'', capture_output=True, timeout=LIMIT)
                yield f'{awk} {flag} {program}: {r!r:.500}', (r.returncode, r.stdout, bool(r.stderr)) == (code, out, code != 0) and not (work / 'o1.txt').exists()


# Built for macOS, fawk does as its awk, which is that of the BSDs, elsewhere as gawk: (label, arguments, standard input,
# exit status, output of the awk of the BSDs with standard error in between, that of gawk).
SIDES = [
    ('the output before close() of a command', ['BEGIN { print "x" | "sort"; print "end"; close("sort"); print "more" }'], b'', 0, b'x\nend\nmore\n', b'end\nx\nmore\n'),
    ('the output before close() of a command, to the name of standard output', ['BEGIN { print "a"; print "x" | "sort"; print "b" > "/dev/stdout"; for (i = 0; i < 90; i++) print i + 0.5; close("sort"); print "c" }'],
     b'', 0, b'a\nb\nx\n' + b''.join(b'%d.5\n' % i for i in range(90)) + b'c\n', b'a\nb\n' + b''.join(b'%d.5\n' % i for i in range(90)) + b'x\nc\n'),
    ('the output before a command that is read', ['BEGIN { print "a"; "echo c >&2; echo b" | getline x; print x }'], b'', 0, b'a\nc\nb\n', b'c\na\nb\n'),
    ('the output before a file that is read', ['BEGIN { print "a"; getline x < "key1.txt"; print "b" > "/dev/stderr"; print "c" }'], b'', 0, b'a\nb\nc\n', b'b\na\nc\n'),
    ('the output before a file that is written', ['BEGIN { print "a"; print "f" > "o6.txt"; print "b" > "/dev/stderr"; print "c" }'], b'', 0, b'a\nb\nc\n', b'b\na\nc\n'),
    ('the output before a standard stream', ['BEGIN { print "a"; print "b" > "/dev/stderr"; getline x < "/dev/stdin"; print x > "/dev/stderr"; print "c" }'], b's\n', 0, b'b\na\ns\nc\n', b'b\ns\na\nc\n'),
    ('the output before getline', ['BEGIN { print "x" | "sort"; print "a"; getline y < "key1.txt"; print "b"; getline y < "key1.txt"; print "c"; close("sort") }'], b'', 0, b'a\nb\nx\nc\n', b'a\nb\nc\nx\n'),
    ('the output before getline, with more after it was written', ['BEGIN { print "x" | "sort"; getline y < "key1.txt"; print "a"; getline y < "key1.txt"; fflush(); print "b"; close("sort") }'], b'', 0, b'a\nx\nb\n', b'a\nb\nx\n'),
    ('the output before getline, and standard error', ['BEGIN { getline y < "key1.txt"; print "a"; getline y < "key1.txt"; print "b"; print "c" > "/dev/stderr"; print "d" }'], b'', 0, b'a\nc\nb\nd\n', b'c\na\nb\nd\n'),
    ('commands end in the order of their places', ['BEGIN { getline x < "key1.txt"; print 1 | "sort"; print 2 | "sort -r"; close("key1.txt"); print 3 | "sort -n"; print 4 | "sort -k1" }'], b'', 0, b'3\n1\n2\n4\n', b'4\n3\n2\n1\n'),
    ('a command ends after the rest of the output', ['BEGIN { print "x" | "cat; exit 4"; print "y"; exit 3 }'], b'', 3, b'y\nx\n', b'x\ny\n'),
    ('several commands end in the order they began', ['BEGIN { print "1" | "cat > /dev/null; sleep 0.2; echo one"; print "2" | "cat > /dev/null; echo two"; print "last" }'], b'', 0,
     b'last\none\ntwo\n', b'two\none\nlast\n'),
    ('a command and a file at the end', ['BEGIN { print "to the file" > "o6.txt"; print "x" | "cat - o6.txt"; print "y" }'], b'', 0, b'y\nx\nto the file\n', b'x\nto the file\ny\n'),
    ('the name of standard input', ['BEGIN { printf "<%s>", FILENAME } { printf "[%s]", FILENAME } END { print "(" FILENAME ")" }'], b'a\nb\n', 0, b'<>[][]()\n', b'<>[-][-](-)\n'),
    ('the name of standard input after an assignment', ['{ print "[" FILENAME "]" x }', 'x=1'], b'a\n', 0, b'[]1\n', b'[-]1\n'),
    ('-Ft', ['-Ft', '{ print $2; print NF }'], b'atb\tc\n', 0, b'c\n2\n', b'b\tc\n2\n'),
    ('IGNORECASE', ['BEGIN { IGNORECASE = 1 } /abc/'], b'ABC\nabc\n', 0, b'abc\n', b'ABC\nabc\n'),
    ('IGNORECASE of -v', ['-v', 'IGNORECASE=1', '/abc/'], b'ABC\nabc\n', 0, b'abc\n', b'ABC\nabc\n'),
    ('IGNORECASE of an operand', ['/abc/', '-', 'IGNORECASE=1', 'key1.txt', 'IGNORECASE=0', '-'], b'ABC\nabc\n', 0, b'abc\n', b'abc\n'),
    ('IGNORECASE of an operand', ['/K/', 'key1.txt', 'IGNORECASE=1', 'key1.txt', 'IGNORECASE=0', 'key1.txt'], b'', 0, b'', b'k1 11\n'),
]

# What of GNU awk fawk has too, where it does as that: (label, arguments, standard input, output, locale[, exit status]).
# With a status of 0, 1 or 2 there is a message too, a warning or an error.
HAS_GNU = [
    ('IGNORECASE and comparisons', ['BEGIN { IGNORECASE = 1; print "a" == "A", "a" != "A", "a" < "B", "B" < "a", "_" < "A", "[" < "B", "abc" < "ABD", "ab" < "ABC", ("ABC" > "ab"), "" < "a", "10" == 10.0, "1E1" < "1e2", "ab" == "ABC", "aBcDeFgHiJ" == "AbCdEfGhIj", '
      '"aBcDeFgHiJ" < "AbCdEfGhIk", "@" == "`", "{" == "[" }'], b'', '1 0 1 0 1 1 1 1 1 1 1 1 0 1 1 0 0\n', 'C'),
    ('IGNORECASE and comparisons that decide', ['BEGIN { IGNORECASE = 1 } $1 == "ZED" { print NR } $1 == $2, $1 == "last" { print "in", NR } { if ($1 != $2) print "n"; while ($1 == $2 && i++ < 2) print "w"; print $1 == "a" && $2 == "B" ? "t" : "f"; x[$1] } END { print length(x), "A" in x }'],
     b'zed q\nA b\nab AB\nLast 1\n', '1\nn\nf\nn\nt\nin 3\nw\nw\nf\nin 4\nn\nf\n4 1\n', 'C'),
    ('IGNORECASE and switch', ['BEGIN { IGNORECASE = 1; switch ("A") { case "b": print 1; break; case "a": print 2; break; default: print 3 } switch ("xAy") { case /b/: print 4; break; case /a/: print 5 } switch ("ab") { case "AC": print 6; break; case "AB": print 7 } }'], b'', '2\n5\n7\n', 'C'),
    ('IGNORECASE and index(), match(), sub(), gsub()', ['BEGIN { IGNORECASE = 1; print index("xAb", "aB"), index("xAbc", "BCd"), index("aabaB", "AbAb"), index("Q", "q"), match("foo BAR", /bar$/), RSTART, RLENGTH, match("xYZ", "yz"); s = "Hello World"; n = gsub(/o/, "0", s); m = gsub("L", "<&>", s); print n, m, sub(/WO|0r/, "-", s), s }'],
     b'', '2 0 2 1 5 5 3 2\n2 3 1 He<l><l>0 W-<l>d\n', 'C'),
    ('IGNORECASE and expressions', ['BEGIN { IGNORECASE = 1; print "ab" ~ "A" "B", "a.B" ~ /A\\.b/, "aab" ~ /^A{2}B$/, "xyz" ~ /(X|q)Y*Z/, "a\\tb" ~ /A\\tB/, "K" ~ /[[:lower:]]/, "k" ~ /[[:upper:]]/, "k" ~ /[^K]/, "[" ~ /[A-z]/, "[" ~ /[a-c]/, "M" ~ /[l-n]/, "l" ~ /[L]/, "a" ~ /\\101/, "A" ~ "\\x61", "@" ~ /`/, "{" ~ /\\[/, "xK" ~ /\\<XK\\>/ }'],
     b'', '1 1 1 1 1 1 1 0 1 0 1 1 1 1 0 0 1\n', 'C'),
    ('IGNORECASE and separators of one character', ['-v', 'IGNORECASE=1', '-v', 'RS=q', '-F', 'b', '{ n = split($0, a, "x"); printf "%d %s %d %s|", NF, $1, n, a[1] }'], b'aBcbd1Q2q3X4x5', '2 aBc 1 aBcbd1Q2|1 3X4x5 2 3X4|', 'C'),
    ('IGNORECASE and separators that are expressions', ['-v', 'IGNORECASE=1', '-v', 'RS=[q]', '-F', '[b]', '{ n = split($0, a, /x/); m = split($0, b, "x|y"); printf "%d %s %d %s %d|", NF, $1, n, a[1], m }'], b'aBcbd1Q2q3X4x5Y', '3 a 1 aBcbd1 1|1 2 1 2 1|1 3X4x5Y 3 3 4|', 'C'),
    ('IGNORECASE that changes', ['{ IGNORECASE = NR % 2; print /ZED/, $1 ~ "zE" "d", $1 == "ZeD", index($1, "ED"), gsub(/e/, "&"), split($1, a, /E/) }'], b'zed\nzed\nZED\nZED\nZeD', '1 1 1 2 1 2\n0 0 0 0 1 1\n1 1 1 2 1 2\n1 0 0 2 0 2\n1 1 1 2 1 2\n', 'C'),
    ('IGNORECASE that changes and FS', ['BEGIN { FS = "b+" } NR == 1 { IGNORECASE = 1; print NF; $0 = $0; print NF; next } NR == 2 { IGNORECASE = 0 } { print NF; $0 = $0; print NF }'], b'aBcbd\naBcbd\naBcbd\n', '2\n3\n3\n2\n2\n2\n', 'C'),
    ('IGNORECASE that changes and RS', ['BEGIN { RS = "b|q"; IGNORECASE = 1 } { printf "%s;", $0 } NR == 2 { IGNORECASE = 0 } NR == 4 { IGNORECASE = 1 }'], b'1B2b3B4b5b6B7Q8', '1;2;3B4;5;6;7;8;', 'C'),
    ('IGNORECASE and what is true', ['BEGIN { IGNORECASE = 0; printf "a" == "A"; IGNORECASE = "0"; printf "a" == "A"; IGNORECASE = ""; printf "a" == "A"; IGNORECASE = -1; printf "a" == "A"; IGNORECASE = none; printf "a" == "A"; IGNORECASE = 0.5; printf "a" == "A"; '
      'IGNORECASE++; print IGNORECASE; IGNORECASE = "10"; sub(/1/, "", IGNORECASE); print "a" == "A"; sub(/0/, "", IGNORECASE); print "a" == "A"; "echo 0" | getline IGNORECASE; print "a" == "A", IGNORECASE + 0 }'], b'', '0101011.5\n1\n0\n0 0\n', 'C'),
    ('IGNORECASE=0 of -v', ['-v', 'IGNORECASE=0', '-v', 'x=A', 'BEGIN { print "a" == x, IGNORECASE }'], b'', '0 0\n', 'C'),
    ('IGNORECASE of -v that is a text', ['-v', 'IGNORECASE=no', '-v', 'x=A', 'BEGIN { print "a" == x, IGNORECASE }'], b'', '1 no\n', 'C'),
    ('IGNORECASE and the characters in the middle of a pattern', ['BEGIN { IGNORECASE = 1 } /needle/ { n++ } /the long text/ && $3 == "LONG" { print } $1 ~ /^x|y$/ { m++ } END { print n, m, NR }'], b'a nEEdle\nin The LONG Text of it\nXa\naY\naYa\n' * 3, 'in The LONG Text of it\n' * 3 + '3 6 15\n', 'C'),
    ('IGNORECASE and bytes', ['BEGIN { IGNORECASE = 1; print "\\303\\251" == "\\303\\211", "\\351" ~ /\\311/, "\\351" ~ /[\\311]/, "\\351a" == "\\351A" }'], b'', '0 0 0 1\n', 'C'),
    ('IGNORECASE and characters', ['BEGIN { IGNORECASE = 1; print "é" ~ /É/, "é" == "É", "é" ~ /[É]/, "é" ~ /[^É]/, "É" ~ /^[é]$/, "[" ~ /[A-z]/, "K" ~ /[[:lower:]]/, "ſ" ~ /s/, "s" ~ /ſ/, "S" ~ /[ſ]/, "K" ~ /k/, "ı" ~ /i/, "i" ~ /İ/, "ß" ~ /ẞ/, "Σ" ~ /ς/, "ς" ~ /σ/, "ǆ" ~ /ǅ/, "ſ" == "s", "éa" < "ÉB" }'],
     b'', '1 1 1 0 1 0 1 1 1 1 1 1 0 0 1 1 1 0 1\n', 'C.UTF-8'),
    ('IGNORECASE and nothing but a comparison of characters', ['BEGIN { IGNORECASE = 1 } $1 == $2 { print NR }'], 'é É\né e\nжЖ Жж\nⱥ Ⱥ\nǆ ǅ\n'.encode(), '1\n3\n5\n', 'C.UTF-8'),
    ('IGNORECASE and numbers', ['BEGIN { IGNORECASE = 1; print 10 < 9, 10 < "9", 1e1 == 10 } { print $1 < $2, $1 == $2, $1 < "b" }'], b'10 9\n1e1 10\n1E1 a\n', '0 1 1\n0 0 1\n0 1 1\n1 0 1\n', 'C'),
    ('IGNORECASE and classes of characters', ['BEGIN { IGNORECASE = 1 } { print $1 ~ /[[:lower:]]/, $1 ~ /[[:upper:]]/, $1 ~ /[^[:lower:]]/, $1 ~ /[[:digit:]]/, $1 ~ /[¡-ÿ]/, $1 ~ /[°-ʯ]/, $1 ~ /[^°-ʯ]/ }'], 'É\né\nµ\nı\nɐ\nɑ\nɒ\nʙ\nʯ\n°\nª\n1\nⱥ\nⱯ\n'.encode(),
     '1 1 0 0 1 1 0\n1 1 0 0 1 1 0\n1 1 0 0 0 0 1\n1 1 0 0 0 0 1\n1 1 0 0 0 0 1\n1 1 0 0 0 0 1\n1 1 0 0 0 0 1\n1 1 0 0 0 1 0\n1 1 0 0 0 1 0\n0 0 1 0 1 1 0\n1 1 0 0 1 0 1\n0 0 1 1 0 0 1\n1 1 0 0 0 1 0\n1 1 0 0 0 0 1\n', 'C.UTF-8'),
    ('IGNORECASE and ranges of characters', ['BEGIN { IGNORECASE = 1 } { print /^[à-ý]$/, /^[À-Ý]$/, /^[^à-ý]$/, /^[a-é]$/, /^[ß]$/, /^[ǅ]$/, /^[ⱥ-ⱦ]$/ }'], 'à\nÞ\n÷\n×\nÿ\nŸ\nſ\ns\nẞ\nß\nZ\nǄ\nȺ\nȾ\né\n日\n'.encode(),
     '1 1 0 1 0 0 0\n0 0 1 0 0 0 0\n0 0 1 0 0 0 0\n1 1 0 0 0 0 0\n0 0 1 0 0 0 0\n0 0 1 0 0 0 0\n0 0 1 1 0 0 0\n0 0 1 1 0 0 0\n0 0 1 0 0 0 0\n0 0 1 0 1 0 0\n0 0 1 1 0 0 0\n0 0 1 0 0 1 0\n0 0 1 0 0 0 1\n0 0 1 0 0 0 1\n1 1 0 1 0 0 0\n0 0 1 0 0 0 0\n', 'C.UTF-8'),
    ('IGNORECASE, index() and others with characters', ['BEGIN { IGNORECASE = 1; FS = "[é]|ж+" } { print NF, $2, index($0, "éCOLE"), match($0, /ÉC/), split($0, a, /Л/), gsub(/[Б-Ж]/, "<&>"), $0 }'], '日École бЖ\nab école\nжЖлЛ\n'.encode(),
     '3 cole б 2 2 1 2 日École <б><Ж>\n2 cole 4 4 1 0 ab école\n2 лЛ 0 0 3 2 <ж><Ж>лЛ\n', 'C.UTF-8'),
    ('RT', ['{ printf "%s[%s]", $0, RT } END { print length(RT) }', 'key1.txt', 'half.txt', 'none.txt'], b'', 'k1 11[\n]x y[\n]u v[\n]w[]0\n', 'C'),
    ('RT and what it is worth', ['BEGIN { print RT == 0, RT == "" } { print RT == 0, RT == "", RT == 1, RT < 10 }', 'RS=1', 'key1.txt', 'half.txt'], b'', '0 1\n0 0 1 1\n0 0 1 1\n0 0 1 1\n1 1 0 1\n1 1 0 1\n', 'C'),
    ('RT and an expression as RS', ['-v', 'RS=[ \\n]+|x+', '{ printf "%s[%s]", $0, RT }'], b'a  b\n\nxxc xd', 'a[  ]b[\n\n][xx]c[ ][x]d[]', 'C'),
    ('RT and lines with nothing', ['-v', 'RS=', '{ printf "%s[%s]", $1, RT } END { printf "%s", RT }'], b'\n\na b\nc\n\n\n\nd\n\ne\n', 'a[\n\n\n\n]d[\n\n]e[\n]\n', 'C'),
    ('RT and lines with nothing at the end', ['-v', 'RS=', '{ printf "%s[%s]", $1, RT }'], b'a\n\nb', 'a[\n\n]b[]', 'C'),
    ('RT and case', ['-v', 'RS=b+', '-v', 'IGNORECASE=1', '{ printf "%s[%s]", $0, RT }'], b'aBbcbdBB', 'a[Bb]c[b]d[BB]', 'C'),
    ('RT and characters', ['-v', 'RS=é|ж+', '{ printf "%s[%s]%d", $0, RT, length(RT) }'], 'aébжжcЖ'.encode(), 'a[é]1b[жж]2cЖ[]0', 'C.UTF-8'),
    ('RT of getline', ['BEGIN { while ((getline x < "half.txt") > 0) printf "%s[%s]", x, RT; RT = "k"; getline x < "half.txt"; getline x < "nothing"; print RT; "echo a" | getline; printf "%s", RT; "printf a" | getline; print RT; getline RT < "key1.txt"; print RT } '
                       '{ getline; printf "%s", RT; getline y; printf "%s", RT; getline RT; print RT }'], b'1\n2\n3\n4\n5', 'u v[\n]w[]k\n\n\nk1 11\n\n\n4\n\n', 'C'),
    ('RT that is assigned', ['-v', 'RT=7', 'BEGIN { print RT + 1 } { RT = RT "+"; printf "%s", RT; sub(/\\n/, "-", RT); $1 = RT; print; $0 = RT; print NF; RT++; print RT }', 'key1.txt', 'RT=3', 'half.txt'], b'', '8\n\n+-+ 11\n1\n1\n\n+-+ y\n1\n1\n\n+-+ v\n1\n1\n++\n1\n1\n', 'C'),
    ('RT, many records and a separator at the end of what is read', ['-v', 'RS=7+\\n|5', '{ n += length(RT); c[RT]++ } END { print n, NR, c["7\\n"], c["77\\n"], c["777\\n"], c["5"], c[""] }'], ''.join(f'{i}\n' for i in range(90000)).encode(), '65000 55001 8100 810 81 46000 1\n', 'C'),
    ('RT, many records and one byte as RS', ['{ n += length(RT) } END { print n, NR, NF, RT == "\\n" }'], ''.join(f'{i}\n' for i in range(90000)).encode(), '90000 90000 1 1\n', 'C'),
    ('RT and a long separator', ['-v', 'RS=x(y|z)*x', '{ print length(), length(RT) }'], b'a' * 200000 + b'x' + b'yz' * 300000 + b'x' + b'b', '200000 600002\n1 0\n', 'C'),
    ('ERRNO', ['BEGIN { print ERRNO == 0, ERRNO == ""; print (getline x < "nothing"), ERRNO; print (getline x < "key1.txt"), ERRNO; print (getline x < "place"), ERRNO; print (getline x < "key1.txt/a"), ERRNO; print (getline x < "key1.txt/"), ERRNO; '
               'print (getline x < "nothing/a"), ERRNO; s = sprintf("%300s", ""); gsub(/ /, "n", s); print (getline x < s), ERRNO; print (getline x < ("place/" s)), ERRNO; while (length(s) < 5000) s = s "/" s; print (getline x < s), ERRNO; '
               'system("ln -sf loop loop"); print (getline x < "loop"), ERRNO; print (getline x < "loop/a"), ERRNO; ERRNO = "k"; print (("exit 3" | getline)), ERRNO }'], b'', '0 1\n-1 No such file or directory\n1 No such file or directory\n-1 Is a directory\n-1 Not a directory\n-1 Not a directory\n-1 No such file or directory\n-1 File name too long\n-1 File name too long\n-1 File name too long\n-1 Too many levels of symbolic links\n-1 Too many levels of symbolic links\n0 k\n', 'C'),
    ('ERRNO and close()', ['BEGIN { print close("nothing"), ERRNO; ERRNO = 0; getline x < "key1.txt"; print close("key1.txt"), ERRNO; print close("key1.txt"), ERRNO; getline x < "place"; print close("place"), ERRNO }'], b'', '-1 close of redirection that was never opened\n0 0\n-1 close of redirection that was never opened\n-1 close of redirection that was never opened\n', 'C'),
    ('ERRNO and a directory that is read often', ['BEGIN { while ((getline x < "place") < 0 && n < 3000) n++; print n, ERRNO }'], b'', '3000 Is a directory\n', 'C'),
    ('ERRNO and the next file', ['BEGIN { getline x < "nothing" } { print FNR, "[" ERRNO "]"; ERRNO = "k" } END { print ERRNO }', 'key1.txt', '-'], b'a\nb\n', '1 []\n2 [k]\n1 []\n2 [k]\nk\n', 'C'),
    ('ARGIND', ['BEGIN { print ARGIND } { print ARGIND, FILENAME } END { print ARGIND; ARGIND = "k"; print ARGIND }', '', 'key1.txt', '', 'y=2', 'half.txt', 'z=ARGIND'], b'', '0\n2 key1.txt\n2 key1.txt\n5 half.txt\n5 half.txt\n6\nk\n', 'C'),
    ('ARGIND and no file', ['{ print ARGIND } END { print ARGIND }', 'x=1'], b'a\n', '1\n1\n', 'C'),
    ('systime()', ['BEGIN { t = systime(); srand(); print (t - srand() < 2), (t == int(t)), (t > 1e9), (systime() - t < 5) } function f(t) { return systime() > t } BEGIN { print f(0), (systime() + 1 > systime()) }'], b'', '1 1 1 1\n1 1\n', 'C'),
    ('systime() and an argument', ['BEGIN { print systime(1) }'], b'', '', 'C', 1),
    ('BEGINFILE and ENDFILE', ['BEGINFILE { print "B", FILENAME, ARGIND, FNR, NR, NF, "[" $0 "]" } { print } ENDFILE { print "E", FILENAME, FNR, NR, NF, "[" $0 "]"; FNR = 7; NR += 10 } END { print NR, FNR, $0 }', 'key1.txt', 'none.txt', 'half.txt', '-'], b'a b', 'B key1.txt 1 0 0 0 []\nk1 11\nx y\nE key1.txt 2 2 2 [x y]\nB none.txt 2 0 12 0 []\nE none.txt 0 12 0 []\nB half.txt 3 0 22 0 []\nu v\nw\nE half.txt 2 24 1 [w]\nB - 4 0 34 0 []\na b\nE - 1 35 2 [a b]\n45 7 a b\n', 'C'),
    ('BEGINFILE and ENDFILE, standard input', ['BEGINFILE { print "B", FILENAME } { print } ENDFILE { print "E", FILENAME, FNR }'], b'a\nb', 'B -\na\nb\nE - 2\n', 'C'),
    ('BEGINFILE alone', ['BEGINFILE { print FILENAME; FS = ARGIND % 2 ? "1" : " " } END { print NR, $1 }', 'key1.txt', 'half.txt', 'key1.txt'], b'', 'key1.txt\nhalf.txt\nkey1.txt\n6 x y\n', 'C'),
    ('ENDFILE alone', ['ENDFILE { print $0, NF, FNR; $0 = "new x" } END { print $0, NF }', 'key1.txt', 'none.txt', 'half.txt'], b'', 'x y 2 2\nnew x 2 0\nw 1 2\nnew x 2\n', 'C'),
    ('several rules for a file', ['BEGINFILE { a = a "1" } ENDFILE { a = a "3" } BEGINFILE { a = a "2"; next_ = 1 }\nENDFILE { a = a "4" } END { print a }', 'key1.txt', 'none.txt'], b'', '12341234\n', 'C'),
    ('BEGINFILE and BEGIN that ends the program', ['BEGIN { exit } BEGINFILE { print 1 } ENDFILE { print 2 }', 'key1.txt'], b'', '', 'C'),
    ('BEGINFILE and files that cannot be read', ['BEGINFILE { if (ERRNO) { print ARGIND, FILENAME, ERRNO; nextfile } } ENDFILE { print "E", FILENAME } { print }', 'nothing', 'key1.txt', 'place', 'none.txt/x', 'half.txt'], b'', '1 nothing No such file or directory\nk1 11\nx y\nE key1.txt\n3 place Is a directory\n4 none.txt/x Not a directory\nu v\nw\nE half.txt\n', 'C'),
    ('BEGINFILE and a file that is missing', ['BEGINFILE { print "B", ERRNO; ERRNO = "" } { print }', 'key1.txt', 'nothing', 'half.txt'], b'', 'B \nk1 11\nx y\nB No such file or directory\n', 'C', 2),
    ('BEGINFILE and a directory', ['BEGINFILE { print "B", ERRNO } { print } ENDFILE { print "E" }', 'place', 'half.txt'], b'', 'B Is a directory\nB \nu v\nw\nE\n', 'C', 0),
    ('ENDFILE and a directory', ['{ print } ENDFILE { print "E", FILENAME }', 'key1.txt', 'place', 'half.txt'], b'', 'k1 11\nx y\nE key1.txt\nu v\nw\nE half.txt\n', 'C', 0),
    ('nextfile in BEGINFILE', ['function skip() { if (ARGIND % 2) nextfile; return 1 } BEGINFILE { x = skip() skip(); print "B" x } { print FILENAME, $0; if (ARGIND == 4) nextfile } ENDFILE { print "E", FNR, NR } END { print NR }', 'key1.txt', 'key1.txt', 'half.txt', 'key1.txt', 'half.txt'], b'', 'E 0 0\nB11\nkey1.txt k1 11\nkey1.txt x y\nE 2 2\nE 0 2\nB11\nkey1.txt k1 11\nE 1 3\nE 0 3\n3\n', 'C'),
    ('next in BEGINFILE', ['BEGINFILE { next }', 'key1.txt'], b'', '', 'C', 1),
    ('next in ENDFILE', ['ENDFILE { if (0) next }', 'key1.txt'], b'', '', 'C', 1),
    ('nextfile in ENDFILE', ['ENDFILE { nextfile }', 'key1.txt'], b'', '', 'C', 1),
    ('getline in BEGINFILE', ['BEGINFILE { getline }', 'key1.txt'], b'', '', 'C', 1),
    ('getline in ENDFILE', ['ENDFILE { while (getline x) y++ }', 'key1.txt'], b'', '', 'C', 1),
    ('next in a function called from BEGINFILE', ['function f() { next } BEGINFILE { print "a"; f() }', 'key1.txt'], b'', 'a\n', 'C', 2),
    ('nextfile in a function called from ENDFILE', ['function f() { nextfile } ENDFILE { print "a"; f() }', 'key1.txt'], b'', 'a\n', 'C', 2),
    ('getline in a function called from BEGINFILE', ['function f() { getline } BEGINFILE { print "a"; f() }', 'key1.txt'], b'', 'a\n', 'C', 2),
    ('getline from elsewhere in rules for a file', ['BEGINFILE { while ((getline l < FILENAME) > 0) print "<" l; close(FILENAME); c = "cat " FILENAME; while ((c | getline) > 0) print "|" $0; close(c); print NR } { print } ENDFILE { while ((getline l < FILENAME) > 0) print ">" l; close(FILENAME) }', 'key1.txt', 'half.txt'], b'', '<k1 11\n<x y\n|k1 11\n|x y\n0\nk1 11\nx y\n>k1 11\n>x y\n<u v\n<w\n|u v\n|w\n2\nu v\nw\n>u v\n>w\n', 'C'),
    ('return in BEGINFILE', ['BEGINFILE { return }', 'key1.txt'], b'', '', 'C', 1),
    ('BEGINFILE without an action', ['BEGINFILE\n{ print }', 'key1.txt'], b'', '', 'C', 1),
    ('BEGINFILE as a range', ['BEGINFILE, /x/ { print }', 'key1.txt'], b'', '', 'C', 1),
    ('ENDFILE as a variable', ['{ ENDFILE = 1 }', 'key1.txt'], b'', '', 'C', 1),
    ('BEGINFILE as a function', ['function BEGINFILE() { }'], b'', '', 'C', 1),
    ('RT as a parameter', ['function f(RT) { }'], b'', '', 'C', 1),
    ('ERRNO as a function', ['function ERRNO() { }'], b'', '', 'C', 1),
    ('exit in rules for a file', ['function g() { h() } function h() { if (ARGIND == 2) exit 3 } BEGINFILE { g() } { print } ENDFILE { print "E" } END { print "end", NR; exit }', 'key1.txt', 'half.txt'], b'', 'k1 11\nx y\nE\nend 2\n', 'C', 3),
    ('exit in ENDFILE while END reads', ['ENDFILE { print "E"; exit 4 } BEGIN { getline; getline; exit } END { print $0; getline; print "after"; }', 'key1.txt', 'half.txt'], b'', 'x y\nE\n', 'C', 4),
    ('getline that goes to the next file', ['BEGIN { while ((getline l) > 0) print l, FILENAME, FNR } BEGINFILE { print "B" } ENDFILE { print "E" } END { print (getline), NR }', 'key1.txt', 'none.txt', 'half.txt'], b'', 'B\nk1 11 key1.txt 1\nx y key1.txt 2\nE\nB\nE\nB\nu v half.txt 1\nw half.txt 2\nE\n0 4\n', 'C'),
    ('getline in functions that the rules for a file call too', ['function f(n, l) { l = n; if (n > 5) return n; getline; return l "" n "" $0 } BEGINFILE { z = f(7) f(9); print "B" z } ENDFILE { print "E", f(6) } { print f(3) }', 'key1.txt', 'half.txt', 'key1.txt'], b'', 'B79\n33x y\nE 6\nB79\n33w\nE 6\nB79\n33x y\nE 6\n', 'C'),
    ('getline in expressions while the rules for a file change them', ['{ x = 1; y = x + getline + x; print y, x; $2 = "q" (getline $2); print; print NF; a[getline] = $0 NR; a[NR, getline] = NR; n = 0; for (i in a) n++; print n, $1 } BEGINFILE { x = 10; $0 = "1 2 3 4"; delete a; a["k"] = 1 } ENDFILE { x += 100; $5 = "z"; print }',
      'key1.txt', 'half.txt', 'key1.txt', 'key1.txt', 'half.txt', 'key1.txt', 'key1.txt'], b'', '3 1\nx y   z\n1 q1 3 4\n4\nw    z\n2 k1\nx y   z\n12 10\nk1 q1\n2\nk1 q1   z\n3 w\nw    z\n3 1\nx y   z\n1 q1 3 4\n4\nx y   z\n3 x\n', 'C'),
    ('ARGV that BEGINFILE changes', ['BEGINFILE { print FILENAME; if (n++ > 2) exit; ARGV[ARGC++] = n % 2 ? "half.txt" : "key1.txt"; delete ARGV[2] }', 'key1.txt', 'none.txt'], b'', 'key1.txt\nhalf.txt\nkey1.txt\nhalf.txt\n', 'C'),
    ('$0 in BEGINFILE', ['BEGINFILE { print; print NF; $0 = "from begin"; print $2; $3 = "x" } { print } ENDFILE { print $0 }', 'key1.txt', 'none.txt'], b'', '\n0\nbegin\nk1 11\nx y\nx y\n\n0\nbegin\nfrom begin x\n', 'C'),
    ('$0 in several rules for a file', ['BEGINFILE { $0 = "a b"; RT = "x"; FNR = 3; $4 = "d" } BEGINFILE { print NF, "[" $0 "]", RT, FNR; $0 = "k"; if (ARGIND == 3) nextfile } ENDFILE { print; $0 = "q" } ENDFILE { print "E" $0 } BEGINFILE { } END { print NF, $0 }', 'key1.txt', 'none.txt', 'half.txt', 'none.txt'], b'', '0 [] x 3\nx y\nEq\n0 [] x 3\n\nEq\n0 [] x 3\nk\nEq\n0 [] x 3\n\nEq\n1 q\n', 'C'),
    ('nextfile after getline has read everything', ['function f() { nextfile } BEGINFILE { print "B", FILENAME } ENDFILE { print "E", FILENAME, FNR, NR; NR += 100 } FNR == 2 { while ((getline v) > 0) n++; if (n == 1) f(); nextfile } END { print NR, FNR, n, v }', 'key1.txt', 'none.txt', 'half.txt'], b'', 'B key1.txt\nE key1.txt 2 2\nB none.txt\nE none.txt 0 102\nB half.txt\nE half.txt 2 204\nE half.txt 2 304\n404 2 2 w\n', 'C'),
    ('nextfile twice after the last record', ['ENDFILE { print "E", FILENAME, FNR; $0 = "n m o" } FNR == 2 { k = getline; print k, $0; nextfile } END { print NR, FNR, NF, $0; print getline, $0 }', 'half.txt'], b'', 'E half.txt 2\n0 n m o\nE half.txt 2\n2 2 3 n m o\n0 n m o\n', 'C'),
    ('RT before anything is read', ['BEGIN { print RT == 0, RT == "", length(RT) }'], b'', '0 1 0\n', 'C'),
    ('RT and an RS that changes', ['{ print $0 "|" RT; RS = RS == "\\n" ? ";" : "\\n" }'], b'a b;c\nd;e', 'a b;c|\n\nd|;\ne|\n', 'C'),
    ('ARGIND and an empty operand', ['BEGINFILE { print ARGIND } END { print ARGIND }', 'key1.txt', '', 'none.txt', '', ''], b'', '1\n3\n3\n', 'C'),
    ('getline from an empty name', ['BEGIN { print "a"; getline x < ""; print "b" }'], b'', 'a\n', 'C', 2),
    ('next in a function called from BEGIN after a getline that began a file', ['function f() { next } BEGINFILE { x } BEGIN { getline; print; f(); print "a" }', 'key1.txt'], b'', 'k1 11\n', 'C', 2),
    ('RT and an input of newlines alone', ['-v', 'RS=', 'BEGIN { getline < "key1.txt"; print "[" RT "]"; print getline < "none.txt", "[" RT "]"; x = getline y < "-"; print x, "[" RT "]", RT == 0; RT = "u"; print getline y < "-", RT } ENDFILE { print FILENAME, "[" RT "]" }', 'key1.txt', 'none.txt'], b'\n\n', '[\n]\n0 [\n]\n0 [] 1\n0 u\nkey1.txt [\n]\nnone.txt [\n]\n', 'C'),
    ('RT and a last file of newlines alone', ['-v', 'RS=', '{ print RT "." } END { print NR, FNR, $0, "[" RT "]", RT == 0 }', 'key1.txt', 'half.txt', 'key1.txt', '-'], b'\n', '\n.\n.\n\n.\n3 0 k1 11\nx y [] 1\n', 'C'),
    ('a range over files and their rules', ['/11/, /w/ { print FILENAME, $0 } BEGINFILE { print "B" } ENDFILE { print "E" }', 'key1.txt', 'half.txt', 'key1.txt'], b'', 'B\nkey1.txt k1 11\nkey1.txt x y\nE\nB\nhalf.txt u v\nhalf.txt w\nE\nB\nkey1.txt k1 11\nkey1.txt x y\nE\n', 'C'),
    ('much memory in BEGINFILE', ['BEGINFILE { s = s sprintf("%*s", 300000, ARGIND) } { s = s $0 } ENDFILE { print length(s), NR, FNR, $0 }', 'key1.txt', 'half.txt', 'key1.txt', 'half.txt'], b'', '300008 2 2 x y\n600012 4 2 w\n900020 6 2 x y\n1200024 8 2 w\n', 'C'),
    ('only the number of lines of each file', ['BEGINFILE { printf "%s:", FILENAME } ENDFILE { print FNR }', 'key1.txt', '-', 'none.txt', 'half.txt'], b'a\n' * 70000, 'key1.txt:2\n-:70000\nnone.txt:0\nhalf.txt:2\n', 'C'),
    ('getline after a pipe that print writes to', ['{ print "x" | getline " 2> /dev/null; cat"; close("1 2> /dev/null; cat"); print }'], b'a\nb\n', 'x\nb\n', 'C'),
]

# What only GNU awk has. Where fawk does as that, it stops with status 2 and names it, for otherwise a program would do
# something else without a word. To the awk of the BSDs these are variables like any other: (name, arguments, standard
# input, output there). Those without a name are fine everywhere, and with the name '' there.
ONLY_GNU = [
    ('FIELDWIDTHS', ['{ print $1 }', 'FIELDWIDTHS=1 2', '-'], b'1ab\n', b'1ab\n'),
    ('FPAT', ['-v', 'FPAT=[a-z]+', '{ print $1 }'], b'1ab\n', b'1ab\n'),
    ('FPAT', ['function f(x) { FPAT = x } { f("b"); print $1 }'], b'1ab\n', b'1ab\n'),
    ('FIELDWIDTHS', ['BEGIN { FIELDWIDTHS = "1 2" } { print $1 }'], b'1ab\n', b'1ab\n'),
    ('PROCINFO', ['BEGIN { PROCINFO["sorted_in"] = "@ind_num_desc"; print length(PROCINFO) }'], b'', b'1\n'),
    ('PROCINFO', ['BEGIN { if ("version" in PROCINFO) print "gawk"; else print "awk" }'], b'', b'awk\n'),
    ('', ['BEGINFILE { print "begin" } { print }'], b'a\n', b'a\n'),
    ('', ['{ print } ENDFILE { print "end" }'], b'a\n', b'a\n'),
    ('', ['BEGINFILE\n{ print; BEGINFILE = ENDFILE = 2 } BEGINFILE > 1 { print BEGINFILE ENDFILE }'], b'a\nb\n', b'a\n22\nb\nb\n22\n'),
    ('', ['BEGIN { if ((getline x < "no_such_file") < 0) print "[" ERRNO "]"; print close("no_such_file"), "[" ERRNO "]" }'], b'', b'[]\n-1 []\n'),
    ('', ['{ print ARGIND + 0 }'], b'a\n', b'0\n'),
    ('', ['BEGIN { RS = "b" } { print $1 RT }'], b'abcb', b'a\nc\n'),
    ('', ['{ getline RT; print RT }'], b'a\nb\n', b'b\n'),
    ('', ['function f(RT, ERRNO) { ERRNO = RT "!"; return ERRNO } function RT(x) { return x "?" } { ARGIND = f($1); print ARGIND, RT($1) }'], b'a\n', b'a! a?\n'),
    ('SYMTAB', ['{ print SYMTAB["no"] $1 }'], b'a\n', b'a\n'),
    ('FUNCTAB', ['BEGIN { print length(FUNCTAB) }'], b'', b'0\n'),
    (None, ['function f(RTT, ERRN) { ERRN = RTT "!"; return ERRN } { RTS = f($1); IGNORECASES = 2; PROCINF[1] = 3; print RTS, IGNORECASES, PROCINF[1] }'], b'a\n', b'a! 2 3\n'),
    (None, ['function BEGINFILES(x) { return x "?" } { ENDFILES = BEGINFILES($1); systimes = 1; print ENDFILES systimes }'], b'a\n', b'a?1\n'),
    (None, ['-v', 'RTS=2', '{ print RTS, IGNORE }', 'IGNORE=3'], b'a\n', b'2 3\n'),
]


def bsd_side():
    """Path of a fawk for this system that does as the awk of the BSDs, or None. It is built again if anything of it changed."""
    root = Path(__file__).resolve().parents[2]
    compiler, cc = root / '.fire-build/firec', shutil.which('cc')
    target = {('Linux', 'x86_64'): '--linux-x64', ('Linux', 'aarch64'): '--linux-arm64'}.get((os.uname().sysname, os.uname().machine))
    if not compiler.exists() or not cc or not target:
        return None
    source, line = (root / 'examples/tools/pure/fawk.fire').read_text(), 'def isBsd() : bool := Io.target = 0 || Io.target = 3\n'
    if source.count(line) != 1:
        raise SystemExit('test_fawk: fawk.fire does not define isBsd() as this suite knows it')
    source = source.replace(line, 'def isBsd() : bool := true\n').encode()
    shims = [root / 'runtime' / name for name in ('os.c', 'heap.c', 'float.c')]
    parts = [source, compiler.read_bytes(), *(path.read_bytes() for path in shims)]
    program = root / '.fire-build/tests' / ('fawk-bsd-' + hashlib.sha256(b''.join(hashlib.sha256(x).digest() for x in parts)).hexdigest()[:16])
    if not program.exists():
        print('test_fawk: building fawk as for macOS, which takes a minute', flush=True)
        program.parent.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=program.parent) as tmp:
            made = subprocess.run([str(compiler), target], input=source, capture_output=True, timeout=1800)
            (Path(tmp) / 'fawk.o').write_bytes(made.stdout)
            linked = subprocess.run([cc, '-O1', 'fawk.o', *map(str, shims), '-lm', '-lpthread', '-o', 'fawk'], cwd=tmp, capture_output=True, timeout=600)
            if made.returncode or linked.returncode:
                raise SystemExit(f'test_fawk: fawk as for macOS cannot be built: {made.stderr!r:.500} {linked.stderr!r:.500}')
            for old in program.parent.glob('fawk-bsd-*'):
                if old != program:  # which another run may just have made
                    old.unlink(missing_ok=True)
            (Path(tmp) / 'fawk').rename(program)
    return program


def sides(candidate, as_bsd, ref_awk, gnu, work, env):
    """SIDES: (label, passed) for each check. Whether there is a /proc must not matter, as it is missing in some containers."""
    hidden = ['unshare', '-rm', 'sh', '-c', 'mount -t tmpfs none /proc && exec "$@"', 'sh']
    ways = [([], as_bsd, [candidate] + [ref_awk] * (gnu != as_bsd))]
    if Path('/proc/self/stat').exists():
        if shutil.which('unshare') and subprocess.run([*hidden, 'test', '!', '-e', '/proc/self'], capture_output=True).returncode == 0:
            ways.append((hidden, as_bsd, [candidate]))
        else:
            print('test_fawk: what fawk does without /proc is NOT checked, which needs unshare -rm')
    if not as_bsd:
        other = bsd_side()
        if other:  # What Debian calls original-awk is the awk of the BSDs.
            ways.append(([], True, [other] + [awk for awk in [shutil.which('original-awk')] if awk]))
        else:
            print('test_fawk: what fawk does on macOS is NOT checked, which needs .fire-build/firec and cc on Linux')
    for start, bsd, awks in ways:
        where = ('as the awk of the BSDs' if bsd else 'as gawk') + (', without /proc' if start else '')
        for awk in awks:
            for label, args, stdin, code, *outputs in SIDES:
                (work / 'o6.txt').unlink(missing_ok=True)
                want = outputs[0 if bsd else 1]
                r = subprocess.run([*start, str(awk), *args], cwd=work, env=env, input=stdin, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=LIMIT)
                yield (f'{label}, {where}: {args!r}\n  expected {code}, {want!r}\n  {awk} gives {r.returncode}, {r.stdout!r:.300}', (r.returncode, r.stdout) == (code, want))
            for name, args, stdin, out in ONLY_GNU if bsd else [x for x in ONLY_GNU if x[0] != ''] if awk == candidate else []:
                r = subprocess.run([*start, str(awk), *args], cwd=work, env=env, input=stdin, capture_output=True, timeout=LIMIT)
                refused = name and not bsd
                yield (f'{name}, {where}: {args!r}\n  {awk} gives {r!r:.300}', (r.returncode, r.stdout, (name or '?').encode() + b' of GNU awk is not supported\n' in r.stderr) == (2, b'', True) if refused
                       else (r.returncode, r.stdout, r.stderr) == (0, out, b''))
            for label, args, stdin, out, locale, *code in [] if bsd else HAS_GNU:
                if awk == candidate or locale == 'C' or sys.platform == 'linux':
                    r = subprocess.run([*start, str(awk), *args], cwd=work, env={**env, 'LC_ALL': locale}, input=stdin, capture_output=True, timeout=LIMIT)
                    yield f'{label}, {where}: {args!r}\n  expected {out!r}\n  {awk} gives {r!r:.900}', (r.returncode, r.stdout, bool(r.stderr)) == (sum(code), out.encode(), code != [] and code[0] < 3)
            if not bsd and not start and sys.platform == 'linux':
                # Files that are there and cannot be opened. Root could open two of them and becomes nobody, who needs a copy of the awk.
                other = {'user': 65534} if os.geteuid() == 0 else {}
                shutil.copy(shutil.which(awk), work / 'an-awk')
                work.chmod(0o755)
                (work / 'shut.txt').unlink(missing_ok=True)
                (work / 'shut.txt').write_text('a\n')
                (work / 'shut.txt').chmod(0)
                (work / 'shut').mkdir(exist_ok=True)
                (work / 'shut').chmod(0)
                if not (work / 'socket').exists():
                    os.mknod(work / 'socket', stat.S_IFSOCK | 0o644)
                r = subprocess.run(['./an-awk', 'BEGINFILE { if (ERRNO) { print FILENAME ": " ERRNO; x = getline < FILENAME; print x, ERRNO; nextfile } } { print }', 'shut.txt', 'socket', 'shut/x', 'key1.txt'],
                                   cwd=work, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=LIMIT, **other)
                (work / 'shut').chmod(0o755)
                want = b'shut.txt: Permission denied\n-1 Permission denied\nsocket: No such device or address\n-1 No such device or address\nshut/x: Permission denied\n-1 Permission denied\nk1 11\nx y\n'
                yield f'ERRNO and files that cannot be opened, {where}: {awk} gives {r!r:.700}', (r.returncode, r.stdout, r.stderr) == (0, want, b'')
            if bsd and awk == awks[0]:  # Older awks of the BSDs do not wait for a command that has a place after the first 16.
                r = subprocess.run([str(awk), 'BEGIN { for (n = 0; n < 2; n++) for (i = 0; i < 70; i++) print i > ("many" i); print 1 | "sort"; close("many0"); close("many66"); print 2 | "sort -n"; print 3 | "sort -r"; print 4 | "sort -k1" }'],
                                   cwd=work, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=LIMIT, preexec_fn=few_files)
                yield f'the places of commands after many files: {r!r:.500}', r.stdout == b'2\n3\n1\n4\n'
                with subprocess.Popen([str(awk), 'BEGIN { printf "name? "; getline x < "-"; print x }'], cwd=work, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as p:
                    asked = os.read(p.stdout.fileno(), 6) if select.select([p.stdout], [], [], LIMIT)[0] else b''
                    said, _ = p.communicate(b'me\n')
                yield f'a question before getline waits for the answer: {asked!r}, {said!r}', (asked, said) == (b'name? ', b'me\n')
            if Path('/dev/full').exists():
                r = subprocess.run([*start, 'sh', '-c', '"$0" "$@" > /dev/full', str(awk), 'BEGIN { print "x" }'], cwd=work, env=env, input=b'', capture_output=True, timeout=LIMIT)
                yield f'no space for the output, {where}: {awk} gives {r.returncode}, {r.stderr!r:.300}', r.returncode == (2 if bsd else 1) and r.stderr


# The parts of Fire Code around kitRun: the fields of a request come from the environment instead of JSON, and a tool is
# not started but its arguments are printed, one per line.
FIRE_CODE = r"""
partial def field(o: u64, name: u64) : u64 := name
partial def textOf(o: u64, name: u64) : u64 := env(name)
partial def workspaceFile(path: u64, before: u64, after: u64) : u64 := cat("data", "")
partial def showWords(argv: u64, i: u64) : u64 :=
  if ptr(argv, i) = 0 then 0 else
  let word := writeBytes(1, ptr(argv, i), len(ptr(argv, i)));
  let end := newline(1);
  showWords(argv, i + 1)
partial def capture(argv: u64, body: u64, limit: u64) : u64 :=
  let shown := showWords(argv, 0);
  let run := buf(24);
  let text := store(run, 1, "");
  run
"""
FIRE_CODE_MAIN = """
partial def main(argc: u64, argv: u64) : u64 :=
  let root := rtSetRoot(sys_calloc(1, 512));
  sys_exit(ptr(kitRun(env("name"), 0), 0))
"""


def fire_code(candidate, work, env):
    """What Fire Code starts for a field expression that a model wrote can only read: the functions of
    harness/toolbox.fire make the arguments, and the candidate runs with them."""
    root = Path(__file__).resolve().parents[2]
    compiler, cc = root / '.fire-build/firec', shutil.which('cc')
    if not compiler.exists() or not cc:
        print('test_fawk: how Fire Code runs fawk is NOT checked, which needs .fire-build/firec and cc', flush=True)
        return
    base = (root / 'harness/base.fire').read_text().split('-- Use cJSON')[0]
    box = (root / 'harness/toolbox.fire').read_text()
    visible = 'partial def visibleCommand(' + (root / 'harness/tool.fire').read_text().split('partial def visibleCommand(')[1].split('\n\n')[0] + '\n'
    names = 'partial def kitName(' + box.split('partial def kitName(')[1].split('\n\n')[0] + '\n'
    tools = 'partial def kitError(' + box.split('partial def kitError(')[1].split('partial def kitDispatch(')[0]
    built = subprocess.run([str(compiler), '--system'], input=(base + visible + FIRE_CODE + names + tools + FIRE_CODE_MAIN).encode(), capture_output=True, timeout=LIMIT)
    (work / 'kit.o').write_bytes(built.stdout)
    (work / 'kit.c').write_text('int cJSON_IsString(const void *item) { return item != 0; }\n')
    linked = subprocess.run([cc, 'kit.o', 'kit.c', '-o', 'kit'], cwd=work, capture_output=True, timeout=LIMIT)
    yield f'the toolbox of Fire Code compiles: {built.stderr!r:.300} {linked.stderr!r:.300}', built.returncode == 0 and linked.returncode == 0

    def words(expression, separator=','):
        request = {'name': 'fawk', 'path': 'key1.txt', 'separator': separator, 'expression': expression, 'FIRE_CODE_TOOLS': '/tools', 'FIRE_CODE_DEADLINE': '/deadline'}
        r = subprocess.run([str(work / 'kit')], env=request, capture_output=True, timeout=LIMIT)
        return r.returncode, r.stdout.decode().splitlines()

    rows = b'a,b\nc,d\n'
    for expression, code, out in [
        ('{ print $2 }', 0, b'b\nd\n'), ('{ print > "o1.txt" }', 2, b''), ('{ print >> "o1.txt" }', 2, b''), ('{ print | "cat > o1.txt" }', 2, b''),
        ('BEGIN { "echo x > o1.txt; echo y" | getline; print }', 2, b''), ('BEGIN { system("echo x > o1.txt") }', 2, b''), ('BEGIN { getline < "key1.txt"; print }', 2, b''),
        ('BEGIN { ARGV[ARGC++] = "key1.txt" } { print }', 2, b''),
    ]:
        (work / 'o1.txt').unlink(missing_ok=True)
        code_kit, argv = words(expression)
        yield f'Fire Code starts {argv} ({code_kit}) for {expression}', code_kit == 0 and argv[:4] == ['/deadline', '--tool', '10', '/tools/fawk'] and argv[4:5] == ['-S'] and argv[-1] == expression
        r = subprocess.run([str(candidate), *argv[4:]], cwd=work, env=env, input=rows, capture_output=True, timeout=LIMIT)
        yield f'as Fire Code runs it, {expression}: {r!r:.400}', (r.returncode, r.stdout, bool(r.stderr)) == (code, out, code != 0) and not (work / 'o1.txt').exists()
    # Nothing that fawk could take for an option gets that far.
    for expression in ('-f', '-fkey1.txt', '-e', '--file=key1.txt', '-', ''):
        yield f'Fire Code refuses the expression {expression!r}: {words(expression)}', words(expression) == (2, [])
    for separator in ('', ',,', '\t'):
        yield f'Fire Code refuses the separator {separator!r}: {words("1", separator)}', words('1', separator) == (2, [])


# What other awks do differently or not at all: (label, arguments, standard input, exit status, standard output), all of
# which GNU awk has to do too. A status that is not 0 needs a message on standard error. Where GNU awk does not do the
# same on all processors, the output that it may have in place of that follows.
AS_GNU = [
    ('joined records: the start of a word, which the awk of the BSDs does not know', ['{ gsub(/\\<t/, "T"); print }', '-'],
     b'the tt xt\n\nat t\nthe\n' * 40, 0, 'The Tt xt\n\nat T\nThe\n' * 40),
    ('next in BEGIN', ['BEGIN { next }'], None, 1, ''),
    ('next in END', ['END { if (NR) while (1) next }'], b'a\n', 1, ''),
    ('nextfile in BEGIN', ['BEGIN { nextfile } { print }'], b'a\n', 1, ''),
    ('next in a function called from BEGIN', ['function f() { next } BEGIN { print "a"; f(); print "b" } { print }'], b'a\n', 2, 'a\n'),
    ('next in a function called from END', ['function f() { next } { if (NR == 1) f(); print } END { print "e"; f() }'], b'a\nb\n', 2, 'b\ne\n'),
    ('nextfile in a function', ['function f() { nextfile } BEGIN { print "b" } FNR == 2 { f() } { print FILENAME, $1 } END { print NR; f() }', 'file1.txt', 'file2.txt'], None, 2,
     'b\nfile1.txt alpha\nfile2.txt epsilon\n4\n'),
    ('exit in BEGIN, and next afterwards', ['function f() { next } BEGIN { exit 3 } { f() } END { print "e" }'], b'a\n', 3, 'e\n'),
    ('letters for the size', ['BEGIN { printf "%hd|%ld|%Ld|%lhd|%hld|%zd|%jd|%td|%5ld|%lld|%hhd|%lf\\n", 1, 2, 3, 4, 5, 6, 7, 8, 9, 10 }'], None, 0, '1|2|3|4|5|6|7|8|    9|%lld|%hhd|10.000000\n'),
    ('a negative precision', ['BEGIN { printf "%.-1d|%.-12f|%5.-s|%.*d\\n", 65, 2.5, "abc", -3, 7 }'], None, 0, '65|2.500000|  abc|7\n'),
    ('a parenthesis that closes nothing', ['{ print match($0, /b)/), match($0, ")|x"), sub(/(a)b)+/, "[&]"), $0 }', '-'], b'ab))c\nab\n', 0, '2 3 1 [ab))]c\n0 0 0 ab\n'),
    ('a range that runs backwards', ['/[z-a]/'], b'a\n', 1, ''),
    ('a range that runs backwards, made while running', ['{ print 1; print $0 ~ "[b-a]" }'], b'a\n', 2, '1\n'),
    ('delete(a)', ['BEGIN { split("a b c", a); delete(a); print length(a); a[1]; delete (a); print length(a) }'], None, 0, '0\n0\n'),
    ('-v with a line that goes on', ['-v', 'x=a\\\nb\\\\\\n', 'BEGIN { print x "." }'], None, 0, 'ab\\\n.\n'),
    ('-v with a word of the language', ['-v', 'if=1', 'BEGIN { print 1 }'], None, 2, ''),
    ('-v with a function of awk', ['-v', 'length=1', 'BEGIN { print 1 }'], None, 2, ''),
    ('-v with an array', ['-v', 'a=1', 'BEGIN { a[1] = 1; print 1 }'], None, 2, ''),
    ('an operand that assigns to a word of the language', ['{ print }', 'file1.txt', 'while=1'], None, 2, 'alpha 10 2.5\nbeta -3.5 4\ngamma nonnum -1.25\ndelta 0 100\n'),
    ('an operand that assigns to a function', ['function f() { } { print }', 'f=1'], b'a\n', 2, ''),
    ('an operand that assigns to an array', ['{ a[NR] = $1 } END { print a[1] }', 'a=1'], b'a\n', 2, ''),
    ('OFMT and CONVFMT with other text', ['BEGIN { OFMT = "<%.2f%%>"; CONVFMT = "%%%d%%"; x = 3.14159; print x, x "", 7, 7 "" }'], None, 0, '<3.14%> %3% 7 7\n'),
    ('OFMT and CONVFMT with flags, width and precision', ['BEGIN { OFMT = "%05.1f"; print 3.7, -3.7; OFMT = "%.3d"; print 3.7, -3.7; OFMT = "%-8d|"; print 3.7; OFMT = "%+.2i"; print 3.7; OFMT = "%08.3e"; print 3.7; CONVFMT = "%#x"; print 300.5 "", -1.5 ""; CONVFMT = "%.4o"; print 8.5 ""; CONVFMT = "%1$.2f"; print .125 "" }'],
     None, 0, '003.7 -03.7\n003 -003\n3       |\n+03\n3.700e+00\n0x12c 0xffffffffffffffff\n0010\n0.12\n'),
    ('OFMT and CONVFMT with %5% and with letters that are no conversion', ['BEGIN { x = 3.7; OFMT = "%5%"; print x; CONVFMT = "a%%b%5%c%5z"; print x ""; OFMT = "%y%%%.1f%5%%%5%y"; print x; OFMT = "%5c|"; print 65.5; OFMT = "%-5c|"; print 65.5 }'],
     None, 0, '%\na%b%c%5z\n%y%3.7%%5%y\n    A|\nA    |\n'),
    # GNU awk makes an unsigned int of the number, which C does not define for one below 0: on x64 that leaves the low bits,
    # as in fawk everywhere, on ARM64 0.
    ('%c of numbers below 0', ['BEGIN { OFMT = "%-5c|"; print -191.5; printf "%c|%3c\\n", -191, -190.9 }'], None, 0, 'A    |\nA|  B\n', '\0    |\n\0|  \0\n'),
    ('NF that is no integer', ['{ x = NF /= 2; print x, NF, $0; for (i = 1; i <= NF; i++) print i, $i; print $3 "|" $(NF + .5); $3 = "q"; print NF; NF = 1.5; $1 = "z"; print NF; $0 = $0; print NF; NF -= .5; NF++; print NF, $0 }'],
     b'a b c\n', 0, '1.5 1.5 a\n1 a\n|\n3\n1.5\n1\n1.5 \n'),
    ('NF that is nearly below 0', ['{ NF = -.5; print NF, $0; $2 = "x"; print NF, $0 }'], b'a b\n', 0, '-0.5 \n2  x\n'),
    ('NR that is no integer', ['NR == 1 { NR = 2.7 } { print NR; NR += 1.5; print NR }'], b'a\nb\n', 0, '2\n3\n4\n5\n'),
    ('-v FS that is no regular expression', ['-v', 'FS=((', '{ print $1 }'], b'a b\n', 2, ''),
    ('-F that is no regular expression', ['-F', '((', '{ print $1 }'], b'a b\n', 2, ''),
    ('-v RS that is no regular expression', ['-v', 'RS=((', '{ print $1 }'], b'a b\n', 2, ''),
    ('-v NF below 0', ['-v', 'NF=-1', 'BEGIN { print NF }'], None, 2, ''),
    ('an operand that makes FS no regular expression', ['{ print $1 }', '-', 'FS=((', '-'], b'a b\n', 2, 'a\n'),
    ('an operand that makes NF negative', ['{ print NF }', '-', 'NF=-1'], b'a b\n', 2, '2\n'),
    ('-v CONVFMT with two conversions', ['-v', 'CONVFMT=%d %d', 'BEGIN { print 3.7 "" }'], None, 2, ''),
    ('powers', ['BEGIN { printf "%.17g %.17g %.17g %.17g %.17g\\n", 1.0001 ^ 5000, 1.00001 ^ 1025, 1.0000001 ^ -9999999, (-1.001) ^ 2049, 1.1 ^ 4000; print 2 ^ -1074, 10 ^ -310, 2 ^ 1e10, (-1.5) ^ 99999, (-1) ^ (2 ^ 53 - 1), 0 ^ -3, 2 ^ 0.5 }'], None, 0,
     '1.6486800559309125 1.0103026594150577 0.36787949615909848 -7.7521961893188118 3.7216937480613199e+165\n0 0 +inf -inf -1 +inf 1.41421\n'),
    ('CONVFMT with two conversions', ['BEGIN { CONVFMT = "%d %d"; print 3.7 "" }'], None, 2, ''),
    ('OFMT with a * for the width', ['BEGIN { OFMT = "%*d"; print 3.7 }'], None, 2, ''),
    ('OFMT without a number', ['BEGIN { x = 2.5; OFMT = "%s"; print x; OFMT = "[%6s]"; print x; OFMT = "[%.2s]"; print x; OFMT = "%c"; print x + 63; OFMT = "no"; print x; OFMT = "100%"; print x; OFMT = "%z"; print x; OFMT = ""; print x; OFMT = "%d"; print x }'],
     None, 0, '2.5\n[   2.5]\n[2.]\nA\nno\n100%\n%z\n\n2\n'),
    ('NF below 0', ['{ print; NF = -1; print "no" }'], b'a b\n', 2, 'a b\n'),
    ('RLENGTH before a match', ['BEGIN { print RSTART, RLENGTH; match("abc", /x/); print RSTART, RLENGTH }'], None, 0, '0 0\n0 -1\n'),
    ('a parameter with the name of the function', ['function f(f) { return f } BEGIN { print f(1) }'], None, 1, ''),
    ('a parameter with the name of a special variable', ['function f(NR) { return NR } BEGIN { print f(1) }'], None, 1, ''),
    ('index with a regular expression', ['BEGIN { print index("foo", /o/) }'], None, 2, ''),
    *((f'an assignment inside {what}', [f'BEGIN {{ x = 3; print ({text}) }}'], None, 1, '') for what, text in [
        ('a concatenation', '1 x = 5'), ('a concatenation with a field', '1 $1 = 5'), ('a sum', '1 + x = 5'), ('a sum, with an operator', '2 * x += 5'),
        ('a sign', '-x = 5'), ('a negation', '!x = 5'), ('a power', '2 ^ x = 5')]),
    ('assignments to the right of what binds less', ['BEGIN { print (1 && x = 5), x; print (0 || x = 0), x; print ("a" ~ x = "a"), x; print (4 < x = 5), x; print (1 ? x = 6 : y = 7), x; print -(x = 2), 1 (x = 3), !(x = 0) }'], None, 0,
     '1 5\n0 0\n1 a\n1 5\n6 6\n-2 13 1\n'),
    ('an array used as a scalar', ['BEGIN { x["a"] = 1; x = 2 }'], None, 2, ''),
    ('a scalar used as an array', ['BEGIN { f = 1; f[1] = 2 }'], None, 2, ''),
    ('long options', ['--field-separator=:', '--assign', 'x=1', '--assign=y=2', '--source', '{ print $2, x, y }', '--re-interval', '--', 'colon.txt'], None, 0, 'b 1 2\ne 1 2\n'),
    ('long options, shortened', ['--fie', ':', '--as=x=1', '--fil=second.awk', '--sou={ print x }', 'colon.txt'], None, 0, 'c\n1\nf\n1\n'),
    ('a long option that could be two', ['--no', '{ print }'], b'a\n', 1, ''),
    ('a long option without its operand', ['--file'], None, 1, ''),
    ('options without an operand in one word', ['-bOrSF:', '{ print $2 }', 'colon.txt'], None, 0, 'b\ne\n'),
    ('-e and -f together', ['-e', 'BEGIN { x = 7 }', '-f', 'second.awk', '-e', '{ print x }', '-F:', 'colon.txt'], None, 0, 'c\n7\nf\n7\n'),
]


# Characters of more than a byte: (label, arguments, standard input, output in a UTF-8 locale, output in the locale C or
# None for the same), as GNU awk 5.2.1 does it.
CHARACTERS = [
    ('records that need one of several texts', ['/x[^a]y|z[^a]w/ { print NR ":" $0 } /q.j|v[^b]j/ { print "+" $0 }'], 'xéy\nzéw\nqéj\nvaj\nxay\nxbyé\n' * 3,
     ''.join(f'{i + 1}:xéy\n{i + 2}:zéw\n+qéj\n+vaj\n{i + 6}:xbyé\n' for i in (0, 6, 12)), ''.join(f'+vaj\n{i + 6}:xbyé\n' for i in (0, 6, 12))),
    ('records that need one of several texts, and no number', ['/x[^a]y|z[^a]w/ { print } /q.j|v[^b]j/ { print "+" $0 }'], 'xéy\nzéw\nqéj\nvaj\nxay\nxbyé\n' * 3,
     'xéy\nzéw\n+qéj\n+vaj\nxbyé\n' * 3, '+vaj\nxbyé\n' * 3),
    ('length', ['{ print length, length($1), length($0 "é") }'], 'é日𝄞 Éa\nnaïve Straße\n',
     '6 3 7\n12 5 13\n', '13 9 15\n14 6 16\n'),
    ('length of bytes that are no character', ['BEGIN { print length("\\303"), length("\\351a"), length("\\342\\202x"), length("\\355\\240\\200"), length("\\300\\200"), length("\\364\\220\\200\\200"), length("\\370\\210\\200\\200\\200"), length("\\376\\377") }'], None,
     '1 2 3 3 2 1 1 2\n', '1 2 3 3 2 4 5 2\n'),
    ('substr', ['{ print substr($0, 2, 2), substr($0, 3), substr($0, 0, 2) "|" substr($0, 1.5, 1), substr($0, 99) "." substr($1, length($1)) }'], 'é日𝄞 Éa\nnaïve Straße\n',
     '日𝄞 𝄞 Éa é日|é .𝄞\naï ïve Straße na|n .e\n', b'\xa9\xe6 \xe6\x97\xa5\xf0\x9d\x84\x9e \xc3\x89a \xc3\xa9|\xc3 .\x9e\na\xc3 \xc3\xafve Stra\xc3\x9fe na|n .e\n'),
    ('substr of a number and a constant', ['BEGIN { x = "é1é"; print substr(x, 2) + 1, substr(1234, 2, 2), substr("日本語", 2, 1), substr("日本語", -1, 3) }'], None,
     '2 23 本 日本語\n', b'1 23 \x97 \xe6\x97\xa5\n'),
    ('substr with bytes that are no character', ['{ printf "%s|%s|%s\\n", substr($0, 2), substr($0, 2, 1), substr($0, 1) }'], b'a\xe9b\xe9c\n\xc3\xa9\xe9x\n',
     b'\xe9b\xe9c|\xe9|a\xe9b\xe9c\n\xef\xbf\xbdx|\xef\xbf\xbd|\xc3\xa9\xef\xbf\xbdx\n', b'\xe9b\xe9c|\xe9|a\xe9b\xe9c\n\xa9\xe9x|\xa9|\xc3\xa9\xe9x\n'),
    ('index', ['{ print index($0, "日"), index($0, "𝄞"), index($0, "a"), index($0, "é"), index($0, "") }'], 'é日𝄞 Éa\nnaïve Straße\n',
     '2 3 6 1 1\n0 0 2 0 1\n', '3 6 13 1 1\n0 0 2 0 1\n'),
    ('index of a part of a character', ['BEGIN { print index("é", "\\251"), index("éx\\251", "\\251"), index("a日", "\\227"), index("é\\303", "\\303") }'], None,
     '0 3 0 1\n', '2 2 3 1\n'),
    ('toupper and tolower', ['{ print toupper($0), tolower($0) }'], 'é日𝄞 Éa\nnaïve Straße\n',
     'É日𝄞 ÉA é日𝄞 éa\nNAÏVE STRAßE naïve straße\n', 'é日𝄞 ÉA é日𝄞 Éa\nNAïVE STRAßE naïve straße\n'),
    ('toupper of characters without equal parts', ['BEGIN { print toupper("ß ſ ı ǆ ǅ ⱥ ς ÿ µ ꭰ 𐐷 ᾳ ŉ ⅷ ⓐ"); print tolower("İ K Å ǅ Ⱥ Σ ẞ Ω Ꭰ 𐐏 ᾼ Ⅷ Ⓐ") }'], None,
     'ß S I Ǆ Ǆ Ⱥ Σ Ÿ Μ Ꭰ 𐐏 ᾼ ŉ Ⅷ Ⓐ\ni k å ǆ ⱥ σ ß ω ꭰ 𐐷 ᾳ ⅷ ⓐ\n', 'ß ſ ı ǆ ǅ ⱥ ς ÿ µ ꭰ 𐐷 ᾳ ŉ ⅷ ⓐ\nİ k Å ǅ Ⱥ Σ ẞ Ω Ꭰ 𐐏 ᾼ Ⅷ Ⓐ\n'),
    ('toupper that grows and shrinks', ['BEGIN { x = "ⱥⱥⱥⱥⱥⱥⱥⱥ"; y = toupper(x); print y, length(y); s = "ⱥ"; for (i = 0; i < 12; i++) s = s s; print length(toupper(s)), length(tolower(toupper(s) s)), index(tolower(toupper(s) "x"), "x") }'], None,
     'ȺȺȺȺȺȺȺȺ 8\n4096 8192 4097\n', 'ⱥⱥⱥⱥⱥⱥⱥⱥ 24\n12288 24576 12289\n'),
    ('toupper with bytes that are no character', ['{ print toupper($0) tolower($0) }'], b'a\xe9b\xe9c\n\xc3\xa9\xe9x\n',
     'A�B�Ca�b�c\nÉ�Xé�x\n', b'A\xe9B\xe9Ca\xe9b\xe9c\n\xc3\xa9\xe9X\xc3\xa9\xe9x\n'),
    ('match', ['{ print match($0, /𝄞|ß/), RSTART, RLENGTH, match($0, /[é日]+/), RSTART, RLENGTH, match($0, / .*$/), RSTART, RLENGTH }'], 'é日𝄞 Éa\nnaïve Straße\n',
     '3 3 1 1 1 2 4 4 3\n11 11 1 0 0 -1 6 6 7\n', '6 6 4 1 1 5 10 10 4\n12 12 2 3 3 1 7 7 8\n'),
    ('match and substr', ['match($0, /[[:upper:]][[:alpha:]]*/) { print substr($0, RSTART, RLENGTH) }'], 'é日𝄞 Éa\nnaïve Straße\n',
     'Éa\nStraße\n', 'Stra\n'),
    ('any character', ['{ n = gsub(/./, "<&>"); print n, $0 }'], 'é日𝄞 Éa\nnaïve Straße\n',
     '6 <é><日><𝄞>< ><É><a>\n12 <n><a><ï><v><e>< ><S><t><r><a><ß><e>\n', b'13 <\xc3><\xa9><\xe6><\x97><\xa5><\xf0><\x9d><\x84><\x9e>< ><\xc3><\x89><a>\n14 <n><a><\xc3><\xaf><v><e>< ><S><t><r><a><\xc3><\x9f><e>\n'),
    ('any character and broken bytes', ['{ n = gsub(/./, "<&>"); print n, $0 }'], b'a\xe9b\xe9c\n\xc3\xa9\xe9x\n',
     b'3 <a>\xe9<b>\xe9<c>\n2 <\xc3\xa9>\xe9<x>\n', b'5 <a><\xe9><b><\xe9><c>\n4 <\xc3><\xa9><\xe9><x>\n'),
    ('sets and broken bytes', ['{ x = $0; n = gsub(/[^a]/, "<&>", x); print n, x; n = gsub(/\\W/, "<&>"); print n, $0 }'], b'a\xe9b\xe9c\n\xc3\xa9\xe9x\n',
     b'2 a\xe9<b>\xe9<c>\n0 a\xe9b\xe9c\n2 <\xc3\xa9>\xe9<x>\n0 \xc3\xa9\xe9x\n', b'4 a<\xe9><b><\xe9><c>\n2 a<\xe9>b<\xe9>c\n4 <\xc3><\xa9><\xe9><x>\n3 <\xc3><\xa9><\xe9>x\n'),
    ('a broken byte as itself', ['{ x = $0; print gsub(/\\351/, "-", x), x; print gsub(/\\351|b/, "="), $0 }'], b'a\xe9b\xe9c\n\xc3\xa9\xe9x\n',
     '2 a-b-c\n3 a===c\n1 é-x\n1 é=x\n', None),
    ('a byte inside of a character', ['BEGIN { x = "é"; print ("é" ~ /\\303/), ("é" ~ /\\251/), ("é" ~ /^\\303\\251$/), gsub(/\\303\\251/, "e", x), x }'], None,
     '1 1 1 1 e\n', None),
    ('sets of characters', ['{ x = $0; gsub(/[àéîß日-本]/, "_", x); print x; x = $0; gsub(/[^é日a-z]/, "_", x); print x; print gsub(/[𝄞-𝄡]/, "&&"), $0 }'], 'é日𝄞 Éa\nnaïve Straße\n',
     '__𝄞 Éa\né日___a\n1 é日𝄞𝄞 Éa\nnaïve Stra_e\nna_ve__tra_e\n0 naïve Straße\n', b'_____\xf0\x9d\x84\x9e _\x89a\n\xc3\xa9\xe6\x97\xa5_____\xc3_a\n9 \xc3\xc3\xa9\xa9\xe6\xe6\x97\xa5\xa5\xf0\xf0\x9d\x9d\x84\x84\x9e\x9e \xc3\xc3\x89a\nna__ve Stra__e\nna\xc3_ve__tra\xc3_e\n4 na\xc3\xc3\xaf\xafve Stra\xc3\xc3\x9f\x9fe\n'),
    ('ranges from ASCII to others', ['{ print gsub(/[z-é]/, "."), $0; print gsub(/[ -~]/, "-"), $0 }'], 'xyz{éªÿ\n',
     '4 xy....ÿ\n6 ------ÿ\n', '8 xy........\n10 ----------\n'),
    ('classes', ['{ for (i = 1; i <= NF; i++) printf "%d%d%d%d%d%d%d%d%d%d%d%d ", $i ~ /[[:alpha:]]/, $i ~ /[[:upper:]]/, $i ~ /[[:lower:]]/, $i ~ /[[:digit:]]/, $i ~ /[[:alnum:]]/, $i ~ /[[:punct:]]/, $i ~ /[[:space:]]/, $i ~ /[[:blank:]]/, $i ~ /[[:cntrl:]]/, $i ~ /[[:graph:]]/, $i ~ /[[:print:]]/, $i ~ /[[:xdigit:]]/; print "" }'], 'é É ß ǅ ª ٣ ² — € \xa0 \u3000 \u2028 \x85 \xad \u0301 𝄞 😀 a 7 , \U000e0001 \ue000 \u0378\n',
     '101010000110 110010000110 101010000110 111010000110 101010000110 100010000110 000001000110 000001000110 000001000110 000001000110 000000110010 000000101000 000000001000 000001000110 000001000110 000001000110 000001000110 101010000111 000110000111 000001000110 000001000110 000001000110 000000000000 \n', '000000000000 000000000000 000000000000 000000000000 000000000000 000000000000 000000000000 000000000000 000000000000 000000000000 000000000000 000000000000 000000000000 000000000000 000000000000 000000000000 000000000000 101010000111 000110000111 000001000110 000000000000 000000000000 000000000000 \n'),
    ('words', ['{ x = $0; gsub(/\\w+/, "[&]", x); print x; x = $0; gsub(/\\W/, "-", x); print x; x = $0; gsub(/\\</, "<", x); print x; x = $0; gsub(/\\>/, ">", x); print x; x = $0; gsub(/\\B/, ".", x); print x; print gsub(/\\y/, "|"), $0 }'], 'l’été à_Paris, 日本 e\u0301t x—é\n',
     '[l]’[été] [à_Paris], [日本] [e]\u0301[t] [x]—[é]\nl-été-à_Paris--日本-e-t-x-é\n<l’<été <à_Paris, <日本 <e\u0301<t <x—<é\nl>’été> à_Paris>, 日本> e>\u0301t> x>—é>\nl’é.t.é à._.P.a.r.i.s,. 日.本 e\u0301t x—é\n16 |l|’|été| |à_Paris|, |日本| |e|\u0301|t| |x|—|é|\n', b'[l]\xe2\x80\x99\xc3\xa9[t]\xc3\xa9 \xc3\xa0[_Paris], \xe6\x97\xa5\xe6\x9c\xac [e]\xcc\x81[t] [x]\xe2\x80\x94\xc3\xa9\nl-----t-----_Paris---------e--t-x-----\n<l\xe2\x80\x99\xc3\xa9<t\xc3\xa9 \xc3\xa0<_Paris, \xe6\x97\xa5\xe6\x9c\xac <e\xcc\x81<t <x\xe2\x80\x94\xc3\xa9\nl>\xe2\x80\x99\xc3\xa9t>\xc3\xa9 \xc3\xa0_Paris>, \xe6\x97\xa5\xe6\x9c\xac e>\xcc\x81t> x>\xe2\x80\x94\xc3\xa9\nl\xe2.\x80.\x99.\xc3.\xa9t\xc3.\xa9. .\xc3.\xa0_.P.a.r.i.s,. .\xe6.\x97.\xa5.\xe6.\x9c.\xac. e\xcc.\x81t x\xe2.\x80.\x94.\xc3.\xa9.\n12 |l|\xe2\x80\x99\xc3\xa9|t|\xc3\xa9 \xc3\xa0|_Paris|, \xe6\x97\xa5\xe6\x9c\xac |e|\xcc\x81|t| |x|\xe2\x80\x94\xc3\xa9\n'),
    ('words and broken bytes', ['BEGIN { x = "a\\303b \\303\\251\\303 \\200c"; y = x; print gsub(/\\y/, "|", x), x; print gsub(/\\<./, "<", y), y }'], None,
     b'6 |a\xc3b| |\xc3\xa9\xc3| \x80|c|\n3 <\xc3b <\xc3 \x80<\n', b'6 |a|\xc3|b| \xc3\xa9\xc3 \x80|c|\n3 <\xc3< \xc3\xa9\xc3 \x80<\n'),
    ('blanks', ['{ x = $0; print gsub(/[[:space:]]+/, "_", x), x; print gsub(/\\s/, "."), $0; print gsub(/\\S/, "o"), $0 }'], 'a\u3000b\xa0c \u2003\td\u2028\n',
     '3 a_b\xa0c_d_\n5 a.b\xa0c...d.\n10 oooooooooo\n', '2 a\u3000b\xa0c_\u2003_d\u2028\n2 a\u3000b\xa0c.\u2003.d\u2028\n17 ooooooooooooooooo\n'),
    ('intervals', ['{ print match($0, /é{2,3}/), RLENGTH, match($0, /(日本){2}/), RLENGTH, match($0, /[é日]{4}/), RLENGTH }'], 'éxéééé日本日本\n',
     '3 3 7 4 3 4\n', '0 -1 12 12 4 4\n'),
    ('one text that ends in a part of another', ['{ print ($0 ~ /é$/), ($0 ~ /^日/), ($0 ~ /.本$/), ($0 ~ /^.é$/), ($0 ~ /^..$/), ($0 ~ /^[^a][^a]$/) }'], '日é\nééé\n日本\naé\n',
     '1 1 0 1 1 1\n1 0 0 0 0 0\n0 1 1 0 1 1\n1 0 0 1 1 0\n', '1 1 0 0 0 0\n1 0 0 0 0 0\n0 1 1 0 0 0\n1 0 0 1 0 0\n'),
    ('gsub with a parenthesis and &', ['{ print gsub(/(é|日)+/, "(&)"), $0; print sub(/[^(]$/, "\\\\&&"), $0 }'], 'aéé日x日é\n',
     '2 a(éé日)x(日é)\n1 a(éé日)x(日é&)\n', None),
    ('FS of one character', ['-Fé', '{ print NF, $2, $NF; $2 = "ö"; print }'], 'aébéc\nxéé\n',
     '3 b c\na ö c\n3  \nx ö \n', None),
    ('FS of characters in a set', ['-F[é日]+', '{ print NF, $2; NF = 2; print }'], 'aé日bé日c\n日x\n',
     '3 b\na b\n2 x\n x\n', None),
    ('FS of any character that is not', ['BEGIN { FS = "[^a-z]" } { print NF, $2, $3 }'], 'aébéc\nx日𝄞\n',
     '3 b c\n3  \n', '5  b\n8  \n'),
    ('fields of many records between characters that are not', ['-F[^a-z]', '{ n += NF; if (NR > 57) print $2, $3 } END { print n }'], 'aébb-日c\nx日yé\n' * 30,
     'y \nbb \ny \n210\n', ' \n bb\n \n390\n'),
    ('fields of many records between sets of characters', ['-F[é-]+', '{ n += NF; if (NR > 57) print $2, $3 } END { print n }'], 'aébb-é日c\nxé-yé\n' * 30,
     'y \nbb 日c\ny \n180\n', None),
    ('fields of many records with broken bytes', ['-F[^é]+', '{ n += NF; if (NR > 58) print $1, $2 } END { print n }'], b'\xc3\xa9b\xe9\xc3\xa9\xc3\xa9c\nab\xc3\xa9\xff\xc3\xa9\n' * 30,
     b'\xc3\xa9 \xe9\xc3\xa9\xc3\xa9\n \xc3\xa9\xff\xc3\xa9\n150\n', 'é éé\n é\n180\n'),
    ('every character a field', ['BEGIN { FS = "" } { print NF, $1, $2, $NF; $2 = "."; print }'], 'é日𝄞 Éa\nnaïve Straße\n',
     '6 é 日 a\né . 𝄞   É a\n12 n a e\nn . ï v e   S t r a ß e\n', b'13 \xc3 \xa9 a\n\xc3 . \xe6 \x97 \xa5 \xf0 \x9d \x84 \x9e   \xc3 \x89 a\n14 n a e\nn . \xc3 \xaf v e   S t r a \xc3 \x9f e\n'),
    ('split into characters', ['{ n = split($0, a, ""); for (i = n; i; i--) printf "%s", a[i]; print n; print split($0, b, /[ïß]/), b[2] }'], 'é日𝄞 Éa\nnaïve Straße\n',
     'aÉ 𝄞日é6\n1 \neßartS evïan12\n3 ve Stra\n', b'a\x89\xc3 \x9e\x84\x9d\xf0\xa5\x97\xe6\xa9\xc313\n3 \xa9\xe6\x97\xa5\xf0\x9d\x84\x9e \ne\x9f\xc3artS ev\xaf\xc3an14\n5 \n'),
    ('split of broken bytes', ['{ n = split($0, a, ""); print n, (a[2] == "\\351") }'], b'a\xe9b\xe9c\n\xc3\xa9\xe9x\n',
     '5 1\n3 1\n', '5 1\n4 0\n'),
    ('blanks between fields are of ASCII', ['{ print NF, $1 }'], 'a\xa0b\u3000c d\n',
     '2 a\xa0b\u3000c\n', None),
    ('RS of one character', ['BEGIN { RS = "日" } { print NR ": " $0 }'], 'aé日b日日c',
     '1: aé\n2: b\n3: \n4: c\n', None),
    ('RS of a set', ['BEGIN { RS = "[é日]" } { print NR ": " $0 }'], 'aéb日日c',
     '1: a\n2: b\n3: \n4: c\n', '1: a\n2: \n3: b\n4: \n5: \n6: \n7: \n8: \n9: c\n'),
    ('RS that needs characters', ['BEGIN { RS = "." } { n++ } END { print n }'], 'aéb日',
     '1\n', None),
    ('width and precision', ['{ printf "%5s|%-5s|%.2s|%4.1s|%-4.1s|%05s|\\n", $1, $1, $0, $0, $0, $2 }'], 'é日𝄞 Éa\nnaïve Straße\n',
     '  é日𝄞|é日𝄞  |é日|   é|é   |   Éa|\nnaïve|naïve|na|   n|n   |Straße|\n', b'\xc3\xa9\xe6\x97\xa5\xf0\x9d\x84\x9e|\xc3\xa9\xe6\x97\xa5\xf0\x9d\x84\x9e|\xc3\xa9|   \xc3|\xc3   |  \xc3\x89a|\nna\xc3\xafve|na\xc3\xafve|na|   n|n   |Stra\xc3\x9fe|\n'),
    ('%c', ['{ printf "%c|%3c|%-3c|", $0, $0, $1; printf "%c%c%c%c%c%c\\n", 233, 8364, 119070, 65, 57344, 1114111 }'], 'é日𝄞 Éa\nnaïve Straße\n',
     'é|  é|é  |é€𝄞A\ue000\U0010ffff\nn|  n|n  |é€𝄞A\ue000\U0010ffff\n', b'\xc3|  \xc3|\xc3  |\xe9\xac\x1eA\x00\xff\nn|  n|n  |\xe9\xac\x1eA\x00\xff\n'),
    ('%c of numbers at the edges', ['BEGIN { printf "%c%c%c%c%c", 128, 255, 256, 2047, 2048 }'], None,
     '\x80ÿĀ߿ࠀ', b'\x80\xff\x00\xff\x00'),
    ('%c makes the first character of a program', ['{ x = sprintf("%c", $1); print length(x), length(x x), x ~ /^.$/, toupper(x), index("a" x, x), substr(x "b", 2) }'], '233\n65\n8364\n119070\n',
     '1 2 1 É 2 b\n1 2 1 A 2 b\n1 2 1 € 2 b\n1 2 1 𝄞 2 b\n', b'1 2 1 \xe9 2 b\n1 2 1 A 2 b\n1 2 1 \xac 2 b\n1 2 1 \x1e 2 b\n'),
    ('formats that are characters', ['{ printf "é%s日\\n", $1; printf "%s é %d\\n", $1, 7 }'], 'é日𝄞 Éa\nnaïve Straße\n',
     'éé日𝄞日\né日𝄞 é 7\nénaïve日\nnaïve é 7\n', None),
    ('comparisons are of bytes', ['BEGIN { print ("é" < "z"), ("é" > "z"), ("日" < "é"), ("é" == "e\u0301"), ("𝄞" > "日") }'], None,
     '0 1 0 0 1\n', None),
    ('keys of arrays', ['{ for (i = 1; i <= NF; i++) c[$i]++; m[substr($1, 1, 1)] = NR } END { print c["é日𝄞"], c["Straße"], m["é"], m["n"], length(c), ("é" in m) }'], 'é日𝄞 Éa\nnaïve Straße\n',
     '1 1 1 2 4 1\n', '1 1  2 4 1\n'),
    ('a variable of the command line', ['-v', 'x=é日', '-v', 'y=\\303\\251', '{ print length(x), length(y), x ~ /^..$/, y == "é", z, length(z) }', 'z=ñé', '-'], 'a\n',
     '2 1 1 1 ñé 2\n', '5 2 0 1 ñé 4\n'),
    ('a regular expression from the input', ['{ print ("xéy" ~ $1), match("xéy", $1), RSTART, RLENGTH }'], 'é\n.y\n[é-ü]\n^.é.$\nx[^é]\n[[:alpha:]]+\nxy\n',
     '1 2 2 1\n1 2 2 2\n1 2 2 1\n1 1 1 3\n0 0 0 -1\n1 1 1 3\n0 0 0 -1\n', '1 2 2 2\n1 3 3 2\n1 2 2 1\n1 1 1 4\n0 0 0 -1\n1 1 1 1\n0 0 0 -1\n'),
    ('ASCII first, others later', ['{ n += gsub(/[^a-z ]/, "."); m += length; if (match($0, /[[:alpha:]]+$/)) s = s ";" RSTART "," RLENGTH; print toupper($0) } END { print n, m, s, "éé" ~ /^..$/ }'], 'plain text\nplain text\nplain text\nplain tëxt\n日 only\nplain\n',
     'PLAIN TEXT\nPLAIN TEXT\nPLAIN TEXT\nPLAIN T.XT\n. ONLY\nPLAIN\n2 51 ;7,4;7,4;7,4;9,2;3,4;1,5 1\n', 'PLAIN TEXT\nPLAIN TEXT\nPLAIN TEXT\nPLAIN T..XT\n... ONLY\nPLAIN\n5 54 ;7,4;7,4;7,4;10,2;5,4;1,5 0\n'),
    ('others only in END', ['{ n += length } END { x = "é"; print n, length(x), x ~ /^.$/, toupper(x) }'], 'ab\ncd\n',
     '4 1 1 É\n', '4 2 0 é\n'),
    ('others only from a command', ['BEGIN { while (("printf \\"a\\\\303\\\\251\\\\n\\"" | getline x) > 0) print length(x), x ~ /^a.$/, toupper(x) }'], None,
     '2 1 AÉ\n', '3 0 Aé\n'),
    ('others only from an escape', ['BEGIN { x = "\\303" "\\251"; print length(x), x ~ /^.$/, toupper(x), index(x "a", "a") }'], None,
     '1 1 É 2\n', '2 0 é 3\n'),
    ('getline into a field', ['{ getline $2; print length($2), length, $2 ~ /^.[é]$/ }'], 'a b c\ndé\n',
     '2 6 1\n', '3 7 0\n'),
    ('assignments to $0 and fields', ['{ $0 = "é ü"; $3 = "日"; print NF, length, toupper($0), substr($0, 3, 3) }'], 'a\n',
     '3 5 É Ü 日 ü 日\n', '3 9 é ü 日  ü\n'),
    ('one substitution for texts of both kinds', ['{ n += gsub(/.x/, "-"); print } END { print n }'], 'axbx\nab c\néxbx\naxéx\nxx\nбxá\naxbx dxe\nxé\nax\n',
     '--\nab c\n--\n--\n-\n-á\n-- -e\nxé\n-\n12\n', b'--\nab c\n\xc3--\n-\xc3-\n-\n\xd0-\xc3\xa1\n-- -e\nx\xc3\xa9\n-\n12\n'),
    ('substitutions of a variable and of a field', ['{ v = $0; n = gsub(/[^a-c]+/, "<&>", v); m = gsub(/.x/, "", $1); print n, v, m, $1, $0 }'], 'axbx\nab c\néxbx\naxéx\nxx\nбxá\naxbx dxe\nxé\nax\n',
     '2 a<x>b<x> 2  \n1 ab< >c 0 ab ab c\n2 <éx>b<x> 2  \n1 a<xéx> 2  \n1 <xx> 1  \n1 <бxá> 1 á á\n2 a<x>b<x dxe> 2   dxe\n1 <xé> 0 xé xé\n1 a<x> 1  \n', b'2 a<x>b<x> 2  \n1 ab< >c 0 ab ab c\n2 <\xc3\xa9x>b<x> 2 \xc3 \xc3\n1 a<x\xc3\xa9x> 2 \xc3 \xc3\n1 <xx> 1  \n1 <\xd0\xb1x\xc3\xa1> 1 \xd0\xc3\xa1 \xd0\xc3\xa1\n2 a<x>b<x dxe> 2   dxe\n1 <x\xc3\xa9> 0 x\xc3\xa9 x\xc3\xa9\n1 a<x> 1  \n'),
    ('substitutions with changing replacements', ['{ sub(/[a-zé]+/, NR % 3 ? "&&" : "-"); sub(/x.*/, NR % 2 ? "" : "+"); print; sub(/.$/, $1); print }'], 'axbx\nab c\néxbx\naxéx\nxx\nбxá\naxbx dxe\nxé\nax\n',
     'a\na\nabab c\nabab abab\n-\n-\na+\naa+\n\n\nб-á\nб-б-á\na\na\n+\n+\n-\n-\n', b'a\na\nabab c\nabab abab\n-\n-\na+\naa+\n\n\n\xd0\xb1-\xa1\n\xd0\xb1-\xd0\xb1-\xa1\na\na\n+\n+\n-\n-\n'),
    ('replacements that begin alike', ['BEGIN { r = "abcd" } { n = gsub(/[0-9x]./, substr(r, 1, NR > 1 ? 3 : 2)); print n, $0 }'], 'x1x2\né x1\nx1x2\nx1é\n',
     '2 abab\n1 é abc\n2 abcabc\n1 abcé\n', None),
    ('widths for texts of both kinds', ['{ printf "%-5s|%5s|%-3.2s|%.1s|%4c\\n", $1, $1, $1, $1, $1; printf "%-12s%s\\n", toupper($1), $1 }'], 'axbx\nab c\néxbx\naxéx\nxx\nбxá\naxbx dxe\nxé\nax\n',
     'axbx | axbx|ax |a|   a\nAXBX        axbx\nab   |   ab|ab |a|   a\nAB          ab\néxbx | éxbx|éx |é|   é\nÉXBX        éxbx\naxéx | axéx|ax |a|   a\nAXÉX        axéx\nxx   |   xx|xx |x|   x\nXX          xx\nбxá  |  бxá|бx |б|   б\nБXÁ         бxá\naxbx | axbx|ax |a|   a\nAXBX        axbx\nxé   |   xé|xé |x|   x\nXÉ          xé\nax   |   ax|ax |a|   a\nAX          ax\n', b'axbx | axbx|ax |a|   a\nAXBX        axbx\nab   |   ab|ab |a|   a\nAB          ab\n\xc3\xa9xbx|\xc3\xa9xbx|\xc3\xa9 |\xc3|   \xc3\n\xc3\xa9XBX       \xc3\xa9xbx\nax\xc3\xa9x|ax\xc3\xa9x|ax |a|   a\nAX\xc3\xa9X       ax\xc3\xa9x\nxx   |   xx|xx |x|   x\nXX          xx\n\xd0\xb1x\xc3\xa1|\xd0\xb1x\xc3\xa1|\xd0\xb1 |\xd0|   \xd0\n\xd0\xb1X\xc3\xa1       \xd0\xb1x\xc3\xa1\naxbx | axbx|ax |a|   a\nAXBX        axbx\nx\xc3\xa9  |  x\xc3\xa9|x\xc3 |x|   x\nX\xc3\xa9         x\xc3\xa9\nax   |   ax|ax |a|   a\nAX          ax\n'),
    ('split into characters', ['{ n = split($0, a, ""); for (i = 1; i <= n; i++) printf "%s,", a[i]; print n }'], 'axbx\nab c\néxbx\naxéx\nxx\nбxá\naxbx dxe\nxé\nax\n',
     'a,x,b,x,4\na,b, ,c,4\né,x,b,x,4\na,x,é,x,4\nx,x,2\nб,x,á,3\na,x,b,x, ,d,x,e,8\nx,é,2\na,x,2\n', b'a,x,b,x,4\na,b, ,c,4\n\xc3,\xa9,x,b,x,5\na,x,\xc3,\xa9,x,5\nx,x,2\n\xd0,\xb1,x,\xc3,\xa1,5\na,x,b,x, ,d,x,e,8\nx,\xc3,\xa9,3\na,x,2\n'),
    ('a pattern with a range', ['/é/, /[ß]/ { print NR, length }'], 'a\né\nb日\nß\nc\n',
     '2 1\n3 2\n4 1\n', '2 2\n'),
]

# Where GNU awk 5.2.1 counts bytes in a UTF-8 locale although its manual says characters, or cuts a text off at a byte that
# is no character, the BSD awk, the awk of Blood and fawk do as the manual says.
CHARACTERS_NOT_GNU = [
    ('gsub with nothing', ['{ x = $0; print gsub(//, "-", x), x; print gsub(/x*/, "."), $0 }'], 'é日x𝄞\n', '5 -é-日-x-𝄞-\n4 .é.日.𝄞.\n'),
    ('match of nothing', ['BEGIN { print match("éa", /$/), RSTART, RLENGTH }'], None, '3 3 0\n'),
    ('width of %c of a number', ['BEGIN { printf "%2c|%-3c|%4c|", 233, 8364, 119070 }'], None, ' é|€  |   𝄞|'),
    ('width and precision with broken bytes', ['{ printf "%7s|%-7.3s|%.9s|\\n", $0, $0, $0 }'], b'a\xe9b\xe9c\n', b'  a\xe9b\xe9c|a\xe9b    |a\xe9b\xe9c|\n'),
]

# SHA-256 of what a program that tests all classes and both cases prints for the characters from U+0080 on
# in the blocks with letters and for every 97th of the others. GNU awk 5.2.1
# prints the same with the GNU C library 2.39 (Unicode 15.1).
EVERY = 'e78d51b3cd319d83a8ea3d74ef9dcde169118937e9252c0b66885a11e999b22c'
EVERY_PROGRAM = '{ s = ""; s = s ($0 ~ /^[[:alpha:]]$/); s = s ($0 ~ /^[[:upper:]]$/); s = s ($0 ~ /^[[:lower:]]$/); s = s ($0 ~ /^[[:punct:]]$/); s = s ($0 ~ /^[[:space:]]$/); s = s ($0 ~ /^[[:blank:]]$/); s = s ($0 ~ /^[[:cntrl:]]$/); s = s ($0 ~ /^[[:print:]]$/); s = s ($0 ~ /^[^[:graph:]]$/); s = s ($0 ~ /^\\w$/); s = s ($0 ~ /^\\W$/); s = s ($0 ~ /^[[:digit:][:xdigit:]]$/); print s, length, toupper($0), tolower($0) }'


def characters(candidate, ref_awk, gnu, work, env):
    """Yields (label, ok) for texts that are not ASCII, in both kinds of locale."""
    utf8, c = {**env, 'LC_ALL': 'C.UTF-8'}, env
    code = lambda x: x if isinstance(x, bytes) else (x or '').encode()
    length = ['BEGIN { print length("é") }']
    # What is a letter, and which one is its capital, GNU awk asks the C library; that of GNU knows the same Unicode.
    judges = [ref_awk] if gnu and sys.platform == 'linux' and run_tool(ref_awk, length, work, utf8).stdout == b'1\n' else []
    warned = b'There may be a mismatch between your data and your locale\n'
    def ok(awk, args, data, home, want):
        r = run_tool(awk, args, work, home, data)
        return (r.returncode, r.stdout, b''.join(x for x in r.stderr.splitlines(True) if awk == candidate or not x.endswith(warned))) == (0, want, b'')
    for label, args, data, wide, narrow in CHARACTERS:
        for name, home, want in (('UTF-8', utf8, wide), ('C', c, wide if narrow is None else narrow)):
            for awk in judges + [candidate]:
                yield f'{label} in {name}: {awk} {args!r}', ok(awk, args, code(data), home, code(want))
    for label, args, data, want in CHARACTERS_NOT_GNU:
        yield f'{label}: {args!r}', ok(candidate, args, code(data), utf8, code(want))

    # The locale is the first of LC_ALL, LC_CTYPE and LANG that is set and not empty. GNU awk needs it installed.
    base = {k: v for k, v in env.items() if k not in ('LC_ALL', 'LC_CTYPE', 'LANG')}
    for names, wide, installed in [
        ({'LC_ALL': 'C.UTF-8', 'LANG': 'C'}, 1, 1), ({'LC_ALL': 'C.utf8'}, 1, 1), ({'LC_ALL': '', 'LC_CTYPE': 'C.UTF-8', 'LANG': 'C'}, 1, 1), ({'LC_ALL': 'C', 'LC_CTYPE': 'C.UTF-8', 'LANG': 'C.UTF-8'}, 0, 1),
        ({'LC_CTYPE': 'POSIX', 'LANG': 'C.UTF-8'}, 0, 1), ({'LANG': 'C.UTF-8'}, 1, 1), ({}, 0, 1), ({'LC_ALL': '', 'LC_CTYPE': '', 'LANG': 'C.UTF-8'}, 1, 1), ({'LC_CTYPE': 'C.UTF-8', 'LANG': 'C'}, 1, 1),
        ({'LANG': 'en_US.UTF-8'}, 1, 0), ({'LANG': 'de_DE.utf-8@euro'}, 1, 0), ({'LC_CTYPE': 'UTF-8'}, 1, 0), ({'LC_CTYPE': 'ja_JP.Utf8'}, 1, 0), ({'LANG': 'en_US.ISO-8859-1'}, 0, 0), ({'LANG': 'en_US'}, 0, 0),
        ({'LANG': 'C.UTF-88'}, 0, 0), ({'LANG': 'C.UTF'}, 0, 0), ({'LANG': 'C.'}, 0, 0), ({'LANG': 'ja_JP.eucJP'}, 0, 0), ({'XLC_ALL': 'C.UTF-8', 'LANGUAGE': 'C.UTF-8'}, 0, 1)]:
        for awk in judges * installed + [candidate]:
            yield f'{awk}: the locale of {names}', ok(awk, length, b'', {**base, **names}, b'%d\n' % (2 - wide))
    yield 'ENVIRON', ok(candidate, ['BEGIN { print length(ENVIRON["X"]), ENVIRON["X"] ~ /^.é$/ }'], b'', {**utf8, 'X': '日é'}, b'2 1\n')

    # Around the edges of the blocks of 64 bytes, with whole characters and with parts of them.
    data, want = [], []
    for n in [*range(54, 68), *range(118, 131), 0, 1, 7, 8, 9, 255, 256]:
        for x in (b'\xc3\xa9', b'\xe6\x97\xa5', b'\xf0\x9d\x84\x9e', b'\xc3', b'\xe6\x97', b'\xf0\x9d\x84', b'\xa9', b'\xc3\xa9\xe6\x97', b'e\xcc\x81', b'\xff\xc3\xa9'):
            line = b'x' * n + x + b'y' * 70
            t = line.decode('utf-8', 'surrogateescape')
            data.append(line)
            good = [i for i, ch in enumerate(t, 1) if ch != 'x' and not '\udc80' <= ch <= '\udcff']
            want.append('%d %d %d %d %d %s %s' % (len(t), t.index('y') + 1, good[0], sum('x' not in ch and ch.isascii() for ch in t), len(t), t[-3:], 'X' * n))
    program = '{ m = match($0, /[^x]/); y = $0; n = gsub(/[a-wy]/, "", y); u = toupper($0); print length, index($0, "y"), m, n, length(u), substr($0, length - 2), substr(u, 1, index(u, "Y") - 1 - (length($0) - 70 - gsub(/x/, "x"))) }'
    for awk in judges + [candidate]:
        yield f'{awk}: around the edges of blocks', ok(awk, [program], b'\n'.join(data), utf8, '\n'.join(want).encode() + b'\n')

    # Characters that lie across the edges of what is read at a time, and the first one after much ASCII.
    for lead in range(4):
        text = b'x' * lead + ('é日𝄞' * 200 + '\n').encode() * 1000
        yield f'a long input, {lead} bytes before it', ok(candidate, ['{ n += length; k += /^x*(é[日]𝄞)+$/; m += gsub(/[[:alpha:]]/, "") } END { print n, k, m, NR }'], text, utf8, b'%d 1000 %d 1000\n' % (600000 + lead, 400000 + lead))
    for size in (65535, 65536, 524287, 524288, 1048575, 1048576, 1048577):
        yield f'the first character after {size} bytes', ok(candidate, ['{ n += length; if (/^.日$/) k = NR } END { print n, k, NR }'], b'xxxxxxx\n' * (size // 8) + b'x' * (size % 8) + 'é日\n'.encode(), utf8,
                                                                b'%d %s %d\n' % (size // 8 * 7 + size % 8 + 2, b'%d' % (size // 8 + 1) if size % 8 == 0 else b'', size // 8 + 1))
    # Substitutions that took turns on ASCII go on when the first other character arrives.
    later = b'aab\n' * 200000 + 'ééb\naab\n'.encode()
    yield 'substitutions in turn after the first character', ok(candidate, ['{ sub(/^[^b]/, "X"); sub(/q/, ""); if (NR > 200000) print }'], later, utf8, 'Xéb\nXab\n'.encode())
    yield 'global substitutions in turn after the first character', ok(candidate, ['{ n += gsub(/[^b]/, "X"); sub(/q/, ""); if (NR > 200000) print } END { print n }'], later, utf8, b'XXb\nXXb\n400004\n')
    # The character is in what is left of one piece of the input, and the next piece is ASCII.
    yield 'long records that start with a character', ok(candidate, ['{ print length, toupper(substr($0, 1, 2)), index($0, "y"), /^.x+y$/ }'], ('é' + 'x' * 99999 + 'y\n').encode() * 12, utf8, ('100001 ÉX 100001 1\n' * 12).encode())
    for flags in (['-b'], ['-vx=é', '-b'], ['--characters-as-bytes'], ['-bF', 'é']):
        yield 'bytes on request ' + ' '.join(flags), ok(candidate, [*flags, '{ print length, length(x), index($0, "b"), match($0, /b/), toupper($0), NF, $2 }'], 'aéb\n'.encode(), utf8,
                                                        ('4 0 4 4 AéB 2 b\n' if flags[0] == '-bF' else '4 2 4 4 AéB 1 \n' if len(flags) == 2 else '4 0 4 4 AéB 1 \n').encode())
    yield 'a separator that is set later', ok(candidate, ['NR == 2 { FS = "" } NR == 3 { FS = "[^a-z]" } NR == 4 { FS = " " } { n = split($0, a, NR == 2 ? "" : "x"); print NF, $2, n, a[2] }'], 'éaüxb c\n'.encode() * 6, utf8,
                                              '2 c 2 b c\n2 c 7 a\n7 a 2 b c\n4 a 2 b c\n2 c 2 b c\n2 c 2 b c\n'.encode())
    many = [chr(i) for i in range(0x4e00, 0x4e00 + 100)]
    yield 'many different characters in one expression', ok(candidate, ['{ print gsub(/%s|[0-9]/, "."), $0 }' % '|'.join(many)], (''.join(many) + '一x1丿\u4f00\n').encode(), utf8, ('103 ' + '.' * 101 + 'x..\u4f00\n').encode())

    every = ''.join(chr(i) + '\n' for i in range(128, 0x110000) if not 0xd800 <= i < 0xe000 and (i % 97 == 0 or i < 0x3400 or 0xa000 <= i < 0xac00 or 0xf900 <= i < 0x12000 or 0x16a00 <= i < 0x17000
                                                                                                or 0x1bc00 <= i < 0x1fc00 or 0xe0000 <= i < 0xe0200)).encode()
    r = run_tool(candidate, [EVERY_PROGRAM], work, utf8, every)
    yield 'the classes and cases of many characters', r.returncode == 0 and hashlib.sha256(r.stdout).hexdigest() == EVERY


def run_suite(candidate, ref_awk, large=False, as_bsd=sys.platform == 'darwin'):
    global LIMIT
    failures, extra = [], 0
    if is_emulated(candidate):
        LIMIT = 150

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        work = root / 'work'
        home = root / 'home'
        work.mkdir()
        home.mkdir()
        env = make_env(home)

        (work / 'file1.txt').write_text(
            'alpha 10 2.5\n'
            'beta -3.5 4\n'
            'gamma nonnum -1.25\n'
            'delta 0 100\n'
        )
        (work / 'file2.txt').write_text(
            'epsilon 8.25 1\n'
            'zeta -2.5 9\n'
        )
        (work / 'mixed.csv').write_text(
            'srv-1,200,12.5:ok\n'
            'srv-2:500,-:fail\n'
            'srv-1,404,3.25:warn\n'
            'srv-3:200:7.5,ok\n'
        )
        (work / 'prog.awk').write_text(
            'BEGIN { print "hdr", tag; total = 0 }\n'
            '$2 > 0 { total += $2; printf "%d:%d:%d:%s:%s\\n", NR, FNR, NF, $1, $NF }\n'
            'END { printf "sum=%.2f\\n", total }\n'
        )

        (work / 'lib.awk').write_text('function twice(x) { return 2 * x }\n')
        (work / 'half.txt').write_text('u v\nw')
        (work / 'none.txt').write_text('')
        (work / 'place').mkdir()
        (work / 'use.awk').write_text(
            '# comment\n'
            'BEGIN {\n'
            '  print twice(21), \\\n'
            '    "x"\n'
            '  if (1)\n'
            '    print "one"\n'
            '  else\n'
            '    print "two"\n'
            '}\n'
        )

        # Large variable-width file (>1 MiB) to exercise buffered streaming without uniform rows
        rows = []
        for i in range(30000):
            pad = 'x' * ((i * 7) % 35 + 1)
            val = '-' if i % 13 == 0 else f'{((i % 29) - 10) * 0.5:.2f}'
            rows.append(f'r{i} {pad} {val} tail_{i % 5}\n')
        (work / 'varlog.txt').write_text(''.join(rows))

        (work / 'xs.txt').write_text(('x' * 3000 + '\n') * 20 + 'xxxy\n')
        (work / 'many.txt').write_text(' '.join(str(i) for i in range(40000)) + '\n')

        burst = [f'{"mark" if i < 6000 or i % 997 == 0 else "word"} {i} {"y" * (i % 50)}\n' for i in range(40000)]
        (work / 'burst.txt').write_text(''.join(burst))

        # Records with a rare text at every distance from their start, next to each other and far apart, and texts
        # that agree with it up to every place. A program that asks for NR would not skip the others.
        rare, word = [], 'needle-in-a-haystack'
        for i in range(420):
            rare += [] if i % 4 == 0 else [('x' * 63 + ' ') * 6 if i % 3 else 'short']
            rare.append(('y' * i)[:i % 200] + (word if i % 5 else word[:i % 19] + '#' + word[i % 19 + 1:]) + 'z' * (i % 7))
        (work / 'rare.txt').write_text('\n'.join(rare) + '\n')
        # Texts that overlap, touch each other, and lie at all places of a block and across its end.
        marks = ['the', 'thethethe', 'aa', 'aaaaa', 'ababa', 'abcabc', 'x', ';', '  ', 'a;', 'c', 'thx']
        (work / 'marks.txt').write_text(''.join('-' * (i * 7 % 67) + marks[i % 12] + 'y' * (i % 5) + marks[i * 5 % 11] * (1 + i % 3 * 20 % 29) + ('' if i % 13 == 0 else '\n') + ('\n' if i % 17 == 0 else '') for i in range(400)) + 'the end')
        (work / 'calm.txt').write_text('some words\n' * 5000 + 'a needle\n' + 'some words\n' * 5000)
        def cut(one, two='', end='\n'):
            # Fields of all lengths up to 66 between separators, some of which follow each other, begin or end a record.
            two, out = two or one, []
            for i in range(201):
                out.append((one if i % 7 == 0 else '') + 'x' * (i % 67) + two * (1 + (i % 5 == 0)) + 'y' * (i % 3) + one + 'z' * (i * 31 % 67) + two[:i % 3] + 'x' + (two if i % 4 == 0 else ''))
            return end.join(['', one, two + 'x', *out, '']).encode()

        both = '{ print NF ":" $2 "|" $3; for (i = 1; i <= NF; i++) printf "%s;", $i; print "" }\nEND { print NR, $1 }'
        few = '{ print $1; print $2; if (NR % 3) print $4 "|" $NF }\nEND { print NR, $2 }'
        # The macOS awk (20200816) can crash when a concatenation reads
        # a[1] while split replaces a. Sequence the same reads and writes
        # for both tools there. The original expression is also tested below.
        split_again = ('nf1 = f($0); first = a[1]; nf2 = split($0, a, ","); print nf1, first nf2, a[2] v'
                       if sys.platform == 'darwin' else 'print f($0), a[1] split($0, a, ","), a[2] v')
        cases = [
            # Fields between texts, bytes of a set and runs of them, at all places of a block; records that end otherwise.
            *[(f'fields between {fs!r}, {name}', ['-F', fs, program, '-'], cut(*data or [fs])) for fs, *data in [
                (', ',), ('::',), ('::', ':'), ('aa', 'aaa'), ('=>', '=='), ('abab', 'ababab'), ('12345678',), ('123456789',), (r'\\|', '|'), (r'\t\t', '\t'),
                ('[,;]', ',', ';'), ('[a-c]', 'a', 'bc'), ('[^xyz]', ',', '--'), ('[02468acegikmoqsuw]', 'a', '8'), ('[,;]+', ',', ';,'), (' +', ' ', '   '), ('[^xyz]+', '-', '=>'),
                ('[02468acegikmoqsuw]+', 'a', '82'), ('(,|;)', ',', ';'), (',|;;', ',', ';')] for name, program in (('all', both), ('some', few))],
            *[(f'fields between {fs!r} and records that end at {end!r}', ['-F', fs, 'BEGIN { RS = "%s" }\n%s' % (end, both), '-'], cut(one, end=end)) for fs, one, end in [
                ('[, \\n]', ',', ','), ('[,;\\n]+', ',;', ';'), (', ', ', ', ' '), (', ', ', ', ','), ('=>', '=>', '>'), (';;', ';', ';'), ('::', '::', ' '), ('[,;]+', ';,', 'x')]],
            ('separators that change', ['{ print NF, $2 } NR % 40 == 0 { FS = NR % 80 ? "[,;]+" : ", " }', '-'], cut(', ', ';,')),
            ('fields after those of every record', ['-F', '[,;]+', '{ print $2 } $2 == "" { print $3, $5 }', '-'], cut(',', ';;')),

            # Substitutions of which nobody sees the text: they need only count, some of them over all records of a buffer.
            *[(f'counting /{x}/', ['{ n += gsub(/%s/, "") } END { print n, NR, FNR }' % x, 'marks.txt'], None) for x in
              ['the', 'x', ';', 'aa', 'aba', 'abc', 'abab', 'thethet', 'thetheth', 'thethethe', '[a-c]', '[a-c]+', '[^a-c]', '[^a-c]+', '[^a-c\\n]+', '[^x\\n]', '[02468acegikmoqsuw]+', 'a|the', '^a', 'c$', 'c*', '.', '\\n', 't.e']],
            *[(f'counting /{x}/ in records that end at ;', ['BEGIN { RS = ";" } { n += gsub(/%s/, "-") } END { print n, NR }' % x, 'marks.txt'], None) for x in ['the', 'a;', 'c\\n', '\\n', '[a-c]', '[;c]', '[\\n ]+', '[^;]+', '[^c]+']],
            *[(f'counting /{x}/ from {n}', ['BEGIN { n = %s } { n += gsub(/%s/, "") } END { printf "%%.17g %%d\\n", n, NR }' % (n, x), 'marks.txt'], None) for x in ('x', '[ax]')
              for n in ('0.1', '0.006', '0.015', '0.024', '0.033', '-0.7', '1e15', '2 ^ 53 - 3', '2 ^ 51 - 9', '"5x"', '-0', '-3', '1e300', '-2 ^ 1024')],
            ('counting in several files', ['{ n += gsub(/the/, "") } END { print n, NR, FNR, FILENAME }', 'marks.txt', 'n=1000', 'rare.txt', 'n=5x', 'marks.txt', 'RS=;', 'marks.txt'], None),
            ('counting in empty records', ['BEGIN { RS = "" } { n += gsub(/a+/, "") } END { print n, NR }', 'marks.txt'], None),
            ('counting one of each record', ['{ n += sub(/the/, ""); m += sub(/[a-c]+/, "-"); k += gsub(/x/, "-") } END { print n, m, k }', 'marks.txt'], None),
            ('counting whether there is one', ['{ n += sub(/a/, "") } END { print n }', 'marks.txt'], None),
            # Records that the rules cannot tell from one with the same bytes are taken together.
            *[(f'joined records: {p}', [*options, p, 'marks.txt', 'rare.txt', 'marks.txt'], None) for p, *options in [
                ('{ gsub(/the/, "THE"); print }',), ('{ gsub(/a+/, "<&>"); print $0; n += gsub(/x/, "a longer text") } END { print n }',), ('{ gsub(/[a-c]/, "") } 1',), ('{ gsub(/t.e/, "."); print }',),
                ('{ gsub(/t[g-j]e|x/, "."); print; print }',), ('{ gsub(/needle-in-a-haystack/, "long"); gsub(/needle-in-/, "&&"); print }',), ('{ gsub(/;/, "\\n"); gsub(/^a/, "b"); print }',),
                ('{ gsub(/x/, n); print; n += gsub(/a/, "b") }',), ('{ gsub(/;/, "\\n"); n += gsub(/a/, ORS); print } END { print n, NR, FNR }',), ('{ n -= gsub(/[ab]/, ""); print; n -= gsub(/c/, "") } END { print n }',),
                ('{ gsub(/a/, "b"); print; n++ } END { print n }',), ('{ n = m + gsub(/a/, "b"); print } END { print n, m "" }',), ('{ n = 5 + gsub(/a/, "b"); print } END { print n }',), ('{ n = 5 - gsub(/a/, "b") } END { print n }',), ('{ gsub(/a/, "b"); print } END { print $0 }',), ('{ gsub(/a/, "b"); print } END { print NR }',), ('{ m = n + gsub(/a/, "b"); print } END { print m }',),
                ('1',), ('0',), ('""',), ('1, 1',), ('1; 1',), ('1, /needle/',), ('1, 0',), ('0, 1',), ('/needle/, 0',), ('{ print } 2',), ('{ print; gsub(/a/, "") } END { print NF }',), ('{ sub(/a/, "b"); print }',), ('{ gsub(/a/, "b", $2); print }',), ('{ gsub(/$/, "$"); print }',),
                ('{ gsub(/x*$/, "$"); print }',), ('{ gsub(/y*/, "-"); print }',), ('{ gsub(/(ab|a*)*/, "<&>"); print; n += gsub(//, ".") } END { print n }',), ('{ gsub(/a*$/, "$"); print }',), ('{ gsub(/^a*/, "^"); print }',), ('{ n += gsub(/a*/, "") } END { print n }',), ('{ gsub(/[^a]/, "-"); print }',), ('{ gsub(/[^a\\n]/, "-"); print }',), ('{ gsub(/a|\\n/, "-"); print }',),
                ('{ gsub(/a/, "b"); print }', '-vORS=;'), ('{ gsub(/a/, "b"); print }', '-vORS=\\n\\n'), ('{ gsub(/a/, "b"); print }', '-vRS=;'), ('{ gsub(/;/, "b"); print }', '-vRS=;', '-vORS=;'), ('{ gsub(/a/, "b"); print }', '-vRS='),
                ('{ gsub(/a/, "b"); print }', '-vRS=[;y]', '-vORS=;'), ('{ gsub(/a/, "b"); gsub(/\\n/, "|"); print } END { print NR }', '-vRS=;', '-vORS=;')]],
            *[(f'joined records: {what} at the end', ['{ gsub(/a/, "b"); n += gsub(/x/, "&") } END { print n; print %s }' % what, 'marks.txt', 'rare.txt'], None) for what in ('$0', 'NF', '$2', 'NR, FNR', 'length')],
            *[(f'other records are copied: {p}', [*options, p, 'rare.txt', 'marks.txt', 'burst.txt', 'rare.txt'], None) for p, *options in [
                ('/needle/ { $1 = "x" } { print }',), ('/needle/ { next } 1',), ('{ sub(/needle-/, "<&>") } { print $0 }',), ('{ sub(/needle/, "a", $2); print }',), ('{ if (/haystack/) print "found"; print }',), ('/needle/ && k++ > 5 { exit } 1',),
                ('/needle/; 1',), ('{ print } /needle/ { printf "no end" }',), ('/needle/ { ORS = ORS "-" } 1',), ('/needle/ { n = n "" } { n += gsub(/needle/, ""); print } END { print n }',), ('{ print; n += gsub(/needle/, "") } END { print n + 0 }',),
                ('{ gsub(/needle[a-z-]*/, "word"); print } END { print $0, NF }',), ('{ gsub(/needle/, "word"); print; print }',), ('{ gsub(/needle/, "word"); print $0, "" }',), ('NF { gsub(/needle/, "word"); print }',), ('0 { print } /needle/',),
                ('/needle/ { print > "/dev/stdout" } { print }',), ('/needle/ { next } { print | "sort" }',), ('{ sub(/needle/, "a"); printf $0 }',), ('/needle/ && k++ < 9 { system("") } { print }',), ('/needle/ { next } 1', '-vORS=;'), ('/needle/ { next } 1', '-vRS=;', '-vORS=;'), ('/needle/ { next } 1', '-vRS='), ('/needle/ { next } NR > 3',),
                ('/needle/ { getline; print "after", $0 } 1',), ('/needle/ { RS = " " } 1',), ('function f() { ORS = "." } /needle/ { f() } 1',), ('function f() { return $0 } /needle/ { next } { print } END { print f() }',)]],
            *[(f'records that need one of several texts: {p}', [*options, p, 'rare.txt', 'burst.txt', 'varlog.txt', 'marks.txt', 'calm.txt'], None) for p, *options in [
                ('/needle/ { n++ } /mark/ { m++ } END { print n, m }',), ('/[acegikmoqsuwy2][acegikmoqsuwy]r[bdfhjlnprtvxzk]|zzq/ { n++ } END { print n }',), ('/n[ed]+le|m.rk 9/ { print $2 } END { print n }',), ('/^mark 59/ { p = $2 } /tail_3$/ && $3 > 8 { print p, $1 }',), ('/needle/ || /word 399/',),
                ('/mark 5[0-9]9[^0]|needle-in-a-h/ { print; next } /word 399?[0-9]/ { print "w", $2 }',), ('$2 ~ /^(x|xxx)$/ { n++ } END { print n }',), ('/[0-9]+ y{3}$/ { print $2 }',),
                ('{ gsub(/mark [1-3]|needle/, "<&>"); print }',), ('/;|bb|thx/ { n++ } END { print n }',), ('/(needle)?x/ { n++ } END { print n }',), ('/needle|$/ { n++ } END { print n }',),
                ('/n?eedle|ta(il)*_4 *$/ { print $1 }',), ('/(the|aa|abab)c/ { n++; print } END { print n }',), ('NF > 2 && (/mark/ || /tail_1/) { n += $2 } END { print n }',), ('/needle/ || $2 == "xxx" { n++ } END { print n }',),
                ('/needle/ || n++ < 0 || /mark/ { m++ } END { print n, m }',), ('/needle/ || !/mark/ { n++ } END { print n }',), ('/a{2}b/ { print } /th[a-f]{2}/ { n++ } END { print n }',),
                ('/;/ { next } /needle|marker|a mark/ { print; next } 1',), ('/e[\\n ]x|\\nthe/ { n++; print } END { print n }', '-vRS=;'), ('/a;|[;\\n]c/ { n++ } END { print n }', '-vRS=x'),
                ('/th|abcabc/ { n += gsub(/th|abcabc/, "") } /mark|ew/ { n += gsub(/a/, "") } END { print n }',), ('{ n += gsub(/tail_2|r1[0-9]*7 /, "") } END { print n }',),
                ('/needle/ { print "n" } /mark 7/ { getline; print } /tail_4/ { exit }',), ('/(^| )[mw](ark|ord) [0-9]7[0-9]* / { n++; s += $2 } END { print n, s }',),
                ('/[^ y]{7}#/ { print } /xxxx tail|yy tail/ { print "never" }',), ('/[a-z]e.dl|b[a-c]b/ { n++ } END { print n }',), ('/^(word|mark) 39/ && /yyyy$/ { print $2 }',),
                ('/haystackz{6}$/ || /haystackz$/ { print length($0) }',), ('/ma/ && /rk 1/ || /needle/ && /haystack/ { n++ } END { print n }',)]],
            *[(f'records that need one of several texts: {what}', ['/needle/ { print "n", length($0) } /mark|wa[lr]k/ { print "m", length($0) }', '-'], data.encode()) for what, data in [
                ('no input', ''), ('one at the very end', 'x\n' * 70000 + 'a mark'), ('one at the end of the last complete record', 'x\n' * 70000 + 'walk\nneedl'), ('in long records', ('x' * 200000 + 'needle\n' + 'y' * 90000 + '\n') * 9),
                ('at every place', ''.join('z' * i + ('needle', 'mark', 'walk', 'wak')[i % 4] + '\n' + 'some words\n' * 9 for i in range(300)))]],
            ('other records are copied: ends that change between files', ['/needle/ { next } 1', 'rare.txt', 'ORS=;', 'rare.txt', 'RS=;', 'marks.txt', 'RS=\\n', 'ORS=\\n', 'rare.txt', '/dev/null', 'marks.txt'], None),
            *[(f'other records are copied: {what}', ['/needle/ { next } 1', *files], data.encode()) for what, data, *files in [
                ('no input', '', '-'), ('no newline at the end', 'a\nb', '-'), ('only a needle', 'needle', '-'), ('empty records', '\n\nneedle\n\n', '-', 'rare.txt'), ('a needle in a record that has no end', 'a\nb needle', '-', 'marks.txt'),
                ('records longer than the buffer', 'x' * 700000 + '\nneedle\n' + 'y' * 1500000 + ' needle\n' + 'z' * 900000, '-'), ('a long run without a text', ('some words\n' * 9 + 'nee dle\n') * 20000 + 'needle\nend\n', '-')]],
            *[(f'joined records: {p}, no newline at the end or no input', [*options, p, *files], None) for p in ('{ gsub(/a/, "b"); print; next } { print "never" }', '{ gsub(/a/, "b"); print } END { print $0 ".", NF, NR, FNR }', '{ n += gsub(/a/, "b") } END { print $0 ".", n ".", NR }')
              for options, files in ((['-vn=5'], ['marks.txt']), ([], ['/dev/null']), ([], ['/dev/null', 'marks.txt', '/dev/null']))],
            *[(f'joined records after a BEGIN rule: {p}', [p, 'marks.txt', 'rare.txt', 'marks.txt'], None) for p in (
                'BEGIN { n = 4 } { gsub(/a/, "b"); n += gsub(/x/, "") } END { print n, NR }', 'BEGIN { OFS = "-" } { gsub(/a/, "b"); print }', 'BEGIN { ORS = "|" } { gsub(/a/, "b"); print }',
                'BEGIN { getline; ORS = "|" } { gsub(/a/, "b"); print }', 'BEGIN { getline v < "rare.txt"; ORS = "|" } { gsub(/a/, "b"); print }', 'BEGIN { getline; n = "7x" } { n += gsub(/[ab]/, "") } END { print n }',
                'BEGIN { getline; print "first", $0 } { gsub(/a/, "b"); print } END { print NR }', 'BEGIN { getline v; getline v; print "second", v } { gsub(/a/, "b"); print } END { print NR, v }',
                'BEGIN { while (getline > 0 && n < 50) n++; print n, $0 } { gsub(/a/, "b"); print; n += gsub(/b/, "") } END { print NR, n }',
                'function f() { return getline } BEGIN { f(); print "first", $0 } { n += gsub(/a/, "b") } END { print n, f(), NR }', 'BEGIN { n = 1 } { n = 5 + gsub(/[ab]/, "b") } END { print n }')],
            ('joined records: values that change between files', ['{ gsub(/the/, "THE"); print; n += gsub(/x/, "&&") } END { print n, NR }', 'marks.txt', 'ORS=;', 'marks.txt', 'RS=;', 'marks.txt', 'ORS=\\n', 'RS=\\n', 'n=0.5', 'marks.txt', 'RS=', 'rare.txt', 'RS=\\n', 'n=a', 'rare.txt', 'marks.txt'], None),
            ('joined records and long ones', ['{ gsub(/ab/, "<&>"); gsub(/longer than 8/, "l8"); print; n += gsub(/l/, "") } END { print n, NR }', '-'],
             (('x' * 32760 + 'ab\n') * 3 + 'ab' * 40000 + '\nab\n' + 'longer than 9 longer than 8\n' * 3000 + 'y' * 70000 + 'ab').encode()),
            ('counting into another variable', ['{ m = n + gsub(/x/, "") } END { print n, m, NR } ', 'marks.txt'], None),
            ('counting with two expressions', ['{ n += gsub(/x/, "") } NR % 2 { n += gsub(/the/, "") } END { print n }', 'marks.txt'], None),
            ('counting that a loop sees', ['{ for (i = 0; i < 2; i++) n += gsub(/aba/, "a"); do { m += sub(/aa/, "a"); if (++k % 9 == 0) break } while (1) } END { print n, m, k }', 'marks.txt'], None),
            ('counting that the next pattern sees', ['{ n += gsub(/a/, "") } /a/ { print "wrong", $0 } { m += gsub(/b/, "a") } $1 ~ /aa/ { k++ } END { print n, m, k }', 'marks.txt'], None),
            ('counting that the end sees', ['{ n += gsub(/[xa]/, "-") } END { print n, NF, $0 }', 'marks.txt'], None),
            ('counting that a function sees', ['function f() { return length($0) } { n += gsub(/the/, ""); m += f() } END { print n, m }', 'marks.txt'], None),
            ('counting in a record that has changed', ['{ $1 = "the aa"; n += gsub(/the/, "") } { $0 = "aa the"; m += gsub(/a/, "") } END { print n, m, NR }', 'marks.txt'], None),
            ('counting with getline', ['{ n += gsub(/the/, "") } NR % 3 == 0 { getline; m += gsub(/the/, "") } NR % 5 == 0 { getline t; k += gsub(/the/, "", t) } END { print n, m, k, NR }', 'marks.txt'], None),
            ('counting after a read in BEGIN', ['BEGIN { getline; getline t } { n += gsub(/the/, "") } END { print n, NR, t }', 'marks.txt'], None),
            # Records without the text of a substitution that is only added up are skipped, unless that can be noticed.
            *[(f'the count of the other records: {p}', [p, 'calm.txt'], None) for p in (
                'BEGIN { n = 0 } { n += gsub(/needle/, "&") } /needle/ { n = "0" n } END { print n }', 'BEGIN { n = 0 } { n += gsub(/needle/, "&") } /needle/ { k = n; n = v } END { print k, "<" n ">" }',
                '{ gsub(/needle/, x++) } END { print x }', 'BEGIN { n = 0 } { n += gsub(/needle/, x++) } END { print n, x }', 'BEGIN { v = "a needle" } { sub(/needle/, "<&>", v) } END { print v }',
                'BEGIN { n = 0; v = "needle" } { n += gsub(/needle/, "<&>", v) } END { print n, v }', 'BEGIN { m = 0 } { n += gsub(/nowhere/, ""); m += gsub(/nowhere/, "") } END { print "<" n ">", m }',
                'BEGIN { n = 0 } { n += gsub(/nowhere/, ""); m += gsub(/nowhere/, "") } END { print n, "<" m ">" }',
                '{ n += gsub(/nowhere/, "") } END { print "<" n ">" }', 'BEGIN { n = "007" } { n += gsub(/nowhere/, "") } END { print n }', 'BEGIN { n = -z } { n += gsub(/nowhere/, "") } END { printf "%g\\n", n }',
                'function f() { n = "007" } BEGIN { n = 0 } { n += gsub(/needle/, "&") } /needle/ { f() } END { print n }')],
            *[(f'adding up from {n}', ['BEGIN { n = %s } { n += gsub(/needle/, "<&>") } END { print n, -n, length(n), NR ? "x" : "" }' % n, 'rare.txt', 'marks.txt'], None) for n in ['""', '"007"', '-0', '0', '"x"', '0.5']],
            *[(f'adding up without the text: {name}', [p, *files], None) for name, p, *files in [
                ('the variable has no value', '{ n += gsub(/a text that is nowhere/, "") } END { print n, length(n), (n == ""), (n == 0) }', 'marks.txt'),
                ('it gets one between files', '{ n += gsub(/needle/, "") } END { print n }', 'rare.txt', 'n=007', 'marks.txt', 'marks.txt'),
                ('it is a string', '{ n -= gsub(/needle/, ""); n = n "" } END { print n, length(n) }', 'marks.txt'),
                ('the sum is a new one each time', '{ n = 5 + gsub(/a/, "b") } END { print n }', 'rare.txt'),
                ('two variables', '{ n += gsub(/needle/, ""); m += gsub(/needle/, "") } END { print n, m "" }', 'marks.txt'),
                ('two texts', '{ n += gsub(/needle/, "") } { n += gsub(/the/, "") } END { print n }', 'rare.txt', 'marks.txt'),
                ('another field', '{ n += gsub(/needle/, "&&", $2); if (sub(/needle/, "", $1)) k++ } END { print n, k }', 'rare.txt'),
                ('another variable', 'BEGIN { v = "needles, needle" } { n += gsub(/needle/, "<&", v) } NR == 9 { exit } END { print n, v }', 'marks.txt'),
                ('the replacement counts', '{ n += gsub(/needle/, x++) } END { print n, x }', 'rare.txt'),
                ('a function has it', 'function f() { n = "007" } BEGIN { n = 1 } { n += gsub(/needle/, "") } /haystack/ && !k++ { f() } END { print n }', 'rare.txt', 'marks.txt'),
                ('a condition with an effect', 'k++ < 9 { n += gsub(/needle/, "") } END { print n, k }', 'rare.txt'),
                ('an else', '{ if (gsub(/needle/, "")) n++; else k++ } END { print n, k }', 'rare.txt')]],

            # -F single char + regex FS
            ('-F single char', ['-F', ',', '{print $1, $2}', 'mixed.csv'], None),
            ('-F regex char class', ['-F', '[,:]', '{OFS="|"; print NF, $1, $2, $3, $4}', 'mixed.csv'], None),
            ('-F regex multi-space/tab', ['-F', '[ \t]+', '{print $1 ":" $2 ":" $3}', '-'],
             b'a   10\t20\nb\t\t30   40\n'),

            # -v var=val and -f progfile and multi-file NR/FNR
            ('-v + -f + multi-file NR/FNR', ['-v', 'tag=run1', '-f', 'prog.awk', 'file1.txt', 'file2.txt'], None),
            ('multiple -v flags', ['-v', 'a=1.5', '-v', 'b=2', 'BEGIN { print a + b, a * b }'], None),

            # BEGIN / END + pattern-action rules (regex, expr, default print)
            ('BEGIN only without input', ['BEGIN { print "only-begin", 3 + 4 }'], None),
            ('regex pattern + default action', ['/beta|zeta/'], b'alpha 1\nbeta 2\ngamma 3\nzeta 4\n'),
            ('boolean pattern default print', ['$2 > 0', 'file1.txt'], None),
            ('pattern-action + BEGIN + END',
             ['-F', '[,:]', 'BEGIN { c = 0 } /^srv-1/ { c++ } { tot += $2 } END { print c, tot }', 'mixed.csv'], None),

            # $0..$NF, NF, NR, FNR, FS, OFS
            ('FS and OFS inside BEGIN + $0/$NF',
             ['BEGIN { FS = ":"; OFS = "::" } { print NR, FNR, NF, $0, $1, $NF }', '-'],
             b'k1:v1:end1\nk2:v2\n'),
            ('field assignment recomputes $0',
             ['{ OFS = ","; $2 = $2 + 10; print $0; print $1, $NF }', '-'],
             b'p 5 q\nr -3 s\n'),

            # Floats, negatives, non-numeric string-to-0 coercion
            ('floats negatives string-to-0 coercion',
             ['BEGIN { print 1.5 + -2.25, "abc" + 5, "12xyz" + 3, "-4.5" * 2, "" + 7 }'], None),
            ('column sum with non-numeric and negative floats',
             ['{ s += $2 + 0; t += $3 + 0 } END { printf "%.2f %.2f\\n", s, t }', 'file1.txt', 'file2.txt'], None),

            # Associative arrays + for (k in a) + delete + membership
            ('subtract whole lines, preserving whitespace and repeated misses',
             ['NR == FNR { seen[$0] = 1; next } !($0 in seen)', 'file1.txt', '-'],
             b'alpha 10 2.5\nalpha  10 2.5\ngamma nonnum -1.25\ngamma noXnum -1.25\n'
             b'gamma noXnum -1.25\n\nbeta -3.5 4\nbeta\t-3.5 4\n'),
            ('associative array + for (k in a) aggregation',
             ['-F', '[,:]',
              '{ cnt[$1]++; val[$1] += $2 + 0 } END { kcount = 0; vsum = 0; '
              'for (k in cnt) { kcount++; vsum += val[k]; klen += length(k) } '
              'print kcount, vsum, klen, ("srv-1" in cnt), ("missing" in cnt) }',
              'mixed.csv'], None),
            ('short keys, prefixes, and long keys in independent arrays',
             ['{ a[$0]++; b[$0] += NR; print length($0), a[$0], b[$0] } '
              'END { print length(a), a[1], a["01"], b[-1], b["-0"] }', '-'],
             b'\na\nab\nabcdef\nabcdefg\nabcdefgh\nabcdefghi\nabcdefgx\n1\n01\n-1\n-0\n0\n' * 3),
            ('long keys with equal ends, different middles, and repeated deletion',
             ['function take(t, k) { print t[k]; delete t[k] } '
              '{ a[$1]++; b[$1] += NR; print length(a), a[$1], b[$1]; '
              'if (NR % 7 == 0) { take(a, $1); print ($1 in a) } }', '-'],
             b''.join(b'prefix--' + middle + b'--suffix\n' for middle in
                      (b'', b'x', b'y', b'1' * 55 + b'x', b'1' * 55 + b'y', b'1' * 55 + b'xx')) * 5),
            ('negative sixteen-digit numeric key looked up and deleted by text',
             ['BEGIN { CONVFMT="%.0f"; a[-1234567890123456]=7 } '
              '{ print ($0 in a), a[$0], length(a); delete a[$0]; print length(a) }', '-'],
             b'-1234567890123456\n'),
            ('decimal text keys across the signed and unsigned integer length limits',
             ['{ a[$0]++; print length(a), a[$0], ($0 in a) }', '-'],
             b'1234567890123456\n12345678901234567\n-1234567890123456\n-12345678901234567\n012345678901234567\n' * 3),
            ('delete and reinsert through an alias, then grow the array',
             ['function removeKey(t, k) { print t[k]; delete t[k] } '
              'BEGIN { a["x"] = 2; a["x"]++; removeKey(a,"x"); print ("x" in a); a["x"] += 7; '
              'for (i = 1; i <= 400; i++) { a[i] = i; a["x"]++ } print a["x"], length(a); '
              'delete a; print ("x" in a); a["x"]++; print a["x"] }'], None),
            ('split reuses and shrinks an array with cached string subscripts',
             ['function parts(t, s) { return split(s, t, ":") } '
              'BEGIN { parts(a,"x:y:z"); print a["3"], a["3"]; parts(a,"x:y"); print ("3" in a); '
              'parts(a,"a:b:c:d"); print a["3"], a[3]; a["key"] = 1; print a["key"]; '
              'parts(a,"q"); print ("key" in a), ("3" in a), a["1"] }'], None),
            ('composite subscripts with changing SUBSEP and a deleted component pair',
             ['BEGIN { SUBSEP = "."; a["a","b"] = 5; a["a","b"]++; print a["a.b"]; '
              'SUBSEP = ":"; print (("a","b") in a); a["a","b"] += 2; print a["a:b"], a["a.b"]; '
              'delete a["a","b"]; print ("a:b" in a), ("a.b" in a) }'], None),
            ('delete associative array key',
             ['BEGIN { a["x"] = 10; a["y"] = 25; delete a["x"]; '
              'n = 0; s = 0; for (k in a) { n++; s += a[k] } print n, s, ("x" in a), ("y" in a) }'], None),

            # Control flow: if/else, while, for, break, continue
            ('if/else/while/for/break/continue',
             ['BEGIN { s = 0; for (i = 1; i <= 10; i++) { if (i == 3) continue; if (i == 8) break; '
              'j = 0; while (j < 2) { s += i + j; j++ } } if (s > 40) print "gt", s; else print "le", s }'], None),

            # print / printf
            ('print vs printf formatting',
             ['BEGIN { printf "%-5s|%04d|%+.2f\\n", "hi", 7, -3.5; print "a", "b" "c" }'], None),

            # Builtins: length, substr, split, sub, gsub
            ('length and substr',
             ['{ print length(), length($1), substr($1, 2), substr($1, 2, 3) }', '-'],
             b'abcdef\nxy\n\n'),
            ('split builtin',
             ['BEGIN { n = split("one:two::four", arr, ":"); print n, arr[1], arr[2], arr[3], arr[4] }'], None),
            ('sub and gsub builtins',
             ['{ copy = $0; r1 = sub(/foo+/, "X", copy); r2 = gsub(/a/, "A"); print r1, copy, "|", r2, $0 }', '-'],
             b'fooo bar baz\nalpha foo\n'),

            # Large >1 MiB variable-width input
            ('large >1 MiB variable-width log sum + count',
             ['$3 + 0 > 0 { pos++; s += $3 } END { printf "%d %.2f\\n", pos, s }', 'varlog.txt'], None),

            # Rules that all need one text, which is common first and rare later, then the reverse
            ('needed text common, then rare', ['/mark/ { n++; s = s substr($1, 1, 1) } END { print n, length(s) }', 'burst.txt'], None),
            ('needed text rare, then common', ['/7777|tail_3/ { print $1 }', 'varlog.txt'], None),
            ('needed text with a field test', ['$4 == "tail_2" && /r2[0-9]*5 / { print $1, NF }', 'varlog.txt', 'burst.txt'], None),

            # Explicit exit status
            # The record is rebuilt from its fields when it is next needed
            ('field assignment then $0', ['{ $2 = "x"; $5 = "y"; print; print NF, length($0); $1 = $1 + 1; print $0 }', 'file1.txt'], None),
            ('OFS changes between rebuilds', ['{ $1 = $1; OFS = "-"; print; $1 = $1; print; OFS = ":"; print; $2 = 7; print }', 'file1.txt'], None),
            ('assigning NF', ['{ NF = 2; print; print NF, $3 "|"; NF = 4; print; $0 = "p q r"; print $2, NF }', 'file1.txt'], None),
            ('sub on a field', ['{ n = sub(/[a-z]+/, "<&>", $1); $4 = n; print; print $1 }', 'file1.txt'], None),
            ('nextfile', ['{ print FILENAME, $1; nextfile }', 'file1.txt', 'file2.txt'], None),

            # Number-only instructions run in a loop of their own; everything around it must agree
            ('arithmetic and control flow', ['BEGIN { for (i = 0; i < 2000; i++) { if (i % 3 == 0) continue; x += i * 2 - i / 4; if (x > 1e6) break; y = !y; z = -x } print i, x, y, z, i++ + ++i, i-- - --i }'], None),
            ('comparisons mix types', ['{ print ($2 < 10), ($2 < "10"), ($1 > $2), ($9 == 0), ($9 == ""), !$9, ($2 && x) || $3 }', 'file1.txt'], None),
            ('recursion and locals', ['function f(n, a) { a = n; return n < 2 ? n : f(n - 1) + f(n - 2) + (a - n) } function g(s) { s = s "!"; return s } BEGIN { print f(15), g("x") g(3), a "" }'], None),
            ('uninitialised values', ['BEGIN { print a + 0, a "", (a == 0), (a == ""), -b, c++ + c, length(d) }'], None),

            # Regular expressions
            ('match, longest and leftmost', ['{ print match($0, /[a-z]+a|[0-9.]+/), RSTART, RLENGTH; x = $0; print gsub(/a|a[a-z]+/, "<&>", x), x }', 'file1.txt'], None),
            ('anchors and empty matches', ['{ x = $0; gsub(/^a|x*$/, "[&]", x); print x; y = $1; gsub(/b*/, "-", y); print y }', 'file1.txt'], None),
            ('split on a pattern', ['{ n = split($0, p, /[ .]+|a/); for (i = 1; i <= n; i++) printf "%s|", p[i]; print n }', 'file1.txt'], None),
            ('more patterns than are kept compiled', ['BEGIN { for (i = 0; i < 9000; i++) { p = "b" (i % 97) "[" (i % 7) "x]*"; if (match("zz b13 b96x b7", p)) n += RSTART * (i % 5); if ("k" i ~ p) m++ } print n, m + 0 }'], None),
            ('pattern without a quick way out', ['/x.*x.*x.*y$/ { n++ } /(x+x+)+y/ { m++ } END { print n + 0, m + 0 }', 'xs.txt'], None),
            ('gsub over many candidates', ['{ print gsub(/[0-9]+/, "#"), length($0) }', 'varlog.txt'], None),

            # Work that must not grow with the square of the input
            ('one string built in 60000 steps', ['BEGIN { for (i = 0; i < 60000; i++) s = s "ab" i; print length(s), substr(s, 100000, 12) }'], None),
            ('assigning 40000 fields', ['{ for (i = 1; i <= NF; i++) $i = $i + 1; print length($0), $40000 }', 'many.txt'], None),
            ('garbage between live values', ['BEGIN { for (i = 0; i < 200000; i++) { s = "v" i; k[i % 50] = k[i % 50] substr(s, 2, 1); n = split(s " " i, p); t += p[2] } for (i = 0; i < 50; i += 7) print length(k[i]), substr(k[i], 1, 9); print t, n }'], None),
            ('explicit BEGIN exit code', ['BEGIN { print "bye"; exit 7 }'], None),

            # User functions, recursion, local and array parameters
            ('recursive function and locals',
             ['function f(n) { return n < 2 ? 1 : n * f(n - 1) } '
              'function g(a, b, t) { t = a; a = b; b = t; return a "-" b } '
              'BEGIN { x = 1; print f(10), g("p", "q"), x, t }'], None),
            ('array passed by reference',
             ['function fill(a, n, i) { for (i = 1; i <= n; i++) a[i] = i * i } '
              'BEGIN { fill(sq, 5); print sq[1], sq[5], length(sq) }'], None),

            # getline in the forms that need no other process, close, output files
            ('getline as a part of a text', ['''NR % 40 == 1 { x = "r"; print x getline x }
NR % 40 == 2 { x = "r"; print x getline x x }
NR % 40 == 3 { print "a" getline "b" }
NR % 40 == 4 { print getline getline }
NR % 40 == 5 { print 1 getline + 1 }
NR % 40 == 6 { print 1 getline * 2 }
NR % 40 == 7 { print "z" getline < "half.txt"; print $0 }
NR % 40 == 8 { print "z" getline x < "half.txt" }
NR % 40 == 9 { print x = getline }
NR % 40 == 10 { print -getline 3 }
NR % 40 == 11 { print !getline 3 }
NR % 40 == 12 { print 2 getline ^ 2 }
NR % 40 == 13 { print 2 ^ getline }
NR % 40 == 14 { print $1 getline }
NR % 40 == 15 { print length getline }
NR % 40 == 16 { print length() getline }
NR % 40 == 17 { print length($0) getline $1 }
NR % 40 == 18 { print "a" getline ? "y" : "n" }
NR % 40 == 19 { print "a" getline ~ /1/ }
NR % 40 == 20 { print "a" getline && 1 }
NR % 40 == 21 { print "a" getline, "b" getline }
NR % 40 == 22 { x = "k"; x = x getline; print x }
NR % 40 == 23 { print "a" getline a[1] "c" }
NR % 40 == 24 { print "a" getline $1 $2 }
NR % 40 == 25 { if ("" getline) print "yes" $0 }
NR % 40 == 26 { print "a" getline line line }''', 'file1.txt', 'half.txt', 'file2.txt', 'varlog.txt'], None),
            ('getline var < file and close',
             ['BEGIN { while ((getline l < "file2.txt") > 0) n++; close("file2.txt"); '
              'getline l < "file2.txt"; print n, l; print (getline l < "no_such_file") }'], None),
            ('plain getline updates NR and $0',
             ['NR == 1 { getline; print NR, $1 } NR == 3 { getline v; print NR, $1, v }', 'file1.txt'], None),
            ('print > file, >> file and reread',
             ['BEGIN { print "a" > "out.tmp"; print "b" > "out.tmp"; close("out.tmp"); print "c" >> "out.tmp"; '
              'close("out.tmp"); while ((getline l < "out.tmp") > 0) printf "%s;", l; print "" }'], None),

            # Ranges, next, exit in a rule, END after exit
            ('range patterns', ['/beta/,/gamma/ { print NR ": " $1 } NR == 2, NR == 2 { print "one" }', 'file1.txt'], None),
            ('next and exit run END', ['/beta/ { next } /delta/ { exit 3 } { print $1 } END { print "end", NR }', 'file1.txt'], None),
            ('do while and nested break', ['BEGIN { do { i++; if (i == 4) break } while (i < 10); print i }'], None),

            # RS: single character, paragraph mode, and assignment between files
            ('RS single character', ['BEGIN { RS = ";" } { print NR ":" $1 }', '-'], b'a b;c d;e'),
            ('RS paragraph mode', ['BEGIN { RS = "" } { print NR ":" NF ":" $1 ":" $NF }', '-'], b'\n\na b\nc d\n\n\n\ne f\n\n'),
            ('RS paragraph mode keeps newline a separator',
             ['BEGIN { RS = ""; FS = ":" } { print NF; for (i = 1; i <= NF; i++) print "[" $i "]" }', '-'], b'a:b\nc:d\n\ne\n'),
            ('assignment operands between files', ['{ print v, $1 }', 'v=1', 'file2.txt', 'v=two', 'file2.txt'], None),
            ('last line without a newline', ['{ print NR, $0 } END { print NR }', '-'], b'a\nb'),

            # Values: string, number and numeric string
            ('fields compare as numbers, strings as text',
             ['{ print ($1 < $2), ($1 "" < $2 ""), ($1 == 10), ($1 == "10") }', '-'], b'10 9\n10.0 10\n abc 5\n1e1 +10\n'),
            ('uninitialised values', ['BEGIN { print (x == 0), (x == ""), length(x), x + 0, "[" x "]"; if (!x) print "false" }'], None),
            ('string constants are true, numeric strings by value',
             ['{ if ($1) print "t"; else print "f"; if ("0") print "t" }', '-'], b'0\n0.0\n1\na\n'),
            ('CONVFMT and OFMT', ['BEGIN { CONVFMT = "%.2g"; OFMT = "%.3f"; a = 3.14159; b = a ""; print b, a, 17, 17 "" }'], None),
            ('a concatenation converts as CONVFMT says, a value of print as OFMT',
             ['BEGIN { CONVFMT = "%.2g"; OFMT = "%.3f"; x = 3.14159; print x "", x, x " " x, x x, (x "-") (17 "") 1e6; print x "" > "/dev/stdout" }'], None),
            ('operands of a printed concatenation that change something',
             ['function f(s) { $1 = s; n++; return s "!" } { print $1 "-" f("k") n $1, $0 ":" NF; print n++ "" n (n = 7) n, m[NR] "|" length(m) }', '-'], b'a b\n\nc\n'),
            ('operands of a printed concatenation of many kinds',
             ['{ print -$1 "x" $1 / 2 ($1 > 5) "" ($1 ~ /2/) toupper($2) substr($0, 2, 3) NF $NF; print (($1 "a") $2) (u $3 "c"), $1 + 0.5 "" }', '-'],
             b'12 b c 3.75\n-7.9x 0x1f +3 1e30\n\n5\n'),
            ('printf with text and whole values only',
             ['{ printf "%s %d\\n", $1, $4; printf "%d%%%s%i|", $1, $2, $4; printf "%s\\n", $4 * 1.5; printf "%s%s", $0, "\\n"; printf "100%%\\n"; printf ""; printf "%d:%s\\n", n++, n; printf "%s:%s\\n", m[NR], length(m) }', '-'],
             b'12 b c 3.75\n-7.9x 0x1f +3 1e12\n\n5\n'),
            ('printf %d of special values',
             ['BEGIN { printf "%d %d %d %d %d\\n", -0.5, "-0", 1e15, "abc", ""; printf "%i %d %d %d\\n", "12abc", 2 ^ 53, -2 ^ 53 - 1, 2147483648 * 4; printf "%d %s %s\\n", -7.9, 123456789012, 0.1 + 0.2; CONVFMT = "%.2g"; printf "%s %d\\n", 3.14159, 3.14159 }'], None),
            ('patterns that match only at the start, and sets of bytes',
             ['/^ab/ { n["^ab"]++ } /^[a-c]x/ { n["set"]++ } /^a*$/ { n["a*"]++; m = m "," NR } /^(ab|cd)e?$/ { n["alt"]++ } /^$/ { n["empty"]++ } '
              '/./ { n["."]++ } /[0-9]/ { n["digit"]++; d = d "," NR } /[xyz]/ { n["xyz"]++ } !/[^ -~]/ { n["plain"]++ } $2 ~ /^[0-9]+$/ { n["$2"]++ } $1 !~ /^-/ { n["$1"]++ } '
              'END { print m; print d; c = split("^ab set a* alt empty . digit xyz plain $2 $1", k, " "); for (i = 1; i <= c; i++) print k[i], n[k[i]] + 0 }', '-'], HEADS),
            # The comparisons come first: the BSD awk takes a text for a number once it was used as one.
            ('texts from many places as numbers',
             ['function p(x, y) { print (x < y), (x == y), (x > 5); if (x) n++; print n; print x + 0, -x, x * 1 y } '
              '{ p($1, $2); p($2, $1); p(substr($0, 2), $1); p($1 "", $2); split($0, q); p(q[2], q[1]); $3 = $1; p($3, $2); $1 = $2; p($1, $3); t = $2; sub(/1/, "23", t); p(t, $2); e["k"] = $2; p(e["k"], q[1]); $0 = $2 " " q[1]; p($1, $2) }', '-'],
             b'1 2\n-1 1\n12345678 9\n-1234567 1234567\n123456789 12345678.5\n-0.5 .5\n1. -.\n. -\n1234567890123456789 12345678901234567890\n0.1234567890123456 1.00000000000000001\n'
             b'1e3 1E-2\n12x x12\n+5 5\n007 7\n-0 0\n1.2.3 1.2\n99999999 -99999999\n00000001 000000001\n12:30 12\n'),
            ('replacements with one & and a few bytes around it',
             ['{ s = $0; n = gsub(/[0-9]+/, "<&>", s); print n, s; s = $0; gsub(/[a-c]/, "&-", s); print s; s = $0; gsub(/ab+/, "\\x27&\\x27", s); print s; s = $0; print sub(/[a-z]+$/, "1234567&", s), s; '
              'gsub(/b/, "[&&]", $1); if (NF > 1) gsub(/./, "&1234567", $2); print $1, $2; if (gsub(/^a*/, "(&)")) print; if (gsub(/[0-9][0-9]/, "&\\\\&")) print }', '-'], HEADS + b'12 abc 34ab5\n0123456789012345678901234567890 b\n'),
            ('records that are only counted',
             ['END { print NR, FNR, NF, $0 }', '-', 'NR=5', '-'], b'a b\n' * 1000 + b'\n' * 300 + b'x' * 700 + b' y z\nlast one here' ),
            ('records of another kind that are only counted', ['-v', 'RS=b', 'BEGIN { NR = 10 } END { print NR, FNR, NF; print }'], b'a b\n' * 1000 + b'\n' * 300 + b'x' * 700 + b' y z\nlast one here'),
            ('texts appended to elements, and fields assigned by constant numbers',
             ['function f(p) { a[1] = a[1] "<" p ">"; return p } '
              '{ l[$1] = l[$1] " " $2; l[$1] = l[$1] NR; n[$2, "x"] = n[$2, "x"] $1 $1; a[1] = a[1] $1; a[2] = a[1] $1; f(a[1]); a[1] = a[1] f("q"); if (length(a[1]) > 200) a[1] = "r"; a[k = NR % 2] = a[k = NR % 2] "k"; '
              's[1] = 5; s[1] = s[1] 1.5; s[1] = s[1] (s[1] > 7); s[1] = s[1] (1 in s) (9 in s); s[$1] = s[$1] substr(s[$1], 1, 2) toupper($1); print s[1], (l[$1] < 5), (l["12"] == 122) } '
              '{ x = x substr($0, 1, 1); $1 = $1 + 1; $2 = "[" $2 "]"; print; $5 = "five"; print NF, $0; $0 = "new " $2; $1 = $3 = ""; print NF ":" $0; if (NR % 4 == 0) $300 = "far"; $255 = $255 1; print NF, length($0) } '
              'END { for (i = 1; i < 5; i++) print length(l[i]), l[i]; print l["a"]; print l["12"]; print n["b", "x"], length(a[1]) % 1000, a[2], a[0], length(x), x }', '-'], HEADS),
            ('an element that the subscript of an append creates is there for the rest',
             ['{ b[a[1]] = b[a[1]] "x" (1 in a) length(a); c[a[$1]] = c[a[$1]] $2 ($1 in a) } END { print b[""], c[""], length(a); d[e[2], 1] = d[e[2], 1] (2 in e); print d["", 1] }', '-'], b'k v\nl w\n'),
            ('keys that come again: numbers, texts like numbers, and -1',
             ['{ x[$1]++; print x[$2]--, x[$2], x[$1]; y[$2] = y[$2] $1; if (NR % 7 == 0) delete x[$1]; if (NR % 11 == 0) delete y; print ($2 in x), ($2 in y), length(x), length(y) } END { print x["-1"], x["332;65"], x["12"], x["abcdefgh"], x["abcdefghi"] }', '-'],
             b'-1 332;65\n-1 -1\n332;65 -1\n12 012\n+12 12\nabcdefgh abcdefghi\nabcdefghi abcdefgh\nxbcdefghi abcdefghj\nab ab\n1a 1\n-0 0\n1234567 12345678\n' * 20),
            ('regexes that long texts do not decide early, for few texts and for many',
             ['{ b = b $0 } END { for (i = 0; i < 900; i++) { s = (i % 7 ? "lib/" : "li/") substr(b, 1, i % 71) "x.so" (i % 3 ? "" : ".") i % 5; n += s ~ /lib\\/.*\\.so(\\.[0-9]+)+/; m += s ~ /^lib\\/.*so\\.?[0-3]$/; '
              'l += s ~ /^(lib|bin)\\/.* .*x\\.so[0-9]$/; k += s ~ /b\\/( |[a-w])*x\\.so/; j += s ~ /^[^x]*x.so\\.?4$/; if (i == 20 || i == 899) print n, m, l, k, j } }', '-'], b'some words and more words\nand x again and again and again\n'),
            ('split into arrays again and again, with other uses of them between',
             ['function f(x, i) { return split(x, a, ",") } '
              '{ n = split($0, a, ","); for (i = 1; i in a; i++) printf "%s;", a[i]; print n, length(a), (n in a), (n + 1 in a); split($0, b); print b[1], b[2] + 0, length(b) } '
              'NR % 5 == 1 { a[1] = "own"; a[n + 1] = "more" } NR % 5 == 2 { delete a[1]; b[2]++ } NR % 5 == 3 { a["x"] = $1; delete b } '
              'NR % 5 == 4 { for (j = n; j < n + 9; j++) a[j] = j; n = split(a[1], a, ""); print n, a[1], a[n] } '
              '{ v = a[1]; ' + split_again + '; c = 0; for (i in a) c++; print c; n = split($2, a, "\t"); m[a[1]]++; n = split(a[1], a, ":"); print a[1], n, length(m) } '
              'END { print length(a), length(b); print split("", a), length(a); print split("  p  q ", a, " "), a[1] a[2]; print split("p.q", a, "."), split("p\\\\q", a, "\\\\"), a[2] }', '-'], SPLITS),
            ('++ and -- of elements that are missing, numbers and texts',
             ['{ print x[$1]++, ++x[$1], x[$2]--, --x[$2]; x[$1] = $2; print x[$1]++, x[$1]; x[$1] = $2 ""; print --x[$1], x[$1]; s = s x[$2]-- "" ++x[NR]; if (!seen[$1]++) print "new", $1 } '
              'END { print s, length(x), length(seen); y["a"] = "long text that has a block of its own"; print y["a"]--, y["a"]; print y["b"]++ + y["b"]++, y["b"]; print -y["c"]--, z[y["b"]++]++, z[2], ++z[y["b"]--] }', '-'],
             b'a b\nb a\n1 2\n2 1\n1 1.5\n3 x\n x\n1 1e3\n'),
            ('printf conversions of many numbers',
             ['{ printf "%d|%5d|%-7d|%08d|%.0f|%.1f|%10.2f|%-9.3f|%09.4f|%f|%.8f|%.9f|%+d|% .2f\\n", $1, $1, $1, $1, $1, $1, $1, $1, $1, $1, $1, $1, $1, $1; '
              'printf "%g|%.3g|%12g|%-12.4g|%010g|%.8g|%.10g|%G|%e|%#.3g|%032.8f|%-33.2f|\\n", $1, $1, $1, $1, $1, $1, $1, $1, $1, $1, $1, $1 }', '-'], PRINTED),
            ('the same through sprintf and a format in a variable',
             ['BEGIN { f = "%5d|%-7d|%08d|%.1f|%10.2f|%-9.3f|%09.4f|%.8f|%g|%12g|%-12.4g|%010g" } { print sprintf("<%d|%.2f>", $1, $1) sprintf(f, $1, $1, $1, $1, $1, $1, $1, $1, $1, $1, $1, $1) }', '-'], PRINTED),
            ('numbers printed as OFMT and CONVFMT say',
             ['{ x = $1 + 0; print x, x / 8, -x; y = x / 8 "|" x * 3; print y; $3 = x / 5; print } NR % 9 == 0 { OFMT = "%." NR / 9 "f"; CONVFMT = "%." 10 - NR / 9 "g" } NR % 9 == 4 { OFMT = "%.4e"; CONVFMT = "%.3f" }', '-'], PRINTED),
            ('printf conversions of texts',
             ['{ printf "%5s|%-5s|%.2s|%7.3s|%-7.3s|%s|%32s|%-32s|%33s|%-40.1s\\n", $1, $1, $1, $1, $1, $1, $0, $0, $0, $0; printf "%5s%-5s%d%.1f%s%5d|\\n", $2, m, $1, $1, $3, $2 }', '-'],
             b'a b\nabcdef 12 x\n\n12 7x\nthis-is-a-text-of-more-than-32-bytes and more\n-7.9 y\n'),
            ('printf conversions with short and long texts between them',
             ['{ printf "%s 1234567%s 12345678%s, %s%%%s%% %s%%", $1, $1, $1, $1, $1, $1; printf "\\t%d.%d,%d\\n", $1, $1, $1; printf "%d%d%s%s\\n\\n", $1, $1, $1, $1 }', '-'], b'1\nab\n\n-30\n'),
            ('formatted output of every length up to the end of a buffer',
             ['BEGIN { s = "abcdefghijklmnopqrstuvwxyz0123456789"; for (i = 0; i < 9000; i++) { printf "%5d %s %-9s|%08.3f%s\\n", i, substr(s, 1, i % 37), "ab", i / 7, i % 3 ? "x" : ""; print i / 3, i; printf "%7.2f%-" i % 30 "d|%s\\n", i / 9, i, s }; '
              'printf "%300s|%-400d|%0200.3f|\\n", s, 5, -1.5 }'], None),
            ('keys that share a hash value', ['{ n[$1]++; n[$2] += 10; m[$2] = $1 } ($1 $2) in n { print } END { for (i = 1; i <= split(k, q); i++) print q[i], n[q[i]]; print length(n), length(m) } { k = k $1 " " $2 " " }', '-'],
             # Pairs that are equal in the 32 bits that fawk compares before it looks at the text.
             b'bqnc xlid\nsmfihmg foqebnv\nezgmzqjx dolkgcxi\ncwlneayqz karujpzru\nprefix-auuse prefix-ahgsc\nprefix-aegimwkgx prefix-axvjhqffi\n'
             b'the-same-ptngujvx the-same-unavwmzi\nthe-same-start-awamo the-same-start-lnxpb\nthe-same-start-of-a-long-arnegwle the-same-start-of-a-long-ihrqpfmn\nxlid bqnc\n'),
            ('integral values print as integers', ['BEGIN { print 1e6, 100000 * 100000, 2 ^ 31, 0.1 + 0.2, (1e300 * 10 > 1), -0.5 }'], None),
            ('operator precedence', ['BEGIN { print 2 ^ 3 ^ 2, -2 ^ 2, 1 - 1 - 1, 7 % 4 * 2, 1 " " 2 + 3 }'], None),
            ('increment and compound assignment',
             ['BEGIN { a = 5; print a++ + ++a, a--, --a; a += 2; a -= 1; a *= 3; a /= 2; a %= 7; a ^= 2; print a }'], None),
            ('increment of a field', ['{ $2++; $3 -= 1; print; print $2 * 2 }', '-'], b'a 1 5\nb 2.5 x\n'),

            # Fields
            ('NF assignment', ['{ NF = 2; print; NF = 4; print; $6 = "z"; print; print NF }', '-'], b'a b c d\n'),
            ('assigning $0 splits again', ['{ $0 = "x y z"; print NF, $2; $3 = ""; print; print NF }', '-'], b'a\n'),
            ('fields after an assignment', ['{ $2 = "B"; print $1, $4; print $0; print NF }', '-'], b'a b c d e\n'),
            ('computed field numbers', ['{ i = 1; print $i++, i, $(i + 1), $NF - 1, $(NF - 1) }', '-'], b'3 4 5 6\n'),
            ('FS change applies to the next record', ['{ FS = ":"; print $1 }', '-'], b'a:b c\nd:e f\n'),
            ('tab FS keeps empty fields', ['-F\t', '{ print NF, $2, $3 }', '-'], b'a\t\tb\n\t\t\n x \ty\n'),

            # Arrays
            ('keys of every length',
             ['{ s = ""; for (i = 1; i <= 24; i++) { s = s "k"; c[s] = i } for (i = 1; i <= 24; i++) { t = t "k"; n += c[t]; '
              'delete c[t] } print n, length(c); for (k in c) print "left", k }', '-'], b'x\n'),
            ('numbers and their usual text name one element',
             ['BEGIN { a[1] = "x"; a["01"] = "y"; a[-5] = "z"; print a["1"], a[01], a["01"], a["-5"], a[0.5 + 0.5], ("-05" in a), ("1.0" in a) }'], None),
            ('fields as keys', ['{ c[$1]++ } END { print c[7], c["07"], c[-7], c["-0"], c[0], c["a"] }', '-'],
             b'7\n07\n-7\n7\n-0\n0\na\n-7\n'),
            ('SUBSEP and (i, j) in a', ['BEGIN { a["x", 1] = 5; for (k in a) { split(k, p, SUBSEP); print p[1], p[2] } print (("x", 1) in a), (("x", 2) in a) }'], None),
            # In the first three nothing else says that b is an array, no b[1] and no (1 in b).
            ('length of an array in the text before the first split into it',
             ['NR == 2 { print length(b) } { n = split($0, b) } NR > 2 { print length(b), n } END { print length(b) }', '-'], b'x y\nz\n\nq r s\n'),
            ('length of an array in functions in the text before the first split into it',
             ['function g(a) { return h(a) } function h(a) { return length(a) } NR == 2 { print g(b) } { split($0, b) } END { print g(b), length(b) }', '-'], b'x y\nz\n\nq r s\n'),
            ('length of an array in the text before the function that splits into it',
             ['function g(a) { return length(a) } function f(a) { return split($0, a) } NR == 2 { print g(b) } { print f(b), length(b) }', '-'], b'x y\nz\n\nq r s\n'),
            ('other uses of an array in the text before the first split into it',
             ['NR == 2 { print (1 in b), (9 in b); for (k in b) n++; print n; delete b[1]; print (1 in b); delete b; print length(b) } { split($0, b) } END { print length(b), b[3] }', '-'], b'x y\nz\n\nq r s\n'),
            ('delete a whole array', ['BEGIN { a[1]; a[2]; delete a; print length(a); a[3] = 1; print length(a) }'], None),
            ('string values appended in an array', ['{ s[$1] = s[$1] $2 "," } END { print s["a"]; print s["b"] }', '-'], b'a 1\nb 2\na 3\na 4\n'),

            # String functions
            ('index, match, RSTART, RLENGTH',
             ['BEGIN { print index("foobar", "bar"), index("x", "y"), match("xaab", /a+/), RSTART, RLENGTH, match("x", /q/), RSTART, RLENGTH }'], None),
            ('toupper and tolower', ['BEGIN { print toupper("aBc-9z"), tolower("AbC-9Z") }'], None),
            ('substr edges', ['BEGIN { s = "hello"; print substr(s, 0), substr(s, 0, 2), substr(s, 2, 100), "[" substr(s, 9) "]" }'], None),
            ('split with a regex, blanks and an empty string',
             ['BEGIN { print split("a1b22c", p, /[0-9]+/), p[3]; print split("  x  y ", p), p[1], p[2]; print split("", p), length(p) }'], None),
            ('& and backslash in replacements',
             ['BEGIN { s = "hello"; gsub(/l/, "[&]", s); print s; gsub(/\\[l\\]/, "\\\\&", s); print s; t = "aaa"; print gsub(/x*/, "-", t), t }'], None),
            ('sub on a field rebuilds $0', ['{ n = gsub(/o/, "0", $2); print n, $0; sub(/^a/, "A"); print $1 }', '-'], b'a  foo   b\na bar c\n'),
            ('NR below 0', ['BEGIN { NR = -3 } NR == -2, NR == -1 { print "in", $0 } NR < 0 { a[NR] = $1; s += NR } NR % 2 { print NR, NR "" } NR == 0 { print } END { print NR, FNR, -NR, NR + 1, a[-2], a[-1], s }'], b'a\nb\nc\nd\n'),
            ('FNR and NR turned around', ['{ FNR = -FNR; NR = -NR; print FNR, NR; NR++; print NR }'], b'a\nb\nc\n'),
            ('arrays that grow while others do, with keys of all lengths', ['function key(i) { return substr("abcdefghijklmnopqrstuvwxyz0123456789", 1 + i % 20, 1 + i % 17) i }\nfunction f(n,  a, i) { for (i = 0; i < n; i++) a["k" i] = i; return length(a) }\nBEGIN {\nfor (i = 0; i < 60000; i++) { a[key(i)] = i "v"; if (i % 3 == 0) b[i % 5000, key(i)] = key(i); if (i % 6000 == 0) s += f(3000); if (i % 7 == 0) { c[key(i)]; delete c[key(i - 700)] } }\nfor (i = 0; i < 60000; i++) n += a[key(i)] == i "v"\nfor (k in b) { split(k, p, SUBSEP); m += b[k] == p[2] }\nfor (k in c) h += length(k)\nprint length(a), length(b), length(c), n, m, h, s\n}'], None),
            ('gsub with a longer and a shorter text',
             ['{ gsub(/[0-9]+/, "<number>"); print; gsub(/<number>/, ""); print }', '-'], b'a1b22c333\n12345\nnone\n'),
            ('sub on a record that is put together first, 1', ['{ $1 = "q"; print substr($0, 1, 60), ($1 = "yy"), sub(/y/, "ZZZZ") , $0 }', '-'], b'aaaa bbbbbb cccccc dddddddddddddd eeeeeeeeeeeeeeeee\nxaaa ybbbbb zccccc wddddddddddddd veeeeeeeeeeeeeeee\n' * 3),
            ('sub on a record that is put together first, 2', ['{ $1 = "q"; print substr($0, 3, 60) ($1 = "yy") sub(/y/, "ZZZZ") $0 }', '-'], b'aaaa bbbbbb cccccc dddddddddddddd eeeeeeeeeeeeeeeee\nxaaa ybbbbb zccccc wddddddddddddd veeeeeeeeeeeeeeee\n' * 3),
            ('sub on a record that is put together first, 3', ['{ $1 = "q"; print substr($0, 1, 60), ($1 = "yy"), sub(/y/, "ZZZZ"), sub(/b/, "QQQ"), $0 }', '-'], b'aaaa bbbbbb cccccc dddddddddddddd eeeeeeeeeeeeeeeee\nxaaa ybbbbb zccccc wddddddddddddd veeeeeeeeeeeeeeee\n' * 3),
            ('sub on a record that is put together first, 4', ['{ $1 = "q"; print substr($0, 1, 60), sub(/q/, "RR"), ($1 = "yy"), sub(/y/, "ZZZZ"), $0 }', '-'], b'aaaa bbbbbb cccccc dddddddddddddd eeeeeeeeeeeeeeeee\nxaaa ybbbbb zccccc wddddddddddddd veeeeeeeeeeeeeeee\n' * 3),
            ('sub on a record that is put together first, 5', ['{ $1 = "q"; print substr($0, 1, 60), sub(/q/, "RR"), sub(/R/, "RT"), gsub(/T/, "UU"), $0 }', '-'], b'aaaa bbbbbb cccccc dddddddddddddd eeeeeeeeeeeeeeeee\nxaaa ybbbbb zccccc wddddddddddddd veeeeeeeeeeeeeeee\n' * 3),
            ('sub on a record that is put together first, 6', ['{ $1 = "q"; print $0, sub(/q/, "RR"), ($1 = "yy"), sub(/y/, "ZZZZ"), $0 }', '-'], b'aaaa bbbbbb cccccc dddddddddddddd eeeeeeeeeeeeeeeee\nxaaa ybbbbb zccccc wddddddddddddd veeeeeeeeeeeeeeee\n' * 3),
            ('sub on a record that is put together first, 7', ['{ $1 = "q"; x = substr($0, 1, 60) ($1 = "yy") sub(/y/, "ZZZZ"); print x; print }', '-'], b'aaaa bbbbbb cccccc dddddddddddddd eeeeeeeeeeeeeeeee\nxaaa ybbbbb zccccc wddddddddddddd veeeeeeeeeeeeeeee\n' * 3),
            ('sub on a record that is put together first, 8', ['{ $1 = "q"; print $2, substr($2, 1, 5), ($1 = "yy"), sub(/y/, "ZZZZ"), $3, $0 }', '-'], b'aaaa bbbbbb cccccc dddddddddddddd eeeeeeeeeeeeeeeee\nxaaa ybbbbb zccccc wddddddddddddd veeeeeeeeeeeeeeee\n' * 3),
            ('sub on a record that is put together first, 9', ['{ print substr($0, 1, 60), ($1 = "yy"), sub(/y/, "ZZZZ"), $0 }', '-'], b'aaaa bbbbbb cccccc dddddddddddddd eeeeeeeeeeeeeeeee\nxaaa ybbbbb zccccc wddddddddddddd veeeeeeeeeeeeeeee\n' * 3),
            ('sub on a record that is put together first, 10', ['{ print substr($0, 1, 60), ($1 = "yy"), sub(/y/, "ZZZZ"), ($1 = "ab"), gsub(/b/, "ZZZZ"), $0 }', '-'], b'aaaa bbbbbb cccccc dddddddddddddd eeeeeeeeeeeeeeeee\nxaaa ybbbbb zccccc wddddddddddddd veeeeeeeeeeeeeeee\n' * 3),
            ('sub on a record that is put together first, 11', ['function f(a, b) { sub(/y/, "ZZZZ"); return a b } { $1 = "q"; print f(substr($0, 1, 60), $1 = "yy"), $0 }', '-'], b'aaaa bbbbbb cccccc dddddddddddddd eeeeeeeeeeeeeeeee\nxaaa ybbbbb zccccc wddddddddddddd veeeeeeeeeeeeeeee\n' * 3),
            ('sub on a record that is put together first, 12', ['{ $1 = "q"; $2 = "r"; print sub(/q/, $0), $0; $1 = "y"; print gsub(/y/, $0), $0; $1 = "z"; print gsub(/z/, "[" $0 "]"), $0 }', '-'], b'aaaa bbbbbb cccccc dddddddddddddd eeeeeeeeeeeeeeeee\nxaaa ybbbbb zccccc wddddddddddddd veeeeeeeeeeeeeeee\n' * 3),
            ('sub on a record that is put together first, 13', ['{ $1 = ""; print sub(/^ /, ""), $0, NF, $1; $2 = "k k"; print gsub(/k/, "&&"), $0, NF, $3; $9 = "e"; print sub(/ +e$/, ""), $0, NF }', '-'], b'aaaa bbbbbb cccccc dddddddddddddd eeeeeeeeeeeeeeeee\nxaaa ybbbbb zccccc wddddddddddddd veeeeeeeeeeeeeeee\n' * 3),
            ('gsub on the record without input', ['BEGIN { print gsub(/x/, "y"), NF; print gsub(/^/, "x"), $0; $0 = "a a"; print gsub(/a/, "b"), $1, $0 } END { print gsub(/a/, "c"), $0 }', '-'], b'a b a\n'),
            ('gsub with anchors and classes', ['{ gsub(/^[ \\t]+|[ \\t]+$/, ""); print "[" $0 "]" }', '-'], b'  a b \t\n\t\nx\n'),

            ('match and gsub resume at the failed transition, including across word boundaries',
             ['{ a = b = $0; print match($0, /a+b|c/), RLENGTH; '
              'print gsub(/a+b|c/, "X", a), a; print gsub(/a+b|c/, "<&>", b), b }', '-'],
             b'a' * 130 + b'c\n'),
            ('gsub and sub with internal whitespace runs and trailing matches',
             ['{ s = $0; n = gsub(/^[ \\t]+|[ \\t]+$/, ""); print n, "[" $0 "]"; '
              'n = sub(/[ \\t]+$/, "<&>", s); print n, "[" s "]" }', '-'],
             b'  first' + b' \t' * 640 + b'last\t \nx' + b' ' * 130 + b'y\n' + b'\t' * 95 + b'\n'),
            ('match and gsub must resume at a different alternative inside a failed run',
             ['{ print match($0, /a+b|aaX/), RSTART, RLENGTH; '
              'n = gsub(/a+b|aaX/, "<&>"); print n, $0 }', '-'],
             b'a' * 135 + b'X' + b'a' * 64 + b'X aab\naaaaaaaX\n'),
            ('later start can match an alternative even when a longer branch fails',
             ['{ print match($0, /^[ab]+z|ba+/), RSTART, RLENGTH; '
              'n = gsub(/^[ab]+z|ba+/, "found"); print n, $0 }', '-'],
             b'a' * 129 + b'baabaaaaX\n' + b'a' * 67 + b'baaz\n'),

            # Regular expressions
            ('dynamic regex from a string', ['{ r = "^" $1 "$"; print ("abc" ~ r), $1 ~ "b" }', '-'], b'a.c\nb\nabcd\n'),
            ('interval, alternation, classes', ['/^(ab){2}$|^[[:digit:]]{2,3}$|x\\.y|[^]a-z]$/', '-'], b'abab\nab\n12\n1234\nx.y\nxzy\nA\n]\n'),
            ('regex across a needed literal', ['/lib.*[.]so$/ && !/tmp/ { print NR }', '-'], b'/lib/a.so\n/lib/a.so.1\n/bin/lib\n/tmp/lib/b.so\nlib.so\n'),

            # printf
            ('printf conversions',
             ['BEGIN { printf "%5s|%-5s|%.2s|%c|%c|%d|%i|%o|%x|%X|%u|%e|%G|%%\\n", "ab", "ab", "abc", 65, "hello", -7.9, 3, 8, 255, 255, 7, 12345.678, 0.0001 }'], None),
            ('printf of 0 with precision 0',
             ['BEGIN { printf "[%.d][%5.0d][%.0u][%.0x][%#.0o][%#6.o][%#.3o][%#o]\\n", 0, 0, 0, 0, 0, 0, 0, 0 }'], None),
            ('printf of 0 and 1 with # and a precision',
             ['BEGIN { n = split("%#.0o %#o %#.1o %#x %#.3x %#5.0o %-#5.0o| %#05o %#6o %.0o %.0x %#.0d", f, " "); for (i = 1; i <= n; i++) for (j = 0; j < 9; j += 1 + 6 * (j == 1)) printf "[" f[i] "]\\n", j; printf "%#.0o,%#o,%#.0o,%#.0x,%#o\\n", 0, 0, 1, 1, 1 }'], None),
            ('printf * width and precision', ['BEGIN { printf "%*d|%-*d|%.*f\\n", 6, 42, 6, 42, 2, 3.14159 }'], None),
            ('print with a parenthesised list and >', ['BEGIN { print("a", "b"); print (1 > 2) ? "y" : "n"; print "x" (3 > 2) }'], None),

            # Environment and arguments
            ('ARGV and ARGC', ['BEGIN { for (i = 1; i < ARGC; i++) print i, ARGV[i]; exit }', 'one', 'x=2', '--three'], None),
            ('ARGV changes choose the inputs', ['BEGIN { ARGV[1] = ""; ARGV[2] = "file2.txt" } { print FILENAME, $1 }', 'file1.txt', 'none'], None),
            ('several -f files share functions', ['-f', 'lib.awk', '-f', 'use.awk'], None),
            ('exit code from END', ['END { exit NR }', 'file1.txt'], None),
        ]

        # Input is read in blocks of 64 bytes: put the ends of records and fields at every place in one.
        blocks = {
            'blanks.txt': ''.join(' ' * (i % 3) + 'a' * (i % 71) + ' \t'[i % 2] * (1 + i % 4) + 'b' * (i % 67) + ' 7\n' for i in range(600)),
            'commas.csv': ''.join('a' * (i % 71) + ',' + 'b' * (i % 67) + ',' * (i % 3) + str(i) + '\n' for i in range(600)),
            'texts.txt': ''.join('x' * i + 'lib/longname.so.1.2' + 'y' * (199 - i) + '\n' + 'x' * i + 'lib/longnamf.so.x\n' for i in range(200)),
            # Records of 16 bytes fill the input buffer the same way each time it is used again.
            'same.txt': ''.join('k%07d %06d\n' % (i * 7919 % 1000003, i * 104729 % 1000003) for i in range(40000)),
            'large.txt': ''.join('k%07d %06d\n' % (i * 7919 % 1000003, i * 104729 % 1000003) for i in range(700000)),
            'uneven.txt': ''.join(f'{i} {"y" * (1 + i * 7 % 61)} {i % 1000}\n' for i in range(280000)),
        }
        # What a regex can match at every distance from the start, with beginnings that lead nowhere before it.
        blocks['places.txt'] = ''.join('x' * i + w + 'y' * (130 - i) + '\n' + 'cod' * (i // 3) + 'x' * (i % 3) + w + '\n'
                                       for i in range(131) for w in ('og', 'cat', 'dog', 'cow'))
        for i in (1, 2, 3):
            blocks[f'key{i}.txt'] = f'k{i} {i + 10}\nx y\n'
        for name, text in blocks.items():
            (work / name).write_text(text)
        in_blocks = [
            ('first field', ['{ print $1 }', 'blanks.txt']),
            ('last field', ['{ n[$NF]++ } END { print n[7], NR }', 'blanks.txt']),
            ('all fields', ['{ $1 = $1; print NF, $0 }', 'blanks.txt']),
            ('a field past the last', ['{ print $2, $5 "." }', 'blanks.txt']),
            ('NF in END', ['END { print NF, $0 }', 'blanks.txt']),
            ('commas', ['-F,', '{ print $2, NF; s += $NF } END { print s }', 'commas.csv']),
            ('one byte ends fields and records', ['-F,', 'BEGIN { RS = "," } { print NF, $1 }', 'commas.csv']),
            ('separator changed on the way', ['NR == 50 { FS = "," } NR == 90 { FS = "a" } { print NF, $2 }', 'commas.csv']),
            ('short literal', ['/so.x/ { n++ } END { print n, NR }', 'texts.txt']),
            ('long literal', ['/longname\\.so/ { print NR }', 'texts.txt']),
            ('literal before a pattern', ['/lib\\/.*\\.so(\\.[0-9]+)+/ { print NR, length($0) }', 'texts.txt']),
            *((f'a rare text: {t}', [f'/{t}/ {{ print length($0), $0; n++ }} END {{ print n }}', 'rare.txt']) for t in
              ('needle', 'needle-in', 'needle-in-a-haystack', 'q', 'a-haystack')),
            *((f'a regex at every place: {r}', [f'/{r}/ {{ print NR }}', 'places.txt']) for r in
              ('cat|dog', 'dog|ow', 'co[wd]|o.x|at$', '[cd][ao][tg]', '(cat|dow)y*$', '^x*(cat|dog)', '^(cod)*cat', '^c', '[^x]o[^dw]|xt$', 't$|^d', 'c.*g|w$',
               '[a-cf-hk-mz]ow', '[ad-fh-jl-nq-su-wz]o[^dg]', '[acegikmoqsuwz02468!%+]t', '(x|c)(x|o|a)*(gy|t$)', 'x*w', '.at')),
            ('a regex tried often, then a field', ['/x[^x]|y[^y]/ { n++; if ($1 ~ /g|w$/) m++; if (!($0 ~ /^(x|d)/)) k++ } END { print n, m, k }', 'places.txt']),
            *((f'one byte for another: {r}', [f'{{ n = gsub(/{r}/, "."); print n, $0, NF, $1 }}', 'places.txt']) for r in
              ('o', '[ao]', '[^y]', '[a-ct]', '[acegikmoqsuwz02468!%+]', '.')),
            ('one byte for another in a field', ['-Fo', 'NF > 1 { n = gsub(/[xy]/, "-", $2); m = sub(/[xy]/, "+"); print n, m, $0; print $2, NF }', 'places.txt']),
            ('one byte for a separator', ['{ n = gsub(/[ao]/, " "); print n, NF, $2; gsub(/ /, "x"); print NF, $1 }', 'places.txt']),
            ('literal in a field', ['$1 ~ /name\\.so\\.1/ { print index($0, "lib"), match($0, /so\\.[0-9]/) }', 'texts.txt']),
            ('substitution', ['{ print gsub(/b+/, "<&>"), $0 }', 'blanks.txt']),
            ('substitution in a field', ['{ gsub(/[0-9]+/, "#", $2); print; print $2 }', 'same.txt']),
            ('a key of two arrays', ['{ a[$1]++; b[$1] += $2; c[$2]++; d[$2] = $1 } END { for (k in a) { n++; s += b[k]; if (d[b[k] + 0] == "") m++ } for (k in d) { if (c[k] != 1) e++; t += substr(d[k], 2) * (k % 97) } print n, s, m + 0, e + 0, t }', 'same.txt']),
            # The next key looked up is at the same place of the input buffer as the last one, over several
            # files that start alike, then over one that fills the buffer several times.
            ('a key per file', ['FNR == 1 { a[$1]++ } END { print a["k1"], a["k2"], a["k3"] }', 'key1.txt', 'key2.txt', 'key1.txt', 'key3.txt']),
            ('a number per file', ['FNR == 1 { a[$2]++ } END { print a[11], a[12], a[13] }', 'key1.txt', 'key2.txt', 'key1.txt', 'key3.txt']),
            ('a key per buffer', ['NR % 8192 == 1 { a[$1] = NR } END { for (k in a) t += a[k] * substr(k, 2); print t }', 'same.txt']),
            # Input is read 512 KB at a time after the first 8 MB.
            ('a key per large buffer', ['NR % 32768 == 1 { a[$1] = NR; b[$2]++ } END { for (k in a) t += a[k] * substr(k, 2); for (k in b) u += b[k] * k; print t, u }', 'large.txt']),
            ('records at the ends of large buffers', ['{ n += length($2); s += $1; t += $NF; if (NF != 3) m++ } END { print NR, n, s, t, m, $0 }', 'uneven.txt']),
            ('a rare text in large buffers', ['/8y* 77/ { print $1, NF }', 'uneven.txt']),
            ('a rare literal in large buffers', ['/99 y/ { print $1, NF }', 'uneven.txt']),
            ('gsub in large buffers', ['{ n += gsub(/7/, "seven"); s += length($0); gsub(/y/, "", $2); if ($2 != "") m++; t += length($0) } END { print n, s, m + 0, t, $0 }', 'uneven.txt']),
            ('a number per buffer', ['NR % 8192 == 1 { a[$2] = NR } END { for (k in a) t += a[k] * k; print t }', 'same.txt']),
            ('keys from two inputs', ['{ a[$1]++; if ((getline x < "same.txt") > 0) { split(x, y); b[y[1]]++; if (y[1] != $1 || a[$1] != b[$1]) bad++ } } END { print NR, bad + 0 }', 'same.txt']),
        ]
        cases += [('blocks: ' + label, args, None) for label, args in in_blocks]

        # fawk enlarges its memory as it goes: pass the first sizes of arrays, records, texts and operands.
        (work / 'wide.txt').write_text(','.join(str(i) for i in range(300000)) + '\nx,y\n')
        cases += [
            ('large: numbers as keys', ['BEGIN { for (i = 0; i < 300000; i++) a[i] = i * i; for (i in a) s += a[i]; print s, length(a) }'], None),
            ('large: texts as keys', ['BEGIN { for (i = 0; i < 300000; i++) a["key" i] = "v" i; for (k in a) n += length(a[k]); print n, length(a) }'], None),
            ('large: counts', ['BEGIN { for (i = 0; i < 300000; i++) a[i % 150000]++; for (i in a) s += a[i]; print s, length(a) }'], None),
            ('large: elements made by reading them', ['BEGIN { for (i = 0; i < 300000; i++) if (a[i] == "") n++; print n, length(a) }'], None),
            ('large: split', ['{ n = split($0, a, ","); print n, a[1], a[n] }', 'wide.txt'], None),
            ('large: fields', ['-F,', '{ $2 = "z"; print NF, $NF, length($0); for (i = 1; i <= NF; i++) s += $i; print s }', 'wide.txt'], None),
            ('large: a record from standard input', ['{ n++ } END { print n, length($0), substr($0, 5000000) }'], b'x' * 5000001),
            # macOS takes 1 MiB of arguments, with 8 bytes more for each.
            ('large: operands', ['BEGIN { print ARGC, length(ARGV), ARGV[1], ARGV[30000] }',
                                 *(f'x={i}' for i in range(70000 if os.sysconf('SC_ARG_MAX') > 1 << 20 else 40000))], None),
        ]

        # Numbers of every length, with the point, a sign, or something that is no digit at every place.
        digits = '90817263545362718092'
        numbers = [sign + digits[:n][:p] + mark + digits[:n][p:] for n in range(1, 21) for p in range(n + 1)
                   for mark in ('', '.', 'x', '.0.', 'e-') for sign in ('', '-')]
        # Numbers below the smallest double are among the known cases.
        tiny = [t for t in numbers if 'e-' in t and is_zero(t)]
        (work / 'numbers.txt').write_text('\n'.join(t for t in numbers if t not in tiny) + '\n')
        (work / 'tiny.txt').write_text('\n'.join(tiny) + '\n')
        cases += [
            ('numbers: value', ['{ x = $1 + 0; printf "%.17g %.17g\\n", x, $1 }', 'numbers.txt'], None),
            ('numbers: comparison', ['{ print ($1 > 90817263), ($1 < 90817263), ($1 == $1 + 0), $1 * 2 }', 'numbers.txt'], None),
            ('numbers: missing fields', ['{ s += $2; n += $3 * 2 + 1; print $2 + 0, ($4 > 1), ($5 == 0), 1 - $6 } END { print s, n }', 'numbers.txt'], None),
            ('numbers: an empty field before digits', ['-F', '[.x-]', '{ print $1 / 7, $2 + 0, ($1 > 0), $3 * 2; $4 = $1 + 1; print $4 + $1 }', '-'], b'.9081726\n-9081726\n.90817263545\n..12345678\nx.5.7\n7..1234567.\n'),
            ('numbers: assigned', ['-F.', '{ $2 = $2 * 1.25; $4 = $1 / 7; print; print NF, $2, $3, $4 }', 'numbers.txt'], None),
        ]
        # sub() and gsub() with a short text for a pattern look at 64 bytes at a time.
        (work / 'edits.txt').write_text(''.join('ab' * (i % 70) + '/usr/lib' * (i % 5) + 'x' * (i % 67) + 'aab/' * (i % 3) + '\n' for i in range(400)))
        cases += [
            (f'edits: {f}(/{t}/, "{r}")', [f'{{ n += {f}(/{t}/, "{r}"); print }} END {{ print n }}', 'edits.txt'], None)
            for f in ('sub', 'gsub') for t in ('a', '\\/', 'ab', 'aa', '\\/usr\\/lib', '\\/usr\\/libx', 'x$', 'bab')
            for r in ('', 'Z', '<longer than a word>', '[&]')
        ]
        # They find the places where any other pattern can start in the same way: runs of every length at every
        # place in a block, sets of a few ranges and of many, and matches that need more than their first byte.
        runs = [('ab' * i)[:i % 67] + '4' * n + 'xyz'[i % 3] + ('c-' * n)[:n % 9] + '70' * (i % 4) + '. _B'[i % 5:]
                for i, n in enumerate([*range(1, 12), 56, 57, 63, 64, 65, 66, 120, 127, 128, 129, 200, 300] * 9)]
        (work / 'runs.txt').write_text('\n'.join(runs) + '\n\n4\n' + 'a' * 64 + '\n' + '4' * 64 + '\n')
        texts = ['', '#', '12345678', '123456789', '<&>', '&&', '\\\\&', '-\\\\\\\\&-']
        cases += [
            (f'edits: every text for /{t}/', ['{ ' + ' '.join(f's = $0; n = {f}(/{t}/, "{r}", s); print n, s;' for f in ('sub', 'gsub') for r in texts) + ' }', 'runs.txt'], None)
            for t in ('[0-9]+', '[0-9]', '[^0-9]+', '[^a]', '[a-c]+', '[acxz-]+', '[02468ACEGacegikmoqsuwy_]+', '.', '.+', '[a-c4]+[xy]', 'a[a-z]*', '4+$', '^[ab]+', '^a|b', '(^4|^ab)', '^(a|b)?', '(^a)?b', '[a4x_]+', '[ac4xz7-]', '(ab|70)+', '4x|c-', '7|[0-3]', 'x*', 'b?')
        ]
        cases += [
            ('edits: fields', ['NF { n = gsub(/[0-9]+/, "#", $1); m = sub(/[a-c]/, "<&&&&&&&&&&&&>", $1); print n, m, $1; print; gsub(/#/, "a b", $1); print $1, NF; $0 = $0; print $1, NF; print $2 }', 'runs.txt'], None),
            ('edits: fields that are numbers', ['{ $1 = NR; $2 = "x" NR; gsub(/1/, "", $1); print $1, $2, ($1 < 5); sub(/x/, 0, $2); print ($2 < 5), $2 + 1; $1 = 0; print $1; $1 += 0; print $1 $2 }', 'runs.txt'], None),
            ('edits: a field of the next record', ['{ gsub(/a/, "A", $1); if (NR % 3) getline; print $1; n += gsub(/b/, "BB", $1); print; if (NR % 7 == 0) $1 = "long enough for more than one word" } END { print n, $0 }', 'runs.txt'], None),
            ('edits: two texts of one length', ['{ gsub(/[a-c]/, NR % 2 ? "x" : "y"); r = substr("pqrstuvw", NR % 7 + 1, 2); gsub(/4+/, r); print; gsub(r, "[&]"); print }', 'runs.txt'], None),
            ('edits: a file opened in between', ['{ sub(/4/, "#"); print; if (NR % 9 == 0) { while ((getline l < "key1.txt") > 0) k++; close("key1.txt") } n += gsub(/a/, "e", $1) } END { print n, k, $0 }', 'runs.txt', 'key1.txt', 'runs.txt'], None),
            ('$0 is a text once it is assigned or changed',
             ['{ print ($0 < 5); $0 = "007"; print ($0 < 5), ($1 < 5); $0 = $1; print ($0 < 5), ($0 < 10); $2 = 1; print ($0 < 5); $0 = 7; print ($0 < 10); sub(/7/, "10"); print ($0 < 9), ($1 < 9); $0 = "0"; if ($0) print "t"; $0 = 0; if ($0) print "u" }', '-'], b'4\n007\nx\n'),
        ]
        # split() reuses the tables of the array.
        cases += [
            ('split: longer and shorter', ['{ n = split($0, a, "/"); a["k"] = n; $0 = a[2]; m = split(a[1], a, "b"); print n, m, length(a), a[1], a[m], (n in a), ("k" in a) }', 'edits.txt'], None),
            ('split: elements that change', ['{ split($0, a, ""); for (i = 1; i <= 9; i++) { a[i] = a[i] i a[i + 1]; delete a[i + 5] } print a[1], a[3], a[9], length(a); a[3]++; a[4] = 2.5; print a[3] a[4] }', 'edits.txt'], None),
            ('split: in a function', ['function f(s, t) { split(s, t, "a"); return t[1] t[2] (3 in t) } { print f($0), f($1 "a1a2") }', 'edits.txt'], None),
            ('paragraphs: every length', ['BEGIN { RS = "" } { print NR, NF, length($0), $1 }', 'gaps.txt'], None),
        ]
        (work / 'gaps.txt').write_text(''.join('w' * i + '\n' * (1 + i % 4) for i in range(200)) + 'end\n\n\n')

        cases += [
            ('environment', ['BEGIN { print ENVIRON["LC_ALL"], ENVIRON["PATH"], ("PATH" in ENVIRON), ("no such name" in ENVIRON), length(ENVIRON["no such name"]) }'], None),
            ('srand: the time is the seed', ['BEGIN { srand(); t = srand(7); print (t > 1700000000), srand() }'], None),
        ]

        # Values, texts without a byte, and programs and expressions with many parts.
        cases += [
            ('an assignment to a field as a value',
             ['{ x = ($1 = $1) ($2 = $1); print x, $0; y = $1; $1 = "q"; print y, length($2 = $1 "z"), $0; print ($0 = $2), $0, NF }', '-'], b'b x\n b\n\n0 1\nlonger text here\n'),
            ('texts without a byte',
             ['BEGIN { print match(x, /a*/), RSTART, RLENGTH, (x ~ /^$/), (substr("abc", 9) ~ /abc/), index(x, "a"), split(x, p, /b/), gsub(/x*/, "-", y), y; $0 = "a"; $3 = ""; print ($2 ~ /a/), ($3 ~ /^$/), NF }'], None),
            ('long negative integers as keys', ['BEGIN { a[-1234567890123456] = 1; a["-1234567890123456"]++; a["-0123"]; a[-123]; for (k in a) n++; print n, a[-1234567890123456] }'], None),
            ('numbers of hundreds of digits', ['{ printf "%.9g %d %.9g\\n", $1, ($1 > 1), $2 }', '-'],
             b'0.%s1 1%s\n%s.5 .%s\n%s 0%s7\n' % (b'0' * 140, b'0' * 300, b'0' * 200, b'9' * 300, b'1' * 129, b'0' * 257)),
            ('large: a program with many statements', ['BEGIN {' + ''.join(f' x{i % 90} += {i};\n' for i in range(6000)) + ' print x0, x89 }'], None),
            ('large: an expression with many parts', ['BEGIN { print ' + ' + '.join(str(i) for i in range(1500)) + '; print length(' + ' '.join(f'"s{i}"' for i in range(1500)) + ') }'], None),
            ('large: parentheses', ['BEGIN { print ' + '(' * 60 + '7' + ' + 1)' * 60 + ' }'], None),
            ('large: else if', ['BEGIN { v = 700; ' + ''.join(f'if (v == {i}) print "is", {i}; else ' for i in range(900)) + 'print "none" }'], None),
            ('large: a long text to match', ['BEGIN { t = "%s"; print ("x" t "y" ~ /%s/), match("ab" t, /b%s$/), RLENGTH }' % (('abc' * 900,) * 3)], None),
            ('large: alternatives', ['/^(' + '|'.join(f'w{i}' for i in range(700)) + ')$/ { n++ } END { print n, NR }', '-'], ''.join(f'w{i}\n' for i in range(0, 1400, 7)).encode()),
        ]

        # Powers and trigonometry are computed in fawk itself.
        maths = 'BEGIN { for (i = -9; i <= 9; i++) print 2 ^ i, i ^ 3, (i / 4) ^ 5, sin(i / 2), cos(i / 2), atan2(i, 3), exp(i), log(i + 10) }'
        cases.append(('maths', [maths], None))
        cases.extend(direct_cases())

        # Cases that an awk some host still ships gets wrong, too slowly, or not at all: the output is written
        # down here. GNU awk has none of these faults, so where it is the host's awk it has to agree.
        last = blocks['same.txt'].split('\n')[-2].split()[0]
        known = [
            ('read and replace the array in a single concatenation',
             ['function f(x) { return split(x, a, ",") } { v = a[1]; print f($0), a[1] split($0, a, ","), a[2] v }', '-'],
             b'ab,c\nx,y,z\n,foo\n', '2 ab2 c\n3 x3 yab\n2 2 foox\n'),
            # The awk of macOS (20200816) goes back to the record as it was read when END starts.
            ('blocks: gsub on a field and the record at the end',
             ['{ gsub(/[0-9]+/, "#", $2) } END { print; print NF, $1, $2 }', 'same.txt'], None, f'{last} #\n2 {last} #\n'),
            # There a text that a program has once used as a number compares as one from then on.
            ('edits: a text used as a number stays a text', ['{ sub(/x/, 0, $2); print $2 + 1, ($2 < 5); s = "05"; print s + 1, (s < 5) }', '-'], b'4 x4\n5 x5\n9 x9\n',
             '5 1\n6 1\n6 1\n6 1\n10 1\n6 1\n'),
            # It also copies the whole text for each piece appended, and recurses on the C stack.
            ('large: text', ['BEGIN { for (i = 0; i < 500000; i++) s = s "xy"; t = s s s; print length(t), index(t, "yy"), toupper(substr(t, 1500000, 4)) }'], None,
             '3000000 0 YXYX\n'),
            ('large: recursion', ['function d(n) { return n == 0 ? 0 : 1 + d(n - 1) } BEGIN { print d(50000) }'], None, '50000\n'),
            # Later versions of it, and mawk, take these for texts.
            ('numbers: below the smallest', ['{ x = $1 + 0; printf "%.17g %.17g\\n", x, $1; print ($1 > 9), ($1 < 9), ($1 == x), $1 * 2 }', 'tiny.txt'], None,
             ''.join('0 %s\n0 1 1 0\n' % ('-0' if t[0] == '-' else '0') for t in tiny)),
            # "*" at the start of an expression, or after an anchor, is a character.
            ('a star after an anchor', ['{ print ($0 ~ /^*a/), ($0 ~ /x|^*b/), sub(/^*/, "+"), $0 }', '-'], b'*a\na\n*b\nb\n',
             '1 0 1 +a\n0 0 0 a\n0 1 1 +b\n0 0 0 b\n'),
            ('a number before the point is reached', ['{ printf "%d|%5d|%+d|%i\\n", $1, $1, $1, $1 }', '-'], b'-0.5\n0.5\n-1.5\n', '0|    0|+0|0\n0|    0|+0|0\n-1|   -1|-1|-1\n'),
        ]
        gnu = run_tool(ref_awk, ['--version'], work, env).stdout.startswith(b'GNU Awk')
        # POSIX leaves traversal order open. Compare both keys and values
        # byte-for-byte, including collisions on both sides of table growth.
        if sys.platform == 'darwin' or gnu:
            cases += [
                ('array order: mixed keys, repeats, delete and reinsert',
                 ['{ a[$0]++ } END { delete a["foo"]; a["foo"]++; for (k in a) print k, a[k] }'],
                 '22\n2\nfoo\nAa\nBB\nAa\n0\n01\n-17\n\né\n東京\n'.encode()),
                ('array order: empty and split arrays',
                 ['BEGIN { for (k in a) print k; split("a:b:c:d:e:f", a, ":"); for (k in a) print k, a[k] }'], None),
                ('array order: nested loops',
                 ['BEGIN { a["z"]; a["b"]; a["a"]; b["foo"]; b["test"]; for (k in a) for (j in b) print k, j }'], None),
                ('array order: delete across a growth threshold',
                 ['BEGIN { for (i=1; i<=102; i++) a[i]++; delete a[1]; delete a[9]; for (k in a) print k }'], None),
                ('array order: interleaved growth and compaction',
                 ['BEGIN { for (i=1; i<=2000; i++) { a[i]=i; if (i%3 == 0) delete a[i/3] } for (k in a) print k }'], None),
                ('array order: split reuses its storage',
                 ['{ split($0,a); for (k in a) print k, a[k] }', '-'],
                 b''.join(b'a ' * n + b'b\n' for n in (440, 94, 138, 110, 7))),
            ]
            for n in (100, 101, 400, 401, 1601, 6401):
                cases.append((f'array order: {n} keys',
                              [f'BEGIN {{ for (i=0; i<{n}; i++) a["key:" i]=i; for (k in a) print k, a[k] }}'], None))
        if gnu:
            for n in (38, 39, 380, 381, 3062, 3063):
                cases.append((f'GNU array order: {n} keys',
                              [f'BEGIN {{ for (i=0; i<{n}; i++) a["key:" i]=i; for (k in a) print k, a[k] }}'], None))
            cases += [
                ('GNU array order: delete after growth and insert again',
                 ['BEGIN { for (i=1; i<=39; i++) a["k" i]=i; delete a["k2"]; delete a["k3"]; a["k5"]++; for (i in a) print i,a[i] }'], None),
                ('GNU array order: text table with integer spellings',
                 ['{ a[$1] += NR } END { for (i in a) print i,a[i] }', '-'], b'leaf\n-4\n7\n0\n+1\n07\nleaf\n-4\n'),
                ('GNU array order: signed hash collisions',
                 ['BEGIN { for (i=-47; i<=47; i++) a[i]=i*i; a["name"]=5; for (k in a) print k,a[k] }'], None),
                ('GNU array order: sparse integer pages and negatives',
                 ['BEGIN { a[745001]=10; a[854489]=20; a[-3710]=30; a[503]=40; for (k in a) print k,a[k] }'], None),
                ('GNU array order: first integer removed, signed key after text',
                 ['BEGIN { a[4]=1; a["leaf"]=2; a[8]=3; delete a[4]; a[-7]=4; for (k in a) print k,a[k] }'], None),
                ('GNU array order: mixed keys after secondary table grows',
                 ['BEGIN { a[3]=22; for(i=0;i<39;i++) a["k" i]=i; delete a["k1"]; delete a["k2"]; for(k in a) print k,a[k] }'], None),
                ('GNU fractional NF after a field read',
                 ['-F', '|', '{ if (NR==1) NF=NF/2; print $1,NF,$0 }', '-'], b'a|b|c\nx\ny\nz|w\n'),
                ('GNU fractional NF on empty records',
                 ['-F', '|', '{ if (NR==1) NF=NF/2; print $1,NF,$0 }', '-'], b'a\n\n\nz\n'),
                ('GNU partial field read after getline must refresh NF',
                 ['-F', ',', '$2 ~ /1/ { NF=2.5; if ((getline)>0) print $1,NF }', '-'], b'b,1e3,c,d,e\n12,word\n'),
                ('GNU text array resets after its last key is deleted',
                 ['BEGIN { a[2]=99; for(i=0;i<39;i++) a["k" i]=i; for(i=0;i<39;i++) delete a["k" i]; a["a"]=1; a["z"]=2; a["leaf"]=3; for(k in a) print k,a[k] }'], None),
                ('GNU fractional NF before a field read',
                 ['-F', '|', '{ if (NR==1) NF=NF/2; print NF,$1,$0 }', '-'], b'a\n\n\nz\n'),
            ]

        def check(label, args, stdin_data, code, out):
            """Runs the candidate; code and out are what it should do."""
            cand = run_tool(candidate, args, work, env, stdin_data)
            shown = [a if len(a) < 400 else a[:400] + '...' for a in args[:8]]
            if cand.returncode != code:
                failures.append(f'{label}: exit code mismatch (expected {code}, got {cand.returncode})\nargs={shown!r}\nstderr={cand.stderr[:200]!r}')
            elif cand.stderr:
                failures.append(f'{label}: unexpected stderr {cand.stderr[:200]!r}\nargs={shown!r}')
            elif cand.stdout != out:
                at = next((i for i, (a, b) in enumerate(zip(out, cand.stdout)) if a != b), min(len(out), len(cand.stdout)))
                lo = max(0, at - 60)
                failures.append(f'{label}: stdout mismatch at byte {at}\nargs={shown!r}\nexpected={out[lo:at + 200]!r}\ngot     ={cand.stdout[lo:at + 200]!r}')

        for label, args, stdin_data in cases:
            ref = run_tool(ref_awk, args, work, env, stdin_data)
            if ref.stderr:
                failures.append(f'{label}: the reference awk complains: {ref.stderr[:200]!r}')
            else:
                check(label, args, stdin_data, ref.returncode, ref.stdout)
        for label, args, stdin_data, out in known:
            if gnu and (ref := run_tool(ref_awk, args, work, env, stdin_data)).stdout != out.encode():
                failures.append(f'{label}: GNU awk prints {ref.stdout[:200]!r}, not {out[:200]!r}')
            check(label, args, stdin_data, 0, out.encode())

        # Python knows all digits, as GNU awk does; the BSD awk stops at a few thousand and mawk ends with a signal.
        three = '%.5000f|%5000.4500f|%.4001e|%-6000.5000E|%08000.2000f|%.5000d|%.5000x|%#.5000g|%.5000g|%#.1200G|%#.1200g'
        for label, args, out in [
            ('printf with more digits than a number has', [f'BEGIN {{ printf "{three}", 1, 1 / 3, 1 / 3, 1e300, -1.5, 7, 255, 1 / 3, 1 / 3, 1e-300, 0 }}'],
             three % (1, 1 / 3, 1 / 3, 1e300, -1.5, 7, 255, 1 / 3, 1 / 3, 1e-300, 0)),
            ('printf with as many digits as the smallest number has, and more', ['BEGIN { for (i = 1073; i < 1103; i++) printf "%.*f|%.*e|%#.*g\\n", i, 5e-324, i, 5e-324, i, -5e-324 }'],
             ''.join('%.*f|%.*e|%#.*g\n' % (i, 5e-324, i, 5e-324, i, -5e-324) for i in range(1073, 1103))),
            ('printf %a with many digits', ['BEGIN { printf "%.5000a|%.1101A|%.1100a", 1 / 3, 3, 2 ^ 70 }'],
             '0x1.' + '5' * 13 + '0' * 4987 + 'p-2|0X1.8' + '0' * 1100 + 'P+1|0x1.' + '0' * 1100 + 'p+70'),
            ('printf of 200000 bytes', ['BEGIN { printf "%200000d", 1; printf "%.200000f\\n", 1; x = sprintf("%.3000000f|%-3000000.2000000e|", 1, 1.5); print length(x), substr(x, 5000000, 10); printf "%.5000000000s|%.*s", "abc", 2 ^ 40, "def" }'],
             '%200000d%.200000f\n' % (1, 1) + '6000004 000000e+00\nabc|def'),
        ]:
            extra += 1
            check(label, args, None, 0, out.encode())

        # C, the BSD awk and mawk agree on the first two; GNU awk 5.2.1 prints "0" and "001".
        for label, args, out in [
            ('printf %#.0x of 0', ['BEGIN { printf "[%#.0x][%#.0X][%#.0x][%#.0X]\\n", 0, 0, 1, 1 }'], '[][][0x1][0X1]\n'),
            ('printf %#o where the precision has put a 0', ['BEGIN { printf "[%#.2o][%#.2o][%#5.3o][%#.2o]\\n", 0, 1, 1, 9 }'], '[00][01][  001][011]\n'),
            # POSIX, GNU awk and mawk; the BSD awk converts such a field as OFMT says.
            ('a number assigned to a field, printed alone and in a concatenation',
             ['BEGIN { CONVFMT = "%.2g"; OFMT = "%.3f"; $1 = 3.14159; print $1; print $1 "", $1; print "<" $1 ">" $1; printf "%s %d\\n", $1, $1 }'],
             '3.142\n3.1 3.142\n<3.1>3.1\n3.1 3\n'),
            # The others stop at the largest integer that C has.
            ('printf %d of large numbers', ['BEGIN { printf "%d %d %s\\n", 1e19, -1e22, 2 ^ 70 }'], '10000000000000000000 -10000000000000000000000 1180591620717411303424\n'),
        ]:
            extra += 1
            check(label, args, None, 0, out.encode())

        (work / 'colon.txt').write_text('a:b:c\nd:e:f\n')
        (work / 'second.awk').write_text('BEGIN { FS = ":" }\n{ print $3 }')
        for label, args, stdin_data, code, out, *others in AS_GNU:
            extra += 1
            for awk in [ref_awk] * gnu + [candidate]:
                r = run_tool(awk, args, work, env, stdin_data)
                right = r.stdout == out.encode() or awk == ref_awk and r.stdout in [x.encode() for x in others]
                if (r.returncode, bool(r.stderr)) != (code, code != 0 and code != 3) or not right:
                    failures.append(f'as GNU awk: {label}: {args!r}\n  expected {code}, {out!r}\n  {awk} gives {r.returncode}, {r.stdout!r:.300}, {r.stderr!r:.200}')

        for label, ok in streams(candidate, as_bsd, work, env):
            extra += 1
            if not ok:
                failures.append(f'streams: {label}')

        for label, ok in commands(candidate, ref_awk, gnu, work, env):
            extra += 1
            if not ok:
                failures.append(f'commands: {label}')
        for label, ok in sides(candidate, as_bsd, ref_awk, gnu, work, env):
            extra += 1
            if not ok:
                failures.append(label)
        for label, ok in fire_code(candidate, work, env):
            extra += 1
            if not ok:
                failures.append(f'Fire Code: {label}')

        for label, ok in characters(candidate, ref_awk, gnu, work, env):
            extra += 1
            if not ok:
                failures.append(f'characters: {label}')

        for label, ok in memory(candidate, work, env):
            extra += 1
            if not ok:
                failures.append(f'memory: {label}')

        for label, ok in nesting(candidate, work, env):
            extra += 1
            if not ok:
                failures.append(f'nesting: {label}')

        for label, ok in filling(candidate, work, env):
            extra += 1
            if not ok:
                failures.append(f'filling: {label}')

        # A distant assignment may leave millions of empty fields. Verify the
        # large limits with explicit output so the reference need not allocate
        # a full table for a hundred million fields.
        for label, program, data, expected in [
            ('sparse assignment and readback',
             'BEGIN { $100000000 = "x"; $90000000 = "y"; print NF, $NF, $90000000, length($(NF-1)); '
             'NF = 99999999; NF++; print NF, length($NF), $90000000; NF = 0; print NF, length($0) }',
             b'', b'100000000 x y 0\n100000000 0 y\n0 0\n'),
            ('large NF and field assignment beyond the former limit',
             'BEGIN { NF = 16777217; $16777217 = "x"; $3 = "a"; print NF, $3, $NF; $0 = "hi there"; print NF, $NF }',
             b'', b'16777217 a x\n2 there\n'),
            ('sparse fields and multi-byte separators',
             'BEGIN { OFS = "::"; $65536 = "x"; $3 = "q"; printf "%d %s %s\\n", length($0), substr($0,1,7), substr($0,length($0)-2); '
             'NF = 3; print $0; NF = 7; print $0 }',
             b'', b'131072 ::::q:: ::x\n::::q\n::::q::::::::\n'),
            ('sparse fields across records',
             '{ print NF, $1; $70000 = $1; $1 = "r"; $5 = 3; $5++; print NF, $1, $5, $NF, length($0) }',
             b'aa b\nc d\n', b'2 aa\n70000 r 4 aa 70004\n2 c\n70000 r 4 c 70003\n'),
            ('a gap with no separator',
             'BEGIN { OFS = ""; $70000 = "a"; $65536 = "b"; $3 = 2; print $0; $65536 = "q"; print $0; NF = 0; print NF }',
             b'', b'2ba\n2qa\n0\n'),
        ]:
            extra += 1
            check(label, [program], data, 0, expected)

        for name, args in [('asort', 'a'), ('asorti', 'a, b'), ('strftime', '"%Y", 0')]:
            extra += 1
            r = run_tool(candidate, ['BEGIN { a["k"] = 1; print ' + name + '(' + args + ') }'], work, env)
            if r.returncode != 2 or r.stdout or name.encode() not in r.stderr:
                failures.append(f'undefined function {name}: {r.returncode} {r.stdout[:100]!r} {r.stderr[:200]!r}')

        # What there is no room for is told, not cut.
        limits = [('a width of 1 GiB', ['BEGIN { printf "%1073741824d", 1 }']), ('a width beyond all numbers', ['BEGIN { printf "%99999999999999999999999d", 1 }']),
                  ('a width of 2 ^ 40 as an argument', ['BEGIN { x = sprintf("%-*d", -2 ^ 40, 1) }']), ('a precision of 5e9', ['BEGIN { printf "%.5000000000f", 1 }']),
                  ('a number of fields beyond the largest', ['{ NF = 1073741824; print NF }']), ('a field beyond the largest', ['{ $1073741824 = "x"; print NF }']), ('a long CONVFMT', ['BEGIN { CONVFMT = "%.4001f" }']), ('a long OFMT', ['-v', 'OFMT=%4001d', 'BEGIN { print 1.5 }']), ('a long text in OFMT', ['BEGIN { OFMT = sprintf("%400s%%.2f", "") }'])]
        if large:  # Texts of 1 GiB or more, of which all have to be told of; the first is just short enough.
            LIMIT = 300
            half = 'BEGIN { x = sprintf("%536870912s", "a"); y = sprintf("%536870911s", "b"); $0 = "a b c"; '
            for label, program in [('concatenation', 'z = x x; print length(z)'), ('sprintf', 'print length(sprintf("%s%s", x, x))'), ('sub', 'sub(/$/, x, x); print length(x)'),
                                   ('sub in a field', '$1 = x; sub(/$/, x, $1); print length($1)'), ('sub in the record', '$0 = x; sub(/$/, x); print length($0)'),
                                   ('fields', '$1 = x; $2 = x; print length($0)'), ('gsub', '$0 = "aa"; gsub(/a/, x); print length($0)')]:
                limits.append((f'a text of 1 GiB by {program}', [half + program + ' }']))
            limits.append(('a record of 1 GiB', ['BEGIN { RS = "a"; "head -c 1100000000 /dev/zero" | getline; print length($0) }']))
            extra += 1
            r = run_tool(candidate, [half + 'z = x y; print length(z), substr(z, 1073741823) }'], work, env)
            if (r.returncode, r.stdout) != (0, b'1073741823 b\n'):
                failures.append(f'a text of 1 GiB - 1: {r.returncode} {r.stdout[:200]!r} {r.stderr[:200]!r}')
        for label, args in limits:
            extra += 1
            r = run_tool(candidate, args, work, env, b'a\n')
            if r.returncode != 2 or r.stdout or not r.stderr:
                failures.append(f'{label}: expected status 2 and a message, got {r.returncode} {r.stdout[:200]!r} {r.stderr[:200]!r}')

        # A call of a function that there is none of stops the program there, and its message names it; an argument may be an array.
        for label, program, out in [('called', 'BEGIN { print "a"; print gensub(/a/, "b", "g", "a") }', b'a\n'), ('with an array', 'BEGIN { x[1] = 2; print x[1]; gensub(x, x) }', b'2\n'),
                                    ('not called', 'BEGIN { if (0) gensub(x, y); x[1] = 2; y = 3; print x[1], y }', b'2 3\n'), ('with a function', 'function f(a) { return a[1] + gensub(a) } BEGIN { x[1] = 2; print x[1]; f(x) }', b'2\n')]:
            extra += 1
            r = run_tool(candidate, [program], work, env)
            if (r.returncode, r.stdout, b'function gensub not defined' in r.stderr) != ((0, out, False) if label == 'not called' else (2, out, True)):
                failures.append(f'a function that there is none of, {label}: got {r.returncode} {r.stdout[:200]!r} {r.stderr[:200]!r}')

        error_cases = [
            ('syntax error', ['{ print $'], None),
            ('missing program file', ['-f', 'no_such_prog.awk'], None),
            ('missing input file', ['{print}', 'no_such_input.txt'], None),
            ('invalid -v assignment', ['-v', 'bad_no_equals', '{print}'], b'x\n'),
            ('missing program', ['-F', ','], None),
        ]
        for label, args, stdin_data in error_cases:
            ref = run_tool(ref_awk, args, work, env, stdin_data)
            cand = run_tool(candidate, args, work, env, stdin_data)
            if ref.returncode <= 0 or cand.returncode <= 0:
                failures.append(f'{label}: expected rc > 0, got ref={ref.returncode}, cand={cand.returncode}')
            elif not cand.stderr:
                failures.append(f'{label}: expected non-empty stderr on error')
            elif cand.stdout:
                failures.append(f'{label}: expected empty stdout on error, got {cand.stdout[:200]!r}')

    total = len(cases) + len(known) + len(error_cases) + extra
    for text in failures:
        print('FAILED', text)
    print(f'test_fawk: {total - len(failures)}/{total} checks passed for {candidate}')
    if failures:
        raise SystemExit(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('candidate', help='Path or name of candidate awk/fawk binary')
    parser.add_argument('--reference', help="awk to compare with instead of the host's")
    parser.add_argument('--as-bsd', action='store_true', default=sys.platform == 'darwin', help='the candidate does as the awk of the BSDs, like a fawk for macOS')
    parser.add_argument('--large', action='store_true', help='also texts of 1 GiB, which take up to 12 GB of memory')
    args = parser.parse_args()
    run_suite(resolve_bin(args.candidate), resolve_bin(args.reference) if args.reference else find_ref_awk(), args.large, args.as_bsd)


if __name__ == '__main__':
    main()
