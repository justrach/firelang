#!/usr/bin/env python3
"""Check Fire's atomics: rejected programs, exact results under contention,
partial workers with an explicit thread count, sleeping and waking, and the
instructions each target emits (LSE, LL/SC or LOCK)."""
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
FIREC = ROOT / '.fire-build/firec'

WORKER = '''def bump(i: u64, c: Atomics) : u64 uses [Atomic]
  requires len(c) = 1
:= atomicAdd(c, 0, 1)
'''

# A worker that need not terminate, and a caller that may lend to it.
PARTIAL = '''partial def drain(i: u64, c: Atomics) : u64 uses [Atomic]
  requires len(c) = 2
:= if atomicSub(c, 0, 1) = 1 then 0 else drain(i, c)
'''

REJECTED = [
    ('worker without the effect',
     'def w(i: u64, c: Atomics) : u64 requires len(c) = 1 := atomicAdd(c, 0, 1)',
     'atomic operations require uses [Atomic]'),
    ('caller without the effect',
     WORKER + 'def h(n: u64) : Buffer := parFor(buffer(1), n, bump)',
     'atomic operations require uses [Atomic]'),
    ('unproved index',
     'def w(i: u64, c: Atomics) : u64 uses [Atomic] := atomicAdd(c, i, 1)',
     'cannot prove atomic index < len(counters)'),
    ('off-by-one index',
     'def w(i: u64, c: Atomics) : u64 uses [Atomic] requires len(c) = 4 := atomicMax(c, 4, i)',
     'cannot prove atomic index < len(counters)'),
    ('plain read of Atomics',
     'def w(i: u64, c: Atomics) : u64 uses [Atomic] requires len(c) = 1 := get(c, 0)',
     'read Atomics with atomicLoad'),
    ('View of Atomics',
     'def f(v: View) : u64 := len(v)\n'
     'def w(i: u64, c: Atomics) : u64 uses [Atomic] := f(borrow(c))',
     'expected a Buffer or View'),
    ('escaping Atomics',
     'def w(c: Atomics) : Atomics := c',
     'a borrowed slice or View cannot escape its scope'),
    ('A theorem about a def with a partial worker',
     'partial def w(i: u64) : u64 := i\n'
     'def f(n: u64) : u64 := parSum(n, w)\ntheorem t(n: u64) : f(n) < 9 := by decide',
     'a theorem, a contract or a package cannot call `f`'),
    ('theorem over a partial worker',
     PARTIAL + 'theorem t(i: u64) : drain(i, i) = 0 := by decide',
     'a contract or theorem cannot use a service'),
    ('partial worker requirement on the length',
     PARTIAL + 'partial def h(n: u64) : Buffer uses [Atomic] := parFor(buffer(3), n, drain, 4)',
     'cannot prove the worker\'s requirement for every index'),
    ('partial worker requirement on an index',
     'partial def w(i: u64, c: Atomics) : u64 uses [Atomic] requires i < 4 := if i = 9 then w(i, c) else i\n'
     'partial def h() : Buffer uses [Atomic] := parFor(buffer(2), 5, w, 4)',
     'cannot prove the worker\'s requirement for every index'),
    ('unproved index in a partial worker',
     'partial def w(i: u64, c: Atomics) : u64 uses [Atomic] := let a := atomicAdd(c, i, 1); w(i, c)',
     'cannot prove atomic index < len(counters)'),
    ('partial worker returning a bool',
     'partial def w(i: u64, c: Atomics) : bool := w(i, c)\n'
     'partial def h(n: u64) : Buffer uses [Atomic] := parFor(buffer(2), n, w, 4)',
     'a parallel worker takes (u64, Atomics) for parFor'),
    ('partial caller without the Io of its worker',
     'partial def w(i: u64, c: Atomics) : u64 uses [Atomic, Io] := if Io.isatty(i) = 1 then 1 else w(i, c)\n'
     'partial def h(n: u64) : Buffer uses [Atomic] := parFor(buffer(2), n, w, 4)',
     'operation requires uses [Io]'),
    ('partial caller without the Dir of its worker',
     'partial def w(i: u64, c: Atomics) : u64 uses [Dir] := w(i, c)\n'
     'partial def h(n: u64) : Buffer uses [Atomic, Io] := parFor(buffer(2), n, w, 4)',
     'operation requires uses [Dir]'),
    ('partial caller without Atomic',
     PARTIAL + 'partial def h(n: u64) : Buffer uses [Io] := parFor(buffer(2), n, drain, 4)',
     'atomic operations require uses [Atomic]'),
    ('worker that uses Io without declaring it',
     'partial def w(i: u64, c: Atomics) : u64 uses [Atomic] := if Io.isatty(i) = 1 then 1 else w(i, c)',
     'operation requires uses [Io]'),
    ('worker that ends the program without declaring it',
     'partial def w(i: u64, c: Atomics) : u64 uses [Atomic] := if i = 9 then Cli.exit(1) else w(i, c)',
     'operation requires uses [Cli]'),
    ('caller that does not say that its worker may end the program',
     'partial def w(i: u64, c: Atomics) : u64 uses [Atomic, Cli] := if i = 9 then Cli.exit(1) else w(i, c)\n'
     'partial def h(n: u64) : Buffer uses [Atomic] := parFor(buffer(2), n, w, 4)',
     'operation requires uses [Cli]'),
    ('total worker that ends the program, and a caller that does not say so',
     'def w(i: u64, c: Atomics) : u64 uses [Atomic, Cli] := Cli.exit(i)\n'
     'def h(n: u64) : Buffer uses [Atomic] := parFor(buffer(2), n, w)',
     'operation requires uses [Cli]'),
    ('worker that declares the clock',
     'def w(i: u64, c: Atomics) : u64 uses [Atomic, Clock] := i\n'
     'def h(n: u64) : Buffer uses [Atomic, Clock] := parFor(buffer(1), n, w)',
     'a parallel worker takes (u64, Atomics) for parFor'),
    ('worker that reads the clock',
     'def w(i: u64, c: Atomics) : u64 uses [Atomic, Clock] := Clock.ns()\n'
     'def h(n: u64) : Buffer uses [Atomic, Clock] := parFor(buffer(1), n, w)',
     'a parallel worker takes (u64, Atomics) for parFor'),
    ('worker that ignores an Io error',
     'partial def w(i: u64, c: Atomics) : u64 uses [Atomic, Io] := let r := Io.close(i); w(i, c)',
     'unhandled error Io.Invalid'),
    ('worker that leaves one Io error to its caller',
     'partial def w(i: u64, c: Atomics) : u64 uses [Atomic, Io] :=\n'
     '  let r := try Io.close(i) catch Io.Invalid then return 0; w(i, c)',
     'Io.Failure'),
    ('worker that declares an error',
     'partial def w(i: u64, c: Atomics) : u64 uses [Atomic, Io] throws [Io.Invalid, Io.Failure] := try Io.close(i)\n'
     'partial def h(n: u64) : Buffer uses [Atomic, Io] := parFor(buffer(2), n, w, 4)',
     'a parallel worker takes (u64, Atomics) for parFor'),
    ('lending a borrowed owner',
     PARTIAL + 'partial def h(n: u64) : u64 uses [Atomic] :=\n'
     '  let b := buffer(2); let v := borrow(b); let c := parFor(b, n, drain, 4); len(v)',
     'cannot move'),
    ('thread count that is no number',
     PARTIAL + 'partial def h(n: u64) : Buffer uses [Atomic] := parFor(buffer(2), n, drain, true)',
     'expected u64'),
    ('fifth argument',
     PARTIAL + 'partial def h(n: u64) : Buffer uses [Atomic] := parFor(buffer(2), n, drain, 4, 4)',
     'too many arguments'),
    ('wait on an unproved index',
     'partial def w(i: u64, c: Atomics) : u64 uses [Atomic] := atomicWait(c, 1, 0)',
     'cannot prove atomic index < len(counters)'),
    ('wake on an unproved index',
     'def w(i: u64, c: Atomics) : u64 uses [Atomic] := atomicWake(c, i)',
     'cannot prove atomic index < len(counters)'),
    ('wait does not reveal the word',
     'partial def w(i: u64, c: Atomics) : u64 uses [Atomic] requires len(c) = 1 := atomicWait(c, 0, 5) - 5',
     'cannot prove subtraction stays nonnegative'),
    ('pure worker',
     'def w(i: u64) : u64 := i\ndef h(n: u64) : Buffer uses [Atomic] := parFor(buffer(1), n, w)',
     'a parallel worker takes (u64, Atomics) for parFor'),
    ('worker with another effect',
     'def w(i: u64, c: Atomics) : u64 uses [Atomic, Console.Write] := printWord(i)\n'
     'def h(n: u64) : Buffer uses [Atomic] := parFor(buffer(1), n, w)',
     'a parallel worker takes (u64, Atomics) for parFor'),
    ('worker requirement on an index',
     'def w(i: u64, c: Atomics) : u64 uses [Atomic] requires i < 10 requires len(c) = 1 := atomicAdd(c, 0, i)\n'
     'def h() : Buffer uses [Atomic] := parFor(buffer(1), 11, w)',
     "cannot prove the worker's requirement for every index"),
    ('worker requirement on the length',
     WORKER + 'def h(n: u64) : Buffer uses [Atomic] := parFor(buffer(2), n, bump)',
     "cannot prove the worker's requirement for every index"),
    ('atomic in a contract',
     'def w(i: u64, c: Atomics) : u64 uses [Atomic] requires len(c) = 1 requires atomicLoad(c, 0) = 0 := i',
     'atomic operations cannot appear in contracts or theorems'),
    ('Buffer passed as Atomics',
     WORKER + 'def h(b: Buffer) : u64 uses [Atomic] := bump(0, b)',
     'expected Atomics; only parFor lends one'),
    ('View used as Atomics',
     'def w(v: View) : u64 uses [Atomic] := atomicAdd(v, 0, 1)',
     'expected a named Atomics value'),
    ('owner used after parFor',
     WORKER + 'def h(n: u64) : u64 uses [Atomic] :=\n'
     '  let b := buffer(1);\n  let c := parFor(b, n, bump);\n  len(b)',
     'use of moved Buffer'),
    ('two loads are not one value',
     'def w(i: u64, c: Atomics) : u64 uses [Atomic] requires len(c) = 1 := atomicLoad(c, 0) - atomicLoad(c, 0)',
     'cannot prove subtraction stays nonnegative'),
    ('joined words are unknown',
     WORKER + 'def h(n: u64) : u64 uses [Atomic] ensures result = 0 :=\n'
     '  let b := parFor(buffer(1), n, bump);\n  if 0 < len(b) then get(b, 0) else 0',
     'postcondition'),
    ('theorem over atomics',
     WORKER + 'def h(n: u64) : Buffer uses [Atomic] := parFor(buffer(1), n, bump)\n'
     'def first(n: u64) : u64 uses [Atomic] := let b := h(n); if 0 < len(b) then get(b, 0) else 0\n'
     'theorem t() : first(4) = 4 := by decide',
     'a contract or theorem cannot use a service'),
]

