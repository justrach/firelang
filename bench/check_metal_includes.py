#!/usr/bin/env python3
"""Check how Metal.loadLib expands quoted includes. This only uses the CPU.

Random trees of files go through the C preprocessor twice: as they are, and after runtime/sys_metal_src.m has
turned them into one text. The tokens have to be the same. Every token carries __LINE__ and __FILE__, so this
covers the #line directives too. A list of single cases covers what the loader refuses.
"""
import os
import platform
import random
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TREES = 400

HARNESS = r'''
#include "sys_metal_internal.h"
#include <stdarg.h>
#include <stdio.h>
void fire_metal_set_errf(const char *fmt, ...) { va_list ap; va_start(ap, fmt); vfprintf(stderr, fmt, ap); va_end(ap); }
int main(int argc, char **argv) {
    @autoreleasepool {
        NSString *path = [NSString stringWithUTF8String:argv[argc - 1]];
        NSString *text = [NSString stringWithContentsOfFile:path encoding:NSUTF8StringEncoding error:nil];
        NSData *out = [fire_metal_expand_includes(path, text) dataUsingEncoding:NSUTF8StringEncoding];
        fwrite(out.bytes, 1, out.length, stdout);
        return out ? 0 : 1;
    }
}
'''

OUTSIDE = 'it is outside the directory of the loaded file'
ONE_MIB = ('x' * 1023 + '\n') * 1024

# Files, where a Path is a symbolic link, and the errors that the compiler gets to see.
CASES = {
    'absolute path': ({'main': '#include "/etc/hosts"\n'}, [f'main:1 Cannot include "/etc/hosts": {OUTSIDE}']),
    'parent directory': ({'main': '\n#include "a/../../out"\n', 'a/x': ''}, [f'main:2 Cannot include "a/../../out": {OUTSIDE}']),
    'link to the outside': ({'main': '#include "link"\n', 'link': Path('../out')}, [f'main:1 Cannot include "link": {OUTSIDE}']),
    'link inside': ({'main': '#include "a/link"\n#include "b"\n', 'a/link': Path('../b'), 'b': '#pragma once\nok\n'}, []),
    'missing file': ({'main': '\n\n#include "none"\n'}, ["main:3 'none' file not found"]),
    'directory': ({'main': '#include "a"\n', 'a/x': ''}, ["main:1 'a' file not found"]),
    'cycle': ({'main': '#include "a/b"\n', 'a/b': '#pragma once\n#include "../c"\n', 'c': '#include "a/b"\n'},
              ['a/../c:1 Cannot include "a/b": include cycle']),
    'includes itself': ({'main': '#pragma once\n#include "main"\n'}, ['main:2 Cannot include "main": include cycle']),
    'skipped by an #if': ({'main': '#if 0\n#include "main"\n#include "/etc/hosts"\n#include "none"\n#endif\n'}, []),
    '32 deep': ({'main': '#include "1"\n', **{str(k): f'#include "{k + 1}"\n' for k in range(1, 32)}, '32': ''}, []),
    '33 deep': ({'main': '#include "1"\n', **{str(k): f'#include "{k + 1}"\n' for k in range(1, 33)}, '33': ''},
                ['32:1 Cannot include "33": includes are nested more than 32 deep']),
    'too large': ({'main': '#include "big"\n' * 17, 'big': ONE_MIB},
                  [f'main:{k} Cannot include "big": the source is larger than 16 MiB' for k in (16, 17)]),
    'too large with what follows': ({'main': '#include "big"\n' + ONE_MIB * 9, 'big': ONE_MIB * 8},
                                    ['main:1 Cannot include "big": the source is larger than 16 MiB']),
    'large but once': ({'main': '#include "big"\n' * 17, 'big': '#pragma once\n' + ONE_MIB}, []),
    'large but guarded': ({'main': '#include "big"\n' * 17, 'big': '#ifndef B\n#define B\n' + ONE_MIB + '#endif\n'}, []),
    'not text': ({'main': '#include "a"\n', 'a': b'\xff\xfe'}, ['main:1 Cannot include "a": it is not UTF-8 text']),
    'open comment': ({'main': '#include "a"\nlost\n/* */\n', 'a': 'x\n/* open\n'}, ['a:3 The file ends inside a comment']),
    'ends in a directive': ({'main': '#if 0\n#include "a"\n#endif\n#include "b"', 'b': '#if'},
                            ['b:1 expected value in expression', 'b:1 unterminated conditional directive']),
    'joined last line': ({'main': '#include "a"\nkept __LINE__\n', 'a': '#pragma once\n#define A 1 \\'}, []),
    'setting with a default': ({'main': '#define A 2\n#include "a"\n#include "b"\n', 'a': '#ifndef A\n#define A 1\n#include "b"\n#endif\n',
                                'b': '#pragma once\nb __LINE__\n'}, []),
}


