#!/usr/bin/env python3
"""Verify checked Fire Bytes, MutBytes, AtomicWords types, Z3 proofs,
--lib ABI defenses (bounds, wrap, alignment, disjointness), and
8-thread AtomicWords contention on macOS arm64, Rosetta x86-64, and Linux targets.
"""
import argparse
from pathlib import Path
import platform
import re
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FIREC = ROOT / '.fire-build/firec'

COPY_BYTES_FIRE = '''
partial def copyLoop(src: Bytes, dst: MutBytes, i: u64, n: u64) : u64 :=
  if i >= n || i >= byteLen(src) || i >= byteLen(dst) then i else
  let v := byteGet(src, i);
  let w := byteSet(dst, i, v + 256);
  copyLoop(src, dst, i + 1, n)

partial def main(src: Bytes, dst: MutBytes, n: u64) : u64
  requires n <= byteLen(src)
  requires n <= byteLen(dst)
:= copyLoop(src, dst, 0, n)
'''

MUT_READ_FIRE = '''
def readCheck(src: Bytes, m: MutBytes) : u64
  requires byteLen(src) > 0
  requires byteLen(m) > 0
:=
  let b := byteGet(src, 0);
  let ok := if b <= 255 then byteGet(m, 0) + (255 - b) else 0;
  ok

partial def main(src: Bytes, m: MutBytes) : u64
  requires byteLen(src) > 0
  requires byteLen(m) > 0
:= readCheck(src, m)
'''

ATOMIC_SUM_FIRE = '''
partial def bumpAll(a: AtomicWords, s: Bytes, w: Words, iter: u64) : u64 uses [Atomic]
  requires atomicLen(a) >= 11
  requires byteLen(s) > 0
  requires iter <= 100000
:=
  let prevAdd := atomicAdd(a, 0, byteGet(s, 0));
  let prevSub := atomicSub(a, 1, 1);
  let prevMax := atomicMax(a, 2, iter);
  let prevMin := atomicMin(a, 3, iter + 1);
  let prevOr  := atomicOr(a, 4, 1);
  let prevAnd := atomicAnd(a, 5, 15);
  let prevXor := atomicXor(a, 6, 3);
  let oldSwap := atomicSwap(a, 7, (prevAdd % 1000000) + (wordLen(w) % 1000000));
  let prevCas := atomicCas(a, 8, iter, iter + 10);
  let st := atomicStore(a, 9, prevCas);
  (atomicLoad(a, 10) % 1000000) + atomicLen(a) + (st - st) + (prevSub % 2) + (prevMax % 2) + (prevMin % 2) + (prevOr % 2) + (prevAnd % 2) + (prevXor % 2) + (oldSwap % 2)

partial def main(a: AtomicWords, b: AtomicWords, s: Bytes, w: Words, n: u64) : u64 uses [Atomic]
  requires atomicLen(a) >= 11
  requires atomicLen(b) >= 1
  requires byteLen(s) > 0
  requires n <= 100000
:=
  if n = 0 then atomicLoad(a, 0) else
  let x := bumpAll(a, s, w, n);
  let y := atomicAdd(b, 0, 1);
  (x % 1000000) + (y % 1000000)
'''

ATOMIC_ALIAS_FIRE = '''
partial def main(a: AtomicWords, b: AtomicWords) : u64 uses [Atomic]
  requires atomicLen(a) > 0
:=
  let prev := atomicAdd(a, 0, 1);
  if atomicLen(b) = 0 then (prev % 1000000)
  else (atomicAdd(b, 0, 2) % 1000000) + (prev % 1000000)
'''