# Eight workers and one word maximize contention: any lost update shows.
STRESS = '''def bump(i: u64, c: Atomics) : u64 uses [Atomic]
  requires len(c) = 1
:= atomicAdd(c, 0, 1)

def spread(i: u64, c: Atomics) : u64 uses [Atomic]
  requires i < 16_777_216
  requires len(c) = 2
:= let low := atomicMin(c, 0, i * 7919 % 1_000_003 + 1);
   atomicMax(c, 1, i * 7919 % 1_000_003 + 1)

-- Exactly one index can move each slot from zero; count the winners.
def race(i: u64, c: Atomics) : u64 uses [Atomic]
  requires i < 16_777_216
  requires len(c) = 2
:= if atomicCas(c, 0, 0, i + 1) = 0 then atomicAdd(c, 1, 1) else atomicLoad(c, 1)

-- Exercise len(c) inside a frame-free atomic worker.
def bumpLen(i: u64, c: Atomics) : u64 uses [Atomic]
  requires len(c) = 4
:= atomicAdd(c, i % len(c), 1)

-- Exercise atomicCas whose expected value is a parameter (x0 != scratch).
def casParam(i: u64, c: Atomics) : u64 uses [Atomic]
  requires i < 16_777_216
  requires len(c) = 16
:= atomicCas(c, i % len(c), i, i + 1)

-- Exercise atomicStore, atomicSwap, atomicSub, atomicAnd, atomicOr, atomicXor under contention.
def storeSlot(i: u64, c: Atomics) : u64 uses [Atomic]
  requires len(c) = 1
:= atomicStore(c, 0, 777)

def swapStep(i: u64, c: Atomics) : u64 uses [Atomic]
  requires i < 16_777_216
  requires len(c) = 2
:= let prev := atomicSwap(c, 0, i + 1);
   atomicAdd(c, 1, prev)

def subStep(i: u64, c: Atomics) : u64 uses [Atomic]
  requires len(c) = 1
:= atomicSub(c, 0, 1)

def bitStep(i: u64, c: Atomics) : u64 uses [Atomic]
  requires len(c) = 3
:= let mask := if i % 4 = 0 then 65534 else if i % 4 = 1 then 65533 else if i % 4 = 2 then 65531 else 65527;
   let a := atomicAnd(c, 0, mask);
   let bit := if i % 4 = 0 then 1 else if i % 4 = 1 then 2 else if i % 4 = 2 then 4 else 8;
   let b := atomicOr(c, 1, bit);
   atomicXor(c, 2, 42330)

def total(n: u64) : u64 uses [Atomic] :=
  let b := parFor(buffer(1), n, bump);
  if 0 < len(b) then get(b, 0) else 0

def extreme(n: u64, which: u64) : u64 uses [Atomic]
  requires n <= 16_777_216
:= let b := parFor(set(buffer(2), 0, 18446744073709551615), n, spread);
   if which < len(b) then get(b, which) else 0

def winners(n: u64) : u64 uses [Atomic]
  requires n <= 16_777_216
:= let b := parFor(buffer(2), n, race);
  if 1 < len(b) then get(b, 1) else 0

def buckets(n: u64, slot: u64) : u64 uses [Atomic] :=
  let b := parFor(buffer(4), n, bumpLen);
  if slot < len(b) then get(b, slot) else 0

def paramClaim(n: u64, slot: u64) : u64 uses [Atomic]
  requires n <= 16_777_216
:= let b := parFor(buffer(16), n, casParam);
   if slot < len(b) then get(b, slot) else 0

def storeCheck(n: u64) : u64 uses [Atomic] :=
  let b := parFor(buffer(1), n, storeSlot);
  if 0 < len(b) then get(b, 0) else 0

def swapCheck(n: u64) : u64 uses [Atomic]
  requires n <= 16_777_216
:= let b := parFor(buffer(2), n, swapStep);
   if 1 < len(b) && get(b, 0) <= 1_000_000_000_000 && get(b, 1) <= 1_000_000_000_000 then get(b, 0) + get(b, 1) else 0

def subCheck(n: u64) : u64 uses [Atomic]
  requires n <= 10_000_000
:= let b := parFor(set(buffer(1), 0, 10_000_000), n, subStep);
   if 0 < len(b) then get(b, 0) else 0

def bitCheck(n: u64, slot: u64) : u64 uses [Atomic] :=
  let b := parFor(set(buffer(3), 0, 65535), n, bitStep);
  if slot < len(b) then get(b, slot) else 0

#eval total(8_000_000)
#eval total(0)
#eval extreme(1_000_000, 0)
#eval extreme(1_000_000, 1)
#eval winners(4_000_000)
#eval buckets(4_000_000, 3)
#eval paramClaim(1_600_000, 0)
#eval paramClaim(1_600_000, 1)
#eval storeCheck(100_000)
#eval swapCheck(100_000)
#eval subCheck(1_000_000)
#eval bitCheck(100_001, 0)
#eval bitCheck(100_001, 1)
#eval bitCheck(100_001, 2)
'''


