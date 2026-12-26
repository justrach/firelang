#!/usr/bin/env python3
"""Differential tests for the private, validated libSystem interface."""
import importlib.util
import os
from pathlib import Path
import struct
import sys
import tempfile
from unittest.mock import patch

from check_resident import ROOT, driver, session


def reject_bad_images(image, stub):
    assert stub(image)
    for end in (0, 32, 256, len(image) // 2):
        assert stub(image[:end]) is None
    pos, commands = 32, {}
    for _ in range(struct.unpack_from('<I', image, 16)[0]):
        cmd, size = struct.unpack_from('<2I', image, pos)
        commands.setdefault(cmd, pos)
        pos += size
    symbols = struct.unpack_from('<I', image, commands[2] + 8)[0]
    first = struct.unpack_from('<I', image, commands[11] + 24)[0]
    chain = struct.unpack_from('<I', image, commands[0x80000034] + 8)[0]
    records = chain + struct.unpack_from('<I', image, chain + 8)[0]
    dylib = commands[12]
    for offset, word in [(0, 0), (dylib, 0x80000018), (dylib, 0x8000001f),
                         (dylib + 16, 0), (commands[2] + 8, 0xffffffff),
                         (commands[25] + 4, 0), (symbols + 4, 0xa),
                         (symbols + first * 16 + 4, 0x01400001),
                         (symbols + first * 16 + 4, 0x02000001),
                         (chain + 8, 0xffffffff), (records, 0x101)]:
        mutant = bytearray(image)
        struct.pack_into('<I', mutant, offset, word)
        assert stub(bytes(mutant)) is None, (offset, word)
    pos = commands[25]
    while not struct.unpack_from('<I', image, pos + 64)[0]:
        pos += struct.unpack_from('<I', image, pos + 4)[0]
    mutant = bytearray(image)
    mutant[pos + 72 + 64] = 13  # S_INTERPOSING
    assert stub(bytes(mutant)) is None
    mutant = bytearray(image)
    mutant[dylib + 16] ^= 1
    assert stub(bytes(mutant)) != stub(image)


def check(fire, fault=None):
    root = fire.parent
    script = root / 'bootstrap/live/driver.py'
    if fault:
        source = script.read_text()
        old, new = fault
        assert source.count(old) == 1
        script.write_text(source.replace(old, new))
    spec = importlib.util.spec_from_file_location('fast_driver', script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    one, two = '#eval Float.pow(2, 3)\n', '#eval Float.pow(3, 2)\n'
    a, b = b'Float.pow(2, 3) = 4607182418800017408\n', b'Float.pow(3, 2) = 4607182418800017408\n'
    # session compares the whole file with a fresh uncached build, executes
    # both and checks the last good output survives a failed compiler request.
    with session(fire, 'build', 1, one) as edit:
        initial = edit(one, a)
        if fault and fault[0].startswith('return candidate'):
            assert b'fastlink: ineligible' in initial, initial
            assert b'fastlink: linked' not in edit(two, b)
            return
        assert b'fastlink: calibrated' in initial, initial
        image = (root.parent / 'live app').read_bytes()
        reject_bad_images(image, module.system_stub)
        changed = edit(two, b)
        if fault:
            assert b'fastlink: fallback' in changed, changed
            return
        assert b'fastlink: linked' in changed, changed
        assert (root.parent / 'live app').read_bytes() != image
        edit('def wrong() : u64 ensures result = 3 := 4\n', error=b'cannot prove postcondition')
        assert b'resident link: reuse' in edit(two + '-- retained output\n', b)
        changed = edit('#eval Float.mod(2, 3)\n', b'Float.mod(2, 3) = 2\n')
        assert b'fastlink: linked' not in changed, changed
        assert b'fastlink: linked' in edit('#eval Float.mod(1, 3)\n', b'Float.mod(1, 3) = 1\n')
        runtime = root / 'runtime/float.c'
        runtime.write_bytes(runtime.read_bytes() + b'\n/* changed runtime */\n')
        assert b'resident link: full' in edit(one, a)
        assert b'resident link: full' in edit('def main() : u64 := 0\n', b'')


def main():
    if sys.platform != 'darwin':
        print('SKIP direct SDK linking requires macOS')
        return
    faults = [None, ('return candidate, image', 'return candidate, image + b"x"'),
              ('tbd.write_bytes(stub)', 'tbd.write_bytes(stub if (obj.parent / "program").exists() else b"bad")')]
    with tempfile.TemporaryDirectory(prefix='fire-link-') as tmp, patch.dict(
            os.environ, FIRE_LIVE_LINK='0', FIRE_LIVE_FASTLINK='1', FIRE_LIVE_FASTLINK_STATS='1',
            FIRE_LIVE_LINK_STATS='1', FIRE_CACHE_VERIFY='1'):
        for i, fault in enumerate(faults):
            fire = driver(ROOT, Path(tmp) / str(i) / 'compiler tree')
            check(fire, fault)
    print('PASS: compact native links, exact import guards, failed probes, fallback and mutations')


if __name__ == '__main__':
    main()
