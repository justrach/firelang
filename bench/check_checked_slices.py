#!/usr/bin/env python3
"""Verify default checked Fire Words/MutWords slices, --lib ABI defenses, Z3 proofs, and cross targets."""
import ctypes
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FIREC = ROOT / '.fire-build/firec'

COPY_SLICE_FIRE = '''
partial def copyLoop(src: Words, dst: MutWords, i: u64, n: u64) : u64 :=
  if i >= n || i >= wordLen(src) || i >= wordLen(dst) then i else
  let v := wordGet(src, i);
  let w := wordSet(dst, i, v);
  copyLoop(src, dst, i + 1, n)

partial def main(src: Words, dst: MutWords, n: u64) : u64
  requires n <= wordLen(src)
  requires n <= wordLen(dst)
:= copyLoop(src, dst, 0, n)
'''

TWO_READ_FIRE = '''
def main(a: Words, b: Words) : u64
  requires wordLen(a) > 0
  requires wordLen(b) > 0
:= wordGet(a, 0) + wordGet(b, 0)
'''

GREEDY_FIRE = '''
partial def greedyScan(logits: Words, i: u64, bestKey: u64, bestIdx: u64) : u64 :=
  if i >= wordLen(logits) then bestIdx else
  let bits := wordGet(logits, i);
  if (bits / 8388608) % 256 = 255 then 18446744073709551615 else
  let key := if bits < 2147483648 then bits + 2147483648 else 4294967296 - bits;
  let win := key > bestKey;
  greedyScan(logits, i + 1, if win then key else bestKey, if win then i else bestIdx)

partial def main(logits: Words) : u64 :=
  if wordLen(logits) = 0 then 18446744073709551614 else greedyScan(logits, 0, 0, 0)
'''

NEXT_GE_FIRE = '''
def f32Key(bits: u64) : u64
  requires bits <= 4294967295
:= if bits < 2147483648 then bits + 2147483648 else 4294967296 - bits

partial def nextGeScan(logits: Words, i: u64, threshKey: u64) : u64 :=
  if i >= wordLen(logits) then wordLen(logits) else
  let bits := wordGet(logits, i);
  let key := if bits % 2147483648 > 2139095040 then 0
             else if bits < 2147483648 then bits + 2147483648 else 4294967296 - bits;
  if key >= threshKey then i else nextGeScan(logits, i + 1, threshKey)

partial def main(logits: Words, start: u64, threshBits: u64, strict: bool) : u64 :=
  let n := wordLen(logits);
  if start >= n || threshBits > 4294967295 || (threshBits % 2147483648 > 2139095040) then n else
  let bk := f32Key(threshBits);
  if strict then (if bk >= 4286578688 then n else nextGeScan(logits, start, bk + 1))
  else nextGeScan(logits, start, bk)
'''

FILTER_GE_FIRE = '''
def f32Key(bits: u64) : u64
  requires bits <= 4294967295
:= if bits < 2147483648 then bits + 2147483648 else 4294967296 - bits

partial def nextGeScan(logits: Words, i: u64, threshKey: u64) : u64 :=
  if i >= wordLen(logits) then wordLen(logits) else
  let bits := wordGet(logits, i);
  let key := if bits % 2147483648 > 2139095040 then 0
             else if bits < 2147483648 then bits + 2147483648 else 4294967296 - bits;
  if key >= threshKey then i else nextGeScan(logits, i + 1, threshKey)

partial def collectGe(logits: Words, i: u64, threshKey: u64, out: MutWords, count: u64) : u64 :=
  if i >= wordLen(logits) then count else
  let hit := nextGeScan(logits, i, threshKey);
  if hit >= wordLen(logits) then count else
  if count >= wordLen(out) then wordLen(out) + 1 else
  let w := wordSet(out, count, hit);
  collectGe(logits, hit + 1, threshKey, out, count + 1)

partial def main(logits: Words, threshBits: u64, out: MutWords) : u64 :=
  if wordLen(logits) = 0 || threshBits > 4294967295 || (threshBits % 2147483648 > 2139095040) then 0 else
  collectGe(logits, 0, f32Key(threshBits), out, 0)
'''