# Workers and callers with loops of their own.
LOOPS = '''
partial def spread(i: u64, c: Atomics) : u64 uses [Atomic]
  requires len(c) = 16
:= bins(0, i, c)
partial def bins(j: u64, i: u64, c: Atomics) : u64 uses [Atomic]
  requires len(c) = 16
:= if j >= 40 then 0 else
  let q := atomicAdd(c, Bit.add(i, j) % 16, 1);
  bins(j + 1, i, c)
partial def squares(i: u64, c: Atomics) : u64 uses [Atomic]
  requires i < len(c)
:= atomicStore(c, i, sumTo(0, 1000 + i % 7, 0))
partial def sumTo(i: u64, n: u64, s: u64) : u64 :=
  if i >= n then s else sumTo(i + 1, n, Bit.add(s, Bit.mul(i, i)))
partial def fill(b: Buffer, i: u64) : Buffer
  ensures len(result) = len(b)
:= if i >= len(b) then b else fill(set(b, i, Bit.mul(i, 3) % 100), i + 1)
partial def total(v: View, i: u64, s: u64) : u64 :=
  if i >= len(v) then s else total(v, i + 1, Bit.add(s, get(v, i)))
partial def run(which: u64) : u64 uses [Atomic] :=
  let b := if which = 0 then parFor(buffer(16), 5000, spread) else
           if which = 1 then parFor(buffer(2000), 2000, squares) else fill(buffer(50), 0);
  total(borrow(b), 0, 0)
#eval run(0)
#eval run(1)
#eval run(2)
'''


