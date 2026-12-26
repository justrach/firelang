#!/usr/bin/env python3
"""Check optional witness probes against fresh compiler objects and diagnostics."""
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

from build_edits import ROOT, driver
from check_function_cache import PROOFS
from check_resident import counts, reused, session


def program(modulus=7, guard='x > 0'):
    # The guard keeps the % proof in its actual scope. An unconstrained
    # bare parameter has a separate shortcut that never asks the solver.
    return f'''def residue(x: u64) : u64
  requires {guard}
  ensures result < {modulus}
:= x % {modulus}
def main() : u64 := residue(3)
'''


# Instrument a disposable host only. Both solver calls run before their
# responses can be replaced. The ordinary compiler is always independent.
INJECT = r'''
static int witness_fault(const char *name) {
    const char *fault = getenv("FIRE_TEST_WITNESS");
    return fault && !strcmp(name, fault);
}
'''

REPLY = r'''
    if (reply && !strcmp(reply, sat)) fprintf(stderr, "probe: SAT\n");
    if (reply && !strcmp(reply, unsat)) fprintf(stderr, "probe: UNSAT\n");
    if (witness_fault("dirty")) reply = "sat\n(:assertion-stack-levels 1)\n";
    if (witness_fault("unknown")) reply = unknown;
    if (witness_fault("error")) reply = "(error \"bad input\")\nsat\n(:assertion-stack-levels 0)\n";
    if (witness_fault("null")) reply = NULL;
'''

TRY = r'''
        if (m != 20000 || !witness.flagged) _exit(78);
        fprintf(stderr, "probe: attempt\n");
        const char *sat;
        if (witness_fault("budget")) {
            // Keep the real script at 20k. Only the probe sees the wrong cap.
            char *copy = strdup(script);
            if (!copy) _exit(79);
            char *cap = strstr(copy, "(set-option :rlimit 20000)");
            if (!cap) _exit(80);
            cap[sizeof "(set-option :rlimit 2000" - 1] = '1';
            sat = try_witness(handle, copy, copy + (scope - script));
            free(copy);
        } else sat = try_witness(handle, script, scope);
'''


def instrument(fire):
    path = fire.parent / 'bootstrap/live/witness.h'
    text = path.read_text()
    edits = [
        ('    const char *sat = try_witness(handle, script, scope);', TRY),
        ('    int ok = reply &&', REPLY + '\n    int ok = reply &&'),
        ('    return sat;', '    fprintf(stderr, "probe: accepted\\n");\n    return sat;'),
        ('        if (!loaded ||', '        if (witness_fault("load")) loaded = NULL;\n'
         '        if (!loaded ||'),
        ('            return full;', '            fprintf(stderr, "probe: reset\\n");\n'
         '            return full;'),
    ]
    for marker, replacement in edits:
        assert text.count(marker) == 1, marker
        text = text.replace(marker, replacement)
    path.write_text(INJECT + text)


def exercise(fire, target):
    flags = ('--target', target)
    with session(fire, 'build', 1, program(), *flags, library=True) as edit:
        cold = edit(program())
        assert b'probe: SAT\n' in cold and b'probe: accepted\n' in cold, cold
        hot = edit(program())
        reused(hot)
        assert b'probe:' not in hot, hot

        # x < 12 excludes the proposed large word. This makes the restricted
        # check UNSAT even though x <= 7 is false for x = 8. Only the ordinary
        # check may decide that rewrite. The second bound x < 14 still holds.
        limited = program(guard='x < 12')
        info = edit(limited)
        assert b'probe: UNSAT\n' in info and b'probe: accepted\n' not in info, info
        edit(program().replace('result < 7', 'result = 0'), error=b'cannot prove postcondition')
        reused(edit(limited))

    # The same compiler with the option disabled must take its own cold path.
    with patch.dict(os.environ, FIRE_LIVE_WITNESS='0'), session(
            fire, 'build', 1, program(), *flags, library=True) as edit:
        off = edit(program())
        assert b'probe:' not in off, off
        assert counts(PROOFS, off) == counts(PROOFS, cold), (off, cold)


def faults(fire):
    # Give each fault a different divisor so disk hits cannot hide the probe.
    for i, fault in enumerate(('budget', 'dirty', 'unknown', 'error', 'null', 'load')):
        text = program(17 + i)
        with patch.dict(os.environ, FIRE_TEST_WITNESS=fault), session(
                fire, 'build', 1, text, '--target', 'linux-x64', library=True) as edit:
            info = edit(text)
            assert b'probe: attempt\n' in info and b'probe: accepted\n' not in info, (fault, info)
            if fault == 'budget':
                assert b'probe: SAT\n' not in info and b'probe: UNSAT\n' not in info, info
            else:
                assert b'probe: SAT\n' in info, (fault, info)
            if fault == 'load':
                assert b'probe: reset\n' in info, info
            reused(edit(text))


def main():
    if sys.platform not in ('darwin', 'linux'):
        print('SKIP resident witness checks require a POSIX host')
        return
    with patch.dict(os.environ, FIRE_LIVE_WITNESS='1', FIRE_TEST_WITNESS='',
                    FIRE_LIVE_QUICK='0', FIRE_LIVE_SOLVER='0', FIRE_LIVE_SLICE='1',
                    FIRE_LIVE_KEYS='1', FIRE_CACHE_VERIFY='1'):
        for target in ('linux-x64', 'macos-arm64', 'windows-x64'):
            with tempfile.TemporaryDirectory(prefix='fire-witness-') as tmp:
                fire = driver(ROOT, Path(tmp) / 'tree')
                instrument(fire)
                exercise(fire, target)
                if target == 'linux-x64':
                    faults(fire)
    print('Witness hits, failed assignments, dirty stacks, budgets and proof mutations passed.')


if __name__ == '__main__':
    main()