WORD_SEARCH_FIRE = '''
partial def findPrevWord(history: Words, cur: u64, stop: u64, target: u64) : u64
  requires cur <= wordLen(history)
:=
  if cur <= stop then stop else
  let w := wordGet(history, cur - 1);
  if w = target then cur else findPrevWord(history, cur - 1, stop, target)

partial def main(history: Words, cur: u64, stop: u64, target: u64) : u64 :=
  if stop >= cur || cur > wordLen(history) then stop else findPrevWord(history, cur, stop, target)
'''

WORD_ACCEPT_FIRE = '''
partial def acceptLoop(proposed: Words, afterEach: Words, eosEnc: u64, limit: u64, budget: u64, idx: u64, expected: u64) : u64
  requires limit <= wordLen(proposed)
  requires limit <= wordLen(afterEach)
  requires idx <= limit
  requires limit <= budget
  requires limit <= 255
  requires expected <= 4294967295
:=
  if idx >= limit then (
    if idx < budget then
      expected + idx * 4294967296 + 1099511627776 + (if expected = eosEnc then 2199023255552 else 0)
    else idx * 4294967296) else
  let token := wordGet(proposed, idx);
  if token != expected then
    expected + idx * 4294967296 + 1099511627776 + (if expected = eosEnc then 2199023255552 else 0) else
  if token = eosEnc then
    (idx + 1) * 4294967296 + 2199023255552 else
  acceptLoop(proposed, afterEach, eosEnc, limit, budget, idx + 1, wordGet(afterEach, idx))

partial def main(proposed: Words, afterEach: Words, eosEnc: u64, limit: u64, budget: u64, expected: u64) : u64
  requires limit <= wordLen(proposed)
  requires limit <= wordLen(afterEach)
  requires limit <= budget
  requires limit <= 255
  requires expected <= 4294967295
:= acceptLoop(proposed, afterEach, eosEnc, limit, budget, 0, expected)
'''


def compile_lib(src: str, symbol: str, out_obj: Path, mode_flag: str = '--lib', target: str = None) -> bytes:
    cmd = [str(FIREC)]
    if target:
        cmd.append(f'--{target}')
    cmd.extend([mode_flag, symbol])
    res = subprocess.run(cmd, input=src.encode(), capture_output=True)
    if res.returncode != 0:
        raise RuntimeError(f'compile {symbol} ({mode_flag}, target={target}) failed: {res.stderr.decode()}')
    out_obj.write_bytes(res.stdout)
    return res.stdout


def check_negative_proofs():
    neg = [
        ('oob_word_get', 'def main(w: Words) : u64 := wordGet(w, 0)', 'cannot prove word slice index < length'),
        ('off_by_one_get', 'def main(w: Words, i: u64) : u64 requires i <= wordLen(w) := wordGet(w, i)', 'cannot prove word slice index < length'),
        ('oob_word_set', 'def main(dst: MutWords, i: u64) : u64 := wordSet(dst, i, 7)', 'cannot prove word slice index < length'),
        ('get_on_mut', 'def main(dst: MutWords) : u64 requires wordLen(dst) > 0 := wordGet(dst, 0)', 'wordGet requires read-only Words slice'),
        ('set_on_ro', 'def main(w: Words) : u64 requires wordLen(w) > 0 := wordSet(w, 0, 1)', 'wordSet requires MutWords slice'),
        ('return_words', 'def main(w: Words) : Words := w', 'a borrowed slice or View cannot escape its scope'),
        ('return_mut', 'def main(dst: MutWords) : MutWords := dst', 'a borrowed slice or View cannot escape its scope'),
        ('alias_let_mut', 'def main(dst: MutWords) : u64 := let x := dst; wordLen(x)', 'cannot alias a MutWords slice in let'),
        ('alias_call_mut', 'def take2(a: MutWords, b: MutWords) : u64 := wordLen(a) + wordLen(b)\ndef main(m: MutWords) : u64 := take2(m, m)', 'cannot pass the same MutWords slice more than once in a call'),
        ('set_in_req', 'def main(dst: MutWords) : u64 requires wordLen(dst) > 0 && wordSet(dst, 0, 1) = 1 := 0', 'wordSet cannot be used in contracts or theorems'),
        ('u64_sub_underflow', 'def bad(bits: u64) : u64 := if bits < 2147483648 then bits else 4294967296 - bits', 'cannot prove subtraction stays nonnegative'),
        ('lib_nat_reject', 'def main(n: nat) : nat := n + 1', 'library entry must return u64 or bool'),
    ]
    for name, code, err in neg:
        res = subprocess.run([str(FIREC), '--lib', 'bad_sym'], input=code, capture_output=True, text=True)
        if res.returncode == 0:
            raise AssertionError(f'{name}: unexpectedly compiled')
        if err not in res.stderr:
            raise AssertionError(f'{name}: expected {err!r} in stderr, got {res.stderr!r}')


