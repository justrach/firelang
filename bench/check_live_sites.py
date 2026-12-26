#!/usr/bin/env python3
"""Exercise renamed proof sites against independent clean builds and adversarial queries."""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from unittest.mock import patch

from build_edits import ROOT, driver
from check_resident import counts, PROOFS, session

STATS = re.compile(rb'^resident sites: reused=(\d+)\n', re.MULTILINE)
STAT = '''def plain(x: u64) : u64
  requires x < 25
  ensures result = x + 1
:= let st := statNew(); x + 1
'''
CAT = '''def length() : u64
  ensures result = 4
:= let b := byteBufAppend(byteBuf(0), lit("test"));
   let n := byteBufLen(b);
   let d := byteBufDrop(b);
   n
'''
MAIN = 'def main() : u64 := plain(1) + length()\n'
INITIAL = STAT + CAT + MAIN
SHIFT = 'def padding() : u64 := 2\n'

PROBE = r'''
#define FIRE_LIVE 1
#define FIRE_LIVE_SITE_KEYS 1
#include "bootstrap/proofcache.c"
#include <assert.h>
static size_t live_hits(void) { return 0; }
static void live_record(const Digest key, unsigned char answer) { (void)key; (void)answer; }
static Digest identity;
static Answer saved;
static void *live_shared(size_t n) { return calloc(1, n); }
static Answer *slot(const Digest key) {
    return !memcmp(saved.key, key, sizeof saved.key) ? &saved : NULL;
}
#include "sites.h"
uint64_t fire_compile(uint64_t n, char **argv) { (void)n; (void)argv; return 0; }
static int ask(const char *s,uint64_t mode, Digest out) {
    Digest ordinary;
    assert(make_key(identity, mode, (const unsigned char*)s, strlen(s), ordinary));
    return site_key(out);
}
static void see(const char *s) { assert(commands((const unsigned char *)s,strlen(s))); }
#define U(n) "(stnew (_ bv" #n " 64))"
#define CAT(n) "(bbcat (_ bv" #n " 64) old v6 (_ bv0 64) (_ bv2 64) (_ bv2 64))"
#define TERM(a,b) "(assert (= " U(a) " " U(b) "))"
#define STAT "(declare-fun stnew ((_ BitVec 64)) Stat)"
#define BBUF "(declare-fun bbcat ((_ BitVec 64) ByteBuf Words (_ BitVec 64) (_ BitVec 64) (_ BitVec 64)) (_ BitVec 64))"
int main(void) {
    assert(!setenv("FIRE_LIVE_SITES","1",1));
    (void)compile_once;
    sites_init();
    assert(site_hits == 0);
    Digest a,b,c;
    assert(!ask(TERM(1234,1235),154,a));
    see(STAT BBUF);
    assert(ask(TERM(1234,1235),154,a));
    assert(ask(TERM(1235,1234),154,b));
    assert(!memcmp(a,b,sizeof a));
    assert(ask(TERM(1235,1235),154,c));
    if (!memcmp(a,c,sizeof a)) return 11;
    assert(ask(TERM(1234,1235),300000,c));
    assert(memcmp(a,c,sizeof a));
    assert(ask(TERM(1234,1235),20000,c));
    assert(memcmp(a,c,sizeof a));
    assert(!ask("(assert (= (stnew v1234) " U(1235) "))",154,c));
    assert(!ask("(assert (= (stnew (_ bv1234 8)) " U(1235) "))",154,c));
    assert(!ask("(assert (= (stnew (_ bv01234 64)) " U(1235) "))",154,c));
    assert(!ask("(assert (= (stnew (_ bv234234234 64)) " U(1235) "))",154,c));
    assert(!ask("(assert (= (bbcat v1234 old v6 (_ bv0 64) (_ bv2 64) (_ bv2 64)) " CAT(1235) "))",154,c));
    assert(ask("(assert (= (_ bv1234 64) " CAT(1234) "))",300000,a));
    assert(ask("(assert (= (_ bv1234 64) " CAT(1235) "))",300000,b));
    assert(!memcmp(a,b,sizeof a));
    assert(ask("(assert (= (_ bv1235 64) " CAT(1235) "))",300000,c));
    assert(memcmp(a,c,sizeof a));
    see("(define-fun f1 () Stat " U(1234) ")(define-fun f2 () Stat " U(5555) ")");
    assert(ask("(assert (= f1 " U(1234) "))",154,a));
    assert(ask("(assert (= f2 " U(5555) "))",154,b));
    assert(!memcmp(a,b,sizeof a));
    assert(ask("(assert (= f2 " U(1234) "))",154,c));
    assert(memcmp(a,c,sizeof a));
    saved.answer = GAVE_UP;
    assert(!site_lookup(saved.key, 0));
    sites_accept();
    assert(!site_lookup(saved.key, 1));
    saved.answer = PROVED;
    sites_accept();
    assert(site_lookup(saved.key, 1) == PROVED);
    saved.answer = GAVE_UP;
    assert(!site_lookup(saved.key, 1));
    see("(assert (= f1 f2))");
    assert(!ask(TERM(1234,1235),154,a));
    return 0;
}
'''