def expected_loops():
    return ['run(0) = 200000', f'run(1) = {sum(j * j for i in range(2000) for j in range(1000 + i % 7))}',
            f'run(2) = {sum(i * 3 % 100 for i in range(50))}']
# Each index needs all the others to run at the same time, so this only ends if
# the runtime starts exactly as many threads as the program asked for.
PARTIES = '''partial def meet(c: Atomics, n: u64) : u64 uses [Atomic]
  requires len(c) = 4
:= let here := atomicLoad(c, 0);
   if here >= n then here else
   let changed := atomicWait(c, 0, here);
   meet(c, n)

partial def join(i: u64, c: Atomics) : u64 uses [Atomic]
  requires len(c) = 4
:= let before := atomicAdd(c, 0, 1);
   let woke := atomicWake(c, 0);
   let all := meet(c, 24);
   let sum := atomicAdd(c, 1, i);
   atomicMax(c, 2, all)

partial def party(threads: u64, k: u64) : u64 uses [Atomic] :=
  let b := parFor(buffer(4), 24, join, threads);
  if k < len(b) then get(b, k) else 0

-- Pass one word around a ring of sleeping threads.
partial def relay(i: u64, c: Atomics) : u64 uses [Atomic]
  requires len(c) = 4
:= let now := atomicLoad(c, 3);
   if now >= 20_000 then now else
   if now % 5 = i then (let s := atomicAdd(c, 3, 1); let w := atomicWake(c, 3); relay(i, c)) else
   let changed := atomicWait(c, 3, now);
   relay(i, c)

partial def ring(n: u64) : u64 uses [Atomic] :=
  let b := parFor(buffer(4), n, relay, n);
  if 3 < len(b) then get(b, 3) else 0

-- Two rings at a time on words that may share what their sleepers wait for, and whose lower halves
-- never change.
partial def relayHigh(i: u64, c: Atomics) : u64 uses [Atomic]
  requires len(c) = 130
:= let word := 1 + i % 2 * 128;
   let now := atomicLoad(c, word);
   if now >= 42949672960000 then now else
   if Bit.shr(now, 32) % 5 = i / 2 then
     let s := atomicAdd(c, word, 4294967296);
     let w := atomicWake(c, word);
     relayHigh(i, c)
   else
   let changed := atomicWait(c, word, now);
   relayHigh(i, c)

partial def rings(k: u64) : u64 uses [Atomic] :=
  let b := parFor(buffer(130), 10, relayHigh, 10);
  if k < len(b) then get(b, k) else 0

-- Fewer threads than indices, and none at all: every index still runs once.
partial def share(threads: u64) : u64 uses [Atomic] :=
  let b := parFor(buffer(1), 100_000, count, threads);
  if 0 < len(b) then get(b, 0) else 0

#eval party(24, 0)
#eval party(1_000_000, 1)
#eval party(24, 2)
#eval ring(5)
#eval rings(1)
#eval rings(129)
#eval share(3)
#eval share(0)
#eval share(18446744073709551615)
'''
# One worker ends the program while the others sleep for ever, all of them end it
# at once, and a total worker does it. What was written before must arrive.
ENDINGS = '''partial def sleep(c: Atomics) : u64 uses [Atomic]
  requires len(c) = 4
:= let changed := atomicWait(c, 0, 0);
   sleep(c)

def hello(b: Bytes) : u64 uses [Io] :=
  try Io.write(1, b) catch Io.Denied then 0 catch Io.Invalid then 0 catch Io.Failure then 0

partial def lone(i: u64, c: Atomics) : u64 uses [Atomic, Cli, Io]
  requires len(c) = 4
:= if i != 5 then sleep(c) else
   let w := hello(lit("before the end\\n"));
   Cli.exit(if Cli.argc() = 2 then 298 else 0)

partial def rush(i: u64, c: Atomics) : u64 uses [Atomic, Cli]
  requires len(c) = 4
:= let here := atomicAdd(c, 1, 1);
   let last := if here = 15 then (let s := atomicStore(c, 2, 1); atomicWake(c, 2)) else 0;
   let go := atomicWait(c, 2, 0);
   Cli.exit(7)

-- One worker is in the middle of a write that a full pipe holds up, and another ends the program.
partial def until(t: u64) : u64 uses [Io] := if Io.now() >= t then 0 else until(t)

partial def writing(i: u64, c: Atomics) : u64 uses [Atomic, Cli, Io]
  requires len(c) = 4
:= if i = 0 then (
     let b := byteBuf(8388608);
     let s := atomicStore(c, 0, 1);
     let k := atomicWake(c, 0);
     let w := hello(byteBufBytes(b));
     let v := hello(lit("too late"));
     let d := byteBufDrop(b);
     Bit.add(w, v)
   ) else if i = 1 then (
     let s := atomicWait(c, 0, 0);
     let u := until(Bit.add(Io.now(), 2));
     Cli.exit(3)
   ) else until(Bit.add(Io.now(), 60))

def total(i: u64, c: Atomics) : u64 uses [Atomic, Cli]
  requires len(c) = 4
:= if i = 3 then Cli.exit(9) else i

partial def main() : u64 uses [Atomic, Cli, Io] :=
  let k := Cli.argc();
  let b := buffer(4);
  let r := if k = 2 then parFor(b, 16, lone, 16) else if k = 3 then parFor(b, 16, rush, 16)
           else if k = 4 then parFor(b, 4, writing, 4) else parFor(b, 64, total);
  if 3 < len(r) then get(r, 3) else 0
'''
PARTIES = 'def count(i: u64, c: Atomics) : u64 uses [Atomic] requires len(c) = 1 := atomicAdd(c, 0, 1)\n' + PARTIES