def check_runtime_and_kernels(arch_target: str = None, use_rosetta: bool = False):
    with tempfile.TemporaryDirectory(prefix='fire-checked-') as td:
        d = Path(td)
        flag_args = ['--macos-x64'] if arch_target == 'macos-x64' else []
        def emit_pair(name, sym, src):
            o_opt = d / f'{name}_opt.o'
            o_ref = d / f'{name}_ref.o'
            cmd_opt = [str(FIREC), *flag_args, '--lib', sym]
            cmd_ref = [str(FIREC), *flag_args, '--lib-reference', sym]
            r1 = subprocess.run(cmd_opt, input=src.encode(), capture_output=True)
            if r1.returncode != 0:
                raise RuntimeError(f'{name} opt failed: {r1.stderr.decode()}')
            o_opt.write_bytes(r1.stdout)
            r2 = subprocess.run(cmd_ref, input=src.encode(), capture_output=True)
            if r2.returncode != 0:
                raise RuntimeError(f'{name} ref failed: {r2.stderr.decode()}')
            o_ref.write_bytes(r2.stdout)
            return o_opt, o_ref

        copy_opt, copy_ref = emit_pair('copy', 'c_copy', COPY_SLICE_FIRE)
        two_opt, two_ref = emit_pair('two', 'c_two', TWO_READ_FIRE)
        gr_opt, gr_ref = emit_pair('greedy', 'c_greedy', GREEDY_FIRE)
        ng_opt, ng_ref = emit_pair('nextge', 'c_nextge', NEXT_GE_FIRE)
        fg_opt, fg_ref = emit_pair('filterge', 'c_filterge', FILTER_GE_FIRE)
        ws_opt, ws_ref = emit_pair('wsearch', 'c_wsearch', WORD_SEARCH_FIRE)
        wa_opt, wa_ref = emit_pair('waccept', 'c_waccept', WORD_ACCEPT_FIRE)

        if arch_target is None:
            disassemble = ['otool', '-tV'] if sys.platform == 'darwin' else ['objdump', '-d']

            def has_neon(asm, instruction):
                # otool puts the lane arrangement on the opcode (umax.4s).
                # ELF disassemblers put it on the vector register (umax v0.4s).
                op, lanes = instruction.split('.')
                return re.search(rf'\b{op}(?:\s+v[0-9]+)?\.{lanes}\b', asm) is not None

            for obj, must_have in [
                (gr_opt, ('umax.4s', 'fmax.4s')),
                (ng_opt, ('fcmgt.4s',)),
                (fg_opt, ('fcmgt.4s',)),
                (ws_opt, ('cmeq.4s',)),
                (wa_opt, ('cmeq.4s', 'bic.16b')),
            ]:
                dis = subprocess.check_output([*disassemble, str(obj)], text=True)
                for ins in must_have:
                    assert has_neon(dis, ins), f'{obj.name} missing expected ARM64 NEON ins {ins}'
            for obj in (gr_ref, ng_ref, fg_ref, ws_ref, wa_ref):
                dis = subprocess.check_output([*disassemble, str(obj)], text=True)
                assert not any(has_neon(dis, ins) for ins in ('fcmgt.4s', 'umax.4s', 'cmeq.4s')), f'{obj.name} should be scalar'

        # Rename ref symbols via objcopy/separate harness? Simpler: link two tiny shared dylibs or C executables!
        # Let's link opt executable and ref executable using the same C harness via -DMODE!
        c_test = d / 'harness.c'
        c_test.write_text(r'''
#include <assert.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef struct { uint64_t value; uint64_t ok; } FireResult;
typedef struct { const uint32_t *ptr; uint64_t len; } Words;
typedef struct { uint32_t *ptr; uint64_t len; } MutWords;

extern FireResult c_copy(const Words *src, MutWords *dst, uint64_t n);
extern FireResult c_two(const Words *a, const Words *b);
extern FireResult c_greedy(const Words *logits);
extern FireResult c_nextge(const Words *logits, uint64_t start, uint64_t threshBits, uint64_t strict);
extern FireResult c_filterge(const Words *logits, uint64_t threshBits, MutWords *out);
extern FireResult c_wsearch(const Words *history, uint64_t cur, uint64_t stop, uint64_t target);
extern FireResult c_waccept(const Words *proposed, const Words *afterEach, uint64_t eosEnc, uint64_t limit, uint64_t budget, uint64_t expected);

static uint32_t f2b(float v) { uint32_t u; memcpy(&u, &v, 4); return u; }

int main(void) {
    uint32_t buf[256];
    for (int i = 0; i < 256; i++) buf[i] = (uint32_t)(1000 + i);
    uint32_t dst_buf[256];
    memset(dst_buf, 0xaa, sizeof(dst_buf));

    Words s_ok = { buf, 10 };
    MutWords d_ok = { dst_buf, 10 };
    FireResult r;

    /* 1. Descriptor & ABI defenses */
    r = c_copy(NULL, &d_ok, 0); assert(r.ok == 0 && r.value == 0);
    r = c_copy(&s_ok, NULL, 0); assert(r.ok == 0 && r.value == 0);
    Words s_null_nz = { NULL, 1 };
    r = c_copy(&s_null_nz, &d_ok, 0); assert(r.ok == 0);
    MutWords d_null_nz = { NULL, 1 };
    r = c_copy(&s_ok, &d_null_nz, 0); assert(r.ok == 0);
    Words s_huge = { buf, (1ULL << 44) + 1 };
    r = c_copy(&s_huge, &d_ok, 0); assert(r.ok == 0);
    Words s_wrap = { (const uint32_t *)(uintptr_t)-16ULL, 8 };
    r = c_copy(&s_wrap, &d_ok, 0); assert(r.ok == 0);

    /* Alias / overlap between src and MutWords dst */
    Words s_alias = { dst_buf, 10 };
    MutWords d_alias_eq = { dst_buf, 10 };
    r = c_copy(&s_alias, &d_alias_eq, 5); assert(r.ok == 0);
    Words s_pref = { dst_buf + 4, 8 };
    r = c_copy(&s_pref, &d_alias_eq, 5); assert(r.ok == 0);
    Words s_inner = { dst_buf + 2, 2 };
    r = c_copy(&s_inner, &d_alias_eq, 2); assert(r.ok == 0);
    /* Adjacent non-overlapping succeeds! */
    Words s_adj1 = { dst_buf + 10, 8 };
    r = c_copy(&s_adj1, &d_alias_eq, 8); assert(r.ok == 1 && r.value == 8);
    memset(dst_buf, 0xbb, sizeof(dst_buf));
    Words s_adj2 = { dst_buf, 10 };
    MutWords d_adj2 = { dst_buf + 10, 10 };
    r = c_copy(&s_adj2, &d_adj2, 10); assert(r.ok == 1 && r.value == 10 && dst_buf[10] == 0xbbbbbbbbU);
    /* Empty slice allowed */
    Words s_empty = { NULL, 0 };
    MutWords d_empty = { NULL, 0 };
    r = c_copy(&s_empty, &d_empty, 0); assert(r.ok == 1 && r.value == 0);
    /* Requires runtime enforcement */
    r = c_copy(&s_ok, &d_ok, 11); assert(r.ok == 0);
    assert(dst_buf[0] == 0xbbbbbbbbU);
    /* Two read-only Words may intentionally alias */
    Words r1 = { buf, 4 };
    Words r2 = { buf, 4 };
    r = c_two(&r1, &r2); assert(r.ok == 1 && r.value == 2000);

    /* 2. Greedy FP32 */
    Words w_empty = { NULL, 0 };
    r = c_greedy(&w_empty); assert(r.ok == 1 && r.value == UINT64_MAX - 1);
    float gbuf[137];
    for (int i = 0; i < 137; i++) gbuf[i] = -3.0f - (float)i * 0.1f;
    gbuf[5] = -0.0f; gbuf[99] = +0.0f; /* -0.0 == +0.0 -> earliest index 5 */
    Words wg = { (const uint32_t *)gbuf, 137 };
    r = c_greedy(&wg); assert(r.ok == 1 && r.value == 5);
    gbuf[103] = 4.25f; gbuf[136] = 4.25f;
    r = c_greedy(&wg); assert(r.ok == 1 && r.value == 103);
    gbuf[71] = NAN;
    r = c_greedy(&wg); assert(r.ok == 1 && r.value == UINT64_MAX);
    gbuf[71] = INFINITY;
    r = c_greedy(&wg); assert(r.ok == 1 && r.value == UINT64_MAX);

    /* 3. nextGe / nextGt with NaN / +-Inf / -0.0 */
    float nbuf[160];
    for (int i = 0; i < 160; i++) nbuf[i] = -10.0f;
    nbuf[17] = NAN;
    nbuf[42] = -0.0f;
    nbuf[79] = 1.5f;
    nbuf[145] = INFINITY;
    Words wn = { (const uint32_t *)nbuf, 160 };
    r = c_nextge(&wn, 0, f2b(NAN), 0); assert(r.ok == 1 && r.value == 160);
    r = c_nextge(&wn, 0, f2b(-INFINITY), 0); assert(r.ok == 1 && r.value == 0);
    r = c_nextge(&wn, 17, f2b(-INFINITY), 0); assert(r.ok == 1 && r.value == 18); /* skips NaN! */
    r = c_nextge(&wn, 0, f2b(-INFINITY), 1); assert(r.ok == 1 && r.value == 0); /* -10 > -Inf */
    r = c_nextge(&wn, 0, f2b(0.0f), 0); assert(r.ok == 1 && r.value == 42); /* -0.0 >= +0.0 */
    r = c_nextge(&wn, 0, f2b(0.0f), 1); assert(r.ok == 1 && r.value == 79); /* skips -0.0 and NaN */
    r = c_nextge(&wn, 0, f2b(INFINITY), 0); assert(r.ok == 1 && r.value == 145);
    r = c_nextge(&wn, 0, f2b(INFINITY), 1); assert(r.ok == 1 && r.value == 160);
    r = c_nextge(&wn, 200, f2b(0.0f), 0); assert(r.ok == 1 && r.value == 160);

    /* 4. filterGe */
    uint32_t out_idx[4];
    MutWords mout = { out_idx, 4 };
    r = c_filterge(&wn, f2b(0.0f), &mout);
    assert(r.ok == 1 && r.value == 3 && out_idx[0] == 42 && out_idx[1] == 79 && out_idx[2] == 145);
    MutWords mout2 = { out_idx, 2 };
    r = c_filterge(&wn, f2b(0.0f), &mout2);
    assert(r.ok == 1 && r.value == 3 && out_idx[0] == 42 && out_idx[1] == 79); /* overflow -> cap+1 */
    MutWords mzero = { NULL, 0 };
    r = c_filterge(&wn, f2b(0.0f), &mzero);
    assert(r.ok == 1 && r.value == 1); /* cap=0 overflow -> 1 */
    MutWords malias = { (uint32_t *)nbuf, 160 };
    r = c_filterge(&wn, f2b(0.0f), &malias);
    assert(r.ok == 0); /* aliasing MutWords rejected */

    /* 5. word_search + word_accept */
    uint32_t hist[100];
    for (int i = 0; i < 100; i++) hist[i] = (uint32_t)(i * 3 + 7);
    hist[19] = 9999; hist[67] = 9999;
    Words wh = { hist, 100 };
    r = c_wsearch(&wh, 100, 0, 9999); assert(r.ok == 1 && r.value == 68);
    r = c_wsearch(&wh, 66, 0, 9999); assert(r.ok == 1 && r.value == 20);
    r = c_wsearch(&wh, 18, 0, 9999); assert(r.ok == 1 && r.value == 0);

    uint32_t prop[8] = { 10, 20, 30, 40, 50, 60, 70, 80 };
    uint32_t aft[8]  = { 20, 30, 40, 99, 50, 60, 70, 80 };
    Words wp = { prop, 8 }, wa = { aft, 8 };
    r = c_waccept(&wp, &wa, 999, 8, 1000, 10);
    /* Matches idx 0..3 -> mismatch at idx 4 (prop[4]=50 vs expected=aft[3]=99) */
    assert(r.ok == 1 && (r.value & 0xffffffffULL) == 99 && ((r.value >> 32) & 0xffULL) == 4 && ((r.value >> 40) & 1ULL) == 1);
    r = c_waccept(&wp, &wa, 999, 9, 9, 10); /* violates limit <= len */
    assert(r.ok == 0);

    printf("C_HARNESS_OK\n");
    return 0;
}
''')
        cc = ['zig', 'cc', '-target', 'x86_64-macos'] if arch_target == 'macos-x64' else ['cc']
        for tag, objs in [('opt', [copy_opt, two_opt, gr_opt, ng_opt, fg_opt, ws_opt, wa_opt]),
                          ('ref', [copy_ref, two_ref, gr_ref, ng_ref, fg_ref, ws_ref, wa_ref])]:
            exe = d / f'test_{tag}'
            subprocess.run([*cc, '-O2', str(c_test), *map(str, objs), '-o', str(exe), '-lm'], check=True)
            run_cmd = ['arch', '-x86_64', str(exe)] if use_rosetta else [str(exe)]
            out = subprocess.check_output(run_cmd, text=True).strip()
            assert out == 'C_HARNESS_OK', f'{tag} failed: {out}'


