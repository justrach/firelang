#!/usr/bin/env python3
"""Owned buffers in `if` and in argument lists (bootstrap/ownership.fire).

An owner that only one arm of an `if` moves is dropped in the other arm. An owner that stands alone among
the arguments moves at the call, so the other arguments may still read it. A slice bound with `let` stops
blocking its owner after the last expression that mentions it. A buffer that no expression moves is freed before
the self-call that ends its scope, so that a loop stays a loop, unless that call borrows it. The programs print known values
and give back every buffer exactly once, which a counting layer around the runtime checks on Linux. Every
program under REJECT would use a buffer after it is gone. Last, the rules are broken one at a time and the
test has to notice.

usage: check_moves.py [--arm64] [--no-mutations]
"""
import argparse
import platform
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIREC = ROOT / '.fire-build/firec'
RUNTIME = [ROOT / 'runtime' / f'{n}.c' for n in ('os', 'heap', 'float')]
LINUX = platform.system() == 'Linux'

BASE = '''partial def eat(b: ByteBuf) : u64 := if byteBufLen(b) < 100000 then (let c := byteBufPush(b, 1); byteBufLen(c) -% 1) else 100000
partial def first(s: Bytes) : u64 := if byteLen(s) > 0 then byteGet(s, 0) else 77
partial def last(b: ByteBuf) : u64 := let n := byteBufLen(b); if n > 0 then byteBufGet(b, n - 1) else 99
partial def mk(k: u64) : ByteBuf := byteBufSet(byteBuf(3), 0, k % 200)
partial def push(b: ByteBuf, x: u64) : ByteBuf := if byteBufLen(b) < 100000 then byteBufPush(b, x) else b
partial def fill(m: MutBytes, x: u64) : u64 := if byteLen(m) > 0 then byteSet(m, 0, x % 256) else 0
partial def join(b: ByteBuf, s: Bytes) : ByteBuf := if byteBufLen(b) < 1000 && byteLen(s) < 1000 then byteBufAppend(b, s) else b
'''
RUN = '''partial def unread(b: ByteBuf, k: u64) : u64 := if k = 0 then 7 else eat(b)
partial def readLast(b: ByteBuf, k: u64) : u64 := if k > 0 then eat(b) else Bit.add(first(byteBufBytes(b)), byteBufLen(b))
partial def nest(a: ByteBuf, b: ByteBuf, i: u64, j: u64) : u64 :=
  if i = 0 then (if j = 0 then eat(a) else first(byteBufBytes(b))) else if j = 0 then eat(b) else 5
partial def loop(b: ByteBuf, i: u64, s: u64) : u64 :=
  if i = 0 then s
  else if i = 7 then loop(mk(i), i - 1, Bit.add(s, first(byteBufBytes(b))))
  else if i % 3 = 0 then loop(b, i - 1, Bit.add(s, byteBufLen(b)))
  else loop(push(mk(i), 4), i - 1, Bit.add(s, 1))
partial def twice(b: ByteBuf, k: u64) : u64 := let c := if k = 0 then b else mk(3); let d := if k = 1 then eat(c) else 4; Bit.add(d, k)
partial def give(a: ByteBuf, b: ByteBuf, k: u64) : ByteBuf :=
  if k = 0 then push(a, 1) else if k = 1 then join(b, byteBufBytes(a)) else mk(byteBufLen(a))
partial def test(b: ByteBuf, k: u64) : u64 := if (if k = 0 then true else eat(b) > 1) then 8 else 2
partial def grown(b: ByteBuf, n: u64) : u64 := let c := push(b, 1); Bit.add(Bit.mul(n, 100), eat(c))
partial def cut(b: ByteBuf, n: u64) : u64 := let c := byteBufTrunc(b, 0); Bit.add(n, byteBufLen(c))
partial def gone(b: ByteBuf, n: u64) : u64 := let z := byteBufDrop(b); let y := mk(9); n
partial def pair(a: ByteBuf, b: ByteBuf, n: u64, m: u64) : u64 :=
  let c := push(a, n % 256); let d := push(b, m % 256); Bit.add(Bit.mul(last(c), 1000), last(d))
partial def args(k: u64) : u64 :=
  let b := mk(k); let c := byteBuf(5); let d := mk(k); let e := mk(k); let f := mk(k);
  let x := pair(b, c, byteBufLen(c), byteBufLen(b));
  Bit.add(Bit.mul(x, 1000), Bit.add(grown(d, byteBufLen(d)), Bit.add(cut(e, byteBufLen(e)), gone(f, byteBufLen(f)))))
partial def lengths(b: ByteBuf, i: u64) : ByteBuf := if i = 0 then b else lengths(push(b, byteBufLen(b) % 256), i - 1)
partial def copy(b: ByteBuf, d: u64, i: u64) : ByteBuf :=
  if i = 0 || d = 0 || d > byteBufLen(b) || byteBufLen(b) > 900 then b else copy(byteBufPush(b, byteBufGet(b, byteBufLen(b) - d)), d, i - 1)
partial def fib(b: ByteBuf, i: u64) : ByteBuf :=
  if i > 5000 || Bit.add(i, 2) >= byteBufLen(b) / 8 then b
  else fib(byteBufSet64(b, i + 2, Bit.add(byteBufGet64(b, i), byteBufGet64(b, i + 1))), i + 1)
partial def word(b: ByteBuf, i: u64) : u64 := if i < byteBufLen(b) / 8 then byteBufGet64(b, i) else 5
partial def abc() : ByteBuf := push(push(push(byteBuf(0), 4), 5), 6)
partial def shift(b: ByteBuf, j: u64) : ByteBuf :=
  if j = 0 || j >= byteBufLen(b) then b
  else let s := byteBufBytes(b); let x := if j - 1 < byteLen(s) then byteGet(s, j - 1) else 0; shift(byteBufSet(b, j, x), j - 1)
partial def alias(b: ByteBuf) : u64 :=
  let s := byteBufBytes(b); let t := if byteLen(s) > 1 then byteSlice(s, 0, 1) else s; let n := byteLen(t); Bit.add(n, eat(b))
partial def arms(b: ByteBuf, k: u64) : u64 :=
  let s := byteBufBytes(b); if k = 0 then first(s) else if first(s) = k then eat(b) else let x := first(s); Bit.add(x, eat(b))
partial def both(a: ByteBuf, b: ByteBuf) : u64 :=
  let s := byteBufBytes(a); let t := byteBufBytes(b); let x := first(t); let y := eat(b); Bit.add(Bit.mul(first(s), 10), Bit.add(x, y))
partial def store(b: ByteBuf) : u64 := let s := byteBufBytes(b); let x := first(s); let w := fill(byteBufMutBytes(b), Bit.add(x, 1)); first(byteBufBytes(b))
-- A million rounds in 8 MiB of stack: the drop must come before the call.
partial def rounds(b: ByteBuf, i: u64, n: u64) : u64 :=
  if i = 0 then n
  else
    let s := byteBufBytes(b);
    let x := first(s);
    if i % 2 = 0 then rounds(push(byteBufTrunc(b, 0), Bit.add(x, 3) % 256), i - 1, Bit.add(n, x))
    else let y := byteLen(s); rounds(mk(i), i - 1, Bit.add(n, Bit.add(x, y)))
-- A buffer for one round, read by the arguments, through a slice, through a slice of a slice, or by an `if`.
partial def brief(i: u64, n: u64) : u64 := if i = 0 then n else let x := mk(i); brief(i - 1, Bit.add(n, Bit.add(byteBufLen(x), first(byteBufBytes(x)))))
partial def sliced(i: u64, n: u64) : u64 :=
  if i = 0 then n
  else let x := mk(i); let s := byteBufBytes(x); let t := if byteLen(s) > 1 then byteSlice(s, 0, 1) else s; let k := first(t); sliced(i - 1, Bit.add(n, k))
partial def either(i: u64, n: u64) : u64 :=
  if i = 0 then n else let x := mk(i); let y := mk(7); if first(byteBufBytes(x)) = 3 then either(i - 1, Bit.add(n, last(y))) else either(i - 1, Bit.add(n, first(byteBufBytes(x))))
partial def carried(i: u64, b: ByteBuf) : ByteBuf := if i = 0 then b else let x := mk(i); carried(i - 1, join(byteBufTrunc(b, 0), byteBufBytes(x)))
partial def param(i: u64, b: ByteBuf, n: u64) : u64 := if i = 0 then Bit.add(n, byteBufLen(b)) else param(i - 1, mk(i), Bit.add(n, first(byteBufBytes(b))))
partial def order(i: u64, b: ByteBuf, n: u64, m: u64) : u64 :=
  if i = 0 then Bit.add(Bit.mul(m, 1000), Bit.add(n, last(b)))
  else let x := mk(i); order(i - 1, push(b, first(byteBufBytes(x))), Bit.add(n, 1), Bit.add(m, byteBufLen(x)))
partial def cells(i: u64, n: u64) : u64 := if i = 0 then n else let x := set(buffer(2), 1, i); cells(i - 1, Bit.add(n, get(x, 1)))
-- These lend a buffer of this round to the next one, which reads it after making more buffers.
partial def lent(i: u64, b: ByteBuf, s: Bytes) : u64 :=
  if i = 0 then (let z := mk(77); if byteBufLen(z) = 3 then first(s) else 0) else lent(i - 1, mk(i), byteBufBytes(b))
partial def lentName(i: u64, b: ByteBuf, s: Bytes) : u64 :=
  if i = 0 then (let z := mk(77); if byteBufLen(z) = 3 then first(s) else 0) else let r := byteBufBytes(b); lentName(i - 1, mk(i), r)
partial def lentBrief(i: u64, s: Bytes) : u64 :=
  if i = 0 then (let z := mk(77); if byteBufLen(z) = 3 then first(s) else 0) else let x := mk(i); let r := byteBufBytes(x); lentBrief(i - 1, r)
partial def lentView(i: u64, b: Buffer, v: View) : u64 :=
  if i = 0 then (let z := set(buffer(1), 0, 77); if get(z, 0) = 77 && len(v) > 0 then get(v, 0) else 0) else lentView(i - 1, set(buffer(1), 0, i), borrow(b))
partial def lentStart(k: u64) : u64 :=
  let a := mk(9); let b := set(buffer(1), 0, 9); let s := byteBufBytes(a); let v := borrow(b);
  if k = 0 then lent(3, mk(8), s) else if k = 1 then lentName(3, mk(8), s) else if k = 2 then lentBrief(3, s) else lentView(3, set(buffer(1), 0, 8), v)
def view(b: Buffer) : u64
  requires len(b) > 1
:= let v := borrow(b); let x := get(v, 0); let c := set(b, 1, x); get(c, 1)
def take(b: Buffer) : u64
  requires len(b) > 0
:= let x := get(b, 0); let d := drop(b); x
def fails(b: Buffer, k: u64) : u64 throws [Bad]
  requires len(b) > 0
:= if k > 5 then throw Bad else take(b)
def caught(k: u64) : u64 := try fails(set(buffer(2), 0, 6), k) catch Bad then 9
def other(b: Buffer, k: u64) : Buffer
  requires len(b) > 1
  ensures len(result) > 0
:= if k = 0 then b else set(buffer(1), 0, 4)
def words(b: Buffer, k: u64) : u64
  requires len(b) > 1
  ensures k > 0 || result = 0
:= if k = 0 then 0 else take(other(b, k))
'''