NEGATIVE = [
    ('oob_byte_get',
     'def main(b: Bytes) : u64 := byteGet(b, 0)',
     'cannot prove byte slice index < length'),
    ('off_by_one_byte_get',
     'def main(b: Bytes, i: u64) : u64 requires i <= byteLen(b) := byteGet(b, i)',
     'cannot prove byte slice index < length'),
    ('oob_byte_set',
     'def main(dst: MutBytes, i: u64) : u64 := byteSet(dst, i, 7)',
     'cannot prove byte slice index < length'),
    ('byte_set_on_ro',
     'def main(b: Bytes) : u64 requires byteLen(b) > 0 := byteSet(b, 0, 1)',
     'byteSet requires MutBytes'),
    ('mut_byte_get_opacity',
     'def main(m: MutBytes) : u64 requires byteLen(m) > 0 := byteGet(m, 0) - byteGet(m, 0)',
     'cannot prove subtraction stays nonnegative'),
    ('mut_helper_opacity',
     'def peek(m: MutBytes) : u64 requires byteLen(m) > 0 := byteGet(m, 0)\n'
     'def main(m: MutBytes) : u64 requires byteLen(m) > 0 := peek(m) - peek(m)',
     'cannot prove subtraction stays nonnegative'),
    ('byte_set_in_req',
     'def main(m: MutBytes) : u64 requires byteLen(m) > 0 && byteSet(m, 0, 1) = 1 := 0',
     'byteSet cannot be used in contracts or theorems'),
    ('mut_get_in_req',
     'def main(m: MutBytes) : u64 requires byteLen(m) > 0 && byteGet(m, 0) = 1 := 0',
     'byteGet on MutBytes cannot be used in contracts or theorems'),
    ('alias_let_mut_bytes',
     'def main(m: MutBytes) : u64 := let x := m; byteLen(x)',
     'cannot alias a MutBytes slice in let'),
    ('alias_call_mut_bytes',
     'def take2(a: MutBytes, b: MutBytes) : u64 := byteLen(a) + byteLen(b)\n'
     'def main(m: MutBytes) : u64 := take2(m, m)',
     'cannot pass the same MutBytes slice more than once in a call'),
    ('return_bytes',
     'def main(b: Bytes) : Bytes := b',
     'a borrowed slice or View cannot escape its scope'),
    ('return_mut_bytes',
     'def main(m: MutBytes) : MutBytes := m',
     'a borrowed slice or View cannot escape its scope'),
    ('return_atomic_words',
     'def main(a: AtomicWords) : AtomicWords := a',
     'a borrowed slice or View cannot escape its scope'),
    ('atomic_words_no_cap',
     'partial def main(a: AtomicWords) : u64 requires atomicLen(a) > 0 := atomicLoad(a, 0)',
     'atomic operations require uses [Atomic]'),
    ('atomic_words_oob',
     'partial def main(a: AtomicWords) : u64 uses [Atomic] requires atomicLen(a) = 4 := atomicAdd(a, 4, 1)',
     'cannot prove atomic index < len(counters)'),
    ('atomic_words_opaque',
     'partial def main(a: AtomicWords) : u64 uses [Atomic] requires atomicLen(a) > 0 := atomicLoad(a, 0) - atomicLoad(a, 0)',
     'cannot prove subtraction stays nonnegative'),
    ('lib_disk_cap_reject',
     'def main(b: Bytes) : u64 uses [Disk.Read] := byteLen(b)',
     'library entry may use at most [Atomic]'),
]