def probe(root):
    source = root / 'sites.c'
    source.write_text(PROBE)
    exe = root / 'test'
    header = (ROOT / 'bootstrap/live/sites.h').read_text()
    libs = ['-lsqlite3'] + ([] if sys.platform == 'darwin' else ['-lcrypto'])
    for broken in (False, True):
        # Dropping the equality test aliases two distinct sites with one.
        code = header.replace('seen[j] != id', 'seen[j] != id && !id', 1) if broken else header
        (root / 'sites.h').write_text(code)
        subprocess.run([os.environ.get('CC') or 'cc', '-std=c11', '-Wall', '-Wextra', '-Werror', '-O2',
                        '-I', ROOT, '-I', ROOT / 'bootstrap', source, *libs, '-o', exe], check=True)
        for keys in ('0', '1'):
            result = subprocess.run([exe], env={**os.environ, 'FIRE_LIVE_KEYS': keys}, timeout=10)
            assert result.returncode == (11 if broken else 0), result


def exercise(tmp, target):
    def trial(mode):
        fire = driver(ROOT, tmp / mode / "tree")
        with patch.dict(os.environ, FIRE_LIVE_SITES=mode), session(
                fire, 'build', 4, INITIAL, '--target', target, library=True) as edit:
            cold = edit(INITIAL)
            shifted = edit(SHIFT + INITIAL)
            hot = edit(SHIFT + INITIAL)
            assert STATS.findall(cold) == STATS.findall(hot) == [b'0']
            assert STATS.findall(shifted) == ([b'5'] if mode == '1' else [b'0']), shifted
            edit(SHIFT + INITIAL.replace('statNew(); x + 1', 'statNew(); x + 2'),
                 error=b'cannot prove postcondition')
            edit(SHIFT + INITIAL.replace('result = 4', 'result = 5'),
                 error=b'cannot prove postcondition')
            edit(SHIFT + INITIAL)
            return [counts(PROOFS, log) for log in (cold, shifted, hot)]
    assert trial('1') == trial('0')


def main():
    if sys.platform not in ('darwin', 'linux'):
        print('SKIP resident proof sites require a POSIX host')
        return
    with tempfile.TemporaryDirectory(prefix='fire-sites-probe-') as tmp:
        probe(Path(tmp))
    with patch.dict(os.environ, FIRE_LIVE_SITE_STATS='1', FIRE_LIVE_KEYS='1', FIRE_LIVE_SLICE='1',
                    FIRE_LIVE_PROOFS='1', FIRE_LIVE_BATCH='1', FIRE_CACHE_VERIFY='1'):
        for target in ('linux-x64', 'macos-arm64', 'windows-x64'):
            with tempfile.TemporaryDirectory(prefix='fire-sites-') as tmp:
                exercise(Path(tmp), target)
    print('Site renamings, pinned references, unknown verdicts, mutations and exact counters passed.')


if __name__ == '__main__':
    main()