def fib(n):
    a = [1, 0]
    while len(a) <= n:
        a.append(a[-2] + a[-1])
    return a[n]


def rounds(i):
    b, n = [1, 0, 0], 0
    for i in range(i, 0, -1):
        x = b[0]
        b, n = ([(x + 3) % 256], n + x) if i % 2 == 0 else ([i % 200, 0, 0], n + x + len(b))
    return n


M = 1000000
CALLS = {
    'last(shift(mk(9), 2))': 0, 'last(shift(shift(mk(9), 2), 2))': 9, 'alias(mk(9))': 4, 'both(mk(9), mk(8))': 101, 'store(mk(9))': 10,
    'arms(mk(9), 0)': 9, 'arms(mk(9), 9)': 3, 'arms(mk(9), 2)': 12, 'rounds(mk(1), 1000000, 0)': rounds(1000000),
    'brief(1000000, 0)': 3 * M + sum(i % 200 for i in range(1, M + 1)), 'sliced(1000000, 0)': sum(i % 200 for i in range(1, M + 1)),
    'either(1000000, 0)': sum(0 if i % 200 == 3 else i % 200 for i in range(1, M + 1)), 'eat(carried(1000000, mk(1)))': 3,
    'param(1000000, mk(1), 0)': 3 + 1 + sum(i % 200 for i in range(2, M + 1)), 'order(20, mk(1), 0, 0)': 60 * 1000 + 20 + 1,
    'cells(1000000, 0)': M * (M + 1) // 2,
    'lentStart(0)': 2, 'lentStart(1)': 2, 'lentStart(2)': 1, 'lentStart(3)': 2,
    'view(set(buffer(2), 0, 6))': 6,
    'unread(mk(1), 0)': 7, 'unread(mk(1), 1)': 3, 'readLast(mk(8), 0)': 11, 'readLast(mk(8), 1)': 3,
    'nest(mk(1), mk(2), 0, 0)': 3, 'nest(mk(1), mk(2), 0, 1)': 2, 'nest(mk(1), mk(2), 1, 0)': 3, 'nest(mk(1), mk(2), 1, 1)': 5,
    'loop(mk(5), 9, 0)': 3 + 1 + 8 + 3 + 1 + 1 + 4 + 1 + 1, 'loop(mk(5), 0, 6)': 6,
    'twice(mk(8), 0)': 4, 'twice(mk(8), 1)': 4, 'twice(mk(8), 2)': 6,
    'eat(give(mk(8), mk(9), 0))': 4, 'eat(give(mk(8), mk(9), 1))': 6, 'eat(give(mk(8), mk(9), 2))': 3,
    'test(mk(8), 0)': 8, 'test(mk(8), 1)': 8, 'args(6)': 5003 * 1000 + 304 + 3 + 3,
    'last(lengths(byteBuf(0), 200))': 199, 'last(copy(abc(), 3, 700))': 4, 'last(copy(abc(), 1, 5))': 6,
    'word(fib(byteBufSet64(byteBuf(800), 0, 1), 0), 50)': fib(50),
    'caught(1)': 6, 'caught(7)': 9, 'words(buffer(2), 0)': 0, 'words(buffer(2), 1)': 4,
}
GONE, READ, WRITTEN = 'use of moved ByteBuf', 'while shared reads are live', 'mutably borrowed'
REJECT = {
    'read after an if that moved it in one arm':
        ('partial def f(b: ByteBuf, k: u64) : u64 := let s := if k = 0 then 1 else eat(b); Bit.add(s, byteBufLen(b))', GONE),
    'read after a test that may move it':
        ('partial def f(b: ByteBuf, k: u64) : u64 := if (if k = 0 then true else eat(b) > 1) then byteBufLen(b) else 2', GONE),
    'slice that would outlive the drop':
        ('partial def f(b: ByteBuf, k: u64) : u64 := let s := if k = 0 then byteBufBytes(b) else (let z := eat(b); lit("x")); first(s)', 'cannot escape'),
    'moved while a slice is in use':
        ('partial def f(b: ByteBuf, k: u64) : u64 := let s := byteBufBytes(b); let r := if k = 0 then 1 else eat(b); Bit.add(r, first(s))', READ),
    'moved by the right side of &&': ('partial def f(b: ByteBuf, k: u64) : bool := k > 3 && eat(b) = 0', 'cannot move `b`; use `if`'),
    'moved by an argument, read by the next':
        ('partial def g(a: u64, b: u64) : u64 := a\npartial def f(b: ByteBuf, k: u64) : u64 := g(eat(b), byteBufLen(b))', GONE),
    'moved twice in one call': ('partial def g(a: ByteBuf, b: ByteBuf) : u64 := Bit.add(eat(a), eat(b))\npartial def f(b: ByteBuf) : u64 := g(b, b)', GONE),
    'moved by a later argument': ('partial def g(b: ByteBuf, n: u64) : u64 := Bit.add(eat(b), n)\npartial def f(b: ByteBuf) : u64 := g(b, eat(b))', GONE),
    'lent, and moved by a later argument': ('partial def g(b: ByteBuf, n: u64) : u64 := n\npartial def f(b: ByteBuf) : u64 := g(b, eat(b))', READ),
    'lent to one and moved by the next': ('partial def g(b: ByteBuf, c: ByteBuf) : u64 := Bit.add(byteBufLen(b), eat(c))\npartial def f(b: ByteBuf) : u64 := g(b, b)', READ),
    'a slice of it in the same call':
        ('partial def g(b: ByteBuf, s: Bytes) : u64 := let z := byteBufDrop(b); first(s)\npartial def f(b: ByteBuf) : u64 := g(b, byteBufBytes(b))', READ),
    'a slice of it appended to it': ('partial def f(b: ByteBuf) : ByteBuf := join(b, byteBufBytes(b))', READ),
    'a named slice of it in the same call':
        ('partial def g(s: Bytes, b: ByteBuf) : u64 := let z := byteBufDrop(b); first(s)\npartial def f(b: ByteBuf) : u64 := let s := byteBufBytes(b); g(s, b)', READ),
    'moved while a slice of a slice is in use':
        ('partial def f(b: ByteBuf) : u64 := let s := byteBufBytes(b); let t := if byteLen(s) > 1 then byteSlice(s, 0, 1) else s; let z := eat(b); first(t)', READ),
    'moved while a slice of one of two is in use':
        ('partial def f(a: ByteBuf, b: ByteBuf, k: u64) : u64 := let s := if k = 0 then byteBufBytes(a) else byteBufBytes(b); let z := eat(b); first(s)', READ),
    'moved in one arm, slice used after the if':
        ('partial def f(b: ByteBuf, k: u64) : u64 := let s := byteBufBytes(b); let r := if k = 0 then eat(b) else 1; Bit.add(r, first(s))', READ),
    'moved in one arm, slice used later in that arm':
        ('partial def f(b: ByteBuf, k: u64) : u64 := let s := byteBufBytes(b); if k = 0 then (let z := eat(b); first(s)) else 2', READ),
    'moved in the else arm, slice used later in that arm':
        ('partial def f(b: ByteBuf, k: u64) : u64 := let s := byteBufBytes(b); if k = 0 then first(s) else (let z := eat(b); first(s))', READ),
    'written while a slice is in use':
        ('partial def f(b: ByteBuf) : u64 := let s := byteBufBytes(b); let w := fill(byteBufMutBytes(b), 1); first(s)', 'already borrowed'),
    'a writable slice of it in the same call':
        ('partial def g(b: ByteBuf, s: MutBytes) : u64 := let z := byteBufDrop(b); byteLen(s)\npartial def f(b: ByteBuf) : u64 := g(b, byteBufMutBytes(b))', WRITTEN),
}
# Which buffers are alive. Every #eval below returns a number, so none is left at the end.
COUNT = '''#include <malloc.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static void *live[4096];
static int n, gets;
static void in(void *p) { gets++; if (n == 4096) abort(); live[n++] = p; }
static void out(void *p, const char *what) {
    for (int i = 0; i < n; i++) if (live[i] == p) { live[i] = live[--n]; return; }
    fprintf(stderr, "%s of a buffer that is not alive\\n", what); exit(3);
}
void *__real_fire_os_buf_alloc(uint64_t); uint64_t __real_fire_os_buf_free(void *);
void *__wrap_fire_os_buf_alloc(uint64_t k) { void *p = __real_fire_os_buf_alloc(k); in(p); return p; }
// Overwrites the bytes, so that a later read gives a wrong value.
uint64_t __wrap_fire_os_buf_free(void *p) {
    struct { unsigned char *data; uint64_t len; } *b = p;
    out(p, "free"); memset(b->data, 238, b->len);
    return __real_fire_os_buf_free(p);
}
uint64_t __real_fire_heap_drop(void *);
uint64_t __wrap_fire_heap_drop(void *p) { memset(p, 238, malloc_usable_size(p)); return __real_fire_heap_drop(p); }
__attribute__((destructor)) static void end(void) {
    if (n || gets < 40) { fprintf(stderr, "%d buffers left of %d\\n", n, gets); fflush(stderr); _Exit(4); }
}
'''
WRAP = ['-Wl,--wrap=fire_os_buf_alloc,--wrap=fire_os_buf_free,--wrap=fire_heap_drop']


