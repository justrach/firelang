#!/usr/bin/env python3
"""Check strong local binding reuse against full macOS native links."""
import importlib.util
import os
from pathlib import Path
import struct
import sys
import tempfile
from unittest.mock import patch

from check_resident import ROOT, driver, session


def load(script):
    spec = importlib.util.spec_from_file_location('bind_driver', script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def guards(module, image):
    providers = set()
    assert module.system_stub(image, providers)
    power, mod = b'_fire_f64_pow', b'_fire_f64_mod'
    a, b = (power, b'_printf'), (mod, b'_printf')
    assert {power, mod} <= providers and b'_printf' not in providers
    assert module.same_bindings(a, b, providers)
    assert not module.same_bindings(a, b, None)
    assert not module.same_bindings(a, b, providers - {mod})
    assert not module.same_bindings(a, (mod, b'_putchar'), providers)
    assert not module.same_bindings(a, (mod, mod, b'_printf'), providers)
    assert not module.same_bindings(a, (b'_fire_f64_missing', b'_printf'), providers)

    # A name alone cannot establish a provider. Change its linkage,
    # descriptor, section or address without changing the spelling.
    pos = 32
    for _ in range(struct.unpack_from('<I', image, 16)[0]):
        cmd, size = struct.unpack_from('<II', image, pos)
        if cmd == 2:
            symbols, n, strings = struct.unpack_from('<III', image, pos + 8)
        pos += size
    for i in range(n):
        at = symbols + 16 * i
        index = struct.unpack_from('<I', image, at)[0]
        if image.startswith(power + b'\0', strings + index):
            break
    else:
        raise AssertionError('missing runtime symbol')
    for offset, fmt, new in ((4, 'B', 14), (5, 'B', 0), (6, 'H', 0x80), (8, 'Q', 0)):
        bad = bytearray(image)
        struct.pack_into('<' + fmt, bad, at + offset, new)
        found = set()
        assert module.system_stub(bytes(bad), found) is None or power not in found


def check(fire, fault=False):
    script = fire.parent / 'bootstrap/live/driver.py'
    if fault:
        # Remove a provider only from the private candidate's check,
        # after successful calibration against the regular SDK link.
        source = script.read_text()
        anchor = '        found = set() if providers is not None else None'
        assert source.count(anchor) == 1
        script.write_text(source.replace(anchor, anchor + '''
        if found is not None and not (obj.parent / "program").exists():
            found.add(b"_fire_f64_unexpected")'''))
    module = load(script)
    one = '#eval Float.pow(2, 3)\n'
    two = '#eval Float.mod(2, 3)\n'
    # session checks fresh executable bytes, stdout and rollback on failure.
    with session(fire, 'build', 1, one) as edit:
        assert b'fastlink: calibrated' in edit(one, b'Float.pow(2, 3) = 4607182418800017408\n')
        guards(module, (fire.parent.parent / 'live app').read_bytes())
        log = edit(two, b'Float.mod(2, 3) = 2\n')
        if fault:
            assert b'fastlink: fallback' in log, log
            return
        assert b'fastlink: bound' in log, log
        edit('def wrong() : u64 ensures result = 3 := 4\n', error=b'cannot prove postcondition')
        assert b'resident link: reuse' in edit(two + '-- unchanged object\n', b'Float.mod(2, 3) = 2\n')
        # Removing the host's printing imports must force a full SDK link.
        changed = edit('def main() : u64 := Float.mod(0, 3)\n', b'')
        assert b'fastlink: bound' not in changed and b'fastlink: linked' not in changed, changed
        runtime = fire.parent / 'runtime/float.c'
        runtime.write_bytes(runtime.read_bytes() + b'\n/* invalidate the plan */\n')
        assert b'resident link: full' in edit(one, b'Float.pow(2, 3) = 4607182418800017408\n')


def main():
    if sys.platform != 'darwin':
        print('SKIP runtime binding checks require macOS')
        return
    with tempfile.TemporaryDirectory(prefix='fire-bind-') as tmp, patch.dict(
            os.environ, FIRE_LIVE_BIND='1', FIRE_LIVE_FASTLINK='1', FIRE_LIVE_FASTLINK_STATS='1',
            FIRE_LIVE_LINK_STATS='1', FIRE_CACHE_VERIFY='1'):
        for i in range(2):
            check(driver(ROOT, Path(tmp) / str(i) / 'tree'), fault=bool(i))
    print('PASS strong local definitions, native link parity, SDK fallback and mutations')


if __name__ == '__main__':
    main()
