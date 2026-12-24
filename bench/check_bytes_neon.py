#!/usr/bin/env python3
"""Differential verifier for compiler-emitted checked Bytes NEON kernels:
verifies that bootstrap/neon_bytes.fire retains only the generic libc-equivalent
byte-slice vectorizers (byteFind, byteFind2, byteCopy, byteEqual), compiles the
exact same Z3-checked Fire code with --lib (NEON) and --lib-reference (scalar),
verifies identical results across edge cases and randomized fuzz inputs, and
inspects macOS/Linux ARM64 disassembly.
"""
from pathlib import Path
import platform
import re
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FIREC = ROOT / '.fire-build/firec'

REMOVED_EMITTERS = (
    'nbPlainEnd', 'nbEmitPlain', 'nbIsPlainTerm',
    'nbVerifyTile', 'nbEmitVerifyTileLoop', 'nbTileSetup', 'nbTilePatch',
    'nbTileKStep', 'nbInRange', 'nbVerifyTileArgs',
    'nbVerifyClassTile', 'nbEmitVerifyClassTile', 'nbEmitClsVec', 'nbEmitCls64',
    'nbEmitCls16', 'nbEmitClsLoop', 'nbClassBlank', 'nbBitTerm', 'nbVerifyClassArgs',
    'nbCountLines4', 'nbPack64', 'nbRefineExt', 'nbCountPopBatch', 'nbEmitCount64Body',
    'nbCountByteCond', 'nbCountStepArgs', 'nbCountOr', 'nbCountCondOk',
    'nbCountGuardOk', 'nbCountPatGuard', 'nbCountVecSetup', 'nbCountDispatch',
    'nbCopyPlainQuote', 'nbEmitCopyPlainQuote', 'nbPlainOutGuard',
    'nbCopyFixedRows', 'nbEmitCopyFixedRows', 'nbEmitCopyFixedLoops',
    'nbCopyFixedGuardOk', 'nbCopyFixedBodyOk', 'nbCopyFixedArgs',
    'nbSumFixedField', 'nbEmitSumFixedField', 'nbEmitSumW1', 'nbEmitSumW2Pair',
    'nbEmitSumW2', 'nbEmitSumW3', 'nbEmitSumW4', 'nbParseFixedDecOk',
    'nbSumBaseOk', 'nbSumDispatch',
    'nbJqPlainRun', 'nbEmitJqPlainRun', 'nbJqRec', 'nbJqPatchOne', 'nbJqPatchAll',
    'nbJqSetup', 'nbJqLoopHead', 'nbJqSuffix', 'nbJqCommitAndPatch', 'nbJqTypesOk',
    'nbNthParam', 'nbIsParamNth', 'nbMatchGetNth', 'nbIsByteEqualOk',
    'nbIsFinishQuoteOk', 'nbIsPlainIntOk', 'nbIsPlainSkipOk', 'nbIsCloseLevelsOk',
    'nbJqBranchTailOk', 'nbJqRunHeadOk', 'nbJqRunTailCheck',
    'nbCgTry', 'nbMovi', 'nbMatchGetOffK',
)

ALLOWED_NEON_BYTES_DEFS = {
    'nbCb', 'nbCmpLt', 'nbCmpLen', 'nbGuardStop', 'nbFt',
    'nbFs', 'nbMg', 'nbShrnFound', 'nbEmitHit64',
    'nbFindLoop64', 'nbFindLoop16', 'nbEmitByteFind', 'nbByteFind',
    'nbFind2Loop', 'nbEmitByteFind2', 'nbCmpRemDelta', 'nbFS',
    'nbHD', 'nbGO', 'nbFind2', 'xbOk', 'nbR',
    'nbFindStopOther', 'nbFindEitherLoop64', 'nbFindEitherLoop16',
    'nbEmitByteFindEither', 'nbByteFindEither',
    'nbCopyLoops', 'nbEmitByteCopy', 'nbCA', 'nbLG', 'nbCopyG', 'nbByteCopy',
    'nbCondBr', 'nbCmpLt', 'nbCmpLen', 'nbFindParamByTy',
    'nbFindStepReg', 'nbMatchGet', 'nbShrnFound', 'nbEmitHit64',
    # byteFind, byteFindEither and byteFind2 (also after a Bit.or) share the
    # matchers xbFd and xbF3 in xbytes.fire, for both CPUs, and this one emitter.
    'nbFindCmp', 'nbFindAdv', 'nbTo', 'nbFindCore', 'nbEmitFind',
    # byteEqMask and byteLtMask for any slice, index and byte (ops 154 and 155).
    'nbMask',
    # byteCount for any slice, range and byte (op 156).
    'nbCount',
    'nbCmpRemDelta', 'nbFind2HasDelta', 'nbFind2GuardOk',
    'nbCopyLoops', 'nbEmitByteCopy', 'nbCopyArgsOk', 'nbLenGuard', 'nbCopyG', 'nbByteCopy',
    'nbEqualLoop', 'nbEmitByteEqual', 'nbByteEqual',
    'neonBytesTry',
}

