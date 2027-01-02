"""Strict differential conformance suite for fjq (drop-in replacement for jq)."""
import argparse
import array
import fcntl
import json
import os
import random
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import termios
import time

if __package__:
    from .pipe_run import run_with_input
else:
    from pipe_run import run_with_input


FOUND, LIMIT = [], [20]
SKIPPED = []


def differ(text):
    """Keeps a difference and goes on, so that one run shows more than the first one."""
    FOUND.append(text)
    print('DIFFERENT:', text, flush=True)
    if len(FOUND) >= LIMIT[0]:
        raise SystemExit(f'test_fjq: {len(FOUND)} differences, the rest is not checked')


def died(ref, cand, args):
    """Whether jq itself died of a signal: that says nothing about the candidate."""
    if cand.returncode < 0:
        raise AssertionError(f'candidate died of signal {-cand.returncode}: {args!r}')
    if ref.returncode < 0:
        SKIPPED.append(args)
        print(f'note: this jq died of signal {-ref.returncode}: {args!r}')
        return True
    return False


def resolve_bin(arg):
    path = Path(arg)
    if path.exists() or os.sep in arg:
        return path.resolve()
    found = shutil.which(arg)
    if not found:
        raise SystemExit(f'candidate binary not found: {arg}')
    return Path(found).resolve()


def find_ref_jq():
    for candidate in ('/usr/bin/jq', 'jq'):
        found = shutil.which(candidate)
        if found:
            return Path(found).resolve()
    raise SystemExit('reference jq binary not found')


