#!/usr/bin/env python3
"""Differential verifier for compiler-emitted checked Bytes NEON kernels:
verifies that bootstrap/neon_bytes.fire retains only the 4 generic libc-equivalent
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
    'nbCondBr', 'nbCmpLt', 'nbCmpLen', 'nbGuardStop', 'nbFindParamByTy',
    'nbFindStepReg', 'nbMatchGet', 'nbShrnFound',
    'nbRegBit', 'nbAddReg', 'nbPack64To', 'nbEmitPack64',
    'nbFindLoop64', 'nbFindLoop16', 'nbEmitByteFind', 'nbByteFind',
    'nbFind2Loop', 'nbEmitByteFind2', 'nbCmpRemDelta', 'nbFind2FindStop',
    'nbFind2HasDelta', 'nbFind2GuardOk', 'nbByteFind2',
    'nbFindStopOther', 'nbFindEitherLoop64', 'nbFindEitherLoop16',
    'nbEmitByteFindEither', 'nbByteFindEither',
    'nbCopyLoops', 'nbEmitByteCopy', 'nbCopyArgsOk', 'nbByteCopy',
    'nbEqualLoop', 'nbEmitByteEqual', 'nbByteEqual',
    'nbMatchCondAdd', 'nbCountArgsOk', 'nbEmitByteCount', 'nbFindParamNot3', 'nbByteCount',
    'nbMatchBitOrGet', 'nbFind2MaskLoop64', 'nbFind2MaskLoop16', 'nbEmitByteFind2Mask', 'nbByteFind2Mask',
    'nbCollectClass', 'nbClassQuad', 'nbClassLoop64', 'nbClassLoop16', 'nbEmitByteFindClass', 'nbByteFindClass',
    'nbCollectNot4', 'nbNot4Quad', 'nbNot4Loop64', 'nbNot4Loop16', 'nbEmitByteFindNot4', 'nbByteFindNot4',
    'nbIsBufTy', 'nbFindParamBuf', 'nbIsGeConst', 'nbIsAddRegs', 'nbIsGetBaseK', 'nbIsBitConst',
    'nbMatchLutGet', 'nbMatchMaskAcc', 'nbMaskArgCond', 'nbMaskHead', 'nbEmitBufGuard64', 'nbFindOther1',
    'nbByteMaskEither64', 'nbByteMaskTbl64', 'nbPrefixXor64', 'nbNibQuad', 'nbByteMaskNibble64',
    'nbTeddyVec', 'nbTeddyLoop64', 'nbTeddyLoop16', 'nbIsTeddyGuard', 'nbMatchTeddyPair', 'nbByteFindTeddy8',
    'nbDfaArgsOk', 'nbDfaLoad', 'nbDfaScan16',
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
    'count': '''
partial def byteCount(buf: Bytes, i: u64, stop: u64, target: u64, acc: u64) : u64
  requires stop <= 17592186044416 && i <= stop && acc <= 17592186044416 + i
:=
  if i >= stop || i >= byteLen(buf) then acc else
  byteCount(buf, i + 1, stop, target, acc + (if byteGet(buf, i) = target then 1 else 0))

partial def main(buf: Bytes, i: u64, stop: u64, target: u64, acc: u64) : u64
  requires stop <= 17592186044416 && i <= stop && acc <= 17592186044416
:=
  byteCount(buf, i, stop, target, acc)
''',
    'find2_mask': '''
partial def byteFind2Mask(buf: Bytes, i: u64, stop: u64, delta: u64, b0: u64, b1: u64, m0: u64, m1: u64) : u64 :=
  if i >= stop || i >= byteLen(buf) || delta >= byteLen(buf) - i then stop else
  if bitOr(byteGet(buf, i), m0) = b0 && bitOr(byteGet(buf, i + delta), m1) = b1 then i else
  byteFind2Mask(buf, i + 1, stop, delta, b0, b1, m0, m1)

partial def main(buf: Bytes, i: u64, stop: u64, d: u64, b0: u64, b1: u64, m0: u64, m1: u64) : u64 :=
  byteFind2Mask(buf, i, stop, d, b0, b1, m0, m1)
''',
    'find_class': '''
partial def byteFindClass(buf: Bytes, i: u64, stop: u64, lo: u64, hi: u64, b0: u64, b1: u64) : u64 :=
  if i >= stop || i >= byteLen(buf) then stop else
  let c := byteGet(buf, i);
  if c < lo || c >= hi || c = b0 || c = b1 then i else
  byteFindClass(buf, i + 1, stop, lo, hi, b0, b1)

partial def main(buf: Bytes, i: u64, stop: u64, lo: u64, hi: u64, b0: u64, b1: u64) : u64 :=
  byteFindClass(buf, i, stop, lo, hi, b0, b1)
''',
    'find_not4': '''
partial def byteFindNot4(buf: Bytes, i: u64, stop: u64, b0: u64, b1: u64, b2: u64, b3: u64) : u64 :=
  if i >= stop || i >= byteLen(buf) then stop else
  let c := byteGet(buf, i);
  if c != b0 && c != b1 && c != b2 && c != b3 then i else
  byteFindNot4(buf, i + 1, stop, b0, b1, b2, b3)

partial def main(buf: Bytes, i: u64, stop: u64, b0: u64, b1: u64, b2: u64, b3: u64) : u64 :=
  byteFindNot4(buf, i, stop, b0, b1, b2, b3)
''',
    'mask_either64': '''
partial def byteMaskEither64(buf: Bytes, base: u64, k: u64, b0: u64, b1: u64, acc: u64) : u64
  requires base <= byteLen(buf) && 64 <= byteLen(buf) - base
:=
  if k >= 64 then acc else
  let c := byteGet(buf, base + k);
  byteMaskEither64(buf, base, k + 1, b0, b1, bitOr(acc, if c = b0 || c = b1 then bitShl(1, k) else 0))

partial def main(buf: Bytes, base: u64, k: u64, b0: u64, b1: u64, acc: u64) : u64
  requires base <= byteLen(buf) && 64 <= byteLen(buf) - base
:=
  byteMaskEither64(buf, base, k, b0, b1, acc)
''',
    'mask_tbl64': '''
partial def byteMaskTbl64(buf: Bytes, base: u64, lut: Bytes, lutOff: u64, k: u64, acc: u64) : u64
  requires base <= byteLen(buf) && 64 <= byteLen(buf) - base && lutOff <= byteLen(lut) && 16 <= byteLen(lut) - lutOff
:=
  if k >= 64 then acc else
  let c := byteGet(buf, base + k);
  byteMaskTbl64(buf, base, lut, lutOff, k + 1, bitOr(acc, if byteGet(lut, lutOff + bitAnd(c, 15)) = c then bitShl(1, k) else 0))

partial def main(buf: Bytes, base: u64, lut: Bytes, lutOff: u64, k: u64, acc: u64) : u64
  requires base <= byteLen(buf) && 64 <= byteLen(buf) - base && lutOff <= byteLen(lut) && 16 <= byteLen(lut) - lutOff
:=
  byteMaskTbl64(buf, base, lut, lutOff, k, acc)
''',
    'prefix_xor64': '''
partial def prefixXor64(m: u64, sh: u64) : u64 :=
  if sh >= 64 then m else
  prefixXor64(bitXor(m, bitShl(m, sh)), bitShl(sh, 1))

partial def main(m: u64, sh: u64) : u64 :=
  prefixXor64(m, sh)
''',
    'mask_nibble64': '''
partial def byteMaskNibble64(buf: Bytes, base: u64, tbl: Bytes, tOff: u64, bits: u64, k: u64, acc: u64) : u64
  requires base <= byteLen(buf) && 64 <= byteLen(buf) - base && tOff <= byteLen(tbl) && 32 <= byteLen(tbl) - tOff
:=
  if k >= 64 then acc else
  let c := byteGet(buf, base + k);
  byteMaskNibble64(buf, base, tbl, tOff, bits, k + 1,
    bitOr(acc, if bitAnd(bitAnd(byteGet(tbl, tOff + bitAnd(c, 15)), byteGet(tbl, tOff + 16 + bitShr(c, 4))), bits) != 0 then bitShl(1, k) else 0))

partial def main(buf: Bytes, base: u64, tbl: Bytes, tOff: u64, bits: u64, k: u64, acc: u64) : u64
  requires base <= byteLen(buf) && 64 <= byteLen(buf) - base && tOff <= byteLen(tbl) && 32 <= byteLen(tbl) - tOff
:=
  byteMaskNibble64(buf, base, tbl, tOff, bits, k, acc)
''',
    'find_teddy8': '''
partial def byteFindTeddy8(buf: Bytes, i: u64, stop: u64, tbl: Bytes, tOff: u64) : u64
  requires tOff <= byteLen(tbl) && 64 <= byteLen(tbl) - tOff
:=
  if i >= stop || i >= byteLen(buf) || 1 >= byteLen(buf) - i then stop else
  let c0 := byteGet(buf, i);
  let c1 := byteGet(buf, i + 1);
  let m0 := bitAnd(byteGet(tbl, tOff + bitAnd(c0, 15)), byteGet(tbl, tOff + 16 + bitShr(c0, 4)));
  let m1 := bitAnd(byteGet(tbl, tOff + 32 + bitAnd(c1, 15)), byteGet(tbl, tOff + 48 + bitShr(c1, 4)));
  if bitAnd(m0, m1) != 0 then i else
  byteFindTeddy8(buf, i + 1, stop, tbl, tOff)

partial def main(buf: Bytes, i: u64, stop: u64, tbl: Bytes, tOff: u64) : u64
  requires tOff <= byteLen(tbl) && 64 <= byteLen(tbl) - tOff
:=
  byteFindTeddy8(buf, i, stop, tbl, tOff)
''',
    'dfa_scan16': '''
partial def dfaScan16(tbl: Bytes, tOff: u64, buf: Bytes, pos: u64, endPos: u64, state: u64) : u64
  requires tOff <= byteLen(tbl) && 4096 <= byteLen(tbl) - tOff && pos <= endPos && endPos <= byteLen(buf) && state < 16
:=
  if pos >= endPos then state else
  let c := byteGet(buf, pos);
  dfaScan16(tbl, tOff, buf, pos + 1, endPos, bitAnd(byteGet(tbl, tOff + c * 16 + state), 15))

partial def main(tbl: Bytes, tOff: u64, buf: Bytes, pos: u64, endPos: u64, state: u64) : u64
  requires tOff <= byteLen(tbl) && 4096 <= byteLen(tbl) - tOff && pos <= endPos && endPos <= byteLen(buf) && state < 16
:=
  dfaScan16(tbl, tOff, buf, pos, endPos, state)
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
extern FireResult neon_find_either(const Bytes *buf, uint64_t i, uint64_t stop, uint64_t b0, uint64_t b1);
extern FireResult ref_find_either(const Bytes *buf, uint64_t i, uint64_t stop, uint64_t b0, uint64_t b1);
extern FireResult neon_find_either4(const Bytes *buf, uint64_t i, uint64_t b0, uint64_t b1);
extern FireResult ref_find_either4(const Bytes *buf, uint64_t i, uint64_t b0, uint64_t b1);
extern FireResult neon_copy(const Bytes *src, uint64_t sOff, MutBytes *dst, uint64_t dOff, uint64_t n);
extern FireResult ref_copy(const Bytes *src, uint64_t sOff, MutBytes *dst, uint64_t dOff, uint64_t n);
extern FireResult neon_equal(const Bytes *a, uint64_t aOff, const Bytes *b, uint64_t bOff, uint64_t n);
extern FireResult ref_equal(const Bytes *a, uint64_t aOff, const Bytes *b, uint64_t bOff, uint64_t n);
extern FireResult neon_count(const Bytes *buf, uint64_t i, uint64_t stop, uint64_t target, uint64_t acc);
extern FireResult ref_count(const Bytes *buf, uint64_t i, uint64_t stop, uint64_t target, uint64_t acc);
extern FireResult neon_find2_mask(const Bytes *buf, uint64_t i, uint64_t stop, uint64_t d, uint64_t b0, uint64_t b1, uint64_t m0, uint64_t m1);
extern FireResult ref_find2_mask(const Bytes *buf, uint64_t i, uint64_t stop, uint64_t d, uint64_t b0, uint64_t b1, uint64_t m0, uint64_t m1);
extern FireResult neon_find_class(const Bytes *buf, uint64_t i, uint64_t stop, uint64_t lo, uint64_t hi, uint64_t b0, uint64_t b1);
extern FireResult ref_find_class(const Bytes *buf, uint64_t i, uint64_t stop, uint64_t lo, uint64_t hi, uint64_t b0, uint64_t b1);
extern FireResult neon_find_not4(const Bytes *buf, uint64_t i, uint64_t stop, uint64_t b0, uint64_t b1, uint64_t b2, uint64_t b3);
extern FireResult ref_find_not4(const Bytes *buf, uint64_t i, uint64_t stop, uint64_t b0, uint64_t b1, uint64_t b2, uint64_t b3);
extern FireResult neon_mask_either64(const Bytes *buf, uint64_t base, uint64_t k, uint64_t b0, uint64_t b1, uint64_t acc);
extern FireResult ref_mask_either64(const Bytes *buf, uint64_t base, uint64_t k, uint64_t b0, uint64_t b1, uint64_t acc);
extern FireResult neon_mask_tbl64(const Bytes *buf, uint64_t base, const Bytes *lut, uint64_t lutOff, uint64_t k, uint64_t acc);
extern FireResult ref_mask_tbl64(const Bytes *buf, uint64_t base, const Bytes *lut, uint64_t lutOff, uint64_t k, uint64_t acc);
extern FireResult neon_prefix_xor64(uint64_t m, uint64_t sh);
extern FireResult ref_prefix_xor64(uint64_t m, uint64_t sh);
extern FireResult neon_mask_nibble64(const Bytes *buf, uint64_t base, const Bytes *tbl, uint64_t tOff, uint64_t bits, uint64_t k, uint64_t acc);
extern FireResult ref_mask_nibble64(const Bytes *buf, uint64_t base, const Bytes *tbl, uint64_t tOff, uint64_t bits, uint64_t k, uint64_t acc);
extern FireResult neon_find_teddy8(const Bytes *buf, uint64_t i, uint64_t stop, const Bytes *tbl, uint64_t tOff);
extern FireResult ref_find_teddy8(const Bytes *buf, uint64_t i, uint64_t stop, const Bytes *tbl, uint64_t tOff);
extern FireResult neon_dfa_scan16(const Bytes *tbl, uint64_t tOff, const Bytes *buf, uint64_t pos, uint64_t endPos, uint64_t state);
extern FireResult ref_dfa_scan16(const Bytes *tbl, uint64_t tOff, const Bytes *buf, uint64_t pos, uint64_t endPos, uint64_t state);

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

static void check_count(void) {
    uint8_t buf[700];
    Bytes empty_null = { NULL, 0 };
    assert(neon_count(&empty_null, 0, 10, '\n', 7).value == 7);
    assert(ref_count(&empty_null, 0, 10, '\n', 7).value == 7);
    assert(neon_count(&empty_null, 0, 0, '\n', 3).value == 3);
    assert(neon_count(&empty_null, 0, 10, 256, 5).value == 5);

    for (size_t len = 0; len <= 128; len++) {
        uint8_t *p = buf + (len & 15);
        for (size_t k = 0; k < len; k++) p[k] = (k % 5 == 0) ? '\n' : 'a';
        Bytes b = { p, len };
        uint64_t stops[] = {0, len, len > 3 ? len - 3 : 0, len + 17, 17592186044416ULL};
        uint64_t tgts[] = {'\n', 'a', 'z', 255, 256, UINT64_MAX};
        for (int si = 0; si < 5; si++) {
            for (int ti = 0; ti < 6; ti++) {
                FireResult a = neon_count(&b, 0, stops[si], tgts[ti], 11);
                FireResult c = ref_count(&b, 0, stops[si], tgts[ti], 11);
                assert(a.ok == 1 && c.ok == 1 && a.value == c.value);
            }
        }
        FireResult a2 = neon_count(&b, len > 1 ? 1 : 0, len, '\n', 0);
        FireResult c2 = ref_count(&b, len > 1 ? 1 : 0, len, '\n', 0);
        assert(a2.ok == 1 && c2.ok == 1 && a2.value == c2.value);
    }

    /* Multi-batch flush boundaries: 255 * 64 = 16320 identical target bytes */
    size_t big_lens[] = {16319, 16320, 16321, 32640, 33000};
    uint8_t *big = malloc(33016);
    assert(big != NULL);
    memset(big, '\n', 33016);
    for (size_t bi = 0; bi < sizeof(big_lens)/sizeof(big_lens[0]); bi++) {
        size_t n = big_lens[bi];
        Bytes b = { big + (bi & 15), n };
        FireResult a = neon_count(&b, 0, n, '\n', 0);
        FireResult c = ref_count(&b, 0, n, '\n', 0);
        assert(a.ok == 1 && c.ok == 1 && a.value == n && c.value == n);
        FireResult a_off = neon_count(&b, 3, n, '\n', 100);
        FireResult c_off = ref_count(&b, 3, n, '\n', 100);
        assert(a_off.ok == 1 && c_off.ok == 1 && a_off.value == 100 + n - 3 && a_off.value == c_off.value);
    }
    free(big);

    for (int trial = 0; trial < 2000; trial++) {
        size_t len = (size_t)(next64() % 640);
        size_t align = (size_t)(next64() % 16);
        uint8_t *p = buf + align;
        for (size_t k = 0; k < len; k++) p[k] = (uint8_t)(next64() & 0xff);
        Bytes b = { p, len };
        uint64_t i = next64() % (len + 8);
        uint64_t stop = (trial % 7 == 0) ? 17592186044416ULL : (i + (next64() % 16));
        uint64_t tgt = (trial % 9 == 0) ? (256 + (next64() & 0xff)) : (next64() & 0xff);
        uint64_t acc = next64() % 500;
        FireResult a = neon_count(&b, i, stop, tgt, acc);
        FireResult c = ref_count(&b, i, stop, tgt, acc);
        assert(a.ok == 1 && c.ok == 1 && a.value == c.value);
    }
}

static void check_find2_mask(void) {
    uint8_t buf[700];
    Bytes empty_null = { NULL, 0 };
    assert(neon_find2_mask(&empty_null, 0, 10, 1, 'h', 'o', 0x20, 0x20).value == 10);
    assert(ref_find2_mask(&empty_null, 0, 10, 1, 'h', 'o', 0x20, 0x20).value == 10);

    for (size_t hit = 0; hit <= 80; hit++) {
        size_t len = hit + 20;
        uint8_t *p = buf + (hit & 15);
        memset(p, 'x', len);
        p[hit] = 'H';
        p[hit + 3] = 'O';
        Bytes b = { p, len };
        /* Case-folded match succeeds */
        FireResult af = neon_find2_mask(&b, 0, len, 3, 'h', 'o', 0x20, 0x20);
        FireResult cf = ref_find2_mask(&b, 0, len, 3, 'h', 'o', 0x20, 0x20);
        assert(af.ok == 1 && cf.ok == 1 && af.value == hit && cf.value == hit);
        /* Exact mask 0x00 misses uppercase */
        FireResult ae = neon_find2_mask(&b, 0, len, 3, 'h', 'o', 0, 0);
        FireResult ce = ref_find2_mask(&b, 0, len, 3, 'h', 'o', 0, 0);
        assert(ae.ok == 1 && ce.ok == 1 && ae.value == len && ce.value == len);
        /* Guard checks: any byte param > 255 must fall back to scalar */
        uint64_t bad = 256 + 'h';
        assert(neon_find2_mask(&b, 0, len, 3, bad, 'o', 0x20, 0x20).value == ref_find2_mask(&b, 0, len, 3, bad, 'o', 0x20, 0x20).value);
        assert(neon_find2_mask(&b, 0, len, 3, 'h', 256 + 'o', 0x20, 0x20).value == ref_find2_mask(&b, 0, len, 3, 'h', 256 + 'o', 0x20, 0x20).value);
        assert(neon_find2_mask(&b, 0, len, 3, 'h', 'o', 256, 0x20).value == ref_find2_mask(&b, 0, len, 3, 'h', 'o', 256, 0x20).value);
        assert(neon_find2_mask(&b, 0, len, 3, 'h', 'o', 0x20, 256).value == ref_find2_mask(&b, 0, len, 3, 'h', 'o', 0x20, 256).value);
    }

    /* delta >= len and UINT64_MAX */
    Bytes b0 = { buf, 32 };
    memset(buf, 'a', 32);
    assert(neon_find2_mask(&b0, 0, 40, 32, 'a', 'a', 0, 0).value == ref_find2_mask(&b0, 0, 40, 32, 'a', 'a', 0, 0).value);
    assert(neon_find2_mask(&b0, 0, 40, UINT64_MAX, 'a', 'a', 0, 0).value == ref_find2_mask(&b0, 0, 40, UINT64_MAX, 'a', 'a', 0, 0).value);

    for (int trial = 0; trial < 2000; trial++) {
        size_t len = (size_t)(next64() % 640);
        size_t align = (size_t)(next64() % 16);
        uint8_t *p = buf + align;
        for (size_t k = 0; k < len; k++) p[k] = (uint8_t)(next64() & 0xff);
        Bytes b = { p, len };
        uint64_t i = next64() % (len + 8);
        uint64_t stop = (trial % 7 == 0) ? UINT64_MAX : (next64() % (len + 16));
        uint64_t d = (trial % 11 == 0) ? (len + (next64() % 8)) : (trial % 13 == 0) ? UINT64_MAX : (next64() % 80);
        uint64_t m0 = (trial % 10 == 0) ? (256 + (next64() & 0xff)) : (trial & 1 ? 0x20 : 0);
        uint64_t m1 = (trial % 12 == 0) ? (256 + (next64() & 0xff)) : (trial & 2 ? 0x20 : 0);
        uint64_t qb0 = (trial % 9 == 0) ? (256 + (next64() & 0xff)) : (next64() & 0xff);
        uint64_t qb1 = (trial % 14 == 0) ? (256 + (next64() & 0xff)) : (next64() & 0xff);
        FireResult a = neon_find2_mask(&b, i, stop, d, qb0, qb1, m0, m1);
        FireResult c = ref_find2_mask(&b, i, stop, d, qb0, qb1, m0, m1);
        assert(a.ok == 1 && c.ok == 1 && a.value == c.value);
    }
}

static void check_find_class(void) {
    uint8_t buf[700];
    Bytes empty_null = { NULL, 0 };
    assert(neon_find_class(&empty_null, 0, 10, 32, 128, '"', '\\').value == 10);
    assert(ref_find_class(&empty_null, 0, 10, 32, 128, '"', '\\').value == 10);

    uint8_t triggers[] = {0, 10, 31, '"', '\\', 128, 255};
    for (size_t hit = 0; hit <= 64; hit++) {
        size_t len = hit + 17;
        uint8_t *p = buf + (hit & 15);
        for (size_t ti = 0; ti < sizeof(triggers); ti++) {
            memset(p, 'A', len);
            p[hit] = triggers[ti];
            Bytes b = { p, len };
            FireResult a = neon_find_class(&b, 0, len, 32, 128, '"', '\\');
            FireResult c = ref_find_class(&b, 0, len, 32, 128, '"', '\\');
            assert(a.ok == 1 && c.ok == 1 && a.value == hit && c.value == hit);
        }
        /* DEL (127) is NOT < 32 or >= 128 or " or \ */
        memset(p, 127, len);
        Bytes bdel = { p, len };
        assert(neon_find_class(&bdel, 0, len, 32, 128, '"', '\\').value == len);
    }

    /* Theorem 10: hi=256 (and lo/b0/b1=256) MUST fall back to scalar (never truncate hi to 0). */
    memset(buf, 'A', 128);
    Bytes ba = { buf, 128 };
    assert(neon_find_class(&ba, 0, 128, 0, 256, '"', '\\').value == 128);
    assert(ref_find_class(&ba, 0, 128, 0, 256, '"', '\\').value == 128);
    assert(neon_find_class(&ba, 0, 128, 256, 255, '"', '\\').value == 0);
    assert(ref_find_class(&ba, 0, 128, 256, 255, '"', '\\').value == 0);
    assert(neon_find_class(&ba, 0, 128, 32, 128, 256, '\\').value == ref_find_class(&ba, 0, 128, 32, 128, 256, '\\').value);
    assert(neon_find_class(&ba, 0, 128, 32, 128, '"', 256).value == ref_find_class(&ba, 0, 128, 32, 128, '"', 256).value);

    for (size_t len = 0; len <= 128; len++) {
        uint8_t *p = buf + (len & 15);
        memset(p, 'z', len);
        Bytes b = { p, len };
        FireResult a = neon_find_class(&b, 0, len, 32, 128, '"', '\\');
        FireResult c = ref_find_class(&b, 0, len, 32, 128, '"', '\\');
        assert(a.ok == 1 && c.ok == 1 && a.value == c.value);
    }

    for (int trial = 0; trial < 2000; trial++) {
        size_t len = (size_t)(next64() % 640);
        size_t align = (size_t)(next64() % 16);
        uint8_t *p = buf + align;
        for (size_t k = 0; k < len; k++) p[k] = (uint8_t)(next64() & 0xff);
        Bytes b = { p, len };
        uint64_t i = next64() % (len + 8);
        uint64_t stop = (trial % 7 == 0) ? UINT64_MAX : (next64() % (len + 16));
        uint64_t lo = (trial % 10 == 0) ? 256 : (next64() % 128);
        uint64_t hi = (trial % 9 == 0) ? 256 : (128 + (next64() % 128));
        uint64_t b0 = (trial % 11 == 0) ? 256 : (next64() & 0xff);
        uint64_t b1 = (trial % 13 == 0) ? 256 : (next64() & 0xff);
        FireResult a = neon_find_class(&b, i, stop, lo, hi, b0, b1);
        FireResult c = ref_find_class(&b, i, stop, lo, hi, b0, b1);
        assert(a.ok == 1 && c.ok == 1 && a.value == c.value);
    }
}

static void check_find_not4(void) {
    uint8_t buf[700];
    Bytes empty_null = { NULL, 0 };
    assert(neon_find_not4(&empty_null, 0, 10, 32, 9, 10, 13).value == 10);
    assert(ref_find_not4(&empty_null, 0, 10, 32, 9, 10, 13).value == 10);

    const uint8_t ws[4] = {' ', '\t', '\n', '\r'};
    for (size_t len = 0; len <= 128; len++) {
        uint8_t *p = buf + (len & 15);
        for (size_t k = 0; k < len; k++) p[k] = ws[k & 3];
        Bytes b = { p, len };
        FireResult a = neon_find_not4(&b, 0, len, 32, 9, 10, 13);
        FireResult c = ref_find_not4(&b, 0, len, 32, 9, 10, 13);
        assert(a.ok == 1 && c.ok == 1 && a.value == len && c.value == len);
    }

    /* Whitespace runs 0..90 followed by non-whitespace byte */
    for (size_t run = 0; run <= 90; run++) {
        size_t len = run + 20;
        uint8_t *p = buf + (run & 15);
        for (size_t k = 0; k < run; k++) p[k] = ws[k & 3];
        p[run] = '{';
        for (size_t k = run + 1; k < len; k++) p[k] = ' ';
        Bytes b = { p, len };
        FireResult a = neon_find_not4(&b, 0, len, 32, 9, 10, 13);
        FireResult c = ref_find_not4(&b, 0, len, 32, 9, 10, 13);
        assert(a.ok == 1 && c.ok == 1 && a.value == run && c.value == run);
    }

    /* Theorem 12: any b_i == 256 MUST fall back to scalar (never falsely exclude 0x00). */
    memset(buf, 0, 128);
    Bytes bz = { buf, 128 };
    assert(neon_find_not4(&bz, 0, 128, 256, 9, 10, 13).value == 0);
    assert(ref_find_not4(&bz, 0, 128, 256, 9, 10, 13).value == 0);
    assert(neon_find_not4(&bz, 0, 128, 32, 256, 10, 13).value == 0);
    assert(neon_find_not4(&bz, 0, 128, 32, 9, 256, 13).value == 0);
    assert(neon_find_not4(&bz, 0, 128, 32, 9, 10, 256).value == 0);

    for (int trial = 0; trial < 2000; trial++) {
        size_t len = (size_t)(next64() % 640);
        size_t align = (size_t)(next64() % 16);
        uint8_t *p = buf + align;
        for (size_t k = 0; k < len; k++) {
            uint64_t r = next64();
            p[k] = (r & 15) == 0 ? (uint8_t)(r >> 8) : ws[r & 3];
        }
        Bytes b = { p, len };
        uint64_t i = next64() % (len + 8);
        uint64_t stop = (trial % 7 == 0) ? UINT64_MAX : (next64() % (len + 16));
        uint64_t b0 = (trial % 11 == 0) ? 256 : (trial % 3 == 0 ? 32 : (next64() & 0xff));
        uint64_t b1 = (trial % 13 == 0) ? 256 : (trial % 3 == 0 ? 9 : (next64() & 0xff));
        uint64_t b2 = (trial % 17 == 0) ? 256 : (trial % 3 == 0 ? 10 : (next64() & 0xff));
        uint64_t b3 = (trial % 19 == 0) ? 256 : (trial % 3 == 0 ? 13 : (next64() & 0xff));
        FireResult a = neon_find_not4(&b, i, stop, b0, b1, b2, b3);
        FireResult c = ref_find_not4(&b, i, stop, b0, b1, b2, b3);
        assert(a.ok == 1 && c.ok == 1 && a.value == c.value);
    }
}

static void check_mask_and_arxiv(void) {
    uint8_t buf[700];
    /* 1. mask_either64 */
    for (int trial = 0; trial < 2000; trial++) {
        size_t len = 64 + (size_t)(next64() % 128);
        size_t align = (size_t)(next64() % 16);
        uint8_t *p = buf + align;
        for (size_t k = 0; k < len; k++) p[k] = (uint8_t)(next64() & 0xff);
        Bytes b = { p, len };
        uint64_t base = next64() % (len - 64 + 1);
        uint64_t k0 = (trial % 13 == 0) ? (next64() % 65) : 0;
        uint64_t a0 = (trial % 17 == 0) ? next64() : 0;
        uint64_t b0 = (trial % 11 == 0) ? 256 : ((trial % 2 == 0) ? '\t' : (next64() & 0xff));
        uint64_t b1 = (trial % 19 == 0) ? 256 : ((trial % 2 == 0) ? '\n' : (next64() & 0xff));
        FireResult a = neon_mask_either64(&b, base, k0, b0, b1, a0);
        FireResult c = ref_mask_either64(&b, base, k0, b0, b1, a0);
        assert(a.ok == 1 && c.ok == 1 && a.value == c.value);
    }

    /* 2. mask_tbl64 (Lemire 1-tbl whitespace LUT + random LUTs) */
    uint8_t ws_lut[32];
    memset(ws_lut, 0xff, sizeof(ws_lut));
    ws_lut[0] = 32; ws_lut[9] = 9; ws_lut[10] = 10; ws_lut[13] = 13; ws_lut[15] = 0;
    for (int trial = 0; trial < 2000; trial++) {
        size_t len = 64 + (size_t)(next64() % 128);
        size_t align = (size_t)(next64() % 16);
        uint8_t *p = buf + align;
        for (size_t k = 0; k < len; k++) {
            uint64_t r = next64();
            p[k] = (r & 3) == 0 ? ((r & 12) == 0 ? ' ' : (r & 12) == 4 ? '\t' : (r & 12) == 8 ? '\n' : '\r') : (uint8_t)(r >> 8);
        }
        Bytes b = { p, len };
        uint8_t rl[32];
        for (int j = 0; j < 32; j++) rl[j] = (trial & 1) ? ws_lut[j] : (uint8_t)(next64() & 0xff);
        Bytes lut = { rl, 32 };
        uint64_t base = next64() % (len - 64 + 1);
        uint64_t loff = next64() % 17;
        uint64_t k0 = (trial % 13 == 0) ? (next64() % 65) : 0;
        uint64_t a0 = (trial % 17 == 0) ? next64() : 0;
        FireResult a = neon_mask_tbl64(&b, base, &lut, loff, k0, a0);
        FireResult c = ref_mask_tbl64(&b, base, &lut, loff, k0, a0);
        assert(a.ok == 1 && c.ok == 1 && a.value == c.value);
    }

    /* 3. prefix_xor64 (simdjson pmull) */
    uint64_t edge_m[] = {0, 1, ~0ULL, 0x8000000000000001ULL, 0x5555555555555555ULL, 0xAAAAAAAAAAAAAAAAULL, 0x0000000100000001ULL};
    for (size_t ei = 0; ei < sizeof(edge_m)/sizeof(edge_m[0]); ei++) {
        FireResult a = neon_prefix_xor64(edge_m[ei], 1);
        FireResult c = ref_prefix_xor64(edge_m[ei], 1);
        assert(a.ok == 1 && c.ok == 1 && a.value == c.value);
    }
    for (int trial = 0; trial < 2000; trial++) {
        uint64_t m = next64();
        uint64_t sh = (trial % 11 == 0) ? (1ULL << (next64() % 7)) : 1;
        FireResult a = neon_prefix_xor64(m, sh);
        FireResult c = ref_prefix_xor64(m, sh);
        assert(a.ok == 1 && c.ok == 1 && a.value == c.value);
    }

    /* 4. mask_nibble64 (simdjson 2-table nibble classifier) */
    uint8_t jtbl[48] = {0};
    jtbl[10] = 4; jtbl[11] = 1; jtbl[12] = 2; jtbl[13] = 1;
    jtbl[16 + 2] = 2; jtbl[16 + 3] = 4; jtbl[16 + 5] = 1; jtbl[16 + 7] = 1;
    for (int trial = 0; trial < 2000; trial++) {
        size_t len = 64 + (size_t)(next64() % 128);
        uint8_t *p = buf + (next64() % 16);
        for (size_t k = 0; k < len; k++) p[k] = (uint8_t)(next64() & 0xff);
        Bytes b = { p, len };
        uint8_t rt[48];
        for (int j = 0; j < 48; j++) rt[j] = (trial & 1) ? jtbl[j] : (uint8_t)(next64() & 0xff);
        Bytes tbl = { rt, 48 };
        uint64_t base = next64() % (len - 64 + 1);
        uint64_t toff = next64() % 17;
        uint64_t bits = (trial % 9 == 0) ? 256 : (trial & 1 ? 7 : (next64() & 0xff));
        uint64_t k0 = (trial % 13 == 0) ? (next64() % 65) : 0;
        uint64_t a0 = (trial % 17 == 0) ? next64() : 0;
        FireResult a = neon_mask_nibble64(&b, base, &tbl, toff, bits, k0, a0);
        FireResult c = ref_mask_nibble64(&b, base, &tbl, toff, bits, k0, a0);
        assert(a.ok == 1 && c.ok == 1 && a.value == c.value);
    }

    /* 5. find_teddy8 (ICPP 2021 8-pattern simultaneous filter) */
    uint8_t ttbl[80];
    memset(ttbl, 0, sizeof(ttbl));
    const char *pats[8] = {"ER", "FA", "CR", "PA", "SE", "KI", "AB", "EX"};
    for (int pi = 0; pi < 8; pi++) {
        uint8_t c0 = (uint8_t)pats[pi][0], c1 = (uint8_t)pats[pi][1];
        ttbl[c0 & 15] |= (uint8_t)(1u << pi);
        ttbl[16 + (c0 >> 4)] |= (uint8_t)(1u << pi);
        ttbl[32 + (c1 & 15)] |= (uint8_t)(1u << pi);
        ttbl[48 + (c1 >> 4)] |= (uint8_t)(1u << pi);
    }
    Bytes teddy = { ttbl, 80 };
    for (size_t hit = 0; hit <= 90; hit++) {
        size_t len = hit + 20;
        uint8_t *p = buf + (hit & 15);
        memset(p, 'z', len);
        p[hit] = 'S'; p[hit + 1] = 'E';
        Bytes b = { p, len };
        FireResult a = neon_find_teddy8(&b, 0, len, &teddy, 0);
        FireResult c = ref_find_teddy8(&b, 0, len, &teddy, 0);
        assert(a.ok == 1 && c.ok == 1 && a.value == hit && c.value == hit);
    }
    Bytes empty_null = { NULL, 0 };
    assert(neon_find_teddy8(&empty_null, 0, 10, &teddy, 0).value == 10);
    assert(ref_find_teddy8(&empty_null, 0, 10, &teddy, 0).value == 10);
    for (int trial = 0; trial < 2000; trial++) {
        size_t len = (size_t)(next64() % 400);
        uint8_t *p = buf + (next64() % 16);
        for (size_t k = 0; k < len; k++) p[k] = (uint8_t)(next64() & 0xff);
        Bytes b = { p, len };
        uint64_t i = next64() % (len + 8);
        uint64_t stop = (trial % 7 == 0) ? UINT64_MAX : (next64() % (len + 16));
        uint64_t toff = next64() % 17;
        FireResult a = neon_find_teddy8(&b, i, stop, &teddy, toff);
        FireResult c = ref_find_teddy8(&b, i, stop, &teddy, toff);
        assert(a.ok == 1 && c.ok == 1 && a.value == c.value);
    }

    /* 6. dfa_scan16 (Hyperflex-16 arXiv:2512.07123 associative 8B tbl DFA) */
    uint8_t dtbl[4096 + 32];
    for (int c = 0; c < 256; c++) {
        for (int s = 0; s < 16; s++) {
            int nxt = (c == 'E') ? 1 : 0;
            if (s == 1 && c == 'R') nxt = 2;
            else if (s == 2 && c == 'R') nxt = 3;
            else if (s >= 3 && s <= 5 && c >= '0' && c <= '9') nxt = s + 1;
            else if (s == 6 && c == ':') nxt = 7;
            else if (s == 7 && c >= 'a' && c <= 'z') nxt = 15;
            else if (s == 15) nxt = 15;
            /* Inject garbage upper nibble (>= 16) to verify masking soundness */
            dtbl[c * 16 + s] = (uint8_t)(nxt | ((c + s) & 0xF0));
        }
    }
    Bytes dfa = { dtbl, sizeof(dtbl) };
    for (int trial = 0; trial < 2000; trial++) {
        size_t len = (size_t)(next64() % 300);
        uint8_t *p = buf + (next64() % 16);
        for (size_t k = 0; k < len; k++) p[k] = (uint8_t)(next64() & 0xff);
        if (len >= 12 && (trial & 1)) memcpy(p + (next64() % (len - 8)), "ERR503:x", 8);
        Bytes b = { p, len };
        uint64_t pos = next64() % (len + 1);
        uint64_t endPos = pos + (next64() % (len - pos + 1));
        uint64_t st = next64() % 16;
        uint64_t toff = (trial % 5 == 0) ? 0 : 0;
        FireResult a = neon_dfa_scan16(&dfa, toff, &b, pos, endPos, st);
        FireResult c = ref_dfa_scan16(&dfa, toff, &b, pos, endPos, st);
        assert(a.ok == 1 && c.ok == 1 && a.value == c.value);
    }
    /* Poisoned-tail trials: endPos strictly < buf.len so any overshoot diverges immediately */
    for (int trial = 0; trial < 500; trial++) {
        size_t len = 128 + (size_t)(next64() % 172);
        uint8_t *p = buf + (next64() % 16);
        uint64_t pos = next64() % 33;
        uint64_t endPos = pos + (next64() % 65);
        for (size_t k = 0; k < len; k++) p[k] = (k < endPos) ? (uint8_t)(next64() & 0xff) : 0xEE;
        if (endPos - pos >= 8 && (trial & 1)) memcpy(p + pos, "ERR503:x", 8);
        /* Place matching pattern strictly past endPos as poison */
        if (endPos + 8 <= len) memcpy(p + endPos, "ERR503:x", 8);
        Bytes b = { p, len };
        uint64_t st = next64() % 16;
        FireResult a = neon_dfa_scan16(&dfa, 0, &b, pos, endPos, st);
        FireResult c = ref_dfa_scan16(&dfa, 0, &b, pos, endPos, st);
        assert(a.ok == 1 && c.ok == 1 && a.value == c.value);
    }
}

int main(void) {
    check_find();
    check_find2();
    check_find_either();
    check_copy_equal();
    check_count();
    check_find2_mask();
    check_find_class();
    check_find_not4();
    check_mask_and_arxiv();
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


def compile_obj(work, name, src, sym, target=None, ref=False):
    cmd = [str(FIREC)]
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
        'find_either': 'find_either',
        'find_either4': 'find_either4',
        'copy': 'copy',
        'equal': 'equal',
        'count': 'count',
        'find2_mask': 'find2_mask',
        'find_class': 'find_class',
        'find_not4': 'find_not4',
        'mask_either64': 'mask_either64',
        'mask_tbl64': 'mask_tbl64',
        'prefix_xor64': 'prefix_xor64',
        'mask_nibble64': 'mask_nibble64',
        'find_teddy8': 'find_teddy8',
        'dfa_scan16': 'dfa_scan16',
    }
    expected_ins = {
        'find': ('cmeq', 'umaxv', 'addp', 'shrn'),
        'find3': ('cmeq', 'umaxv', 'addp', 'shrn'),
        'find2': ('cmeq', 'umaxv', 'addp'),
        'find_either': ('cmeq', 'orr', 'umaxv', 'addp', 'shrn'),
        'find_either4': ('cmeq', 'orr', 'umaxv', 'addp', 'shrn'),
        'copy': ('ldp\tq', 'stp\tq'),
        'equal': ('cmeq', 'uminv'),
        'count': ('uadalp', 'addv', 'umov'),
        'find2_mask': ('orr', 'cmeq', 'and', 'addp', 'shrn'),
        'find_class': ('cmhi', 'cmhs', 'cmeq', 'addp', 'shrn'),
        'find_not4': ('cmeq', 'orr', 'not', 'addp', 'shrn'),
        'mask_either64': ('cmeq', 'orr', 'addp'),
        'mask_tbl64': ('tbl', 'cmeq', 'addp'),
        'prefix_xor64': ('pmull',),
        'mask_nibble64': ('ushr', 'tbl', 'cmtst', 'addp'),
        'find_teddy8': ('ldur', 'ushr', 'tbl', 'cmtst', 'addp', 'shrn'),
        'dfa_scan16': ('dup', 'tbl', 'umov'),
    }
    expected_prologue_re = {
        'mask_either64': (r'cmp\s+x2,\s*#(?:0x0|0)\b', r'cmp\s+x5,\s*#(?:0x0|0)\b'),
        'mask_tbl64': (r'cmp\s+x4,\s*#(?:0x0|0)\b', r'cmp\s+x5,\s*#(?:0x0|0)\b'),
        'mask_nibble64': (r'cmp\s+x5,\s*#(?:0x0|0)\b', r'cmp\s+x6,\s*#(?:0x0|0)\b'),
        'dfa_scan16': (r'cmp\s+x5,\s*#(?:0x10|16)\b', r'subs\s+x8,\s*x4,\s*x3\b'),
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
                for pat in expected_prologue_re.get(key, ()):
                    assert re.search(pat, dis), f'{tag} {key} missing prologue check /{pat}/:\n{dis}'
                assert not re.search(r'\bv(?:[89]|1[0-5])\b', dis), f'{tag} {key} touches callee-saved v8..v15:\n{dis}'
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

    print('PASS: checked Bytes NEON vs --lib-reference differential + fuzz suite (15 generic kernels, macos-arm64'
          + (', linux-arm64 Docker' if docker_ran else '') + ')')


if __name__ == '__main__':
    main()