def expected_stress():
    values = [i * 7919 % 1_000_003 + 1 for i in range(1_000_000)]
    return [
        'total(8_000_000) = 8000000',
        'total(0) = 0',
        f'extreme(1_000_000, 0) = {min(values)}',
        f'extreme(1_000_000, 1) = {max(values)}',
        'winners(4_000_000) = 1',
        'buckets(4_000_000, 3) = 1000000',
        'paramClaim(1_600_000, 0) = 1',
        'paramClaim(1_600_000, 1) = 0',
        'storeCheck(100_000) = 777',
        f'swapCheck(100_000) = {100_000 * 100_001 // 2}',
        'subCheck(1_000_000) = 9000000',
        'bitCheck(100_001, 0) = 65520',
        'bitCheck(100_001, 1) = 15',
        'bitCheck(100_001, 2) = 42330',
    ]


def compile_program(src, *flags):
    return subprocess.run([str(FIREC), *flags], input=src.encode(), capture_output=True)


def check_rejections():
    for name, src, message in REJECTED:
        result = compile_program(src + '\n')
        err = result.stderr.decode()
        if result.returncode == 0:
            raise AssertionError(f'{name}: compiled, expected {message!r}')
        if message not in err:
            raise AssertionError(f'{name}: expected {message!r}, got {err.strip()!r}')
    lib = compile_program('def main(c: Atomics) : u64 := len(c)\n', '--lib', 'fire_atomics')
    if lib.returncode == 0 or 'library parameters must be' not in lib.stderr.decode():
        raise AssertionError('an Atomics library parameter was accepted')