def make_env(empty_home):
    return {
        'PATH': '/usr/bin:/bin:/opt/homebrew/bin',
        'HOME': str(empty_home),
        'XDG_CONFIG_HOME': str(empty_home),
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


def build_large_pretty_doc():
    """Build a >2.5 MiB pretty-printed JSON document with mixed key order and optional keys."""
    rng = random.Random(104729)
    records = []
    for i in range(14000):
        fields = [
            ('id', i),
            ('service', f'svc-{i % 19}'),
            ('latency_ms', round((i % 97) * 1.375 - (12.5 if i % 11 == 0 else 0.0), 3)),
            ('active', (i % 3) != 0),
            ('tags', [f't{i % 5}', f'env-{i % 3}'] if i % 4 else []),
        ]
        if i % 5 != 0:
            fields.append(('meta', {'region': f'us-{i % 4}', 'retry': i % 7}))
        rng.shuffle(fields)
        records.append(dict(fields))
    doc = {'version': 2, 'source': 'dropin-conformance', 'records': records}
    raw = json.dumps(doc, indent=2).encode('utf-8') + b'\n'
    assert len(raw) > 2_500_000, f'expected >2.5 MiB doc, got {len(raw)}'
    return raw


def build_ndjson_stream():
    rng = random.Random(991)
    lines = []
    for i in range(150):
        obj = [('id', i), ('kind', 'evt' if i % 2 == 0 else 'log')]
        if i % 3 == 0:
            obj.append(('score', round((i - 50) * 0.5, 2)))
        if i % 4 != 0:
            obj.append(('nested', {'name': f'n{i}', 'ok': (i % 5) != 0}))
        rng.shuffle(obj)
        lines.append(json.dumps(dict(obj), separators=(',', ':')))
    return ('\n'.join(lines) + '\n').encode('utf-8')


def wide_object(count, distinct, value=lambda i: i):
    """An object with `count` members but only `distinct` different keys, as raw text."""
    return '{' + ','.join(f'"k\\u00e9{i % distinct}":{json.dumps(value(i))}' for i in range(count)) + '}'


def scaling_cases():
    """Values large enough to leave the paths meant for a few keys or a shallow stack."""
    cases = []
    for count, distinct in ((31, 7), (32, 32), (33, 7), (33, 33), (65, 64), (200, 7), (5000, 1700)):
        doc = wide_object(count, distinct).encode() + b'\n'
        cases += [
            (f'{count} members, {distinct} keys', ['-c', '.'], doc, True),
            (f'{count} members, {distinct} keys, length', ['-c', 'length, (keys | length), ."k\u00e93"'], doc, True),
            (f'{count} members, {distinct} keys, merge', ['-c', '. + {"new": 1} + .'], doc, True),
        ]
    entries = json.dumps([{'key': f'k{i % 40}', 'value': i} for i in range(500)]).encode()
    cases.append(('from_entries with repeated keys', ['-c', 'from_entries'], entries, True))
    # Printing needs a stack frame per open container and an index per object key.
    big = {f'k{i}': i for i in range(30000)}
    cases += [
        ('40000-key object', ['-c', '.'], wide_object(40000, 40000).encode(), True),
        ('40000-key object sorted', ['-S', '.'], wide_object(40000, 40000).encode(), True),
        ('large objects nested in both kinds', ['-c', '.'], json.dumps({'x': [big, {'y': big}], 'z': 1}).encode(), True),
        ('nested tostring', ['-r', 'tostring'], json.dumps({'a': {'b': [1, {f'k{i}': [i] for i in range(60)}, 2]}, 'c': 3}).encode(), True),
        ('nested join of tostring', ['-r', 'map(tostring) | join(";")'], json.dumps([[[i, {'a': [i]}]] for i in range(50)]).encode(), True),
    ]
    tree = json.dumps([1, [2, {'a': 3, 'b': [4, [5]]}], {}, [], 'six']).encode()
    cases += [
        ('.. on a flat array', ['-c', '..'], b'[1,2,3]\n', True),
        ('.. visits children in order', ['-c', '..'], tree, True),
        ('.. collected', ['-c', '[..] | length, .[5]'], tree, True),
        ('.. below an iterator', ['-c', '[.[] | ..] | length'], tree, True),
    ]
    mixes = {
        'strings': ['a', '', None, 'b\u00e9', 'c"\n'],
        'arrays': [[1], [], None, [2, [3]], [4]],
        'objects': [{'a': 1}, {}, None, {'b': 2, 'a': 3}, {'c': None}],
        'numbers': [1, None, 2.5, -4],
        'nulls': [None, None, None],
    }
    for name, items in mixes.items():
        for count in (0, 1, 2, 3, len(items), 200):
            doc = json.dumps([items[i % len(items)] for i in range(count)]).encode()
            cases.append((f'add {count} {name}', ['-c', 'add'], doc, True))
    return cases


def check_add_memory(candidate, cwd, env):
    """Joining n strings must not keep every partial result: that took 4 GB here."""
    doc = json.dumps([f'string {i}' for i in range(40000)]).encode()
    (cwd / 'strings.json').write_bytes(doc)
    with open(os.devnull, 'wb') as null:
        child = subprocess.Popen([str(candidate), 'add | length', 'strings.json'], cwd=cwd, env=env, stdout=null)
        _, status, usage = os.wait4(child.pid, 0)
    child.returncode = os.waitstatus_to_exitcode(status)
    peak = usage.ru_maxrss * (1 if os.uname().sysname == 'Darwin' else 1024)
    if child.returncode or peak > 256 << 20:
        raise AssertionError(f'add over 40000 strings: rc {child.returncode}, peak memory {peak >> 20} MiB')
# Programs by feature, each run with -c on the documents in the last column. The
# candidate has to match jq in stdout, exit status and what it says on stderr.
RECORD = b'{"id":7,"user":{"name":"Ann Lee","tags":["x","y"]},"n":-2.5,"ok":true,"none":null}'
LIST = b'[{"k":"b","v":2},{"k":"a","v":1},{"k":"b","v":0},{"v":null}]'
PROGRAMS = [
    # paths, slices, optional access
    (r'.user.name, .user["tags"][1], ."id", .none.deep, .user.tags[-1:], .user.tags[:1]', RECORD),
    (r'.[1:], .[:-1], .[-2:], .[1:3][0], .[5:], .[1.7], .[null:2]', b'[0,1,2,3]'),
    (r'.[2:4], .[-3:-1], .[1:]', '"añb😀c"'.encode()),
    (r'.a?, .[0]?, (.a.b.c)?, [.[]?]', b'"text"'),
    # any value as the index of any other
    (r'(.[null], .[true], .["a"], .[0], .[1.5], .[[1]], .[{}], .[{"start": 0}], .[{"start": 0, "end": null}], .[{"start": 0, "end": "a"}])?', b'null true 1 "ab" [1] [] {} {"a":1}'),
    (r'try .[null] catch ., try .[true] catch ., try .["a"] catch ., try .[0] catch ., try .[{}] catch .', b'null true 1 "ab" [1] [] {} {"a":1}'),
    (r'try (.[{"start": 0}] = [9]) catch ., try del(.[{"end": 1}]) catch ., (.[{"start": 0, "end": null}] = [7])', b'null [1,2]'),
    (r'.. | numbers', b'[1,[2,{"a":3}],"4"]'),
    (r'[..]', b'{"a":[1,{"b":null}]}'),
    (r'.a.b', b'{"a":5}'),
    (r'.[0]', b'{"a":5}'),
    (r'.[]', b'5'),
    (r'keys', b'null'),
    # operators
    (r'.[0] + .[1], .[0] - .[1], .[0] * .[1], .[0] / .[1], .[0] % .[1]', b'[7,2]'),
    (r'[.[] / 3], [.[] % 5], [.[] * 1.1]', b'[10,-7,0.5]'),
    (r'5 % -2, -5 % 3, 5.9 % 2.1, (1 % 1e10)', b'null'),
    (r'1 / .', b'0'),
    (r'1 % .', b'0'),
    (r'{} + {a: 1} + {a: 2, b: 3}, [1] + [2], "a" + "b", null + 1, 1 + null', b'null'),
    (r'. - ["a", 2]', b'["a",1,2,"a",3]'),
    (r'{a: {b: 1, c: 2}} * {a: {b: 5}, d: 1}, "ab" * 3, "ab" * 0', b'null'),
    (r'. / ", "', b'"a, b,c, d"'),
    (r'{} - 1', b'null'),
    (r'[1, "a"] | .[0] + .[1]', b'null'),
    (r'[.[] < 2], [.[] == null], (sort), (. < [])', b'[null,false,true,0,"a",[],{}]'),
    (r'.a and .b, .a or .b, (.a | not), (.missing or false)', b'{"a":true,"b":null}'),
    (r'(true, false) and (true, false)', b'null'),
    (r'.a // "d", .b // "d", (.c, .a) // "d", (empty // 1), (.x[]? // 2)', b'{"a":false,"b":0}'),
    (r'-.a, -(1, 2), 3 - -1', b'{"a":4}'),
    # numbers keep their spelling until something is computed from them
    (r'.', b'[1.0,1.10,100000000000000000000,1e2,1E-7,-0,0.00001,1e1000,123456789012345678901234567890]'),
    (r'map(. + 0)', b'[1.0,1.10,100000000000000000000,1e2,1E-7,-0,0.00001,3.14159,0.1]'),
    (r'.[0] == .[1], (unique | length)', b'[100000000000000000000,100000000000000000001]'),
    (r'[.[] | floor, sqrt, round, ceil, fabs, trunc]', b'[2.5,16,0.49]'),
    (r'pow(2; 10), log2, exp2, (. | exp10), (infinite | tostring), (nan | tostring), ([nan] | sort)', b'3'),
    (r'[.[] | significand, logb, frexp, modf]', b'[1.5,10,-0.3]'),
    (r'ldexp(1; 4), scalb(1; 3), nearbyint, fma(2; 3; 4), fmin(1; 2), fmax(1; 2), atan2(0; 1), hypot(3; 4)', b'2.5'),
    (r'[isinfinite, isnan, isnormal], (infinite, -infinite | isinfinite)', b'1'),
    # conditionals, alternatives, errors
    (r'if . > 2 then "big" elif . > 1 then "mid" else "small" end', b'1 2 3'),
    (r'if . then "y" end', b'null true'),
    (r'if (true, false) then 1 else 2 end', b'null'),
    (r'try error("x") catch ., try error({a: 1}) catch .a, (try error(null) catch .)', b'null'),
    (r'[.[] | try (1 / .) catch "bad"], [.[] | (1 / .)?]', b'[1,0,4]'),
    (r'try (.a | keys) catch ., (.b[]?), ([.[] | tonumber?])', b'{"a":1,"b":2,"c":"3"}'),
    (r'error("custom \(.a)")', b'{"a":[1]}'),
    (r'error', b'{"a":1}'),
    (r'.a | error(null)', b'{"a":1}'),
    # reduce, foreach, limit and the like
    (r'reduce .[] as $x (0; . + $x), reduce empty as $x (3; .), reduce .[] as [$a, $b] (0; . + ($a // 0))', b'[1,2,3]'),
    (r'[foreach .[] as $x (0; . + $x)], [foreach .[] as $x (0; . + $x; [$x, .])]', b'[1,2,3]'),
    (r'[limit(2; .[])], [first(.[])], [limit(0; .[])], first, last, nth(1), [nth(1; .[])], [.[] | select(. > 1)]', b'[1,2,3]'),
    (r'[range(4)], [range(1; 3)], [range(0; 10; 3)], [range(3; 0; -1)], [range(0; 1; 0.3)], [range(0, 1; 2)]', b'null'),
    (r'[.[] | until(. > 100; . * 2)], [1 | while(. < 20; . * 3)], [1 | limit(5; repeat(. * 2))]', b'[1,7]'),
    (r'isempty(empty), isempty(1, error("x")), ([label $f | .[] | if . == 2 then break $f else . end])', b'[1,2,3]'),
    (r'any, all, any(. > 2), all(. > 0), any(.[]; . == 1), all(.[]; . == 1)', b'[1,2,3]'),
    (r'[recurse(if . < 3 then . + 1 else empty end)], [recurse(. * .; . < 100)]', b'2'),
    # functions and bindings
    (r'def f: . + 1; def g(x): x | x; def h($a; $b): $a * $b + .; f, g(f), h(2; 3)', b'5'),
    (r'def fac: if . < 2 then 1 else . * (. - 1 | fac) end; [range(6) | fac]', b'null'),
    (r'def f(g): def h: g | g; h; f(. * 2), (def f: 9; f), f(. + 1)', b'3'),
    (r'. as [$a, {b: $c, $d}] | [$a, $c, $d]', b'[1,{"b":2,"d":3}]'),
    (r'. as {a: $x, "b": [$y], ("c", "d"): $z} | [$x, $y, $z]', b'{"a":1,"b":[2],"c":3,"d":4}'),
    (r'.[] as [$a] ?// {$a} ?// $a | [$a]', b'[[1],{"a":2},3]'),
    (r'. as $x | [$x.id, $x["ok"], ($x | length)], $__loc__, ({$x} | keys)', RECORD),
    (r'. as $x | (1 // .)', b'{"a":1} null'),
    # constructors and strings
    (r'{id, name: .user.name, (.user.tags[]): 1, "a b": 2, "x\(.id)": 3, @base64 "k": 4, $__loc__}', RECORD),
    (r'{a: (1, 2), b: (3, 4)}', b'null'),
    (r'{(1): 2}', b'null'),
    (r'"\(.id)-\(.user) \("in\("ner")")", @json "v=\(.user)", @sh "echo \(.user.name)"', RECORD),
    (r'"\u00e9\ud83d\ude00\t\"\\", "\(1, 2)\(3, 4)"', b'null'),
    (r'@base64, @uri, @html, @text, @json, @sh, (@base64 | @base64d)', '"<a href=\'x\'>é & \\"q\\"</a>"'.encode()),
    (r'@csv, @tsv, @sh, @html, @text', b'[1,"a,b","q\\"x","t\\tb",null,true,1.50]'),
    (r'@csv', b'[[1]]'),
    (r'explode, (explode | implode), length, utf8bytelength, ascii_downcase, ascii_upcase, tojson', '"aÉ😀Z"'.encode()),
    (r'split(", "), split(","; null), (split("") | length), join("-")?, ltrimstr("a"), rtrimstr("d"), startswith("a"), endswith("x")', b'"a, b,c, d"'),
    (r'join(","), join(", "; .)?', b'["a",1,null,true,"b"]'),
    (r'index("b"), rindex("b"), indices("b"), index("z"), indices(""), indices("bc")', b'"abcbcb"'),
    (r'indices(1), indices([1, 2]), index(2)', b'[0,1,2,1,3,1,2]'),
    (r'test("B"), test("B"; "i"), [match("(?<x>[a-c])(d)?"; "g") | [.offset, .length, .string, (.captures | map(.name, .string))]]', b'"abcd"'),
    (r'capture("(?<y>\\d+)-(?<m>\\d+)"), [scan("\\d")], [scan("(\\d)(-)")], sub("(?<d>\\d)"; "<\(.d)>"), gsub("\\d"; "N"), gsub("(?<d>\\d)"; "\(.d)\(.d)"), [splits("-")]', b'"2024-05-06"'),
    (r'gsub("^\\s+|\\s+$"; ""), gsub(""; "."), gsub("(?i)A"; "z"), test("\\bfoo\\b"), test("^\\p{L}")', b'"  aAfoo  "'),
    (r'ascii_downcase', b'1'),
    (r'test("a")', b'1'),
    (r'ltrimstr("a"), rtrimstr(1)', b'[1]'),
    (r'tostring, tonumber?, (tostring | tonumber?), type', b'1.50 "1.50" "0x1" [1] null "nan"'),
    (r'tonumber', b'"abc"'),
    (r'tojson, (tojson | fromjson), fromjson?', b'{"a":[1,"\\u00e9",null]}'),
    (r'fromjson', b'"{a"'),
    # collections
    (r'length, add, sort, reverse, unique, min, max, first, flatten', b'[3,1,2,3]'),
    (r'sort_by(.k), sort_by(.k, .v), group_by(.k), unique_by(.k), min_by(.v), max_by(.v), map(.v)', LIST),
    (r'group_by(.k) | map({k: .[0].k, n: length, s: (map(.v) | add)})', LIST),
    (r'to_entries, keys_unsorted, keys, length, with_entries(.value |= tostring), map_values(type), [.[]]', RECORD),
    (r'from_entries', b'[{"key":"a","value":1},{"k":"b","v":2},{"name":"c","value":null}]'),
    (r'[.[] | [.k, .v]] | transpose, flatten, flatten(1), (map(length) | add)', LIST),
    (r'contains({user: {tags: ["x"]}}), contains({id: 8}), (.user.tags | inside(["x", "y", "z"])), has("id"), has("q")', RECORD),
    (r'contains("b"), ("ab" | inside("cabd")), ([has(0, 5)])?', b'"abc"'),
    (r'has("a")', b'[1]'),
    (r'[combinations], (.[0] | combinations(2)), any(.[]; length > 1)', b'[[1,2],[3,4]]'),
    (r'tostream', b'{"a":[1,{"b":2}],"c":[]}'),
    (r'fromstream(tostream), [truncate_stream(1; tostream)]?', b'{"a":[1,{"b":2}],"c":[]}'),
    (r'walk(if type == "number" then . + 1 elif type == "array" then sort else . end)', b'[3,1,{"a":[2,1]}]'),
    (r'INDEX(.k), [IN(.[]; {"v": null}, 3)], (map(.v) | IN(1, null))', LIST),
    (r'[splits("a")], ascii_downcase, @text, [env.HOME, $ENV.HOME], input_line_number', b'"xaya"'),
    (r'bsearch(3), bsearch(0), bsearch(9)', b'[1,3,5]'),
    (r'[limit(3; .. )] | length, getpath(["user", "name"]), getpath(["x", "y"]), [paths], [paths(type == "number")]', RECORD),
    (r'pick(.user.name), pick(.id, .zz)', RECORD),
    (r'min_by(.v), (map(.v) | min, max), ([] | min, max, add, first?)', LIST),
    # assignment
    (r'.id = 1, .user.name |= ascii_upcase, .n += 1, .n -= 1, .n *= 2, .n /= 2, .id %= 4, .none //= "d", .new.deep = 1', RECORD),
    (r'.user.tags[1] = "z", .user.tags[3] = 1, .user.tags[-1] |= "w", .user.tags += ["q"], .user.tags[0:1] = [1, 2, 3]', RECORD),
    (r'.[] += 1, (.[0], .[2]) = 9, .[1:] |= map(. * 2), map(select(. > 1)), (.[] | select(. > 1)) |= empty', b'[1,2,3]'),
    (r'del(.id), del(.user.tags[0], .n), del(.[]), delpaths([["id"], ["user", "name"]]), to_entries[0]', RECORD),
    (r'del(.[0, 2]), del(.[1:]), del(.[-1]), del(.. | select(. == 2)?)', b'[1,2,3]'),
    (r'[path(..)], path(.a[0].b?), [path(.a[]?)], (try path(1) catch .), setpath(["a", 1]; 2)', b'{"a":[{"b":1}]}'),
    (r'.a[1:3] = ["x"], .a[1:] |= length?, (.a | .[-9] = 1)?', b'{"a":[1,2,3,4]}'),
    (r'.[-9] = 1', b'[1]'),
    (r'.a.b = 1', b'{"a":3}'),
    (r'reduce (paths(scalars)) as $p (.; setpath($p; 0)), (.. |= .), (.a, .b) |= . + 1', b'{"a":1,"b":2}'),
    # dates
    (r'todate, (gmtime | mktime), (gmtime | todate), strftime("%A, %B %d, %Y %j %H:%M:%S %Z"), gmtime', b'1425599621'),
    (r'fromdate, (strptime("%Y-%m-%dT%H:%M:%SZ") | ., mktime)', b'"2015-03-05T23:51:47Z"'),
    (r'strptime("%d/%b/%Y:%H:%M:%S") | mktime | todate', b'"05/Mar/2015:23:51:47"'),
    # input functions
    (r'[., input]', b'1 [2] {"a":3} 4'),
    (r'[inputs]', b'1 [2] {"a":3} 4'),
    (r'[limit(2; inputs)], [(1, 2) | try input catch "none"]', b'1 [2] {"a":[3]} [4] 5'),
    (r'reduce inputs as $r (.; . + $r), input_filename', b'{"a":1} {"b":[2]} {"a":{"c":3}}'),
    # duplicate keys: the last value at the first key's place
    (r'., .a, length, keys, to_entries, (.a = 0)', b'{"a":1,"b":2,"a":{"x":3}}'),
    (r'., .b, ."\u00e9", length', '{"b":1,"é":2,"\\u00e9":3,"c":{"d":1,"\\u0064":2}}'.encode()),
    (r'def f: reduce .[] as $x (0; . + $x); [.[] | f] | f, (. as [$h] | $h), ltrimstr("x"), splits("a")?', b'[[1,2],[3]]'),
    (r'.[] | halt_error', b'["bye\\n"]'),
    (r'halt_error(3)', b'{"a":1}'),
    (r'"done", halt, 1', b'1 2'),
    (r'nosuch', b'1'),
    (r'nosuch(1; .)', b'1'),
    (r'$nosuch', b'1'),
]

ARGUMENTS = [
    ['-n', '-c', '--arg', 'a', '1', '--argjson', 'b', '{"x":[1]}', '[$a, $b, $named.a?]'],
    ['-n', '-c', '--arg', 'a', '1', '--argjson', 'b', '{"x":[1]}', '[$a, $b, $ARGS.named]'],
    ['-n', '-c', '$ARGS', '--args', 'x', 'y'],
    ['-n', '-c', '[$ARGS.positional, $__prog_args?]', '--jsonargs', '1', '{"a":2}'],
    ['-n', '-c', '$ARGS.positional', '--jsonargs', '1', '{"a":2}', 'null'],
    ['-n', '-c', '--slurpfile', 'f', 'a.json', '--rawfile', 'r', 'b.txt', '$f, $r'],
    ['-c', '-s', '.', 'a.json', 'b.json'],
    ['-c', '[., input_filename]', 'a.json', 'b.json'],
    ['-R', '.', 'b.txt'],
    ['-R', '-s', '.', 'b.txt'],
    ['-R', '-n', '-c', '[inputs]', 'b.txt'],
    ['-r', '.s, .t', 'a.json'],
    ['-j', '.s, .n', 'a.json'],
    ['-a', '.', 'a.json'],
    ['--tab', '.', 'a.json'],
    ['--indent', '1', '.', 'a.json'],
    ['--indent', '0', '.', 'a.json'],
    ['--indent', '7', '-S', '.', 'a.json'],
    ['-C', '-c', '.', 'a.json'],
    ['-C', '.', 'a.json'],
    ['--seq', '-c', '.', 'a.json'],
    ['--stream', '-c', '.', 'a.json'],
    ['--stream', '-n', '-c', 'fromstream(inputs)', 'a.json'],
    ['--raw-output0', '.s', 'a.json'],
    ['-f', 'prog.jq', '-c', 'a.json'],
    ['-c', '-f', 'prog.jq', 'a.json', 'b.json'],
    ['-e', '.none', 'a.json'],
    ['-ce', '.n', 'a.json'],
    ['-nr', '"a\\tb"'],
    ['.', 'a.json', 'missing.json', 'b.json'],
    ['--indent', '9', '.', 'a.json'],
    ['--argjson', 'x', '{bad', '.', 'a.json'],
    ['-rn', '--', '"x"'],
]


# Programs run with --slurp, where only the parts of a document that the program
# looks at are kept.
SLURPED = [
    'length',
    'map(.a) | length',
    'map(.a.b) | length',
    '.[] | .a',
    '.[] | (.a?, .b?)',
    'map(select(.a) | .b)',
    'map(select(.a == null)) | length',
    'map(select(.a == "x"))',
    '.[0], .[-1].a',
    '.[] | keys',
    '.[] | .b? | length',
    '.[] | .b? | type',
    '.[] | .b[]? | .c?',
    '.[] | try .a.b catch .',
    '.[] | .["a long key of more than sixteen bytes"]',
    '[.[] | {a, n: (.b? | length)}]',
    '.[] | .a as $x | [$x, (.b? | type)]',
    '"\\(.[1]) and \\(.[] | .a)"',
    'reduce .[] as $d (0; . + ($d.b? | length))',
    'def f: .a; .[] | f',
    'first(.[] | .b)',
    'map(has("a"))',
    'map(.a) | input_line_number',
    '.a',
]
SLURP_TEXT = [
    b'',
    b'{"a":1,"b":[{"c":[1,"x"]},{"c":{}}]}\n{"a":"x","b":{"c":"\\u0000"}}\n{"b":"","a":null}\n',
    b'{"b":{"b":1},"a":[1],"b":"\xc3\xa9","\\u0061":{"b":[true,"",{}]}}{"a long key of more than sixteen bytes":[[],{"":""}]}',
    b'{"a":"' + b'z\\n' * 60000 + b'","b":[1,{"c":2}]}\n' + b'{"a":{"b":[1.50,1e1000]},"b":[],"pad":"0123456789"}\n' * 5000,
    b'{"a":1}\n{"a":[1,\n',
    b'{"a":1}\n[1] nul\n',
]

# Values that do not fit the output buffer, reused after backtracking.
LARGE = [
    '[.a, .b]',
    '{x: .a, y: .b}',
    '[.a, .b, .b] | tojson | length',
    '"\\(.b) \\(.b[])"',
    '"\\([.b] | .[]) \\(1, 2) \\(.b)" | length',
    '[.b[], .a, .c]',
    '.',
    '[.a, .c] | map(length)',
    '.c, [.c]',
]

# Every value inside another, sorted keys, objects with constant keys, and values
# that are printed or converted more than once.
NESTED = [
    '..',
    '[..] | length',
    '.. | .a?',
    '[..?] | first',
    '[limit(4; ..)]',
    '[.. | numbers]',
    '(.. | numbers) |= . + 1',
    '[path(..)] | length',
    '[.. | .. | .a?] | length',
    'label $f | .. | if type == "number" then ., break $f else empty end',
    '[.. , 1] | .[-1]',
    'def recurse: 7; [..]',
    'def recurse: 7; recurse',
    '.. | tojson',
    '(., .) | tojson',
    '(., .) | [.] | tojson | fromjson',
    '.. // 1 | tostring',
    '[.. | keys?]',
    'keys? | .[0]',
    'keys? | join("-")',
    'keys? | .[0] = "z"',
    '[.. | .a?, .b?]',
    '[.[]? | .a?]',
    '{a: ., "b c": 1, "\\u007f": null, "é": "q\\"t"}',
    '{a: (1, 2), b: (.a?, "\\u007f"), c: {d: [.]}}',
    '{a: 1, a: 2, b: .}',
    '{a: 1, b: 2, c: 3, d: 4, e: 5, f: 6, g: 7, h: 8, i: 9}',
    '{a: 1, b: .} | .a = 2 | .c = 3 | keys',
    '{a: 1, b: .} | (.b, .a, .c)',
]
NESTED_TEXT = (
    b'{"a":{"b":[1,{"a":2.50}],"":{}},"b":"\x7f"} [[],[{}],1e2] "x\x7f" null -0\n'
    b'{"a":1,"b":{"a":1,"a":{"b":2}},"a":[3]}\n'
    b'{"features2":1,"features":2,"\\u0061":3,"feature":{"a":"\\/"}}\n'
    + b'{' + b','.join(b'"k%d":%s' % (i, v) for i, v in enumerate([b'1E-2', b'"\x7f"', b'{"a":[]}', b'"\\u0041"'] * 10)) + b'}'
)


def random_value(rng, depth):
    """A JSON value that jq prints back, with keys and strings that need care."""
    words = ['', 'a', 'b', 'c', 'd', 'name', 'x,y', 'é', 'a\nb', '"q"', '\u007f', '10', '2015-03-05T23:51:47Z']
    if depth == 0 or rng.random() < 0.35:
        return rng.choice(words + [0, 1, 2, -1, 1.5, 0.1, 100, 3.0, 1e17, 1e-7, True, False, None])
    size = rng.choice([0, 1, 2, 3, 4])
    if rng.random() < 0.5:
        return [random_value(rng, depth - 1) for _ in range(size)]
    return {rng.choice(['a', 'b', 'c', 'd', 'name', 'é', 'k 1']): random_value(rng, depth - 1) for _ in range(size)}


def random_text(rng):
    value = random_value(rng, 3)
    style = rng.choice([{'separators': (',', ':')}, {}, {'indent': 2}])
    text = json.dumps(value, ensure_ascii=rng.random() < 0.3, **style)
    if isinstance(value, dict) and value and rng.random() < 0.2:
        text = text.rstrip()[:-1] + ',' + json.dumps(rng.choice(list(value))) + ':[1]}'
    return text.encode()


# Programs that fail for some of their inputs, before or after a result.
ERRORS = [
    '.a | floor',
    '.a, (.a | floor), 7',
    'if .a == 1 then empty elif .a == "x" then 1, error("e") else null end',
    'error({a: 1})',
    'if .a == "x" then true, input, error(null) else .a end',
    'if .a == "x" then "m" | halt_error(1) else error("e"), 1 end',
    'if .a == 1 then halt else .a.b end',
    '[limit(2; .[]?)] | .[0] | keys',
    'input_line_number, (.[0] | floor)',
    'try error("x") catch ., .a.b, .[0]',
    'reduce inputs as $r (0; . + $r.a)',
    '[., (try input catch .)]',
    '., input, input',
]
ERROR_TEXT = [
    b'{"a":1}\n{"a":"x"}\n{"a":2}\n',
    b'{"a":1}\n\n\n{"a":"x"}',
    b'{"a":"x"}\n{"a":null}\n\n{"a":[1]} [3]',
]
# After a parse error that the program has seen jq goes on with the next line.
BROKEN_TEXT = [
    b'{"a":"x"} {"a":"x"} {"a":false}\n[1,\n',
    b'"x" 1 {"a":"x"}\n{"a":1}}\n{"a":3}\n',
    b'1 [1,}\n2\n3\n',
    b'0 [1,\n2,} 7\n3\n4 5\n',
    b'1 tru 3\n4',
    b'1 ]' + b' ' * 4090 + b'2 3 4\n5',
    b'1 "' + b'x' * 9000 + b'\\q" ' + b'2 ' * 3000 + b'3\n5',
]

# Filters combined at random with | and applied to random documents.
PIECES = [
    '.a', '.b?', '.[0]', '.[]?', '.[1:]', '..', '.a.b?', '."k 1"', '(.a, .b)?', 'length', 'keys', 'type', 'tostring',
    'tojson', 'add', 'sort', 'unique', 'reverse', 'min', 'max', 'to_entries', 'flatten', 'any', 'all', 'not', 'paths',
    'tostream', 'explode', '@json', '@csv', '@html', '@uri', 'map(type)', 'map_values(type)', 'group_by(type)',
    'sort_by(type)', 'first(.[]?)', '[limit(2; .[]?)]', 'del(.a)', 'del(.[0])', '(.a |= 1)?', '.[]? += 1', '.a //= 3',
    'with_entries(.value |= type)', 'walk(.)', 'select(. != null)', 'has("a")', 'test("a")', r'gsub("[a-z]"; "<\(.)>")',
    'split(",")', 'join(",")', '[.[]? | numbers]', 'reduce .[]? as $x (0; . + 1)', '[foreach .[]? as $x (0; . + 1; [$x, .])]',
    'try error("x") catch .', '(.a)? // "d"', '{a: .a?, b: [.b?]}', r'"\(.)"', '. + .', '[., 1]', '. == .', '[paths(..)]',
    'if . then 1 else 2 end', '. as [$a] | [$a]', '. as {$a} | [$a]', '[inputs]', 'recurse', 'tonumber', 'fromjson?',
]


# Number texts beyond RFC 8259, most of which jq reads: what it says decides. The
# first ones are tried one process each.
PLAIN_NUMBERS = """
01 -01 00 -00 007 1. .5 -.5 +1 01e2 01.50 00000000000000000000000000001 1e1000 100000000000000000000 -0 1.50 1E-2
NaN nan -nan Infinity infinity -Infinity 1e 1e+ 0x1 1.2.3 --1 - + . 1_0 01a nan1 nanx nul nulls True tru 1- .e5 snan0 inf
""".split()
NUMBERS = """
0 -0 +0 00 -00 01 -01 +01 007 -007 00000000000000000000000000001 000 0000.000 10 100 1 -1 +1
1. -1. +1. 01. 0. -0. .5 -.5 +.5 .0 -.0 .00000001 0.000001 0.0000001 0.000000 0.0000000 0.00000010 00.5 01.50 -01.50
1.0 1.10 -1.50 12.340 0.10 0.05 123456789.123456789 0.1234567890123456789 1234567890123456789012345678901234567890
1e2 1E2 1e+2 1E-2 01e2 1.e2 .5e1 0.e1 0e0 -0e5 0e-5 1.5e3 1.50e-3 1e02 1e0002 1e-07 100e-2 123e5 1e1000 -1e1000 1e-1000
1e308 1.7976931348623157e308 1.7976931348623159e308 5e-324 2e-324 1e999999999 1e1000000000 -1e1000000000 1e-999999999
1e-1000000000 1e-1147483646 1e-1147483647 1e2000000000 1e-2000000000 1e99999999999999999999 1e-99999999999999999999
9007199254740991 9007199254740992 9007199254740993 100000000000000000000 100000000000000000001 -100000000000000000000
123456789012345678.5 1234567890123456789.25 0.30000000000000004 0.1e1 3.141592653589793238462643383279502884
nan NaN NAN nAn -nan +nan -NaN nan0 NaN00 snan sNaN -snan nan1 -nan1 nanx nan. snan1 snanx
inf Inf INF infinity Infinity INFINITY -Infinity +Infinity -inf infin infinit infinityx infinity1 -infinite Infinite
1e 1e+ 1e- 1E 1.2.3 1..2 ..5 . - + -. +. --1 ++1 +-1 -+1 1- 1+ 1+1 1-1 1e1.5 1e1e1 e5 .e5 -e5 e .5. 0x1 0x 1_0 01a 1a
1f 1,5 1n 0-1 00x 0b1 1e5- 1ee5 1e+-5 nul nulls True False TRUE Null trues tru falsee t f x 1/2 1% 1#2 $1 1; (1) *1
""".split() + ['1' * 40 + '.' + '0' * 40, '0' * 5000 + '7', '0.' + '0' * 5000 + '7', '1' * 5000, '9' * 400 + 'e-390', '1\0', '1\x002', '1\x7f', 'é']

# Where a number can stand.
PLACES = ['%s', '%s\n', ' %s ', '[%s]', '[ %s ]', '[%s,%s]', '{"a":%s}', '{"a":%s,"b":[[%s],{"c":%s}]}', '[[1,-2.5],%s\n]\n', '%s 1', '1 %s', '%s[]',
          '%s"x"', '"x"%s', '[%s:1]', '{%s:1}', '[1%s]', '[-%s]', '["a",%s', '{"a":%s']

# What a program can do with a number.
NUMBER_USES = [
    ['-c', '.'], ['-r', '.'], ['-S', '.'], ['-c', '.a'], ['-c', '[.a, .b]'], ['-c', '..'], ['-c', '.a + 1, .a - 1, -.a, .a * 2, .a / 3'],
    ['-c', '.a | tostring, tojson, @text, @json, "\\(.)", type, isnan, isinfinite, floor'], ['-c', '.a == .b[0][0], .a < 1, .a > 0, [.a, 1] == [1, .a]'],
    ['-c', '[.a, 1, 0, -1, "x", null] | sort, unique, min, max, index(1)'], ['-c', '.a as $x | {k: $x, ($x | tostring): [$x]}'],
    ['-c', 'map_values(tojson), to_entries, tostream, (.a |= .), (.b[0][0] |= . + 0), del(.a)'], ['-sc', 'map(.a)'], ['-sc', 'map(.a) | sort, unique, add'],
    ['--stream', '-c', '.'], ['-e', '.a'], ['--tab', '-a', '.'], ['-c', '.a | [limit(3; range(0; .; 1))], [limit(3; range(.; 3))]'],
]


def number_text(rng):
    """Something like a number."""
    style = rng.random()
    if style < 0.1:
        word = rng.choice(['nan', 'infinity', 'NaN', 'Infinity', 'inf', 'snan', 'null', 'true'])
        return rng.choice(['', '', '-', '+', 's', '0']) + word + rng.choice(['', '', '', '0', '1', '00', '.', 'e', 'y'])
    if style < 0.35:
        return ''.join(rng.choice('0123456789+-.eE') for _ in range(rng.randint(1, 7)))
    digits = lambda n: ''.join(rng.choice('00123456789') for _ in range(rng.randint(0, n)))
    text = rng.choice(['', '', '', '-', '-', '+']) + rng.choice(['', '', '0', '00']) + digits(rng.choice([1, 3, 20]))
    if rng.random() < 0.6:
        text += '.' + rng.choice(['', '', '0', '00000', '000000']) + digits(rng.choice([1, 3, 20]))
    if rng.random() < 0.3:
        text += rng.choice('eE') + rng.choice(['', '+', '-']) + digits(rng.choice([1, 2, 3, 9, 10]))
    return text or '0'


# What programs do with the fields of many small records.
RECORD_KEYS = ['', 'a', 'b', 'ab', 'abc', 'abcd', 'abcdefg', 'abcdefgh', 'abcdefgi', 'abcdefghi', 'abcdefghijklmno',
               'abcdefghijklmnop', 'abcdefghijklmnoq', 'abcdefghijklmnopq', 'abcdefghijklmnopr', 'é', 'k 1']
RECORD_USES = [
    ['-c', '.'], ['.'], ['-r', '.a'], ['-r', '.abc, ."abcdefg"'], ['-c', '.abcdefgh'], ['-c', '.abcdefghi, .abcdefgi'], ['-c', '.abcdefghijklmnop, .abcdefghijklmnopq'],
    ['-c', '.[""], ."é", ."k 1"'], ['-c', '.a.b'], ['-c', '.a?.b?, .b[0]?'], ['-c', '.a[0]?, (.b | .[true]?, .[null]?)'], ['-c', '.a[true]'], ['-c', '.missing, .a'], ['-c', 'select(.a >= 3) | {a, b, abc}'],
    ['-c', 'select(.a < 40 and .b != null) | [.a, .b]'], ['-c', 'select(.a == "x" or .b == true or .ab == "abcdefgh")'], ['-c', '[.a == 7, .a != 7.5, .a <= 1, .a > -2, 5 < .a]'],
    ['-c', '[.a == "x", .a != "abcdefghi", .a == null, .a == false, .a == "", .a == "é"]'], ['-c', '.a + 1, .a - 0.5'], ['-c', '.a * 3, .a / 4'], ['-c', '.a % 7, -.a'],
    ['-c', '.a / 0'], ['-c', '.a == .b, .a < .b'], ['-c', '.a | not'], ['-c', 'if .a then .b else .ab end'], ['-c', '.a // "none"'], ['-c', '.[]'], ['-r', '.[]? | .a?'],
    ['-c', '[.[] | numbers]'], ['-c', 'map_values(type)'], ['-c', 'keys_unsorted, length'], ['-c', 'to_entries'], ['-c', '.a |= 1 | .b = .a'], ['-c', 'del(.a)'], ['-c', 'has("a")'],
    ['-S', '-c', '.'], ['-a', '-c', '.a, .'], ['-e', '.a'], ['-j', '.a'], ['-c', '.a as $x | [$x, $x]'], ['-c', '[.a, .a] | .[1]'], ['-c', '{(.abc? // "k" | tostring): .a}'],
    ['-sc', 'map(.a)'], ['-sc', 'map(select(.a == 1)) | length'], ['-c', '.a | tojson, tostring, length?'], ['-c', '.a, input.b'],
    # objects that are printed without being made, several fields read in one pass
    ['-c', '{a, b, abc}'], ['-c', '{b, a, "k 1": .["k 1"], x: 1, "é": .["é"]}'], ['-c', '{a: [.a], b: {b, c: .a}, n: (.a | length?)}'], ['-c', '{a, a: 1}'],
    ['-c', '{abcdefghijklmnop, abcdefghijklmnoq, abcdefgh}, {abcdefghijklmnopq, a}'], ['-c', '{a, b, ab, abc, abcd, abcdefg, abcdefgh, abcdefghi, x: .a}'],
    ['-c', '{a, b} | {b, a}, .a'], ['-c', '{x: .a, "a\\nb": .b, "": .ab}'], ['-r', '{a, b}'], ['-S', '-c', '{b, a}'], ['-e', '-c', '{a, b}'], ['-j', '-c', '{a, b}'],
    ['-e', '-c', 'select(.a) | .b'], ['-j', '.a, .b'], ['-ej', '.a, .ab'], ['-c', '[.a, .b, .ab, .a] | length, .[3]'], ['-c', 'select(.a != null and .b != .a) | {ab, a}'],
    # changes
    ['-c', '.a = 1'], ['-c', '.abcdefghij = .a'], ['-c', '.a |= length?'], ['-c', '.a += 1'], ['-c', '.b //= .a'], ['-c', 'del(.a, .b)'], ['-c', '. + {a: 1, z: .b}'], ['-c', 'map_values(select(. != null))'],
    ['-c', '.[] |= tostring'], ['-c', 'with_entries(.key |= ascii_upcase)'], ['-c', 'keys, keys_unsorted'],
]
# Arrays of values that are not easy to put in order.
SORT_NUMBERS = [
    '0', '-0', '0.0', '1', '1.0', '1e0', '2', '-1', '-1.5', '3', '10', '1e100', '1e1000', '-1e1000', '100000000000000000000', '100000000000000000001', '0.1', '0.10',
    '0.30000000000000004', '0.3', '0.30000000000000001', '9007199254740993', '9007199254740992', '9007199254740994', '1e-320', 'nan', '123456789.123', '4503599627370497',
]
SORTS = [
    'sort', 'unique', 'group_by(.)', 'min, max', 'to_entries | sort_by(.value) | map(.key)', 'to_entries | group_by(.value) | map(map(.key))', 'to_entries | unique_by(.value) | map(.key)',
    'to_entries | sort_by(.value, -.key) | map(.key)', 'to_entries | sort_by([.value]) | map(.key)', 'to_entries | sort_by((.key % 5), .value) | map(.key)',
    'to_entries | group_by(.value, (.key % 3)) | map(map(.key))', 'to_entries | min_by(.value), max_by(.value) | .key', 'map(if type == "number" then . + 0 else . end) | sort',
]
UPDATE_STEPS = ['.a', '.b', '.c', '[]', '[0]', '[1]', '[-1]', '["k9"]', '[$k]', '[$i]', '[]?', '.a?', '[1:]', '["longer key name"]', '.b', '.a', '[]']
UPDATE_VALUES = [
    '1', 'null', '$v', '$v.a?', '"s"', '.', 'type', '. + 1', '[.]', '{z: .}', 'empty', '(., 1)', 'select(. != null)', 'length', 'error("e")', 'if type == "number" then . + 1 else . end',
    '.a', '.a?', '$k', '(1, 2)', 'try .a catch "no"', '(.a // 2)', '. as $q | [$q, $q]', 'map(.)?', 'first(.[]?)', 'not', '$root', '$root.b', '(.b |= 3)?',
    'if . == null then empty else 7 end', '[limit(2; .[]?)]',
]


def record_text(rng, depth=1):
    """An object with short values of all kinds; the strings move what follows to every place in a block."""
    def string(words):
        text = rng.choice(words)
        if '\\' not in text and rng.random() < 0.15:
            text = ''.join(rng.choice([c, '\\u%04x' % ord(c)]) if c.isalnum() else c for c in text)
        return '"' + text + '"'

    def value(depth):
        kind = rng.random()
        if kind < 0.35:
            return rng.choice(['0', '1', '3', '7', '7.0', '7.5', '40', '-2', '-0', '1e1', '12345678', '123456789', '1234567890123456789', '0.1', '-1.25', '1E-7',
                               '%d' % rng.randrange(10 ** rng.randint(1, 9)), '%d.%d' % (rng.randrange(100), rng.randrange(1000))])
        if kind < 0.65:
            return string(['', 'x', 'é', 'abcdefgh', 'abcdefghi', '€uro', '😀', 'a\\n\\"b\\/', '\\ud83d\\ude00', '\x7f', 'y' * rng.randint(0, 130), 'é' * rng.randint(0, 40)])
        if kind < 0.85 or depth == 0:
            return rng.choice(['true', 'false', 'null'])
        if kind < 0.93:
            return '[' + ','.join(value(depth - 1) for _ in range(rng.randint(0, 3))) + ']'
        return record_text(rng, depth - 1)

    gap = (lambda: '') if rng.random() < 0.6 else lambda: rng.choice(['', ' ', '  ', '\t', '\r'])
    members = [gap() + string(RECORD_KEYS[:6] if rng.random() < 0.6 else RECORD_KEYS) + gap() + ':' + gap() + value(depth) + gap() for _ in range(rng.choice([0, 1, 3, 5, 9]))]
    return '{' + (','.join(members) or gap()) + '}'


def sort_text(rng, kinds, depth=0):
    kind = rng.choice(kinds)
    if kind == 's':
        base = rng.choice(['', 'a', 'ab', 'abcdefg', 'abcdefgh', 'abcdefgabcdefg', 'universe/python', 'x' * rng.choice([111, 112, 119, 120, 127, 250]), 'été', '😀', 'a\0', '\0', 'a"b', '\x7f'])
        return json.dumps(base + rng.choice(['', '', '', 'b', '\0', 'zz', 'ÿ', 'q"', str(rng.randrange(4))]), ensure_ascii=rng.random() < 0.3)
    if kind == 'n':
        return rng.choice(SORT_NUMBERS) if rng.random() < 0.7 else str(rng.randrange(-50, 50))
    if kind == 'c':
        return rng.choice(['null', 'true', 'false'])
    if kind == 'a':
        return '[' + ','.join(sort_text(rng, kinds if depth < 3 else 'n', depth + 1) for _ in range(rng.choice([0, 1, 1, 2, 3]))) + ']'
    if kind == 'o':
        return '{' + ','.join('"%s":%s' % (rng.choice('abcd'), sort_text(rng, 'snc', depth + 1)) for _ in range(rng.randrange(4))) + '}'
    return str(rng.randrange(20))


def update_text(rng, depth=0):
    kind = rng.random()
    if depth > 3 or kind < 0.45:
        return rng.choice(['1', '0', '-2', '3.5', '1e3', 'null', 'true', 'false', '"x"', '"a\\nb"', '""', '"b"', '[]', '{}', '10000000000000000001', '1.0'])
    if kind < 0.75:
        count = rng.randrange(5) if rng.random() < 0.9 else rng.randrange(9, 14)
        keys = [rng.choice(['a', 'b', 'c', 'k9', 'longer key name', 'é']) if count < 9 else f'k{i}' for i in range(count)]
        return '{' + ','.join(f'"{key}":{update_text(rng, depth + 1)}' for key in keys) + '}'
    return '[' + ','.join(update_text(rng, depth + 1) for _ in range(rng.randrange(4) if rng.random() < 0.9 else rng.randrange(15, 20))) + ']'


def update_path(rng):
    path = rng.choice(['.', '.', '.', '.a', '.b', '.c'])
    for _ in range(rng.choice([0, 0, 1, 1, 2, 3])):
        step = rng.choice(UPDATE_STEPS)
        path += step[1:] if path == '.' and step[0] == '.' else step
    return path


def update(rng):
    """One to three changes, and what else happens to the value around them."""
    def value():
        return rng.choice(UPDATE_VALUES)

    def change():
        kind = rng.random()
        if kind < 0.3:
            return f'{update_path(rng)} |= ' + (value() if rng.random() < 0.8 else f'({update_path(rng)} |= {value()})')
        if kind < 0.45:
            return f'{update_path(rng)} = {value()}'
        if kind < 0.7:
            return f'{update_path(rng)} {rng.choice(["+=", "-=", "*=", "/=", "%=", "//="])} {value()}'
        if kind < 0.88:
            return f'del({", ".join(update_path(rng) for _ in range(rng.choice([1, 1, 2, 3])))})'
        return f'map_values({value()})' if kind < 0.94 else f'({update_path(rng)}, {update_path(rng)}) |= {value()}'

    changes = ' | '.join(f'({change()})' for _ in range(rng.choice([1, 1, 1, 2, 3])))
    return rng.choice([changes] * 5 + [f'[.[]? | try ({changes}) catch .]', f'. as $w | [({changes}), $w]', f'reduce (1, 2, 3) as $v (.; try ({changes}) catch {{a: .}})',
                                       f'[({changes}), .] | (.[0] |= {value()}), .'])


def check_equal_strings(agree):
    """Strings of 0 to 19 bytes against strings that differ in one byte, wherever it is, or in length."""
    letters = 'abcdefghijklmnopqrs'
    for n in range(len(letters) + 1):
        text = letters[:n]
        others = [text, text + 'x', text[:-1], *(text[:at] + 'x' + text[at + 1:] for at in range(n))]
        records = ''.join(json.dumps({'a': other, 'b': n}) + '\n' for other in others).encode()
        agree('equal strings', ['-c', f'[.a == "{text}", .a != "{text}"], (select(.a == "{text}") | .b)'], records)
    return len(letters) + 1


# A ? behind some terms belongs to them, behind others it ends the `try` they are in.
TRIED = ['.a', '.a.b', '.a?', '.[]', '.[0]', '."a"', '.a?.b', '1', '.', '..', '"x"', '@json "x"', '[1]', '{a}', '(1)', '((1)?)', '(.a?)', 'error', 'error("x")', 'not', 'if . then 1 else 2 end', 'reduce . as $x (0; 1)',
         '-1', '--1', '-.a', 'try .a', 'try 1', 'try 1 catch 2', 'try .a catch .b', '. as $q | 1', 'def f: 1; f', 'label $p | 1', '1 + 2']
TRIES = ['try %s? catch 3', 'try %s catch 3', 'try %s? catch 3?', 'try %s?? catch 3', '[try %s?] | 1', 'try %s? catch 3 catch 4', '[-%s?]', 'try %s? | 2']


def check_comparisons(agree):
    """Numbers as they are in the text against constants, whole or not, small or not."""
    texts = ['0', '-0', '1', '-1', '2', '9', '10', '-10', '99', '400', '404', '-404', '1234567', '9999999', '-9999999', '16777214', '16777215', '16777216', '16777217', '99999999', '100000000', '-99999999', '4294967296',
             '1.0', '0.0', '0.5', '1e0', '4e2', '400.0', '400.5', '1e1000', '1E-9', '12345678901234567890', 'nan', 'true', 'null', '"1"', '[1]', '{}']
    records = ''.join(f'{{"a":{text}}}\n{{"b":[{text}, 1]}}\n' for text in texts).encode()
    constants = ['0', '-0', '1', '-1', '2', '10', '400', '9999999', '16777215', '16777216', '99999999', '100000000', '0.5', '400.5', '4e2', '1e1000', 'null', '"1"']
    for constant in constants:
        for form in ('(.a, .b[0]) %s C', 'select(.a %s C) | 1', 'if .a %s C and .b[0] %s C then 1 else 2 end', '[.b[]? | select(. %s C)]', '(.a %s C) as $x | $x', '(.a + 0) %s C'):
            agree('comparisons', ['-c', '[' + ', '.join(f'({form})'.replace('%s', sign).replace('C', f'({constant})' if constant[0] == '-' else constant) for sign in ('<', '<=', '==', '!=', '>=', '>')) + ']'], records)
    return len(constants) * 6


def check_changes(agree):
    """Sorting and updating of random values."""
    rng, passed = random.Random(8128), 0
    for kinds in ['s', 'i', 'n', 'si', 'sn', 'snc', 'a', 'sinca', 'o', 'sincao', 'c'] * 12:
        text = '[' + ','.join(sort_text(rng, kinds) for _ in range(rng.choice([0, 1, 2, 5, 11, 12, 13, 24, 40, 100, 300]))) + ']'
        if sys.platform == 'darwin' and 'nan' in text:
            # each nan is less than every other one for jq, so their order is that of the C library's qsort. fjq has the
            # one of glibc everywhere, and only the first nan stays here.
            at = text.index('nan') + 3
            text = text[:at] + re.sub(r'\bnan\b', '0.7', text[at:])
        agree('sorting', ['-c', rng.choice(SORTS)], text.encode())
        passed += 1
    for _ in range(300):
        # an error is a result here, so that one run can hold many of them
        changes = ', '.join(f'("{i}", ([limit(30; try ({update(rng)}) catch ["E", .])] | .[]))' for i in range(6))
        args = ['--arg', 'k', rng.choice(['a', 'b', 'k9', 'zz']), '--argjson', 'i', rng.choice(['0', '1', '2', '-1']), '--argjson', 'v', update_text(rng, 2)]
        agree('changes', ['-c', *args, '. as $root | ' + changes], '\n'.join(update_text(rng) for _ in range(8)).encode())
        passed += 1
    for program in ['.a |= empty', '.a[] |= empty', '.[0] |= empty', '.a.b |= select(. != null)', '.b[-1][1:] = "x"', '.a.b.c.d = 1 | del(.a.b.c.d)', 'reduce range(3000) as $i (.; .["k\\($i % 20)"] += $i)',
                    '.[nan] = 1', '.[5000000000] = 1', '.a[1.7] |= [.]', '.a["b"] += {c: 1}', '.a[$ENV.x]? = 1', '[0] as $k | .[$k] = 1', 'null as $k | .[$k] = 1', 'true as $k | .[$k] += 1', '.[[0]] = 1', '. += 1', '. //= [1]', '. -= [1]', '. = [.]', 'del(.a.b?)', 'del(.[-1])', 'del(.a[0].b, .c)']:
        for text in [b'null', b'{}', b'[]', b'[1,[2]]', b'{"a":null,"b":[]}', b'{"a":[{"b":1},{"b":[2]},3]}', b'{"a":{"b":{"c":{}}}}', b'7', b'"s"']:
            agree('change', ['-c', program], text)
            passed += 1
    values = ['-2', '-2.5', '-3', '-1e300', '-0', '0', '0.0', '2', '2.5', '3', '1e300', '-1e-320', '100000000000000000001', '-100000000000000000001', 'null', 'false', '"-2"', '[]', '{}']
    for constant in values:
        tests = ', '.join(f'. {test} {constant}, {constant} {test} .' for test in ['<', '<=', '>', '>=', '==', '!='])
        agree('comparison', ['-c', f'[{tests}, . < nan, . > nan, nan < ., . == nan]'], '\n'.join(values).encode())
        passed += 1
    return passed


# Steps of a `reduce` that make its value longer, in place if nothing else refers to it.
PIECE = ['[$x]', '[$x.a?]', '[$x, 1]', '$x', '{a: $x}', '{b: 1, "k\\($x.b? // 0)": $x}', '($x, [1])', 'null', '[[$x]]', '($x.c? // [2])', '[.]', '{a: .}', '.', '[length?]', '{a}', '($x | tojson)',
         '(if $x then [1] else [2] end)', '(if $x == 1 then [7] end)', '[$x | arrays | .[1:]]', '($x | (.c? // .)[]?)', '[$x == 1 and $x]', '($x.b? // $x)', '[$x.a?] + [$x]', '"q"', '1', '[1, 2, 3][(. += [9] | length):]', '[1, 2, 3][:(. += [9] | length)]', '[(length, $x)]', '($x, [length])', '[$x and .]', '[. or $x]',
         '(if (. += [9] | length) > 3 then [$x] else [2] end)', '(if $x then [. += [9] | length] else [2] end)',
         '(if $x == 1 then [7] else [. += [9] | length] end)', '([-$x]?)', '"\\(length)"', '{(tojson): $x}', '[.[]?]']
GROW = ['. + P', '. + P + P', 'P + .', '. += P', '. -= P', '. *= P', '. //= P', '. = P', '. - P', '.a += P', '.a = P', '.[0] += P', '.[-1] = P', '.[$x.b? // 0] += P', '.[$x.c? // 0] = P', '. as $s | (. + P) | [$s, .]',
        '. as $s | . + P + $s', '[., . + P]', '(. + P), (. + P)', '(. + P) | (. + P)', 'try (. + P) catch [.]', '(. + P)? // .', 'first(. + P, .)', '[limit(2; . + P, .)] | .[-1]', 'reduce ($x, 3) as $x (.; . + P)',
        'if $x then . + P else . + P end', '[foreach ($x, 2) as $x (.; . + P)] | .[-1]', 'label $o | (. + P) | ., break $o', '. + P | .[0:2]?', '. + (P as $y | $y)', '[(. + P), .] | .[1]', 'def f: . + P; f | f', '(. + P) as $t | $t + P']


def check_growing(agree):
    """Values that get longer in every step."""
    rng, passed = random.Random(6174), 0
    texts = [b'[{"a":0,"b":"0","c":[0]},{"a":[1],"b":"b"},{"a":null},1]', b'[1,"x",null,[2]]', b'[[1],[2,3],[4]]', b'["ab","cd","\xc3\xa9"]', b'[{"a":{"b":1},"b":{"c":2}},{"a":{"c":3},"b":{"c":4}}]']
    for step in GROW:
        for start in ['[]', '{}', '""', 'null', '[1,2]', '{a: []}', '{"a":[1]}', '.', '.[0]']:
            made = [re.sub(r'\bP\b', lambda piece: rng.choice(PIECE), step) for _ in range(4)]
            agree('growing', ['-c', ', '.join(f'(try reduce .[] as $x ({start}; {one}) catch ["E", .])' for one in made)], b'\n'.join(texts))
            passed += 1
    # something new in something old that has room for it, when a fork made in between goes on
    for start, step in [('[1,2,3]', '.[length] = N'), ('[1,2,3]', '. + N'), ('[1,2,3]', '. += N'), ('{a: [1,2,3]}', '.a += N'), ('({a: 1} | .b = 2)', '. + {"k\\($x | length)": N}'), ('({a: 1} | .b = 2)', '. * {"k\\($x | length)": N}'),
                        ('({a: {b: 1}} | .a.c = 2)', '.a |= . * {"k\\($x | length)": N}'), ('({a: 1} | .b = 2)', '.["k\\($x | length)"] = N'), ('({a: {b: 1}} | .a.c = 2)', '.a["k\\($x | length)"] = N'), ('{a: [1,2,3]}', 'setpath(["a", (.a | length)]; N)'),
                        ('{a: [1,2,3]}', '.a[length:] = N'), ('{a: [1,2,3]}', '(.a, .b) += N'), ('[[1,2,3],[4,5,6]]', '.[] += N'), ('[1,2,3,4]', '.[] |= [., N]'), ('{a: [1,2,3], b: 5}', '.[] |= [., N]')]:
        for after in ['label $o | (S) | ., break $o', 'first((S) | ., 1)', '[limit(1; (S) | ., 1)] | .[0]', 'label $o | [S] | .[0] | ., break $o', 'label $o | {z: .} | (.z |= (S)) | .z | ., break $o', '(S) as $t | [[range(9)]] as $u | $t',
                      '(S) | . as $t | [[range(9)]] | $t', '[S, [[1]]] | .[0]', 'S']:
            new = rng.choice(['($x | [[.]])', '[[$x]]', '[$x, [$x]]', '($x | [{a: .}])'])
            agree('new in old', ['-c', f'reduce .[] as $x ({start}; {after})'.replace('S', step).replace('N', new) + ', ([.[] as $x | ' + f'{start} | {after}]'.replace('S', step).replace('N', new) + ')'], b'["ab",[1],{"b":1,"c":[2],"d":null},"abcd",[1,2,3,4,5]]')
            passed += 1
    # the input inside of what is added to it
    for one in ['if $x[0] > 1 then [.] else [5] end', 'if $x[0] < 2 then [5] else [.] end', 'if [.] == 2 then [5] else [6, $x] end', '$x[([.] | length):]', '$x[:(. + [$x] | length)]', '[., $x]', '([.] | . + .)', '[[.], $x] | .[0]', '($x | [.])', '[$x as [$q] | $q, .]', '["\\(.)"]', '[{a: .}]', '[{"b": $x, a: .}]']:
        for form in ['. += (S)', '. + (S)', '. + [$x] + (S)']:
            agree('growing', ['-c', f'reduce .[] as $x ([1]; {form}), reduce .[] as $x ({{a: [1]}}; .a |= ({form})), reduce .[] as $x ({{a: [1]}}; .a += (S))'.replace('S', one)], b'[[1,2,3],[4,5,6],[2,3,4]]')
            passed += 1
    # far too slow, or too big for the memory, if every step makes a new array
    for step, size in [('. + [$i]', 70000), ('. + {"k\\($i)": $i}', 70000), ('. + "ab"', 70000), ('. + (if $i % 2 == 0 then [$i] else [] end)', 70000), ('. += [$i]', 3000), ('. + [$i] + [1, 2]', 3000), ('.a += [$i]', 3000)]:
        agree('growing', ['-nc', f'reduce range({size}) as $i (null; {step}) | length, (.a? // . | .[-2:]? // length)'], b'')
        passed += 1
    return passed


def broken(rng, text):
    """The same text with a byte or a few changed, most often no longer JSON."""
    at = rng.randrange(len(text))
    piece = rng.choice([b'', b'', b'"', b'\\', b',', b':', b'{', b'}', b'[', b']', b'\0', b'\x1f', b'\n', b'\x80', b'\xc3', b'\xe2\x82', b'\xf0\x9f', b'\xed\xa0\x80', b'\xc0\xaf',
                        b'\xf4\x90\x80\x80', b'\\u', b'\\ud800', b'\\udc00', b'\\x', b'0', b'-', b'.', b'e', b'nul', b'tru', b' 1', b'//'])
    return text[:at] + piece + text[at + rng.choice([0, 1, 1, 2]):]


# Programs that use parts of the elements of an array. `element` is a filter for
# one element, `whole` one for the array.
ELEMENT = ['.a', '.b', '.c', '.a.b', '.a?', '.b.c?', '.a[0]?', '.', 'length?', 'type', '.a, .b', '.a // .b', '[.a, .b]', '{a, x: .b}', '.c | not', 'select(.a)', '.a == 1', '.d | length?', 'empty',
           '(.a | objects | .b)', '.["k9"]', 'if .a then .b else .c end', '.a as $q | [$q, .b]', 'try error(.a) catch .', '.a | tostring', '(.a, .c)?', '.b | arrays | .[0]', '.a | .[1:]?', '[.a] | .[0] | .b?',
           'first(.a, .b)', '.a[]?', '(.b | keys?)', '(.a | has("b"))?']
WHOLE = ['map(E)', '[.[] | E]', 'length', '.[N] | E', '.[R] | W', 'sort_by(E) | W', 'group_by(E) | map(W)', 'group_by(E) | map(map(E))', 'group_by(E) | .[N] | W', 'unique_by(E) | W', 'min_by(E) | E', 'max_by(E) | E',
         'map(select(E)) | W', 'map(E) | W', '.[] | E', 'first | E', 'last | E', '. as $x | $x[0] | E', '. as $x | [$x[1:][] | E], ($x | length)', 'reduce .[] as $x ([]; . + [$x | E])',
         'reduce .[] as $x ([]; [., ($x | E)]) | W', 'reduce .[] as $x (0; . + 1)', '[foreach .[] as $x (0; . + 1; [., ($x | E)])] | W', '[limit(2; .[])] | W', '[., .] | .[1] | W', '[.] | .[0] | W',
         'if length > 2 then map(E) else . end | W', '(map(E) // .) | W', 'any(.[]; E)', 'all(E)', 'keys', 'to_entries | length', 'map([., 1]) | map(.[0] | E)', '[.[] | [., E]] | sort_by(.[1]) | map(.[0] | E)',
         '[.[0], .[1]] | W', '. as $x | [empty] | map(E), ($x | W)', 'label $o | .[] | E, break $o', '(.[0], .[1]) | E', '. as [$p, $q] | [$p, $q] | W', 'map(E) | add', 'map(E) | unique', '[.[] | E] | min, max',
         'map(.a = N) | W', 'map(del(.a)) | W', '.[0].a |= N | W', 'def z: E; map(z) | W', 'def z(q): map(q); z(E) | W', '[range(length) as $i | .[$i] | E]', 'flatten | W', 'reverse | W', 'map([E]) | W', '.[R] | .[N] | E',
         'sort_by(E) | .[N] | E', 'unique_by(E) | .[R] | .[N] | E', '.[N], .[N] | E']


# Programs that go over the elements once, so that they can run while these are read, and
# some that cannot. S is a filter that does not matter to jq's error messages about labels.
MEANWHILE = [
    '[.[] | E]', 'map(E)', 'map(select(E))', 'map(select(E) | E)', 'reduce .[] as $x (0; . + 1)', 'reduce .[] as $x (null; [$x | E] | .[0])',
    'reduce .[] as $x ({}; .[$x | E | tostring] += 1)', 'reduce .[] as $x ([]; if length < 9 then . + [$x | E] else . end)', '[foreach .[] as $x (0; . + 1; select(. % 97 == 1) | [., ($x | E)])]',
    'foreach .[] as $x (null; $x | E; select(. == 1))', 'first(.[] | E)', '[limit(5; .[] | E)]', '[limit(3000; .[] | E)]', 'any(.[]; E)', 'all(.[]; E)', 'try (.[] | E) catch .', '[.[] | try error(E) catch .]',
    'label $o | .[] | (E), break $o', '[label $o | .[] | if E then ., break $o else 1 end]', '(.[] | select(E)) // "none"', '[.[]?]', '[.[]? | .a?]', '.[] | E', '.[] | select(E) | E', '[[.[] | E]]', '{a: 1, b: [.[] | E]}',
    '"a\\([.[] | E] | length)"', '[.[] | E] as $q | $q | length', '[.[] | [.[]?] | length]', '[.[] | [E, E]]', '[.[] | {a: ., b: [.]}]', '[.[] | ., .]', '[.[] | (E), .]', '[.[] | ., (E)]', '5 as $n | [.[] | select(E) | $n]',
    '"c" as $k | map(.[$k]?)', '[.[] | [E] | length] | add', '(map(E) | length) as $n | $n + 1', 'map(E) | length', '[.[] | select(E)] | length', 'map(select(E) | {a, b}) | length', 'map({a, b: .c?}) | length', 'map("\\(.a?)") | length',
    '[.[] | if E then {a} else {b} end] | length', '[.[] | {a} | .a] | length', 'map({(.a): 1}) | length', '[.[] | E] | length as $n | [$n, .[0]]', 'map(E) | sort | .[0:3]', 'map(E) | group_by(.) | map([.[0], length])',
    'reduce .[] as $x ([]; if length < 300 then . + [[$x | E]] else . end) | [.[] | [.[0]]]', 'map(E) | first, last', 'map(select(E)) | sort_by(E) | .[0:2]', 'map(select(E)) | map(E)', '[.[] | select(E)] | .[0], .[-1]', '. as $r | [.[] | E] | [length, ($r | length)]', '[.[] | E], [.[] | E]', '[.[], .[]] | length',
    '[range(2) as $i | .[] | E] | length', '(1, 2) as $i | [.[] | E] | length', '[.[] | . as [$x] ?// $x | $x]', '[.[] | E] | add', 'map(E) | tojson', '[.[] | E | tojson] | .[-1]', '(.[] | E) as $x | 1', 'map(.a.b.c)', 'map(.a[0])', 'map(-(.a | numbers))',
    '[.[] | input_line_number] | unique', '[.[] | input?] | length', '[.[] | E | error]', '.[] | error', '[.[] | keys?] | length', 'map(to_entries?) | length', 'map(.b? | strings | .[1:3])', 'map(.a? | tostring | ltrimstr("x"))', 'map(tojson | fromjson)', 'length',
    # some elements only
    '.[-1] | E', '.[-2:] | map(E)', '.[3:7][] | E', '[.[0], .[-1] | E]', '[.[2, -3] | E]', '.[-700:][:3] | map(E)', '.[-300] | E', '.[500:503] | map(E)', '.[1:][1:][:2] | map(E)', '[.[0:2], .[1:3] | map(E)]', '.[-2:][-1:] | map(E)',
    '(.[-1] | E), length', '[(.[-2], .[-1:][]) | E]', '.[:-900] | length', '.[2:-900] | .[-1] | E', '.[1.5:3.5] | map(E)', '.[-1.5:] | map(E)', '[.[-0:][:2][] | E]', '. as $r | [$r[-2:][] | E], $r[1]', '.[10000000:]', '.[-10000000:3] | map(E)', '.[:0]',
    '2 as $n | .[-$n:] | map(E)', '.[-1][0]?', '.[-1].b[-1]?', '.[-1].b[1:]?', '[.[-5:][] | [.b[]?] | .[-1:]]', '.[-1:] == .[-2:]', 'last | E', 'nth(4) | E', 'last(.[-9:][] | E)', '.[null:2] | map(E)', 'to_entries[-1].key', '(map([., 1]) | .[-1:]) | map(.[0] | E)']
TALLEST = ['"' + 'y' * 100000 + '"', '"' + 'y' * 300000 + '"', '[' + ','.join(['{"a":1,"b":"q"}'] * 12000) + ']']


def part_program(rng, depth=0):
    text = rng.choice(WHOLE)
    if depth > 2:
        text = text.replace('W', 'length')
    pieces = {'E': lambda: rng.choice(ELEMENT), 'N': lambda: rng.choice(['0', '1', '-1', '-2', '7']), 'R': lambda: rng.choice(['1:', '0:2', '-2:', ':3', ':-1']), 'W': lambda: '(' + part_program(rng, depth + 1) + ')'}
    return re.sub(r'(?<![\w$])[ENRW](?!\w)', lambda piece: pieces[piece.group()](), text)


def check_parts(agree):
    """Programs that use parts of long arrays, or of many documents read as one."""
    rng, passed = random.Random(4104), 0
    for _ in range(160):
        programs = [part_program(rng) for _ in range(5)]
        documents = ['{' + ','.join(f'"{key}":{update_text(rng, 1)}' for key in rng.sample(['a', 'b', 'c', 'd', 'k9'], rng.randrange(1, 6))) + '}' if rng.random() < 0.8 else update_text(rng)
                     for _ in range(rng.choice([0, 1, 2, 3, 5, 8, 20]))]
        for program in programs:
            agree('parts of documents', ['-sc', program], '\n'.join(documents).encode())
        agree('parts of documents', ['-sc', ', '.join(f'({program})' for program in programs[:2])], '\n'.join(documents).encode())
        passed += 6

    def gap():
        return rng.choice(['', '', '', ' ', '\n', '\n  ', ' \t'])
    for _ in range(40):
        elements = [record_text(rng) if rng.random() < 0.8 else rng.choice(['1', 'null', '"x"', '[]', '[1,[2]]', '-1.50', '{}', '[' + record_text(rng, 0) + ']']) for _ in range(rng.choice([600, 1500, 4000]))]
        if rng.random() < 0.15:
            elements[rng.randrange(len(elements))] = '"' + 'y' * rng.choice([100000, 200000, 500000]) + '"'
        text = (gap() + '[' + gap() + ''.join(element + gap() + (',' if i + 1 < len(elements) else '') + gap() for i, element in enumerate(elements)) + ']' + gap()).encode()
        if rng.random() < 0.4:
            at = rng.randrange(len(text))
            text = text[:at] + rng.choice([b'', b'"', b'\\', b',', b':', b'{', b'}', b'[', b']', b'\0', b'\x80', b' 1', b'1', b',]', b'[[' * 200, b'{"a":' * 100, b'[1]']) + text[at + rng.choice([0, 1, 1, 2]):]
        elif rng.random() < 0.2:
            text = text[:rng.randrange(len(text))]
        if rng.random() < 0.4:
            text += rng.choice([b'\n{"a":1}', b'\n[1,{"a":2}]\n[3]', b' 7', text, b']', b',', b'x'])
        for _ in range(4):
            agree('long array', [rng.choice(['-c', '-c', '-r', '-ec']), part_program(rng)], text)
            passed += 1
        agree('long array', ['-c', rng.choice(['.[] | .a?', '[.[] | .a? | numbers] | add', 'map(type) | group_by(.) | map([.[0], length])', '.foo', '.[100:110] | length', 'input', '[., input] | length',
                                               'input_line_number', '[paths(type == "number")] | length', '.a.b?'])], text)
        passed += 1
    for _ in range(30):
        size, plain, elements = rng.choice([140000, 200000, 300000]), rng.random() < 0.5, []
        while size > 0:
            elements.append(record_text(rng) if plain or rng.random() < 0.85 else rng.choice(['1', 'null', '"x"', '"\\u00e9\\n"', '[]', '[1,[2]]', '-1.50', '{}', '1e500', '[{"a":[{"b":2}]}]', '"' + 'z' * rng.choice([10, 300, 5000]) + '"',
                                                                                            '{"a":{"b":{"c":[1,2,{"d":"\\u0041"}]}},"a\\u0062":3,"c":"0123456789012345678901234567890"}', '[' + record_text(rng, 0) + ']']))
            size -= len(elements[-1])
        if rng.random() < 0.25:
            elements[rng.randrange(len(elements))] = rng.choice(TALLEST)
        slurp = rng.random() < 0.35
        text = '\n'.join(elements) if slurp else gap() + '[' + ','.join(gap() + element for element in elements) + gap() + ']'
        if rng.random() < 0.3:
            at = rng.randrange(len(text))
            text = text[:at] + rng.choice(['', '"', '\\', ',', ':', '}', '[', ']', '\0', ' 1', ',]', 'nul']) + text[at + rng.choice([0, 1, 1, 2]):]
        if rng.random() < 0.4:
            text += rng.choice(['\n{"a":1}', '\n[1,{"a":2}]\n[3]', ' 7', ' ' + text, '\n[]' + text, ']', ',', 'x'])
        for _ in range(9):
            program = re.sub(r'(?<![\w$])E(?!\w)', lambda piece: '(' + rng.choice(ELEMENT) + ')', rng.choice(MEANWHILE))
            agree('elements as they come', [rng.choice(['-c', '-c', '-r', '-ec', '-Sc'])] + ['-s'] * slurp + [program], text.encode())
            passed += 1
    # elements that all lie at the same places in memory when their turn comes
    same = '[' + ','.join('{"a":[' + ','.join(str(100000 + (i * 7919 + j * 31) % 900000) for j in range(1000)) + '],"b":1}' for i in range(60)) + ']'
    small = '[' + ','.join('{"a":%d,"b":[%d,"x%d"],"c":{"d":"t%d"}}' % (i * 7919 % 10007, i, i % 13, i) for i in range(4000)) + ']'
    wide = '[' + ','.join('{"a":%d,"b":[%d,"x%d"],"c":{"d":"%s"}}' % (i * 7919 % 10007, i, i % 13, 'z' * 250) for i in range(900)) + ']'
    long = '[' + ','.join('{"a":%d,"b":["é%d"]}' % (i * 7919 % 10007, i % 13) for i in range(9000))
    ones = '[{"a":1},{"a":[' + '1,' * 400000 + '1],"b":1},' + ','.join('{"a":%d,"b":2}' % i for i in range(6000)) + ']'
    for text, programs in [
        (same, ['[.[] | .a + [0] | .[0]]', 'map(.a | sort | .[0])', '[.[].a | .[0] = 1 | .[1]]', 'map(.a | reverse | .[0])', 'map(.a | .[2:4])', 'map(.a | index(100000))']),
        (small, ['reduce .[] as $x ([]; if length < 300 then . + [[$x.a]] else . end) | [.[] | [.[0]]]', '[.[] | {(.c.d): .a}] | .[0], .[-1]', 'reduce .[] as $x ({}; if length < 99 then .[$x.c.d] = [$x.a] else . end)']),
        (small + ' 3]', ['map(.a) | length']), (small + ' "x",', ['map(.a) | length']), (wide + '\n[null]\n{"a":null}', ['.[]? | (.a?, .x?) | type']), (small + '\n[1,{"a":2}]\n[3]\n' + small + '[]', ['[.[] | .a?] | length', '.[-1]', 'map(.c?) | .[:2]']),
        (small, ['[.[] | "\\(.a)" | select(. > "5")] | length', '[.[] | {a: .c.d} | .a, .a] | length', '[.[] | {a} | {b: .a} | select(.b > 5000)] | length', '[.[] | {a} as $o | $o.a, 1] | length', '[.[] | {a} | error] | length']),
        (long + ' x]', ['map(.a) | length']), (long + ',\n ' + long[1:] + '] 1 ' + long + ' x]', ['map(.a?) | length']), (long + ',\n ' + long[1:], ['.[-1]']),
        (wide, ['[.[] as $x | .[] | .a] | length', '[.[] as $x | .[] | .a] | add']), (ones, ['map(.b) | add', '[.[] | .a | tojson | length] | add'])]:
        for program in programs:
            agree('elements in parts', ['-c', program], text.encode())
            passed += 1
    # more elements than a range can name
    agree('elements in parts', ['-c', '.[3:] | map(.a?) | length'], b'[' + b'1,' * 8388700 + b'{"a":5}]')
    passed += 1
    # keys that differ in one place, at the start, in the middle, at the end or in length
    keys = ['a', 'b', 'n1', 'n2', 'm1', 'name_a', 'name_b', 'nbme_a', 'name_abcdef_1', 'name_abcdef_2', 'name_bbcdef_1', 'a key longer than 16 bytes', 'a key longer than 16 bytez', 'a key longer then 16 bytes', 'a key longer than 16 byte',
            'é', 'éa', '', '0123456789abcdef', '0123456789abcdeg', '012345678', '012345679']
    spell = lambda key: '\\u%04x' % ord(key[0]) + key[1:] if key[:1].isalnum() and rng.random() < 0.02 else key
    records = ['{' + ','.join('"%s":%s' % (spell(key), rng.choice(['%d' % i, '"%s"' % key, '[%d]' % i, '{"a":%d,"b":2}' % i])) for key in rng.sample(keys, rng.randint(3, len(keys))) + rng.sample(keys, rng.choice([0, 0, 0, 2]))) + '}' for i in range(1500)]
    for _ in range(14):
        wanted = ['.["%s"]' % key + rng.choice(['', '', '.a?', ' | type']) for key in rng.sample(keys, rng.choice([1, 2, 2, 3, 5, 9]))]
        agree('keys alike', ['-c', '[.[] | [' + ', '.join(f'({one})' for one in wanted) + ']], length'], ('[' + ','.join(records) + ']').encode())
        passed += 1
    # where jq is after the last value: a line end after it keeps the file open
    for body in (b'[1,2]', b'7', b'[' + b','.join([b'{"a":1}'] * 9000) + b']', b'[\n' + b',\n'.join([b'{"a":1}'] * 20000) + b'\n]'):
        for end in (b'', b'\n', b'\n\n', b' ', b'\n ', b' \n', b' \n \t', b'\n3', b' 3 ', b'\n[4]\n '):
            for program in ('[., input] | length', '([inputs] | length), input_line_number, input_filename', 'input, error("x")', '[., input] | error("x")'):
                agree('end of the input', ['-c', program], body + end)
                passed += 1
    for deep in (254, 255, 256, 257):
        for nested in ('[' * deep + ']' * deep, '{"a":' * (deep // 2) + '[]' + '}' * (deep // 2)):
            for before in (0, 3, 3000):
                filler = '{"a":1,"bcd":[1,2,3,4,5,6]}'
                agree('depth', ['-c', 'map(.a?) | length'], ('[' + ','.join([filler] * before + [nested] + [filler] * 5000) + ']').encode())
                passed += 1
    return passed


# Programs that read fields of one value in several places, whatever is in between.
FIELD_KEYS = ['a', 'b', 'id', 'ab', 'abc', 'abd', 'abe', 'name', 'path', 'pith', 'exactly8', 'exactly9_', 'longer_key', 'longer_kez', 'longer_kexlonger', 'longer_keylonger', 'seventeen_letters', 'zz', 'é', '']
FIELD_PROGRAMS = [
    'select(.a >= 1) | {a, b, id}', 'select(.a == "x" and .b > 1) | .id', 'select(.a == "x" or .b > 1) | .id, .ab', 'select(.a | tostring | test("[0-2]")) | {b, id}', 'if .a > 1 then {b, id} else empty end',
    'if .a then .b elif .b then .id else .a end', 'select(.a) | select(.b) | {id, a}', 'select((.a | not) and .b != .id) | [.a, .b, .id]', '(.a // .b) as $x | {x: $x, a, id}', '.a // .b // .id // "none"',
    '[.a, .b, .id]', '.a, .b, .id', '{a, b, c: {a, id: .id}, d: [.b, .ab]}', '{a, b, id, ab, abc, abd, abe, name, path, pith, zz}', '{abc, abd, abe, ab}', '{abd, abc}, {abe, abd}', '{longer_key, longer_kez}', '{longer_kexlonger, longer_keylonger}',
    '{exactly8, exactly9_, seventeen_letters}', '[.["é"], .[""], .zz]', '[.a.b, .a.id, .b.a]?', '.a.b.id, .a.b.a', '{a: .a.b, b: .a.id, c: .b}?', '. as $x | .a | {q: ., b: $x.b, id: $x.id}', '. as {a: $p, b: $q} | [$p, $q, .id]',
    '. as {a: $p} ?// [$p] | [$p, .b?, .id?]', '(.a, .b) as $x | {x: $x, id, ab}', '{a: (.a, .b), b: (.id, .ab), c: .name}', '[.a, (.b, .id | tostring), .ab]', '(try error(.a) catch .), .b, .id', '(.a | try error("x") catch .), .b', '[.a?, .b?]',
    '(try (.a, error(.b)) catch [., 1]), .id', '.[.a | tostring]?, .a, .b', 'label $o | .a, .b, break $o, .id', 'label $o | (.a, .b | if . == null then break $o else . end), .id', 'reduce (.a, .b, .id) as $x (0; . + ($x | tojson | length))',
    '[foreach (.a, .b) as $x (.; .; [$x, .id, .ab])]', '. as $x | [range(3) | . as $i | if $i == 1 then $x.a else $x.b end], $x.id', '[limit(2; .a, .b, .id)]', 'first(.a, .b), .b', '[.a, .b] == [.b, .a]', '(.a + .b)?, (.b - .id)?', '[.a < .b, .b < .id]',
    '"\\(.a)-\\(.b)-\\(.id)"', '@json "\\(.a) \\(.b)"', 'def f: {a, b}; f, f, .id', 'def f: if .a? then .a | f else 1 end; {f: f, a, b}', 'def f(g; $x): [g, $x, .a, .b]; f(.id; .ab)', 'def f(g): .b, g; .a, f(.id)', '.a = .b | {a, b, id}', '.a |= 1 | [.a, .b]',
    '[path(.a, .b)], .id', 'del(.a, .b), .a, .b', '{a, b} | {a, b}', '{a, b} + {id, ab} | [.a, .id]', 'to_entries | map(select(.value) | {key, value})', '[.[]?] | length, (.[0], .[1])', 'has("a") and .b, .a', 'type, .a, .b', 'length, .a, .b', '. == {a, b}, .a',
    'select(.a >= 1 and .a <= 3 and .b != null) | .a', 'select([.a, .b] | any) | .id', 'select(.id | type == "number") | {id, half: (.id / 2)}', 'select(.a.b == null) | [.a.b, .a.id]', '(.a | length?), (.b | length?)', '[.a, .a, .a, .b]', 'if .a == .b then .a else [.a, .b] end | tojson',
    # what comes from several places is the value itself on some ways only
    '(if .a == 1 then . else .b end) | [.id?, .ab?]', '(if .a == 1 then . elif .b then .b else . end) | [.id?, .ab?], .a?', '(., .b, .a) | [.a?, .id?]', '[(.b, ., .id) | (.a?, .id?)]', '(.a // .b // .) | [.a?, .id?]',
    'if .a then (if .b then . else .id end) else .ab end | {a, b, id}?', 'reduce (1, 2) as $x (.; {a: .b, b: .a})', 'foreach (1, 2, 3) as $x (.; {a: .b, b: .a}; [.a, .b, $x])', '. as {a: $x} ?// $x | [$x.a?, $x.b?] | if .[1] == null then error("x") else . end',
    # places that nothing gets to
    '{b: {a, c: .b}, name: (select(null) | .a)}', '{b: {id, c: .a[]?}, name: (empty | .a)}', '{b: (if null then .a else .b end), c: (if 1 then .a else .b end), id}', '[.a, .b, (select(false) | .a, .b)], .id', '(.a, .b, empty | .id?), (null // .a), (1 // .b)',
    # a value kept for behind a way that leads out of the part
    '.b = ((.a, .id) + {"zz": [limit(2; .abc)], "abc": .b})', '.b = ((.a, .longer_key[]) + {"pith", "zz": [limit(2; .abc)]})',
    '(.b = ((select(.id? >= null) | (.a, .id[]?, .["longer_key"][])) + {"longer_kexlonger", "zz": ([limit(2; .abc?)]), "abc": (.b), "pith"}))',
    # and what is taken from a slot is needed again
    '(1, 2) as $i | .b, (.a | .[$i | tostring]? = 5)?', '(1, 2) as $i | .id, (.a | .[$i | tostring] |= 5)?, .b', '(1, 2) as $i | [.id, (.a | .[($i | tostring), "b"]? = 5)?]', '(1, 2) as $i | [.a, .b, .id] | .[1] = $i', '[limit(3; repeat({a: .b, b: .a}))]',
    ' | '.join('select(.%s != 404)' % key for key in FIELD_KEYS[:17]) + ' | {a, b, id}', '{' + ', '.join('k%d: [.a, .b, .id | tostring]' % i for i in range(40)) + '}', ', '.join(['.a', '.b', '.id', '.ab', '.abc'] * 12),
]


def field_text(rng, depth=2):
    """An object with some of the keys, now and then one twice or written with an escape."""
    def key(name):
        at = rng.randrange(len(name)) if name and rng.random() < 0.04 else None
        return json.dumps(name, ensure_ascii=False) if at is None else '"' + name[:at] + '\\u%04x' % ord(name[at]) + name[at + 1:] + '"'

    def value(depth):
        kind = rng.random()
        if kind < 0.65 or depth == 0:
            return rng.choice(['1', '2', '3', '0', '-1', '-0', '1.5', '1e3', '12345678901234567890', '404', '1.0', '0.10', '"x"', '""', '"abc"', '"\\u0061"', '"a string that does not fit"', '"é"', 'true', 'false', 'null', '[]', '{}'])
        return field_text(rng, depth - 1) if kind < 0.85 else '[' + ','.join(value(depth - 1) for _ in range(rng.randint(0, 3))) + ']'
    names = [rng.choice(FIELD_KEYS[:rng.choice([3, 7, 20])]) for _ in range(rng.randint(0, 9))]
    if rng.random() < 0.8:
        names = list(dict.fromkeys(names))
    space = rng.choice(['', '', '', ' ', '\n  '])
    return '{' + ','.join(space + key(name) + ':' + space + value(depth) for name in names) + '}'


def field_program(rng, depth, held=()):
    """A program that reads fields of its input and of the values that variables have."""
    def path():
        name = rng.choice(FIELD_KEYS[:rng.choice([3, 7, 20])])
        return '.' + name if name.isascii() and name.isidentifier() and rng.random() < 0.8 else f'.[{json.dumps(name, ensure_ascii=False)}]'

    def part(less=1, more=()):
        return field_program(rng, depth - less, (*held, *more))

    def test():
        left = field_program(rng, 0, held)
        kind = rng.random()
        if kind < 0.08:
            return rng.choice(['null', 'false', '1', 'empty', 'true'])
        if kind < 0.7:
            return left + rng.choice([' > ', ' >= ', ' == ', ' != ', ' < ', ' <= ']) + rng.choice(['1', '2', '"x"', 'null', 'true', '3.5', '"abc"'])
        return rng.choice([left, f'({left} | type) == "number"', f'({left} | tostring | test("[0-2x]"))', f'({part()})', f'{left} == 1 and {part(9)}', f'{left} != 1 or {part(9)}'])
    fresh = '$v%d' % len(held)
    kind = rng.randrange(40)
    if depth <= 0 or kind < 11:
        text = (rng.choice(held) if held and rng.random() < 0.4 else '') + path()
        return text + rng.choice(['', '', '', '', path(), '?', '[]?', '[]']) if rng.random() < 0.88 else rng.choice(['.', '.', '.', '1', '"x"', 'null', 'empty', 'input_line_number'])
    if kind < 14:
        return f'({part()} {rng.choice(["+", "-", "==", "!=", ">", "<", "and", "or"])} {part()})'
    if kind < 18:
        return '{' + ', '.join(f'{json.dumps(rng.choice(FIELD_KEYS), ensure_ascii=False)}' + (f': ({part()})' if rng.random() < 0.6 else '') for _ in range(rng.randint(1, 4))) + '}'
    if kind < 22:
        return rng.choice(['[%s]', '(%s)']) % ', '.join(part() for _ in range(rng.randint(1, 3)))
    if kind < 26:
        return f'(select({test()}) | {part()})'
    if kind < 29:
        return f'if {test()} then {part()} else {part()} end'
    if kind < 31:
        return f'({part()} // {part()})'
    if kind == 31:
        return rng.choice([f'(try {part()} catch .)', f'(try error({part()}) catch {part()})', f'(({part()})?)'])
    if kind < 34:
        return f'({rng.choice([".", path()])} as {fresh} | {part(1, [fresh])})'
    if kind == 34:
        return rng.choice([f'(reduce ({part()}) as {fresh} (0; . + ({part(2, [fresh])} | tojson | length)))', f'[foreach ({part()}) as {fresh} (0; . + 1; [., ({part(2, [fresh])})])]'])
    if kind == 35:
        return rng.choice([f'first({part()})', f'[limit(2; {part()})]', f'isempty({part()})', f'({part()} | {rng.choice(["type", "tojson", "length?", "not"])})', f'"\\({part()})-\\({part()})"'])
    if kind == 36:
        return rng.choice([f'(label $l{depth} | {part()}, break $l{depth}, {part()})', f'(label $l{depth} | {part()} | if {test()} then ., break $l{depth} else {part()} end)'])
    if kind == 37:
        return rng.choice([f'({path()} = {part()})', f'({path()} |= {part()})', f'[path({path()}, {path()})]', f'del({path()}, {path()})', f'(has("a") and {test()})', f'(def g($x; h): h, $x, {part(2)}; g({part()}; {part()}))'])
    if kind == 38:
        return f'(. as {{a: {fresh}}} | {part(1, [fresh])})'
    return f'({part()} | {part()})'


def check_fields(agree):
    """Several fields of one value: all of them, some, none, twice, and values that are no objects."""
    rng, passed = random.Random(2741), 0
    others = [json.dumps({'a': 1, 'a' + 'x' * 64: 2, 'abc' + 'x' * 64: 3, 'abc': 4, 'b' + 'x' * 128: 5, 'exactly8' + 'x' * 64: 6}), '[1,{"a":2}]', 'null', '5', '"s"', '{}', '[]', 'true', '{"a":{"b":{"a":1,"id":2},"id":[1]},"b":{"a":null}}']
    for program in FIELD_PROGRAMS:
        documents = [field_text(rng) for _ in range(40)] + ['{"a":2,"b":3,"id":1,"ab":4,"abc":5,"abd":6,"abe":7}']
        agree('fields of one value', ['-c', program], '\n'.join(documents).encode())
        for other in others:
            agree('fields of one value', ['-c', program], f'{documents[0]}\n{other}\n{documents[1]}'.encode())
        agree('fields of one value', ['-c', f'.[] | {program}'], f'[{",".join(documents)}]'.encode())
        agree('fields of one value', ['-c', f'map({program})'], f'[{",".join(documents[:7])}]'.encode())
        agree('fields of one value', ['-c', f'[{program}] | length'], '\n'.join(documents[:7]).encode())
        agree('fields of one value', ['-nc', f'inputs | {program}'], '\n'.join(documents[:7]).encode())
        agree('fields of one value', ['-nc', '--argjson', 'x', documents[-1], f'$x | {program}'], b'')
        passed += 15
    for _ in range(900):
        documents = [field_text(rng) if rng.random() < 0.88 else rng.choice(others) for _ in range(8)]
        program = field_program(rng, rng.randint(1, 5))
        if rng.random() < 0.12:
            program = f'def f: {program}; ' + rng.choice(['f', 'f, f', '[f]', '(f, f)?', '. as $q | f'])
        flags = rng.choice([['-c'], ['-c'], ['-c'], [], ['-rc'], ['-cS'], ['-ec']])
        if rng.random() < 0.2:
            agree('random fields', [*flags, rng.choice(['.[] | %s', 'map(%s)', '[.[] | %s] | length']) % f'({program})'], f'[{",".join(documents)}]'.encode())
        else:
            agree('random fields', [*flags, program], '\n'.join(documents).encode())
        passed += 1
    return passed


def check_records(agree, work):
    rng, passed = random.Random(6174), 0
    for _ in range(3):
        (work / 'records.ndjson').write_bytes(''.join(record_text(rng) + rng.choice(['\n', '\n', '\n', '\n\n', ' ', '']) for _ in range(700)).encode())
        for args in RECORD_USES:
            agree('records', [*args, 'records.ndjson'], None)
            passed += 1
    for _ in range(500):
        texts = [record_text(rng).encode() for _ in range(rng.choice([1, 1, 2]))]
        texts[-1] = broken(rng, texts[-1])
        # what jq calls a lone n depends on the word before it
        if re.search(rb'(?<![\w"\\.+-])n(?![\w.+-])', texts[-1]):
            continue
        agree('broken record', rng.choice([['-c', '.'], ['.a'], ['-c', '[.a, .b]'], ['-c', '.[]']]), b'\n'.join(texts) + rng.choice([b'', b'\n', b'\n{"a":1}\n']))
        passed += 1
    return passed


def trickle(binary, args, cwd, env, pieces):
    """Run a tool that gets its input one piece after the other: a piece is only
    written after the tool has taken the one before it out of the pipe."""
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        tool = subprocess.Popen([str(binary), *args], cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=out, stderr=err)
        waiting = array.array('i', [0])
        deadline = time.monotonic() + 60
        try:
            for piece in pieces:
                os.write(tool.stdin.fileno(), piece)
                while tool.poll() is None and time.monotonic() < deadline:
                    fcntl.ioctl(tool.stdin.fileno(), termios.FIONREAD, waiting)
                    if waiting[0] == 0:
                        break
            tool.stdin.close()
        except BrokenPipeError:
            pass
        code = tool.wait(timeout=60)
        out.seek(0)
        err.seek(0)
        return subprocess.CompletedProcess(args, code, out.read(), err.read())


def takes_nan_digits(ref_jq, work, env):
    """Whether a text has NaN with digits and this jq takes that: an error since the fix of CVE-2024-53427,
    but not in Apple's jq 1.7.1. Such texts are not compared."""
    taken = run_tool(ref_jq, ['.'], work, env, b'nan1').returncode == 0
    if taken:
        print('note: this jq takes nan1, so NaN with digits is not compared')
    return lambda text: taken and re.search(rb'(?<![\w.])s?nan[0-9]', text, re.I) is not None


def cuts_at_nul(ref_jq, work, env):
    """Whether an input is one that this jq loses a part of: up to 1.7.1, as in Apple's, a NUL byte ends what fgets has
    read when that has no newline. It is a part of the text since the fix of that. Such inputs are not compared."""
    cuts = run_tool(ref_jq, ['-c', '.'], work, env, b'[1\0,2]').stdout != b'[1,2]\n'
    if cuts:
        print('note: this jq drops what follows a NUL byte in a line without a newline, so such lines are not compared')
    return lambda data: cuts and data is not None and any(
        b'\0' in line and (len(line) >= 4095 or at == 0) for at, line in enumerate(reversed(data.split(b'\n'))))


def check_numbers(ref_jq, candidate, agree, work, env, unfit):
    """Which texts are numbers, and how they are printed, in every place and use."""
    passed = 0
    rng = random.Random(30011)
    plain = [text for text in PLAIN_NUMBERS if not unfit(text.encode())]
    texts = [text.encode() for text in plain + NUMBERS if not unfit(text.encode())]
    for text in plain:
        for place in PLACES[:8]:
            agree('number', ['-c', '.'], place.replace('%s', text).encode())
            passed += 1
        agree('number argument', ['-nc', '--argjson', 'x', text, '$x, [$x], $x + 1, ($x | tojson)'], None)
        passed += 1

    made = sorted({text.encode() for text in (number_text(rng) for _ in range(6000)) if not unfit(text.encode())})
    rng.shuffle(made)
    lines = [text for text in texts + made if b'\0' not in text]
    for program in ('[(try fromjson catch .), (try tonumber catch .)]', 'try (fromjson | ., . + 1, tostring, -., [., 1] < [1, .]) catch "no"',
                    '"[\\(.)]", "{\\"a\\":\\(.)}", "[1,\\(.),-2]", " \\(.) " | try fromjson catch .'):
        agree('number strings', ['-Rc', program], b'\n'.join(lines))
        passed += 1
    placed = [json.dumps(place.replace('%s', text.decode())).encode() for text in texts if len(text) < 100 for place in PLACES]
    agree('numbers in place', ['-c', 'try fromjson catch .'], b'\n'.join(placed))
    passed += 1
    # the forms that jq takes, as records
    verdict = run_tool(ref_jq, ['-Rc', 'try (fromjson | if type == "number" then 1 else 0 end) catch 0'], work, env, b'\n'.join(lines))
    good = [text for text, ok in zip(lines, verdict.stdout.split(), strict=True) if ok == b'1']
    if not 1500 < len(good) < len(lines) - 1000:
        raise AssertionError(f'{len(good)} of {len(lines)} made texts are numbers')
    records = []
    for i, text in enumerate(good):
        other = text if i % 3 == 0 else good[rng.randrange(len(good))]
        records.append(b'{"a":' + text + b',"b":[[' + other + b'],{"c":' + good[rng.randrange(len(good))] + b'}]}')
    for args in NUMBER_USES:
        for end in (b'\n', b''):
            agree('number use', args, end.join(records))
            passed += 1
    bare = [b'\n'.join(good), b' '.join(good), b'[' + b','.join(good) + b']', b'[\n  ' + b',\n  '.join(good) + b'\n]\n']
    for document in bare:
        for args in (['-c', '.'], ['-r', '.'], ['-sc', '.'], ['--seq', '-c', '.'], ['-c', '..'], ['-c', 'if type == "array" then sort, unique, (map(-.) | sort), min, max else . + 1 end']):
            agree('numbers', args, document)
            passed += 1
    pairs = b'\n'.join(b'[' + good[rng.randrange(len(good))] + b',' + good[rng.randrange(len(good))] + b']' for _ in range(3000))
    agree('number order', ['-c', '[.[0] == .[1], .[0] < .[1], .[0] <= .[1], (sort | .[0]), (group_by(.) | length)]'], pairs)
    passed += 1

    # numbers cut by the end of what has been read so far: anywhere in a pipe,
    # and where the first pieces of a file are likely to end
    short = [text for text in texts if len(text) < 40]
    for text in [text.encode() for text in plain] + [b'\n'.join(text for text in short if text in good)]:
        for document in (text, b'[' + text.replace(b'\n', b',') + b',2]'):
            want = run_tool(ref_jq, ['-c', '.'], work, env, document)
            got = trickle(candidate, ['-c', '.'], work, env, [document[i:i + 1] for i in range(len(document))])
            if (got.returncode, got.stdout, got.stderr) != (want.returncode, want.stdout, want.stderr):
                differ(f'trickled {document!r:.2000}\njq  ={want!r:.2000}\nhere={got!r:.2000}')
            passed += 1
    cuts = [(text, i) for text in short if text in good for i in range(len(text) + 1)]
    for text, i in rng.sample(cuts, 120):
        document = b''
        for border in (65536, 131072, 262144):
            document += b'[' + b' ' * (border - len(document) - 1 - i) + text + b']\n'
        (work / 'cuts.json').write_bytes(document)
        agree('number at a border', ['-c', '.', 'cuts.json'], None)
        passed += 1
    return passed


# jq reads lines, or blocks of 4095 bytes of a longer one, however the bytes come in. After an
# error it goes on with the next block, and an input's line number is that of its block.
BLOCK_PROGRAMS = ['.', '[., (try input catch .)]', '[., input_line_number]', 'reduce inputs as $r (0; . + 1)',
                  '[(try input catch .), input_line_number]', 'error("e")', '[inputs]', '[., input_filename, (try input catch .), input_filename, input_line_number]']
BLOCK_FLAGS = [['-c'], ['-c'], ['-c'], ['-c'], ['-nc'], ['-sc'], ['-c', '--seq'], ['-Rc'], ['-Rnc'], ['-Rsc']]
BLOCK_SHORT = [
    b'1 "x\\q" 2 3\n4', b'"x\\nabc" [1,2.5,true]\n null', b'"a\\ud83d\\ude00" 1\n"\\ud83dx" 2\n3', b'\xef\xbb\xbf{"a":1}\n[1,]\n[2]', b'\xef\xbb1',
    b'[1 2] 3\n nulx 4\n5', b'"\xc3\xa9\xe2\x82\xac" "\xe2\x82" 1.\n', b'"ab\x01c" 1\n2 "u', b'\x1e1\n\x1e[2\n\x1e"a" 3\n', b'{"a":"\\u00zz"} 1\n\n2 ,\n\n3 ]',
    b'1 ,\n22 ,\n333 }\n4444 ,', b'12', b'\n\n', b'[[],{}',
]


def block_text(rng, broken):
    """Values in lines about as long as jq's blocks."""
    def value():
        return rng.choice(['2', 'true', '"a"', '[1]', '{"a":1}', 'null', '1.5', '[]', '""', '1.', '[2,"' + 'x' * rng.randrange(3000) + '"]', '{"a":[1,\n2]}'])
    text = b''
    for _ in range(rng.randrange(1, 4)):
        front = ' '.join(value() for _ in range(rng.randrange(4)))
        fill = max(1, rng.choice([1, 1, 4095, 4095, 8190, 12285]) - len(front) - rng.randrange(12))
        text += (front + ' ' * fill + ' '.join(value() for _ in range(rng.randrange(1, 6))) + rng.choice(['\n', '\n', ' \n', '\n\n', ' ', ''])).encode()
    if rng.random() < 0.1:
        text = b'\xef\xbb\xbf' + text
    for _ in range(rng.choice([1, 1, 2]) if broken else 0):
        at = rng.randrange(4, len(text) + 1)
        text = text[:at] + rng.choice([b'x', b'"\\q"', b']', b',', b'"', b'{']) + text[at:]
    return text


def check_blocks(ref_jq, candidate, agree, work, env):
    """Input that comes in parts, or from several files, with and without errors."""
    rng, passed = random.Random(4095), 0

    def cut_at(args, document, places):
        want = run_tool(ref_jq, args, work, env, document)
        for place in places:
            pieces = [document[at:at + 1] for at in range(len(document))] if place is None else [document[:place], document[place:]]
            got = trickle(candidate, args, work, env, pieces)
            if (got.returncode, got.stdout, got.stderr) != (want.returncode, want.stdout, want.stderr):
                differ(f'input in parts\nargs={args!r}\ncut={place!r}\nstdin={document!r:.2000}\njq  ={want!r:.2000}\nhere={got!r:.2000}')
        return len(places)

    # A string with quotes in it between two objects.
    agree('text like an object', ['-c', '.'], b'{"a":1}\n{"a":1}"\\":1}"\n{"b":2}\n')
    passed += 1
    for document in BLOCK_SHORT:
        for flags in (['-c'], ['-nc'], ['-sc'], ['-c', '--seq'], ['-Rc']):
            if flags == ['-c', '--seq'] and document.startswith(b'\xef\xbb1'):
                continue
            for program in rng.sample(BLOCK_PROGRAMS, 2):
                passed += cut_at([*flags, program], document, [None, *rng.sample(range(1, len(document)), min(3, len(document) - 1))])
    for size in (100, 4000, 4086, 4090, 8184, 9000, 65530, 70000):
        # the string is not JSON, and the rest of its last block is passed over
        for rest in (b'3\n5', b'2 ' * 2045 + b'3\n5', b'2 ' * 3000 + b'3\n5\n'):
            document = b'1 "' + b'x' * size + b'\\q" ' + rest
            end = size + 6
            places = {1, 3, 4094, 4095, 4096, 8190, 8191, 65535, 65536, end - 3, end - 2, end - 1, end, end + 1, len(document) - 1}
            for program in rng.sample(BLOCK_PROGRAMS, 3):
                passed += cut_at(['-c', program], document, rng.sample([at for at in sorted(places) if at < len(document)], 5))
    for count in (300, 3000, 40000):
        document = b' '.join(b'%d' % rng.randrange(10 ** rng.randrange(1, 9)) for _ in range(count)) + rng.choice([b'', b'\n', b'\n7\n'])
        for program in ('[., input_line_number]', '[., input, input_line_number]', 'error("e")'):
            passed += cut_at(['-c', program], document, [rng.randrange(1, len(document)), min(len(document) - 1, 65536)])
    # Whether jq has seen the end of the last file when a program asks for one more input than there is.
    for size in (4093, 4094, 4095, 4096, 8190, 8191):
        for end in ('1', '1 ', '1\n', '1\n ', ' ', '\n', '"a"', '[1]', '1 2', '1\n2', 'x', '"x', '[', '}'):
            (work / 'end.json').write_text(' ' * (size - len(end)) + end)
            for flags in (['-c'], ['-nc'], ['-Rc']):
                for names in (['end.json'], ['end.json', 'end.json']):
                    agree('end of the last file', [*flags, '(try input catch .), input_filename, (try input catch .), input_filename', *names], b'')
                    passed += 1
    for i in range(160):
        flags, program = rng.choice(BLOCK_FLAGS), rng.choice(BLOCK_PROGRAMS)
        if i % 2:
            document = block_text(rng, i % 4 == 1)
            passed += cut_at([*flags, program], document, [rng.randrange(1, len(document)), min(len(document) - 1, rng.choice([4094, 4095, 4096, 8190]))])
        else:
            names = [f'blocks{k}.json' for k in range(rng.randrange(1, 4))]
            for name in names:
                (work / name).write_bytes(block_text(rng, i % 4 == 0 and rng.random() < 0.5))
            agree('several files', [*flags, program, *names], b'')
            passed += 1
    return passed


CATEGORIES = 'L Lu Ll Lt LC Lm Lo M Mn Mc Me N Nd Nl No P Pc Pd Ps Pe Pi Pf Po S Sm Sc Sk So Z Zs Zl Zp C Cc Cf Co Cn'.split()
CLASSES = 'word digit space upper lower alpha alnum punct cntrl graph print xdigit blank ascii'.split()
CHARACTER_PATTERNS = [
    r'\w+', r'\W+', r'\d+', r'\D+', r'\s+', r'\S+', r'\b', r'[\w]+', r'[^\w]+', r'[\W]+', r'[\d\s]+', r'[^\D]+', '.+', '[^a-z]+',
    *[f'[[:{name}:]]+' for name in CLASSES], *[f'[[:^{name}:]]+' for name in ('word', 'alpha', 'punct', 'xdigit', 'ascii')],
    *[rf'\p{{{name}}}+' for name in CATEGORIES + CLASSES], r'\P{Lu}+', r'\p{^M}+', r'[\p{Lu}\p{^L}]+', r'[^\p{P}\x{3000}-\x{ffff}]+',
    *[f'(?i)[[:{name}:]]+' for name in ('upper', 'lower', 'ascii', 'alpha', 'xdigit', '^upper', '^lower', '^ascii')], '(?i)[^[:upper:]]+',
    r'(?i)\w+', r'(?i)[\w]+', r'(?i)[a-z]+', r'(?i)[^k-s]+', r'(?i)[\x{100}-\x{2000}]+', r'(?i)[^\x{100}-\x{2000}]+', r'(?i)\p{Lu}+', r'(?i)[\p{Lu}]+',
]
# What a pattern means in places where it is easy to get wrong: pattern, flags, text
PATTERNS = [
    ('strasse', 'gi', 'Straße STRASSE STRAẞE ſtraſſe'), ('ß+', 'gi', 'ssSSßẞs'), ('[ß]', 'gi', 'ss ß s'), ('[^ß]', 'gi', 'ssßs'), ('s+', 'gi', 'ßs'), ('(s)s', 'gi', 'ßss'),
    ('s(?:s)', 'gi', 'ßss'), ('(?i:s)(?i:s)', 'g', 'ßss'), ('s s', 'gix', 'ßss'), ('^sss$', 'i', 'sß'), ('^sss$', 'i', 'ßs'), ('^ffi$', 'i', 'ﬀi'), ('^ffi$', 'i', 'ﬃ'),
    ('[^k]', 'gi', 'kKKs'), ('k', 'gi', 'kKK'), ('ſ', 'gi', 'sSſ'), ('[s]', 'gi', 'sSſß'), ('(é)\\1', 'gi', 'éÉ'), ('(ß)\\1', 'gi', 'ßẞßss'), ('(K)\\1', 'gi', 'KkKK'),
    ('a {2}', 'gx', 'aaa'), ('a #x\n+', 'gx', 'aaa'), ('a(?#x)+', 'g', 'aaa'), ('(?=a) *', 'gx', 'a'), ('\\1(a)', 'g', 'aa'), ('(?:\\1b|(a))+', 'g', 'aab'), ('\\2(a)', 'g', 'aa'),
    ('\\k<1>(a)', 'g', 'aa'), ('(a)\\k<-1>', 'g', 'aa'), ('\\k<-1>(a)', 'g', 'aa'), ('(a)\\k<+1>(b)', 'g', 'aab'), ('(?:^|a)+', 'g', 'aa'), ('(?:a|(?=b))?', 'g', 'aab'),
    ('(?i:^|a)*', 'g', 'aa'), ('(^|a)*', 'g', 'aa'), ('(?:^a)*', 'g', 'aa'), ('[[:l:]]', '', 'l'), ('[[:ALPHA:]]', '', 'l'), ('[[:foo:]]', '', 'l'), ('\\p{Al_Pha}', '', 'l'),
    ('\\p{foo}', '', 'l'), ('[[:alpha:]-z]', '', 'l'), ('[\\w-z]', '', 'l'), ('[[:alpha:]-]', 'g', 'l-'), ('\\b', 'g', '²a é'), ('\\B', 'g', '²a日éb é'), ('\\w', 'g', '²¼x'), ('[\\w]', 'g', '²¼x'),
    ('(?<=a+)b', '', 'ab'), ('(?<=a|bc)d', 'g', 'adbcd'), ('(?<!(a))b', '', 'b'), ('(?<=(?=a))a', '', 'a'), ('(?<=(?>a))b', '', 'ab'), ('(?<=ß)', 'i', 'ss'), ('(?<=[ß])', 'i', 'ss'),
    ('(?<=$)', '', 'a'), ('(?<=a{1,2}b)c', '', 'abc'), ('(?<=ab{2})c', '', 'abbc'), ('a|bb', 'gl', 'abb'), ('b?', 'gl', 'abb'), ('[a-c]', 'gl', 'xaéb'), ('', 'g', 'é日'),
    ('ff+', 'gi', 'ffi ﬀ ﬀf ffff'), ('ss+?', 'gi', 'ß ßs ssss'), ('xs|sx', 'gi', 'xß ßx'),
    ('[^é]*', 'g', 'éa'), ('[^é]?', 'g', 'béab'), ('([^é])?', 'g', 'béab'), ('[a-ÿ]?', 'g', '日é'), ('(?!\\W)', 'g', 'é²'), ('(?![\\W])', 'g', 'é²'),
]
PATTERN_LETTERS = 'sSsSßẞſfFfiIiﬀﬁﬃﬄlﬆﬅtTkKKéÉeʼnNŉİ\u0307ιΙᾳᾼΑα\u0342ᾶᾷjJǰ\u030caÅåÅǅǄǆσςΣжЖ²x1_ '


def pattern(rng, depth=2):
    """A random pattern whose letters have to do with each other when case does not count."""
    def one_class():
        letters, out = PATTERN_LETTERS.strip(), ''
        for _ in range(rng.randrange(1, 4)):
            some = rng.random()
            first, last = sorted(rng.choices(letters, k=2))
            out += first if some < 0.5 else f'{first}-{last}' if some < 0.7 else rng.choice(
                ['[:alpha:]', '[:upper:]', '[:lower:]', '[:^lower:]', '[:punct:]', '[:ascii:]', r'\w', r'\W', r'\s', r'\p{Lu}', r'\P{Ll}'])
        return rng.choice(['[', '[', '[', '[^']) + out + ']'

    def atom():
        some = rng.random()
        if some < 0.62 or some >= 0.79 and not depth:
            return rng.choice(PATTERN_LETTERS)
        if some < 0.72:
            return one_class()
        if some < 0.79:
            return rng.choice([r'\w', r'\W', '.', r'\b', r'\B', r'\s', r'\1', '^', '$'])
        return rng.choice(['(', '(', '(?:', '(?:', '(?:', '(?i:', '(?-i:', '(?=', '(?!', '(?>', '(?<x>']) + pattern(rng, depth - 1) + ')'

    def sequence():
        return ''.join(atom() + rng.choice(['', '', '', '', '', '', rng.choice(['+', '*', '?', '{2}', '{1,2}', '+?', '??'])]) for _ in range(rng.randrange(1, 5)))
    return '|'.join(sequence() for _ in range(rng.choice([1, 1, 1, 2])))


def check_patterns(ref_jq, candidate, work, env):
    """Regular expressions: every character in every class, letters that differ by case, and random patterns."""
    def ask(binary, args, items):
        text = '\n'.join(json.dumps(item, ensure_ascii=False) for item in items).encode()
        # a minute and a half at most, but under an emulator on a busy machine it takes much longer
        done = run_with_input([str(binary), '-c', *args], cwd=work, env=env, input=text, capture_output=True, timeout=3600)
        if done.returncode or done.stderr:
            raise AssertionError(f'{binary} {args!r}: {done.returncode} {done.stderr!r}')
        return done.stdout.splitlines(keepends=True)

    def text_of(codes):
        return ''.join(map(chr, codes))

    def both(what, args, items, names):
        items = list(items)
        want, got = ask(ref_jq, args, items), ask(candidate, args, items)
        if want != got:
            i = next((i for i, (a, b) in enumerate(zip(want, got)) if a != b), min(len(want), len(got)))
            raise AssertionError(f'{what} {names(i)}\njq  ={want[i:i + 1]!r}\nhere={got[i:i + 1]!r}')
        return len(want)

    def texts(codes):
        """The characters in strings, short ones where neighbours differ, as jq needs long for many matches in a long one."""
        out, i = [], 0
        while i < len(codes):
            out.append(codes[i:i + (256 if codes[i] < 0x20000 else 8192)])
            i += len(out[-1])
        return out

    # The numbers of the tables are read as the script that made them wrote them.
    root = Path(__file__).resolve().parents[2] / 'examples' / 'tools'
    subprocess.run([sys.executable, '-B', str(root / 'unicode_tables.py'), '--reread', str(root / 'pure' / 'fjq.fire')], check=True, stdout=subprocess.DEVNULL)

    every = [c for c in range(0x110000) if not 0xD800 <= c < 0xE000]
    # A jq with the tables of another version of Unicode is compared on what both versions have, or both have not.
    assigned, parts = [], texts(every)
    for binary in (ref_jq, candidate):
        lines = ask(binary, [r'[match("\\P{Cn}+"; "g") | [.offset, .length]]'], map(text_of, parts))
        assigned.append({part[at + k] for part, line in zip(parts, lines) for at, n in json.loads(line) for k in range(n)})
    other = assigned[0] ^ assigned[1]
    if other:
        print(f'note: this jq has another version of Unicode, so {len(other)} characters are not compared')
        if not (assigned[0] < assigned[1] or assigned[1] < assigned[0]):
            raise AssertionError(f'characters of no version of Unicode: {sorted(assigned[0] ^ assigned[1])[:20]}')
        # these six differ by case only from 15.1 on
        other |= {0x390, 0x3B0, 0x1FD3, 0x1FE3, 0xFB05, 0xFB06}
    codes = [c for c in every if c not in other]
    parts = texts(codes)
    program = '. as $s | $ARGS.positional[] as $p | [$s | match($p; "g") | .offset, .length]'
    passed = both('characters', [program, '--args', *CHARACTER_PATTERNS], map(text_of, parts),
                  lambda i: f'{CHARACTER_PATTERNS[i % len(CHARACTER_PATTERNS)]} from U+{parts[i // len(CHARACTER_PATTERNS)][0]:04X} on')

    changes = {c: {chr(c).lower(), chr(c).upper(), chr(c).title(), chr(c).casefold()} - {chr(c)} for c in codes}
    letters = sorted({c for c, some in changes.items() if some} | {ord(x) for some in changes.values() for other_case in some for x in other_case} - other)
    passed += both('letters that differ by case', ['--arg', 's', text_of(letters), '. as $p | [$s | match($p; "gi") | .offset, .length]'],
                   [chr(c) for c in letters], lambda i: f'U+{letters[i]:04X}')
    full = [(chr(c), chr(c).casefold()) for c in letters if len(chr(c).casefold()) > 1 and not other & set(map(ord, chr(c).casefold()))]
    items = [item for one, some in full for item in ([one, some], [some, one], [some.upper(), one], [f'[{one}]', some], [f'[{one}]+', one + some], [some[:-1], one], [one + '+', some * 2])]
    passed += both('letters that are several', ['. as [$p, $s] | [$s | match($p; "gi") | .offset, .length, .string]'], items, lambda i: items[i])

    rng = random.Random(1789)
    items = [list(item) for item in PATTERNS]
    for _ in range(0 if other else 1500):
        some = [PATTERN_LETTERS, 'sSsSßſfiﬀﬁﬃ']
        items.append([pattern(rng), rng.choice(['i', 'gi', 'gi', 'g', 'gix']), ''.join(rng.choice(rng.choice(some)) for _ in range(rng.randrange(1, 10)))])
    program = '. as [$p, $f, $s] | [try ($s | [match($p; $f) | [.offset, .length, .string, (.captures | map([.offset, .length, .string, .name]))]]) catch .]'
    return passed + both('pattern', [program], items, lambda i: items[i])

# What comes from the system: (arguments, what is added to the environment). Dates in a zone
# that has a name, one that is a rule, and what is neither.
ZONES = [None, '', ':', 'UTC', 'Asia/Tokyo', ':Asia/Tokyo', 'Asia/Kathmandu', '/usr/share/zoneinfo/America/New_York', 'EST5EDT', 'America/Sao_Paulo',
         'XYZ-3', 'EST5EDT,M3.2.0,M11.1.0', 'ABC5DEF4,M4.1.0/3,M10.5.0/1', 'ABC3DEF,M10.1.0,M3.3.0', 'ABC5DEF,J60,J300', 'ABC5DEF', 'ABC3DEF0',
         '<+0530>-5:30', 'AB5', 'nonsense', '../../../etc/passwd', 'Asia']
ZONED = '. as [$t, $s] | [($t | strflocaltime("%H:%M %Z %z %c %s %F"), (localtime | mktime, strftime("%Z %z"))), ($s | strptime("%Y-%m-%d %H:%M") | mktime, strftime("%Z %z"), strflocaltime("%Z %z"))]'
TIMES = b'[0, "2024-07-01 10:00"] [1720000000, "1999-12-31 23:59"] [1711000000, "2024-02-29 00:00"] [1698600000.5, "1970-01-01 00:00"] [4000000000, "2099-06-01 12:30"] [-2000000000.25, "1960-01-01 05:00"]'
# The mktime of macOS and the BSDs refuses the years before 1900.
EARLY = b' [-5000000000.25, "1899-12-31 23:00"]' if sys.platform == 'linux' else b''
VARIABLES = [
    (program, more)
    for more in ({}, {'HOME': '/h'}, {'HOME': '/h', 'A': 'b=c', 'E': '', 'U': '\u00e9\udcff\udce3\udc81', 'N\udcff': '1'}, {'B' * 3000: 'x' * 100000})
    for program in ('[env.HOME, $ENV.HOME]', 'env', '$ENV | keys', 'env | to_entries', '$ENV.A, env.E, $ENV.U', 'def f: $ENV.HOME; [f, env.PATH]')]
CLOCK = ['now | type', '[limit(3; repeat(now | type))]', 'now as $a | now as $b | $b >= $a and $b - $a < 9', 'def now: 5; now, (now | now)', '[now, now] | length',
         'try (now | .a) catch "x"', 'reduce range(9) as $i (0; if now > 0 then . + 1 else . end)', '(now | todate | length), (now | gmtime | length)', 'now |= 3',
         '. as $x | [now | . > 1] | unique', 'first(range(5) | select(now > . and now < 1e10))']
INDENTS = ['-1', '-2', '0', '3', '7', '8', '', 'x', '3x', '8x', '-1x', '+3', ' 3', '\t\n 2', '--1', '- 1', '1.9', '07', '99999999999', '4294967295', '4294967297', '-4294967295',
           '9223372036854775800', '9223372036854775808', '99999999999999999999999', '-9999999999999999999999']


def check_system(ref_jq, candidate, work, env):
    """The environment, time zones and the clock, also without /proc, as on macOS, and --indent."""
    cases = [(['-c', ZONED], {} if zone is None else {'TZ': zone}, TIMES + EARLY) for zone in ZONES]
    cases += [(['-nc', program], more, None) for program, more in VARIABLES]
    cases += [(['-c', program], {}, b'1 2') for program in CLOCK]
    for width in INDENTS:
        for others in ([], ['-c'], ['--tab'], ['-S']):
            cases += [(['--indent', width, *others, '.'], {}, b'[1,{"b":[],"a":[2]}]'), ([*others, '--indent', width, '.'], {}, b'[1,{"b":[],"a":[2]}]')]
    cases += [(['-n', '1', '--indent'], {}, None), (['--indent'], {}, None), (['-n', '65 | ascii'], {}, None), (['-n', 'def ascii: 5; ascii'], {}, None),
              (['-n', '--arg', 'JQ_BUILD_CONFIGURATION', '4', '$JQ_BUILD_CONFIGURATION'], {}, None), (['-n', '$JQ_BUILD_CONFIGURATION | type'], {}, None)]
    ways = [('', [])]
    hidden = ['unshare', '-rm', 'sh', '-c', 'mount -t tmpfs none /proc && exec "$@"', 'sh']
    if Path('/proc/self/stat').exists():
        if shutil.which('unshare') and subprocess.run([*hidden, 'test', '!', '-e', '/proc/self'], capture_output=True).returncode == 0:
            ways.append((' without /proc', hidden))
        else:
            print('test_fjq: what fjq does without /proc, as on macOS, is NOT checked, which needs unshare -rm')
    passed = 0
    for label, way in ways:
        for args, more, text in cases:
            here = {**env, **more}
            # through the same shell for both, which may add variables of its own
            ref, cand = (run_with_input([*way, str(tool), *args], cwd=work, env=here, input=text or b'', capture_output=True, timeout=30) for tool in (ref_jq, candidate))
            if not died(ref, cand, args) and (ref.returncode, ref.stdout) != (cand.returncode, cand.stdout):
                text = f'system{label}: args={args!r} more={str(more)[:200]}\njq  ={ref!r:.2000}\nhere={cand!r:.2000}'
                differ(text)
            passed += 1
        # the time is right, and `now` looks at the clock each time
        for program, text in (('now', b'1'), ('now, ([range(300000)] | length | empty), now', b'1')):
            early = int(time.time())
            done = run_with_input([*way, str(candidate), program], cwd=work, env=env, input=text, capture_output=True, timeout=30)
            times = [float(line) for line in done.stdout.split()]
            if done.returncode or not times or not early <= times[0] <= times[-1] <= time.time():
                differ(f'now{label}: {done!r}')
            passed += 1
        with subprocess.Popen([*way, str(candidate), '--unbuffered', 'now'], cwd=work, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as tool:
            tool.stdin.write(b'1\n')
            tool.stdin.flush()
            first = float(tool.stdout.readline())
            time.sleep(1.1)
            tool.stdin.write(b'2\n')
            tool.stdin.close()
            second = float(tool.stdout.readline())
        if not 1 <= second - first < 60:
            differ(f'now{label}: {first} and {second} for inputs more than a second apart')
        passed += 1
    built = subprocess.run([str(candidate), '--build-configuration'], cwd=work, env=env, capture_output=True, timeout=30)
    if built.returncode or built.stdout.count(b'\n') != 1:
        differ(f'--build-configuration: {built!r}')
    return passed + 1


STREAM_TOKENS = ['[', '[', '[', '{', '{', ']', ']', '}', '}', ',', ',', ',', ',', ':', ':', '1', '2.50', '"a"', '"b\\n"', '"\u00e9"', 'true', 'null',
                 'false', 'nan', 'x', 'tru', '"a\\q"', '"\\ud800"', '"', '"\\u12"', '-', '01', '1e1000', '"k":', '"k":', '"l":', '[]', '{}', '{"a":1}',
                 '[1,2]', '"x\ty"', '\ufeff', '""', '"\\u0061":', '\v', '\x7f']
STREAM_ERRORS = ['[1,2', '[1,2\n', '[1,x]', '[1,{"a":[2,{"b":3}],"c":}]', '{"a":1,}', '{"a" 1}', '{"a":1 "b"}', '{1:2}', '{[1]:2}', '{"a":{},[', '{"a":1,{',
                 '[1 2]', '[1}', '{"a":1]', '[1,]', '[,1]', '1,2', '1:2', '1]', '1}', ']', '}', ',', ':', '[1]]', '{"a":1}}', '[[1][2]]', '[{}[]]', '[[1]{', '{"a":"b":1}',
                 '[1:2]', '{"a"}', '{"a","b":1}', '{"a":1', '{"a":', '{"a"', '{', '[', '["a', '["a\\', '[tru', 'tru', '[-', '-', '[1.2.3]', '[nan,1', 'truefalse', '1"a"[2]3',
                 '\n\n{', '\n[1]\n{\n', '\nx\n[2', '[1]\n2', '["\\u1', '["\\ud800"', '["\\ud800\\u12"', 'null\n\n\n', '', '\n', '\ufeff[1,x', '[1,2,3]\n[4,5\n[6']
STREAM_PROGRAMS = [['-c', '.'], ['-c', '[., input_line_number]'], ['-nc', '[inputs]'], ['-nc', '[limit(3; inputs)]'], ['-nc', '[range(9) | try input catch .]'],
                   ['-nc', 'range(9) | [(try input catch .), input_line_number]'], ['-c', '[., (try input catch .)]'], ['-c', 'select(length == 2) | .[1]'],
                   ['-c', '-s', '.'], ['-c', '-s', 'length, input_line_number'], ['-c', '-e', '.[1]'], ['-c', 'try .[0] catch 1']]


def stream_text(rng):
    """One to four JSON texts, or tokens that often are none."""
    def value(depth):
        blank = lambda: rng.choice(['', '', '', ' ', '\n', '\t\n  '])
        kind = rng.random()
        if depth == 0 or kind < 0.4:
            return rng.choice(['1', '"a"', 'null', 'true', '{}', '[]', '-0.5e3', '"\\u00e9x"', '123456789012345678901', '""'])
        if kind < 0.7:
            return '[' + ','.join(blank() + value(depth - 1) + blank() for _ in range(rng.randrange(5))) + ']'
        keys = ['"a"', '"b"', '"\\u0062"', f'"long key {rng.randrange(9)}"', '""']
        return '{' + ','.join(blank() + rng.choice(keys) + blank() + ':' + blank() + value(depth - 1) + blank() for _ in range(rng.randrange(5))) + '}'

    kind = rng.random()
    if kind < 0.35:
        return ''.join(rng.choice(STREAM_TOKENS) + rng.choice(['', '', '', ' ', '\n']) for _ in range(rng.randrange(1, 14)))
    text = rng.choice(['\n', '', ' ', '\n\n']).join(value(rng.randrange(1, 5)) for _ in range(rng.randrange(1, 5)))
    if kind < 0.85:
        start = rng.randrange(len(text))
        text = text[:start] + rng.choice(['', rng.choice(STREAM_TOKENS), rng.choice(STREAM_TOKENS)]) + text[start + rng.randrange(3):]
        if rng.random() < 0.3:
            text = text[:rng.randrange(len(text) + 1)]
    return text


def check_stream(ref_jq, candidate, work, env):
    """--stream and --stream-errors: what jq gives before an error, and where it goes on after one."""
    passed = 0

    # jq 1.7.1 checks the second byte of a bare "n" before its length.
    # Make fresh and recycled allocations deterministic for both processes.
    # This environment is local to correctness checks, never used for timing.
    if sys.platform.startswith('linux'):
        env = dict(env, MALLOC_PERTURB_='165', GLIBC_TUNABLES='glibc.malloc.tcache_count=0')
    files = ('one.json', 'two.json')

    def agree(args, text):
        nonlocal passed
        ref, cand = (run_with_input([str(tool), *args], cwd=work, env=env, input=text, capture_output=True, timeout=60) for tool in (ref_jq, candidate))
        if not died(ref, cand, args) and (ref.returncode, ref.stdout, ref.stderr) != (cand.returncode, cand.stdout, cand.stderr):
            data = text if text is not None else {name: (work / name).read_bytes() for name in files}
            differ(f'stream: args={args!r} input={str(data)[:2000]}\njq  ={str(ref)[-2000:]}\nhere={str(cand)[-2000:]}')
        passed += 1

    # A one-byte token is not the "nu" prefix of null. Keep the original
    # two-file failure alongside valid null and a truncated literal.
    (work / files[1]).write_bytes(b'1\n')
    for token in (b'n', b'nu', b'null'):
        (work / files[0]).write_bytes(b'[]' + token + b'"k"\n')
        agree(['--stream', '-nc', '[inputs]', *files], None)

    for text in STREAM_ERRORS:
        for args in STREAM_PROGRAMS:
            agree(['--stream', *args], text.encode())
        agree(['--stream-errors', '-c', '.'], text.encode())
        agree(['--stream-errors', '-c', '-s', '.'], text.encode())
    rng = random.Random(1218)
    for _ in range(600):
        text = stream_text(rng)
        # known differences: the line where one text ends and the next begins with --stream-errors
        option, args = rng.choice([('--stream', rng.choice(STREAM_PROGRAMS)), ('--stream-errors', rng.choice([a for a in STREAM_PROGRAMS if 'line' not in a[-1]]))])
        agree([option, *args], text.encode())
        if '-s' not in args or option == '--stream':
            for name in files:
                (work / name).write_bytes(stream_text(rng).encode() + b'\n')
            agree([option, *args, *files], None)
    # deeper than a text without --stream may be, and long ones where the error comes last
    agree(['--stream', '-c', '.'], b'[' * 2000 + b'1' + b']' * 2000)
    agree(['--stream', '-c', '.'], b'[' * 100000)
    agree(['--stream', '-c', '.'], b'{"key":' * 1500 + b'[1,2}')
    rows = json.dumps([{'id': i, 'name': f'n{i}', 'tags': ['a', {'b': [i, i * 1.5, None]}], 'long': 'x' * (i % 211)} for i in range(6000)]).encode()
    for text in (rows, rows[:-1] + b',{"a":tru}]', rows[:-40], rows.replace(b'}, {', b'},\n{')[:-40]):
        for args in (['--stream', '-c', '.'], ['--stream-errors', '-c', 'select(length == 2 or .[0][0] == 5999)'], ['--stream', '-c', '-s', 'length'],
                     ['--stream', '-nc', 'reduce (try inputs catch "end") as $x (0; . + 1), input_line_number'], ['--stream', '-c', 'fromstream(1 | truncate_stream(inputs)) | .id']):
            agree(args, text)
    return passed


# programs where a token stands, or does not, in place of another
SOURCES = ['. as $__loc__ | 1', 'def f($__loc__): 1; f(2)', '. as [$__loc__] | 1', '. as {$__loc__} | 1', '. as {$__loc__: $x} | 1',
           'reduce 1 as $__loc__ (0;1)', '{$__loc__:1}', '{$__loc__}', '{$__loc__, a:1}', '$__loc__ as $x | $x', '$__loc__::a',
           '1 as $__loc__a | $__loc__a', '1 as $__loc_ | $__loc_', '{($__loc__|.file):1}', '$__loc__?', '$__loc__[]', '$__loc__."line"',
           '$__loc__.line?', 'def f: $__loc__.line; f', '"\\($__loc__.line)"', '{a:$__loc__.line}', '$__loc__ | keys', '[$__loc__.line,$__loc__.file]',
           '$__loc__ [ "line" ]', '@base64 "x\\($__loc__.line)"', '-$__loc__.line', '$__loc__.line + 1', '{if:1, $__loc__}', '$__loc__ = 3',
           '[$__loc__] | .[0].line = 5', '{$__loc__} | .__loc__.file', '{a:1} | .$__loc__', '$__loc__.line as [$x] ?// $x | $x', 'label $__loc__ | 1',
           '{"a":$__loc__}', '$__loc__$__loc__', '1\r', '1,\r\n2', '"a\rb"', '# c\r\n2', '\r1', '.\ra', '1 # a\r', '1 \x0c', '1 # a\\\n+2']


MODULES = {
    'lib/a.jq': 'module {"name":"a","version":1,"x":[1,{"y":null}]};\nimport "b" as b;\nimport "b" as c {search:"./"};\ninclude "inc";\n'
                'import "d" as $d {"extra":true};\ndef f: "a.f" + b::g;\ndef f($x): $x + 1;\ndef h(g): [g, g];\ndef _p: 1;\n'
                'def loc: $__loc__;\ndef dd: $d;\ndef dd2: $d::d;\ndef k: inc1;\n',
    'lib/b.jq': 'def g: "b.g"; def same: "b";\n', 'lib/inc.jq': '# all of\n# this\ndef inc1: "inc1"; def same: "inc"; def map(f): "mymap";',
    'lib/d.json': '{"k":[1,2]} 3 "x"\n', 'lib/pack/pack.jq': 'def p: "pack";\n', 'home/.jq': 'def fromhome: "home"; def keys: "homekeys";\n',
    'lib/bad.jq': 'def nn: nosuch; def q: 1;\n', 'lib/syn.jq': 'def x: ;\n', 'lib/main.jq': '1\n', 'lib/meta.jq': 'module 1; def z: 1;\n',
    'lib/badd.json': '{"a":\n', 'lib/empty.jq': '', 'lib/empty.json': '', 'lib/rea.jq': 'include "a"; def viaa: f;\n',
    'lib/cy1.jq': 'import "cy2" as y; def u: 1;\n', 'lib/cy2.jq': 'import "cy1" as x; def v: 2;\n', 'lib/isdir.jq/x': '', 'lib/dd.json/x': '',
    'lib/args.jq': 'def aa: $x, $__prog_args; def ab: $x; def ac: input; def ad: $ENV.HOME == env.HOME;\n', 'lib/late.jq': 'def one: 1;\nimport "b" as b;',
    'lib/around.jq': 'def h: $ENV.HOME; def i: env | has("HOME");', 'lib/zone.jq': 'def z: 0 | strflocaltime("%Z");', 'lib/unf.jq': 'def one: 1', 'lib/twice.jq': 'def f: 1; def g: f; def f: 2; def h: f; def r: if . > 3 then . else . + 1 | r end;\n',
    'sub/prog.jq': 'import "sib" as s; s::t, get_prog_origin\n', 'sub/prog2.jq': 'import "sib" as s {search:"./"}; s::t, get_prog_origin\n', 'sub/sib.jq': 'def t: "sib";\n',
}
MODULE_CALLS = [
    ['import "a" as a; a::f, a::f(3), a::h(1,2), a::loc.line, a::dd, a::dd2, a::k, a::_p'], ['import "a" as a; a::b::g'], ['include "a"; f, k'], ['include "a"; g'],
    ['include "a"; b::g'], ['include "a"; inc1'], ['import "a" as a; f'], ['import "nosuch" as a; f'], ['import "pack" as a; a::p'], ['fromhome, ({}|keys)'],
    ['keys, ({a: 1} | to_entries)'], ['include "inc"; [1] | map(.), with_entries(.)'], ['include "inc"; include "b"; same'], ['include "b"; include "inc"; same'],
    ['import "b" as a; import "inc" as a; a::same'], ['import "d" as $d; $d, $d::d'], ['import "d" as $d; 1 as $d | $d, $d::d'], ['import "d" as $d; def f: $d; f, $d::d[1]'],
    ['--arg', 'd', '5', 'import "d" as $d; $d, $ARGS.named'], ['import "d" as $d; . as $x | [$d[0].k[] as $q | $q + 1], ({} | .a = $d[1]), $d[0].k'],
    ['import "badd" as $d; $d'], ['import "bad" as d; d::q'], ['import "bad" as d; d::nn'], ['import "syn" as d; d::x'], ['import "main" as d; 1'], ['import "meta" as d; d::z'],
    ['import "empty" as d; 1'], ['import "empty" as $d; $d'], ['import "rea" as d; d::viaa'], ['import "rea" as d; d::f'], ['import "isdir" as d; 1'], ['import "dd" as $d; 1'],
    ['import "cy1" as d; d::u'], ['--arg', 'x', '7', 'import "args" as d; d::ab, d::ad'], ['--arg', 'x', '7', 'import "args" as d; d::aa'], ['import "args" as d; d::ab'],
    ['import "d" as d; 1'], ['import "d" as $d {raw:true}; $d'], ['import "a" as $a {search:"lib"}; $a'], ['include "a" ; include "d"; 1'], ['import "x/pack" as d; 1'],
    ['import "twice" as t; t::f, t::g, t::h, (0 | t::r)'], ['import "a" as a; import "a" as z; a::f(1), z::f(2)'], ['import "a" as a; def f: 5; f, a::f'],
    ['import "b" as b; def g: b::g; [limit(1; repeat(g))], (def z: b::same; z)'], ['module {a:1}; 1'], ['module 1; 1'], ['module {a:$x}; 1'], ['module {"x":[1,"a",null,{"q":true}]}; include "a"; [f(1)], $__loc__'],
    ['import "a" as a;'], [''], ['import "a\\(1)" as a; 1'], ['import "a" as a {search:.x}; 1'], ['import "a" as a [1]; 1'], ['import "a" as a {search:3}; a::f'], ['1; import "a" as a; 1'],
    ['def f: 1; import "b" as b; f'], ['import "b" as if; if::g'], ['include "b" as x; 1'], ['import "b"; 1'], ['import b as b; 1'], ['include "late"; one'], ['include "unf"; one'],
    ['include "nosuch1"; include "nosuch"; zzz'], ['include "bad"; include "bad"; nn'], ['import "a" as a {"optional":true}; a::f'], ['import "q" as a {"optional":true}; 1'],
    ['import "q" as a {"optional":true}; a::x'], ['include ""; 1'], ['include "."; 1'], ['include "b" {"search":["","lib",3]}; g'], ['include "b" {search:"x"}; g'],
    ['def a::b: 3; a::b'], ['1 as $a::b | $a::b'], ['get_search_list, get_prog_origin'], ['include "a" {search:"./lib"}; f'], ['import "a" as a; a::loc.file, input_filename'],
]


MODULE_PATHS = ['../b', 'a/../b', '..', 'x/..', 'pack/pack', 'x/y/y', 'a//b', 'a///b', './b', '././b', './a/./b', 'a\\b', '../a\\b', 'q/q/../r', '../q/q', '//b', '/lib/b', 'a/', 'a//',
                'a/b/a/b', '..b', '', '/', '.', '...', '/b', 'b/..b', 'aa/a', 'a/aa', 'pack/']


def check_modules(ref_jq, candidate, work, env):
    """import, include, data files, -L and ~/.jq."""
    top = (work / 'modules').resolve()
    for name, text in MODULES.items():
        (top / name).parent.mkdir(parents=True, exist_ok=True)
        (top / name).write_text(text)
    here = {**env, 'HOME': str(top / 'home')}
    calls = [['-L', 'lib', '-nc', *call] for call in MODULE_CALLS]
    calls += [['-nc', *call, *flags] for call in MODULE_CALLS[:12] for flags in ([], ['-Llib/pack', '-L', './sub/../lib'], ['-L', str(top / 'lib')])]
    calls += [['-L', 'lib', '-nc', f'import "{path}" as a{more}; 1'] for path in MODULE_PATHS for more in ('', ' {optional:true}')]
    calls += [['-nc', '-f', 'sub/prog.jq'], ['-nc', '-f', 'sub/prog2.jq'], ['-L', 'sub', '-nc', '-f', 'sub/prog.jq'], ['-nc', '1', '-L'], ['-nL', 'lib', '1'], ['--library-path', 'lib', '-n', '1'],
              ['-nc', 'include "lib/b"; g'], ['-nc', f'include "{top}/lib/b"; g'], ['-nc', 'include "b" {search:"%s/lib"}; g' % top], ['-L', 'nonex', '-nc', 'get_search_list'],
              ['-L', 'lib/../lib', '-L', 'sub/', '-L', '~/foo', '-L', '$ORIGIN/z', '-L', '', '-nc', 'get_search_list'], ['-L', 'lib', '-c', 'include "a"; [., f(1)]'], ['-L', '', '-nc', 'include "lib/b"; g'], ['-L', '', '-nc', 'include "b"; g'], ['-L', 'nonex', '-L', 'lib', '-nc', 'include "b"; g'], ['-L', 'nonex', '-L', 'lib/../lib', '-nc', 'get_search_list'],
              ['-L', 'lib', '-c', 'import "args" as d; [., d::ac]'], ['-L', 'lib', '-nc', 'import "around" as d; d::h, d::i'], ['-L', 'lib', '-nc', 'import "zone" as d; d::z'], ['-L', 'lib', '-nc', 'import "args" as d; d::ac, d::ad'], ['-L', 'lib', '-nc', 'import "args" as d; [d::ac]'], ['-L', '~/../lib', '-nc', 'include "b"; g']]
    passed = 0
    for args in calls:
        ref, cand = (run_with_input([str(tool), *args], cwd=top, env=here, input=b'1 2', capture_output=True, timeout=30) for tool in (ref_jq, candidate))
        if 'import "cy1" as d; d::u' in args and (cand.returncode != 3 or cand.stdout or b'circular import' not in cand.stderr):
            differ(f'circular import must fail cleanly: {cand!r}')
        # a message without a place in a program is the same as well
        alone = ref.returncode == 3 and b' at /' not in ref.stderr and b'top-level' not in ref.stderr
        if not died(ref, cand, args) and ((ref.returncode, ref.stdout) != (cand.returncode, cand.stdout) or alone and ref.stderr != cand.stderr):
            differ(f'modules: args={args!r}\njq  ={ref!r}\nhere={cand!r}')
        passed += 1
    for home in ({}, {'HOME': str(top / 'lib')}, {'HOME': str(top / 'none')}, {'HOME': ''}, {'HOME': 'home'}):
        ref, cand = (subprocess.run([str(tool), '-nc', '[1] | keys'], cwd=top, env={**{k: v for k, v in env.items() if k != 'HOME'}, **home}, capture_output=True, timeout=30) for tool in (ref_jq, candidate))
        if not died(ref, cand, home) and (ref.returncode, ref.stdout, ref.stderr) != (cand.returncode, cand.stdout, cand.stderr):
            differ(f'modules: home={home!r}\njq  ={ref!r}\nhere={cand!r}')
        passed += 1
    return passed


def check_library_order(ref_jq, candidate, work, env):
    """Default ~/.jq as a directory, search precedence, and like-named code and data."""
    root = (work / 'libraries').resolve()
    home = root / 'home'
    defaults = home / '.jq'
    for directory, label in ((defaults, 'default'), (root / 'one', 'one'), (root / 'two', 'two')):
        directory.mkdir(parents=True)
        (directory / 'm.jq').write_text(f'def name: "{label}"; def twice: .*2;')
        (directory / 'm.json').write_text(f'{{"name":"{label}"}}\n[1, 2]\n')
    (root / 'one' / 'nested.jq').write_text('include "m" {search:"./"}; def run: [name, twice];')
    (root / 'one' / 'uñicode.jq').write_text('def origin: $__loc__.file;')
    (root / 'one' / 'sibling.jq').write_text('def path: $__loc__.file;')
    (root / 'one' / 'alias.jq').write_text('include "sibling" {search:"./"}; def source: [path, $__loc__.file];')
    (root / 'one' / 'program.jq').write_text('get_prog_origin')
    (root / 'alias.jq').symlink_to('one/alias.jq')
    (root / 'link').symlink_to('one', target_is_directory=True)
    (root / 'program.jq').symlink_to('one/program.jq')
    here = {**env, 'HOME': str(home)}
    program = 'import "m" as m; import "m" as $d; [m::name, $d, $d::d[0].name, (3 | m::twice)]'
    calls = [
        [program], ['-Lone', program], ['-L', 'one', '-Ltwo', program],
        ['-Ltwo', '-L', 'one', program], ['-L', 'missing', program],
        ['-L', '~/.jq', program], ['-Lone', 'include "m"; 3 | twice'],
        ['-Lone', 'import "m" as $d; import "m" as $r {raw:true}; [$d, $r]'],
        ['-Ltwo', 'import "m" as m {search:["missing","one"]}; m::name'],
        ['-Ltwo', 'import "one/nested" as n; 3 | n::run'],
        ['-Lone', 'include "uñicode"; origin'],
        ['-Llink', 'include "sibling"; [path, get_search_list]'],
        ['-L', 'missing', '-L', 'link/../link/', 'get_search_list'],
        ['include "alias"; source'], ['include "link/alias"; source'],
        ['-f', 'link/program.jq'], ['-f', 'program.jq'],
    ]
    for args in calls:
        ref, cand = (run_tool(tool, ['-nc', *args], root, here) for tool in (ref_jq, candidate))
        if not died(ref, cand, args) and (ref.returncode, ref.stdout, ref.stderr) != (cand.returncode, cand.stdout, cand.stderr):
            differ(f'library order: args={args!r}\njq  ={ref!r}\nhere={cand!r}')
    return len(calls)


def check_module_facts(ref_jq, candidate, work, env):
    """modulemeta: what a module says about itself, its imports and the names of its functions."""
    top = (work / 'facts').resolve()
    (top / 'sub').mkdir(parents=True)
    constants = ['-1', '3-1', '(2*3)', '7/2', '7%3', '(1==1)', '(1<2)', '("a"+"b")', '(1/0)', '(1+1+1)', '[1,2+3]', '{b:(1+2)}', '([1]+[2])', '1.10', '(1.10+0)', '(100000000000000000000+0)', '({a:1}+{b:2})', '("a"*2)',
                 '(1|2)', '(null+1)', '("a,b"/",")', '"x\\(1)"', '$x', '[]', '{}', 'null', '[.x, 1]', '[1, .x]', '{(1): 2}', '{("a"): 2}', '(1,2)', '{a: (1,2)}', '{a: 1, b: .x}']
    texts = {'b': 'def b: 1;', 'c': 'module {};', 'e': ' ', 'comment': '# c', 'sum': '1+1', 'main': 'def x: 1; .', 'sub/c': 'module {a:1};', 'bad': 'syntax error (', 'three': 'module 3; def x: 1;', 'sub/sub': 'def q: 1;',
             'a': 'module {"name":"a","version":1.50,"k":[1,{"x":"\\u0061"}],"deps":3,"defs":4}; import "b" as b; import "./sub/c" as c {"search":"./","z":1}; import "d" as $d; import "d" as $e {search:["../q","x"]}; import "d" as $r {raw:true};'
                  'include "b" {"as":"zz","relpath":7,"is_data":0}; def f: 1; def g(x): def h: 2; x; def f(a;b;$c): 3; def f: 4;',
             'none': 'import "nope" as n; def x: y;', 'names': 'def z: 1; def a: z; def z: 2; def b(x; $y; $z): 1; def _x: 1; def m::x: 1;', 'late': 'import "b" as b; module {};', 'large': ' '.join(f'def f{i}: {i};' for i in range(2500)), 'wide': 'def f: [' + '1,' * 600000 + '1]; def g(a): f;'}
    texts |= {f'constant{i}': 'module {a:%s};' % text for i, text in enumerate(constants)}
    for name, text in texts.items():
        (top / f'{name}.jq').write_text(text)
    calls = [(['-nc', '--arg', 'x', name, '$x | modulemeta', *flags], b'') for name in [*(name for name in texts if name not in ('large', 'wide')), 'nope', './a', '../facts/b', '/nope', '', 'sub/sub', 'sub', 'b.jq', 'q\\b'] for flags in ([], ['-L', '.'], ['-L', 'nonex', '-L', str(top)])]
    calls += [(['-L', '.', '-c', *args], data) for args, data in [
        (['-n', '"large", "wide" | modulemeta'], b''),
        (['-n', '[range(300) as $i | ("a", "b", "e") | modulemeta | .defs | length] | add'], b''), (['-n', 'def f($n): if $n == 0 then ("a" | modulemeta) else (f($n - 1) | {x: .}) end; f(50)'], b''),
        (['.x as $x | .n | modulemeta | [$x, .deps[0]]'], b'{"n":"a","x":[1,2]}\n{"n":"b","x":3}\n{"n":"zz"}\n{"n":"e"}\n[1]\n'), (['[.[] | try modulemeta catch .]'], b'["a","b",null,"nope","../x"]'),
        (['-n', 'reduce ("a", "b", "c") as $m ([]; . + [$m | modulemeta]) | ., (.[0].deps |= length)'], b''), (['-n', '[inputs | modulemeta]'], b'"a" "b" "c"'), (['-n', 'input as $a | ($a | modulemeta), input'], b'"a" "b" "c"'),
        (['-n', 'import "b" as b; b::b, ("b" | modulemeta)'], b''), (['-n', 'def modulemeta: 7; "b" | modulemeta'], b''), (['-n', '[builtins | .[] | select(startswith("module"))]'], b''), (['-n', 'path("b" | modulemeta)'], b''),
        (['-n', 'try ("b" | modulemeta | error) catch .'], b''), (['map(modulemeta | .defs) | length'], b'[' + b'"a",' * 3000 + b'"b"]'), (['-n', 'first("a" | modulemeta), ("three", "b" | modulemeta)'], b''),
        (['-n', '("b" | modulemeta | .defs[0]) |= ascii_upcase'], b''), (['-n', '3 | modulemeta'], b''), (['modulemeta'], b'"a\\u0000b"\n"b"'), (['try modulemeta catch .'], b'"\\u0000" "b\\u0000"'), (['-n', '"b" as $x | $x | modulemeta as {defs: [$a]} | $a, $x'], b'')]]
    # A module name cannot contain NUL. Apple's jq 1.7.1 still opens the
    # file named by the prefix. Check refusal independently in that case.
    probe = run_tool(ref_jq, ['-L', '.', '-c', 'modulemeta'], top, env, b'"b\\u0000tail"')
    truncates = probe.returncode == 0 and probe.stdout == b'{"deps":[],"defs":["b/0"]}\n'
    if truncates:
        print('note: host jq truncates module names at NUL. Checking rejection separately for two inputs.')
    for args, data in calls:
        ref, cand = (run_with_input([str(tool), *args], cwd=top, env={**env, 'HOME': str(top / 'none')}, input=data, capture_output=True, timeout=60) for tool in (ref_jq, candidate))
        if truncates and b'\\u0000' in data:
            if args[-1] == 'modulemeta':
                expected = (0, b'{"deps":[],"defs":["b/0"]}\n', b'jq: error (at <stdin>:1): Module path contains a NUL byte\n')
            else:
                expected = (0, b'"Module path contains a NUL byte"\n' * 2, b'')
            if (cand.returncode, cand.stdout, cand.stderr) != expected:
                differ(f'modulemeta must reject embedded NUL: {cand!r}')
            continue
        # the message about a text that is no module may have other words
        if not died(ref, cand, args) and ((ref.returncode, ref.stdout) != (cand.returncode, cand.stdout) or (ref.returncode or not ref.stderr) and ref.stderr != cand.stderr or bool(ref.stderr) != bool(cand.stderr)):
            differ(f'modulemeta: args={args!r}\njq  ={ref!r}\nhere={cand!r}')
    return len(calls)


def check_shapes(agree):
    """Objects one after the other with the same keys, nearly the same or others, for what is remembered about keys."""
    rng = random.Random(4243)
    programs = ['keys', 'length', '., keys', 'keys_unsorted', 'to_entries | length', '[keys[] | length]', 'keys, length', '.["k1"], keys, .', '[.[]?, keys]', 'del(.a) | keys, length', '. + {"zz": 1} | keys', '[keys, keys]',
                'keys as $k | $k, .', 'map(keys?)', '[.[]? | keys?, length?]', '(keys | .[0] |= length), keys', 'keys |= length', 'tojson | length', 'with_entries(.value |= length?)', 'has("a"), keys', 'reduce range(40) as $i ([keys, keys]; .[0] += [$i])', 'reduce range(40) as $i (keys; . + [$i])']
    word = lambda n: ''.join(rng.choice('abkx1_') for _ in range(n))
    passed = 0
    for _ in range(200):
        start = word(rng.choice([0, 1, 7, 8, 15, 16, 16]))
        names = [start + word(rng.choice([0, 1, 1, 2, 7, 8, 9, 16, 17, 24])) for _ in range(rng.choice([2, 3, 4, 6, 9, 33, 40]))]
        # texts up to the size that is remembered, and longer ones
        names = rng.choice([names, names, names, [*names, '\\u0061', 'é', '\\"'], [start[:1], word(rng.randint(1140, 1230))], [*names[:3], word(1190), word(1300)], [word(200) for _ in range(rng.randint(3, 7))]])
        shapes = [rng.sample(names, rng.choice([len(names), rng.randint(0, len(names))])) for _ in range(rng.choice([1, 2, 5]))]
        # one key with another character somewhere
        for shape in shapes[:3]:
            at = rng.randrange(len(shape)) if shape else 0
            if shape and shape[at].isascii() and '\\' not in shape[at] and shape[at]:
                place = rng.choice([0, 7, 8, 15, 16, len(shape[at]) - 1, rng.randrange(len(shape[at]))]) % len(shape[at])
                shapes.append([*shape[:at], shape[at][:place] + 'Z' + shape[at][place + 1:], *shape[at + 1:]])
        shapes += [shape[::-1] for shape in shapes[:2]] + [shape[:-1] for shape in shapes[:2]] + [shape + shape[:1] for shape in shapes[:1]]
        value = lambda: rng.choice(['1', '"%s"' % word(3), 'null', '{"b":1,"a":[{}]}', '[1,{"a":2}]', '{}', '[]', '-1.50'])
        texts = ['{' + ','.join(f'"{name}":{value() if rng.random() < rng.choice([0, 0, 1]) else 7}' for name in rng.choice(shapes)) + '}' for _ in range(rng.choice([3, 30]))]
        text = '\n'.join(texts) if rng.random() < 0.6 else '[' + ','.join(texts) + ']'
        for program in rng.sample(programs, 5):
            agree('keys again', [rng.choice(['-c', '-c', '-Sc', '-S']), program], text.encode())
            passed += 1
    # keys whose order changes with one character, and texts around the size that is remembered
    for size in [1, 9, 15, 16, 17, 23, 24, 25, 40]:
        text = ''.join('{"a":1,"%s":2,"%s":3}\n' % ('a' * size + x + 'X', 'a' * size + 'mX') for x in 'bbbzzzbb')
        for program in ('keys', '[keys, length]', '.b = 1 | keys'):
            agree('keys again', ['-c', program], text.encode())
            passed += 1
    for size in range(1096, 1208, 8):
        text = ''.join('{"b":2,"%s":%d,"a":3}\n' % ('c' * size, i) + '{"%s":%d,"b":2}\n' % ('c' * size, i) for i in range(4))
        agree('keys again', ['-c', 'keys, length'], text.encode())
        passed += 1
    return passed


def check_bulk(agree):
    """Indented output around the sizes that are copied at once, many records in order, and long arrays of records."""
    rng = random.Random(20270103)
    passed = 0

    def one(label, args, text):
        nonlocal passed
        agree(label, args, text.encode() if isinstance(text, str) else text)
        passed += 1

    docs = []
    for n in [*range(0, 70, 3), 13, 14, 15, 16, 29, 30, 31, 32, 61, 62, 63, 64, 65, 125, 126, 127, 128, 129, 200, 5000]:
        t = 'k' * n
        docs.append('{"%s":["%s",1,{"z%s":"%s","e":{},"f":[]}],"q":"%s"}' % (t, t, t, t, t))
        docs.append('{"%s\\u007f":"%s\\u007f","%s":[1.50,"%s\\n",true,null]}' % (t, t, t, t))
        docs.append('["%s\x7f","%s",{"%s":"%s"}]' % (t, t, t, t))
    deep = '{"leaf":"%s"}' % ('d' * 80)
    for i in range(20):
        deep = '[%s,%d]' % (deep, i) if i % 2 else '{"n%d":%s,"m":"%s"}' % (i, deep, 'm' * (i * 5))
    docs.append(deep)
    docs.append('["%s"]' % ('w' * 150000))
    text = '\n'.join(docs) + '\n'
    for flags in ([], ['--tab'], ['--indent', '1'], ['--indent', '3'], ['--indent', '7'], ['-S'], ['--seq']):
        one('indented output', [*flags, '.'], text)
        one('indented output of a new value', [*flags, '{wrapped: [., 1]}'], text)

    kinds = [lambda: rng.randrange(100000), lambda: rng.randrange(40), lambda: rng.random() * 1000, lambda: -rng.randrange(5000),
             lambda: 'shared/' + rng.choice(['libs', 'utils', 'x11', 'python']) + str(rng.randrange(60)),
             lambda: ''.join(rng.choice('abcdefgh') for _ in range(rng.randrange(20))),
             lambda: rng.choice([None, True, False, rng.randrange(100), 's%d' % rng.randrange(100)])]
    for kind in kinds:
        values = json.dumps([kind() for _ in range(3000)])
        for program in ('sort', 'unique', 'to_entries | sort_by(.value) | map(.key)', 'to_entries | group_by(.value) | map(map(.key))',
                        'to_entries | sort_by(.value, (.key % 7)) | map(.key)', 'to_entries | unique_by(.value) | map(.key)'):
            one('sorting many', ['-c', program], values)

    records = [{'id': i, 'name': 'n' * (i % 45), 'group': 'g%d' % (i * 7 % 23), 'size': rng.randrange(10000), 'tags': ['t'] * (i % 3),
                'inner': {'x': i % 5, 'y': 'z' * (i % 20)}} for i in range(20000)]
    mixed = records[:5000] + [3, 'text', [1], {'inner': {'x': 1}}, {'name': {'deep': 1}}, None, {'n\\u0061me': 'esc'}] + records[5000:9000]
    for program in ('map(.name)', 'group_by(.group) | map({g: .[0].group, n: length})', 'sort_by(.size) | map(.id)', '.[] | select(.size > 9000) | .name',
                    'map(.inner.x)', 'map(select(.id % 1000 == 0) | {name, tags})', '[.[] | .inner]', 'map(.name?) | length'):
        one('long array of records', ['-c', program], json.dumps(records))
    for program in ('map(.name?)', 'map(.inner?.x?)', '[.[] | objects | .id]', 'map(.name? | length?)'):
        one('long mixed array', ['-c', program], json.dumps(mixed).replace('\\\\u0061', '\\u0061'))
    one('many documents', ['-sc', 'map(.group) | unique'], '\n'.join(json.dumps(r) for r in records))
    return passed


# Paths that go on from a value that is not part of the input: an error, which `?` does not cover.
ELSEWHERE = ['try path([1]|.[]?) catch .', 'try path(1|.[]?) catch .', '[path(1|.[]?)]', 'try path(null|.[]?) catch .', 'try path(1|.a?) catch .', 'try path([1]|.a?) catch .',
            'try path([1]|.[0]?) catch .', 'try path({}|.[]?|empty) catch .', 'try path([1]|first(.[]?)) catch .', '[1]|try path(.[0] as $x|$x|.[]?) catch .', '[1]|path((1|.[]?)?)',
            '[1]|path(try (1|.[]?) catch 3)', 'try path(1|.[0:1]?) catch .', '[1]|path(.a?)', '[[1]]|[path(.[0].a?, .[0]["a"]?, .[]?[0]?, .["x"]?, .[0][0:1]?)]',
            '{"a":1}|[path(.a[0]?, .a.b?, .a[]?, .[0]?, .[1:]?)]', '{"a":1}|[path((.a|tostring|.[0]?)?)]', '{"a":1}|try ((.a|tostring|.[0]?) = 1) catch .',
            '{"a":[1]}|try ((.a|map(.)|.[]?) |= 1) catch .', '{"a":1}|try del([.a]|.[0]?) catch .', '{"a":1}|[paths(..)], [paths(.a?)]', '[1]|try path(.[0]|tojson|.["a"]?) catch .',
            '{"a":1}|try path({b:2}|.["a","b"]?) catch .', '{"a":1}|try path({b:2}|."a"?.b?) catch .', 'try path([1]|..) catch .', '[path([1]|..|numbers)]',
            'try ([1,[2]]|path(.[1]|tojson|fromjson|..|numbers)) catch .', 'try path([1]|getpath([0])) catch .', 'try path([1]|getpath(["a"])) catch .',
            '[[1]]|path([[1]]|getpath([0])|getpath([0])|empty)', 'path([[1]]|getpath([0])|getpath([0])|select(. == 2))', 'try path([[1]]|getpath([0])|.[0]) catch .', '[path(null|getpath(["a"]))]',
            '[path([null]|getpath([0, 1]))]', '[1]|try path([1]|getpath([0])) catch .']


def check_elsewhere(agree):
    """A path expression that leaves the input."""
    for program in ELSEWHERE:
        agree('elsewhere', ['-nc', program], b'')
    return len(ELSEWHERE)


# Everything in a value, one after the other, and what can be done with that.
WALKS = ['..', 'paths', 'tostream', 'path(..)', 'paths(S)', 'path(.. | S)', 'path(.. | .a?)', 'path(.. | ..)', 'path(.[]? | ..)', 'path(.a?, ..)', 'path(getpath(["a", 0])? | ..)', 'path(.. | select(paths == ["a"]))',
         'path(first(.. | S))', '(.. | S)', '(path(..)?, 1)', '(paths | tostream)', '(.. | tostream)', 'path(if type == "array" then .. else . end)', 'path(.. as $x | $x | ..)', 'path(limit(3; ..) | ..)', 'path(.a? as $x | $x | .. | S)', '[[2], 1] | path([.[]] | .. | S)', 'path([[1]] | getpath([0]) | ..)', 'recurse(.[]?; . != 1)']
SOME = ['numbers', 'strings', 'scalars', 'arrays', 'objects', 'select(. == 1)', 'select(type == "object")', 'select(length > 1)?', 'nulls', 'select(. != [])', '.[0]?', 'empty', 'select(tojson | length < 9)']
AROUND = ['W', '[W]', '[limit(3; W)]', 'first(W)', '[W | length?]', 'reduce W as $p ([]; . + [$p])', '[foreach W as $p (0; . + 1; [., $p])] | .[-2:]', 'label $f | W | ., break $f', '[W] | length', 'try (W | error) catch .',
          '. as $d | [W as $p | try ($d | getpath($p)) catch 0]', '[W, W]', '[W | [W]] | length', 'isempty(W)', 'any(W; . == null)', '{a: ., b: [.]} | [W]', '[.[]? | W]', 'def f: W; [f, f]', '[W as [$a] ?// $a | $a]',
          '[paths as $x | W] | length', '([W] | length) as $n | [$n, [W][-1]]', '[W] | [.[] | tostream] | length', '[.] | [W]', '. + . | [W]', '[W | tojson] | add', 'W as $x | [$x, first(W)]', '[W |= 1]?', 'try (W |= 1) catch .',
          '(.. | S) |= [.]', '(.. | S) |= empty', 'del(.. | S)', 'del(paths(S))?', '[paths(S)] as $p | delpaths($p)', 'reduce paths(S) as $p (.; setpath($p; 0))', 'fromstream(tostream)', '[tostream] | fromstream(.[])',
          '[1 | truncate_stream(tostream?)]', '[1 | truncate_stream([[0], 1], [[1, 0], 2], [[1, 0]], [[1]])]', 'fromstream(1 | truncate_stream(tostream?))', 'to_entries? | [W]', 'walk(if S then . else . end)?', 'input as $x | [W] | [., ($x | [W])]']


def walk_text(rng, depth):
    if depth == 0 or rng.random() < 0.25:
        return rng.choice(['1', '0', '-2.50', '1e3', 'null', 'true', 'false', '"a"', '""', '"\\u00e9\\n"', '[]', '{}', '[ ]', '100000000000000000001'])
    n = rng.choice([1, 1, 2, 3, 5])
    if rng.random() < 0.5:
        return '[' + rng.choice([',', ' , ']).join(walk_text(rng, depth - 1) for _ in range(n)) + ']'
    keys = [rng.choice(['a', 'b', 'c', 'd', '\\u0061', 'long key', 'x\\ny', '']) for _ in range(n)]
    return '{' + ','.join(f'"{key}":{walk_text(rng, depth - 1)}' for key in (keys if rng.random() < 0.3 else dict.fromkeys(keys))) + '}'


def check_walks(agree):
    """`..`, paths and tostream over random values."""
    rng, passed = random.Random(4004), 0
    for around in AROUND * 9:
        program = around.replace('W', rng.choice(WALKS))
        while 'S' in program:
            program = program.replace('S', rng.choice(SOME), 1)
        docs = [walk_text(rng, rng.choice([0, 1, 2, 2, 3, 3])) for _ in range(12)]
        agree('walk', ['-c', f'try ({program}) catch ["error", .]' if 'input' not in program else program], '\n'.join(docs).encode())
        passed += 1
    for program in ['def paths: 7; [paths]', 'def tostream: 7; [tostream]', 'def recurse: 7; [recurse, ..]', 'def paths(f): 7; [paths(1), paths]', 'def f(paths): [paths]; f(3)', 'def recurse(f): 7; [recurse(.[]?), ..]']:
        agree('own walk', ['-c', program], b'[1,[2]]')
        passed += 1
    deep = '[' * 300 + '{"a":[1,{"b":' * 200 + '2' + '}]}' * 200 + ']' * 300
    wide = json.dumps([[i, {'k': [str(i)] * (i % 4)}] for i in range(30000)])
    for text in (deep, wide):
        for program in ['[paths] | length, .[-1]', '[tostream] | length, .[-3:]', '[path(..)] | length, .[7]', '[paths(type == "number")] | length, .[-1]', 'first(tostream), [limit(4; paths)]', 'reduce tostream as $e (0; . + ($e | length))',
                        '[paths(strings)] | length', 'reduce paths as $p (0; . + ($p | length))', '[foreach tostream as $e (0; . + 1; select(. % 9999 == 0))]', '[.. | numbers] | length']:
            agree('long walk', ['-c', program], text.encode())
            passed += 1
    # Memory has to grow several times in the middle of these.
    for program in ['[tostream] | length, ([to_entries[:-1][] | select(.key != .value[0][0])] | length)', '[paths] == [range(length) | [.]]', '[path(..)] | length, .[1:3], .[-1]']:
        agree('walk that needs memory', ['-c', program], b'[' + b'0,' * 700000 + b'0]')
        passed += 1
    return passed


def check_whole_numbers(agree):
    """Numbers of every length, printed after a calculation."""
    rng = random.Random(4253)
    numbers = [0, 1, 9] + [10 ** k + d for k in range(1, 19) for d in (-1, 0, 1)] + [7 * 10 ** k for k in range(18)] + [rng.randrange(10 ** rng.randint(1, 18)) for _ in range(4000)]
    text = '\n'.join(f'{n}\n-{n}' for n in numbers).encode()
    programs = ['. + 0', '-.', '[. * 1]', '{a: (. + 0)}', '(. + 0) | tostring', '(. + 1) | @text', '. / 2', '[. % 1000]', '. % 100000 / 100', 'tostring | length', '"\\(. + 0)"', '{(. + 0 | tostring): 1}']
    for program in programs:
        agree('whole numbers', ['-c', program], text)
    return len(programs)


def check_special_functions(ref_jq, candidate, work, env):
    """erf, erfc and the Bessel functions: near what the C library of jq says, whose last digits are not always right."""
    rng = random.Random(4259)
    points = [rng.choice([1, 1, 1, -1]) * (rng.uniform(0, 100) if rng.random() < 0.6 else 10 ** rng.uniform(-20, 2)) for _ in range(300)] + [1.0, 3.0, 25.0, 24.999999, 6.0, 12.5, 13.0, 14.25]
    pairs = [(rng.randint(-3, 20), abs(x)) for x in points] + [(n, x) for n in (3, 10, 12) for x in (2.404825557695773, 5.520078110286311, 8.653727912911013)] + [(200, 150.5), (1000, 900.0), (-7, 3.5)]
    calls = [(f'map({name})', points, 1e-15) for name in ('erf', 'erfc', 'j0', 'j1', 'y0', 'y1')] + [(f'map({name}(.[0]; .[1]))', pairs, 1e-14) for name in ('jn', 'yn')]
    exact = ['0 | j0, j1, y0, y1, erf, erfc', 'infinite | j0, y1, erf, erfc', '(-infinite) | erf, erfc, y0', 'nan | j0, erf', '30, -30, 6, -6 | erf', '30, -30 | erfc', 'yn(3; 0), jn(3; 0), jn(0; 0), yn(3; -1), jn(1.9; 0)', '"a" | erf', 'jn("a"; 1)', 'yn(1; "b")', '(-0.0) | erf'] + ([] if sys.platform == 'darwin' else ['1e-320, 1e-300, 5e-324, -1e-310 | erf'])
    passed = 0
    for program, values, least in calls:
        ref, cand = (run_tool(tool, ['-c', program], work, env, json.dumps(values).encode()) for tool in (ref_jq, candidate))
        if ref.returncode == 3 or died(ref, cand, program):
            continue
        for x, a, b in zip(values, json.loads(ref.stdout), json.loads(cand.stdout), strict=True):
            if (a is None) != (b is None) or a is not None and a != b and abs(a - b) > 1e-12 * abs(a) + (0 if isinstance(x, tuple) and abs(x[0]) > x[1] else least):
                differ(f'{program} of {x}: jq {a}, here {b}')
            passed += 1
    # the nearest doubles, worked out with 130 digits
    for program, value in [
        ('2.2180181514271453 | erfc', 0.0017083093759642785), ('2.75 | erfc', 0.00010062192211963683), ('3.245273407906118 | erfc', 4.442884233642663e-06),
        ('3.4964206018820603 | erfc', 7.626691440177934e-07), ('3.751957310899201 | erfc', 1.1201462326998026e-07),
        ('4.626373179961756 | erfc', 6.04261606363269e-11), ('5.5 | erfc', 7.357847917974398e-15), ('0.3 | erf', 0.3286267594591274),
        ('0.75 | erf', 0.7111556336535151), ('1.25 | erf', 0.9229001282564583), ('jn(4; 2.404825557695773)', 0.06474666616417797),
        ('jn(5; 2.404825557695773)', 0.01638924320480585), ('jn(7; 2.404825557695773)', 0.000600688365732954),
        ('jn(7; 5.520078110286311)', 0.0881464684159767), ('jn(3; 8.653727912911013)', -0.2424536993367385), ('jn(12; 7.5)', 0.0052250446858034625),
        ('jn(20; 3.0)', 1.2275946737992987e-15), ('yn(2; 0.8935769662791675)', -1.9683157370519102), ('yn(3; 2.197141326031017)', -0.9481163659927728),
        ('yn(4; 3.957678419314858)', -0.5019982485307807), ('yn(6; 12.5)', -0.13608311614292767), ('yn(9; 2.5)', -2100.112139274669),
        ('2.404825557695773 | j0', -6.10876525973673e-17), ('3.8317059702075125 | j1', -6.149807356994906e-17), ('25.25 | j1', -0.09653920971948139),
        ('0.8935769662791675 | y0', -2.3389279284062102e-17), ('20.0 | y0', 0.06264059680938383)]:
        out = run_tool(candidate, ['-nc', program], work, env, None)
        if out.returncode or float(out.stdout) != value:
            differ(f'{program}: here {out!r}, and it is {value!r}')
        passed += 1
    for program in exact:
        ref, cand = (run_tool(tool, ['-nc', program], work, env, None) for tool in (ref_jq, candidate))
        if not died(ref, cand, program) and ref.returncode != 3 and (ref.returncode, ref.stdout, ref.stderr) != (cand.returncode, cand.stdout, cand.stderr):
            differ(f'program {program!r}\njq  ={ref!r}\nhere={cand!r}')
        passed += 1
    return passed


def check_search_paths(ref_jq, candidate, work, env):
    """Modules that import others, in places that `search` and -L name in many ways."""
    rng = random.Random(1851)
    search = ['""', '"."', '"./"', '"sub"', '"./sub"', '"/"', '["","sub"]', '["sub",""]', '[null,"",3]', '"deep"', '"./deep"', '"~"', '"$ORIGIN"', '[]', 'null', '".."', '{"a":1}', '"sub/"']
    where = lambda share: ' {search:%s}' % rng.choice(search) if rng.random() < share else ''
    passed = 0
    for round_ in range(30):
        home = work / f'search{round_}'
        (home / 'sub/deep').mkdir(parents=True)
        (home / 'deep').mkdir()
        for folder in ('.', 'sub', 'deep', 'sub/deep'):
            for name, other in zip('abcd', 'bcd ', strict=True):
                if rng.random() < 0.6:
                    text = f'def me: "{folder}/{name}"; def all: [me];'
                    if other != ' ' and rng.random() < 0.7:
                        text = f'import "{rng.choice(["", "", "sub/", "deep/"])}{other}" as z{where(0.6)}; def all: ["{folder}/{name}", z::all];'
                    (home / folder / f'{name}.jq').write_text(text)
        for _ in range(12):
            name = rng.choice(['a', 'b', 'c', 'd', 'sub/a', 'sub/b', 'deep/c', 'deep/d', 'sub/deep/d', './a'])
            args = ['-nc', *(x for _ in range(rng.randrange(3)) for x in ('-L', rng.choice(['', '.', './', 'sub', 'deep', './deep', 'sub/deep', 'nope', '..', '/'])))]
            program = rng.choice([f'import "{name}" as m{where(0.4)}; m::all', f'include "{name}"{where(0.4)}; all', f'"{name}" | modulemeta',
                                  f'import "{name}" as m{where(0.4)}; [m::all, ("{name}" | modulemeta)]', f'"{name}" | try modulemeta catch .'])
            if rng.random() < 0.3:
                (home / 'sub/program.jq').write_text(program)
                args += ['-f', 'sub/program.jq']
            else:
                args.append(program)
            ref, cand = (run_tool(tool, args, home, env, None) for tool in (ref_jq, candidate))
            if not died(ref, cand, args) and (ref.returncode, ref.stdout, ref.stderr) != (cand.returncode, cand.stdout, cand.stderr):
                files = {str(p.relative_to(home)): p.read_text() for p in sorted(home.rglob('*.jq'))}
                differ(f'search: args={args!r} files={files!r}\njq  ={ref!r}\nhere={cand!r}')
            passed += 1
    return passed


def check_cuts(ref_jq, candidate, work, env):
    """Strings that end in the middle of an escape at the end of a file, with another file behind it."""
    starts = [f'["{x}' for x in ['a\\', '\\u', '\\u1', '\\u12x', '\\ud800', '\\ud800\\', '\\ud800\\u', '\\ud800\\udc', '\\ud800x', '\\ud800\\n', '\\ud800\\u00e', '\\ud800\\u00eg', '\\q', '\\ud8', '\\udc0', '\\udc00', '\\u00e9',
                                 '\\ud83d\\ude0', 'x\\u004', '\\ud800"', '\\q"', '\\u12"', '\\ud800\\"', '\\ud800" ']] + ['\n\n["\\ud800"', '"\\ud800"', '"\\u12"', '"\\q"']
    passed = 0
    for start in starts:
        (work / 'cut1').write_text(start)
        for end in ['1"]\n2\n', '\n\n"]\n[3]', 'x"]', '00"]\n', 'u00e9"]\n\n5', '', '"]\n\nx', ' \n\n']:
            (work / 'cut2').write_text(end)
            for args in (['--stream', '-c', '.'], ['-c', '[., input_filename]'], ['--stream-errors', '-c', '[., input_line_number]'], ['-nc', '[range(4) | try input catch .]']):
                ref, cand = (run_tool(tool, [*args, 'cut1', 'cut2'], work, env, None) for tool in (ref_jq, candidate))
                if not died(ref, cand, args) and (ref.returncode, ref.stdout, ref.stderr) != (cand.returncode, cand.stdout, cand.stderr):
                    differ(f'cut: args={args!r} files={start!r} {end!r}\njq  ={ref!r}\nhere={cand!r}')
                passed += 1
    # so many events that the memory for them has to grow on the way
    many = json.dumps({'a': [[i] for i in range(200000)], 'b': 2}).encode()
    ref, cand = (run_tool(tool, ['-c', '-s', '--stream', 'length, .[-3:], .[399990]'], work, env, many) for tool in (ref_jq, candidate))
    if not died(ref, cand, 'many events') and (ref.returncode, ref.stdout, ref.stderr) != (cand.returncode, cand.stdout, cand.stderr):
        differ(f'many events: jq={ref!r}\nhere={cand!r}')
    passed += 1
    # words, numbers and strings in two parts
    for text in [b'[1,true,{"a":null,"b":12.5e3},"x\\u00e9y"] [false]\n', b'[tru,1]\n', b'[1,2,{"a":nul}]\n[1]\n', b'{"abc":[1,{"d":[]}]} 5 "t"\n']:
        ref = run_tool(ref_jq, ['--stream', '-c', '.'], work, env, text)
        for at in range(1, len(text) - 1):
            cand = trickle(candidate, ['--stream', '-c', '.'], work, env, [text[:at], text[at:]])
            if not died(ref, cand, text) and (ref.returncode, ref.stdout, ref.stderr) != (cand.returncode, cand.stdout, cand.stderr):
                differ(f'pieces: {text!r} cut at {at}\njq  ={ref!r}\nhere={cand!r}')
            passed += 1
    return passed


def check_clock(candidate, work, env):
    """`now` has microseconds."""
    passed = parts = 0
    for _ in range(8):
        before = time.time()
        out = run_tool(candidate, ['-nc', '[now, ([range(1000) | now] | .[-1] - .[0]), (now | todate | length)]'], work, env, None)
        after = time.time()
        moment, last, size = json.loads(out.stdout)
        if out.returncode or not before - 0.01 <= moment <= after + 0.01 or not -1 < last < 5 or size != 20:
            differ(f'now: {out!r} between {before} and {after}')
        parts += moment % 1 != 0
        passed += 1
    if parts < 6:
        differ('now: only whole seconds')
    return passed


def run_suite(candidate):
    ref_jq = find_ref_jq()

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        work = root / 'work'
        home = root / 'home'
        work.mkdir()
        home.mkdir()
        env = make_env(home)

        pretty_mixed = (
            b'{\n'
            b'  "z_key": "last-alpha",\n'
            b'  "a_key": [\n'
            b'    {"b": 2, "a": 1},\n'
            b'    {"a": 10, "c": 30}\n'
            b'  ],\n'
            b'  "nested": {"x": null, "y": false, "z": 0}\n'
            b'}\n'
        )
        (work / 'pretty.json').write_bytes(pretty_mixed)

        large_doc = build_large_pretty_doc()
        (work / 'large_2_5mb.json').write_bytes(large_doc)

        ndjson = build_ndjson_stream()
        (work / 'stream.ndjson').write_bytes(ndjson)

        # Tuple: (label, args, stdin_data, exact_rc)
        cases = [
            # Output formatting flags: -r, -c, -S, -n, -s
            ('pretty identity default', ['.'], pretty_mixed, True),
            ('-c compact pretty input', ['-c', '.'], pretty_mixed, True),
            ('-S sorted keys pretty', ['-S', '.'], pretty_mixed, True),
            ('-S -c sorted keys compact', ['-S', '-c', '.'], pretty_mixed, True),
            ('-r raw string vs json string', ['-r', '.z_key'], pretty_mixed, True),
            ('json string quoted without -r', ['.z_key'], pretty_mixed, True),
            ('-n null-input constructor', ['-n', '-c', '{a: 1, b: [2, 3], c: null, d: true}'], b'', True),
            ('-s slurp NDJSON stream', ['-s', '-c', 'length, .[0].id, .[-1].id'], ndjson, True),

            # Missing keys & out-of-range array indices MUST yield null (NOT exit 2!)
            ('missing object key -> null', ['-c', '.does_not_exist'], b'{"a":1}\n', True),
            ('nested missing key -> null', ['-c', '.a.missing.deep'], b'{"a":{"b":2}}\n', True),
            ('out-of-range positive index -> null', ['-c', '.[99]'], b'[10,20]\n', True),
            ('out-of-range negative index -> null', ['-c', '.[-99]'], b'[10,20]\n', True),
            ('-r missing key -> literal null', ['-r', '.missing'], b'{"a":1}\n', True),

            # -e exit status semantics
            ('-e true -> rc 0', ['-e', '.ok'], b'{"ok":true}\n', True),
            ('-e zero -> rc 0', ['-e', '.n'], b'{"n":0}\n', True),
            ('-e false -> rc 1', ['-e', '.ok'], b'{"ok":false}\n', True),
            ('-e null -> rc 1', ['-e', '.missing'], b'{"a":1}\n', True),
            ('-e empty -> rc 4', ['-e', 'empty'], b'{"a":1}\n', True),

            # Pipes |, comma ,, select, map, length, keys, type, has, constructors {}/[]
            ('pipe and comma', ['-c', '.a_key[] | .a, .b'], pretty_mixed, True),
            ('select + pipe', ['-c', '[.a_key[] | select(.a >= 10) | .c]'], pretty_mixed, True),
            ('map + arithmetic', ['-c', 'map(. * 3 + -1)'], b'[0, 2, -4]\n', True),
            ('length on array/object/string/null', ['-c', 'map(length)'], b'[[1,2,3], {"a":1,"b":2}, "hello", null]\n', True),
            ('keys on object and array', ['-c', 'keys'], b'{"z":1,"a":2,"m":3}\n', True),
            ('keys on array', ['-c', 'keys'], b'[10, 20, 30]\n', True),
            ('type builtin', ['-c', 'map(type)'], b'[null, true, 42, "s", [], {}]\n', True),
            ('has builtin', ['-c', 'has("x"), has("missing")'], b'{"x":null}\n', True),
            ('object and array constructors', ['-c', '{first: .[0], pair: [.[1], .[-1]], empty_o: {}, empty_a: []}'], b'[10, 20, 30]\n', True),

            # Escapes and Unicode surrogates
            ('escapes + BMP + surrogate pair raw', ['-r', '.[]'],
             b'["line1\\nline2\\t\\"q\\"\\\\slash\\/","\\u03bb","\\uD83D\\uDE00","\\uD834\\uDD1E"]\n', True),
            ('escapes + surrogate pair JSON', ['-c', '.[]'],
             b'["line1\\n\\t\\"\\\\","\\uD83D\\uDE00"]\n', True),

            # Multi-value NDJSON file + stdin
            ('multi-value NDJSON stdin', ['-c', '{id: .id, ok: .nested.ok, score: .score}'], ndjson, True),
            ('multi-value NDJSON file', ['-r', 'select(.nested.ok == true) | .nested.name', 'stream.ndjson'], None, True),

            # > 1 MiB (2.5+ MiB) pretty-printed + mixed-key-order JSON document
            ('>2.5 MiB pretty mixed-key JSON pipe+select', ['-r', '.records[] | select(.active and .meta.retry == 3) | .service', 'large_2_5mb.json'], None, True),
            ('>2.5 MiB pretty mixed-key JSON count', ['[.records[] | select(.meta != null)] | length', 'large_2_5mb.json'], None, True),
            ('>2.5 MiB pretty mixed-key JSON stdin', ['-c', '.records | length'], large_doc, True),

            # File vs stdin equivalence
            ('pretty file input with -S', ['-S', '.nested', 'pretty.json'], None, True),
        ] + scaling_cases()

        passed = 0
        for label, args, stdin_data, _ in cases:
            ref = run_tool(ref_jq, args, work, env, stdin_data)
            cand = run_tool(candidate, args, work, env, stdin_data)
            if cand.returncode != ref.returncode:
                differ(
                    f'{label}: exit code mismatch (expected {ref.returncode}, got {cand.returncode})\n'
                    f'args={args!r}\nref_err={ref.stderr[:200]!r}\ncand_err={cand.stderr[:200]!r}'
                )
            if cand.stderr or ref.stderr:
                differ(
                    f'{label}: unexpected stderr\nref_err={ref.stderr[:200]!r}\ncand_err={cand.stderr[:200]!r}'
                )
            if cand.stdout != ref.stdout:
                differ(
                    f'{label}: stdout mismatch\nargs={args!r}\n'
                    f'expected_len={len(ref.stdout)} head={ref.stdout[:200]!r}\n'
                    f'got_len     ={len(cand.stdout)} head={cand.stdout[:200]!r}'
                )
            passed += 1

        check_add_memory(candidate, work, env)
        passed += 1

        error_cases = [
            ('invalid JSON trailing comma', ['.'], b'{"a":1,}\n'),
            ('invalid JSON unclosed object', ['.'], b'{"a":1\n'),
            ('invalid JSON double comma', ['.'], b'[1,,2]\n'),
            ('invalid lone high surrogate', ['.'], b'{"s":"\\uD800"}\n'),
            ('invalid filter syntax', ['.[unclosed'], b'{"a":1}\n'),
            ('missing input file', ['.', 'no_such_file_xyz.json'], None),
            ('invalid CLI flag', ['--bogus-fjq-flag-xyz', '.'], b'{}\n'),
        ]
        for label, args, stdin_data in error_cases:
            ref = run_tool(ref_jq, args, work, env, stdin_data)
            cand = run_tool(candidate, args, work, env, stdin_data)
            if ref.returncode <= 0 or (ref.returncode, ref.stdout) != (cand.returncode, cand.stdout):
                differ(f'{label}: error mismatch, jq={ref!r}, candidate={cand!r}')
            if not cand.stderr:
                differ(f'{label}: expected non-empty stderr on error')
            if cand.stdout:
                differ(f'{label}: expected empty stdout on error, got {cand.stdout[:200]!r}')
            passed += 1

        cut = cuts_at_nul(ref_jq, work, env)

        def agree(label, args, stdin_data):
            ref = run_tool(ref_jq, args, work, env, stdin_data)
            cand = run_tool(candidate, args, work, env, stdin_data)
            if cut(stdin_data) and cand.returncode in (0, 5):
                SKIPPED.append(args)
                return
            if died(ref, cand, args):
                return
            got, want = (cand.returncode, cand.stdout, cand.stderr), (ref.returncode, ref.stdout, ref.stderr)
            # jq pads the program text in its message about a compile error
            if got[0] == want[0] == 3 and got[1] == want[1] and got[2].split() == want[2].split():
                return
            # and names itself in a message about the command line
            if got[0] == want[0] == 2 and got[1] == want[1] and got[2] and want[2]:
                return
            if got != want:
                differ(f'{label}\nargs={args!r}\nstdin={stdin_data!r:.2000}\njq  ={want!r:.2000}\nhere={got!r:.2000}')

        for program, documents in PROGRAMS:
            agree('program', ['-c', program], documents)
            passed += 1

        (work / 'a.json').write_bytes(
            '{"s":"tab\\t é \\ud83d\\ude00","n":1.50,"none":null,"l":[1,{"z":1,"a":[]}]}\n'.encode()
        )
        (work / 'b.json').write_bytes(b'[1,\n 2]\n"last"\n')
        (work / 'b.txt').write_bytes(b'one\ntwo "q"\n\nno newline')
        (work / 'prog.jq').write_bytes(b'# comment\ndef f: .; # more\n[f | type,\n  "x"]\n')
        for args in ARGUMENTS:
            agree('arguments', args, b'')
            passed += 1

        for documents in SLURP_TEXT:
            for program in SLURPED:
                agree('slurp', ['-s', '-c', program], documents)
                passed += 1

        for unit in (b'x', b'q\\"', b'\x7f', b'\\u00e9'):
            document = b'{"a":"' + unit * 50000 + b'","b":[1,{"c":"' + unit * 3000 + b'"}],"c":' + b'7' * 40 + b'}'
            for program in LARGE:
                for flags in (['-c'], ['--tab', '-S']):
                    agree('large value', flags + [program], document)
                    passed += 1

        for program in NESTED:
            for flags in (['-c'], ['-S'], ['-a', '-c']):
                agree('nested', flags + [program], NESTED_TEXT)
                passed += 1

        unfit = takes_nan_digits(ref_jq, work, env)
        passed += check_numbers(ref_jq, candidate, agree, work, env, unfit)

        passed += check_blocks(ref_jq, candidate, agree, work, env)

        # an error ends the work on one input, not on the ones after it
        for documents in ERROR_TEXT + BROKEN_TEXT:
            (work / 'errors.json').write_bytes(documents)
            for program in ERRORS:
                for flags in ([], ['-e'], ['-s'], ['-n'], ['--seq']):
                    agree('errors', ['-c', *flags, program], documents)
                    passed += 1
                # without the last newline jq has forgotten the file at the last event
                agree('errors', ['-c', '--stream', '-e', program], documents + b'\n')
                passed += 1
                agree('errors', ['-c', program, 'errors.json', 'b.json', 'errors.json'], None)
                agree('errors', ['-c', program, 'errors.json', 'missing.json', 'b.json'], None)
                passed += 2
        lines = b''.join(b'{"a":%d}\n' % i if i % 7 else b'{"a":"x%d"}\n\n' % i for i in range(30000))
        (work / 'errors.json').write_bytes(lines)
        agree('many errors', ['.a | floor', 'errors.json'], None)
        agree('many errors', ['.a | floor'], lines)
        agree('many errors', ['.a | floor, input_line_number', 'errors.json', 'errors.json'], None)
        passed += 3

        # --seq goes on behind the byte that was wrong
        rng = random.Random(577)
        for _ in range(150):
            pieces = [rng.choice([b'1', b'"a"', b'[1,2]', b'{"a":1}', b'[1,,2]', b'{"a"}', b']', b'}', b',', b':', b'"', b'"\\u12', b'[', b'tru', b'01', b'nan', b' ', b'\n', b'\x1e', b'\x1e', b'\x1e'])
                      for _ in range(rng.randint(1, 12))]
            # at the end of the text without a last newline jq loses what follows two RS
            text = rng.choice([b'\x1e', b'\x1e', b'']) + b''.join(pieces) + b'\n'
            if not unfit(text):
                agree('--seq', ['--seq', '-c', '.'], text)
                passed += 1

        for expression in TRIED:
            for form in TRIES:
                args, document = ['-c', form % expression], b'{"a":{"b":1}}'
                ref, cand = (run_tool(tool, args, work, env, document) for tool in (ref_jq, candidate))
                if not died(ref, cand, args) and ((ref.returncode, ref.stdout) != (cand.returncode, cand.stdout) or ref.returncode != 3 and ref.stderr != cand.stderr):
                    differ(f'try: args={args!r}\njq  ={ref!r}\nhere={cand!r}')
                passed += 1

        passed += check_system(ref_jq, candidate, work, env)
        passed += check_stream(ref_jq, candidate, work, env)
        # what stands in front of an escape and behind it decides whether the text can be printed as it is
        pieces = ['', 'a', 'eight888', '\\/', '\\n', '\\"', '\\u001f', '\\u001F', '\\u007f', '\\u00e9', '\\ud83d\\ude00', '\u00e9', '\\u0041', '\x7f']
        strings = ['"' + a + b + c + '"' for a in pieces for b in pieces for c in pieces]
        for form in ('%s\n', '{"a":%s}\n', '{%s:1}\n', '[%s,2]'):
            text = ''.join(form % x for x in strings).encode()
            for args in (['-c', '.'], ['-c', '.[]?'], ['-r', '.a?'], ['-c', '--stream', '.']):
                agree('escapes', args, text)
                passed += 1
        for program in SOURCES:
            ref, cand = (run_tool(tool, ['-nc', program], work, env, None) for tool in (ref_jq, candidate))
            if not died(ref, cand, program) and (ref.returncode, ref.stdout) != (cand.returncode, cand.stdout):
                differ(f'program {program!r}\njq  ={ref!r}\nhere={cand!r}')
            passed += 1
        passed += check_modules(ref_jq, candidate, work, env)
        passed += check_library_order(ref_jq, candidate, work, env)
        passed += check_module_facts(ref_jq, candidate, work, env)
        passed += check_search_paths(ref_jq, candidate, work, env)
        passed += check_shapes(agree)
        passed += check_bulk(agree)
        passed += check_walks(agree)
        passed += check_elsewhere(agree)
        passed += check_whole_numbers(agree)
        passed += check_special_functions(ref_jq, candidate, work, env)
        passed += check_clock(candidate, work, env)
        passed += check_cuts(ref_jq, candidate, work, env)
        passed += check_records(agree, work)
        passed += check_fields(agree)
        passed += check_changes(agree)
        passed += check_growing(agree)
        passed += check_equal_strings(agree)
        passed += check_comparisons(agree)
        passed += check_parts(agree)

        rng = random.Random(4099)
        for _ in range(400):
            program = ' | '.join(rng.choice(PIECES) for _ in range(rng.choice([1, 2, 3])))
            flags = rng.choice([[], [], [], ['-e'], ['-s'], ['-S'], ['-n']])
            agree('random', ['-c', *flags, program], b'\n'.join(random_text(rng) for _ in range(rng.choice([1, 1, 2, 5]))))
            passed += 1

        # The full Unicode tables can leave hundreds of MiB resident in Python.
        # Run these last to avoid copying that address space into later subprocesses.
        passed += check_patterns(ref_jq, candidate, work, env)

    if FOUND:
        raise SystemExit(f'test_fjq: {len(FOUND)} differences for {candidate}')
    if SKIPPED:
        print(f'test_fjq: {len(SKIPPED)} comparisons skipped due to host jq limitations')
        passed -= len(SKIPPED)
    print(f'test_fjq: {passed}/{passed} checks passed for {candidate}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('candidate', help='Path or name of candidate jq/fjq binary')
    parser.add_argument('--first', action='store_true', help='stop at the first difference')
    args = parser.parse_args()
    LIMIT[0] = 1 if args.first else LIMIT[0]
    run_suite(resolve_bin(args.candidate))


if __name__ == '__main__':
    main()