KERNELS_FIRE = {
    'find': '''
partial def byteFind(buf: Bytes, i: u64, stop: u64, target: u64) : u64 :=
  if i >= stop || i >= byteLen(buf) then stop else
  if byteGet(buf, i) = target then i else
  byteFind(buf, i + 1, stop, target)

partial def main(buf: Bytes, i: u64, stop: u64, target: u64) : u64 :=
  byteFind(buf, i, stop, target)
''',
    'find3': '''
partial def byteFind3(buf: Bytes, i: u64, target: u64) : u64 :=
  if i >= byteLen(buf) then byteLen(buf) else
  if byteGet(buf, i) = target then i else
  byteFind3(buf, i + 1, target)

partial def main(buf: Bytes, i: u64, target: u64) : u64 :=
  byteFind3(buf, i, target)
''',
    'find2': '''
partial def byteFind2(buf: Bytes, i: u64, stop: u64, delta: u64, b0: u64, b1: u64) : u64 :=
  if i >= stop || i >= byteLen(buf) || delta >= byteLen(buf) - i then stop else
  if byteGet(buf, i) = b0 && byteGet(buf, i + delta) = b1 then i else
  byteFind2(buf, i + 1, stop, delta, b0, b1)

partial def main(buf: Bytes, i: u64, stop: u64, d: u64, b0: u64, b1: u64) : u64 :=
  byteFind2(buf, i, stop, d, b0, b1)
''',
    'find2_or': '''
partial def byteFindFold(buf: Bytes, i: u64, stop: u64, delta: u64, b0: u64, b1: u64) : u64 :=
  if i >= stop || i >= byteLen(buf) || delta >= byteLen(buf) - i then stop else
  if Bit.or(byteGet(buf, i), 32) = b0 && Bit.or(byteGet(buf, i + delta), 32) = b1 then i else
  byteFindFold(buf, i + 1, stop, delta, b0, b1)

partial def main(buf: Bytes, i: u64, stop: u64, d: u64, b0: u64, b1: u64) : u64 :=
  byteFindFold(buf, i, stop, d, b0, b1)
''',
    'find_either': '''
partial def byteFindEither(buf: Bytes, i: u64, stop: u64, b0: u64, b1: u64) : u64 :=
  if i >= stop || i >= byteLen(buf) then stop else
  if byteGet(buf, i) = b0 || byteGet(buf, i) = b1 then i else
  byteFindEither(buf, i + 1, stop, b0, b1)

partial def main(buf: Bytes, i: u64, stop: u64, b0: u64, b1: u64) : u64 :=
  byteFindEither(buf, i, stop, b0, b1)
''',
    'find_either4': '''
partial def byteFindEither4(buf: Bytes, i: u64, b0: u64, b1: u64) : u64 :=
  if i >= byteLen(buf) then byteLen(buf) else
  let c := byteGet(buf, i);
  if c = b0 || c = b1 then i else
  byteFindEither4(buf, i + 1, b0, b1)

partial def main(buf: Bytes, i: u64, b0: u64, b1: u64) : u64 :=
  byteFindEither4(buf, i, b0, b1)
''',
    'copy': '''
partial def byteCopy(src: Bytes, sOff: u64, dst: MutBytes, dOff: u64, n: u64) : u64 :=
  if n = 0 || sOff >= byteLen(src) || dOff >= byteLen(dst) then n else
  let w := byteSet(dst, dOff, byteGet(src, sOff));
  byteCopy(src, sOff + 1, dst, dOff + 1, n - 1)

partial def main(src: Bytes, sOff: u64, dst: MutBytes, dOff: u64, n: u64) : u64 :=
  byteCopy(src, sOff, dst, dOff, n)
''',
    'equal': '''
partial def byteEqual(a: Bytes, aOff: u64, b: Bytes, bOff: u64, n: u64) : bool :=
  if n = 0 then true else
  if aOff >= byteLen(a) || bOff >= byteLen(b) then false else
  if byteGet(a, aOff) != byteGet(b, bOff) then false else
  byteEqual(a, aOff + 1, b, bOff + 1, n - 1)

partial def main(a: Bytes, aOff: u64, b: Bytes, bOff: u64, n: u64) : bool :=
  byteEqual(a, aOff, b, bOff, n)
''',
}