def build(work, name, src):
    path = work / f'{name}.fire'
    path.write_text(src)
    exe = work / name
    result = subprocess.run([str(ROOT / 'firec'), 'build', str(path), '-o', str(exe)], capture_output=True, text=True)
    if result.returncode != 0:
        raise AssertionError(f'{name} failed to build: {result.stderr.strip()}')
    return exe


def disassembly(obj, x86=False):
    flags = ['-d']
    if x86:
        flags += ['-M', 'intel'] if platform.system() == 'Linux' else ['--x86-asm-syntax=intel']
    return subprocess.check_output(['objdump', *flags, str(obj)], text=True)


def check_native(work):
    example = build(work, 'example', (ROOT / 'examples/atomics.fire').read_text())
    lines = subprocess.check_output([str(example)], text=True).splitlines()
    assert lines == ['binCount(1_600_000, 3) = 100000', 'highest(1_000_000) = 65535',
                     'claimed(1_000_000, 63) = true'], lines
    stress = build(work, 'stress', STRESS)
    want = expected_stress()
    for _ in range(5):
        got = subprocess.check_output([str(stress)], text=True).splitlines()
        assert got == want, (got, want)
    loops = subprocess.check_output([str(build(work, 'loops', LOOPS))], text=True).splitlines()
    assert loops == expected_loops(), loops
    if platform.machine() == 'arm64' and platform.system() == 'Darwin':
        text = disassembly(stress)
        for ins in ('ldaddal', 'ldumaxal', 'lduminal', 'casal', 'ldar',
                    'stlr', 'swpal', 'ldclral', 'ldsetal', 'ldeoral'):
            assert re.search(rf'\b{ins}\b', text), f'missing {ins}'
        assert re.search(r'_?fire_heap_for_range\b', text), 'missing fire_heap_for_range'
        assert re.search(r'\bldaddal\s+x\d+,\s*xzr,', text), 'expected Rt=xzr on pure single-op RMW'
        assert re.search(r'\bldaddal\s+x\d+,\s*x(?:[0-9]|1[0-7]|2[0-9]|30)\b,', text), \
            'expected real return register when value is read'
        assert 'ldaxr' not in text and 'stlxr' not in text
        # Verify atomic workers compile frame-free (no stack prologue before ret).
        # Only the Fire object: a runtime function may use the same instructions.
        obj = work / 'stress.o'
        obj.write_bytes(compile_program(STRESS).stdout)
        for chunk in re.split(r'\n[^\n]*\bret\b[^\n]*', disassembly(obj)):
            if re.search(r'\b(ldaddal|ldumaxal|lduminal|casal|swpal|ldclral|ldsetal|ldeoral)\b', chunk):
                assert not re.search(r'\bstp\s+x29,\s*x30\b', chunk), f'atomic worker spilled frame:\n{chunk}'
    elif platform.system() == 'Linux':
        if platform.machine() in ('x86_64', 'amd64'):
            text = disassembly(stress, True)
            assert len(re.findall(r'\block\b', text)) >= 8, 'linux-x64: expected LOCK prefixes'
            assert 'xchg' in text, 'linux-x64: expected xchg for atomicStore/atomicSwap'
            assert 'cmova' in text and 'cmovb' in text, 'linux-x64: expected max and min loops'
        elif platform.machine() in ('aarch64', 'arm64'):
            text = disassembly(stress)
            for ins in ('ldaxr', 'stlxr', 'clrex', 'ldar', 'stlr'):
                assert re.search(rf'\b{ins}\b', text), f'linux-arm64: missing {ins}'
            assert re.search(r'\bfire_heap_for_range\b', text), 'linux-arm64: missing fire_heap_for_range'
            # Only the Fire object: the C library's own helpers use LSE where the CPU has it.
            obj = work / 'stress.o'
            obj.write_bytes(compile_program(STRESS).stdout)
            assert not re.search(r'\b(ldaddal|ldumaxal|lduminal|casal|swpal|ldclral|ldsetal|ldeoral)\b', disassembly(obj)), \
                'linux-arm64: unexpected LSE'