def block(rnd, i, files, settings, depth=0):
    """Random lines of file i, which only includes files with a higher number."""
    lines = []

    def token(word='t'):
        lines.append(f'{word}{i}_{len(lines)} __LINE__ __FILE__')

    def include(before='', after='', mark='#include'):
        if i + 1 == len(files):
            return token()
        target = files[rnd.randrange(i + 1, len(files))]
        lines.append(f'{before}{mark} "{os.path.relpath(target, os.path.dirname(files[i]) or ".")}"{after}')

    def macro():
        lines.append(f'{rnd.choice(["#define", "#undef"])} M{rnd.randrange(3)}')

    def setting():
        lines.extend(f'#undef G{k}\n#define G{k} 5' for k in settings[:1])

    def comment():
        lines.append(rnd.choice(['/* off', 'code __LINE__ /* off']))
        include()
        lines.append('#if 1\n back */ on __LINE__')

    def joined():
        lines.append(rnd.choice(['#define J 1 \\', '// \\']))
        include()

    def string():
        lines.append(rnd.choice(['"/* text"', '"a // b"', r'"\" /*"', r'"\\" /* c */', '4 / 2 * 3']) + ' __LINE__')

    def condition():
        m = rnd.randrange(3)
        lines.append(rnd.choice(['#if 0', '#if 1', f'#ifdef M{m}', f' # ifndef M{m} // c', f'#if defined(M{m}) \\\n && 1']))
        lines.extend(block(rnd, i, files, settings, depth + 1))
        if rnd.random() < .5:
            lines.append(rnd.choice(['#else', '#elif 1', f'#elif defined(M{m})', f'#elifdef M{m}', f'#elifndef M{m}']))
            lines.extend(block(rnd, i, files, settings, depth + 1))
        lines.append(rnd.choice(['#endif', '#endif /* two\n lines */']))

    def odd_include():
        include(rnd.choice(['', '  ', '/* two\n lines */ ']), rnd.choice(['', ' // c', ' /* two\n lines */']),
                rnd.choice(['# include', '#/* c */include/* c */']))

    parts = [token, token, include, include, odd_include, macro, setting, comment, joined, string]
    for _ in range(rnd.randrange(2, 8)):
        rnd.choice(parts + [condition, condition] if depth < 2 else parts)()
    return lines


def random_tree(seed):
    rnd = random.Random(seed)
    files = ['main'] + [os.path.join(rnd.choice(['', 'a', 'a/b', 'c']), f'f{k}') for k in range(1, rnd.randrange(3, 8))]
    settings = [k for k in range(1, len(files)) if rnd.random() < .25]
    tree = {}
    for i, name in enumerate(files):
        lines = block(rnd, i, files, settings)
        kind = rnd.choice(['once', 'guard', 'guard', 'plain']) if i else 'plain'
        if kind == 'once':
            lines = rnd.choice([[], ['// c'], ['/* two\n lines */']]) + ['#pragma once'] + lines
        elif kind == 'guard' or i in settings:
            lines = [f'#ifndef G{i}', f'#define G{i}' + (' 1' if i in settings else '')] + lines
            lines += rnd.choice([[], [], ['#else\nelse __LINE__']]) + ['#endif']
            lines += rnd.choice([[], [], ['/* end */'], [f'after{i} __LINE__'], [f'#ifdef M0\nafter{i}\n#endif']])
        text = '\n'.join(lines) + rnd.choice(['', '\n'])
        text = rnd.choice(['', '', '\ufeff']) * bool(i) + text
        tree[name] = text.replace('\n', '\r\n') if rnd.random() < .2 else text
    return tree