def check_cli_and_zig_bindings():
    examples = [
        ('f32_greedy', ROOT / 'examples/f32_greedy.fire', 'fire_greedy_f32'),
        ('f32_next_ge', ROOT / 'examples/f32_next_ge.fire', 'fire_next_ge_f32'),
        ('f32_filter_ge', ROOT / 'examples/f32_filter_ge.fire', 'fire_filter_ge_f32'),
        ('word_search', ROOT / 'examples/word_search.fire', 'fire_word_search'),
        ('word_accept', ROOT / 'examples/word_accept.fire', 'fire_word_accept'),
    ]
    with tempfile.TemporaryDirectory(prefix='fire-zig-bindings-') as td:
        d = Path(td)
        ramp = d / 'ramp.fire'
        ramp.write_text(
            'def main(step: u64) : u64\n'
            '  requires step <= 1024\n'
            ':= if step < 256 then Float.div(Float.fromU64(Bit.add(step, 1)), Float.fromU64(256))\n'
            '   else Float.fromU64(1)\n'
        )
        examples.append(('ramp', ramp, 'fire_ramp'))
        bool_fire = d / 'has_target.fire'
        bool_fire.write_text(
            'def main(words: Words, target: u64) : bool\n'
            '  requires wordLen(words) > 0\n'
            ':= wordGet(words, 0) = target\n'
        )
        objs = []
        for name, src_path, sym in examples:
            subprocess.run([str(ROOT / 'firec'), 'check', str(src_path)], check=True, capture_output=True)
            subprocess.run([str(ROOT / 'fire'), 'check', str(src_path)], check=True, capture_output=True)
            cli_o = d / f'{name}_cli.o'
            subprocess.run([str(ROOT / 'firec'), 'build', '--lib', sym, str(src_path), '-o', str(cli_o)],
                           check=True, capture_output=True)
            assert cli_o.is_file() and cli_o.stat().st_size > 0
            no_out = subprocess.run([str(ROOT / 'firec'), 'build', '--lib', sym, str(src_path)],
                                    capture_output=True)
            assert no_out.returncode != 0, f'{name}: expected firec build --lib without -o to fail'

            prefix = d / name
            subprocess.run([str(ROOT / 'fire'), 'zig-lib', '--symbol', sym, '--compiler', str(FIREC),
                            str(src_path), '-o', str(prefix)], check=True, capture_output=True)
            assert Path(f'{prefix}.o').is_file() and Path(f'{prefix}.zig').is_file()
            objs.append(f'{prefix}.o')

        # The portable verifier cannot certify native floating-point semantics.
        portable = subprocess.run([sys.executable, str(ROOT / 'fire'), 'check', str(ramp)],
                                  text=True, capture_output=True)
        assert portable.returncode == 1 and 'Float.div' in portable.stderr and 'native' in portable.stderr
        # Native --lib must still check the original body, including shift bounds.
        bad = d / 'unsafe_shift.fire'
        bad.write_text(ramp.read_text().replace('Bit.add(step, 1)', 'Bit.shl(1, step)'))
        failed = subprocess.run([str(ROOT / 'fire'), 'zig-lib', '--symbol', 'fire_bad',
                                 '--compiler', str(FIREC), str(bad), '-o', str(d / 'bad')],
                                capture_output=True)
        assert failed.returncode != 0 and b'shift amount' in failed.stderr
        assert not (d / 'bad.o').exists() and not (d / 'bad.zig').exists()

        subprocess.run([sys.executable, str(ROOT / 'fire'), 'check', '--compiler', str(FIREC), str(bool_fire)],
                       check=True, capture_output=True)
        bool_prefix = d / 'has_target'
        subprocess.run([str(ROOT / 'fire'), 'zig-lib', '--symbol', 'fire_has_target',
                        '--compiler', str(FIREC), str(bool_fire), '-o', str(bool_prefix)],
                       check=True, capture_output=True)
        objs.append(f'{bool_prefix}.o')

        zig_test = d / 'test_bindings.zig'
        zig_test.write_text(r'''
const std = @import("std");
const greedy = @import("f32_greedy.zig");
const next_ge = @import("f32_next_ge.zig");
const filter_ge = @import("f32_filter_ge.zig");
const wsearch = @import("word_search.zig");
const waccept = @import("word_accept.zig");
const has_target = @import("has_target.zig");
const ramp = @import("ramp.zig");

test "native numeric calls in scalar checked bindings" {
    try std.testing.expectEqual(@as(f64, 0.5), @as(f64, @bitCast(try ramp.call(127))));
    try std.testing.expectEqual(@as(f64, 1.0), @as(f64, @bitCast(try ramp.call(256))));
    try std.testing.expectError(error.InvalidInput, ramp.call(1025));
}

test "checked Fire zig-lib bindings across all examples and ABI defenses" {
    const empty_f32: []const f32 = &.{};
    try std.testing.expectEqual(@as(u64, std.math.maxInt(u64) - 1), try greedy.call(greedy.Words.fromF32(empty_f32)));

    var logits = [_]f32{ -5.0, -0.0, 0.0, 3.25, 3.25, -1.0 };
    try std.testing.expectEqual(@as(u64, 3), try greedy.call(greedy.Words.fromF32(&logits)));

    const raw_null_greedy = greedy.callRaw(null);
    try std.testing.expectEqual(@as(u64, 0), raw_null_greedy.ok);
    try std.testing.expectEqual(@as(u64, 0), raw_null_greedy.value);

    var bad_logits = logits;
    bad_logits[2] = std.math.nan(f32);
    try std.testing.expectEqual(@as(u64, std.math.maxInt(u64)), try greedy.call(greedy.Words.fromF32(&bad_logits)));
    bad_logits[2] = std.math.inf(f32);
    try std.testing.expectEqual(@as(u64, std.math.maxInt(u64)), try greedy.call(greedy.Words.fromF32(&bad_logits)));

    var scan_buf = [_]f32{ -2.0, std.math.nan(f32), -0.0, 0.0, 2.5, std.math.inf(f32) };
    const wscan = next_ge.Words.fromF32(&scan_buf);
    const zero_bits: u64 = @as(u32, @bitCast(@as(f32, 0.0)));
    const nan_bits: u64 = @as(u32, @bitCast(std.math.nan(f32)));
    const inf_bits: u64 = @as(u32, @bitCast(std.math.inf(f32)));
    const neg_inf_bits: u64 = @as(u32, @bitCast(-std.math.inf(f32)));
    try std.testing.expectEqual(@as(u64, 2), try next_ge.call(wscan, 0, zero_bits, false));
    try std.testing.expectEqual(@as(u64, 4), try next_ge.call(wscan, 0, zero_bits, true));
    try std.testing.expectEqual(@as(u64, 6), try next_ge.call(wscan, 0, nan_bits, false));
    try std.testing.expectEqual(@as(u64, 5), try next_ge.call(wscan, 0, inf_bits, false));
    try std.testing.expectEqual(@as(u64, 6), try next_ge.call(wscan, 0, inf_bits, true));
    try std.testing.expectEqual(@as(u64, 0), try next_ge.call(wscan, 0, neg_inf_bits, true));
    try std.testing.expectEqual(@as(u64, 6), try next_ge.call(wscan, 99, zero_bits, false));

    var out_idx: [4]u32 = undefined;
    try std.testing.expectEqual(
        @as(u64, 4),
        try filter_ge.call(filter_ge.Words.fromF32(&scan_buf), zero_bits, filter_ge.MutWords.fromSlice(&out_idx)),
    );
    try std.testing.expectEqualSlices(u32, &.{ 2, 3, 4, 5 }, &out_idx);

    var small_out: [2]u32 = undefined;
    try std.testing.expectEqual(
        @as(u64, 3),
        try filter_ge.call(filter_ge.Words.fromF32(&scan_buf), zero_bits, filter_ge.MutWords.fromSlice(&small_out)),
    );
    var cap0: [0]u32 = .{};
    try std.testing.expectEqual(
        @as(u64, 1),
        try filter_ge.call(filter_ge.Words.fromF32(&scan_buf), zero_bits, filter_ge.MutWords.fromSlice(&cap0)),
    );

    const alias_words: [*]u32 = @ptrCast(&scan_buf);
    try std.testing.expectError(
        error.InvalidInput,
        filter_ge.call(filter_ge.Words.fromF32(&scan_buf), zero_bits, filter_ge.MutWords.fromSlice(alias_words[0..scan_buf.len])),
    );

    const hist = [_]u32{ 11, 22, 99, 33, 99, 44 };
    try std.testing.expectEqual(@as(u64, 5), try wsearch.call(wsearch.Words.fromSlice(&hist), 6, 0, 99));
    try std.testing.expectEqual(@as(u64, 3), try wsearch.call(wsearch.Words.fromSlice(&hist), 4, 0, 99));

    const prop = [_]u32{ 10, 20, 30, 40 };
    const aft = [_]u32{ 20, 30, 99, 50 };
    const acc = try waccept.call(waccept.Words.fromSlice(&prop), waccept.Words.fromSlice(&aft), 999, 4, 1000, 10);
    try std.testing.expectEqual(@as(u64, 99), acc & 0xffffffff);
    try std.testing.expectEqual(@as(u64, 3), (acc >> 32) & 0xff);
    try std.testing.expectEqual(@as(u64, 1), (acc >> 40) & 1);
    try std.testing.expectError(
        error.InvalidInput,
        waccept.call(waccept.Words.fromSlice(&prop), waccept.Words.fromSlice(&aft), 999, 5, 1000, 10),
    );

    try std.testing.expectEqual(true, try has_target.call(has_target.Words.fromSlice(&hist), 11));
    try std.testing.expectEqual(false, try has_target.call(has_target.Words.fromSlice(&hist), 12));
    const empty_u32: []const u32 = &.{};
    try std.testing.expectError(error.InvalidInput, has_target.call(has_target.Words.fromSlice(empty_u32), 11));
}
''')
        # With a target Zig takes the libSystem it brings along; that of a newer SDK can be one it does not know.
        target = ['-target', 'aarch64-macos'] if sys.platform == 'darwin' else []
        subprocess.run(['zig', 'test', *target, str(zig_test), *objs], check=True)