def check_threads(work):
    want = ['24', '276', '24', '20000', '42949672960000', '42949672960000', '100000', '100000', '100000']
    runs = [('native', [str(build(work, 'parties', PARTIES))])]
    cross, qemu = shutil.which('aarch64-linux-gnu-gcc'), shutil.which('qemu-aarch64-static') or shutil.which('qemu-aarch64')
    if platform.machine() == 'x86_64' and cross and qemu:
        obj, exe = work / 'parties-arm64.o', work / 'parties-arm64'
        obj.write_bytes(compile_program(PARTIES, '--linux-arm64').stdout)
        subprocess.run([cross, '-static', '-O2', str(obj), str(ROOT / 'runtime/heap.c'), '-pthread', '-o', str(exe)], check=True)
        runs.append(('linux-arm64', [qemu, str(exe)]))
    for name, command in runs:
        done = subprocess.run(command, capture_output=True, text=True, timeout=120)
        got = [line.split(' = ')[-1] for line in done.stdout.splitlines()]
        assert got == want, (name, got, want, done.stderr)


def check_wakes(work):
    """No sleeper misses a change: check_idle_wake.c puts random delays into every step of heap.c's wait and wake."""
    source, flags = str(ROOT / 'bench/check_idle_wake.c'), ['-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', '-pthread']
    cc = shutil.which('cc') or 'clang'
    runs = [('native', [cc], [], 20_000)]
    if sys.platform == 'linux':
        runs.append(('as on macOS', [cc, '-U__linux__'], [], 10_000))
    cross, qemu = shutil.which('aarch64-linux-gnu-gcc'), shutil.which('qemu-aarch64-static') or shutil.which('qemu-aarch64')
    if platform.machine() == 'x86_64' and cross and qemu:
        runs.append(('linux-arm64', [cross, '-static'], [qemu], 3_000))
    for name, compiler, before, rounds in runs:
        exe = work / f'idle-{name}'
        subprocess.run([*compiler, *flags, source, '-o', str(exe)], check=True)
        for threads in (2, 8, 32):
            done = subprocess.run([*before, str(exe), str(threads), str(rounds), str(threads)], capture_output=True, text=True, timeout=600)
            assert done.returncode == 0, (name, threads, done.returncode, done.stdout, done.stderr)


