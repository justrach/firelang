"""Strict differential conformance suite for fawk (drop-in replacement for awk)."""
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


def find_ref_awk():
    for candidate in ('/usr/bin/awk', 'awk'):
        found = shutil.which(candidate)
        if found:
            return Path(found).resolve()
    raise SystemExit('reference awk binary not found')


def is_mawk(awk, cwd, env):
    """Ask the program itself: `awk` is usually a chain of symlinks on Debian."""
    probe = run_tool(awk, ['-W', 'version'], cwd, env)
    return probe.returncode == 0 and probe.stdout.startswith(b'mawk ')


def make_env(empty_home):
    return {
        'PATH': '/usr/bin:/bin:/opt/homebrew/bin',
        'HOME': str(empty_home),
        'XDG_CONFIG_HOME': str(empty_home),
        'LC_ALL': 'C',
        'LANG': 'C',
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


def run_suite(candidate):
    ref_awk = find_ref_awk()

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

        # Large variable-width file (>1 MiB) to exercise buffered streaming without uniform rows
        rows = []
        for i in range(30000):
            pad = 'x' * ((i * 7) % 35 + 1)
            val = '-' if i % 13 == 0 else f'{((i % 29) - 10) * 0.5:.2f}'
            rows.append(f'r{i} {pad} {val} tail_{i % 5}\n')
        (work / 'varlog.txt').write_text(''.join(rows))

        cases = [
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
            ('associative array + for (k in a) aggregation',
             ['-F', '[,:]',
              '{ cnt[$1]++; val[$1] += $2 + 0 } END { kcount = 0; vsum = 0; '
              'for (k in cnt) { kcount++; vsum += val[k]; klen += length(k) } '
              'print kcount, vsum, klen, ("srv-1" in cnt), ("missing" in cnt) }',
              'mixed.csv'], None),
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

            # Explicit exit status
            ('explicit BEGIN exit code', ['BEGIN { print "bye"; exit 7 }'], None),
        ]

        passed = 0
        for label, args, stdin_data in cases:
            ref = run_tool(ref_awk, args, work, env, stdin_data)
            cand = run_tool(candidate, args, work, env, stdin_data)
            if cand.returncode != ref.returncode:
                raise AssertionError(
                    f'{label}: exit code mismatch (expected {ref.returncode}, got {cand.returncode})\n'
                    f'args={args!r}\nref_err={ref.stderr[:200]!r}\ncand_err={cand.stderr[:200]!r}'
                )
            if cand.stderr or ref.stderr:
                raise AssertionError(
                    f'{label}: unexpected stderr\nref_err={ref.stderr[:200]!r}\ncand_err={cand.stderr[:200]!r}'
                )
            if cand.stdout != ref.stdout:
                raise AssertionError(
                    f'{label}: stdout mismatch\nargs={args!r}\n'
                    f'expected={ref.stdout[:300]!r}\ngot     ={cand.stdout[:300]!r}'
                )
            passed += 1

        error_cases = [
            ('syntax error', ['{ print $'], None),
            ('missing program file', ['-f', 'no_such_prog.awk'], None),
            ('missing input file', ['{print}', 'no_such_input.txt'], None),
            ('invalid -v assignment', ['-v', 'bad_no_equals', '{print}'], b'x\n'),
            ('missing program', ['-F', ','], None),
        ]
        # mawk exits 0 when options are given but no program. Every other awk, and
        # fawk always, must fail. mawk still has to fail in the remaining cases.
        ref_may_exit_0 = {'missing program'} if is_mawk(ref_awk, work, env) else set()
        for label, args, stdin_data in error_cases:
            ref = run_tool(ref_awk, args, work, env, stdin_data)
            cand = run_tool(candidate, args, work, env, stdin_data)
            ref_failed = ref.returncode > 0 or (ref.returncode == 0 and label in ref_may_exit_0)
            if not ref_failed or cand.returncode <= 0:
                raise AssertionError(f'{label}: expected rc > 0, got ref={ref.returncode}, cand={cand.returncode}')
            if not cand.stderr:
                raise AssertionError(f'{label}: expected non-empty stderr on error')
            if cand.stdout:
                raise AssertionError(f'{label}: expected empty stdout on error, got {cand.stdout[:200]!r}')
            passed += 1

    print(f'test_fawk: {passed}/{passed} checks passed for {candidate}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('candidate', help='Path or name of candidate awk/fawk binary')
    args = parser.parse_args()
    run_suite(resolve_bin(args.candidate))


if __name__ == '__main__':
    main()
