#!/usr/bin/env python3
"""Differential, mutation, and cross-target regression checks for Round 2 regloop fixes.

Covers:
  1. Nested Bit.or(Bit.shl(s, 32), Bit.and(e, 4294967295)) inside an 8-arg register loop
     (regression for x86-64 cell(259) single-slot %r13 clobber).
  2. loop_swap (if x = 0 then y else main(0, x)) returning x when x != 0 and y when x = 0
     (regression for x86-64 xlTR jump-threading exit arm skipping x := 0; enforces timeout).
  3. 4-slice fused register loop with nBytes precondition and zero byteLen reads on
     offsets/parent/queue in the body (verifies exact parity + zero stack frame and
     4 pinned slice pointers under --require-regloop).
  4. Preheader invariant-guard peeling (if byteLen(a) < 8 || byteLen(b) < 8 then 0 else ...)
     over boundary lengths 0..15 and 16..64.
  5. Compound && guard inside a register loop (all branch-boundary combinations).
  6. ARM64/x64 fill64 using Bit.sub(endOff, off) < 8 (odd/even lengths, 23..65 32B/16B/8B
     boundaries, unaligned offsets, canary guard bytes; asserts NEON vector fill under
     --require-regloop and 32B unrolled SSE2 fill64 under --require-r4).
  7. Round 4 regressions (always differentially executed; disassembly strictly gated by
     --require-r4):
       - sib_scale8_shl: direct & let-bound Bit.shl(i, 3) byteGet64/byteSet64 addressing
       - sc_or_guard: short-circuit || with bounds guard (tested with {NULL, 0}!)
       - inline_expand: unpacked 8-arg 4-slice bfsOuterLoop + expandNeighbors
       - inline_live_outer: inner mutated param initialized from a live outer register
       - inline_early_ret: inner helper with early return must NOT exit outer loop
  8. Loop guard soundness (GUARD_KERNELS): a guard on anything an iteration changes stays in
     the loop, hops between state arms keep the arm's guards, stores and exit values, and
     packed or let-addressed loads and stores hit the right bytes. Expected results are worked
     out by hand, slices end at a guard page, and the accumulator guard must be present in
     every emitted loop of all 6 targets. Executes on Darwin and on Linux (ARM64 under
     qemu-aarch64 when an x86-64 host has it).

Cross-target object validation covers all 6 targets:
  macos-arm64, linux-arm64, windows-arm64, macos-x64, linux-x64, windows-x64.
Native differential execution + mutation checks run on every target this host can execute:
    macos-arm64 and macos-x64 (Rosetta 2) on a Mac, linux-x64 and linux-arm64 (qemu) on Linux.
Wrong results, timeouts, or invalid objects ALWAYS fail loudly even without --require-regloop.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import platform
import re
import shutil
import struct
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_FIREC = ROOT / '.fire-build' / 'firec'

TARGETS = (
    'macos-arm64',
    'linux-arm64',
    'windows-arm64',
    'macos-x64',
    'linux-x64',
    'windows-x64',
)
X64_TARGETS = ('macos-x64', 'linux-x64', 'windows-x64')
ARM64_TARGETS = ('macos-arm64', 'linux-arm64', 'windows-arm64')

SYS_KERNELS = {
    'loop_swap': '''
partial def main(x: u64, y: u64) : u64 :=
  if x = 0 then y else main(0, x)
''',
}

LIB_KERNELS = {
    'nested_or8': '''
partial def main(a: u64, b: u64, c: u64, d: u64, s: u64, e: u64, n: u64, acc: u64) : u64 :=
  if n = 0 then acc else
  let p := Bit.or(Bit.shl(s, 32), Bit.and(e, 4294967295));
  let s1 := Bit.and(Bit.add(s, a), 4294967295);
  let e1 := Bit.and(Bit.add(e, Bit.add(b, Bit.xor(c, d))), 4294967295);
  main(a, b, c, d, s1, e1, Bit.sub(n, 1), Bit.xor(acc, p))
''',
    'nested_or8_mut': '''
partial def main(a: u64, b: u64, c: u64, d: u64, s: u64, e: u64, n: u64, acc: u64) : u64 :=
  if n = 0 then acc else
  let p := Bit.and(e, 4294967295);
  let s1 := Bit.and(Bit.add(s, a), 4294967295);
  let e1 := Bit.and(Bit.add(e, Bit.add(b, Bit.xor(c, d))), 4294967295);
  main(a, b, c, d, s1, e1, Bit.sub(n, 1), Bit.xor(acc, p))
''',
    'bfs4slice': '''
partial def main(
  adj: Bytes, offsets: Bytes,
  parent: MutBytes, queue: MutBytes,
  nBytes: u64, ht: u64, er: u64, uGoal: u64
) : u64
  requires nBytes >= 8 && nBytes <= 4294967288 && byteLen(parent) = nBytes && byteLen(queue) = nBytes && byteLen(offsets) = nBytes + 8 && byteLen(adj) >= 8
:=
  let ei := Bit.shr(er, 32);
  let eend := Bit.and(er, 4294967295);
  let head := Bit.shr(ht, 32);
  let tail := Bit.and(ht, 4294967295);
  let u := Bit.shr(uGoal, 32);
  let goal := Bit.and(uGoal, 4294967295);
  if ei < eend then
    if ei > Bit.sub(byteLen(adj), 8) then 0 else
    let v := byteGet64(adj, ei);
    let vOff := Bit.shl(v, 3);
    let er1 := Bit.or(Bit.shl(Bit.add(ei, 8), 32), eend);
    if v <= 536870911 && vOff <= Bit.sub(nBytes, 8) && byteGet64(parent, vOff) = 18446744073709551615 && tail <= Bit.sub(nBytes, 8) then
      let _wp := byteSet64(parent, vOff, u);
      let _wq := byteSet64(queue, tail, v);
      let ht1 := Bit.or(Bit.shl(head, 32), Bit.and(Bit.add(tail, 8), 4294967295));
      main(adj, offsets, parent, queue, nBytes, ht1, er1, uGoal)
    else
      main(adj, offsets, parent, queue, nBytes, ht, er1, uGoal)
  else
    if head >= tail || head > Bit.sub(nBytes, 8) then 0 else
    let nu := byteGet64(queue, head);
    if nu = goal then 1 else
    let nuOff := Bit.shl(nu, 3);
    if nu > 536870911 || nuOff > Bit.sub(nBytes, 8) then 0 else
    let s := Bit.shl(byteGet64(offsets, nuOff), 3);
    let e := Bit.shl(byteGet64(offsets, Bit.add(nuOff, 8)), 3);
    let ht1 := Bit.or(Bit.shl(Bit.add(head, 8), 32), tail);
    let er1 := Bit.or(Bit.shl(s, 32), Bit.and(e, 4294967295));
    let uGoal1 := Bit.or(Bit.shl(nu, 32), goal);
    main(adj, offsets, parent, queue, nBytes, ht1, er1, uGoal1)
''',
    'peel_guard': '''
partial def main(a: Bytes, b: Bytes, i: u64, n: u64, acc: u64) : u64 :=
  if byteLen(a) < 8 || byteLen(b) < 8 then 0 else
  if i >= n || i >= byteLen(a) || i >= byteLen(b) then acc else
  let x := byteGet(a, i);
  let y := byteGet(b, i);
  main(a, b, Bit.add(i, 1), n, Bit.add(acc, Bit.xor(x, y)))
''',
    'and_guard': '''
partial def main(i: u64, limA: u64, limB: u64, limC: u64, acc: u64) : u64 :=
  if i < limA && i < limB && i < limC then
    main(Bit.add(i, 1), limA, limB, limC, Bit.add(acc, Bit.add(i, 1)))
  else
    acc
''',
    'and_guard_mut': '''
partial def main(i: u64, limA: u64, limB: u64, limC: u64, acc: u64) : u64 :=
  if i < limA && i < limB then
    main(Bit.add(i, 1), limA, limB, limC, Bit.add(acc, Bit.add(i, 1)))
  else
    acc
''',
    'fill64_bitsub': '''
partial def main(b: MutBytes, off: u64, endOff: u64) : u64
  requires endOff <= byteLen(b)
:=
  if off >= endOff || Bit.sub(endOff, off) < 8 then 0 else
  let _w := byteSet64(b, off, 18446744073709551615);
  main(b, Bit.add(off, 8), endOff)
''',
    'sib_scale8_shl': '''
partial def main(a: Bytes, b: MutBytes, i: u64, n: u64, acc: u64) : u64
  requires n <= 536870911 && byteLen(a) = n * 8 && byteLen(b) = n * 8
:=
  if i >= n then acc else
  let v := byteGet64(a, Bit.shl(i, 3));
  let off := Bit.shl(i, 3);
  let _w := byteSet64(b, off, Bit.add(v, 1));
  main(a, b, Bit.add(i, 1), n, Bit.add(acc, v))
''',
    'sc_or_guard': '''
partial def main(a: Bytes, i: u64, n: u64, target: u64) : u64
  requires n <= 536870911 && byteLen(a) = n * 8
:=
  if i >= n || byteGet64(a, Bit.shl(i, 3)) = target then i
  else main(a, Bit.add(i, 1), n, target)
''',
    'inline_expand': '''
partial def expandNeighbors(
  adj: Bytes, parent: MutBytes, queue: MutBytes,
  count: u64, u: u64, ei: u64, eend: u64, tail: u64
) : u64
  requires count >= 1 && count <= 536870911 && byteLen(parent) = count * 8 && byteLen(queue) = count * 8 && byteLen(adj) >= 8 && byteLen(adj) <= 4294967288 && eend <= Bit.shr(byteLen(adj), 3)
:=
  if ei >= eend then tail else
  let v := byteGet64(adj, Bit.shl(ei, 3));
  if v >= count then
    expandNeighbors(adj, parent, queue, count, u, Bit.add(ei, 1), eend, tail)
  else if byteGet64(parent, Bit.shl(v, 3)) != 18446744073709551615 then
    expandNeighbors(adj, parent, queue, count, u, Bit.add(ei, 1), eend, tail)
  else if tail >= count then
    expandNeighbors(adj, parent, queue, count, u, Bit.add(ei, 1), eend, tail)
  else
    let _wp := byteSet64(parent, Bit.shl(v, 3), u);
    let _wq := byteSet64(queue, Bit.shl(tail, 3), v);
    expandNeighbors(adj, parent, queue, count, u, Bit.add(ei, 1), eend, Bit.add(tail, 1))

partial def main(
  adj: Bytes, offsets: Bytes, parent: MutBytes, queue: MutBytes,
  count: u64, goal: u64, head: u64, tail: u64
) : u64
  requires count >= 1 && count <= 536870911 && byteLen(parent) = count * 8 && byteLen(queue) = count * 8 && byteLen(offsets) = count * 8 + 8 && byteLen(adj) >= 8 && byteLen(adj) <= 4294967288
:=
  if head >= tail || head >= count then 0 else
  let u := byteGet64(queue, Bit.shl(head, 3));
  if u = goal then 1 else
  if u >= count then 0 else
  let uOff := Bit.shl(u, 3);
  let s := byteGet64(offsets, uOff);
  let e := byteGet64(offsets, Bit.add(uOff, 8));
  if s > e || e > Bit.shr(byteLen(adj), 3) then 0 else
  let tail1 := expandNeighbors(adj, parent, queue, count, u, s, e, tail);
  main(adj, offsets, parent, queue, count, goal, Bit.add(head, 1), tail1)
''',
    'inline_expand_4u': '''
partial def expandNeighbors4u(
  adj: Bytes, parent: MutBytes, queue: MutBytes,
  count: u64, u: u64, ei: u64, eend: u64, tail: u64
) : u64
  requires count >= 1 && count <= 536870911 && byteLen(parent) = count * 8 && byteLen(queue) = count * 8 && byteLen(adj) = 160 && eend <= 20
:=
  if ei >= eend then tail else
  let v := byteGet64(adj, Bit.shl(ei, 3));
  if v >= count then expandNeighbors4u(adj, parent, queue, count, u, Bit.add(ei, 1), eend, tail)
  else if byteGet64(parent, Bit.shl(v, 3)) != 18446744073709551615 then expandNeighbors4u(adj, parent, queue, count, u, Bit.add(ei, 1), eend, tail)
  else if tail >= count then expandNeighbors4u(adj, parent, queue, count, u, Bit.add(ei, 1), eend, tail)
  else
    let _wp := byteSet64(parent, Bit.shl(v, 3), u);
    let _wq := byteSet64(queue, Bit.shl(tail, 3), v);
    expandNeighbors4u(adj, parent, queue, count, u, Bit.add(ei, 1), eend, Bit.add(tail, 1))

partial def main(
  adj: Bytes, offsets: Bytes, parent: MutBytes, queue: MutBytes,
  count: u64, goal: u64, head: u64, tail: u64
) : u64
  requires count >= 1 && count <= 536870911 && byteLen(parent) = count * 8 && byteLen(queue) = count * 8 && byteLen(offsets) = count * 8 + 8 && byteLen(adj) = 160
:=
  if head >= tail || head >= count then 0 else
  let u := byteGet64(queue, Bit.shl(head, 3));
  if u = goal then 1 else
  if u >= count then 0 else
  let uOff := Bit.shl(u, 3);
  let s := byteGet64(offsets, uOff);
  let e := byteGet64(offsets, Bit.add(uOff, 8));
  if s > e || e > 20 then 0 else
  let tail1 := expandNeighbors4u(adj, parent, queue, count, u, s, e, tail);
  main(adj, offsets, parent, queue, count, goal, Bit.add(head, 1), tail1)
''',
    'inline_live_outer': '''
partial def innerMutSum(arr: Bytes, lim: u64, idx: u64, cur: u64) : u64
  requires lim <= 536870911 && byteLen(arr) = lim * 8
:=
  if idx >= lim then cur else
  let v := byteGet64(arr, Bit.shl(idx, 3));
  innerMutSum(arr, lim, Bit.add(idx, 1), Bit.add(cur, v))

partial def main(arr: Bytes, lim: u64, outerI: u64, liveKeep: u64, acc: u64) : u64
  requires lim <= 536870911 && byteLen(arr) = lim * 8
:=
  if outerI = 0 then acc else
  let y := innerMutSum(arr, lim, 0, liveKeep);
  main(arr, lim, Bit.sub(outerI, 1), liveKeep, Bit.add(acc, Bit.xor(y, liveKeep)))
''',
    'inline_early_ret': '''
partial def innerEarly(arr: Bytes, lim: u64, idx: u64, sum: u64) : u64
  requires lim <= 536870911 && byteLen(arr) = lim * 8
:=
  if idx >= lim then sum else
  let v := byteGet64(arr, Bit.shl(idx, 3));
  if v = 777 then 999 else
  innerEarly(arr, lim, Bit.add(idx, 1), Bit.add(sum, v))

partial def main(arr: Bytes, lim: u64, outerI: u64, acc: u64) : u64
  requires lim <= 536870911 && byteLen(arr) = lim * 8
:=
  if outerI = 0 then acc else
  let y := innerEarly(arr, lim, 0, 0);
  main(arr, lim, Bit.sub(outerI, 1), Bit.add(acc, y))
''',
    'cold_exit_inv': '''
partial def main(a: Bytes, i: u64, n: u64, acc: u64) : u64
  requires n <= 536870911 && byteLen(a) = n * 8
:=
  if i >= n then Bit.add(acc, 7) else
  let v := byteGet64(a, Bit.shl(i, 3));
  if v = 999 then Bit.add(i, 100) else
  main(a, Bit.add(i, 1), n, Bit.add(acc, v))
''',
    'seq_dead_let14': '''
partial def main(a: Bytes, i: u64, n: u64, acc: u64) : u64
  requires n <= 536870911 && byteLen(a) = n * 8
:=
  if i >= n then acc else
  let x0 := byteGet64(a, Bit.shl(i, 3));
  let x1 := Bit.add(x0, 3);
  let x2 := Bit.xor(x1, 17);
  let x3 := Bit.add(x2, 5);
  let x4 := Bit.xor(x3, 41);
  let x5 := Bit.add(x4, 7);
  let x6 := Bit.xor(x5, 83);
  let x7 := Bit.add(x6, 11);
  let x8 := Bit.xor(x7, 131);
  let x9 := Bit.add(x8, 13);
  let x10 := Bit.xor(x9, 193);
  let x11 := Bit.add(x10, 17);
  let x12 := Bit.xor(x11, 251);
  let x13 := Bit.add(x12, 19);
  main(a, Bit.add(i, 1), n, Bit.add(acc, x13))
''',
    'val_if_store': '''
partial def main(parent: MutBytes, queue: MutBytes, vals: Bytes, count: u64, i: u64, tail: u64) : u64
  requires count >= 1 && count <= 536870911 && byteLen(parent) = count * 8 && byteLen(queue) = count * 8 && byteLen(vals) >= 8 && byteLen(vals) <= 4294967288
:=
  if i >= Bit.shr(byteLen(vals), 3) then tail else
  let v := byteGet64(vals, Bit.shl(i, 3));
  let t1 := if v < count && byteGet64(parent, Bit.shl(v, 3)) = 18446744073709551615 && tail < count then
    let _p := byteSet64(parent, Bit.shl(v, 3), i);
    let _q := byteSet64(queue, Bit.shl(tail, 3), v);
    Bit.add(tail, 1)
  else tail;
  main(parent, queue, vals, count, Bit.add(i, 1), t1)
''',
    'cmov_atom_if': '''
partial def main(a: Bytes, i: u64, n: u64, cur: u64) : u64
  requires n <= 536870911 && byteLen(a) = n * 8
:=
  if i >= n then cur else
  let v := byteGet64(a, Bit.shl(i, 3));
  let best := if v > cur then v else cur;
  main(a, Bit.add(i, 1), n, best)
''',
    'coal_chain3': '''
partial def main(
  parent: MutBytes, queue: MutBytes, rows: Bytes,
  count: u64, u: u64, tail: u64
) : u64
  requires count >= 1 && count <= 268435455 && byteLen(parent) = count * 8 && byteLen(queue) = count * 8 && byteLen(rows) = count * 32 && u < count
:=
  let rOff := Bit.shl(u, 5);
  let v0 := byteGet64(rows, rOff);
  let t1 := if v0 < count && byteGet64(parent, Bit.shl(v0, 3)) = 18446744073709551615 && tail < count then
    let _p0 := byteSet64(parent, Bit.shl(v0, 3), u);
    let _q0 := byteSet64(queue, Bit.shl(tail, 3), v0);
    Bit.add(tail, 1)
  else tail;
  let v1 := byteGet64(rows, Bit.add(rOff, 8));
  let t2 := if v1 < count && byteGet64(parent, Bit.shl(v1, 3)) = 18446744073709551615 && t1 < count then
    let _p1 := byteSet64(parent, Bit.shl(v1, 3), u);
    let _q1 := byteSet64(queue, Bit.shl(t1, 3), v1);
    Bit.add(t1, 1)
  else t1;
  let v2 := byteGet64(rows, Bit.add(rOff, 16));
  let t3 := if v2 < count && byteGet64(parent, Bit.shl(v2, 3)) = 18446744073709551615 && t2 < count then
    let _p2 := byteSet64(parent, Bit.shl(v2, 3), u);
    let _q2 := byteSet64(queue, Bit.shl(t2, 3), v2);
    Bit.add(t2, 1)
  else t2;
  let next := Bit.add(u, 1);
  if next >= count then t3 else main(parent, queue, rows, count, next, t3)
''',
    'coal_prelude_read': '''
partial def main(a: Bytes, i: u64, n: u64, cur: u64) : u64
  requires n <= 536870911 && byteLen(a) = n * 8
:=
  if i >= n then cur else
  let v := byteGet64(a, Bit.shl(i, 3));
  let next := if v > cur then
    let p := Bit.add(cur, 5);
    let q := Bit.mul(p, 2);
    Bit.add(q, Bit.xor(v, cur))
  else cur;
  main(a, Bit.add(i, 1), n, next)
''',
    'coal_live_sibling': '''
partial def main(a: Bytes, i: u64, n: u64, cur: u64) : u64
  requires n <= 536870911 && byteLen(a) = n * 8
:=
  if i >= n then cur else
  let v := byteGet64(a, Bit.shl(i, 3));
  let y := if v > 10 then Bit.add(v, 99) else cur;
  let acc := Bit.add(y, cur);
  main(a, Bit.add(i, 1), n, Bit.xor(acc, v))
''',
    'outer_if_sib': '''
partial def main(a: Bytes, i: u64, n: u64, keep: u64, acc: u64) : u64
  requires n <= 536870911 && byteLen(a) = n * 8
:=
  if i >= n then Bit.add(acc, keep) else
  let v := byteGet64(a, Bit.shl(i, 3));
  let t1 := if v < 50 then
    let inner := if v > 10 then Bit.add(keep, v) else keep;
    Bit.add(inner, keep)
  else
    Bit.xor(keep, v);
  main(a, Bit.add(i, 1), n, keep, Bit.add(acc, t1))
''',
    'mem_cmp_imm_bounds': '''
partial def main(a: Bytes, i: u64, n: u64, acc: u64) : u64
  requires n <= 536870911 && byteLen(a) = n * 8
:=
  if i >= n then acc else
  let off := Bit.shl(i, 3);
  let b0 := if byteGet64(a, off) = 0 then 1 else 0;
  let b1 := if byteGet64(a, off) = 127 then 2 else 0;
  let b2 := if byteGet64(a, off) = 128 then 4 else 0;
  let b3 := if byteGet64(a, off) = 18446744073709551615 then 8 else 0;
  let b4 := if byteGet64(a, off) = 18446744073709551488 then 16 else 0;
  let b5 := if byteGet64(a, off) = 18446744073709551487 then 32 else 0;
  let m := Bit.or(Bit.or(b0, b1), Bit.or(Bit.or(b2, b3), Bit.or(b4, b5)));
  main(a, Bit.add(i, 1), n, Bit.add(acc, m))
''',
    'mem_cmp_sym_cf': '''
partial def main(a: Bytes, i: u64, n: u64, lim: u64) : u64
  requires n <= 536870911 && byteLen(a) = n * 8
:=
  if i >= n then 0 else
  if byteGet64(a, 0) < lim then 1 else main(a, Bit.add(i, 1), n, lim)
''',
    'mem_cmp_128': '''
partial def main(a: Bytes, i: u64, n: u64, hits: u64) : u64
  requires n <= 536870911 && byteLen(a) = n * 8
:=
  if i >= n then hits else
  let h := if byteGet64(a, Bit.shl(i, 3)) = 128 then Bit.add(hits, 1) else hits;
  main(a, Bit.add(i, 1), n, h)
''',
    'mem_cmp_sym_ops': '''
partial def main(a: Bytes, i: u64, n: u64, lim: u64) : u64
  requires n <= 536870911 && byteLen(a) = n * 8
:=
  if i >= n then 0 else
  let r0 := if byteGet64(a, 0) = lim then 1 else 0;
  let r1 := if byteGet64(a, 0) != lim then 2 else 0;
  let r2 := if byteGet64(a, 0) < lim then 4 else 0;
  let r3 := if byteGet64(a, 0) <= lim then 8 else 0;
  let r4 := if byteGet64(a, 0) > lim then 16 else 0;
  let r5 := if byteGet64(a, 0) >= lim then 32 else 0;
  let l0 := if lim = byteGet64(a, 0) then 64 else 0;
  let l1 := if lim != byteGet64(a, 0) then 128 else 0;
  let l2 := if lim < byteGet64(a, 0) then 256 else 0;
  let l3 := if lim <= byteGet64(a, 0) then 512 else 0;
  let l4 := if lim > byteGet64(a, 0) then 1024 else 0;
  let l5 := if lim >= byteGet64(a, 0) then 2048 else 0;
  let m1 := Bit.or(Bit.or(r0, r1), Bit.or(Bit.or(r2, r3), Bit.or(r4, r5)));
  let m2 := Bit.or(Bit.or(l0, l1), Bit.or(Bit.or(l2, l3), Bit.or(l4, l5)));
  Bit.or(m1, m2)
''',
    # The general path keeps parameters in callee-saved registers over calls. Seven arguments keep main on it.
    'framed_cs_multicall': '''
partial def mixRec(x: u64, y: u64, k: u64, p: u64, q: u64, r: u64, s: u64) : u64 :=
  if k = 0 then Bit.xor(x, Bit.add(Bit.sub(p, q), Bit.mul(r, s))) else
  mixRec(Bit.xor(Bit.add(x, Bit.mul(y, 13)), Bit.shr(x, 3)), Bit.add(y, 1), Bit.sub(k, 1), q, p, s, r)

partial def main(a: u64, b: u64, c: u64, d: u64) : u64 :=
  let r1 := mixRec(a, b, 2, c, d, a, b);
  let r2 := mixRec(c, d, 2, a, b, c, d);
  let r3 := mixRec(Bit.add(r1, a), Bit.add(r2, b), 2, r1, r2, c, d);
  Bit.add(Bit.xor(r3, c), d)
''',
    'framed_cs_selftail8': '''
partial def bump(x: u64, y: u64) : u64 :=
  Bit.xor(Bit.add(x, y), 9)

partial def main(
  a: u64, b: u64, c: u64, d: u64, e: u64, f: u64, g: u64, h: u64
) : u64 :=
  if h = 0 then
    Bit.add(Bit.add(Bit.add(a, Bit.shl(b, 1)), Bit.add(c, Bit.shl(d, 2))),
            Bit.add(Bit.add(e, Bit.shl(f, 3)), g))
  else
    let z := bump(a, e);
    main(b, c, d, e, f, g, Bit.xor(a, z), Bit.sub(h, 1))
''',
    'call8_sysv_win64': '''
partial def sum8(
  x0: u64, x1: u64, x2: u64, x3: u64, x4: u64, x5: u64, x6: u64, x7: u64
) : u64 :=
  Bit.add(
    Bit.add(Bit.add(x0, Bit.mul(x1, 2)), Bit.add(Bit.mul(x2, 3), Bit.mul(x3, 5))),
    Bit.add(Bit.add(Bit.mul(x4, 7), Bit.mul(x5, 11)), Bit.add(Bit.mul(x6, 13), Bit.mul(x7, 17)))
  )

partial def main(
  x0: u64, x1: u64, x2: u64, x3: u64, x4: u64, x5: u64, x6: u64, x7: u64
) : u64 :=
  let s1 := sum8(x0, x1, x2, x3, x4, x5, x6, x7);
  let s2 := sum8(x7, x6, x5, x4, x3, x2, x1, x0);
  let keep := Bit.add(Bit.xor(x0, x5), Bit.xor(x6, x7));
  Bit.add(Bit.add(s1, s2), keep)
''',
    'coal_add1_imm': '''
partial def main(a: Bytes, i: u64, n: u64, hits: u64) : u64
  requires n <= 536870911 && byteLen(a) = n * 8
:=
  if i >= n then hits else
  let h1 := if byteGet64(a, Bit.shl(i, 3)) != 0 then Bit.add(hits, 1) else hits;
  main(a, Bit.add(i, 1), n, h1)
''',
    'sib_r13_r14_nor12': '''
partial def main(k: u64, b: Bytes, i: u64, n: u64, step: u64, acc: u64) : u64
  requires n >= 4 && n <= 536870911 && byteLen(b) = n * 8
:=
  if i >= n then Bit.add(acc, k) else
  let t0 := Bit.add(k, i);
  let t1 := Bit.xor(t0, step);
  let t2 := Bit.add(t1, 7);
  let idx := Bit.and(t2, 3);
  let v := byteGet64(b, Bit.shl(idx, 3));
  let s := Bit.add(acc, Bit.add(v, Bit.add(t0, Bit.add(t1, t2))));
  main(k, b, Bit.add(i, 1), n, step, s)
''',
    'r8_scale8_alias_pr': '''
partial def main(
  offsets: Bytes, vals: Bytes, out: MutBytes,
  u: u64, n: u64, acc: u64
) : u64
  requires n >= 2 && n <= 268435455
    && byteLen(offsets) = n * 8 + 8
    && byteLen(vals) = n * 8
    && byteLen(out) = n * 8
:=
  if u >= n then acc else
  let uOff := Bit.shl(u, 3);
  let s := byteGet64(offsets, uOff);
  let e := byteGet64(offsets, Bit.add(uOff, 8));
  let d := Bit.add(s, 1);
  let v := byteGet64(vals, uOff);
  let _w := byteSet64(out, uOff, Bit.add(v, Bit.xor(e, d)));
  main(offsets, vals, out, d, n, Bit.add(acc, Bit.xor(s, e)))
''',
}

R7_BB_PROGRAMS = {
    'r7_bb_push': r'''
partial def pushCapLoop(b: ByteBuf, src: Bytes, i: u64, n: u64, stopAt: u64) : ByteBuf
  requires byteLen(src) <= 1048576
:=
  if byteLen(src) + 8 > byteBufCap(b) then b else
  if byteBufLen(b) > byteLen(src) || i >= n || i >= Bit.shr(byteLen(src), 3) then b else
  let v := byteGet64(src, Bit.shl(i, 3));
  let b1 := byteBufPush64(b, v);
  if v = stopAt then b1 else pushCapLoop(b1, src, Bit.add(i, 1), n, stopAt)

partial def main() : u64 :=
  let src := byteBufSet64(byteBufSet64(byteBufSet64(byteBufSet64(byteBuf(32), 0, 11), 1, 22), 2, 33), 3, 44);
  -- Early exit: stopAt = 22 pushes [11, 22] and must write back len = 16.
  let b0 := pushCapLoop(byteBufGrow(byteBuf(0), 0), byteBufBytes(src), 0, 4, 22);
  let _d0 := byteBufDrop(b0);
  let e0 := byteBuf(0);
  let e1 := if byteBufCap(e0) < 40 then byteBufGrow(e0, 40) else e0;
  let e2 := byteBufTrunc(e1, 0);
  let early := pushCapLoop(e2, byteBufBytes(src), 0, 4, 22);
  let okEarly := byteBufLen(early) = 16 && byteBufGet64(early, 0) = 11 && byteBufGet64(early, 1) = 22;
  let _de := byteBufDrop(early);
  -- Full capacity: pushes all 4 words [11, 22, 33, 44] to len = 32.
  let f0 := byteBufTrunc(byteBufGrow(byteBuf(0), 40), 0);
  let full := pushCapLoop(f0, byteBufBytes(src), 0, 4, 999);
  let okFull := byteBufLen(full) = 32 && byteBufGet64(full, 0) = 11 && byteBufGet64(full, 3) = 44;
  let _df := byteBufDrop(full);
  let _ds := byteBufDrop(src);
  if !okEarly then 1 else if !okFull then 2 else 0
''',
    'r7_bb_trunc': r'''
partial def truncLoop(b: ByteBuf, k: u64, stopLen: u64) : ByteBuf :=
  if byteBufLen(b) <= stopLen || byteBufLen(b) < 8 || k = 0 then b else
  let next := Bit.sub(byteBufLen(b), 8);
  let b1 := byteBufTrunc(b, next);
  truncLoop(b1, Bit.sub(k, 1), stopLen)

partial def main() : u64 :=
  let b := byteBufSet64(byteBufSet64(byteBufSet64(byteBufSet64(byteBuf(32), 0, 10), 1, 20), 2, 30), 3, 40);
  let b1 := truncLoop(b, 10, 16);
  let ok := byteBufLen(b1) = 16 && byteBufGet64(b1, 0) = 10 && byteBufGet64(b1, 1) = 20;
  let _d := byteBufDrop(b1);
  if ok then 0 else 1
''',
    'r7_bb_deg4': r'''
partial def bfsDegLoop(
  queue: ByteBuf, rows: Bytes, parent: MutBytes, adj: Bytes,
  goal: u64, head: u64, extra: u64
) : ByteBuf
  requires byteLen(parent) >= 8 && byteLen(parent) <= 2147483640
    && Bit.and(byteLen(parent), 7) = 0
    && byteLen(rows) = Bit.shl(byteLen(parent), 2)
    && byteLen(adj) >= 8 && byteLen(adj) <= 4294967288
:=
  if byteLen(parent) + 24 > byteBufCap(queue) then queue else
  if head >= Bit.shr(byteBufLen(queue), 3) || byteBufLen(queue) > byteLen(parent) then queue else
  let count := Bit.shr(byteLen(parent), 3);
  let u := byteBufGet64(queue, head);
  if u >= count then queue else
  if extra != 0 then
    let ei := Bit.shr(extra, 32);
    let ee := Bit.and(extra, 4294967295);
    let nAdj := Bit.shr(byteLen(adj), 3);
    if ei >= ee || ee > nAdj then
      bfsDegLoop(queue, rows, parent, adj, goal, Bit.add(head, 1), 0)
    else
      let v := byteGet64(adj, Bit.shl(ei, 3));
      let q1 := if v < count && byteGet64(parent, Bit.shl(v, 3)) = 18446744073709551615 then
        let _wp := byteSet64(parent, Bit.shl(v, 3), u);
        byteBufPush64(queue, v)
      else queue;
      bfsDegLoop(q1, rows, parent, adj, goal, head, Bit.or(Bit.shl(Bit.add(ei, 1), 32), ee))
  else if u = goal then queue
  else
    let rOff := Bit.shl(u, 5);
    let v0 := byteGet64(rows, rOff);
    let q1 := if v0 < count && byteGet64(parent, Bit.shl(v0, 3)) = 18446744073709551615 then
      let _p0 := byteSet64(parent, Bit.shl(v0, 3), u);
      byteBufPush64(queue, v0)
    else queue;
    let v1 := byteGet64(rows, Bit.add(rOff, 8));
    let q2 := if v1 < count && byteGet64(parent, Bit.shl(v1, 3)) = 18446744073709551615 then
      let _p1 := byteSet64(parent, Bit.shl(v1, 3), u);
      byteBufPush64(q1, v1)
    else q1;
    let v2 := byteGet64(rows, Bit.add(rOff, 16));
    let q3 := if v2 < count && byteGet64(parent, Bit.shl(v2, 3)) = 18446744073709551615 then
      let _p2 := byteSet64(parent, Bit.shl(v2, 3), u);
      byteBufPush64(q2, v2)
    else q2;
    let tag := byteGet64(rows, Bit.add(rOff, 24));
    if tag = 0 then
      bfsDegLoop(q3, rows, parent, adj, goal, Bit.add(head, 1), 0)
    else
      let uOff := Bit.shl(u, 3);
      let nAdj := Bit.shr(byteLen(adj), 3);
      if Bit.add(u, 1) >= nAdj then
        bfsDegLoop(q3, rows, parent, adj, goal, Bit.add(head, 1), 0)
      else
        let es0 := byteGet64(adj, uOff);
        let ee := byteGet64(adj, Bit.add(uOff, 8));
        if es0 >= ee || Bit.sub(ee, es0) <= 3 || ee > nAdj then
          bfsDegLoop(q3, rows, parent, adj, goal, Bit.add(head, 1), 0)
        else
          bfsDegLoop(q3, rows, parent, adj, goal, head, Bit.or(Bit.shl(Bit.add(es0, 3), 32), Bit.and(ee, 4294967295)))

partial def main() : u64 :=
  -- 6-node graph where vertex 0 has degree 4: 0 -> [1, 2, 3, 4], 4 -> [5].
  let r0 := byteBufSet64(byteBufSet64(byteBufSet64(byteBufSet64(byteBuf(192), 0, 1), 1, 2), 2, 3), 3, 1);
  let r1 := byteBufSet64(byteBufSet64(byteBufSet64(byteBufSet64(r0, 4, 1), 5, 1), 6, 1), 7, 0);
  let r2 := byteBufSet64(byteBufSet64(byteBufSet64(byteBufSet64(r1, 8, 2), 9, 2), 10, 2), 11, 0);
  let r3 := byteBufSet64(byteBufSet64(byteBufSet64(byteBufSet64(r2, 12, 3), 13, 3), 14, 3), 15, 0);
  let r4 := byteBufSet64(byteBufSet64(byteBufSet64(byteBufSet64(r3, 16, 5), 17, 4), 18, 4), 19, 0);
  let rows := byteBufSet64(byteBufSet64(byteBufSet64(byteBufSet64(r4, 20, 5), 21, 5), 22, 5), 23, 0);
  -- adj layout: offsets[0..6] = [7, 11, 11, 11, 11, 12, 12], edges = [1, 2, 3, 4, 5].
  let a0 := byteBufSet64(byteBufSet64(byteBufSet64(byteBufSet64(byteBuf(96), 0, 7), 1, 11), 2, 11), 3, 11);
  let a1 := byteBufSet64(byteBufSet64(byteBufSet64(a0, 4, 11), 5, 12), 6, 12);
  let a2 := byteBufSet64(byteBufSet64(byteBufSet64(a1, 7, 1), 8, 2), 9, 3);
  let adj := byteBufSet64(byteBufSet64(a2, 10, 4), 11, 5);
  let par := byteBufSet64(byteBufFill(48, 255), 0, 0);
  let q0 := byteBufPush64(byteBufTrunc(byteBufGrow(byteBuf(0), 72), 0), 0);
  let q := bfsDegLoop(q0, byteBufBytes(rows), byteBufMutBytes(par), byteBufBytes(adj), 5, 0, 0);
  let ok := byteBufLen(q) = 48 && byteBufGet64(par, 4) = 0 && byteBufGet64(par, 5) = 4;
  let _dq := byteBufDrop(q);
  let _dp := byteBufDrop(par);
  let _da := byteBufDrop(adj);
  let _dr := byteBufDrop(rows);
  if ok then 0 else 1
''',
    'r7_bb_nocap_fallback': r'''
partial def pushNoCap(b: ByteBuf, n: u64, i: u64) : ByteBuf :=
  if i >= n || byteBufLen(b) > 17592186044408 then b else
  pushNoCap(byteBufPush64(b, i), n, Bit.add(i, 1))

partial def main() : u64 :=
  let b := pushNoCap(byteBuf(0), 20, 0);
  let ok := byteBufLen(b) = 160 && byteBufGet64(b, 0) = 0 && byteBufGet64(b, 19) = 19;
  let _d := byteBufDrop(b);
  if ok then 0 else 1
''',
    'r7_bb_wrapadd_fallback': r'''
partial def pushWrapAdd(b: ByteBuf, lim: u64, i: u64) : ByteBuf :=
  if Bit.add(lim, 8) > byteBufCap(b) then b else
  if byteBufLen(b) > lim || byteBufLen(b) > 17592186044408 || i = 0 then b else
  pushWrapAdd(byteBufPush64(b, 12345), lim, Bit.sub(i, 1))

partial def main() : u64 :=
  let b0 := byteBufFill(16, 0);
  let b1 := pushWrapAdd(b0, 18446744073709551608, 1);
  let ok := byteBufLen(b1) = 24 && byteBufCap(b1) >= 24 && byteBufGet64(b1, 2) = 12345;
  let _d := byteBufDrop(b1);
  if ok then 0 else 1
''',
}

R8_BB_PROGRAMS = {
    'r8_bb_inline_csr': r'''
partial def expandCsr(
  queue: ByteBuf, parent: MutBytes, adj: Bytes,
  pLen: u64, u: u64, ei: u64, ee: u64
) : ByteBuf
  requires pLen >= 8 && pLen <= 4294967288
    && Bit.and(pLen, 7) = 0
    && byteLen(parent) = pLen
    && bytesWordsLt(adj, Bit.shr(pLen, 3))
    && byteLen(adj) >= 8 && byteLen(adj) <= 4294967288
    && ee <= Bit.shr(byteLen(adj), 3)
:=
  if pLen + 8 > byteBufCap(queue) then queue else
  if ei >= ee || byteBufLen(queue) > pLen then queue else
  let v := byteGet64(adj, Bit.shl(ei, 3));
  let q1 := if byteGet64(parent, Bit.shl(v, 3)) = 18446744073709551615 then
    let _wp := byteSet64(parent, Bit.shl(v, 3), u);
    byteBufPush64(queue, v)
  else queue;
  expandCsr(q1, parent, adj, pLen, u, Bit.add(ei, 1), ee)

partial def bfsOuterLoop(
  queue: ByteBuf, offsets: Bytes, parent: MutBytes, adj: Bytes,
  goal: u64, head: u64
) : ByteBuf
  requires byteLen(parent) >= 8 && byteLen(parent) <= 4294967288
    && Bit.and(byteLen(parent), 7) = 0
    && byteLen(offsets) = byteLen(parent) + 8
    && bytesWordsLt(adj, Bit.shr(byteLen(parent), 3))
    && byteLen(adj) >= 8 && byteLen(adj) <= 4294967288
:=
  let pLen := byteLen(parent);
  if pLen + 8 > byteBufCap(queue) then queue else
  if head >= Bit.shr(byteBufLen(queue), 3) || byteBufLen(queue) > pLen then queue else
  let u := byteBufGet64(queue, head);
  if u >= Bit.shr(pLen, 3) then queue else
  if u = goal then queue else
  let uOff := Bit.shl(u, 3);
  let s := byteGet64(offsets, uOff);
  let e := byteGet64(offsets, Bit.add(uOff, 8));
  let nAdj := Bit.shr(byteLen(adj), 3);
  if s >= e || e > nAdj then
    bfsOuterLoop(queue, offsets, parent, adj, goal, Bit.add(head, 1))
  else
    let q1 := expandCsr(queue, parent, adj, pLen, u, s, e);
    bfsOuterLoop(q1, offsets, parent, adj, goal, Bit.add(head, 1))

partial def runCase(queue: ByteBuf, off: Bytes, par: MutBytes, adj: Bytes, count: u64) : ByteBuf
  requires count >= 1 && count <= 536870911
    && byteLen(par) = count * 8
    && byteLen(off) = count * 8 + 8
    && byteLen(adj) >= 8 && byteLen(adj) <= 4294967288
:=
  if !bytesWordsLt(adj, count) then queue else
  bfsOuterLoop(queue, off, par, adj, 99, 0)

partial def main() : u64 :=
  -- 1. Exact capacity-boundary early stop (run before any byteBufDrop so cap = pLen + 8 = 64, the smallest
  --    capacity of a buffer). 7 nodes (pLen = 56), vertex 0 has deg 4 -> [1, 2, 3, 4], queue seeded len = 56.
  let bOff0 := byteBufSet64(byteBufSet64(byteBufSet64(byteBufSet64(byteBuf(64), 0, 0), 1, 4), 2, 4), 3, 4);
  let bOff := byteBufSet64(byteBufSet64(byteBufSet64(byteBufSet64(bOff0, 4, 4), 5, 4), 6, 4), 7, 4);
  let bAdj := byteBufSet64(byteBufSet64(byteBufSet64(byteBufSet64(byteBuf(32), 0, 1), 1, 2), 2, 3), 3, 4);
  let bPar := byteBufSet64(byteBufFill(56, 255), 0, 0);
  let bq0 := byteBufPush64(byteBufPush64(byteBufTrunc(byteBuf(64), 0), 0), 0);
  let bq1 := byteBufPush64(byteBufPush64(byteBufPush64(byteBufPush64(byteBufPush64(bq0, 0), 0), 0), 0), 0);
  let okCapPre := byteBufCap(bq1) = 64 && byteBufLen(bq1) = 56;
  let bq := runCase(bq1, byteBufBytes(bOff), byteBufMutBytes(bPar), byteBufBytes(bAdj), 7);
  let okCap := okCapPre && byteBufLen(bq) = 64 && byteBufCap(bq) = 64
    && byteBufGet64(bPar, 1) = 0
    && byteBufGet64(bPar, 2) = 18446744073709551615
    && byteBufGet64(bPar, 3) = 18446744073709551615
    && byteBufGet64(bPar, 4) = 18446744073709551615;
  let _dbq := byteBufDrop(bq);
  let _dbp := byteBufDrop(bPar);
  let _dba := byteBufDrop(bAdj);
  let _dbo := byteBufDrop(bOff);
  if !okCap then 1 else
  -- 2. Variable degrees: 0 (v2, v4..v13, v15), 1 (v3, v14), 4 (v1), 9 (v0).
  --    16 nodes (pLen = 128), 15 edges.
  let o0 := byteBufSet64(byteBufSet64(byteBufSet64(byteBufSet64(byteBuf(136), 0, 0), 1, 9), 2, 13), 3, 13);
  let o1 := byteBufSet64(byteBufSet64(byteBufSet64(byteBufSet64(o0, 4, 14), 5, 14), 6, 14), 7, 14);
  let o2 := byteBufSet64(byteBufSet64(byteBufSet64(byteBufSet64(o1, 8, 14), 9, 14), 10, 14), 11, 14);
  let o3 := byteBufSet64(byteBufSet64(byteBufSet64(byteBufSet64(o2, 12, 14), 13, 14), 14, 14), 15, 15);
  let off := byteBufSet64(o3, 16, 15);
  let a0 := byteBufSet64(byteBufSet64(byteBufSet64(byteBufSet64(byteBuf(120), 0, 1), 1, 2), 2, 3), 3, 4);
  let a1 := byteBufSet64(byteBufSet64(byteBufSet64(byteBufSet64(a0, 4, 5), 5, 6), 6, 7), 7, 8);
  let a2 := byteBufSet64(byteBufSet64(byteBufSet64(byteBufSet64(a1, 8, 9), 9, 10), 10, 11), 11, 12);
  let adj := byteBufSet64(byteBufSet64(byteBufSet64(a2, 12, 13), 13, 14), 14, 15);
  let par := byteBufSet64(byteBufFill(128, 255), 0, 0);
  let q0 := byteBufPush64(byteBufReserve(byteBuf(0), 152), 0);
  let q := runCase(q0, byteBufBytes(off), byteBufMutBytes(par), byteBufBytes(adj), 16);
  let okVar := byteBufLen(q) = 128
    && byteBufGet64(par, 1) = 0 && byteBufGet64(par, 9) = 0
    && byteBufGet64(par, 10) = 1 && byteBufGet64(par, 13) = 1
    && byteBufGet64(par, 14) = 3 && byteBufGet64(par, 15) = 14;
  let _dq := byteBufDrop(q);
  let _dp := byteBufDrop(par);
  let _da := byteBufDrop(adj);
  let _do := byteBufDrop(off);
  if okVar then 0 else 2
''',
    'r8_call_loop_nopush': r'''
partial def stepWork(a: Bytes, b: Bytes, count: u64, x: u64, y: u64) : u64
  requires count >= 1 && count <= 536870911 && x < count && y < count
    && byteLen(a) = count * 8 && byteLen(b) = count * 8
:=
  let vx := byteGet64(a, Bit.shl(x, 3));
  let vy := byteGet64(b, Bit.shl(y, 3));
  Bit.add(Bit.xor(vx, vy), 1)

partial def benchLoop(a: Bytes, b: Bytes, count: u64, x: u64, y: u64, rem: u64, total: u64) : u64
  requires count >= 1 && count <= 536870911 && x < count && y < count
    && byteLen(a) = count * 8 && byteLen(b) = count * 8
:=
  if rem = 0 then total else
  let w := stepWork(a, b, count, x, y);
  benchLoop(a, b, count, x, y, rem - 1, Bit.add(total, w))

partial def main() : u64 :=
  let a := byteBufSet64(byteBufSet64(byteBufSet64(byteBufSet64(byteBuf(32), 0, 11), 1, 22), 2, 33), 3, 44);
  let b := byteBufSet64(byteBufSet64(byteBufSet64(byteBufSet64(byteBuf(32), 0, 5), 1, 6), 2, 7), 3, 8);
  let tot := benchLoop(byteBufBytes(a), byteBufBytes(b), 4, 1, 2, 10, 0);
  let _da := byteBufDrop(a);
  let _db := byteBufDrop(b);
  if tot = 180 then 0 else 1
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

extern uint64_t sys_loop_swap(uint64_t x, uint64_t y);

extern FireResult opt_nested_or8(uint64_t a, uint64_t b, uint64_t c, uint64_t d, uint64_t s, uint64_t e, uint64_t n, uint64_t acc);
extern FireResult ref_nested_or8(uint64_t a, uint64_t b, uint64_t c, uint64_t d, uint64_t s, uint64_t e, uint64_t n, uint64_t acc);
extern FireResult mut_nested_or8(uint64_t a, uint64_t b, uint64_t c, uint64_t d, uint64_t s, uint64_t e, uint64_t n, uint64_t acc);

extern FireResult opt_bfs4slice(const Bytes *adj, const Bytes *offsets, MutBytes *parent, MutBytes *queue,
                                uint64_t nBytes, uint64_t ht, uint64_t er, uint64_t uGoal);
extern FireResult ref_bfs4slice(const Bytes *adj, const Bytes *offsets, MutBytes *parent, MutBytes *queue,
                                uint64_t nBytes, uint64_t ht, uint64_t er, uint64_t uGoal);

extern FireResult opt_peel_guard(const Bytes *a, const Bytes *b, uint64_t i, uint64_t n, uint64_t acc);
extern FireResult ref_peel_guard(const Bytes *a, const Bytes *b, uint64_t i, uint64_t n, uint64_t acc);

extern FireResult opt_and_guard(uint64_t i, uint64_t la, uint64_t lb, uint64_t lc, uint64_t acc);
extern FireResult ref_and_guard(uint64_t i, uint64_t la, uint64_t lb, uint64_t lc, uint64_t acc);
extern FireResult mut_and_guard(uint64_t i, uint64_t la, uint64_t lb, uint64_t lc, uint64_t acc);

extern FireResult opt_fill64_bitsub(MutBytes *b, uint64_t off, uint64_t endOff);
extern FireResult ref_fill64_bitsub(MutBytes *b, uint64_t off, uint64_t endOff);

extern FireResult opt_sib_scale8_shl(const Bytes *a, MutBytes *b, uint64_t i, uint64_t n, uint64_t acc);
extern FireResult ref_sib_scale8_shl(const Bytes *a, MutBytes *b, uint64_t i, uint64_t n, uint64_t acc);

extern FireResult opt_sc_or_guard(const Bytes *a, uint64_t i, uint64_t n, uint64_t target);
extern FireResult ref_sc_or_guard(const Bytes *a, uint64_t i, uint64_t n, uint64_t target);

extern FireResult opt_inline_expand(const Bytes *adj, const Bytes *offsets, MutBytes *parent, MutBytes *queue,
                                    uint64_t count, uint64_t goal, uint64_t head, uint64_t tail);
extern FireResult ref_inline_expand(const Bytes *adj, const Bytes *offsets, MutBytes *parent, MutBytes *queue,
                                    uint64_t count, uint64_t goal, uint64_t head, uint64_t tail);

extern FireResult opt_inline_expand_4u(const Bytes *adj, const Bytes *offsets, MutBytes *parent, MutBytes *queue,
                                       uint64_t count, uint64_t goal, uint64_t head, uint64_t tail);
extern FireResult ref_inline_expand_4u(const Bytes *adj, const Bytes *offsets, MutBytes *parent, MutBytes *queue,
                                       uint64_t count, uint64_t goal, uint64_t head, uint64_t tail);

extern FireResult opt_inline_live_outer(const Bytes *arr, uint64_t lim, uint64_t outerI, uint64_t liveKeep, uint64_t acc);
extern FireResult ref_inline_live_outer(const Bytes *arr, uint64_t lim, uint64_t outerI, uint64_t liveKeep, uint64_t acc);

extern FireResult opt_inline_early_ret(const Bytes *arr, uint64_t lim, uint64_t outerI, uint64_t acc);
extern FireResult ref_inline_early_ret(const Bytes *arr, uint64_t lim, uint64_t outerI, uint64_t acc);

extern FireResult opt_cold_exit_inv(const Bytes *a, uint64_t i, uint64_t n, uint64_t acc);
extern FireResult ref_cold_exit_inv(const Bytes *a, uint64_t i, uint64_t n, uint64_t acc);

extern FireResult opt_seq_dead_let14(const Bytes *a, uint64_t i, uint64_t n, uint64_t acc);
extern FireResult ref_seq_dead_let14(const Bytes *a, uint64_t i, uint64_t n, uint64_t acc);

extern FireResult opt_val_if_store(MutBytes *parent, MutBytes *queue, const Bytes *vals, uint64_t count, uint64_t i, uint64_t tail);
extern FireResult ref_val_if_store(MutBytes *parent, MutBytes *queue, const Bytes *vals, uint64_t count, uint64_t i, uint64_t tail);

extern FireResult opt_cmov_atom_if(const Bytes *a, uint64_t i, uint64_t n, uint64_t cur);
extern FireResult ref_cmov_atom_if(const Bytes *a, uint64_t i, uint64_t n, uint64_t cur);

extern FireResult opt_coal_chain3(MutBytes *parent, MutBytes *queue, const Bytes *rows, uint64_t count, uint64_t u, uint64_t tail);
extern FireResult ref_coal_chain3(MutBytes *parent, MutBytes *queue, const Bytes *rows, uint64_t count, uint64_t u, uint64_t tail);

extern FireResult opt_coal_prelude_read(const Bytes *a, uint64_t i, uint64_t n, uint64_t cur);
extern FireResult ref_coal_prelude_read(const Bytes *a, uint64_t i, uint64_t n, uint64_t cur);

extern FireResult opt_coal_live_sibling(const Bytes *a, uint64_t i, uint64_t n, uint64_t cur);
extern FireResult ref_coal_live_sibling(const Bytes *a, uint64_t i, uint64_t n, uint64_t cur);

extern FireResult opt_outer_if_sib(const Bytes *a, uint64_t i, uint64_t n, uint64_t keep, uint64_t acc);
extern FireResult ref_outer_if_sib(const Bytes *a, uint64_t i, uint64_t n, uint64_t keep, uint64_t acc);

extern FireResult opt_mem_cmp_imm_bounds(const Bytes *a, uint64_t i, uint64_t n, uint64_t acc);
extern FireResult ref_mem_cmp_imm_bounds(const Bytes *a, uint64_t i, uint64_t n, uint64_t acc);

extern FireResult opt_mem_cmp_128(const Bytes *a, uint64_t i, uint64_t n, uint64_t hits);
extern FireResult ref_mem_cmp_128(const Bytes *a, uint64_t i, uint64_t n, uint64_t hits);

extern FireResult opt_mem_cmp_sym_ops(const Bytes *a, uint64_t i, uint64_t n, uint64_t lim);
extern FireResult ref_mem_cmp_sym_ops(const Bytes *a, uint64_t i, uint64_t n, uint64_t lim);

extern FireResult opt_mem_cmp_sym_cf(const Bytes *a, uint64_t i, uint64_t n, uint64_t lim);
extern FireResult ref_mem_cmp_sym_cf(const Bytes *a, uint64_t i, uint64_t n, uint64_t lim);

extern FireResult opt_framed_cs_multicall(uint64_t a, uint64_t b, uint64_t c, uint64_t d);
extern FireResult ref_framed_cs_multicall(uint64_t a, uint64_t b, uint64_t c, uint64_t d);

extern FireResult opt_framed_cs_selftail8(uint64_t a, uint64_t b, uint64_t c, uint64_t d,
                                          uint64_t e, uint64_t f, uint64_t g, uint64_t h);
extern FireResult ref_framed_cs_selftail8(uint64_t a, uint64_t b, uint64_t c, uint64_t d,
                                          uint64_t e, uint64_t f, uint64_t g, uint64_t h);

extern FireResult opt_call8_sysv_win64(uint64_t x0, uint64_t x1, uint64_t x2, uint64_t x3,
                                       uint64_t x4, uint64_t x5, uint64_t x6, uint64_t x7);
extern FireResult ref_call8_sysv_win64(uint64_t x0, uint64_t x1, uint64_t x2, uint64_t x3,
                                       uint64_t x4, uint64_t x5, uint64_t x6, uint64_t x7);

extern FireResult opt_coal_add1_imm(const Bytes *a, uint64_t i, uint64_t n, uint64_t hits);
extern FireResult ref_coal_add1_imm(const Bytes *a, uint64_t i, uint64_t n, uint64_t hits);

extern FireResult opt_sib_r13_r14_nor12(uint64_t a, const Bytes *b, uint64_t i, uint64_t n, uint64_t step, uint64_t acc);
extern FireResult ref_sib_r13_r14_nor12(uint64_t a, const Bytes *b, uint64_t i, uint64_t n, uint64_t step, uint64_t acc);

extern FireResult opt_r8_scale8_alias_pr(const Bytes *offsets, const Bytes *vals, MutBytes *out,
                                         uint64_t u, uint64_t n, uint64_t acc);
extern FireResult ref_r8_scale8_alias_pr(const Bytes *offsets, const Bytes *vals, MutBytes *out,
                                         uint64_t u, uint64_t n, uint64_t acc);

static uint64_t oracle_nested_or8(uint64_t a, uint64_t b, uint64_t c, uint64_t d,
                                  uint64_t s, uint64_t e, uint64_t n, uint64_t acc) {
    while (n != 0) {
        uint64_t p = (s << 32) | (e & 0xffffffffULL);
        s = (s + a) & 0xffffffffULL;
        e = (e + (b + (c ^ d))) & 0xffffffffULL;
        acc ^= p;
        n--;
    }
    return acc;
}

static void check_nested_or8(void) {
    uint64_t vals[] = {0, 1, 7, 0xffffffffULL, 0x12345678ULL, 0x9abcdef0ULL, 0xdeadbeefULL};
    size_t nv = sizeof(vals) / sizeof(vals[0]);
    int mut_caught = 0;
    for (size_t si = 0; si < nv; si++) {
        for (size_t ei = 0; ei < nv; ei++) {
            uint64_t ns[] = {0, 1, 2, 5, 17};
            for (size_t ni = 0; ni < sizeof(ns) / sizeof(ns[0]); ni++) {
                uint64_t a = 3, b = 11, c = 0x5a, d = 0x33, s = vals[si], e = vals[ei], n = ns[ni];
                uint64_t exp = oracle_nested_or8(a, b, c, d, s, e, n, 0x1020304050607080ULL);
                FireResult got = opt_nested_or8(a, b, c, d, s, e, n, 0x1020304050607080ULL);
                FireResult ref = ref_nested_or8(a, b, c, d, s, e, n, 0x1020304050607080ULL);
                assert(got.ok == 1 && ref.ok == 1);
                assert(got.value == exp && ref.value == exp);
                FireResult bad = mut_nested_or8(a, b, c, d, s, e, n, 0x1020304050607080ULL);
                if (bad.value != exp) mut_caught = 1;
            }
        }
    }
    assert(mut_caught == 1);
}

static void check_loop_swap(void) {
    uint64_t xs[] = {0, 1, 2, 42, 0xffffffffULL, 0x123456789abcdef0ULL, UINT64_MAX};
    uint64_t ys[] = {0, 7, 99, 0xdeadbeefULL, UINT64_MAX};
    for (size_t xi = 0; xi < sizeof(xs) / sizeof(xs[0]); xi++) {
        for (size_t yi = 0; yi < sizeof(ys) / sizeof(ys[0]); yi++) {
            uint64_t x = xs[xi], y = ys[yi];
            uint64_t exp = (x == 0) ? y : x;
            uint64_t got = sys_loop_swap(x, y);
            assert(got == exp);
        }
    }
}

static void check_bfs4slice(void) {
    /* 6-node graph: 0->1,2  1->3  2->3,4  3->5  4->(none)  5->(none) */
    uint64_t off_data[7] = {0, 2, 3, 5, 6, 6, 6};
    uint64_t adj_data[6] = {1, 2, 3, 3, 4, 5};
    uint64_t nBytes = 6 * 8;
    Bytes adj = { (const uint8_t *)adj_data, sizeof(adj_data) };
    Bytes offsets = { (const uint8_t *)off_data, sizeof(off_data) };

    uint64_t starts[] = {0, 0, 0, 4, 2, 5};
    uint64_t goals[]  = {5, 0, 4, 1, 5, 0};
    uint64_t expect[] = {1, 1, 1, 0, 1, 0};
    for (size_t i = 0; i < 6; i++) {
        uint64_t p1[6], q1[6], p2[6], q2[6];
        memset(p1, 0xff, sizeof(p1)); memset(p2, 0xff, sizeof(p2));
        memset(q1, 0, sizeof(q1));    memset(q2, 0, sizeof(q2));
        p1[starts[i]] = starts[i]; p2[starts[i]] = starts[i];
        q1[0] = starts[i];         q2[0] = starts[i];
        MutBytes mp1 = { (uint8_t *)p1, nBytes }, mq1 = { (uint8_t *)q1, nBytes };
        MutBytes mp2 = { (uint8_t *)p2, nBytes }, mq2 = { (uint8_t *)q2, nBytes };
        FireResult r1 = opt_bfs4slice(&adj, &offsets, &mp1, &mq1, nBytes, 8, 0, goals[i]);
        FireResult r2 = ref_bfs4slice(&adj, &offsets, &mp2, &mq2, nBytes, 8, 0, goals[i]);
        assert(r1.ok == 1 && r2.ok == 1);
        assert(r1.value == expect[i] && r2.value == expect[i]);
        assert(memcmp(p1, p2, sizeof(p1)) == 0);
        assert(memcmp(q1, q2, sizeof(q1)) == 0);
    }
}

static void check_peel_guard(void) {
    uint8_t a[64], b[64];
    for (size_t i = 0; i < 64; i++) {
        a[i] = (uint8_t)(i * 13 + 7);
        b[i] = (uint8_t)(i * 29 + 3);
    }
    size_t lens[] = {0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 23, 32, 47, 64};
    size_t nl = sizeof(lens) / sizeof(lens[0]);
    for (size_t la = 0; la < nl; la++) {
        for (size_t lb = 0; lb < nl; lb++) {
            Bytes ba = { a, lens[la] }, bb = { b, lens[lb] };
            uint64_t n = (lens[la] > lens[lb] ? lens[la] : lens[lb]) + 4;
            FireResult r1 = opt_peel_guard(&ba, &bb, 0, n, 11);
            FireResult r2 = ref_peel_guard(&ba, &bb, 0, n, 11);
            assert(r1.ok == 1 && r2.ok == 1 && r1.value == r2.value);
            if (lens[la] < 8 || lens[lb] < 8) {
                assert(r1.value == 0);
            }
        }
    }
}

static void check_and_guard(void) {
    uint64_t lims[] = {0, 1, 2, 5, 9};
    size_t nl = sizeof(lims) / sizeof(lims[0]);
    int mut_caught = 0;
    for (size_t ia = 0; ia < nl; ia++) {
        for (size_t ib = 0; ib < nl; ib++) {
            for (size_t ic = 0; ic < nl; ic++) {
                uint64_t la = lims[ia], lb = lims[ib], lc = lims[ic];
                uint64_t m = la < lb ? la : lb;
                if (lc < m) m = lc;
                uint64_t exp = 7 + m * (m + 1) / 2;
                FireResult r1 = opt_and_guard(0, la, lb, lc, 7);
                FireResult r2 = ref_and_guard(0, la, lb, lc, 7);
                assert(r1.ok == 1 && r2.ok == 1);
                assert(r1.value == exp && r2.value == exp);
                FireResult bad = mut_and_guard(0, la, lb, lc, 7);
                if (bad.value != exp) mut_caught = 1;
            }
        }
    }
    assert(mut_caught == 1);
}

static void check_fill64_bitsub(void) {
    uint8_t f1[320], f2[320];
    size_t spans[] = {
        0, 1, 7, 8, 9, 15, 16, 17, 23, 24, 25, 31, 32, 33,
        39, 40, 47, 48, 55, 56, 63, 64, 65, 72, 128, 136
    };
    for (size_t si = 0; si < sizeof(spans) / sizeof(spans[0]); si++) {
        size_t span = spans[si];
        for (size_t off = 0; off < 16; off++) {
            memset(f1, 0xCC, sizeof(f1));
            memset(f2, 0xCC, sizeof(f2));
            MutBytes m1 = { f1, sizeof(f1) };
            MutBytes m2 = { f2, sizeof(f2) };
            FireResult r1 = opt_fill64_bitsub(&m1, off, off + span);
            FireResult r2 = ref_fill64_bitsub(&m2, off, off + span);
            assert(r1.ok == 1 && r2.ok == 1 && r1.value == r2.value);
            assert(memcmp(f1, f2, sizeof(f1)) == 0);
            for (size_t k = 0; k < off; k++) assert(f1[k] == 0xCC);
            for (size_t k = off + span; k < sizeof(f1); k++) assert(f1[k] == 0xCC);
            size_t full_words = span / 8;
            for (size_t k = off; k < off + full_words * 8; k++) assert(f1[k] == 0xff);
            for (size_t k = off + full_words * 8; k < off + span; k++) assert(f1[k] == 0xCC);
        }
    }
}

static void check_sib_scale8_shl(void) {
    uint64_t a[40], b1[40], b2[40];
    for (size_t i = 0; i < 40; i++) a[i] = 0x1000ULL + i * 37ULL;
    size_t ns[] = {0, 1, 2, 7, 16, 33};
    for (size_t ni = 0; ni < sizeof(ns) / sizeof(ns[0]); ni++) {
        size_t n = ns[ni];
        memset(b1, 0xAA, sizeof(b1));
        memset(b2, 0xAA, sizeof(b2));
        Bytes ba = { (const uint8_t *)a, n * 8 };
        MutBytes mb1 = { (uint8_t *)b1, n * 8 };
        MutBytes mb2 = { (uint8_t *)b2, n * 8 };
        uint64_t exp = 5;
        for (size_t i = 0; i < n; i++) exp += a[i];
        FireResult r1 = opt_sib_scale8_shl(&ba, &mb1, 0, n, 5);
        FireResult r2 = ref_sib_scale8_shl(&ba, &mb2, 0, n, 5);
        assert(r1.ok == 1 && r2.ok == 1);
        assert(r1.value == exp && r2.value == exp);
        assert(memcmp(b1, b2, sizeof(b1)) == 0);
        for (size_t i = 0; i < n; i++) assert(b1[i] == a[i] + 1);
        for (size_t i = n; i < 40; i++) assert(b1[i] == 0xAAAAAAAAAAAAAAAAULL);
    }
}

static void check_sc_or_guard(void) {
    /* n == 0 with NULL pointer verifies short-circuit never dereferences b2. */
    Bytes empty = { NULL, 0 };
    FireResult r0 = opt_sc_or_guard(&empty, 0, 0, 42);
    FireResult ref0 = ref_sc_or_guard(&empty, 0, 0, 42);
    assert(r0.ok == 1 && ref0.ok == 1 && r0.value == 0 && ref0.value == 0);

    uint64_t data[8] = {10, 20, 30, 40, 50, 60, 70, 80};
    Bytes ba = { (const uint8_t *)data, sizeof(data) };
    uint64_t targets[] = {10, 40, 80, 999};
    uint64_t expects[] = {0, 3, 7, 8};
    for (size_t i = 0; i < 4; i++) {
        FireResult r1 = opt_sc_or_guard(&ba, 0, 8, targets[i]);
        FireResult r2 = ref_sc_or_guard(&ba, 0, 8, targets[i]);
        assert(r1.ok == 1 && r2.ok == 1);
        assert(r1.value == expects[i] && r2.value == expects[i]);
    }
    /* Starting at i >= n must also short-circuit cleanly. */
    FireResult rhi = opt_sc_or_guard(&ba, 12, 8, 10);
    assert(rhi.ok == 1 && rhi.value == 12);
}

static void check_inline_expand(void) {
    uint64_t off_data[7] = {0, 2, 3, 5, 6, 6, 6};
    uint64_t adj_data[6] = {1, 2, 3, 3, 4, 5};
    Bytes adj = { (const uint8_t *)adj_data, sizeof(adj_data) };
    Bytes offsets = { (const uint8_t *)off_data, sizeof(off_data) };
    uint64_t starts[] = {0, 0, 0, 4, 2, 5};
    uint64_t goals[]  = {5, 0, 4, 1, 5, 0};
    uint64_t expect[] = {1, 1, 1, 0, 1, 0};
    for (size_t i = 0; i < 6; i++) {
        uint64_t p1[6], q1[6], p2[6], q2[6];
        memset(p1, 0xff, sizeof(p1)); memset(p2, 0xff, sizeof(p2));
        memset(q1, 0, sizeof(q1));    memset(q2, 0, sizeof(q2));
        p1[starts[i]] = starts[i]; p2[starts[i]] = starts[i];
        q1[0] = starts[i];         q2[0] = starts[i];
        MutBytes mp1 = { (uint8_t *)p1, sizeof(p1) }, mq1 = { (uint8_t *)q1, sizeof(q1) };
        MutBytes mp2 = { (uint8_t *)p2, sizeof(p2) }, mq2 = { (uint8_t *)q2, sizeof(q2) };
        FireResult r1 = opt_inline_expand(&adj, &offsets, &mp1, &mq1, 6, goals[i], 0, 1);
        FireResult r2 = ref_inline_expand(&adj, &offsets, &mp2, &mq2, 6, goals[i], 0, 1);
        assert(r1.ok == 1 && r2.ok == 1);
        assert(r1.value == expect[i] && r2.value == expect[i]);
        assert(memcmp(p1, p2, sizeof(p1)) == 0);
        assert(memcmp(q1, q2, sizeof(q1)) == 0);
    }
}

static void check_inline_expand_4u(void) {
    uint64_t off_data[7] = {0, 2, 3, 5, 6, 6, 6};
    uint64_t adj_data[20] = {1, 2, 3, 3, 4, 5, 0};
    Bytes adj = { (const uint8_t *)adj_data, sizeof(adj_data) };
    Bytes offsets = { (const uint8_t *)off_data, sizeof(off_data) };
    uint64_t p1[6], q1[6], p2[6], q2[6];
    memset(p1, 0xff, sizeof(p1)); memset(p2, 0xff, sizeof(p2));
    memset(q1, 0, sizeof(q1));    memset(q2, 0, sizeof(q2));
    p1[0] = 0; p2[0] = 0; q1[0] = 0; q2[0] = 0;
    MutBytes mp1 = { (uint8_t *)p1, sizeof(p1) }, mq1 = { (uint8_t *)q1, sizeof(q1) };
    MutBytes mp2 = { (uint8_t *)p2, sizeof(p2) }, mq2 = { (uint8_t *)q2, sizeof(q2) };
    FireResult r1 = opt_inline_expand_4u(&adj, &offsets, &mp1, &mq1, 6, 5, 0, 1);
    FireResult r2 = ref_inline_expand_4u(&adj, &offsets, &mp2, &mq2, 6, 5, 0, 1);
    assert(r1.ok == 1 && r2.ok == 1 && r1.value == 1 && r2.value == 1);
    assert(memcmp(p1, p2, sizeof(p1)) == 0 && memcmp(q1, q2, sizeof(q1)) == 0);
}

static void check_inline_live_outer(void) {
    uint64_t arr[5] = {3, 11, 29, 7, 13};
    Bytes ba = { (const uint8_t *)arr, sizeof(arr) };
    uint64_t sum = 63;
    uint64_t keeps[] = {0, 7, 0x12345ULL, 0xdeadbeefULL};
    for (size_t ki = 0; ki < 4; ki++) {
        uint64_t k = keeps[ki];
        uint64_t outers[] = {0, 1, 5};
        for (size_t oi = 0; oi < 3; oi++) {
            uint64_t o = outers[oi];
            uint64_t exp = 9 + o * ((k + sum) ^ k);
            FireResult r1 = opt_inline_live_outer(&ba, 5, o, k, 9);
            FireResult r2 = ref_inline_live_outer(&ba, 5, o, k, 9);
            assert(r1.ok == 1 && r2.ok == 1);
            assert(r1.value == exp && r2.value == exp);
        }
    }
    Bytes empty = { NULL, 0 };
    uint64_t exp0 = 9 + 4 * (0x55ULL ^ 0x55ULL);
    FireResult re = opt_inline_live_outer(&empty, 0, 4, 0x55ULL, 9);
    assert(re.ok == 1 && re.value == exp0);
}

static void check_inline_early_ret(void) {
    uint64_t hit[5] = {1, 2, 777, 4, 5};
    uint64_t miss[5] = {1, 2, 3, 4, 5};
    Bytes bh = { (const uint8_t *)hit, sizeof(hit) };
    Bytes bm = { (const uint8_t *)miss, sizeof(miss) };
    uint64_t outers[] = {0, 1, 4};
    for (size_t oi = 0; oi < 3; oi++) {
        uint64_t o = outers[oi];
        uint64_t exp_h = 10 + o * 999;
        uint64_t exp_m = 10 + o * 15;
        FireResult rh1 = opt_inline_early_ret(&bh, 5, o, 10);
        FireResult rh2 = ref_inline_early_ret(&bh, 5, o, 10);
        assert(rh1.ok == 1 && rh2.ok == 1 && rh1.value == exp_h && rh2.value == exp_h);
        FireResult rm1 = opt_inline_early_ret(&bm, 5, o, 10);
        FireResult rm2 = ref_inline_early_ret(&bm, 5, o, 10);
        assert(rm1.ok == 1 && rm2.ok == 1 && rm1.value == exp_m && rm2.value == exp_m);
    }
}

static void check_cold_exit_inv(void) {
    Bytes empty = { NULL, 0 };
    FireResult re = opt_cold_exit_inv(&empty, 0, 0, 5);
    FireResult rr = ref_cold_exit_inv(&empty, 0, 0, 5);
    assert(re.ok == 1 && rr.ok == 1 && re.value == 12 && rr.value == 12);
    uint64_t miss[5] = {10, 20, 30, 40, 50};
    uint64_t hit0[5] = {999, 20, 30, 40, 50};
    uint64_t hitm[5] = {10, 20, 999, 40, 50};
    uint64_t hite[5] = {10, 20, 30, 40, 999};
    uint64_t *cases[] = {miss, hit0, hitm, hite};
    uint64_t expects[] = {162, 100, 102, 104};
    for (size_t ci = 0; ci < 4; ci++) {
        Bytes ba = { (const uint8_t *)cases[ci], sizeof(miss) };
        FireResult r1 = opt_cold_exit_inv(&ba, 0, 5, 5);
        FireResult r2 = ref_cold_exit_inv(&ba, 0, 5, 5);
        assert(r1.ok == 1 && r2.ok == 1);
        assert(r1.value == expects[ci] && r2.value == expects[ci]);
    }
}

static void check_seq_dead_let14(void) {
    uint64_t data[6] = {0, 1, 42, 12345, 0xdeadbeefULL, UINT64_MAX};
    Bytes ba = { (const uint8_t *)data, sizeof(data) };
    FireResult r1 = opt_seq_dead_let14(&ba, 0, 6, 99);
    FireResult r2 = ref_seq_dead_let14(&ba, 0, 6, 99);
    assert(r1.ok == 1 && r2.ok == 1 && r1.value == r2.value);
    Bytes empty = { NULL, 0 };
    FireResult re1 = opt_seq_dead_let14(&empty, 0, 0, 77);
    FireResult re2 = ref_seq_dead_let14(&empty, 0, 0, 77);
    assert(re1.ok == 1 && re2.ok == 1 && re1.value == 77 && re2.value == 77);
}

static void check_val_if_store(void) {
    uint64_t vals[8] = {3, 99, 1, 3, 5, 1, 0, 4};
    uint64_t p1[6], q1[6], p2[6], q2[6];
    memset(p1, 0xff, sizeof(p1)); memset(p2, 0xff, sizeof(p2));
    memset(q1, 0xaa, sizeof(q1)); memset(q2, 0xaa, sizeof(q2));
    MutBytes mp1 = { (uint8_t *)p1, sizeof(p1) }, mq1 = { (uint8_t *)q1, sizeof(q1) };
    MutBytes mp2 = { (uint8_t *)p2, sizeof(p2) }, mq2 = { (uint8_t *)q2, sizeof(q2) };
    Bytes bv = { (const uint8_t *)vals, sizeof(vals) };
    FireResult r1 = opt_val_if_store(&mp1, &mq1, &bv, 6, 0, 0);
    FireResult r2 = ref_val_if_store(&mp2, &mq2, &bv, 6, 0, 0);
    assert(r1.ok == 1 && r2.ok == 1 && r1.value == 5 && r2.value == 5);
    assert(memcmp(p1, p2, sizeof(p1)) == 0);
    assert(memcmp(q1, q2, sizeof(q1)) == 0);
    assert(p1[3] == 0 && p1[1] == 2 && p1[5] == 4 && p1[0] == 6 && p1[4] == 7 && p1[2] == UINT64_MAX);
}

static void check_cmov_atom_if(void) {
    Bytes empty = { NULL, 0 };
    FireResult re = opt_cmov_atom_if(&empty, 0, 0, 42);
    assert(re.ok == 1 && re.value == 42);
    uint64_t arr[6] = {10, 0, 99, 55, 99, UINT64_MAX};
    Bytes ba = { (const uint8_t *)arr, sizeof(arr) };
    FireResult r1 = opt_cmov_atom_if(&ba, 0, 6, 15);
    FireResult r2 = ref_cmov_atom_if(&ba, 0, 6, 15);
    assert(r1.ok == 1 && r2.ok == 1 && r1.value == UINT64_MAX && r2.value == UINT64_MAX);
    uint64_t dec[4] = {80, 60, 40, 20};
    Bytes bd = { (const uint8_t *)dec, sizeof(dec) };
    FireResult rd1 = opt_cmov_atom_if(&bd, 0, 4, 100);
    FireResult rd2 = ref_cmov_atom_if(&bd, 0, 4, 100);
    assert(rd1.ok == 1 && rd2.ok == 1 && rd1.value == 100 && rd2.value == 100);
}

static void check_coal_chain3(void) {
    uint64_t rows[6 * 4] = {
        1, 2, 0, 0,
        3, 9, 1, 0,
        3, 4, 2, 0,
        5, 5, 3, 0,
        4, 4, 4, 0,
        5, 5, 5, 0
    };
    uint64_t p1[6], q1[6], p2[6], q2[6];
    memset(p1, 0xff, sizeof(p1)); memset(p2, 0xff, sizeof(p2));
    memset(q1, 0xaa, sizeof(q1)); memset(q2, 0xaa, sizeof(q2));
    p1[0] = 0; p2[0] = 0; q1[0] = 0; q2[0] = 0;
    MutBytes mp1 = { (uint8_t *)p1, sizeof(p1) }, mq1 = { (uint8_t *)q1, sizeof(q1) };
    MutBytes mp2 = { (uint8_t *)p2, sizeof(p2) }, mq2 = { (uint8_t *)q2, sizeof(q2) };
    Bytes br = { (const uint8_t *)rows, sizeof(rows) };
    FireResult r1 = opt_coal_chain3(&mp1, &mq1, &br, 6, 0, 1);
    FireResult r2 = ref_coal_chain3(&mp2, &mq2, &br, 6, 0, 1);
    assert(r1.ok == 1 && r2.ok == 1 && r1.value == r2.value && r1.value == 6);
    assert(memcmp(p1, p2, sizeof(p1)) == 0);
    assert(memcmp(q1, q2, sizeof(q1)) == 0);
}

static void check_coal_prelude_and_siblings(void) {
    uint64_t arr[6] = {5, 12, 3, 99, 20, 1000};
    Bytes ba = { (const uint8_t *)arr, sizeof(arr) };
    FireResult p1 = opt_coal_prelude_read(&ba, 0, 6, 7);
    FireResult p2 = ref_coal_prelude_read(&ba, 0, 6, 7);
    assert(p1.ok == 1 && p2.ok == 1 && p1.value == p2.value);

    FireResult s1 = opt_coal_live_sibling(&ba, 0, 6, 7);
    FireResult s2 = ref_coal_live_sibling(&ba, 0, 6, 7);
    assert(s1.ok == 1 && s2.ok == 1 && s1.value == s2.value);

    FireResult o1 = opt_outer_if_sib(&ba, 0, 6, 0x1234ULL, 11);
    FireResult o2 = ref_outer_if_sib(&ba, 0, 6, 0x1234ULL, 11);
    assert(o1.ok == 1 && o2.ok == 1 && o1.value == o2.value);
}

static void check_mem_cmp_bounds(void) {
    uint64_t arr[10] = {
        0, 1, 126, 127, 128, 129,
        UINT64_MAX - 129, UINT64_MAX - 128, UINT64_MAX - 127, UINT64_MAX
    };
    Bytes ba = { (const uint8_t *)arr, sizeof(arr) };
    FireResult r1 = opt_mem_cmp_imm_bounds(&ba, 0, 10, 0);
    FireResult r2 = ref_mem_cmp_imm_bounds(&ba, 0, 10, 0);
    assert(r1.ok == 1 && r2.ok == 1 && r1.value == r2.value && r1.value == 63);

    FireResult h1 = opt_mem_cmp_128(&ba, 0, 10, 0);
    FireResult h2 = ref_mem_cmp_128(&ba, 0, 10, 0);
    assert(h1.ok == 1 && h2.ok == 1 && h1.value == 1 && h2.value == 1);

    uint64_t lims[] = {0, 1, 127, 128, 129, UINT64_MAX - 128, UINT64_MAX - 127, UINT64_MAX};
    for (size_t li = 0; li < sizeof(lims) / sizeof(lims[0]); li++) {
        uint64_t lim = lims[li];
        uint64_t probes[3] = {lim == 0 ? 0 : lim - 1, lim, lim == UINT64_MAX ? UINT64_MAX : lim + 1};
        for (size_t pi = 0; pi < 3; pi++) {
            uint64_t v = probes[pi];
            Bytes bv = { (const uint8_t *)&v, 8 };
            uint64_t exp = 0;
            if (v == lim) exp |= 1 | 64;
            if (v != lim) exp |= 2 | 128;
            if (v < lim)  exp |= 4;
            if (v <= lim) exp |= 8;
            if (v > lim)  exp |= 16;
            if (v >= lim) exp |= 32;
            if (lim < v)  exp |= 256;
            if (lim <= v) exp |= 512;
            if (lim > v)  exp |= 1024;
            if (lim >= v) exp |= 2048;
            FireResult o1 = opt_mem_cmp_sym_ops(&bv, 0, 1, lim);
            FireResult o2 = ref_mem_cmp_sym_ops(&bv, 0, 1, lim);
            assert(o1.ok == 1 && o2.ok == 1);
            if (o1.value != exp || o2.value != exp) {
                fprintf(stderr, "mem_cmp_sym_ops mismatch v=%llu lim=%llu opt=%llu ref=%llu exp=%llu\n",
                        (unsigned long long)v, (unsigned long long)lim,
                        (unsigned long long)o1.value, (unsigned long long)o2.value,
                        (unsigned long long)exp);
                abort();
            }
            uint64_t exp_cf = (v < lim) ? 1 : 0;
            FireResult c1 = opt_mem_cmp_sym_cf(&bv, 0, 1, lim);
            FireResult c2 = ref_mem_cmp_sym_cf(&bv, 0, 1, lim);
            assert(c1.ok == 1 && c2.ok == 1);
            if (c1.value != exp_cf || c2.value != exp_cf) {
                fprintf(stderr, "mem_cmp_sym_cf mismatch v=%llu lim=%llu opt=%llu ref=%llu exp=%llu\n",
                        (unsigned long long)v, (unsigned long long)lim,
                        (unsigned long long)c1.value, (unsigned long long)c2.value,
                        (unsigned long long)exp_cf);
                abort();
            }
        }
    }
}

static void check_framed_cs_and_call10(void) {
    FireResult m1 = opt_framed_cs_multicall(3, 7, 11, 19);
    FireResult m2 = ref_framed_cs_multicall(3, 7, 11, 19);
    assert(m1.ok == 1 && m2.ok == 1 && m1.value == m2.value);

    FireResult t1 = opt_framed_cs_selftail8(1, 2, 3, 4, 5, 6, 7, 13);
    FireResult t2 = ref_framed_cs_selftail8(1, 2, 3, 4, 5, 6, 7, 13);
    assert(t1.ok == 1 && t2.ok == 1 && t1.value == t2.value);

    FireResult c1 = opt_call8_sysv_win64(1, 2, 3, 4, 5, 6, 7, 8);
    FireResult c2 = ref_call8_sysv_win64(1, 2, 3, 4, 5, 6, 7, 8);
    assert(c1.ok == 1 && c2.ok == 1 && c1.value == c2.value);
}

static void check_r7_lib_kernels(void) {
    uint64_t arr[6] = {0, 5, 0, 12, 99, 1};
    Bytes ba = { (const uint8_t *)arr, sizeof(arr) };
    FireResult c1 = opt_coal_add1_imm(&ba, 0, 6, 7);
    FireResult c2 = ref_coal_add1_imm(&ba, 0, 6, 7);
    assert(c1.ok == 1 && c2.ok == 1 && c1.value == 11 && c2.value == 11);

    FireResult s1 = opt_sib_r13_r14_nor12(100, &ba, 0, 6, 10, 3);
    FireResult s2 = ref_sib_r13_r14_nor12(100, &ba, 0, 6, 10, 3);
    assert(s1.ok == 1 && s2.ok == 1 && s1.value == 2052 && s2.value == 2052);
}

static void check_r8_scale8_alias_pr(void) {
    /* Non-uniform offsets exercising u = 1 (uOff = 8, uOff + 8 = 16 vs corrupted 72). */
    uint64_t off_data[13] = {0, 1, 3, 2, 4, 6, 5, 7, 9, 100, 10, 12, 999};
    uint64_t vals[12];
    uint64_t out1[12], out2[12], exp_out[12];
    for (size_t i = 0; i < 12; i++) vals[i] = 0x100ULL + i * 31ULL;
    Bytes bo = { (const uint8_t *)off_data, sizeof(off_data) };
    Bytes bv = { (const uint8_t *)vals, sizeof(vals) };
    uint64_t starts[] = {0, 1, 2, 11, 12};
    for (size_t si = 0; si < sizeof(starts) / sizeof(starts[0]); si++) {
        memset(out1, 0xCC, sizeof(out1));
        memset(out2, 0xCC, sizeof(out2));
        memset(exp_out, 0xCC, sizeof(exp_out));
        uint64_t u = starts[si], acc = 17;
        while (u < 12) {
            uint64_t s = off_data[u];
            uint64_t e = off_data[u + 1];
            uint64_t d = s + 1;
            exp_out[u] = vals[u] + (e ^ d);
            acc += (s ^ e);
            u = d;
        }
        MutBytes mo1 = { (uint8_t *)out1, sizeof(out1) };
        MutBytes mo2 = { (uint8_t *)out2, sizeof(out2) };
        FireResult r1 = opt_r8_scale8_alias_pr(&bo, &bv, &mo1, starts[si], 12, 17);
        FireResult r2 = ref_r8_scale8_alias_pr(&bo, &bv, &mo2, starts[si], 12, 17);
        assert(r1.ok == 1 && r2.ok == 1);
        assert(r1.value == acc && r2.value == acc);
        assert(memcmp(out1, exp_out, sizeof(exp_out)) == 0);
        assert(memcmp(out2, exp_out, sizeof(exp_out)) == 0);
    }
}

int main(int argc, char **argv) {
    assert(argc >= 2);
    check_nested_or8();
    check_loop_swap();
    check_bfs4slice();
    check_peel_guard();
    check_and_guard();
    check_fill64_bitsub();
    check_sib_scale8_shl();
    check_sc_or_guard();
    check_inline_expand();
    check_inline_expand_4u();
    check_inline_live_outer();
    check_inline_early_ret();
    check_cold_exit_inv();
    check_seq_dead_let14();
    check_val_if_store();
    check_cmov_atom_if();
    check_coal_chain3();
    check_coal_prelude_and_siblings();
    check_mem_cmp_bounds();
    check_framed_cs_and_call10();
    check_r7_lib_kernels();
    check_r8_scale8_alias_pr();
    printf("OK %s\n", argv[1]);
    return 0;
}
'''

XMM_NONVOL_RE = re.compile(r'(?:%|\b)xmm(?:[6-9]|1[0-5])\b', re.I)
ARM64_X18_RE = re.compile(r'\b[xw]18\b', re.I)
ARM64_VN_RE = re.compile(r'\b[bhsdqv](?:[89]|1[0-5])\b', re.I)
X64_SUB_RSP_RE = re.compile(r'\bsubq?\s+\$0x[0-9a-f]+,\s*%rsp\b|\bsubq?\s+\$\d+,\s*%rsp\b', re.I)
ARM64_SUB_SP_RE = re.compile(r'\bsub\s+sp,\s*sp,\s*#', re.I)
SELF_OR_AND_RE = re.compile(r'\b(?:or|and)q?\s+%([a-z0-9]+),\s+%\1\b', re.I)
ARM64_PIN_RE = re.compile(r'\bldr\s+x(19|20|21|22),\s*\[', re.I)
ARM64_NEON_FILL_RE = re.compile(r'\b(?:stp|str)\s+q0\b', re.I)
X64_SHL3_RE = re.compile(r'\bshlq?\s+\$0x3\b|\bshlq?\s+\$3\b', re.I)
X64_SIB8_RE = re.compile(r'\([^,)]+,\s*%[a-z0-9]+,\s*8\)', re.I)
X64_XMM_SPILL_RE = re.compile(r'\bmov[qd]\s+%[a-z0-9]+,\s*%xmm|\bmov[qd]\s+%xmm\d+,\s*%', re.I)
X64_MOVDQU_RE = re.compile(r'\bmovdqu\b', re.I)
X64_CALL_RE = re.compile(r'\bcallq?\b', re.I)
ARM64_BL_RE = re.compile(r'\bbl\b', re.I)
ARM64_CSET_RE = re.compile(r'\bcset\b', re.I)
X64_CMOV_RE = re.compile(r'\bcmov[a-z]+\b', re.I)
X64_BOXED_RELOAD_RE = re.compile(r'\bmovq?\s+\(%(?:rdi|rsi|rdx|rcx)\),\s*%[a-z0-9]+\b', re.I)
X64_MEM_CMP_IMM_RE = re.compile(r'\bcmpq\s+\$(?:-?0x[0-9a-fA-F]+|-?\d+),\s*\(', re.I)
X64_MEM_CMP_NEG128_RE = re.compile(r'\bcmpq\s+\$(?:-0x80|-128),\s*\(', re.I)
X64_SAVECS_RBX_RE = re.compile(r'\bmovq\s+%rbx,\s*(?:0x18|24)\(%rsp\)', re.I)
X64_OUT_ARG_AT_24_RE = re.compile(r'\bmovq\s+%(?!rbx\b)[a-z0-9]+,\s*(?:0x18|24)\(%rsp\)', re.I)
X64_ADDQ_1_RE = re.compile(r'\baddq\s+\$0?x?1,\s*%[a-z0-9]+\b', re.I)
X64_MOV_R12_SIB_RE = re.compile(r'\bmovq\s+%r12,\s*(%[a-z0-9]+)\s*\n[^\n]*\([^,\n]+,\s*\1,\s*8\)', re.I)
X64_BB_WB_SYSV_RE = re.compile(r'\bmovq\s+%r13,\s*(?:0x8|8)\(%rdi\)', re.I)
X64_BB_WB_WIN_RE = re.compile(r'\bmovq\s+%r13,\s*(?:0x8|8)\(%rcx\)', re.I)
ARM64_BB_WB_RE = re.compile(r'\bstr\s+x\d+,\s*\[x0,\s*#0?x?8\]', re.I)


def last_framed_body(body: str) -> str:
    """Return disassembly starting at the last framed prologue (`pushq %rbp`)."""
    lines = body.splitlines()
    start = 0
    for idx, line in enumerate(lines):
        if re.search(r'\bpushq?\s+%rbp\b', line):
            start = idx
    return '\n'.join(lines[start:])


def has_empty_else_jump(body: str, is_x64: bool) -> bool:
    """Detect an uncoalesced `jmp/b +N` hopping over a single register `mov`.

    Ignores jump targets of backward branches (e.g. do-while entry `jmp` over
    a back-edge register move).
    """
    insns = parse_insns(body)
    br_re = re.compile(r'\b(?:j[a-z]+|b(?:\.[a-z]+)?)\s+0x([0-9a-fA-F]+)\b', re.I)
    back_tgts = {
        int(m.group(1), 16) for a, t in insns
        if (m := br_re.search(t)) and int(m.group(1), 16) < a
    }
    jump_re = re.compile(r'^(?:jmpq?|b)\s+0x([0-9a-fA-F]+)\b', re.I)
    mov_re = re.compile(r'^movq?\s+(?:%[a-z0-9]+,\s*%[a-z0-9]+|x\d+,\s*x\d+)\b', re.I)
    for idx, (addr, text) in enumerate(insns[:-2]):
        m = jump_re.match(text)
        if not m:
            continue
        tgt = int(m.group(1), 16)
        next_addr, next_text = insns[idx + 1]
        after_addr = insns[idx + 2][0]
        if next_addr in back_tgts:
            continue
        if tgt == after_addr and next_addr > addr and mov_re.match(next_text):
            return True
    return False


def parse_insns(body: str) -> list[tuple[int, str]]:
    insns: list[tuple[int, str]] = []
    for raw in body.splitlines():
        line = raw.strip()
        if ':' not in line:
            continue
        head, rest = line.split(':', 1)
        if not re.fullmatch(r'[0-9a-fA-F]+', head.strip()):
            continue
        insns.append((int(head.strip(), 16), rest.strip()))
    return insns


def last_func_body(body: str) -> str:
    """Return disassembly starting at the last function prologue (`pushq %rbx`) before the wrapper."""
    lines = body.splitlines()
    start = 0
    for idx, line in enumerate(lines):
        if re.search(r'\bpushq?\s+%rbx\b', line):
            start = idx
    return '\n'.join(lines[start:])


def has_cold_exit_after_backedge(body: str, is_x64: bool) -> bool:
    """Return True if cold exit blocks are placed after the hot fall-through body.

    On ARM64, requires zero `ret` and zero forward `b > hi_a` inside `[lo_a, hi_a)`
    and at least one `ret` after `hi_a`. On x86-64 (bottom-latch layout), also
    accepts cold exits placed between the hot body's `jmp L_hdr` and `L_hdr` when
    no conditional branch jumps over the cold exit back into the hot body.
    """
    insns = parse_insns(body)
    br_re = re.compile(r'\b(?:j[a-z]+|b(?:\.[a-z]+)?)\s+0x([0-9a-fA-F]+)\b', re.I)
    backs = [(a, int(m.group(1), 16)) for a, t in insns if (m := br_re.search(t)) and int(m.group(1), 16) < a]
    if not backs:
        return False
    lo_a = min(tgt for _, tgt in backs)
    hi_a = max(src for src, _ in backs)
    ret_re = re.compile(r'\bretq?\b', re.I)
    uncond_re = re.compile(r'^\s*(?:jmpq?|b)\s+0x([0-9a-fA-F]+)\b', re.I)
    if not is_x64:
        for addr, text in insns:
            if lo_a <= addr < hi_a:
                if ret_re.search(text):
                    return False
                mu = uncond_re.search(text)
                if mu and int(mu.group(1), 16) > hi_a:
                    return False
        return any(addr > hi_a and ret_re.search(text) for addr, text in insns)
    # x64 can return directly from an exit block before the bottom test.
    # The hot path must jump over that return to an instruction in the loop.
    loop = {a: t for a, t in insns if lo_a <= a <= hi_a}
    jumps = {a: int(m[1], 16) for a, t in loop.items() if (m := uncond_re.match(t))}
    cond_re = re.compile(r'^j(?!mpq?\b)[a-z]+\s+0x([0-9a-fA-F]+)\b', re.I)
    branches = [(a, int(m[1], 16)) for a, t in loop.items() if (m := cond_re.match(t))]
    resume = lo_a
    for addr, text in loop.items():
        if addr < resume:
            # A jump inside the skipped block cannot extend the skipped range.
            if ret_re.search(text) and any(src < addr < dst for src, dst in branches):
                return False
            continue
        if ret_re.search(text):
            return False
        if addr in jumps and addr < hi_a:
            resume = jumps[addr]
            if resume <= addr or resume not in loop:
                return False
    # A conditional jump over a jump to the epilogue also puts the exit inline.
    if any(src < jmp < dst for jmp, end in jumps.items() if end > hi_a for src, dst in branches):
        return False
    return any(addr > hi_a and ret_re.search(text) for addr, text in insns)


def check_cold_exit_layouts() -> None:
    """Mutate the disassembly around a direct return between the body and latch."""
    body = '10: je 0x20\n12: addq\n16: jmp 0x30\n20: movq\n23: retq\n30: cmpq\n34: jb 0x10\n38: retq'
    assert has_cold_exit_after_backedge(body, True)
    assert has_cold_exit_after_backedge(body.replace('jmp ', 'jmpq '), True)
    for old, new in [
        ('addq', 'retq'),             # return in the hot body
        ('jmp 0x30', 'nop'),          # fall through into the cold block
        ('jmp 0x30', 'jne 0x30'),     # hot path needs a conditional jump
        ('jmp 0x30', 'jmp 0x38'),     # jumps out of the loop
        ('jmp 0x30', 'jmp 0x31'),     # no instruction at the destination
        ('je 0x20', 'je 0x30'),       # conditional jump over the return
        ('38: retq', '38: nop'),      # missing final return
        ('jb 0x10', 'nop'),           # no backedge
    ]:
        assert not has_cold_exit_after_backedge(body.replace(old, new), True), (old, new)
    assert not has_cold_exit_after_backedge('10: je 0x20\n16: jmp 0x30\n20: jb 0x10\n30: retq', True)
    assert not has_cold_exit_after_backedge('10: jmp 0x20\n12: jmp 0x30\n20: retq\n30: jb 0x10\n38: retq', True)
    assert not has_cold_exit_after_backedge('10: b 0x20\n14: ret\n20: b.lo 0x10\n24: ret', False)


def parse_macho64(data: bytes, target: str) -> dict:
    assert len(data) >= 32, f'{target}: Mach-O truncated'
    magic, cputype, _cpusub, filetype, ncmds, sizeofcmds, _flags, _res = struct.unpack_from('<8I', data, 0)
    assert magic == 0xFEEDFACF, f'{target}: bad Mach-O magic {magic:#x}'
    want_cpu = 0x01000007 if target in X64_TARGETS else 0x0100000C
    assert cputype == want_cpu, f'{target}: bad Mach-O cputype {cputype:#x} != {want_cpu:#x}'
    assert filetype == 1, f'{target}: expected MH_OBJECT (1), got {filetype}'
    assert 32 + sizeofcmds <= len(data), f'{target}: load commands truncated'
    off = 32
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from('<2I', data, off)
        if cmd == 25:
            nsects = struct.unpack_from('<I', data, off + 64)[0]
            sect_off = off + 72
            for _ in range(nsects):
                sectname = data[sect_off:sect_off + 16].split(b'\0', 1)[0].decode('ascii', 'replace')
                segname = data[sect_off + 16:sect_off + 32].split(b'\0', 1)[0].decode('ascii', 'replace')
                _addr, size, fileoff = struct.unpack_from('<QQI', data, sect_off + 32)
                if sectname == '__text' and segname == '__TEXT':
                    assert size > 0 and fileoff + size <= len(data), f'{target}: invalid __text bounds'
                    return {'format': 'Mach-O64', 'text_size': size}
                sect_off += 80
        off += cmdsize
    raise AssertionError(f'{target}: missing __TEXT,__text section')


def parse_elf64(data: bytes, target: str) -> dict:
    assert len(data) >= 64, f'{target}: ELF64 truncated'
    assert data[:4] == b'\x7fELF', f'{target}: bad ELF magic'
    assert data[4] == 2 and data[5] == 1, f'{target}: expected ELFCLASS64 little-endian'
    e_type, e_machine = struct.unpack_from('<HH', data, 16)
    assert e_type == 1, f'{target}: expected ET_REL (1), got {e_type}'
    want_mach = 62 if target in X64_TARGETS else 183
    assert e_machine == want_mach, f'{target}: bad e_machine {e_machine} != {want_mach}'
    e_shoff = struct.unpack_from('<Q', data, 40)[0]
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from('<HHH', data, 58)
    assert e_shoff + e_shentsize * e_shnum <= len(data), f'{target}: ELF section headers truncated'
    shstr_hdr = e_shoff + e_shstrndx * e_shentsize
    shstr_off = struct.unpack_from('<Q', data, shstr_hdr + 24)[0]
    for i in range(e_shnum):
        hdr = e_shoff + i * e_shentsize
        sh_name, sh_type, sh_flags = struct.unpack_from('<IIQ', data, hdr)
        sh_offset, sh_size = struct.unpack_from('<QQ', data, hdr + 24)
        end = data.index(b'\0', shstr_off + sh_name)
        name = data[shstr_off + sh_name:end].decode('ascii', 'replace')
        if name == '.text':
            assert sh_type == 1 and (sh_flags & 0x4), f'{target}: .text not PROGBITS|EXECINSTR'
            assert sh_size > 0 and sh_offset + sh_size <= len(data), f'{target}: invalid .text bounds'
            return {'format': 'ELF64', 'text_size': sh_size}
    raise AssertionError(f'{target}: missing .text section')


def parse_coff(data: bytes, target: str) -> dict:
    assert len(data) >= 20, f'{target}: COFF header truncated'
    machine, nsects, _ts, _symptr, _nsyms, opt_sz, _chars = struct.unpack_from('<HHIIIHH', data, 0)
    want_mach = 0x8664 if target in X64_TARGETS else 0xAA64
    assert machine == want_mach, f'{target}: bad COFF machine {machine:#x} != {want_mach:#x}'
    assert nsects >= 1, f'{target}: COFF has no sections'
    off = 20 + opt_sz
    for _ in range(nsects):
        assert off + 40 <= len(data), f'{target}: COFF section header truncated'
        name = data[off:off + 8].split(b'\0', 1)[0].decode('ascii', 'replace')
        raw_sz, raw_ptr = struct.unpack_from('<II', data, off + 16)
        chars = struct.unpack_from('<I', data, off + 36)[0]
        if name == '.text':
            assert (chars & 0x20) and raw_sz > 0 and raw_ptr + raw_sz <= len(data), (
                f'{target}: invalid COFF .text section'
            )
            return {'format': 'PE-COFF', 'text_size': raw_sz}
        off += 40
    raise AssertionError(f'{target}: missing COFF .text section')


def validate_object(data: bytes, target: str) -> dict:
    if target.startswith('macos-'):
        return parse_macho64(data, target)
    if target.startswith('linux-'):
        return parse_elf64(data, target)
    return parse_coff(data, target)


def find_disassembler() -> list[str]:
    for cand in ('llvm-objdump', 'objdump'):
        path = shutil.which(cand)
        if path:
            ver = subprocess.run([path, '--version'], capture_output=True, text=True).stdout
            is_llvm = 'llvm' in cand or 'LLVM' in ver
            return [path, '-d', '--no-show-raw-insn'] if is_llvm else [path, '-d']
    otool = shutil.which('otool')
    if otool:
        return [otool, '-tv']
    raise RuntimeError('no disassembler found (need llvm-objdump, objdump, or otool)')


def instruction_operands(dis: str) -> str:
    """Extract only instruction operand tokens (strip addresses, labels, hex immediates, <syms>)."""
    out: list[str] = []
    for raw in dis.splitlines():
        line = raw.strip()
        if not line or line.endswith(':') or line.startswith('Disassembly') or line.startswith('/'):
            continue
        # Strip leading "addr:" prefix (otool/llvm-objdump).
        if ':' in line:
            head, rest = line.split(':', 1)
            if re.fullmatch(r'[0-9a-fA-F]+', head.strip()):
                line = rest.strip()
        line = re.sub(r'<[^>]*>', '', line)
        line = re.sub(r'\b0x[0-9a-fA-F]+\b', '', line)
        # Drop the instruction mnemonic and keep operands only (ignoring comments).
        line = line.split(';', 1)[0].split('# ', 1)[0].strip()
        parts = line.split(None, 1)
        if len(parts) == 2:
            # Also drop pure hex branch targets (otool prints bare hex targets like "b8").
            ops = parts[1]
            if parts[0].lower().startswith('b') or parts[0].lower() in ('cbz', 'cbnz', 'tbz', 'tbnz', 'call', 'callq', 'jmp', 'jmpq') or parts[0].lower().startswith('j'):
                ops = re.sub(r'(?<![%,\[])\b[0-9a-fA-F]{2,}\b', '', ops)
            out.append(ops)
    return '\n'.join(out)


def disassemble(dis_cmd: list[str], obj: Path) -> str:
    return subprocess.check_output(dis_cmd + [str(obj)], text=True)


def extract_loop_body(dis: str, wrapper_sym: str) -> str:
    """Return disassembly lines of the compiled loop body before the --lib wrapper symbol.

    On macOS ARM64, skips the leading Darwin console-write stub ending at `svc #0x80`.
    """
    lines: list[str] = []
    hdr_re = re.compile(r'^(?:[0-9a-f]+\s+<[^>]+>:|_?[A-Za-z0-9_]+:)$')
    svc_idx = -1
    for line in dis.splitlines():
        if hdr_re.match(line.strip()) and wrapper_sym in line:
            break
        if 'svc' in line and '#0x80' in line:
            svc_idx = len(lines)
        lines.append(line)
    if svc_idx >= 0:
        # Advance past the Darwin console-write stub's trailing `ret` (incl. EINTR retry `ret`).
        end_idx = -1
        for j in range(svc_idx + 1, min(len(lines), svc_idx + 12)):
            if re.search(r'\bret\b', lines[j]):
                end_idx = j
        if end_idx >= 0:
            lines = lines[end_idx + 1:]
    return '\n'.join(lines)


def compile_obj(firec: Path, work: Path, name: str, src: str, target: str, args: list[str]) -> tuple[Path, dict]:
    cmd = [str(firec), f'--{target}', *args]
    res = subprocess.run(cmd, input=src.encode(), capture_output=True, timeout=60)
    if res.returncode != 0:
        raise AssertionError(f'{target} {name} ({args}) failed: {res.stderr.decode("utf-8", "replace").strip()}')
    obj = work / f'{target}-{name}.o'
    obj.write_bytes(res.stdout)
    return obj, validate_object(res.stdout, target)


def run_natively(work: Path, name: str) -> None:
    """Run the program `name`, already compiled for every target, on each target this host can execute."""
    for target, cc, launcher in guard_native_targets():
        exe = work / f'{target}-{name}'
        subprocess.run([*cc, '-std=c11', '-O2', str(work / f'{target}-{name}.o'), str(ROOT / 'runtime' / 'os.c'),
                        str(ROOT / 'runtime' / 'heap.c'), '-o', str(exe), '-lpthread'], check=True)
        r = subprocess.run([*launcher, str(exe)], capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, f'{target} {name} exited {r.returncode}: {r.stdout} {r.stderr}'


def run_native_suite(work: Path, objs: dict[tuple[str, str], Path], target: str, cc: list[str], launcher: list[str]) -> None:
    label = f'{target} ({launcher[0].rsplit("/", 1)[-1]})' if launcher else target
    c_path = work / 'regloop_diff.c'
    c_path.write_text(DIFF_C)

    link_objs = [
        str(objs[(target, 'loop_swap-sys')]),
        str(objs[(target, 'nested_or8-opt')]),
        str(objs[(target, 'nested_or8-ref')]),
        str(objs[(target, 'nested_or8_mut-opt')]),
        str(objs[(target, 'bfs4slice-opt')]),
        str(objs[(target, 'bfs4slice-ref')]),
        str(objs[(target, 'peel_guard-opt')]),
        str(objs[(target, 'peel_guard-ref')]),
        str(objs[(target, 'and_guard-opt')]),
        str(objs[(target, 'and_guard-ref')]),
        str(objs[(target, 'and_guard_mut-opt')]),
        str(objs[(target, 'fill64_bitsub-opt')]),
        str(objs[(target, 'fill64_bitsub-ref')]),
        str(objs[(target, 'sib_scale8_shl-opt')]),
        str(objs[(target, 'sib_scale8_shl-ref')]),
        str(objs[(target, 'sc_or_guard-opt')]),
        str(objs[(target, 'sc_or_guard-ref')]),
        str(objs[(target, 'inline_expand-opt')]),
        str(objs[(target, 'inline_expand-ref')]),
        str(objs[(target, 'inline_expand_4u-opt')]),
        str(objs[(target, 'inline_expand_4u-ref')]),
        str(objs[(target, 'inline_live_outer-opt')]),
        str(objs[(target, 'inline_live_outer-ref')]),
        str(objs[(target, 'inline_early_ret-opt')]),
        str(objs[(target, 'inline_early_ret-ref')]),
        str(objs[(target, 'cold_exit_inv-opt')]),
        str(objs[(target, 'cold_exit_inv-ref')]),
        str(objs[(target, 'seq_dead_let14-opt')]),
        str(objs[(target, 'seq_dead_let14-ref')]),
        str(objs[(target, 'val_if_store-opt')]),
        str(objs[(target, 'val_if_store-ref')]),
        str(objs[(target, 'cmov_atom_if-opt')]),
        str(objs[(target, 'cmov_atom_if-ref')]),
        str(objs[(target, 'coal_chain3-opt')]),
        str(objs[(target, 'coal_chain3-ref')]),
        str(objs[(target, 'coal_prelude_read-opt')]),
        str(objs[(target, 'coal_prelude_read-ref')]),
        str(objs[(target, 'coal_live_sibling-opt')]),
        str(objs[(target, 'coal_live_sibling-ref')]),
        str(objs[(target, 'outer_if_sib-opt')]),
        str(objs[(target, 'outer_if_sib-ref')]),
        str(objs[(target, 'mem_cmp_imm_bounds-opt')]),
        str(objs[(target, 'mem_cmp_imm_bounds-ref')]),
        str(objs[(target, 'mem_cmp_128-opt')]),
        str(objs[(target, 'mem_cmp_128-ref')]),
        str(objs[(target, 'mem_cmp_sym_ops-opt')]),
        str(objs[(target, 'mem_cmp_sym_ops-ref')]),
        str(objs[(target, 'mem_cmp_sym_cf-opt')]),
        str(objs[(target, 'mem_cmp_sym_cf-ref')]),
        str(objs[(target, 'framed_cs_multicall-opt')]),
        str(objs[(target, 'framed_cs_multicall-ref')]),
        str(objs[(target, 'framed_cs_selftail8-opt')]),
        str(objs[(target, 'framed_cs_selftail8-ref')]),
        str(objs[(target, 'call8_sysv_win64-opt')]),
        str(objs[(target, 'call8_sysv_win64-ref')]),
        str(objs[(target, 'coal_add1_imm-opt')]),
        str(objs[(target, 'coal_add1_imm-ref')]),
        str(objs[(target, 'sib_r13_r14_nor12-opt')]),
        str(objs[(target, 'sib_r13_r14_nor12-ref')]),
        str(objs[(target, 'r8_scale8_alias_pr-opt')]),
        str(objs[(target, 'r8_scale8_alias_pr-ref')]),
    ]
    exe = work / f'regloop-diff-{target}'
    subprocess.run(
        [*cc, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', str(c_path), *link_objs, '-o', str(exe), '-lm'],
        check=True,
    )
    run_cmd = [*launcher, str(exe), label]
    try:
        out = subprocess.check_output(run_cmd, text=True, timeout=120).strip()
    except subprocess.TimeoutExpired as exc:
        raise AssertionError(f'{target}: TIMEOUT (possible loop_swap infinite loop!)') from exc
    print(out, flush=True)
    assert out.splitlines()[-1] == f'OK {label}', f'{target} unexpected output:\n{out}'


def run_r7_bytebuf_tests(firec: Path, dis_cmd: list[str], work: Path, missing_r7: list[str], rows: list[str]) -> None:
    """Compile, audit (6 targets), and execute (native, Rosetta or qemu) Round 7 linear ByteBuf loop tests."""
    def helper_body(dis: str, is_x64: bool) -> str:
        raw_lines = dis.splitlines()
        insn_indices = [i for i, l in enumerate(raw_lines) if re.match(r'^\s*[0-9a-fA-F]+:', l)]
        end_idx = len(raw_lines)
        for pos, ri in enumerate(insn_indices):
            if pos == 0:
                continue
            line = raw_lines[ri]
            if is_x64 and re.search(r'\bpushq?\s+%rbp\b', line) and pos + 1 < len(insn_indices) and re.search(r'\bmovq?\s+%rsp,\s*%rbp\b', raw_lines[insn_indices[pos + 1]]):
                end_idx = ri
                break
            if (not is_x64) and re.search(r'\bstp\s+x29,\s*x30\b', line):
                end_idx = ri
                break
        return '\n'.join(raw_lines[:end_idx])

    for name, src in R7_BB_PROGRAMS.items():
        expect_promoted = name in ('r7_bb_push', 'r7_bb_trunc', 'r7_bb_deg4')
        for target in TARGETS:
            is_x64 = target in X64_TARGETS
            res = subprocess.run([str(firec), f'--{target}'], input=src.encode(), capture_output=True, timeout=60)
            if res.returncode != 0:
                raise AssertionError(f'{target} {name} failed:\n{res.stderr.decode("utf-8", "replace").strip()}')
            obj = work / f'{target}-{name}.o'
            obj.write_bytes(res.stdout)
            info = validate_object(res.stdout, target)
            dis = disassemble(dis_cmd + (['-r'] if 'otool' not in dis_cmd[0] else []), obj)
            body = helper_body(dis, is_x64)
            has_push_call = bool(re.search(r'fire_os_buf_push64|fire_os_buf_trunc', body))
            has_frame = bool((X64_SUB_RSP_RE if is_x64 else ARM64_SUB_SP_RE).search(body))
            if expect_promoted:
                wb_re = (X64_BB_WB_WIN_RE if target == 'windows-x64' else X64_BB_WB_SYSV_RE) if is_x64 else ARM64_BB_WB_RE
                has_wb = bool(wb_re.search(body))
                if not has_frame and not has_push_call and has_wb:
                    status = 'ZERO-FRAME-BB+WB'
                else:
                    parts = []
                    if has_frame:
                        parts.append('stack-frame')
                    if has_push_call:
                        parts.append('buf-call')
                    if not has_wb:
                        parts.append('no-wb')
                    status = f'BASELINE-R7({",".join(parts)})'
                    missing_r7.append(f'{target}:{name}:{",".join(parts)}')
            else:
                # Fallback tests must NOT promote to a zero-frame loop without the runtime call.
                has_any_call = has_push_call or bool((X64_CALL_RE if is_x64 else ARM64_BL_RE).search(body))
                if has_any_call or has_frame:
                    status = 'OK(fallback-framed)'
                else:
                    status = 'UNSAFE-R7(promoted-unguarded)'
                    missing_r7.append(f'{target}:{name}:promoted-unguarded')
            rows.append(f'  {target:13s} {info["format"]:8s} {name:22s} {info["text_size"]:5d} B  {status}')

        run_natively(work, name)


def run_r8_tests(firec: Path, dis_cmd: list[str], work: Path, missing_r8: list[str], rows: list[str]) -> None:
    """Compile, audit (6 targets), and execute (native, Rosetta or qemu) Round 8 promoted-ByteBuf inline & nopush loop tests."""
    def split_funcs(dis: str, is_x64: bool) -> list[str]:
        raw_lines = dis.splitlines()
        insn_indices = [i for i, l in enumerate(raw_lines) if re.match(r'^\s*[0-9a-fA-F]+:', l)]
        starts = [0]
        for pos, ri in enumerate(insn_indices):
            if pos == 0:
                continue
            line = raw_lines[ri]
            if is_x64 and re.search(r'\bpushq?\s+%rbp\b', line) and pos + 1 < len(insn_indices) and re.search(r'\bmovq?\s+%rsp,\s*%rbp\b', raw_lines[insn_indices[pos + 1]]):
                starts.append(ri)
            elif (not is_x64) and re.search(r'\bstp\s+x29,\s*x30\b', line):
                starts.append(ri)
        # Also split x86-64 zero-frame helper boundaries after `ret` -> `pushq %rbx`/`pushq %r12`
        # isn't reliable for general code; locate functions via back-edge spans directly.
        out: list[str] = []
        for idx, st in enumerate(starts):
            en = starts[idx + 1] if idx + 1 < len(starts) else len(raw_lines)
            out.append('\n'.join(raw_lines[st:en]))
        return out

    x64_push_pop_re = re.compile(r'\b(?:push|pop)q?\s+%[a-z0-9]+\b', re.I)
    x64_cmp_neg1_re = re.compile(r'\bcmpq\s+\$-0?x?1,\s*\(', re.I)

    for name, src in R8_BB_PROGRAMS.items():
        for target in TARGETS:
            is_x64 = target in X64_TARGETS
            res = subprocess.run([str(firec), f'--{target}'], input=src.encode(), capture_output=True, timeout=60)
            if res.returncode != 0:
                raise AssertionError(f'{target} {name} failed:\n{res.stderr.decode("utf-8", "replace").strip()}')
            obj = work / f'{target}-{name}.o'
            obj.write_bytes(res.stdout)
            info = validate_object(res.stdout, target)
            dis = disassemble(dis_cmd + (['-r'] if 'otool' not in dis_cmd[0] else []), obj)
            funcs = split_funcs(dis, is_x64)
            # Helpers precede main (the last framed function).
            helpers_dis = funcs[0] if len(funcs) >= 2 else dis

            if name == 'r8_bb_inline_csr':
                # Cover expandCsr + bfsOuterLoop (preceding runCase, main, and CRT wrapper)
                # whether framed (baseline: 5 frames) or zero-frame (post-merge: 4 frames).
                bb_dis = '\n'.join(funcs[:-3]) if len(funcs) >= 4 else helpers_dis
                n_call = len((X64_CALL_RE if is_x64 else ARM64_BL_RE).findall(bb_dis))
                parts: list[str] = []
                if n_call > 0:
                    parts.append(f'call={n_call}')
                outer_dis = last_func_body(bb_dis)
                insns = parse_insns(outer_dis)
                if is_x64:
                    br_re = re.compile(r'\bj[a-z]+\s+0x([0-9a-fA-F]+)\b', re.I)
                    cap_re = re.compile(r'\b0x10\(%(?:rdi|rcx)\)', re.I)
                    reload_re = (
                        re.compile(r'\bmovq?\s+\(%r8\),\s*%[a-z0-9]+\b', re.I)
                        if target == 'windows-x64'
                        else re.compile(r'\bmovq?\s+\(%rdx\),\s*%[a-z0-9]+\b', re.I)
                    )
                    has_cmp_neg1 = bool(x64_cmp_neg1_re.search(outer_dis))
                    if not has_cmp_neg1:
                        parts.append('no-cmp-neg1')
                else:
                    br_re = re.compile(r'\bb(?:\.[a-z]+)?\s+0x([0-9a-fA-F]+)\b', re.I)
                    cap_re = re.compile(r'\[x0,\s*#0x10\]', re.I)
                    reload_re = None
                backs = [(a, int(m.group(1), 16)) for a, t in insns if (m := br_re.search(t)) and int(m.group(1), 16) < a]
                if not backs:
                    parts.append('no-loop')
                else:
                    lo_a = min(tgt for _, tgt in backs)
                    hi_a = max(src_a for src_a, _ in backs)
                    if reload_re is not None:
                        n_reload = sum(1 for a, t in insns if lo_a <= a <= hi_a and reload_re.search(t))
                        if n_reload > 0:
                            parts.append(f'reload={n_reload}')
                    # Innermost loop (shortest backward jump) must have 0 queue.cap reloads.
                    in_tgt, in_src = min(((tgt, src_a) for src_a, tgt in backs), key=lambda p: p[1] - p[0])
                    n_cap = sum(1 for a, t in insns if in_tgt <= a <= in_src and cap_re.search(t))
                    if n_cap > 0:
                        parts.append(f'inner-cap={n_cap}')
                if not parts:
                    status = 'INLINED-BB+ZERO-RELOAD+NO-INCAP' + ('+CMP-NEG1' if is_x64 else '')
                else:
                    status = f'BASELINE-R8({",".join(parts)})'
                    missing_r8.append(f'{target}:{name}:{",".join(parts)}')
                rows.append(f'  {target:13s} {info["format"]:8s} {name:22s} {info["text_size"]:5d} B  {status}')

            elif name == 'r8_call_loop_nopush' and target in ('linux-x64', 'macos-x64'):
                br_re = re.compile(r'\bj[a-z]+\s+0x([0-9a-fA-F]+)\b', re.I)
                loop_backs: list[tuple[int, int]] = []
                loop_insns: list[tuple[int, str]] = []
                for fdis in funcs[:-2]:
                    fins = parse_insns(fdis)
                    fbs = [(a, int(m.group(1), 16)) for a, t in fins if (m := br_re.search(t)) and int(m.group(1), 16) < a]
                    if fbs:
                        loop_insns = fins
                        loop_backs = fbs
                        break
                if not loop_backs:
                    status = 'BASELINE-R8(no-loop)'
                    missing_r8.append(f'{target}:{name}:no-loop')
                else:
                    lo_a = min(tgt for _, tgt in loop_backs)
                    hi_a = max(src_a for src_a, _ in loop_backs)
                    loop_pp = [t for a, t in loop_insns if lo_a <= a <= hi_a and x64_push_pop_re.search(t)]
                    if not loop_pp:
                        status = 'OK(no-push/pop-in-loop)'
                    else:
                        status = f'BASELINE-R8(push/pop={len(loop_pp)})'
                        missing_r8.append(f'{target}:{name}:push_pop={len(loop_pp)}')
                rows.append(f'  {target:13s} {info["format"]:8s} {name:22s} {info["text_size"]:5d} B  {status}')

        run_natively(work, name)


GUARD_SEN = 1000


def _guard_u64s(*xs: int) -> bytes:
    return struct.pack(f'<{len(xs)}Q', *(x & (2**64 - 1) for x in xs))


def _guard_f64s(*xs: float) -> bytes:
    return struct.pack(f'<{len(xs)}d', *xs)


def _guard_f64(x: float) -> int:
    """Bits of one f64."""
    return struct.unpack('<Q', struct.pack('<d', x))[0]


def _guard_rows(n: int, words: dict[int, int]) -> bytes:
    """n little-endian u64 words, zero except at the given indexes."""
    return _guard_u64s(*(words.get(i, 0) for i in range(n)))


_GUARD_ONE = 0x3ff0000000000000  # 1.0
_GUARD_ONES = (_guard_f64s(*[1.0] * 10),) * 2
_GUARD_TWOS = (_guard_f64s(*[2.0] * 10),) * 2


# name -> (source, [(args, expected value)]); `expected` is worked out by hand from the source, never
# taken from another Fire mode. A slice argument is bytes, or (bytes, bytes-after) when the kernel writes it.
GUARD_KERNELS: dict[str, tuple[str, list[tuple[tuple, int]]]] = {
    # x64 preheader probe: a guard on an accumulator is not a bound on the counter.
    'acc_guard': ('''
partial def main(i: u64, n: u64, acc: u64, x: u64) : u64 :=
  if i >= n then acc else
  if acc > 1000 then 7 else
  main(Bit.add(i, 1), n, Bit.add(acc, x), x)
''', [((0, 40, 0, 1), 40), ((0, 40, 0, 1000), 7), ((0, 3, 0, 1000), 7), ((0, 2, 0, 1000), 2000), ((0, 0, 5000, 1), 5000)]),
    # parseDecLoop: the digit and overflow guards read a byte loaded in the same iteration.
    'parse_dec': ('''
partial def main(s: Bytes, i: u64, stop: u64, acc: u64) : u64 :=
  if i >= stop || i >= byteLen(s) then acc else
  let c := byteGet(s, i);
  if c < 48 || c > 57 then 18446744073709551615 else
  let d := c - 48;
  if acc > 1844674407370955160 then 18446744073709551614 else
  main(s, i + 1, stop, acc * 10 + d)
''', [((b'', 0, 9, 0), 0), ((b'7', 0, 1, 0), 7), ((b'12345', 0, 5, 0), 12345), ((b'12345', 0, 3, 0), 123), ((b'12x45', 0, 5, 0), 2**64 - 1),
      ((b'18446744073709551609', 0, 20, 0), 18446744073709551609), ((b'99999999999999999999999', 0, 23, 0), 2**64 - 2)]),
    # The bound itself moves, and a guarded parameter changes only on the other tail.
    'moving_bound': ('''
partial def main(s: Bytes, i: u64, n: u64) : u64 :=
  if i >= n then 5 else
  if n > byteLen(s) then 9 else
  if byteGet(s, i) = 1 then main(s, Bit.add(i, 1), Bit.add(n, 100)) else
  main(s, Bit.add(i, 1), n)
''', [((bytes(16), 0, 16), 5), ((bytes(4) + b'\1' + bytes(11), 0, 8), 9), ((bytes(4), 0, 5), 9)]),
    'other_tail': ('''
partial def main(i: u64, n: u64, k: u64) : u64 :=
  if i >= n then k else
  if k > 1000 then 7 else
  if i = 4 then main(Bit.add(i, 1), n, 5000) else
  main(Bit.add(i, 1), n, k)
''', [((0, 4, 3), 3), ((0, 5, 3), 5000), ((0, 9, 3), 7), ((0, 9, 3000), 7)]),
    # Scaling the largest index may wrap; probing it must not admit a wild access.
    'scaled_wrap': ('''
partial def main(s: Bytes, i: u64, n: u64, acc: u64) : u64 :=
  if i >= n then acc else
  let o := Bit.shl(i, 3);
  if byteLen(s) < 8 || o > Bit.sub(byteLen(s), 8) then 7 else
  main(s, Bit.add(i, 1), n, Bit.add(acc, byteGet64(s, o)))
''', [((_guard_u64s(1, 2, 3), 0, 3, 0), 6), ((_guard_u64s(1, 2, 3), 0, 2**61 + 1, 0), 7), ((_guard_u64s(1, 2, 3), 0, 2**64 - 1, 0), 7)]),
    # Nothing behind an earlier exit may run early: a zero divisor, an out-of-range load.
    'spec_div': ('''
partial def main(i: u64, n: u64, d: u64, acc: u64) : u64 :=
  if i >= n then acc else
  if d = 0 then 3 else
  if acc / d > 100 then 9 else
  main(Bit.add(i, 1), n, d, Bit.add(acc, 1))
''', [((0, 5, 0, 0), 3), ((0, 5, 2, 0), 5), ((0, 900, 2, 0), 9)]),
    'spec_load': ('''
partial def main(s: Bytes, i: u64, n: u64, acc: u64) : u64 :=
  if i >= n then acc else
  if i < byteLen(s) then
    let c := byteGet(s, i) + 1;
    if c > 200 then 6 else main(s, i + 1, n, Bit.add(acc, c))
  else 77
''', [((b'\1\2\3', 0, 3, 0), 9), ((b'\1\2\3', 0, 1 << 40, 0), 77), ((b'\1\xff\3', 0, 3, 0), 6), ((b'', 0, 1 << 60, 0), 77)]),
    # A let bound above the header must be refreshed before the header and the exits read it.
    'header_let': ('''
partial def main(i: u64, acc: u64, k: u64, j: u64) : u64 :=
  let p := Bit.add(acc, 1);
  let q := Bit.add(p, k);
  if q > 1000 then p else
  main(Bit.add(i, 1), q, k, j)
''', [((0, 0, 1000, 0), 1), ((0, 0, 499, 0), 1001), ((0, 2000, 0, 0), 2001)]),
    # Packed axpy: both offsets are checked, the exit value is the guard's, state beyond the offsets survives.
    'axpy_guards': ('''
partial def main(c: MutBytes, b: Bytes, x: u64, y: u64, j: u64, n: u64, a: u64) : u64
  requires byteLen(c) >= 1032 && byteLen(b) >= 264
:=
  if j >= n then 0 else
  if x > 1024 || y > 256 then 5 else
  let w := byteSet64(c, x, Float.add(byteGet64(c, x), Float.mul(a, byteGet64(b, y))));
  main(c, b, Bit.add(x, 8), Bit.add(y, 8), Bit.add(j, 1), n, a)
''', [((( _guard_f64s(*([1.0] * 129)), _guard_f64s(*([3.0] * n + [1.0] * (129 - n)))), _guard_f64s(*([1.0] * 33)),
        0, 0, 0, n, 0x4000000000000000), 0) for n in (0, 1, 5, 7, 8, 9, 17, 33)]
     + [(((_guard_f64s(*([1.0] * 129)), _guard_f64s(*([3.0] * 33 + [1.0] * 96))), _guard_f64s(*([1.0] * 33)),
        0, 0, 0, 40, 0x4000000000000000), 5)]),
    'axpy_state': ('''
partial def main(c: MutBytes, b: Bytes, x: u64, y: u64, j: u64, a: u64, z: u64) : u64
  requires byteLen(c) >= 1032 && byteLen(b) >= 1032
:=
  if j >= 32 then z else
  if x > 1024 || y > 1024 then z else
  let w := byteSet64(c, x, Float.add(byteGet64(c, x), Float.mul(a, byteGet64(b, y))));
  main(c, b, Bit.add(x, 8), Bit.add(y, 8), Bit.add(j, 1), a, Bit.add(z, 3))
''', [(((_guard_f64s(*([1.0] * 129)), _guard_f64s(*([3.0] * 32 + [1.0] * 97))), _guard_f64s(*([1.0] * 129)),
        0, 0, 0, 0x4000000000000000, 0), 96)]),
    # Let-bound byte offsets: displacement folded once, a base with no later use still read from its register.
    'let_offset': ('''
partial def main(r: MutBytes, w: u64, f: u64) : u64
  requires byteLen(r) >= 176
:=
  if f = 0 then 0 else
  let o := Bit.add(Bit.and(w, 7), 1);
  let x := byteSet64(r, o, 72623859790382856);
  main(r, w, Bit.sub(f, 1))
''', [(((bytes(176), b'\0' * (o + 1) + bytes(range(8, 0, -1)) + b'\0' * (167 - o)), o, 1), 0) for o in range(8)]),
    'let_remat': ('''
partial def main(r: MutBytes, w0: u64, fuel: u64) : u64
  requires byteLen(r) >= 32768
:=
  if fuel = 0 then w0 else
  let w := byteGet64(r, Bit.and(w0, 4095) * 8);
  let op := Bit.and(w, 255);
  let a := Bit.and(Bit.shr(w, 8), 4095) * 8;
  let b := Bit.and(Bit.shr(w, 20), 4095) * 8;
  let c := Bit.and(Bit.shr(w, 32), 4095) * 8;
  if op = 0 then
    let x := byteSet64(r, a, Float.add(byteGet64(r, b), byteGet64(r, c)));
    main(r, Bit.add(w0, 1), fuel - 1)
  else w0
''', [(((_guard_u64s(256 + 2 * 1048576 + 3 * 4294967296, 0) + _guard_f64s(20.0, 3.0) + bytes(32736),
         _guard_u64s(256 + 2 * 1048576 + 3 * 4294967296) + _guard_f64s(23.0, 20.0, 3.0) + bytes(32736)), 0, 1), 1)]),
    'let_scaled32': ('''
partial def main(r: Bytes, x: u64, f: u64) : u64
  requires byteLen(r) >= 176
:=
  if f = 0 then x else
  let m := Bit.and(f, 7);
  let o := Bit.shl(m, 3);
  main(r, Bit.add(x, byteGet32(r, o)), Bit.sub(f, 1))
''', [((_guard_u64s(*range(100, 122)), 0, 3), 101 + 102 + 103)]),
    # The eighth integer argument arrives on the stack.
    'arg8_carry': ('''
partial def main(a: u64, b: u64, acc: u64, f: u64, w: u64, x: u64, k: u64, fl: u64) : u64 :=
  let m := acc;
  if f < 1 then m else
  main(a, b, k, Bit.sub(f, 1), w, x, fl, fl)
''', [((1, 2, 3, 0, 5, 6, 7, 8), 3), ((1, 2, 3, 1, 5, 6, 7, 8), 7), ((1, 2, 3, 2, 5, 6, 7, 8), 8), ((1, 2, 3, 9, 5, 6, 7, 8), 8)]),
    # ARM64: one hoisted length guard does not decide another, nor the same guard in a sibling arm.
    'second_length': ('''
partial def main(s: Bytes, t: Bytes, i: u64, n: u64, acc: u64) : u64 :=
  let q := Bit.add(i, 1);
  if byteLen(s) < 8 || i >= n then acc else
  if byteLen(t) < 16 || i > Bit.sub(byteLen(t), 8) then 7 else
  main(s, t, q, n, Bit.add(acc, byteGet64(t, i)))
''', [((bytes(8), b'\1\1', 0, 1, 5), 7), ((bytes(8), b'', 0, 1, 5), 7), ((bytes(1), bytes(16), 0, 1, 5), 5), ((bytes(8), b'\1' + bytes(15), 0, 9, 5), 6)]),
    'sibling_arms': ('''
partial def main(s: Bytes, t: Bytes, i: u64, n: u64, acc: u64) : u64 :=
  let q := Bit.add(i, 1);
  if i >= n then acc else
  if acc > 1000 then
    (if byteLen(t) < 16 || i > Bit.sub(byteLen(t), 8) then 0 else
    main(s, t, q, n, Bit.add(1, byteGet64(t, i))))
  else
    (if byteLen(t) < 16 || i > Bit.sub(byteLen(t), 8) then 0 else
    main(s, t, q, n, Bit.add(2, byteGet64(t, i))))
''', [((b'', b'\1\1', 0, 1, 5), 0), ((b'', b'\1\1', 0, 1, 5000), 0), ((b'', bytes(16), 0, 1, 5), 2), ((b'', bytes(16), 0, 1, 5000), 1), ((b'', bytes(16), 0, 99, 5), 0)]),
    # ARM64: the shortcut to an inner header must not step over a guard on another parameter.
    'outer_guard': ('''
partial def main(i: u64, n: u64, k: u64) : u64 :=
  if n <= i then
    if k > 255 then 0 else
    main(0, n, k)
  else
    2
''', [((99, 9, 5), 2), ((99, 9, 500), 0), ((3, 9, 5), 2)]),
    # ARM64: a third pinned slice, a parked product read as an argument, a float store through a reloaded base.
    'third_slice': ('''
partial def main(r: MutBytes, s: Bytes, t: Bytes, w: u64, f: u64) : u64
  requires byteLen(r) >= 176 && byteLen(s) >= 176 && byteLen(t) >= 176
:=
  if f = 0 then w else
  let h := byteGet64(t, 0);
  main(r, s, t, h, Bit.sub(f, 1))
''', [((bytes(176), bytes(176), _guard_u64s(77) + bytes(168), 1, 2), 77), ((bytes(176), bytes(176), _guard_u64s(77) + bytes(168), 1, 0), 1)]),
    'parked_product': ('''
partial def main(i: u64, k: u64, q: u64) : u64 :=
  if i != 5 then main(Bit.add(i, 1), Bit.mul(i, 24), k) else
  if q > 1000 then 0 else
  Bit.add(k, q)
''', [((5, 1, 2), 3), ((4, 1, 2), 97), ((3, 1, 2), 96 + 72), ((0, 1, 2), 96 + 72)]),
    'float_store_base': ('''
partial def main(s: MutBytes, i: u64) : u64
  requires byteLen(s) >= 176
:=
  let o := Bit.shl(Bit.and(i, 7), 3);
  let w := byteSet64(s, o, Float.mul(byteGet64(s, 8), byteGet64(s, Bit.add(Bit.and(i, 7), 16))));
  i
''', [(((_guard_f64s(9.0, 2.0) + b'\0' + _guard_f64s(3.5) + bytes(151),
         _guard_f64s(9.0, 7.0) + b'\0' + _guard_f64s(3.5) + bytes(151)), 1), 1)]),
    # State dispatch. A hop to an arm may drop neither the arm's own guards, nor their exit values, nor
    # a store the arm goes on to read; and only the dispatch chain itself provides hop targets.
    'arm_length_guard': ('''
partial def main(t: Bytes, i: u64, st: u64) : u64 :=
  if st = 0 then main(t, i, 1) else
  if st = 1 then
    (if byteLen(t) < 8 then 5 else
    main(t, byteGet64(t, 0), 2))
  else i
''', [((b'', 7, 0), 5), ((b'\1\1', 7, 0), 5), ((b'', 7, 1), 5), ((_guard_u64s(77), 7, 0), 77), ((_guard_u64s(77), 7, 9), 7)]),
    'arm_back_edge_guard': ('''
partial def main(t: Bytes, i: u64, st: u64) : u64 :=
  if st = 3 then
    if byteLen(t) < 16 then 0 else
    main(t, byteGet64(t, 8), 4)
  else
    if st = 4 then i else
    main(t, Bit.add(i, 1), 3)
''', [((b'', 7, 0), 0), ((b'\1', 7, 9), 0), ((b'', 7, 3), 0), ((_guard_u64s(9, 5), 7, 0), 5), ((b'', 7, 4), 7)]),
    'arm_reads_state': ('''
partial def main(s: Bytes, i: u64, st: u64) : u64 :=
  if st = 0 then main(s, i, st) else
  if byteLen(s) <= i then st else
  main(s, Bit.add(i, 1), 1)
''', [((bytes(3), 0, 2), 1), ((bytes(3), 3, 2), 2), ((b'', 0, 6), 6)]),
    'mixed_chain': ('''
partial def main(a: u64, b: u64) : u64 :=
  if a = 0 then (if b > 5 then 11 else main(3, b)) else
  if b = 1 then (if a > 5 then 12 else main(a, 7)) else
  if a = 4 then main(0, 1) else b
''', [((4, 0), 7), ((4, 2), 7), ((0, 1), 7), ((0, 6), 11), ((9, 1), 12), ((3, 2), 2)]),
    'nested_test': ('''
partial def main(i: u64, j: u64, st: u64) : u64 :=
  if st = 1 then
    if j > 3 then i else
    main(Bit.add(i, 1), Bit.add(j, 1), 2)
  else
    if j > 50 then
      if st = 1 then main(9, 0, 3) else main(Bit.add(i, 100), 0, 1)
    else
      if st = 2 then main(Bit.add(i, 10), j, 1) else
      if st = 3 then 33 else
      main(i, j, 1)
''', [((0, 0, 0), 44), ((0, 0, 1), 44), ((0, 0, 2), 54), ((0, 4, 1), 0), ((0, 51, 7), 144), ((0, 0, 3), 33)]),
    'hop_over_hop': ('''
partial def main(i: u64, st: u64) : u64 :=
  if st = 0 then main(i, 3) else
  if st = 8 then main(Bit.add(i, 1), 1) else
  if st = 3 then
    if i > 4 then i else
    main(Bit.add(i, 1), st)
  else
    main(i, 0)
''', [((3, 1), 5), ((0, 0), 5), ((9, 8), 10), ((7, 3), 7), ((0, 12), 5)]),
    'dead_hop_label': ('''
partial def main(i: u64, st: u64) : u64 :=
  if st = 0 then main(i, 1) else
  if i < 1 then 6 else
  main(Bit.sub(i, 1), st)
''', [((0, 4), 6), ((0, 0), 6), ((5, 0), 6), ((5, 1), 6)]),
    'only_free_state': ('''
partial def main(i: u64, st: u64) : u64 :=
  if st = 0 then main(Bit.add(i, 1), 1) else
  if st = 1 then main(Bit.add(i, 1), 2) else
  if st = 2 then main(Bit.add(i, 1), 9) else
  if st = 4 then main(Bit.add(i, 1), 5) else
  if st = 5 then main(Bit.add(i, 1), 6) else
  if st = 6 then main(Bit.add(i, 1), 7) else
  if st = 7 then main(Bit.add(i, 1), 8) else
  if i >= 12 then st else
  main(Bit.add(i, 1), 3)
''', [((0, 9), 3), ((11, 9), 3), ((12, 9), 9), ((11, 2), 9), ((0, 0), 3), ((9, 4), 8)]),
    # A parked parameter takes a literal; a counter advances by a parameter the same step replaces.
    'parked_literal': ('''
partial def main(s: Bytes, t: Bytes, i: u64, n: u64, j: u64, k: u64, st: u64) : u64 :=
  if k > 0 then main(s, t, i, n, j, 0, st) else
  if j > byteLen(t) then j else
  main(s, t, i, n, Bit.add(j, 1), k, 0)
''', [((b'\2\1', b'\0\1', 8, 1, 1, 0, 1), 3), ((b'\2\1', b'\0\1', 8, 1, 3, 0, 1), 3), ((b'\2\1', bytes(24), 8, 1, 3, 50, 1), 25)]),
    'step_by_param': ('''
partial def main(i: u64, acc: u64) : u64 :=
  if acc >= i then i else
  main(Bit.add(i, 1), Bit.add(acc, i))
''', [((1, 0), 3), ((5, 0), 7), ((5, 5), 5), ((100, 1), 101)]),
    # Products of a counter and a literal kept in a register: they belong to one counter, one factor.
    'copied_counter': ('''
partial def main(m: MutBytes, i: u64, j: u64, acc: u64) : u64
  requires byteLen(m) >= 280
:=
  if i >= 5 then acc else
  if j >= 5 then main(m, i + 1, i + 1, acc) else
  let s := byteSet64(m, j * 56, Bit.add(byteGet64(m, j * 56), 1));
  main(m, i, j + 1, Bit.add(acc, byteGet64(m, i * 56)))
''', [(((bytes(280), _guard_rows(35, {0: 1, 7: 2, 14: 3, 21: 4, 28: 5})), 0, 0, 0), 35)]),
    'two_factors': ('''
partial def main(m: MutBytes, i: u64, j: u64) : u64
  requires byteLen(m) >= 280
:=
  if i >= 1 then j else
  if j >= 4 then main(m, 1, j) else
  let s := byteSet64(m, j * 56, byteGet64(m, Bit.mul(j, 24)));
  main(m, i, Bit.add(j, 1))
''', [(((_guard_rows(35, {0: 5, 3: 6, 6: 7, 9: 8}), _guard_rows(35, {0: 5, 3: 6, 6: 7, 7: 6, 9: 8, 14: 7, 21: 8})), 0, 0), 4)]),
    # The register holding a loaded value or an address is busy until its last use, cached or not.
    'value_outlives_cache': ('''
partial def main(m: MutBytes, i: u64, j: u64, acc: u64) : u64
  requires byteLen(m) >= 352
:=
  if i >= 1 then acc else
  if j >= 2 then main(m, Bit.add(i, 1), 0, acc) else
  let v := byteGet64(m, 24);
  let s := byteSet64(m, Bit.mul(j, 24), 5);
  let w := byteGet64(m, 40);
  let t := byteSet64(m, 48, v);
  main(m, i, Bit.add(j, 1), Bit.add(acc, Bit.mul(v, Bit.add(w, 3))))
''', [(((_guard_rows(44, {3: 7, 5: 10}), _guard_rows(44, {0: 5, 3: 5, 5: 10, 6: 7})), 0, 0, 0), 182)]),
    'let_outlives_cache': ('''
partial def main(m: MutBytes, i: u64, j: u64, acc: u64) : u64
  requires byteLen(m) >= 128
:=
  if i >= 2 then acc else
  if j >= 2 then main(m, i + 1, 0, acc) else
  let p := j * 56;
  let v := if i > 0 && j > 0 then byteGet64(m, i * 24) else 5;
  let w := byteGet64(m, i * 40);
  main(m, i, j + 1, Bit.add(acc, Bit.add(Bit.mul(p, 3), Bit.add(v, w))))
''', [((_guard_rows(16, {0: 1, 3: 100, 5: 1000}), 0, 0, 0), 2453)]),
    'address_outlives_cache': ('''
partial def main(m: MutBytes, i: u64, j: u64) : u64
  requires byteLen(m) >= 128
:=
  if i > 0 then 0 else
  if j >= 2 then main(m, 1, j) else
  let s := byteSet64(m, Bit.mul(j, 56), (if i < 1 then byteGet64(m, Bit.mul(i, 56)) else 0));
  main(m, i, Bit.add(j, 1))
''', [(((_guard_rows(16, {0: 9, 7: 4}), _guard_rows(16, {0: 9, 7: 9})), 0, 0), 0)]),
    'rewound_product': ('''
partial def main(m: MutBytes, i: u64, j: u64, acc: u64) : u64
  requires byteLen(m) >= 72
:=
  if i >= 2 then acc else
  if j > 0 then main(m, Bit.add(i, 1), 0, Bit.add(acc, 1)) else
  let v := Float.add(byteGet64(m, Bit.mul(j, 56)), (if i < 1 then 0 else 4607182418800017408));
  main(m, i, 1, Bit.add(acc, v))
''', [((_guard_f64s(2.0, *[0.0] * 8), 0, 0, 0), 9225623836668461058)]),
    'temporary_index': ('''
partial def main(m: MutBytes, i: u64, j: u64, w: u64) : u64
  requires byteLen(m) >= 192
:=
  if i >= 1 then w else
  if j >= 2 then main(m, 1, j, w) else
  let s := byteSet64(m, ((i * 16) + 8), byteGet64(m, Bit.add(0, 8)));
  let t := byteSet64(m, ((j * 16) + 24), Bit.add(byteGet64(m, Bit.add(16, 24)), w));
  main(m, i, Bit.add(j, 1), w)
''', [(((_guard_rows(24, {1: 3, 3: 5, 5: 7}), _guard_rows(24, {1: 3, 3: 107, 5: 107})), 0, 0, 100), 100)]),
    # A field load leaves the inner loop only past that loop's own guard, never past an `if`, and
    # only if no store in the loop can hit it.
    'guarded_field': ('''
partial def main(m: MutBytes, i: u64, j: u64) : u64
  requires byteLen(m) >= 128
:=
  if i >= 4095 then 0 else
  if j >= 4 then main(m, i + 1000, 0) else
  let v := if i >= 1 then 0 else byteGet64(m, i * 3584);
  let s := byteSet64(m, j * 24 + 8, Float.add(v, byteGet64(m, j * 24)));
  main(m, i, j + 1)
''', [(((_guard_f64s(*[1.0] * 16), _guard_f64s(*[1.0] * 16)), 0, 0), 0),
      (((_guard_f64s(3.0, 9.0, *[1.0] * 14), _guard_f64s(3.0, 3.0, *[1.0] * 14)), 0, 0), 0)]),
    'zero_trip_field': ('''
partial def main(m: MutBytes, i: u64, j: u64) : u64
  requires byteLen(m) >= 128 && (i < 1 || j >= 4)
:=
  if i >= 4095 then 0 else
  if j >= 4 then (if i >= 1 then main(m, 4095, j) else main(m, 4000, 9)) else
  let v := Float.add(byteGet64(m, i * 3584), byteGet64(m, j * 24));
  let s := byteSet64(m, j * 24 + 8, v);
  main(m, i, j + 1)
''', [(((_guard_f64s(*[1.0] * 16), _guard_f64s(1.0, 2.0, 1.0, 1.0, 2.0, 1.0, 1.0, 2.0, 1.0, 1.0, 2.0, *[1.0] * 5)), 0, 0), 0)]),
    'aliased_field': ('''
partial def main(m: MutBytes, i: u64, j: u64, k: u64) : u64
  requires byteLen(m) >= 192
:=
  if i >= 1 then 0 else
  if j >= 2 then main(m, 1, j, k) else
  if k >= 1 then main(m, i, Bit.add(j, 1), k) else
  let s := byteSet64(m, (Bit.mul(i, 16) + 16), 0);
  let t := byteSet64(m, (j * 16), byteGet64(m, Bit.mul(j, 16)));
  main(m, i, j, 1)
''', [(((_guard_rows(24, {0: 1, 2: 7, 4: 9}), _guard_rows(24, {0: 1, 4: 9})), 0, 1, 0), 0),
      (((_guard_rows(24, {0: 1, 2: 7, 4: 9}), _guard_rows(24, {0: 1, 4: 9})), 0, 0, 0), 0)]),
    # ARM64 NEON axpy: base+offset and j+8 wrap, so a rejected start must not reach the vector loop.
    'axpy_start': ('''
partial def main(c: MutBytes, b: MutBytes, x: u64, y: u64, j: u64, a: u64) : u64
  requires byteLen(c) >= 80 && byteLen(b) >= 80
:=
  if j >= 16 then 0 else
  if (x > 64 || y > 64) then 0 else
  let w := byteSet64(c, x, Float.add(Float.mul(a, byteGet64(b, y)), byteGet64(c, x)));
  main(c, b, Bit.add(x, 8), Bit.add(y, 8), Bit.add(j, 1), a)
''', [((_GUARD_ONES, _GUARD_TWOS, 2**64 - 8, 0, 0, _GUARD_ONE), 0), ((_GUARD_ONES, _GUARD_TWOS, 0, 2**64 - 8, 0, _GUARD_ONE), 0),
      ((_GUARD_ONES, _GUARD_TWOS, 0, 0, 2**64 - 7, _GUARD_ONE), 0), ((_GUARD_ONES, _GUARD_TWOS, 72, 0, 0, _GUARD_ONE), 0),
      (((_GUARD_ONES[0], _guard_f64s(*[3.0] * 9, 1.0)), _GUARD_TWOS, 0, 0, 0, _GUARD_ONE), 0),
      (((_GUARD_ONES[0], _guard_f64s(*[3.0] * 3, *[1.0] * 7)), _GUARD_TWOS, 0, 0, 13, _GUARD_ONE), 0)]),
    # x64: a let spilled to XMM inside the second operand of `||` is still in its GPR when that is skipped.
    'skipped_spill': ('''
partial def main(s: Bytes, t: Bytes, i: u64, n: u64, acc: u64, q: u64, z: u64) : u64 :=
  let p1 := 0;
  let p2 := 0;
  if i > 0 then n else
  let v3 := 1;
  if (p2 >= 0 || p1 > byteGet(s, 0)) then v3 else
  main(s, t, i, n, byteLen(t), q, z)
''', [((b'\2\3', b'7', 0, 10, 7, 8, 8), 1), ((b'\2\3', b'7', 1, 10, 7, 8, 8), 10)]),
    # x64: a literal operand must not end the search for a parameter among its siblings.
    'literal_sibling': ('''
partial def main(s: Bytes, i: u64, acc: u64) : u64 :=
  let p1 := Bit.add(0, i);
  if i >= byteLen(s) then acc else
  let v2 := byteGet(s, i);
  if v2 > 1 then p1 else
  main(s, 0, acc)
''', [((bytes((2, 1, 0, 2, 1, 1)), 5, 256), 0), ((bytes((2, 1, 0, 2, 1, 1)), 3, 256), 3), ((b'\2', 9, 256), 256)]),
    # x64: a label can sit between two trailing jumps, so only the last of them may be dropped.
    'stacked_jumps': ('''
partial def main(acc: u64, q: u64) : u64 :=
  let v1 := 0;
  if acc >= q then main(acc, q) else
  if v1 != 1 then v1 else
  if v1 > 0 then 0 else
  main(acc, q)
''', [((0, 1), 0), ((7, 9), 0)]),
    # x64: two owners of one register (a copied parameter, a let alias, a staged tail argument) are each
    # carried on when it is overwritten or spilled, not only the oldest.
    'alias_home': ('''
partial def main(i: u64, n: u64, r: u64) : u64 :=
  if i >= n then r else
  let v := n;
  let w := (if i < n then 0 else v);
  main(Bit.add(i, 1), n, (if n <= w then 0 else 1))
''', [((0, 5, 100), 1), ((5, 5, 100), 100), ((0, 1, 100), 1)]),
    'staged_spill': ('''
partial def main(i: u64, n: u64, a: u64, r: u64, b: u64, c: u64, d: u64) : u64 :=
  if i >= n then r else
  let v1 := 5;
  let v2 := r;
  let v3 := 0;
  let v4 := 0;
  let v5 := Bit.mul(b, r);
  main(Bit.add(i, 1), n, v2, v1, Bit.add(r, v4), Bit.or(0, v5), (if v3 <= 0 then b else 0))
''', [((0, 4, 0, 8, 2, 3, 7), 5), ((0, 1, 0, 8, 2, 3, 7), 5), ((4, 4, 0, 8, 2, 3, 7), 8)]),
    'alias_let': ('''
partial def main(i: u64, n: u64, a: u64, b: u64, c: u64, d: u64, e: u64, r: u64) : u64 :=
  if i >= n then r else
  let v := e;
  let w := v;
  let x := (if d > e then b else v);
  main(Bit.add(i, 1), n, a, b, c, d, x, Bit.sub((if w = r then 1 else a), Bit.xor(r, c)))
''', [((0, 1, 50, 100, 2, 200, 2, 100), 2**64 - 52), ((0, 1, 50, 100, 2, 200, 9, 9), 2**64 - 10), ((0, 2, 50, 100, 2, 200, 2, 100), 100),
      ((0, 5, 11117045993385471550, 100, 2, 18421223474997268854, 2, 100), 2**64 - 105)]),
    # x64: code given up on is rewound together with the register moves it made.
    'rewound_spill': ('''
partial def main(s: Bytes, i: u64, r: u64, n: u64, a: u64, t: Bytes, b: u64) : u64
  requires byteLen(s) >= 2 && byteLen(t) >= 2
:=
  if i >= n then r else
  let v1 := a;
  let v2 := 1;
  let v4 := i;
  let v5 := (if n >= v2 then v4 else b);
  if Bit.xor(Bit.add(v2, v1), Bit.sub(a, (if n != b then 0 else 2))) > Bit.sub(0, v4) then 0 else
  main(s, 0, r, n, v5, t, b)
''', [((b'\1\xff\7', 0, 100, 5, 100, b'\2\2\7', 2**64 - 1), 0), ((b'\1\2', 9, 100, 5, 100, b'\3\4', 7), 100)]),
    # x64: an index scratch must not be the base just reloaded from the stack.
    'stacked_base': ('''
partial def main(n: u64, a: u64, i: u64, r: u64, t: Bytes, b: u64, c: u64, s: Bytes) : u64
  requires byteLen(s) >= 2 && byteLen(t) >= 2
:=
  if i >= n then r else
  let v1 := 0;
  let v2 := (if b = b then r else r);
  let v3 := Bit.add(v2, b);
  main(n, a, Bit.add(i, 1), Bit.add(v2, r), t, byteGet(s, 0), (if (if v1 = a then 0 else v3) > r then 0 else 0), s)
''', [((5, 1 << 33, 0, 1, b'\2\0\7\1', 100, 1 << 33, b'\7\7'), 32), ((3, 0, 0, 5, b'\2\0', 1, 1, b'\1\2'), 40)]),
    'nested_skip': ('''
partial def main(s: Bytes, a: u64, b: u64, c: u64, d: u64, e: u64, f: u64) : u64
  requires byteLen(s) >= 2
:=
  let v1 := a;
  let v2 := d;
  let v3 := 0;
  if 1 > e then c else
  let v4 := 0;
  if (d <= v2 && (if 1 <= v4 then v3 else byteGet(s, 0)) <= (if c > v1 then v2 else 0)) then 0 else
  main(s, 0, b, c, d, v1, f)
''', [((b'\7\xff', 0, 5, 7, 5, 9, 100), 7), ((b'\7\xff', 0, 5, 7, 9, 9, 100), 0), ((b'\0\0', 8, 5, 7, 5, 9, 100), 0)]),
    # x64: the store to the stacked eighth parameter, and those after it, need a scratch register or a refusal.
    'stacked_commit': ('''
partial def main(i: u64, n: u64, a: u64, b: u64, c: u64, d: u64, e: u64, r: u64) : u64 :=
  if i >= n then r else
  let v1 := b;
  let v2 := (if e <= i then c else i);
  let v4 := (if c = c then v1 else i);
  let v5 := (if c != 0 then a else v2);
  let v6 := (if 0 > c then e else e);
  main(1, n, a, (if 0 != b then (if e > v5 then a else 0) else (if v6 <= i then a else 0)), (if c = v4 then v2 else v4), d, b, 0)
''', [((0, 1, 2, 3, 5, 0, 1 << 33, 1), 0), ((1, 1, 2, 3, 5, 0, 1 << 33, 6), 6)]),
    # x64: a promoted ByteBuf length lives in a register that a push advances; a let keeps the value it read.
    'buf_len_let': ('''
partial def lp(b: ByteBuf, s: Bytes, i: u64, n: u64) : ByteBuf
  requires byteLen(s) <= 1024
:=
  if byteLen(s) + 8 > byteBufCap(b) then b else
  if i >= n || byteBufLen(b) > byteLen(s) then b else
  let v := byteBufLen(b);
  let b1 := byteBufPush64(b, 5);
  let b2 := if byteBufLen(b1) >= 8 then byteBufSet64(b1, 0, v) else b1;
  lp(b2, s, Bit.add(i, 1), n)

partial def main(s: Bytes, n: u64, k: u64) : u64
  requires byteLen(s) <= 1024 && k <= 8
:=
  let b := lp(byteBufReserve(byteBuf(0), 2048), s, 0, n);
  let r := if byteBufLen(b) >= k * 8 + 8 then byteBufGet64(b, k) else 99;
  let d := byteBufDrop(b);
  r
''', [((bytes(64), 5, 0), 32), ((bytes(64), 1, 0), 0), ((bytes(64), 5, 4), 5), ((bytes(64), 5, 5), 99), ((bytes(16), 9, 0), 16)]),
    'buf_len_arg': ('''
partial def lp(b: ByteBuf, s: Bytes, i: u64, n: u64, p: u64) : ByteBuf
  requires byteLen(s) <= 1024
:=
  if byteLen(s) + 8 > byteBufCap(b) then b else
  if i >= n || byteBufLen(b) > byteLen(s) then b else
  let v := byteBufLen(b);
  lp(byteBufPush64(b, p), s, Bit.add(i, 1), n, v)

partial def main(s: Bytes, n: u64, k: u64) : u64
  requires byteLen(s) <= 1024 && k <= 8
:=
  let b := lp(byteBufReserve(byteBuf(0), 2048), s, 0, n, 77);
  let r := if byteBufLen(b) >= k * 8 + 8 then byteBufGet64(b, k) else 99;
  let d := byteBufDrop(b);
  r
''', [((bytes(64), 5, 0), 77), ((bytes(64), 5, 1), 0), ((bytes(64), 5, 2), 8), ((bytes(64), 5, 4), 24), ((bytes(64), 5, 5), 99)]),
    # Both: a value-if, and on ARM64 the overflow idiom, may reuse the home of a parameter only when no copy
    # of it and no later expression still reads that home.
    'copied_param': ('''
partial def main(i: u64, n: u64, a: u64, b: u64) : u64 :=
  if i >= n then b else
  let v := a;
  let w := (if i < b then 7 else a);
  main(Bit.add(i, 1), n, w, Bit.add(v, b))
''', [((0, 1, 3, 2**64 - 1), 2), ((0, 5, 4, 9), 41), ((0, 1, 3, 0), 3)]),
    'overflow_test': ('''
partial def main(i: u64, n: u64, a: u64, b: u64) : u64 :=
  if i >= n then a else
  let s := Bit.add(a, b);
  if s < a then a else
  main(Bit.add(i, 1), n, Bit.add(a, 1), s)
''', [((0, 1, 3, 2**64 - 1), 3), ((0, 5, 4, 9), 9), ((0, 0, 4, 9), 4)]),
    # Float homes move in parallel too: a swap, a shift, and a result placed early in a home still read.
    'float_swap': ('''
partial def main(i: u64, n: u64, a: u64, b: u64) : u64 :=
  if i >= n then Float.sub(a, b) else
  main(Bit.add(i, 1), n, b, a)
''', [((0, k, _guard_f64(5.0), _guard_f64(3.0)), _guard_f64(-2.0 if k % 2 else 2.0)) for k in range(4)]),
    'float_shift': ('''
partial def main(i: u64, n: u64, a: u64, b: u64, c: u64) : u64 :=
  if i >= n then Float.add(a, b) else
  let x := Float.add(Float.mul(a, b), c);
  main(Bit.add(i, 1), n, x, a, c)
''', [((0, 1, *map(_guard_f64, (3.0, 5.0, 7.0))), _guard_f64(25.0)), ((0, 2, *map(_guard_f64, (3.0, 5.0, 7.0))), _guard_f64(95.0))]),
    'float_early_home': ('''
partial def main(i: u64, n: u64, a: u64, b: u64, c: u64) : u64 :=
  if i >= n then Float.add(a, b) else
  let x := Float.mul(c, c);
  let y := Float.add(a, x);
  main(Bit.add(i, 1), n, x, y, c)
''', [((0, 1, *map(_guard_f64, (3.0, 5.0, 7.0))), _guard_f64(101.0)), ((0, 2, *map(_guard_f64, (3.0, 5.0, 7.0))), _guard_f64(147.0))]),
    # x64: a copy keeps the XMM of the let it copies after that let is dead.
    'float_copy': ('''
partial def main(i: u64, n: u64, a: u64, b: u64) : u64 :=
  if i >= n then Float.add(b, 0) else
  let v := Float.add(0, a);
  let w := v;
  main(Bit.add(i, 1), n, Float.add(n, w), a)
''', [((0, 1, _guard_f64(3.0), 0), _guard_f64(3.0)), ((0, 2, _guard_f64(3.0), 0), _guard_f64(3.0)), ((0, 6, 1, 0), 31)]),
    # x64: `if x = 0 then 0 else x - 1` borrows only at 0; the eighth parameter has no register to do it in.
    'saturating_step': ('''
partial def main(i: u64, n: u64, a: u64, b: u64) : u64 :=
  if i >= n then b else
  main(Bit.add(i, 1), n, Bit.and(i, (if a = 0 then 0 else Bit.sub(a, 1))), a)
''', [((1, 5, 100, 100), 0), ((0, 1, 9, 5), 9), ((7, 9, 1, 5), 0), ((7, 10, 0, 5), 0)]),
    'saturating_swap': ('''
partial def main(i: u64, n: u64, a: u64, b: u64) : u64 :=
  if i >= n then b else
  main(Bit.add(i, 1), n, b, (if a = 0 then 0 else Bit.sub(a, 1)))
''', [((0, 1, a, 9), max(a - 1, 0)) for a in (0, 1, 2, 5)] + [((0, 2, 7, b), max(b - 1, 0)) for b in (0, 1, 2)]),
    'saturating_stacked': ('''
partial def main(i: u64, n: u64, a: u64, b: u64, c: u64, d: u64, r: u64, k: u64) : u64 :=
  if i >= n then r else
  let v := k;
  main(Bit.add(i, 1), n, a, b, c, d, Bit.add(v, (if k = 0 then 0 else Bit.sub(k, 1))), k)
''', [((0, 3, 2, 3, 4, 5, 6, 9), 17), ((0, 3, 2, 3, 4, 5, 6, 0), 0), ((0, 3, 2, 3, 4, 5, 6, 1), 1), ((3, 3, 2, 3, 4, 5, 6, 1), 6)]),
    # x64: a comparison used as a value writes only its destination. The four outcomes are 0, 1, 2 and 3.
    'compare_value': ('''
partial def main(i: u64, n: u64, a: u64, b: u64, r: u64) : u64 :=
  if i >= n then r else
  let z := 0;
  if Float.cmp(a, b) = 0 then z else
  main(Bit.add(i, 1), n, a, b, Bit.add(z, Bit.add(Bit.shl(Float.cmp(a, b), 4), Float.cmp(b, a))))
''', [((0, 2, _guard_f64(x), _guard_f64(y), 9), w) for x, y, w in ((1.0, 2.0, 0), (2.0, 1.0, 32), (2.0, 2.0, 17), (float('nan'), 2.0, 51))]),
    'compare_beside': ('''
partial def main(m: MutBytes, i: u64, n: u64, a: u64, b: u64) : u64
  requires byteLen(m) >= 64
:=
  if i >= n then b else
  let z := 0;
  if Float.cmp(b, b) = 0 then z else
  main(m, Bit.add(i, 1), n, z, a)
''', [(((bytes(64), bytes(64)), 0, n, _guard_f64(3.0), _guard_f64(5.0)), w) for n, w in ((0, _guard_f64(5.0)), (1, _guard_f64(3.0)), (2, 0), (5, 0))]),
    # x64: setting a bit in place gives no result, so it is only for a store whose result is unused, and
    # only j >> 3 is the byte of bit j.
    'bit_set_result': ('''
partial def main(s: MutBytes, j: u64, k: u64) : u64 :=
  if j < 3 then k else
  let i := Bit.shr(j, 3);
  if i >= byteLen(s) then 999 else
  let u := byteSet(s, i, Bit.or(byteGet(s, i), Bit.shl(1, Bit.and(j, 7))));
  main(s, Bit.sub(j, 1), Bit.add(Bit.mul(k, 3), u))
''', [(((bytes((x * 37 + 11) & 255 for x in range(16)), bytes.fromhex('fb33557a9fc4e90e33587da2c7ec1136')), 9, 2), 73076),
      (((bytes((x * 37 + 11) & 255 for x in range(16)), bytes.fromhex('fbff577a9fc4e90e33587da2c7ec1136')), 18, 1), 1974918038)]),
    'bit_set_minus': ('''
partial def main(s: MutBytes, j: u64, k: u64) : u64 :=
  if j < 3 then k else
  let i := j - 3;
  if i >= byteLen(s) then 999 else
  let u := byteSet(s, i, Bit.or(byteGet(s, i), Bit.shl(1, Bit.and(j, 7))));
  main(s, Bit.sub(j, 1), Bit.add(Bit.mul(k, 3), 1))
''', [(((bytes((x * 37 + 11) & 255 for x in range(16)), bytes.fromhex('0b30757a9fc5eb0e33587da2c7ec1136')), 9, 2), 5467),
      (((bytes((x * 37 + 11) & 255 for x in range(16)), bytes.fromhex('0b30757a9fc5eb0e3b587de2c7ed1336')), 18, 1), 64570081)]),
    # ARM64: a loaded word must not be parked in the register that holds the address of the store it is for.
    'store_address': ('''
partial def main(m: MutBytes, i: u64, j: u64, k: u64) : u64
  requires byteLen(m) >= 64
:=
  if i > 0 then 0 else
  if j >= 1 then main(m, 1, j, k) else
  if k > 0 then main(m, i, 1, k) else
  let u := byteSet64(m, Bit.add(j * 56, 40), Float.mul((if j < 1 then byteGet64(m, 40) else 0), 4611686018427387904));
  main(m, i, j, 1)
''', [(((struct.pack('<8d', *range(8)), struct.pack('<8d', 0, 1, 2, 3, 4, 10, 6, 7)), 0, 0, 0), 0),
      (((struct.pack('<8d', *range(8)), struct.pack('<8d', *range(8))), 0, 0, 1), 0)]),
    # ARM64: a comparison constant loaded in one arm is not loaded in the other.
    'compare_constant': ('''
partial def main(i: u64, n: u64, a: u64, b: u64, k: u64) : u64 :=
  if i >= n then Float.add(a, 0) else
  let v := a;
  let o := Bit.add(k, n);
  if o < k then Float.sub(a, (if Float.cmp(0, 13830554455654793216) = 1 then v else 0)) else
  main(Bit.add(i, 1), n, (if Float.cmp(v, 13830554455654793216) = 0 then 0 else b), b, k)
''', [((0, 4, _guard_f64(-0.5), _guard_f64(-0.75), 1), _guard_f64(-0.75)), ((0, 4, _guard_f64(-2.0), _guard_f64(-0.75), 1), _guard_f64(-0.75)),
      ((0, 1, _guard_f64(-2.0), _guard_f64(-0.75), 1), 0), ((0, 1, _guard_f64(-2.0), _guard_f64(-0.75), 2**64 - 1), _guard_f64(-2.0))]),
}


def _guard_c_driver(names: list[str]) -> str:
    """One process per case, guard pages after every slice: an access past the end is a crash, not luck."""
    decls, calls = [], []
    for name in names:
        src = GUARD_KERNELS[name][0]
        params = re.search(r'main\(([^)]*)\)', src).group(1).split(',')
        kinds = ['s' if 'Bytes' in p else 'u' for p in params]
        decls.append(f'extern R guard_{name}({", ".join("const S*" if k == "s" else "uint64_t" for k in kinds)});')
        args = ', '.join(f'&s[{i}]' if k == 's' else f'u[{i}]' for i, k in enumerate(kinds))
        calls.append(f'  if(!strcmp(k,"{name}"))return guard_{name}({args});')
    return '\n'.join([
        '#include <stdint.h>', '#include <stdio.h>', '#include <stdlib.h>', '#include <string.h>',
        '#include <unistd.h>', '#include <sys/mman.h>',
        'typedef struct{uint64_t value,ok;}R; typedef struct{unsigned char*ptr;uint64_t len;}S;',
        *decls,
        'static R call(const char*k,const S*s,const uint64_t*u){', *calls, '  _exit(90);}',
        r'''
int main(int argc,char**argv){
  S s[8]={{0}}; uint64_t u[8]={0}; long page=sysconf(_SC_PAGESIZE);
  for(int i=2;i<argc&&i<10;i++){
    if(argv[i][0]!='b'){u[i-2]=strtoull(argv[i],0,10);continue;}
    size_t n=strlen(argv[i]+1)/2,m=(n+page-1)/page*page;
    unsigned char*p=mmap(0,m+page,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANON,-1,0);
    if(p==MAP_FAILED||mprotect(p+m,page,PROT_NONE))return 91;
    p+=m-n; for(size_t j=0;j<n;j++){const char*h=argv[i]+1+2*j; p[j]=(h[0]%32+9*(h[0]>57))%16<<4|(h[1]%32+9*(h[1]>57))%16;}
    s[i-2]=(S){p,n};
  }
  alarm(5);
  R r=call(argv[1],s,u);
  printf("%llu %llu",(unsigned long long)r.value,(unsigned long long)r.ok);
  for(int i=2;i<argc&&i<10;i++)if(argv[i][0]=='b'){putchar(' ');putchar('b');for(uint64_t j=0;j<s[i-2].len;j++)printf("%02x",s[i-2].ptr[j]);}
  return 0;
}''',
    ])


def guard_native_targets() -> list[tuple[str, list[str], list[str]]]:
    """(target, compiler, launcher) for every target this host can execute."""
    system, machine = platform.system(), platform.machine()
    if system == 'Darwin' and machine == 'arm64':
        out = [('macos-arm64', ['cc', '-arch', 'arm64'], [])]
        if subprocess.run(['arch', '-x86_64', 'true'], capture_output=True).returncode == 0:
            out.append(('macos-x64', ['cc', '-arch', 'x86_64'], ['arch', '-x86_64']))
        return out
    if system == 'Linux' and machine in ('x86_64', 'amd64'):
        out = [('linux-x64', ['cc'], [])]
        qemu, cross = shutil.which('qemu-aarch64-static') or shutil.which('qemu-aarch64'), shutil.which('aarch64-linux-gnu-gcc')
        if qemu and cross:
            out.append(('linux-arm64', [cross, '-static'], [qemu]))
        return out
    if system == 'Linux' and machine in ('aarch64', 'arm64'):
        return [('linux-arm64', ['cc'], [])]
    return []


def innermost_loops(body: str) -> list[str]:
    """Text of each backward-branch range that contains no other one."""
    insns = parse_insns(body)
    br_re = re.compile(r'\b(?:j[a-z]+|b(?:\.[a-z]+)?|cbn?z\s+[xw]\d+,|tbn?z\s+[xw]\d+,\s*#\w+,)\s+(?:0x)?([0-9a-fA-F]+)\b', re.I)
    spans = [(int(m.group(1), 16), a) for a, t in insns if (m := br_re.search(t)) and int(m.group(1), 16) <= a]
    inner = [s for s in spans if not any(o != s and s[0] <= o[0] and o[1] <= s[1] for o in spans)]
    return ['\n'.join(t for a, t in insns if lo <= a <= hi) for lo, hi in inner]


def run_guard_tests(firec: Path, dis_cmd: list[str], work: Path, rows: list[str]) -> None:
    """A guard may leave a loop only when no iteration can change what it decides."""
    imm_re = re.compile(rf'[$#](?:0x0*{GUARD_SEN:x}|{GUARD_SEN})\b', re.I)
    native = {t: (cc, run) for t, cc, run in guard_native_targets()}
    for target in TARGETS:
        objs = []
        for name, (src, _) in GUARD_KERNELS.items():
            obj, info = compile_obj(firec, work, f'guard-{name}', src, target, ['--lib', f'guard_{name}'])
            objs.append(obj)
            if name != 'acc_guard':
                continue
            loops = innermost_loops(extract_loop_body(disassemble(dis_cmd, obj), f'guard_{name}'))
            assert loops, f'{target} {name}: no loop found'
            for loop in loops:
                assert imm_re.search(loop), f'{target} {name}: a loop runs without the acc > {GUARD_SEN} guard:\n{loop}'
            rows.append(f'  {target:13s} {info["format"]:8s} {name:22s} {info["text_size"]:5d} B  GUARD-IN-EVERY-LOOP({len(loops)})')
        if target not in native:
            continue
        cc, launch = native[target]
        driver, exe = work / 'guard-driver.c', work / f'guard-{target}'
        driver.write_text(_guard_c_driver(list(GUARD_KERNELS)))
        subprocess.run([*cc, '-std=gnu11', '-O1', str(driver), *map(str, objs), str(ROOT / 'runtime' / 'os.c'),
                        str(ROOT / 'runtime' / 'heap.c'), '-o', str(exe)], check=True)
        total, bad = 0, []
        for name, (_, cases) in GUARD_KERNELS.items():
            for args, want in cases:
                before = [a[0] if isinstance(a, tuple) else a for a in args]
                after = [a[1] if isinstance(a, tuple) else a for a in args]
                argv = ['b' + a.hex() if isinstance(a, bytes) else str(a) for a in before]
                expect = ' '.join([str(want), '1', *('b' + a.hex() for a in after if isinstance(a, bytes))])
                res = subprocess.run([*launch, str(exe), name, *argv], capture_output=True, text=True, timeout=30)
                total += 1
                if res.returncode != 0 or res.stdout != expect:
                    shown = [a if len(a) < 48 else a[:45] + '...' for a in argv]
                    got = f'exit {res.returncode}' if res.returncode else res.stdout[:80]
                    bad.append(f'{name}({", ".join(shown)}): got {got}, want {expect[:80]}')
        assert not bad, f'{target}: {len(bad)}/{total} guard cases wrong:\n  ' + '\n  '.join(bad)
        rows.append(f'  {target:13s} {"native":8s} {"guard soundness":22s} {total:5d} cases ({len(GUARD_KERNELS)} kernels) OK')
    if 'linux-arm64' not in native and 'macos-arm64' not in native:
        print('SKIP native ARM64 guard cases (needs an ARM64 host, or qemu-aarch64 with aarch64-linux-gnu-gcc)')
    if not native:
        print(f'SKIP native guard cases on {platform.system()} {platform.machine()}')


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--firec', type=Path, default=DEFAULT_FIREC,
                        help='Path to firec binary (default: .fire-build/firec)')
    parser.add_argument('--require-regloop', action='store_true',
                        help='Strictly assert zero-frame bfs4slice, 4 pinned ARM64 slices, non-self orq, and NEON fill64.')
    parser.add_argument('--require-r4', action='store_true',
                        help='Strictly assert Round 4 passes (SIB scale-8, 32B SSE2 fill64, zero-call inline leaf loops, zero XMM spills, short-circuit || without cset).')
    parser.add_argument('--require-r5', action='store_true',
                        help='Strictly assert Round 5 passes (cold-exit branch inversion, x64 4-slice unboxing across inlined loops, ARM64 14-let reclamation, value-if store arms, x64 CMOVcc).')
    parser.add_argument('--require-r6', action='store_true',
                        help='Strictly assert Round 6 passes (coalesced empty-else value-if chain, x64 memory-operand imm8 compare fusion without 128 sign-ext bug, SysV callee-saved homes, and 8-arg stack safety).')
    parser.add_argument('--require-r7', action='store_true',
                        help='Strictly assert Round 7 passes (linear ByteBuf zero-frame push64/trunc/deg>3 loops + exit writeback + fallback without cap guard / wrapping Bit.add, x64 1-insn addq $1, and r13/r14-before-r12 SIB indexing).')
    parser.add_argument('--require-r8', action='store_true',
                        help='Strictly assert Round 8 passes (scale-8 alias transitive liveness, zero-frame promoted-ByteBuf expandCsr inlining with zero reloads and cmpq $-1 fusion, and zero pushq/popq inside call-per-iteration loops on linux-x64/macos-x64).')
    args = parser.parse_args()

    firec = args.firec.resolve()
    if not firec.is_file():
        print(f'ERROR: firec not found at {firec}', file=sys.stderr)
        return 1
    dis_cmd = find_disassembler()
    check_cold_exit_layouts()

    (ROOT / '.fire-build').mkdir(exist_ok=True)
    missing_opt: list[str] = []
    missing_r4: list[str] = []
    missing_r5: list[str] = []
    missing_r6: list[str] = []
    missing_r7: list[str] = []
    missing_r8: list[str] = []
    objs: dict[tuple[str, str], Path] = {}
    rows: list[str] = []

    with tempfile.TemporaryDirectory(dir=ROOT / '.fire-build', prefix='regloop-bugs-') as td:
        work = Path(td)
        for target in TARGETS:
            is_x64 = target in X64_TARGETS
            fmt = ''

            # 1. loop_swap (--system)
            sw_obj, sw_info = compile_obj(firec, work, 'loop_swap-sys', SYS_KERNELS['loop_swap'], target, ['--system', 'sys_loop_swap'])
            objs[(target, 'loop_swap-sys')] = sw_obj
            fmt = sw_info['format']
            sw_ops = instruction_operands(disassemble(dis_cmd, sw_obj))
            if target == 'windows-x64':
                assert not XMM_NONVOL_RE.findall(sw_ops), f'windows-x64 loop_swap touched nonvolatile XMM regs'
            elif not is_x64:
                assert not ARM64_X18_RE.findall(sw_ops), f'{target} loop_swap touched x18'
                assert not ARM64_VN_RE.findall(sw_ops), f'{target} loop_swap touched v8..v15'

            # 2. Checked --lib / --lib-reference kernels
            for key, src in LIB_KERNELS.items():
                if key.endswith('_mut'):
                    m_obj, _ = compile_obj(firec, work, f'{key}-opt', src, target, ['--lib', f'mut_{key[:-4]}'])
                    objs[(target, f'{key}-opt')] = m_obj
                    continue
                opt_obj, opt_info = compile_obj(firec, work, f'{key}-opt', src, target, ['--lib', f'opt_{key}'])
                ref_obj, _ = compile_obj(firec, work, f'{key}-ref', src, target, ['--lib-reference', f'ref_{key}'])
                objs[(target, f'{key}-opt')] = opt_obj
                objs[(target, f'{key}-ref')] = ref_obj

                dis = disassemble(dis_cmd, opt_obj)
                ops = instruction_operands(dis)
                if target == 'windows-x64':
                    clob = sorted(set(XMM_NONVOL_RE.findall(ops)))
                    assert not clob, f'windows-x64 {key} touched nonvolatile XMM regs: {clob}'
                elif not is_x64:
                    bad_x18 = sorted(set(ARM64_X18_RE.findall(ops)))
                    bad_vn = sorted(set(ARM64_VN_RE.findall(ops)))
                    assert not bad_x18, f'{target} {key} touched reserved x18: {bad_x18}'
                    assert not bad_vn, f'{target} {key} touched callee-saved SIMD regs: {bad_vn}'

                if key == 'nested_or8' and is_x64:
                    body = extract_loop_body(dis, 'opt_nested_or8')
                    self_regs = sorted(set(SELF_OR_AND_RE.findall(body)))
                    status = 'OK(distinct-or/and)' if not self_regs else f'BASELINE(self-op:{",".join(self_regs)})'
                    if self_regs:
                        missing_opt.append(f'{target}:nested_or8:self-op-{",".join(self_regs)}')
                    rows.append(f'  {target:13s} {fmt:8s} {key:14s} {opt_info["text_size"]:5d} B  {status}')

                elif key == 'bfs4slice':
                    body = extract_loop_body(dis, 'opt_bfs4slice')
                    if is_x64:
                        has_frame = bool(X64_SUB_RSP_RE.search(body))
                        self_regs = sorted(set(SELF_OR_AND_RE.findall(body)))
                        if not has_frame and not self_regs:
                            status = 'ZERO-FRAME'
                        else:
                            parts = []
                            if has_frame:
                                parts.append('stack-frame')
                            if self_regs:
                                parts.append(f'self-op:{",".join(self_regs)}')
                            status = f'BASELINE({",".join(parts)})'
                            missing_opt.append(f'{target}:bfs4slice:{",".join(parts)}')
                    else:
                        has_frame = bool(ARM64_SUB_SP_RE.search(body))
                        pins = sorted(set(ARM64_PIN_RE.findall(body)))
                        if not has_frame and len(pins) >= 4:
                            status = f'ZERO-FRAME+PIN({",".join("x" + p for p in pins)})'
                        else:
                            parts = []
                            if has_frame:
                                parts.append('stack-frame')
                            if len(pins) < 4:
                                parts.append(f'pins={len(pins)}')
                            status = f'BASELINE({",".join(parts)})'
                            missing_opt.append(f'{target}:bfs4slice:{",".join(parts)}')
                    rows.append(f'  {target:13s} {fmt:8s} {key:14s} {opt_info["text_size"]:5d} B  {status}')

                elif key == 'fill64_bitsub':
                    body = extract_loop_body(dis, 'opt_fill64_bitsub')
                    if not is_x64:
                        has_vec = bool(ARM64_NEON_FILL_RE.search(body))
                        status = 'NEON-FILL' if has_vec else 'BASELINE(scalar-fill)'
                        if not has_vec:
                            missing_opt.append(f'{target}:fill64_bitsub:scalar')
                        rows.append(f'  {target:13s} {fmt:8s} {key:17s} {opt_info["text_size"]:5d} B  {status}')
                    else:
                        n_movdqu = len(X64_MOVDQU_RE.findall(body))
                        if n_movdqu >= 3:
                            status = f'SSE2-32B({n_movdqu}x movdqu)'
                        else:
                            status = f'BASELINE-R4(movdqu={n_movdqu})'
                            missing_r4.append(f'{target}:fill64_bitsub:movdqu={n_movdqu}')
                        rows.append(f'  {target:13s} {fmt:8s} {key:17s} {opt_info["text_size"]:5d} B  {status}')

                elif key == 'sib_scale8_shl' and is_x64:
                    body = extract_loop_body(dis, 'opt_sib_scale8_shl')
                    has_sib8 = bool(X64_SIB8_RE.search(body))
                    n_shl3 = len(X64_SHL3_RE.findall(body))
                    if has_sib8 and n_shl3 == 0:
                        status = 'SIB8(no-shl3)'
                    else:
                        status = f'BASELINE-R4(sib8={int(has_sib8)},shl3={n_shl3})'
                        missing_r4.append(f'{target}:sib_scale8_shl:sib8={int(has_sib8)},shl3={n_shl3}')
                    rows.append(f'  {target:13s} {fmt:8s} {key:17s} {opt_info["text_size"]:5d} B  {status}')

                elif key == 'sc_or_guard' and not is_x64:
                    body = extract_loop_body(dis, 'opt_sc_or_guard')
                    has_cset = bool(ARM64_CSET_RE.search(body))
                    if not has_cset:
                        status = 'SC-OR(no-cset)'
                    else:
                        status = 'BASELINE-R4(cset)'
                        missing_r4.append(f'{target}:sc_or_guard:cset')
                    rows.append(f'  {target:13s} {fmt:8s} {key:17s} {opt_info["text_size"]:5d} B  {status}')

                elif key in ('inline_expand', 'inline_expand_4u'):
                    body = extract_loop_body(dis, f'opt_{key}')
                    if is_x64:
                        n_xmm = len(X64_XMM_SPILL_RE.findall(body))
                        n_call = len(X64_CALL_RE.findall(body))
                        if n_xmm == 0 and n_call == 0:
                            status = 'INLINED+NO-XMM-SPILL'
                        else:
                            status = f'BASELINE-R4(call={n_call},xmm={n_xmm})'
                            missing_r4.append(f'{target}:{key}:call={n_call},xmm={n_xmm}')
                        # Inspect only the outer function (after expandNeighbors)
                        # inside its loop body [min_back_target, max_back_src].
                        outer_insns = parse_insns(last_func_body(body))
                        br_re = re.compile(r'\bj[a-z]+\s+0x([0-9a-fA-F]+)\b', re.I)
                        backs = [(a, int(m.group(1), 16)) for a, t in outer_insns if (m := br_re.search(t)) and int(m.group(1), 16) < a]
                        if key == 'inline_expand_4u':
                            reload_re = (
                                re.compile(r'\bmovq?\s+\(%(?:rcx|rdx|r8|r9)\),\s*%[a-z0-9]+\b', re.I)
                                if target == 'windows-x64'
                                else X64_BOXED_RELOAD_RE
                            )
                            tag = 'UNBOXED-4SLICE'
                        else:
                            # inline_expand reads byteLen(adj) in the outer loop, keeping adj (arg0) boxed.
                            reload_re = re.compile(
                                r'\bmovq?\s+\(%(?:rdx|r8|r9)\),\s*%[a-z0-9]+\b'
                                if target == 'windows-x64'
                                else r'\bmovq?\s+\(%(?:rsi|rdx|rcx)\),\s*%[a-z0-9]+\b',
                                re.I,
                            )
                            tag = 'UNBOXED-3SLICE'
                        reloads = []
                        if backs:
                            lo_a = min(tgt for _, tgt in backs)
                            hi_a = max(src for src, _ in backs)
                            reloads = [
                                t for a, t in outer_insns
                                if lo_a <= a <= hi_a and reload_re.search(t)
                            ]
                        if reloads:
                            status += f' BASELINE-R5(reloads={len(reloads)})'
                            missing_r5.append(f'{target}:{key}:reloads={len(reloads)}')
                        else:
                            status += f'+{tag}'
                    else:
                        n_bl = len(ARM64_BL_RE.findall(body))
                        if n_bl == 0:
                            status = 'INLINED(no-bl)'
                        else:
                            status = f'BASELINE-R4(bl={n_bl})'
                            missing_r4.append(f'{target}:{key}:bl={n_bl}')
                    rows.append(f'  {target:13s} {fmt:8s} {key:17s} {opt_info["text_size"]:5d} B  {status}')

                elif key == 'inline_live_outer':
                    body = extract_loop_body(dis, 'opt_inline_live_outer')
                    n_call = len((X64_CALL_RE if is_x64 else ARM64_BL_RE).findall(body))
                    if n_call == 0:
                        status = 'INLINED(no-call)'
                    else:
                        status = f'BASELINE-R4(call={n_call})'
                        missing_r4.append(f'{target}:inline_live_outer:call={n_call}')
                    rows.append(f'  {target:13s} {fmt:8s} {key:17s} {opt_info["text_size"]:5d} B  {status}')

                elif key == 'cold_exit_inv':
                    body = extract_loop_body(dis, 'opt_cold_exit_inv')
                    ok_cold = has_cold_exit_after_backedge(body, is_x64)
                    if ok_cold:
                        status = 'COLD-EXIT-INV'
                    else:
                        status = 'BASELINE-R5(inline-exit)'
                        missing_r5.append(f'{target}:cold_exit_inv:inline-exit')
                    rows.append(f'  {target:13s} {fmt:8s} {key:17s} {opt_info["text_size"]:5d} B  {status}')

                elif key == 'seq_dead_let14' and not is_x64:
                    body = extract_loop_body(dis, 'opt_seq_dead_let14')
                    has_frame = bool(ARM64_SUB_SP_RE.search(body))
                    hi_regs = sorted(set(re.findall(r'\b[xw](2[3-8])\b', body)))
                    if not has_frame and not hi_regs:
                        status = 'ZERO-FRAME(reclaimed)'
                    else:
                        parts = []
                        if has_frame:
                            parts.append('stack-frame')
                        if hi_regs:
                            parts.append(f'climbed:{",".join("x" + r for r in hi_regs)}')
                        status = f'BASELINE-R5({",".join(parts)})'
                        missing_r5.append(f'{target}:seq_dead_let14:{",".join(parts)}')
                    rows.append(f'  {target:13s} {fmt:8s} {key:17s} {opt_info["text_size"]:5d} B  {status}')

                elif key == 'val_if_store':
                    body = extract_loop_body(dis, 'opt_val_if_store')
                    has_frame = bool((X64_SUB_RSP_RE if is_x64 else ARM64_SUB_SP_RE).search(body))
                    if not has_frame:
                        status = 'ZERO-FRAME(val-if-store)'
                    else:
                        status = 'BASELINE-R5(stack-frame)'
                        missing_r5.append(f'{target}:val_if_store:stack-frame')
                    rows.append(f'  {target:13s} {fmt:8s} {key:17s} {opt_info["text_size"]:5d} B  {status}')

                elif key == 'cmov_atom_if' and is_x64:
                    body = extract_loop_body(dis, 'opt_cmov_atom_if')
                    has_cmov = bool(X64_CMOV_RE.search(body))
                    if has_cmov:
                        status = 'CMOVcc'
                    else:
                        status = 'BASELINE-R5(no-cmov)'
                        missing_r5.append(f'{target}:cmov_atom_if:no-cmov')
                    rows.append(f'  {target:13s} {fmt:8s} {key:17s} {opt_info["text_size"]:5d} B  {status}')

                elif key == 'coal_chain3':
                    body = extract_loop_body(dis, 'opt_coal_chain3')
                    has_frame = bool((X64_SUB_RSP_RE if is_x64 else ARM64_SUB_SP_RE).search(body))
                    has_empty_jmp = has_empty_else_jump(body, is_x64)
                    if not has_frame and not has_empty_jmp:
                        status = 'COALESCED(no-empty-else-jmp)'
                    else:
                        parts = []
                        if has_frame:
                            parts.append('stack-frame')
                        if has_empty_jmp:
                            parts.append('empty-else-jmp')
                        status = f'BASELINE-R6({",".join(parts)})'
                        missing_r6.append(f'{target}:coal_chain3:{",".join(parts)}')
                    rows.append(f'  {target:13s} {fmt:8s} {key:18s} {opt_info["text_size"]:5d} B  {status}')

                elif key == 'mem_cmp_imm_bounds' and is_x64:
                    body = extract_loop_body(dis, 'opt_mem_cmp_imm_bounds')
                    hits = X64_MEM_CMP_IMM_RE.findall(body)
                    if len(hits) >= 4:
                        status = f'MEM-CMP-IMM({len(hits)}x)'
                    else:
                        status = f'BASELINE-R6(mem-cmp-imm={len(hits)})'
                        missing_r6.append(f'{target}:mem_cmp_imm_bounds:hits={len(hits)}')
                    rows.append(f'  {target:13s} {fmt:8s} {key:18s} {opt_info["text_size"]:5d} B  {status}')

                elif key == 'mem_cmp_128' and is_x64:
                    body = extract_loop_body(dis, 'opt_mem_cmp_128')
                    bad_neg128 = X64_MEM_CMP_NEG128_RE.findall(body)
                    if not bad_neg128:
                        status = 'OK(128-not-neg128)'
                    else:
                        status = 'BAD-R6(128-as-neg128)'
                        missing_r6.append(f'{target}:mem_cmp_128:neg128')
                    rows.append(f'  {target:13s} {fmt:8s} {key:18s} {opt_info["text_size"]:5d} B  {status}')

                elif key == 'framed_cs_multicall' and is_x64 and target != 'windows-x64':
                    body = last_framed_body(extract_loop_body(dis, 'opt_framed_cs_multicall'))
                    has_cs = bool(X64_SAVECS_RBX_RE.search(body))
                    status = 'SYSV-SAVECS' if has_cs else 'BASELINE-R6(no-savecs)'
                    if not has_cs:
                        missing_r6.append(f'{target}:framed_cs_multicall:no-savecs')
                    rows.append(f'  {target:13s} {fmt:8s} {key:18s} {opt_info["text_size"]:5d} B  {status}')

                elif key == 'call8_sysv_win64' and is_x64 and target != 'windows-x64':
                    body = last_framed_body(extract_loop_body(dis, 'opt_call8_sysv_win64'))
                    overlap = bool(X64_SAVECS_RBX_RE.search(body)) and bool(X64_OUT_ARG_AT_24_RE.search(body))
                    if overlap:
                        status = 'UNSAFE-R6(savecs-overlaps-outarg)'
                        missing_r6.append(f'{target}:call8_sysv_win64:savecs-outarg-overlap')
                    else:
                        status = 'OK(no-savecs-outarg-overlap)'
                    rows.append(f'  {target:13s} {fmt:8s} {key:18s} {opt_info["text_size"]:5d} B  {status}')

                elif key == 'coal_add1_imm' and is_x64:
                    body = extract_loop_body(dis, 'opt_coal_add1_imm')
                    has_add1 = bool(X64_ADDQ_1_RE.search(body))
                    # Check no `mov %rA,%rB; add $1,%rB; mov %rB,%rA` pattern (no empty-else / copy around addq $1).
                    has_mov_add_mov = bool(re.search(
                        r'\bmovq\s+(%[a-z0-9]+),\s*(%[a-z0-9]+)\n[^\n]*\baddq\s+\$0?x?1,\s*\2\n[^\n]*\bmovq\s+\2,\s*\1',
                        body, re.I,
                    ))
                    if has_add1 and not has_mov_add_mov:
                        status = 'INPLACE-ADD1(1-insn)'
                    else:
                        status = f'BASELINE-R7(add1={int(has_add1)},tri={int(has_mov_add_mov)})'
                        missing_r7.append(f'{target}:coal_add1_imm:add1={int(has_add1)},tri={int(has_mov_add_mov)}')
                    rows.append(f'  {target:13s} {fmt:8s} {key:18s} {opt_info["text_size"]:5d} B  {status}')

                elif key == 'sib_r13_r14_nor12' and is_x64:
                    body = extract_loop_body(dis, 'opt_sib_r13_r14_nor12')
                    has_r12_copy = bool(X64_MOV_R12_SIB_RE.search(body))
                    if not has_r12_copy:
                        status = 'OK(no-r12-sib-copy)'
                    else:
                        status = 'BASELINE-R7(mov-r12-sib-copy)'
                        missing_r7.append(f'{target}:sib_r13_r14_nor12:mov-r12-sib-copy')
                    rows.append(f'  {target:13s} {fmt:8s} {key:18s} {opt_info["text_size"]:5d} B  {status}')

        if args.require_r7:
            run_r7_bytebuf_tests(firec, dis_cmd, work, missing_r7, rows)
        run_r8_tests(firec, dis_cmd, work, missing_r8, rows)
        run_guard_tests(firec, dis_cmd, work, rows)

        print('REGLOOP CROSS-TARGET MATRIX (6 targets):')
        for row in rows:
            print(row)

        for target, cc, launcher in guard_native_targets():
            run_native_suite(work, objs, target, cc, launcher)

    if missing_opt and args.require_regloop:
        print('FAIL: --require-regloop missing expected register-loop optimizations:', file=sys.stderr)
        for item in missing_opt:
            print(f'  - {item}', file=sys.stderr)
        return 1
    if missing_r4 and args.require_r4:
        print('FAIL: --require-r4 missing expected Round 4 optimizations:', file=sys.stderr)
        for item in missing_r4:
            print(f'  - {item}', file=sys.stderr)
        return 1
    if missing_r5 and args.require_r5:
        print('FAIL: --require-r5 missing expected Round 5 optimizations:', file=sys.stderr)
        for item in missing_r5:
            print(f'  - {item}', file=sys.stderr)
        return 1
    if missing_r6 and args.require_r6:
        print('FAIL: --require-r6 missing expected Round 6 optimizations:', file=sys.stderr)
        for item in missing_r6:
            print(f'  - {item}', file=sys.stderr)
        return 1
    if missing_r7 and args.require_r7:
        print('FAIL: --require-r7 missing expected Round 7 optimizations:', file=sys.stderr)
        for item in missing_r7:
            print(f'  - {item}', file=sys.stderr)
        return 1
    if missing_r8 and args.require_r8:
        print('FAIL: --require-r8 missing expected Round 8 optimizations:', file=sys.stderr)
        for item in missing_r8:
            print(f'  - {item}', file=sys.stderr)
        return 1
    if missing_opt or missing_r4 or missing_r5 or missing_r6 or missing_r7 or missing_r8:
        notes = []
        if missing_opt:
            notes.append(f'{len(missing_opt)} Round 2 checks awaiting --require-regloop')
        if missing_r4:
            notes.append(f'{len(missing_r4)} Round 4 checks awaiting merge (--require-r4)')
        if missing_r5:
            notes.append(f'{len(missing_r5)} Round 5 checks awaiting merge (--require-r5)')
        if missing_r6:
            notes.append(f'{len(missing_r6)} Round 6 checks awaiting merge (--require-r6)')
        if missing_r7:
            notes.append(f'{len(missing_r7)} Round 7 checks awaiting merge (--require-r7)')
        if missing_r8:
            notes.append(f'{len(missing_r8)} Round 8 checks awaiting merge (--require-r8)')
        print(f'PASS (baseline mode; {"; ".join(notes)})')
        return 0

    print('PASS: all Round 2, 4, 5, 6, 7 & 8 register-loop invariants, linear ByteBuf promotion + inner-loop inlining, scale-8 alias liveness, call-loop nopush, coalescing, mem-cmp, callee-saved/call10 safety, zero-frame/pin/NEON/SSE2-32B/SIB8/inline/cold-exit/unbox/reclaim/CMOV checks, and differential/mutation tests passed')
    return 0


if __name__ == '__main__':
    sys.exit(main())