C_HARNESS = r'''
#include <assert.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef struct { uint64_t value; uint64_t ok; } FireResult;
typedef struct { const uint8_t *ptr; uint64_t len; } Bytes;
typedef struct { uint8_t *ptr; uint64_t len; } MutBytes;
typedef struct { const uint32_t *ptr; uint64_t len; } Words;
typedef struct { uint64_t *ptr; uint64_t len; } AtomicWords;

extern FireResult c_copy(const Bytes *src, MutBytes *dst, uint64_t n);
extern FireResult c_mut_read(const Bytes *src, MutBytes *m);
extern FireResult c_atomic_sum(AtomicWords *a, AtomicWords *b, const Bytes *s, const Words *w, uint64_t n);
extern FireResult c_atomic_alias(AtomicWords *a, AtomicWords *b);

typedef struct {
    uint64_t *buf;
    uint64_t iters;
} WorkerCtx;

static void *worker_fn(void *arg) {
    WorkerCtx *ctx = (WorkerCtx *)arg;
    AtomicWords aw = { ctx->buf, 11 };
    for (uint64_t i = 0; i < ctx->iters; i++) {
        Bytes s = { (const uint8_t *)"\x01", 1 };
        uint32_t w0 = 0;
        Words w = { &w0, 1 };
        FireResult r = c_atomic_sum(&aw, &aw, &s, &w, (i % 100) + 1);
        assert(r.ok == 1);
    }
    return NULL;
}

int main(void) {
    uint8_t src_buf[16];
    uint8_t dst_buf[16];
    for (int i = 0; i < 16; i++) { src_buf[i] = (uint8_t)(200 + i); dst_buf[i] = 0; }
    Bytes s_ok = { src_buf, 16 };
    MutBytes d_ok = { dst_buf, 16 };
    FireResult r = c_copy(&s_ok, &d_ok, 16);
    assert(r.ok == 1 && r.value == 16);
    for (int i = 0; i < 16; i++) assert(dst_buf[i] == (uint8_t)((200 + i + 256) & 255));

    /* NULL / empty / len>2^44 / wrap / overlap defenses */
    assert(c_copy(NULL, &d_ok, 0).ok == 0);
    assert(c_copy(&s_ok, NULL, 0).ok == 0);
    Bytes s_null_nz = { NULL, 1 };
    assert(c_copy(&s_null_nz, &d_ok, 0).ok == 0);
    Bytes s_empty = { NULL, 0 };
    MutBytes d_empty = { NULL, 0 };
    assert(c_copy(&s_empty, &d_empty, 0).ok == 1);
    Bytes s_huge = { src_buf, ((uint64_t)1 << 44) + 1 };
    assert(c_copy(&s_huge, &d_ok, 0).ok == 0);
    Bytes s_wrap = { (const uint8_t *)(uintptr_t)(-4ULL), 8 };
    assert(c_copy(&s_wrap, &d_ok, 0).ok == 0);

    /* MutBytes aliasing Bytes / MutBytes rejected */
    MutBytes d_overlap = { src_buf + 4, 8 };
    assert(c_copy(&s_ok, &d_overlap, 0).ok == 0);
    Bytes s_adj = { src_buf, 8 };
    MutBytes d_adj = { src_buf + 8, 8 };
    assert(c_copy(&s_adj, &d_adj, 8).ok == 1);

    /* Byte value truncation (255 - b + byteGet(m, 0)) */
    r = c_mut_read(&s_ok, &d_ok);
    assert(r.ok == 1 && r.value == (uint64_t)dst_buf[0] + (255 - src_buf[0]));

    /* AtomicWords guards: alignment + non-overlapping with non-atomic slices + aliasing another AtomicWords OK */
    _Alignas(8) uint64_t aw_raw[20];
    memset(aw_raw, 0, sizeof(aw_raw));
    AtomicWords aw_unaligned = { (uint64_t *)((uint8_t *)aw_raw + 1), 4 };
    Bytes s_1 = { src_buf, 1 };
    uint32_t w_ok_data[2] = { 1, 2 };
    Words w_ok = { w_ok_data, 2 };
    AtomicWords aw_ok = { aw_raw, 11 };
    assert(c_atomic_sum(&aw_unaligned, &aw_ok, &s_1, &w_ok, 0).ok == 0);
    AtomicWords aw_unaligned_empty = { (uint64_t *)((uint8_t *)aw_raw + 1), 0 };
    assert(c_atomic_alias(&aw_ok, &aw_unaligned_empty).ok == 1);
    assert(aw_raw[0] == 1);

    /* AtomicWords overlapping Bytes or Words MUST be rejected */
    Bytes s_overlap_aw = { (const uint8_t *)aw_raw, 4 };
    assert(c_atomic_sum(&aw_ok, &aw_ok, &s_overlap_aw, &w_ok, 0).ok == 0);
    Words w_overlap_aw = { (const uint32_t *)(aw_raw + 2), 2 };
    assert(c_atomic_sum(&aw_ok, &aw_ok, &s_1, &w_overlap_aw, 0).ok == 0);

    /* AtomicWords aliasing another AtomicWords MUST be ALLOWED (all ops are seq-cst atomics) */
    assert(c_atomic_alias(&aw_ok, &aw_ok).ok == 1);
    assert(aw_raw[0] == 4);

    /* 8-thread contention over all AtomicWords ops */
    memset(aw_raw, 0, sizeof(aw_raw));
    aw_raw[1] = 100000;
    aw_raw[3] = 100000;
    aw_raw[5] = 0xffffffffULL;
    WorkerCtx ctx = { aw_raw, 5000 };
    pthread_t th[8];
    for (int i = 0; i < 8; i++) assert(pthread_create(&th[i], NULL, worker_fn, &ctx) == 0);
    for (int i = 0; i < 8; i++) assert(pthread_join(th[i], NULL) == 0);
    assert(aw_raw[0] == 8 * 5000 * 2);
    assert(aw_raw[1] == 100000 - 8 * 5000);
    assert(aw_raw[2] == 100);
    assert(aw_raw[3] == 2);
    assert(aw_raw[4] == 1);
    assert(aw_raw[5] == 15);
    assert(aw_raw[6] == 0);
    puts("OK");
    return 0;
}
'''


