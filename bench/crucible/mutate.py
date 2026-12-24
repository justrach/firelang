#!/usr/bin/env python3
"""Track B: who notices a mistake? The compiler, the program when it runs, or nobody.

Takes programs that pass every hidden case (LANG/TASK.EXT, as for grade.py) and puts one mistake at a
time into them, by rules that are the same for all languages. Which place is hit is random, so nobody
picks places that suit a language. The edits:

  limit      a < b  becomes  a <= b,  and the other way round; the same for > and >=
  condition  a comparison is negated, or && and || are exchanged
  sign       + and - are exchanged, also in +=, wrapping operators and functions, ++ and --
  number     a whole number becomes one larger or one smaller
  name       one use of a parameter or local name becomes another one of the same function

Comments, text, character constants and Fire's contracts are left alone. The kind of edit is drawn
first and the place second, so that a language with many constants does not get more of those.
A name that does not exist at that place is not a likely mistake: such an edit is drawn again.

Then the program is built and runs the hidden cases:

  compiler   it does not build
  stopped    it runs, and every case with a different result ends with an error status or a signal
  hangs      it runs, and a case takes more than 10 seconds
  silent     it runs, and at least one case ends normally with wrong output
  no effect  it runs, and every case is right (the edit changes nothing, or the cases miss it)

Rust and Zig are built twice: with the fast settings of the contest, and with the checks a careful
user would keep (overflow-checks=on, ReleaseSafe). Fire and Blood have no such choice: Fire's proofs
and Blood's overflow and bounds checks are also there in a release build.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import resource
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import toolchains as tc
from grade import cases, task_ids

KINDS = ('limit', 'condition', 'sign', 'number', 'name')
BUILDS = {'fire': ('fire',), 'rust': ('rust', 'rust+checks'), 'zig': ('zig', 'zig+checks'), 'go': ('go',),
          'blood': ('blood',)}
CASE_TIMEOUT = 10.0

SKIP = {
    'fire': r'--[^\n]*|"(?:\\.|[^"\\\n])*"|\b(?:requires|ensures)\b.*?(?=:=)|\binvariant\b[^{]*',
    'rust': r"//[^\n]*|/\*.*?\*/|b?\"(?:\\.|[^\"\\])*\"|b?'(?:\\[^']+|[^'\\\n])'|#!?\[[^\n]*\]",
    'zig': r"//[^\n]*|\\\\[^\n]*|\"(?:\\.|[^\"\\\n])*\"|'(?:\\[^']+|[^'\\\n])'",
    'go': r"//[^\n]*|/\*.*?\*/|\"(?:\\.|[^\"\\\n])*\"|`[^`]*`|'(?:\\[^']+|[^'\\\n])'",
    'blood': r"//[^\n]*|\"(?:\\.|[^\"\\\n])*\"|'(?:\\[^']+|[^'\\\n])'|@\w+(?:\([^)\n]*\))?",
}
FUNCTION = {
    'fire': r'^(?:partial )?def ',
    'rust': r'^[ \t]*(?:pub )?(?:const |unsafe )*fn ',
    'zig': r'^[ \t]*(?:pub |inline )*fn ',
    'go': r'^func ',
    'blood': r'^[ \t]*(?:pub |priv )?fn ',
}
DECLARED = {
    'fire': r'\b(?:let|for) (\w+)|[(,] ?(\w+):',
    'rust': r'\b(?:let|for)(?: mut)? (\w+)|[(,] ?(?:mut )?(\w+): |\|(\w+)\|',
    'zig': r'\b(?:const|var) (\w+)|[(,] ?(\w+): |\|\*?(\w+)\|',
    'go': r'(\w+)(?:, \w+)* := |\bvar (\w+)|[(,] ?(\w+) [\[\]*\w]+(?=[,)])',
    'blood': r'\b(?:let|for)(?: mut)? (\w+)|[(,] ?(?:mut )?(\w+): |\|(\w+)\|',
}
UNKNOWN = {
    'fire': 'unknown variable',
    'rust': 'cannot find value',
    'zig': 'use of undeclared identifier',
    'go': 'undefined: ',
    'blood': 'unbound_name',
}
EQUAL = {'fire': '=', 'rust': '==', 'zig': '==', 'go': '==', 'blood': '=='}


def masked(lang: str, text: str) -> str:
    """The text with everything that is not program code replaced by spaces."""
    return re.sub(SKIP[lang], lambda m: re.sub(r'[^\n]', ' ', m[0]), text, flags=re.S)


def sites(lang: str, text: str) -> dict[str, list[tuple[int, int, list[str]]]]:
    """For each kind of edit the places: start, end, possible replacements."""
    code, out = masked(lang, text), {k: [] for k in KINDS}
    eq, both = EQUAL[lang], {'zig': (' and ', ' or ')}.get(lang, (' && ', ' || '))
    swap = {'<': ('<=', '>='), '<=': ('<', '>'), '>': ('>=', '<='), '>=': ('>', '<')}
    for m in re.finditer(r' (<=|>=|<|>) ', code):
        out['limit'].append((m.start(1), m.end(1), [swap[m[1]][0]]))
        out['condition'].append((m.start(1), m.end(1), [swap[m[1]][1]]))
    for m in re.finditer(rf' ({re.escape(eq)}|!=) ', code):
        out['condition'].append((m.start(1), m.end(1), ['!=' if m[1] == eq else eq]))
    for a, b in (both, both[::-1]):
        out['condition'] += [(m.start(), m.end(), [b]) for m in re.finditer(re.escape(a), code)]
    for m in re.finditer(r' ([+-])(%?=?) |(\+\+|--)(?=\s)|\bBit\.(add|sub)\(|\bwrapping_(add|sub)\(', code):
        g = next(i for i in (1, 3, 4, 5) if m[i])
        out['sign'].append((m.start(g), m.end(g), [{'+': '-', '-': '+', '++': '--', '--': '++', 'add': 'sub', 'sub': 'add'}[m[g]]]))
    for m in re.finditer(r'(?<![\w.])\d+(?![\w.])', code):
        n = int(m[0])
        out['number'].append((m.start(), m.end(), [str(n + 1)] + ([str(n - 1)] if n else [])))
    starts = [m.start() for m in re.finditer(FUNCTION[lang], code, re.M)] + [len(code)]
    for a, b in zip(starts, starts[1:]):
        body, names = code[a:b], []
        for m in re.finditer(DECLARED[lang], body):
            names.append((next(x for x in m.groups() if x), m.start(), m.end()))
        for m in re.finditer(r'(?<![\w.@])[a-z_]\w*(?![\w(!:])', body):
            if any(s <= m.start() < e for _, s, e in names):
                continue
            seen = sorted({n for n, s, _ in names if s < m.start() and n != '_'})
            if m[0] in seen and len(seen) > 1:
                out['name'].append((a + m.start(), a + m.end(), [n for n in seen if n != m[0]]))
    return out


def command(build: str, src: Path, out: Path) -> list[str]:
    lang, _, checks = build.partition('+')
    c = tc.command(lang, src, out)
    if checks and lang == 'rust':
        c += ['-C', 'overflow-checks=on']
    if checks and lang == 'zig':
        c[c.index('ReleaseFast')] = 'ReleaseSafe'
    return c


def compile_(build: str, text: str, work: Path) -> tuple[Path | None, str]:
    src, exe = work / f"main.{tc.EXT[build.split('+')[0]]}", work / 'main'
    src.write_text(text)
    if build == 'blood':
        (work / 'package.blood').write_text(tc.BLOOD_PACKAGE)
    exe.unlink(missing_ok=True)
    try:
        r = subprocess.run(command(build, src, exe), cwd=work, capture_output=True, text=True, errors='replace', timeout=300)
    except subprocess.TimeoutExpired:
        return None, 'the build took more than 300 s'
    return (exe, '') if r.returncode == 0 and exe.exists() else (None, r.stdout + r.stderr)


def limits() -> None:
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (1 << 26, 1 << 26))
    resource.setrlimit(resource.RLIMIT_DATA, (1 << 32, 1 << 32))


def outcome(exe: Path, tests: list) -> tuple[str, str]:
    stopped = ''
    for name, data, want in tests:
        with open(exe.parent / 'out', 'w+b') as f:
            try:
                r = subprocess.run([str(exe)], input=data, stdout=f, stderr=subprocess.DEVNULL, timeout=CASE_TIMEOUT, preexec_fn=limits)
            except subprocess.TimeoutExpired:
                return 'hangs', name
            f.seek(0)
            if r.returncode == 0 and f.read() != want:
                return 'silent', name
        if r.returncode and not stopped:
            stopped = f'{name}: status {r.returncode}'
    return ('stopped', stopped) if stopped else ('no effect', '')


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('programs', type=Path)
    ap.add_argument('--langs', default='fire,rust,zig,go')
    ap.add_argument('--task', action='append')
    ap.add_argument('--seed', type=int, required=True, help='seed of the hidden cases and of the edits')
    ap.add_argument('--each', type=int, default=8, help='edits of each kind per program')
    ap.add_argument('--jobs', type=int, default=max(1, (os.cpu_count() or 2) - 1))
    ap.add_argument('--json', type=Path, required=True)
    a = ap.parse_args()
    ids, langs = task_ids(a.task), a.langs.split(',')
    cache = tc.ROOT / '.fire-build' / 'crucible' / 'cases'
    with ThreadPoolExecutor(a.jobs) as pool:
        tests = dict(zip(ids, pool.map(lambda t: cases(t, a.seed, False, cache)['cases'], ids)))

        def program(job):
            task, lang = job
            text = (a.programs / lang / f'{task}.{tc.EXT[lang]}').read_text()
            found, r, rows = sites(lang, text), random.Random(f'{a.seed} {task} {lang}'), []
            with tempfile.TemporaryDirectory(prefix='crucible-') as d:
                work = Path(d)
                for b in BUILDS[lang]:
                    exe, why = compile_(b, text, work)
                    got = outcome(exe, tests[task]) if exe else ('compiler', why)
                    if got[0] != 'no effect':
                        raise SystemExit(f'{task} in {b} is not right to begin with: {got}')
                for kind in KINDS:
                    choices, count = [(s, e, new) for s, e, news in found[kind] for new in news], 0
                    while choices and count < a.each:
                        # The place first: one with many possible names does not count more than others.
                        place = r.choice(sorted({(s, e) for s, e, _ in choices}))
                        edit = s, e, new = r.choice([x for x in choices if x[:2] == place])
                        choices.remove(edit)
                        results = {}
                        for b in BUILDS[lang]:
                            exe, why = compile_(b, text[:s] + new + text[e:], work)
                            results[b] = outcome(exe, tests[task]) if exe else ('compiler', why.replace(str(work), '')[:300])
                        first = results[BUILDS[lang][0]]
                        if first[0] == 'compiler' and UNKNOWN[lang] in first[1]:
                            continue
                        count += 1
                        rows.append({'task': task, 'lang': lang, 'kind': kind, 'line': text.count('\n', 0, s) + 1,
                                     'old': text[s:e], 'new': new, 'results': results})
            print(task, lang, len(rows), flush=True)
            return rows

        rows = [x for part in pool.map(program, [(t, l) for t in ids for l in langs]) for x in part]
    a.json.write_text(json.dumps({'seed': a.seed, 'each': a.each, 'versions': {l: tc.version(l) for l in langs}, 'edits': rows}, indent=0) + '\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
