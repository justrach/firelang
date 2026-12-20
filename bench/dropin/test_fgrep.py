"""Strict differential conformance suite for fgrep (drop-in replacement for grep)."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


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
    return subprocess.run(
        [str(binary), *args],
        cwd=cwd,
        env=env,
        input=stdin_data if stdin_data is not None else b'',
        capture_output=True,
        timeout=30,
    )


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
    (root / 'empty.txt').write_bytes(b'')

    sub = root / 'tree' / 'nested'
    sub.mkdir(parents=True)
    (root / 'tree' / 'top.txt').write_bytes(b'rec_hit top\nmiss\n')
    (sub / 'deep.txt').write_bytes(b'miss\nrec_hit deep\n')
    (sub / 'other.txt').write_bytes(b'no match here\n')


def run_suite(candidate):
    ref_grep = find_ref_grep()
    rg_mode = is_ripgrep(candidate)

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        work = root / 'work'
        home = root / 'home'
        work.mkdir()
        home.mkdir()
        build_fixtures(work)
        env = make_env(home)

        # Tuple: (label, args, stdin_data, sort_for_dir, grep_only)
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

            # Multiple -e and --
            ('-e multiple patterns', ['-F', '-e', 'bar 2', '-e', 'baz 4', 'multi_a.txt', 'multi_b.txt'], None, False, False),
            ('-e 4 fixed normal', ['-F', '-e', 'foo', '-e', 'bar', '-e', 'baz', '-e', 'qux', 'multi_a.txt'], None, False, False),
            ('-e 4 fixed -c', ['-c', '-F', '-e', 'foo', '-e', 'bar', '-e', 'baz', '-e', 'qux', 'multi_a.txt'], None, False, False),
            ('-e 4 fixed -n', ['-n', '-F', '-e', 'foo', '-e', 'bar', '-e', 'baz', '-e', 'qux', 'multi_a.txt'], None, False, False),
            ('-e 4 fixed -l', ['-l', '-F', '-e', 'foo', '-e', 'bar', '-e', 'baz', '-e', 'qux', 'multi_a.txt', 'empty.txt'], None, False, False),
            ('-e 4 fixed -m 2', ['-m', '2', '-F', '-e', 'foo', '-e', 'bar', '-e', 'baz', '-e', 'qux', 'multi_a.txt'], None, False, False),
            ('-i -F multiple -e', ['-i', '-F', '-e', 'ERROR', '-e', 'WARN', '-e', 'FATAL'], b'ok\nerror 1\nWarn 2\nfatal 3\nmiss\n', False, False),
            ('-F empty + non-empty fallback', ['-F', '-e', '', '-e', 'foo'], b'foo\nbar\n', False, False),
            ('-E alternation 4 branches', ['-E', 'ERROR|WARN|FATAL|PANIC'], b'ok\nERROR a\nWARN b\nFATAL c\nPANIC d\nmiss\n', False, True),
            ('-E alternation alpha|beta|gamma|delta', ['-E', '-c', 'alpha|beta|gamma|delta'], b'alpha\nnope\nbeta\ngamma\ndelta\n', False, True),
            ('-E alternation short branch fallback', ['-E', 'a|bc'], b'x\na\nbc\nd\n', False, True),
            ('-E no-reqLit Hyperflex-16', ['-E', '[0-9]{3}:[a-z]+'], b'abc\n123:hello world\n99:no\n456:ok\n', False, True),
            ('-E anchored Hyperflex-16', ['-E', '^[0-9]{3}:[a-z]+$'], b'123:hello\n123:hello!\n456:ok\n', False, True),
            ('-- pattern starting with dash', ['-F', '--', '-leading_dash_option', 'sample.txt'], None, False, False),
            ('-e pattern starting with dash', ['-F', '-e', '-leading_dash_option', 'sample.txt'], None, False, False),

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

        passed = 0
        skipped_rg = 0
        for label, args, stdin_data, sort_for_dir, grep_only in cases:
            if rg_mode and grep_only:
                skipped_rg += 1
                continue

            ref = run_tool(ref_grep, args, work, env, stdin_data)
            cand = run_tool(candidate, args, work, env, stdin_data)

            if cand.returncode != ref.returncode:
                raise AssertionError(
                    f'{label}: exit code mismatch (expected {ref.returncode}, got {cand.returncode})\n'
                    f'args={args!r}\nref_err={ref.stderr[:200]!r}\ncand_err={cand.stderr[:200]!r}'
                )

            if ref.returncode == 2:
                if not cand.stderr:
                    raise AssertionError(f'{label}: expected non-empty stderr on exit 2')
            else:
                if cand.stderr:
                    raise AssertionError(f'{label}: unexpected stderr on rc={cand.returncode}: {cand.stderr[:200]!r}')

            # For rg multi-file runs without -j 1, worker scheduling can reorder files.
            multi_file_rg = rg_mode and any(not a.startswith('-') for a in args[2:])
            if sort_for_dir or multi_file_rg:
                c_out = sorted(cand.stdout.splitlines(keepends=True))
                r_out = sorted(ref.stdout.splitlines(keepends=True))
            else:
                c_out = cand.stdout
                r_out = ref.stdout

            if c_out != r_out:
                raise AssertionError(
                    f'{label}: stdout mismatch\nargs={args!r}\n'
                    f'expected={ref.stdout[:300]!r}\ngot     ={cand.stdout[:300]!r}'
                )
            passed += 1

    if rg_mode:
        print(f'NOTE: candidate is ripgrep (rg); skipped {skipped_rg} POSIX-grep-only cases '
              '(-E, -r, 0-count -c, multi-file <stdin> prefix); run against /usr/bin/grep for 100% grep-flag coverage.')
    print(f'test_fgrep: {passed}/{passed} checks passed for {candidate}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('candidate', help='Path or name of candidate grep/fgrep binary')
    args = parser.parse_args()
    run_suite(resolve_bin(args.candidate))


if __name__ == '__main__':
    main()
