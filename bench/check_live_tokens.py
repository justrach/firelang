#!/usr/bin/env python3
"""Differential and mutation checks for the resident token overlay."""
import ctypes
import importlib.util
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from build_edits import ROOT, driver
from check_live_lookup import differential
from resident_profile import overlay


def lexical(emit):
    first = b'sK(t,7,"same",0,0,0,"tail",0)'
    second = b'sK(t,18,0,"other",0,0,0,0)'
    pair = first + b'+' + second

    def rewrite(line):
        return emit.GROUPS.sub(emit.packed, line)

    lowered = rewrite(pair)
    assert lowered.count(b'sys_fire_type_set(') == 1
    assert b'"EAHsameEALtailFATother"' in lowered
    assert b'then ' + pair + b' else liveSet)' in lowered
    assert rewrite(first + b'+' + first) == first + b'+' + first
    for code in (b'-- ' + pair, b'ns.' + first, b'2*' + pair, pair + b' / 2',
                 pair.replace(b'(t,18', b'(u,18'), pair.replace(b'"other"', b'"tail"'),
                 first.replace(b',7,', b',676,'), first.replace(b'"tail"', b'"' + b'z'*26 + b'"')):
        assert rewrite(code) == code, code


def slots(emit, scratch):
    """Compare every packed lookup with the ungrouped literal positions."""
    header = (ROOT / 'bootstrap/live/type.h').read_text()
    source = scratch / 'slots.c'
    source.write_text('#include <stdint.h>\n#include <string.h>\n'
                      'enum { PARSE_SLAB = 1048576 + 131072, LIVE_ARENA_END = 8388608 };\n'
                      + header[header.index('uint64_t fire_type_set('):])
    lib = scratch / 'slots.so'
    shared = ['-dynamiclib'] if sys.platform == 'darwin' else ['-shared', '-fPIC']
    subprocess.run([os.environ.get('CC') or 'cc', '-std=c11', '-O2', *shared, source, '-o', lib], check=True)
    lookup = ctypes.CDLL(str(lib)).fire_type_set
    word = ctypes.c_uint64
    lookup.argtypes = [ctypes.POINTER(word), word, word, ctypes.c_char_p]
    lookup.restype = word
    arena = (word * 8)()
    probes = 0
    for path in (ROOT / 'bootstrap').glob('*.fire'):
        for match in emit.GROUPS.finditer(path.read_bytes()):
            lowered = emit.packed(match)
            if lowered == match[0]:
                continue
            rows = {}
            for _, base, args in re.findall(emit.SK, match[0]):
                for i, token in enumerate(args[1:].split(b',')):
                    if token != b'0':
                        rows[token[1:-1]] = int(base) + i
            table = re.search(rb'sys_fire_type_set\(rtRoot\(\),\w+,(\d+),"([^"]+)"\)', lowered)
            assert table, lowered
            for key in rows:
                for text in (key, key[:-1], key + b'.', key[:-1] + b'Z', key.swapcase(), b''):
                    buf = ctypes.create_string_buffer(text)
                    arena[2] = ctypes.addressof(buf)
                    arena[5] = len(text)
                    assert lookup(arena, 4, int(table[1]), table[2]) == rows.get(text, 0), text
                    probes += 1
    assert probes and lookup(arena, 8388607, 0, b'') == 8388608
    arena[4], arena[5] = 1179647, 2
    assert lookup(arena, 4, 0, b'') == 8388608
    print(f'{probes} grouped token probes and two invalid arena references passed.')


def main():
    if sys.platform not in ('darwin', 'linux'):
        print('SKIP resident checking requires macOS or Linux')
        return
    spec = importlib.util.spec_from_file_location('live_emit', ROOT / 'bootstrap/live/emit.py')
    emit = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(emit)
    lexical(emit)
    os.environ['FIRE_CACHE_VERIFY'] = '1'
    with tempfile.TemporaryDirectory(prefix='fire-tokens-') as tmp:
        fire = driver(ROOT, Path(tmp) / 'tree')
        live = fire.parent / 'bootstrap/live'
        slots(emit, Path(tmp))
        overlay('tokens', live)
        for target in ('macos-arm64', 'linux-x64', 'windows-x64'):
            differential(fire, target)
    print('Resident token grouping, dispatch, visibility and collision checks passed.')


if __name__ == '__main__':
    main()
