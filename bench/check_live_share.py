#!/usr/bin/env python3
"""Check per-edit proof sharing, interrupted writers, collisions and mutations."""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from unittest.mock import patch

from build_edits import ROOT, driver
from check_live_parallel import FIRST, MAIN, PREFIX, faults
from check_resident import counts, session

STATS = re.compile(rb'^resident share: enabled=(\d+) worker_solves=(\d+) reused=(\d+) published=(\d+)\n',
                   re.MULTILINE)
# The optional remainder proof is also queried by workers walking a
# declaration owned by another process.
MORE = ''.join(f'def extra{i}(x: u64) : u64 requires x < {i+20} := x % {i+30}\n' for i in range(1, 141))
CHANGED = PREFIX + MORE + MAIN

# Compile a private driver of the compiler-internal header. Neither this
# probe nor the shared table is linked into any user program.
PROBE = r'''
#define _DEFAULT_SOURCE 1
#define _DARWIN_C_SOURCE 1
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/wait.h>
#include <unistd.h>
typedef unsigned char Digest[32];
enum { PROVED = 2, REFUTED = 3 };
static int enabled = 1, populated = 1;
static void *live_shared(size_t n) {
    void *p = mmap(NULL, n, PROT_READ | PROT_WRITE, MAP_SHARED | MAP_ANON, -1, 0);
    return p == MAP_FAILED ? NULL : p;
}
#include "share.h"
static void result(const Digest key, uint64_t mode, unsigned verdict) {
    memcpy(share.key, key, sizeof share.key);
    share.mode = 20000;
    share.pending = 1;
    fire_share_result(mode, verdict, 0);
}
int main(void) {
    share_begin();
    if (!share.enabled) return 1;
    share_report();
    Digest a = {0}, b = {0}, broken = {7};
    a[31] = 11;
    b[31] = 22;
    result(a, 154, 1);
    result(a, 20000, 0);
    if (share_lookup(a)) return 2;
    pid_t child = fork();
    if (child < 0) return 3;
    if (!child) {
        result(a, 20000, 1);
        ShareSlot *slot = share_slot(broken, 0);
        atomic_store(&slot->state, SHARE_WRITING);
        memcpy(slot->key, broken, 4);
        _exit(0);
    }
    int status;
    if (waitpid(child, &status, 0) != child || status || share_lookup(a) != PROVED) return 4;
    if (share_lookup(b)) return 5;
    result(b, 20000, 2);
    if (share_lookup(b) != REFUTED || share_lookup(a) != PROVED) return 6;
    if (share_lookup(broken)) return 7;
    result(a, 20000, 2);
    if (share_lookup(a) != PROVED) return 8;
    return 0;
}
'''


def table_checks(root):
    src = root / 'probe.c'
    src.write_text(PROBE)
    exe = root / 'probe'
    header = (ROOT / 'bootstrap/live/share.h').read_text()

    def probe(code):
        (root / 'share.h').write_text(code)
        subprocess.run([os.environ.get('CC') or 'cc', '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror',
                        src, '-o', exe], check=True)
        return subprocess.run([exe], timeout=10, env={**os.environ, 'FIRE_LIVE_SHARE': '1',
                                                    'FIRE_LIVE_SHARE_STATS': '0'}).returncode
    assert probe(header) == 0
    # Accepting only the bucket prefix must confuse the two colliding keys.
    assert probe(header.replace('!memcmp(key, slot->key, sizeof(Digest))',
                                '!memcmp(key, slot->key, 4)', 1)) == 5


def exercise(fire, target):
    with session(fire, 'build', 4, FIRST, '--target', target, library=True) as edit:
        assert counts(STATS, edit(FIRST))[0] == 0
        changed = edit(CHANGED)
        active, solved, reused, published = counts(STATS, changed)
        assert active and solved and reused and published, changed
        # Every key is already known in the inherited answer cache.
        assert counts(STATS, edit(CHANGED)) == (1, 0, 0, 0)
        edit(CHANGED.replace('x + 80;', 'x + 81;'), error=b'cannot prove postcondition')
        edit(CHANGED)
    with patch.dict(os.environ, FIRE_LIVE_SHARE='0'), session(fire, 'check', 4, FIRST) as edit:
        edit(FIRST)
        active, _, reused, published = counts(STATS, edit(CHANGED))
        assert not (active or reused or published)


def main():
    if sys.platform not in ('darwin', 'linux'):
        print('SKIP resident workers require a POSIX host')
        return
    with tempfile.TemporaryDirectory(prefix='fire-share-test-') as tmp:
        table_checks(Path(tmp))
    with patch.dict(os.environ, FIRE_LIVE_SHARE='1', FIRE_LIVE_SHARE_STATS='1',
                    FIRE_LIVE_PROOFS='1', FIRE_LIVE_PROOF_STATS='1', FIRE_CACHE_VERIFY='1'):
        for target in ('linux-x64', 'macos-arm64', 'windows-x64'):
            with tempfile.TemporaryDirectory(prefix='fire-share-') as tmp:
                exercise(driver(ROOT, Path(tmp) / 'tree'), target)
        with tempfile.TemporaryDirectory(prefix='fire-share-fault-') as tmp:
            faults(driver(ROOT, Path(tmp) / 'tree'))
    print('Worker proof sharing, interrupted publication, collisions and failed edits passed.')


if __name__ == '__main__':
    main()