def check_endings(work):
    runs = [('native', [str(build(work, 'endings', ENDINGS))])]
    cross, qemu = shutil.which('aarch64-linux-gnu-gcc'), shutil.which('qemu-aarch64-static') or shutil.which('qemu-aarch64')
    if platform.machine() == 'x86_64' and cross and qemu:
        obj, exe = work / 'endings-arm64.o', work / 'endings-arm64'
        obj.write_bytes(compile_program(ENDINGS, '--linux-arm64').stdout)
        subprocess.run([cross, '-static', '-O2', str(obj), str(ROOT / 'runtime/heap.c'), str(ROOT / 'runtime/os.c'),
                        '-pthread', '-o', str(exe)], check=True)
        runs.append(('linux-arm64', [qemu, str(exe)]))
    for name, command in runs:
        for args, want in ((['a'], (42, b'before the end\n')), (['a', 'b'], (7, b'')), ([], (9, b''))):
            for _ in range(40 if name == 'native' else 5):
                done = subprocess.run(command + args, capture_output=True, timeout=60)
                assert (done.returncode, done.stdout, done.stderr) == (*want, b''), (name, args, done)
        # nobody reads the pipe until the other worker has called Cli.exit
        run = subprocess.Popen(command + ['a', 'b', 'c'], stdout=subprocess.PIPE)
        time.sleep(4)
        assert run.poll() is None, (name, 'ended while another worker was writing')
        got = run.stdout.read()
        assert (run.wait(), len(got), got.count(0)) == (3, 1 << 23, 1 << 23), (name, 'cut or mixed output', run.returncode, len(got))


def check_cross(work):
    """Every target compiles; ARM64 outside macOS uses exclusive pairs."""
    host_linux_target = ('linux-x64' if platform.machine() in ('x86_64', 'amd64')
                         else 'linux-arm64' if platform.machine() in ('aarch64', 'arm64') else None)
    for target in ('linux-arm64', 'windows-arm64', 'linux-x64', 'windows-x64', 'macos-x64'):
        result = compile_program(STRESS, f'--{target}')
        if result.returncode != 0:
            raise AssertionError(f'{target}: {result.stderr.decode()}')
        obj = work / f'stress-{target}.o'
        obj.write_bytes(result.stdout)
        if platform.system() == 'Linux' and target != host_linux_target:
            continue
        if platform.system() not in ('Darwin', 'Linux'):
            continue
        text = disassembly(obj, 'x64' in target)
        if 'arm64' in target:
            for ins in ('ldaxr', 'stlxr', 'clrex', 'ldar', 'stlr'):
                assert re.search(rf'\b{ins}\b', text), f'{target}: missing {ins}'
            assert not re.search(r'\b(ldaddal|ldumaxal|lduminal|casal|swpal|ldclral|ldsetal|ldeoral)\b', text), \
                f'{target}: uses LSE'
        else:
            assert len(re.findall(r'\block\b', text)) >= 8, f'{target}: expected LOCK prefixes'
            assert 'xchg' in text, f'{target}: expected xchg for atomicStore/atomicSwap'
            assert 'cmova' in text and 'cmovb' in text, f'{target}: expected the max and min loops'


def check_rosetta(work):
    if not (platform.system() == 'Darwin' and platform.machine() == 'arm64'):
        return False
    if subprocess.run(['arch', '-x86_64', '/usr/bin/true'], capture_output=True).returncode != 0:
        return False
    exe = work / 'stress-x64'
    subprocess.run(['clang', '-arch', 'x86_64', '-O2', '-pthread', str(ROOT / 'runtime/heap.c'),
                    str(work / 'stress-macos-x64.o'), '-o', str(exe)], check=True)
    got = subprocess.check_output(['arch', '-x86_64', str(exe)], text=True).splitlines()
    assert got == expected_stress(), got
    return True


def main():
    check_rejections()
    with tempfile.TemporaryDirectory(prefix='fire-atomics-') as td:
        work = Path(td)
        check_native(work)
        check_threads(work)
        check_wakes(work)
        check_endings(work)
        check_cross(work)
        rosetta = check_rosetta(work)
    print('PASS: atomics rejections, exact results under contention, requested threads, wait and wake, no lost wake, workers that end the program, per-target instructions'
          + (', x86-64 under Rosetta' if rosetta else ''))


if __name__ == '__main__':
    sys.exit(main())