DIFF_C = r'''
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct { uint64_t value; uint64_t ok; } FireResult;
typedef struct { const uint8_t *ptr; uint64_t len; } Bytes;
typedef struct { uint8_t *ptr; uint64_t len; } MutBytes;

extern FireResult neon_find(const Bytes *buf, uint64_t i, uint64_t stop, uint64_t target);
extern FireResult ref_find(const Bytes *buf, uint64_t i, uint64_t stop, uint64_t target);
extern FireResult neon_find3(const Bytes *buf, uint64_t i, uint64_t target);
extern FireResult ref_find3(const Bytes *buf, uint64_t i, uint64_t target);
extern FireResult neon_find2(const Bytes *buf, uint64_t i, uint64_t stop, uint64_t d, uint64_t b0, uint64_t b1);
extern FireResult ref_find2(const Bytes *buf, uint64_t i, uint64_t stop, uint64_t d, uint64_t b0, uint64_t b1);
extern FireResult neon_find2_or(const Bytes *buf, uint64_t i, uint64_t stop, uint64_t d, uint64_t b0, uint64_t b1);
extern FireResult ref_find2_or(const Bytes *buf, uint64_t i, uint64_t stop, uint64_t d, uint64_t b0, uint64_t b1);
extern FireResult neon_find_either(const Bytes *buf, uint64_t i, uint64_t stop, uint64_t b0, uint64_t b1);
extern FireResult ref_find_either(const Bytes *buf, uint64_t i, uint64_t stop, uint64_t b0, uint64_t b1);
extern FireResult neon_find_either4(const Bytes *buf, uint64_t i, uint64_t b0, uint64_t b1);
extern FireResult ref_find_either4(const Bytes *buf, uint64_t i, uint64_t b0, uint64_t b1);
extern FireResult neon_copy(const Bytes *src, uint64_t sOff, MutBytes *dst, uint64_t dOff, uint64_t n);
extern FireResult ref_copy(const Bytes *src, uint64_t sOff, MutBytes *dst, uint64_t dOff, uint64_t n);
extern FireResult neon_equal(const Bytes *a, uint64_t aOff, const Bytes *b, uint64_t bOff, uint64_t n);
extern FireResult ref_equal(const Bytes *a, uint64_t aOff, const Bytes *b, uint64_t bOff, uint64_t n);

static uint64_t rng = 0x9e3779b97f4a7c15ULL;
static uint64_t next64(void) {
    rng ^= rng >> 12;
    rng ^= rng << 25;
    rng ^= rng >> 27;
    return rng * 0x2545F4914F6CDD1DULL;
}

static void check_find(void) {
    uint8_t buf[700];
    Bytes empty_null = { NULL, 0 };
    for (int t = 0; t < 3; t++) {
        uint64_t tgt = t == 0 ? 0 : t == 1 ? '\n' : 256;
        FireResult a = neon_find(&empty_null, 0, 10, tgt);
        FireResult c = ref_find(&empty_null, 0, 10, tgt);
        assert(a.ok == 1 && c.ok == 1 && a.value == c.value);
        FireResult a3 = neon_find3(&empty_null, 0, tgt);
        FireResult c3 = ref_find3(&empty_null, 0, tgt);
        assert(a3.ok == 1 && c3.ok == 1 && a3.value == c3.value);
    }

    size_t lens[] = {0, 1, 2, 7, 8, 15, 16, 17, 31, 32, 33, 63, 64, 65, 127, 128, 191, 255, 256, 513};
    for (size_t li = 0; li < sizeof(lens)/sizeof(lens[0]); li++) {
        size_t len = lens[li];
        for (size_t align = 0; align < 16 && align < sizeof(buf) - len; align++) {
            uint8_t *p = buf + align;
            Bytes b = { p, len };
            size_t hits[] = {0, 1, 7, 15, 16, 31, 32, 63, 64, len ? len - 1 : 0};
            for (size_t hi = 0; hi < sizeof(hits)/sizeof(hits[0]); hi++) {
                memset(p, 'a', len);
                if (len > 0 && hits[hi] < len) {
                    p[hits[hi]] = '\n';
                    if (hits[hi] + 3 < len) p[hits[hi] + 3] = '\n';
                }
                for (size_t i = 0; i <= 17 && i <= len + 2; i += 7) {
                    uint64_t stops[] = {0, len, len > 2 ? len - 2 : 0, len + 10, UINT64_MAX};
                    for (int si = 0; si < 5; si++) {
                        uint64_t tgts[] = {'\n', 'z', 255, 256, 256 + '\n', UINT64_MAX};
                        for (int ti = 0; ti < 6; ti++) {
                            FireResult a = neon_find(&b, i, stops[si], tgts[ti]);
                            FireResult c = ref_find(&b, i, stops[si], tgts[ti]);
                            assert(a.ok == 1 && c.ok == 1 && a.value == c.value);
                        }
                    }
                    FireResult a3 = neon_find3(&b, i, '\n');
                    FireResult c3 = ref_find3(&b, i, '\n');
                    assert(a3.ok == 1 && c3.ok == 1 && a3.value == c3.value);
                }
            }
        }
    }

    for (int trial = 0; trial < 2000; trial++) {
        size_t len = (size_t)(next64() % 640);
        size_t align = (size_t)(next64() % 16);
        uint8_t *p = buf + align;
        for (size_t k = 0; k < len; k++) {
            uint64_t r = next64();
            p[k] = (r & 7) == 0 ? 0 : (uint8_t)(r & 0xff);
        }
        Bytes b = { p, len };
        uint64_t i = len ? (next64() % (len + 8)) : (next64() % 4);
        uint64_t stop = (trial % 7 == 0) ? UINT64_MAX : (next64() % (len + 16));
        uint64_t tgt = (trial % 9 == 0) ? (256 + (next64() & 0xff)) :
                       (trial % 3 == 0 && len > 0) ? p[next64() % len] : (next64() & 0xff);
        FireResult a = neon_find(&b, i, stop, tgt);
        FireResult c = ref_find(&b, i, stop, tgt);
        assert(a.ok == 1 && c.ok == 1 && a.value == c.value);
        FireResult a3 = neon_find3(&b, i, tgt);
        FireResult c3 = ref_find3(&b, i, tgt);
        assert(a3.ok == 1 && c3.ok == 1 && a3.value == c3.value);
    }
}

static void check_find2(void) {
    uint8_t buf[700];
    Bytes empty_null = { NULL, 0 };
    assert(neon_find2(&empty_null, 0, 10, 1, 'h', 'o').value == ref_find2(&empty_null, 0, 10, 1, 'h', 'o').value);
    assert(neon_find2(&empty_null, 0, 10, 0, 'h', 'h').value == ref_find2(&empty_null, 0, 10, 0, 'h', 'h').value);

    size_t lens[] = {0, 1, 2, 15, 16, 17, 31, 32, 33, 63, 64, 65, 128, 257, 513};
    size_t deltas[] = {0, 1, 2, 7, 15, 16, 31, 63, 64, 100};
    for (size_t li = 0; li < sizeof(lens)/sizeof(lens[0]); li++) {
        size_t len = lens[li];
        for (size_t align = 0; align < 16; align += 5) {
            uint8_t *p = buf + align;
            for (size_t di = 0; di < sizeof(deltas)/sizeof(deltas[0]); di++) {
                size_t d = deltas[di];
                for (int mode = 0; mode < 5; mode++) {
                    memset(p, 'x', len);
                    if (len > d + 2 && mode == 1) { p[0] = 'h'; p[d] = 'o'; }
                    if (len > d + 66 && mode == 2) { p[63] = 'h'; p[64] = 'h'; p[64 + d] = 'o'; }
                    if (len > d + 1 && mode == 3) { size_t pos = len - d - 1; p[pos] = 'h'; p[pos + d] = 'o'; }
                    if (len > d + 2 && mode == 4) {
                        /* Multiple b0 anchors in one chunk, only the later has matching b1 */
                        p[1] = 'h'; p[1 + d] = 'z';
                        if (len > d + 19) { p[17] = 'h'; p[17 + d] = 'o'; }
                    }
                    Bytes b = { p, len };
                    uint64_t b0s[] = {'h', 256 + 'h'};
                    uint64_t b1s[] = {'o', 256 + 'o', 'h'};
                    for (int k = 0; k < 2; k++) {
                        FireResult a = neon_find2(&b, 0, len, d, b0s[k], b1s[k]);
                        FireResult c = ref_find2(&b, 0, len, d, b0s[k], b1s[k]);
                        assert(a.ok == 1 && c.ok == 1 && a.value == c.value);
                        FireResult a2 = neon_find2(&b, 3, len > 5 ? len - 5 : len, d, 'h', b1s[2]);
                        FireResult c2 = ref_find2(&b, 3, len > 5 ? len - 5 : len, d, 'h', b1s[2]);
                        assert(a2.ok == 1 && c2.ok == 1 && a2.value == c2.value);
                    }
                }
            }
            /* Edge case: delta >= len and UINT64_MAX */
            Bytes b = { p, len };
            uint64_t edge_ds[] = {len ? len - 1 : 0, len, len + 1, UINT64_MAX};
            for (int ei = 0; ei < 4; ei++) {
                FireResult a = neon_find2(&b, 0, len + 4, edge_ds[ei], 'h', 'o');
                FireResult c = ref_find2(&b, 0, len + 4, edge_ds[ei], 'h', 'o');
                assert(a.ok == 1 && c.ok == 1 && a.value == c.value);
            }
        }
    }

    for (int trial = 0; trial < 2000; trial++) {
        size_t len = (size_t)(next64() % 640);
        size_t align = (size_t)(next64() % 16);
        uint8_t *p = buf + align;
        uint8_t b0 = (uint8_t)(next64() & 0xff);
        uint8_t b1 = (uint8_t)(next64() & 0xff);
        for (size_t k = 0; k < len; k++) {
            uint64_t r = next64() % 16;
            p[k] = r == 0 ? b0 : r == 1 ? b1 : (uint8_t)(next64() & 0xff);
        }
        Bytes b = { p, len };
        uint64_t i = next64() % (len + 8);
        uint64_t stop = (trial % 7 == 0) ? UINT64_MAX : (next64() % (len + 12));
        uint64_t d = (trial % 11 == 0) ? (len + (next64() % 10)) :
                     (trial % 13 == 0) ? UINT64_MAX : (next64() % 80);
        uint64_t qb0 = (trial % 10 == 0) ? (256 + b0) : b0;
        uint64_t qb1 = (trial % 12 == 0) ? (256 + b1) : b1;
        FireResult a = neon_find2(&b, i, stop, d, qb0, qb1);
        FireResult c = ref_find2(&b, i, stop, d, qb0, qb1);
        assert(a.ok == 1 && c.ok == 1 && a.value == c.value);
        /* The same with the bit 32 set in both bytes, for wanted bytes with and without it */
        for (uint64_t bit = 0; bit <= 32; bit += 32) {
            FireResult af = neon_find2_or(&b, i, stop, d, qb0 | bit, qb1 | 32);
            FireResult cf = ref_find2_or(&b, i, stop, d, qb0 | bit, qb1 | 32);
            assert(af.ok == 1 && cf.ok == 1 && af.value == cf.value);
        }
    }
}

static void check_copy_equal(void) {
    uint8_t sbuf[720], dbuf1[720], dbuf2[720];
    for (size_t i = 0; i < sizeof(sbuf); i++) sbuf[i] = (uint8_t)(next64() & 0xff);

    /* NULL / empty / overlap / adjacent checks */
    Bytes s_empty = { NULL, 0 };
    MutBytes d_empty = { NULL, 0 };
    assert(neon_copy(&s_empty, 0, &d_empty, 0, 5).value == ref_copy(&s_empty, 0, &d_empty, 0, 5).value);
    assert(neon_equal(&s_empty, 0, &s_empty, 0, 0).value == 1);
    assert(neon_equal(&s_empty, 3, &s_empty, 7, 0).value == 1);
    assert(neon_equal(&s_empty, 0, &s_empty, 0, 1).value == 0);

    Bytes s_over = { dbuf1, 32 };
    MutBytes d_over = { dbuf1 + 4, 32 };
    assert(neon_copy(&s_over, 0, &d_over, 0, 16).ok == 0);
    assert(ref_copy(&s_over, 0, &d_over, 0, 16).ok == 0);

    memcpy(dbuf1, sbuf, 128);
    memcpy(dbuf2, sbuf, 128);
    Bytes s_adj1 = { dbuf1, 64 }, s_adj2 = { dbuf2, 64 };
    MutBytes d_adj1 = { dbuf1 + 64, 64 }, d_adj2 = { dbuf2 + 64, 64 };
    FireResult adj_a = neon_copy(&s_adj1, 0, &d_adj1, 0, 64);
    FireResult adj_c = ref_copy(&s_adj2, 0, &d_adj2, 0, 64);
    assert(adj_a.ok == 1 && adj_c.ok == 1 && adj_a.value == adj_c.value);
    assert(memcmp(dbuf1, dbuf2, 128) == 0);

    size_t ns[] = {0, 1, 7, 8, 9, 15, 16, 17, 31, 32, 33, 63, 64, 65, 128, 255, 513};
    for (size_t ni = 0; ni < sizeof(ns)/sizeof(ns[0]); ni++) {
        size_t n = ns[ni];
        for (size_t so = 0; so <= 15; so += 5) {
            for (size_t doff = 0; doff <= 15; doff += 5) {
                memset(dbuf1, 0xAA, sizeof(dbuf1));
                memset(dbuf2, 0xAA, sizeof(dbuf2));
                Bytes s = { sbuf, 600 };
                MutBytes d1 = { dbuf1, 600 }, d2 = { dbuf2, 600 };
                FireResult a = neon_copy(&s, so, &d1, doff, n);
                FireResult c = ref_copy(&s, so, &d2, doff, n);
                assert(a.ok == 1 && c.ok == 1 && a.value == c.value);
                assert(memcmp(dbuf1, dbuf2, sizeof(dbuf1)) == 0);

                Bytes c1 = { dbuf1, 600 }, c2 = { dbuf2, 600 };
                assert(neon_equal(&c1, doff, &c2, doff, n).value == 1);
                /* Aliasing Bytes + Bytes must succeed identically */
                assert(neon_equal(&c1, doff, &c1, doff, n).value == 1);
                if (n > 0) {
                    size_t flip[] = {0, 1, n / 2, n - 1};
                    for (int fi = 0; fi < 4; fi++) {
                        dbuf1[doff + flip[fi]] ^= 1;
                        FireResult ea = neon_equal(&c1, doff, &c2, doff, n);
                        FireResult ec = ref_equal(&c1, doff, &c2, doff, n);
                        assert(ea.ok == 1 && ec.ok == 1 && ea.value == ec.value);
                        dbuf1[doff + flip[fi]] ^= 1;
                    }
                    /* Mutation right after n must not break equality */
                    if (doff + n < 600) {
                        dbuf1[doff + n] ^= 0x55;
                        assert(neon_equal(&c1, doff, &c2, doff, n).value == 1);
                        dbuf1[doff + n] ^= 0x55;
                    }
                }
            }
        }
    }

    /* Out-of-bounds equal check */
    Bytes sa = { sbuf, 10 }, sb = { sbuf, 10 }, sc = { sbuf, 20 };
    assert(neon_equal(&sa, 0, &sb, 0, 11).value == ref_equal(&sa, 0, &sb, 0, 11).value);
    assert(neon_equal(&sa, 0, &sc, 0, 11).value == ref_equal(&sa, 0, &sc, 0, 11).value);
    assert(neon_equal(&sa, 10, &sb, 10, 0).value == 1);

    /* Fuzz copy & equal across random lengths, alignments, offsets, and clamping */
    for (int trial = 0; trial < 2000; trial++) {
        size_t slen = (size_t)(next64() % 640);
        size_t dlen = (size_t)(next64() % 640);
        size_t salign = (size_t)(next64() % 16);
        size_t dalign = (size_t)(next64() % 16);
        uint8_t *sp_buf = sbuf + salign;
        for (size_t k = 0; k < slen; k++) sp_buf[k] = (uint8_t)(next64() & 0xff);
        memset(dbuf1, 0x5A, sizeof(dbuf1));
        memset(dbuf2, 0x5A, sizeof(dbuf2));
        uint64_t soff = next64() % (slen + 16);
        uint64_t doff = next64() % (dlen + 16);
        uint64_t n = (trial % 15 == 0) ? UINT64_MAX : (next64() % 680);
        Bytes s = { sp_buf, slen };
        MutBytes d1 = { dbuf1 + dalign, dlen };
        MutBytes d2 = { dbuf2 + dalign, dlen };
        FireResult ac = neon_copy(&s, soff, &d1, doff, n);
        FireResult rc = ref_copy(&s, soff, &d2, doff, n);
        assert(ac.ok == 1 && rc.ok == 1 && ac.value == rc.value);
        assert(memcmp(dbuf1, dbuf2, sizeof(dbuf1)) == 0);

        Bytes e1 = { dbuf1 + dalign, dlen };
        Bytes e2 = { dbuf2 + dalign, dlen };
        uint64_t en = (trial % 13 == 0) ? UINT64_MAX : (next64() % (dlen + 16));
        if ((trial & 1) && dlen > 0) {
            size_t mut = (size_t)(next64() % dlen);
            (dbuf1 + dalign)[mut] ^= (uint8_t)(1 + (next64() % 255));
        }
        FireResult ae = neon_equal(&e1, doff, &e2, doff, en);
        FireResult re = ref_equal(&e1, doff, &e2, doff, en);
        assert(ae.ok == 1 && re.ok == 1 && ae.value == re.value);
    }
}

static void check_find_either(void) {
    uint8_t buf[700];
    Bytes empty_null = { NULL, 0 };
    uint64_t e_pairs[][2] = {{0, 1}, {'\n', ','}, {256, ','}, {',', 256}, {256, 257}};
    for (size_t pi = 0; pi < sizeof(e_pairs)/sizeof(e_pairs[0]); pi++) {
        FireResult a = neon_find_either(&empty_null, 0, 10, e_pairs[pi][0], e_pairs[pi][1]);
        FireResult c = ref_find_either(&empty_null, 0, 10, e_pairs[pi][0], e_pairs[pi][1]);
        assert(a.ok == 1 && c.ok == 1 && a.value == c.value);
        FireResult a4 = neon_find_either4(&empty_null, 0, e_pairs[pi][0], e_pairs[pi][1]);
        FireResult c4 = ref_find_either4(&empty_null, 0, e_pairs[pi][0], e_pairs[pi][1]);
        assert(a4.ok == 1 && c4.ok == 1 && a4.value == c4.value);
    }

    size_t hits[] = {0, 1, 15, 16, 31, 32, 63, 64, 127};
    for (size_t len = 1; len <= 128; len++) {
        uint8_t *p = buf + (len & 15);
        Bytes b = { p, len };
        memset(p, 'a', len);
        /* No match */
        assert(neon_find_either(&b, 0, len, ',', ';').value == len);
        assert(neon_find_either4(&b, 0, ',', ';').value == len);
        for (size_t hi = 0; hi < sizeof(hits)/sizeof(hits[0]); hi++) {
            size_t h = hits[hi];
            if (h >= len) continue;
            for (int which = 0; which < 3; which++) {
                memset(p, 'a', len);
                if (which == 0) p[h] = ',';
                else if (which == 1) p[h] = ';';
                else { p[h] = ','; if (h + 1 < len) p[h + 1] = ';'; }
                uint64_t stops[] = {len, h, h > 0 ? h - 1 : 0, len + 5, UINT64_MAX};
                uint64_t pairs[][2] = {{',', ';'}, {256, ';'}, {',', 256}, {',', ','}, {';', ';'}};
                for (int si = 0; si < 5; si++) {
                    for (int pi = 0; pi < 5; pi++) {
                        FireResult a = neon_find_either(&b, 0, stops[si], pairs[pi][0], pairs[pi][1]);
                        FireResult c = ref_find_either(&b, 0, stops[si], pairs[pi][0], pairs[pi][1]);
                        assert(a.ok == 1 && c.ok == 1 && a.value == c.value);
                    }
                }
                for (int pi = 0; pi < 5; pi++) {
                    FireResult a4 = neon_find_either4(&b, 0, pairs[pi][0], pairs[pi][1]);
                    FireResult c4 = ref_find_either4(&b, 0, pairs[pi][0], pairs[pi][1]);
                    assert(a4.ok == 1 && c4.ok == 1 && a4.value == c4.value);
                }
            }
        }
    }

    for (int trial = 0; trial < 2000; trial++) {
        size_t len = (size_t)(next64() % 640);
        size_t align = (size_t)(next64() % 16);
        uint8_t *p = buf + align;
        for (size_t k = 0; k < len; k++) {
            uint64_t r = next64();
            p[k] = (r & 7) == 0 ? 0 : (uint8_t)(r & 0xff);
        }
        Bytes b = { p, len };
        uint64_t i = len ? (next64() % (len + 8)) : (next64() % 4);
        uint64_t stop = (trial % 7 == 0) ? UINT64_MAX : (next64() % (len + 16));
        uint64_t b0 = (trial % 9 == 0) ? (256 + (next64() & 0xff)) : (next64() & 0xff);
        uint64_t b1 = (trial % 11 == 0) ? (256 + (next64() & 0xff)) : (trial % 5 == 0) ? b0 : (next64() & 0xff);
        FireResult a = neon_find_either(&b, i, stop, b0, b1);
        FireResult c = ref_find_either(&b, i, stop, b0, b1);
        assert(a.ok == 1 && c.ok == 1 && a.value == c.value);
        FireResult a4 = neon_find_either4(&b, i, b0, b1);
        FireResult c4 = ref_find_either4(&b, i, b0, b1);
        assert(a4.ok == 1 && c4.ok == 1 && a4.value == c4.value);
    }
}

int main(void) {
    check_find();
    check_find2();
    check_find_either();
    check_copy_equal();
    puts("OK");
    return 0;
}
'''