def compile_lib(work, name, src, sym, target=None):
    cmd = [str(FIREC)]
    if target:
        cmd.append(f'--{target}')
    cmd += ['--lib', sym]
    res = subprocess.run(cmd, input=src.encode(), capture_output=True)
    if res.returncode != 0:
        raise AssertionError(f'{name} failed: {res.stderr.decode().strip()}')
    obj = work / f'{name}.o'
    obj.write_bytes(res.stdout)
    return obj


def check_negative():
    for name, src, msg in NEGATIVE:
        res = subprocess.run([str(FIREC), '--lib', 'bad_sym'], input=src, capture_output=True, text=True)
        if res.returncode == 0:
            raise AssertionError(f'{name}: expected rejection containing {msg!r}')
        if msg not in res.stderr:
            raise AssertionError(f'{name}: expected {msg!r}, got {res.stderr.strip()!r}')


def build_and_run_c_suite(work, target, cc_cmd, run_prefix=()):
    c_path = work / 'harness.c'
    c_path.write_text(C_HARNESS)
    objs = [
        compile_lib(work, f'copy-{target}', COPY_BYTES_FIRE, 'c_copy', None if target == 'host' else target),
        compile_lib(work, f'mut-{target}', MUT_READ_FIRE, 'c_mut_read', None if target == 'host' else target),
        compile_lib(work, f'atom-{target}', ATOMIC_SUM_FIRE, 'c_atomic_sum', None if target == 'host' else target),
        compile_lib(work, f'alias-{target}', ATOMIC_ALIAS_FIRE, 'c_atomic_alias', None if target == 'host' else target),
    ]
    exe = work / f'harness-{target}'
    subprocess.run([*cc_cmd, str(c_path), *(str(o) for o in objs), '-o', str(exe)], check=True)
    if run_prefix is not None:
        out = subprocess.check_output([*run_prefix, str(exe)], text=True).strip()
        assert out == 'OK', f'{target} unexpected output: {out!r}'
    return objs, exe


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--emit-x64-bin', type=Path, help='also build a static linux-x64 test binary at this path')
    args = ap.parse_args()

    check_negative()
    (ROOT / '.fire-build').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / '.fire-build', prefix='fire-bytes-atom-') as td:
        work = Path(td)
        host_objs, _ = build_and_run_c_suite(work, 'host', ['cc', '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', '-pthread'])

        if not shutil.which('zig'):
            print('SKIP: zig not installed; skipping cross-target suites (negative + harness-host passed)')
            return

        # Cross-check Linux x86-64 disassembly
        x64_objs, x64_exe = build_and_run_c_suite(
            work, 'linux-x64',
            ['zig', 'cc', '-target', 'x86_64-linux-musl', '-std=c11', '-O2', '-static', '-pthread'],
            run_prefix=None,
        )
        if args.emit_x64_bin:
            args.emit_x64_bin.parent.mkdir(parents=True, exist_ok=True)
            args.emit_x64_bin.write_bytes(x64_exe.read_bytes())
            args.emit_x64_bin.chmod(0o755)
        dis_x64 = subprocess.check_output(['objdump', '-d', '-M', 'intel', str(x64_objs[2])], text=True)
        assert 'movzx' in dis_x64, 'expected movzx for byteGet on x86-64'
        assert 'lock' in dis_x64 and 'xchg' in dis_x64, 'expected lock/xchg atomic ops on x86-64'

        # Cross-check Linux ARM64 disassembly
        arm64_objs, arm64_exe = build_and_run_c_suite(
            work, 'linux-arm64',
            ['zig', 'cc', '-target', 'aarch64-linux-musl', '-std=c11', '-O2', '-static', '-pthread'],
            run_prefix=None,
        )
        dis_arm64 = None
        if platform.machine() in ('arm64', 'aarch64'):
            dis_arm64 = subprocess.check_output(['objdump', '-d', str(arm64_objs[2])], text=True)
        else:
            for tool in ('objdump', 'aarch64-linux-gnu-objdump', 'llvm-objdump'):
                path = shutil.which(tool)
                if not path:
                    continue
                probe = subprocess.run([path, '-d', str(arm64_objs[2])], capture_output=True, text=True)
                if probe.returncode == 0:
                    dis_arm64 = probe.stdout
                    break
        if dis_arm64 is None:
            print('SKIP: no aarch64 disassembler installed; skipping linux-arm64 disassembly check')
        else:
            assert 'ldrb' in dis_arm64, 'expected ldrb for byteGet on linux-arm64'
            assert 'ldaxr' in dis_arm64 and 'stlxr' in dis_arm64, 'expected ldaxr/stlxr on linux-arm64'

        # Rosetta x86-64 execution check on macOS arm64
        rosetta = False
        if platform.system() == 'Darwin' and platform.machine() == 'arm64':
            if subprocess.run(['arch', '-x86_64', '/usr/bin/true'], capture_output=True).returncode == 0:
                build_and_run_c_suite(
                    work, 'macos-x64',
                    ['clang', '-arch', 'x86_64', '-std=c11', '-O2', '-pthread'],
                    run_prefix=('arch', '-x86_64'),
                )
                rosetta = True

        # Linux ARM64 Docker check if daemon available
        docker_arm64 = False
        if shutil.which('docker') and subprocess.run(['docker', 'image', 'inspect', 'fire-metal-run:arm64'], capture_output=True).returncode == 0:
            out = subprocess.check_output(
                ['docker', 'run', '--rm', '--platform', 'linux/arm64', '-v', f'{work}:/w',
                 'fire-metal-run:arm64', '/w/harness-linux-arm64'],
                text=True,
            ).strip()
            assert out == 'OK', out
            docker_arm64 = True

    extras = []
    if rosetta:
        extras.append('macos-x64 Rosetta')
    if docker_arm64:
        extras.append('linux-arm64 Docker')
    print('PASS: checked Bytes/MutBytes/AtomicWords proofs, --lib ABI defenses, 8-thread contention'
          + (f" ({', '.join(extras)})" if extras else ''))


if __name__ == '__main__':
    main()