def check_cross_targets():
    with tempfile.TemporaryDirectory(prefix='fire-cross-') as td:
        d = Path(td)
        source = d / 'copy.fire'
        source.write_text(COPY_SLICE_FIRE)
        for tgt in ('linux-x64', 'linux-arm64', 'windows-x64', 'macos-x64', 'windows-arm64'):
            expected = compile_lib(COPY_SLICE_FIRE, 'cross_copy', d / f'copy_{tgt}.o', '--lib', tgt)
            compile_lib(WORD_ACCEPT_FIRE, 'cross_accept', d / f'acc_{tgt}.o', '--lib', tgt)
            # A library build produces an object, even on Windows targets.
            out = d / f'cli_{tgt}.obj'
            subprocess.run([str(ROOT / 'firec'), 'build', str(source), '--target', tgt,
                            '--lib', 'cross_copy', '-o', str(out)], check=True, capture_output=True)
            assert out.is_file(), f'{tgt}: --lib ignored the requested output path {out}'
            assert out.read_bytes() == expected, f'{tgt}: --lib differs from direct compiler output'


def main():
    check_negative_proofs()
    check_runtime_and_kernels()
    if platform.system() == 'Darwin' and platform.machine() == 'arm64':
        rosetta = subprocess.run(['arch', '-x86_64', '/usr/bin/true'], capture_output=True).returncode == 0
        check_runtime_and_kernels(arch_target='macos-x64', use_rosetta=rosetta)
    check_cli_and_zig_bindings()
    check_cross_targets()
    print('PASS: checked Words/MutWords slices, Z3 proofs, runtime ABI defenses, checked NEON kernels, zig-lib bindings, and cross targets verified')


if __name__ == '__main__':
    main()