def verify_compiler_clean():
    nb_path = ROOT / 'bootstrap/neon_bytes.fire'
    nb_text = nb_path.read_text()
    for sym in REMOVED_EMITTERS:
        assert not re.search(rf'\b{re.escape(sym)}\b', nb_text), (
            f'removed tool-specific emitter/helper {sym!r} still exists in {nb_path}'
        )
    defs = set(re.findall(r'^(?:partial\s+)?def\s+([A-Za-z0-9_]+)\b', nb_text, re.M))
    extra = sorted(defs - ALLOWED_NEON_BYTES_DEFS)
    missing = sorted(ALLOWED_NEON_BYTES_DEFS - defs)
    assert not extra, f'unexpected definitions in {nb_path}: {extra}'
    assert not missing, f'missing generic kernel definitions in {nb_path}: {missing}'

    for fire_file in sorted((ROOT / 'bootstrap').glob('*.fire')):
        txt = fire_file.read_text()
        assert not re.search(r'\bnbCgTry\b', txt), f'nbCgTry still referenced in {fire_file}'


def compile_obj(work, name, src, sym, target=None, ref=False, firec=FIREC):
    cmd = [str(firec)]
    if target:
        cmd.append(f'--{target}')
    cmd += ['--lib-reference' if ref else '--lib', sym]
    res = subprocess.run(cmd, input=src.encode(), capture_output=True)
    if res.returncode != 0:
        raise AssertionError(f'{name} failed: {res.stderr.decode().strip()}')
    obj = work / f'{name}.o'
    obj.write_bytes(res.stdout)
    return obj