class Checker:
    def __init__(self, work):
        self.work = work
        self.program = work / 'expand'
        source = work / 'expand.m'
        source.write_text(HARNESS)
        subprocess.run(
            ['xcrun', 'clang', '-O1', '-fobjc-arc', '-fsanitize=address,undefined', f'-I{ROOT / "runtime"}', str(source),
             str(ROOT / 'runtime' / 'sys_metal_src.m'), '-framework', 'Foundation', '-o', str(self.program)], check=True)
        self.clang = subprocess.run(['xcrun', '--find', 'clang'], check=True, capture_output=True, text=True).stdout.strip()
        (work / 'out').write_text('outside\n')

    def preprocess(self, path, folder):
        """The tokens and the errors. File names are relative to the tree, and any spelling of one is the same."""
        run = subprocess.run([self.clang, '-x', 'c++', '-E', '-P', '-w', str(path)], capture_output=True, text=True)
        names = re.compile(re.escape(str(folder)) + r'/([^":\s]+)')
        tokens = names.sub(lambda m: os.path.normpath(m[1]), run.stdout).split()
        errors = re.findall(r'^(\S+?):(\d+):\d+: (?:fatal )?error: (.*)$', names.sub(r'\1', run.stderr), re.M)
        return tokens, [f'{file}:{line} {text}' for file, line, text in errors]

    def expand(self, name, tree):
        """Write a tree and return the tokens and errors of the real thing and of the expansion."""
        folder = self.work / name / 'tree'
        folder.mkdir(parents=True)
        (folder.parent / 'out').write_text('outside\n')
        for file, text in tree.items():
            path = folder / file
            path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(text, Path):
                path.symlink_to(text)
            else:
                path.write_bytes(text if isinstance(text, bytes) else text.encode())
        run = subprocess.run([str(self.program), str(folder / 'main')], capture_output=True)
        if run.returncode or run.stderr:
            raise AssertionError(f'{name}: the loader failed: {run.stderr.decode(errors="replace")[-2000:]}')
        flat = folder.parent / 'flat'
        flat.write_bytes(run.stdout)
        return self.preprocess(folder / 'main', folder), self.preprocess(flat, folder)

    def case(self, item):
        name, (tree, errors) = item
        (tokens, _), (got, got_errors) = self.expand(name.replace(' ', '-'), tree)
        if got_errors != errors:
            raise AssertionError(f'{name}: expected errors {errors}, got {got_errors}')
        if not errors and got != tokens:
            raise AssertionError(f'{name}: the expansion has other tokens')

    def fuzz(self, seed):
        (tokens, errors), (got, got_errors) = self.expand(f'seed-{seed}', random_tree(seed))
        if any('16 MiB' in error for error in got_errors):
            return 0
        if errors or got_errors:
            raise AssertionError(f'seed {seed}: errors {errors} became {got_errors}')
        if got != tokens:
            at = next((k for k, pair in enumerate(zip(tokens, got)) if pair[0] != pair[1]), min(len(tokens), len(got)))
            raise AssertionError(f'seed {seed}: expected {tokens[at - 3:at + 3]}, got {got[at - 3:at + 3]}')
        return 1


def main() -> int:
    if sys.platform != 'darwin' or platform.machine() != 'arm64':
        print('SKIP: check_metal_includes requires Apple Silicon macOS')
        return 0
    with tempfile.TemporaryDirectory(prefix='fire-includes-') as td, ThreadPoolExecutor(8) as pool:
        checker = Checker(Path(td).resolve())
        try:
            list(pool.map(checker.case, CASES.items()))
            same = sum(pool.map(checker.fuzz, range(TREES)))
        except AssertionError as error:
            print(f'FAIL: {error}', file=sys.stderr)
            return 1
    if same < TREES * 9 // 10:
        print(f'FAIL: only {same} of {TREES} random trees fit in the size limit', file=sys.stderr)
        return 1
    print(f'PASS: Metal includes ({len(CASES)} cases, {same} random trees equal to the C preprocessor)')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
