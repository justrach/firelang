#!/usr/bin/env python3
"""Compare queued proofs with independent checked builds, including worker faults."""
import os
from pathlib import Path
import re
import sys
import tempfile
from unittest.mock import patch

from build_edits import ROOT, driver
from check_function_cache import PROOFS
from check_live_batch import PREFIX, batches, program
from check_resident import counts, reused, session


QUEUE = re.compile(rb'^resident queue: issued=(\d+) queried=(\d+) matched=(\d+)\n', re.MULTILINE)
REAPED = re.compile(rb'^queue test reaped (\d+)\n', re.MULTILINE)
BAD = b'cannot prove postcondition'
COLD = program(3)
XOR = PREFIX + 'def main(x: u64) : u64 ensures Bit.xor(result, x) = 0 := x\n'


def exercise(fire, target):
    # The integer image has an uninterpreted xor. A single remote row
    # must satisfy both the integer miss and its bit-vector follow-up.
    with session(fire, 'build', 4, COLD, '--target', target, library=True) as edit:
        assert not QUEUE.search(edit(COLD))
        log = edit(XOR)
        issued, queried, matched = counts(QUEUE, log)
        hits, misses = counts(PROOFS, log)
        assert hits and issued > 0 and issued < matched == queried == misses, log
        edit(XOR.replace(':= x\n', ':= 0\n'), error=BAD)
        # A failed edit must leave the checked object and receipts intact.
        warm = edit(XOR)
        reused(warm)
        assert not QUEUE.search(warm), warm
        log = edit(program(140))
        issued, queried, matched = counts(QUEUE, log)
        assert issued > 1 and 1 < matched <= queried, log
        edit(program(285, broken=True), error=BAD)
        edit(program(285))
        reused(edit(program(285)))


def quick(fire):
    # Quick workers can request an ordinary retry. Keep those on the
    # original batch path even when queue dispatch is requested.
    with patch.dict(os.environ, FIRE_LIVE_QUICK='1'), session(fire, 'check', 4, COLD) as edit:
        edit(COLD)
        log = edit(program(140))
        assert not QUEUE.search(log), log
        batches(log)
        edit(program(285, broken=True), error=BAD)


def inject(fire):
    # Instrument one temporary host. Leave Fire, the checked parent
    # queries, the original solver and the reference compiler unchanged.
    header = fire.parent / 'bootstrap/live/queue.h'
    text = header.read_text()

    def replace(old, new):
        nonlocal text
        assert text.count(old) == 1, old
        text = text.replace(old, new)

    replace('#include <poll.h>', r'''#include <poll.h>
static int queue_fault(const char *name) {
    const char *selected = getenv("FIRE_TEST_QUEUE_FAULT");
    return selected && !strcmp(selected, name);
}
static int queue_poll(struct pollfd *p, int ms) {
    int rc = poll(p, 1, ms);
    if (!rc) fprintf(stderr, "queue test timeout\n");
    return rc;
}''')
    replace('poll(&p,1,(int)(until-now))', 'queue_poll(&p,(int)(until-now))')
    replace('pid_t pid=fork();', '''pid_t pid = ((i == 1 && queue_fault("partial")) ||
                     (i == 2 && queue_fault("reduced"))) ? -1 : fork();''')
    replace('if (id>=Q_SLOTS || r[160]', '''if (id >= (queue_fault("cap") ? 1u : Q_SLOTS) || r[160]''')
    replace('QItem q=qu.sh->row[id];', '''QItem q=qu.sh->row[id];
    if (queue_fault("missing")) _exit(0);
    if (queue_fault("timeout")) for (;;) pause();''')

    # Give the parent a success for a different prefix or a different
    # scope of exactly the same size. Mutate before release publication.
    publish = 'atomic_store_explicit(&qu.sh->issued,id+1,memory_order_release);'
    replace(publish, '''if (!id && q->prefix && queue_fault("prefix")) qu.sh->prefix[0] ^= 1;
    if (queue_fault("scope")) qu.sh->scopes[q->offset] ^= 1;
    ''' + publish + '''
    if (queue_fault("scope") || queue_fault("prefix")) {
        qsignal(qu.out,(id<<4)|2u);
        _exit(0);
    }''')
    # Also check the solver's copy independently of the parent's check.
    replace('if (q->mode!=mode', '''if (queue_fault("reply")) {
        ((unsigned char *)(uintptr_t)r[150])[r[160]] ^= 1;
        verdict = 1;
    }
    if (q->mode!=mode''')

    # A clean shutdown must already have waited for every child, even
    # after a partial fork, a timeout or an error exit from the compiler.
    replace('qu.count=0;', r'''for (unsigned j=0; j<qu.count; ++j) {
        if (waitpid(qu.children[j],NULL,WNOHANG) != -1 || errno != ECHILD) _exit(91);
    }
    fprintf(stderr, "queue test reaped %u\n", qu.count);
    qu.count=0;''')
    header.write_text(text)


def faults(fire):
    inject(fire)
    # Distinct obligations keep a previous session's disk hits from
    # masking an injected fault. session checks diagnostics and rollback.
    for i, fault in enumerate(('prefix', 'scope', 'reply', 'missing', 'timeout',
                               'partial', 'reduced', 'cap')):
        delta = 400 + 100 * i
        with patch.dict(os.environ, FIRE_TEST_QUEUE_FAULT=fault, FIRE_CACHE_VERIFY='0'), \
                session(fire, 'check', 4, COLD) as edit:
            edit(COLD)
            changed = program(delta)
            log = edit(changed)
            workers = {'partial': 1, 'reduced': 2}.get(fault, 4)
            assert REAPED.findall(log) == [str(workers).encode()], (fault, log)
            if fault == 'partial':
                assert not QUEUE.search(log) and counts(PROOFS, log)[1] > 0, log
            else:
                issued, queried, matched = counts(QUEUE, log)
                assert issued and queried > 1, (fault, log)
                if fault == 'cap':
                    assert issued == matched == 1, log
                elif fault == 'reduced':
                    assert matched > 1, log
                else:
                    assert matched == 0, (fault, log)
                if fault == 'timeout':
                    assert b'queue test timeout' in log, log

            # Make the very first new obligation false. A stale success
            # would now turn an invalid program into an accepted one.
            wrong = PREFIX + f'def main() : u64 ensures result = {delta} := {delta + 1}\n'
            failure = edit(wrong, error=BAD)
            assert REAPED.findall(failure) == [str(workers).encode()], (fault, failure)
            reused(edit(changed))


def main():
    if sys.platform not in ('darwin', 'linux'):
        print('SKIP resident proof workers require macOS or Linux')
        return
    with tempfile.TemporaryDirectory(prefix='fire-queue-') as tmp, patch.dict(
            os.environ, FIRE_LIVE_QUEUE='1', FIRE_LIVE_QUEUE_STATS='1',
            FIRE_LIVE_PROOFS='1', FIRE_LIVE_BATCH='1', FIRE_LIVE_BATCH_STATS='1',
            FIRE_LIVE_QUICK='0', FIRE_LIVE_SOLVER='1', FIRE_LIVE_SLICE='1',
            FIRE_LIVE_SHARE='1', FIRE_CACHE_VERIFY='1'):
        def fresh(name):
            return driver(ROOT, Path(tmp) / name / 'tree')

        for target in ('macos-arm64', 'linux-x64', 'windows-x64'):
            exercise(fresh(target), target)
        quick(fresh('quick'))
        faults(fresh('faults'))
    print('Resident proof queue, bit-vector fallback, mutation and cleanup checks passed.')


if __name__ == '__main__':
    main()