def main():
    assert platform.machine() == 'arm64', 'Checked Bytes NEON tests run on ARM64'
    verify_compiler_clean()
    (ROOT / '.fire-build').mkdir(exist_ok=True)
    wrappers = {
        'find': 'find',
        'find3': 'find3',
        'find2': 'find2',
        'find2_or': 'find2_or',
        'find_either': 'find_either',
        'find_either4': 'find_either4',
        'copy': 'copy',
        'equal': 'equal',
    }
    expected_ins = {
        'find': ('cmeq', 'umaxv', 'shrn'),
        'find3': ('cmeq', 'umaxv', 'shrn'),
        'find2': ('cmeq', 'umaxv', 'shrn'),
        'find2_or': ('movi', 'orr', 'cmeq', 'umaxv', 'shrn'),
        'find_either': ('cmeq', 'orr', 'umaxv', 'shrn'),
        'find_either4': ('cmeq', 'orr', 'umaxv', 'shrn'),
        'copy': ('ldp\tq', 'stp\tq'),
        'equal': ('cmeq', 'uminv'),
    }
    with tempfile.TemporaryDirectory(dir=ROOT / '.fire-build', prefix='fire-bytes-neon-') as td:
        work = Path(td)
        host_objs = []
        linux_objs = []
        for key, sym in wrappers.items():
            src = KERNELS_FIRE[key]
            n_obj = compile_obj(work, f'neon-{key}', src, f'neon_{sym}', ref=False)
            r_obj = compile_obj(work, f'ref-{key}', src, f'ref_{sym}', ref=True)
            host_objs.extend([n_obj, r_obj])
            lin_obj = compile_obj(work, f'linux-{key}', src, f'neon_{sym}', target='linux-arm64', ref=False)
            lin_ref = compile_obj(work, f'linux-ref-{key}', src, f'ref_{sym}', target='linux-arm64', ref=True)
            linux_objs.extend([lin_obj, lin_ref])

            for tag, obj in (('macos-arm64', n_obj), ('linux-arm64', lin_obj)):
                dis = subprocess.check_output(['objdump', '-d', str(obj)], text=True)
                for ins in expected_ins[key]:
                    assert ins in dis, f'{tag} {key} missing {ins} vector instruction!'
                if key in ('find_either', 'find_either4'):
                    assert re.search(r'\bcmeq(?:\.16b\s+v\d+|\s+v\d+\.16b)\b', dis), f'{tag} {key} missing cmeq.16b:\n{dis}'
                    assert re.search(r'\borr(?:\.16b\s+v\d+|\s+v\d+\.16b)\b', dis), f'{tag} {key} missing orr.16b:\n{dis}'

        c_path = work / 'diff.c'
        c_path.write_text(DIFF_C)
        exe = work / 'diff-mac'
        subprocess.run(['cc', '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', str(c_path),
                        *(str(o) for o in host_objs), '-o', str(exe)], check=True)
        out = subprocess.check_output([str(exe)], text=True).strip()
        assert out == 'OK', out

        docker_ran = False
        if shutil.which('docker') and subprocess.run(['docker', 'image', 'inspect', 'fire-metal-run:arm64'], capture_output=True).returncode == 0:
            lin_exe = work / 'diff-linux'
            subprocess.run(['zig', 'cc', '-target', 'aarch64-linux-musl', '-std=c11', '-O2', '-static',
                            str(c_path), *(str(o) for o in linux_objs), '-o', str(lin_exe)], check=True)
            lin_out = subprocess.check_output(
                ['docker', 'run', '--rm', '--platform', 'linux/arm64', '-v', f'{work}:/w',
                 'fire-metal-run:arm64', '/w/diff-linux'],
                text=True,
            ).strip()
            assert lin_out == 'OK', lin_out
            docker_ran = True

    print('PASS: checked Bytes NEON vs --lib-reference differential + fuzz suite (5 generic kernels, macos-arm64'
          + (', linux-arm64 Docker' if docker_ran else '') + ')')


if __name__ == '__main__':
    main()