def run(firec, arm64, work):
    """None, or what went wrong."""
    source = BASE + RUN + ''.join(f'#eval {c}\n' for c in CALLS)
    r = subprocess.run([firec, *(['--linux-arm64'] if arm64 else [])], input=source.encode(), capture_output=True)
    if r.returncode:
        return r.stderr.decode()[:300]
    (work / 'a.o').write_bytes(r.stdout)
    (work / 'count.c').write_text(COUNT)
    cross = arm64 and platform.machine() not in ('arm64', 'aarch64')
    cc = ['aarch64-linux-gnu-gcc', '-static'] if cross else ['cc', '-no-pie'] if LINUX else ['cc']
    subprocess.run([*cc, *(WRAP + [work / 'count.c'] if LINUX else []), work / 'a.o', *RUNTIME, '-lm', '-pthread', '-o', work / 'a'],
                   check=True, capture_output=True)
    try:
        r = subprocess.run((['qemu-aarch64'] if cross else []) + [work / 'a'], capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        return 'does not stop'
    if r.returncode:
        return f'exit status {r.returncode}: {r.stderr.strip()[-200:]}'
    got = [l.rsplit(' = ', 1)[-1] for l in r.stdout.splitlines()]
    wrong = [f'{c}: {g}, not {w}' for (c, w), g in zip(CALLS.items(), got) if g != str(w)]
    return '; '.join(wrong[:3]) or (None if len(got) == len(CALLS) else 'values are missing')


def refuse(firec):
    """The names of programs that are accepted, or refused with another message."""
    for name, (text, why) in REJECT.items():
        r = subprocess.run([firec], input=(BASE + text + '\n').encode(), capture_output=True)
        if r.returncode == 0 or why not in r.stderr.decode():
            yield f'{name}: {"accepted" if r.returncode == 0 else r.stderr.decode()[:160]}'


MUTATIONS = {
    'no drop in the other arm': ('let c:=ownDrop(g+(if a=1 then 4 else 3),f,p);ownState(h,false)', 'ownState(h,false)'),
    'drop before the last read': ('let c:=y0(x,h)!=0||ownUses(p,x,f);', 'let c:=ownUses(p,x,f);'),
    'drop before the last read of a slice': ('let c:=y0(x,h)!=0||ownUses(p,x,f);', 'let c:=y0(x,h)!=0;'),
    'drop at the end of a loop round': ('if c&&k=7 then ownDrop', 'if false then ownDrop'),
    'a buffer of one round is freed after the call': ('&&ownLoops(e3(e))then', '&&false then'),
    'freed before the arguments read it': ('if n then ownLift(x+2,x,l)else', 'if n then l else'),
    'freed although the call borrows it': ('if ce(a)=5 then!ownNamed(p,e7(a),f)else', 'if ce(a)=5 then true else'),
    'freed although a name still borrows it': ('then ownHold(x,owLCo(f,false,0),p)else p', 'then p else p'),
    'a loop jumps although the next round borrows': ('put(e+11,if ownLends(a)then 1 else 0)', 'put(e+11,0)'),
    'drop in the arm that moves': ('ownDrop(g+(if a=1 then 4 else 3),f,p)', 'ownDrop(g+(if a=1 then 3 else 4),f,p)'),
    'still alive after the if': ('f,p);ownState(h,false)', 'f,p);ownState(h,true)'),
    'moves are forgotten': ('if a=0 then ownMoves(h,e)else', 'if a=0 then 0 else'),
    'loans end too early': ('if y0(x,ce(p))!=0 then ownHold', 'if false then ownHold'),
    'a slice of a slice holds nothing': ('if g=5||g=9 then ownAlias(p,a,e,ownHold(e,b,p))else p', 'if g=5||g=9 then ownHold(e,b,p)else p'),
    'the first arm ends the loans of the second': ('let a:=ownAgains(p);', 'let a:=0;'),
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--arm64', action='store_true', help='run the Linux ARM64 code (under qemu-aarch64 elsewhere)')
    ap.add_argument('--no-mutations', action='store_true')
    a = ap.parse_args()
    with tempfile.TemporaryDirectory() as d:
        work = Path(d)
        problems = [p for p in [run(FIREC, a.arm64, work), *refuse(FIREC)] if p]
        if problems:
            raise SystemExit('FAIL ' + '\n     '.join(problems))
        print(f'{len(CALLS)} calls OK{", every buffer freed once" if LINUX else ""}; {len(REJECT)} programs refused')
        if a.no_mutations or not LINUX or a.arm64:
            return
        parts = sorted((ROOT / 'bootstrap').glob('*.fire'), key=lambda p: p.name.encode())
        source = ''.join(l for p in parts for l in p.read_text().splitlines(True) if not l.lstrip(' \t').startswith('--'))
        for name, (old, new) in MUTATIONS.items():
            assert source.count(old) == 1, f'{name}: the rule is not where this test expects it'
            (work / 'c.fire').write_text(source.replace(old, new))
            with open(work / 'c.fire') as i, open(work / 'c.o', 'wb') as o:
                subprocess.run([FIREC, '--system'], stdin=i, stdout=o, check=True)
            subprocess.run(['/bin/sh', ROOT / 'bootstrap/link.sh', 'compiler', work / 'c.o', work / 'firec'], check=True, cwd=ROOT)
            got = run(work / 'firec', False, work) or next(refuse(work / 'firec'), None)
            assert got, f'{name}: not noticed'
            print(f'  noticed: {name} ({got.splitlines()[0][:150]})')


if __name__ == '__main__':
    main()
