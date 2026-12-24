#!/usr/bin/env python3
"""Random loops: each must return what the same program returns from the simplest code.

random_loop(seed) makes one program: a loop over up to three slices whose loads and stores repeat and overlap,
with lets, conditions, calls and inner loops between them. What a loop remembers about its registers (a word that was
loaded, `pointer + index`, a hoisted field, a length test) has to end at the right place in all of them.

random_calls(seed) makes three functions that call each other and themselves. What is live behind a call has to be saved,
and the arguments have to reach their registers in any order.

random_inlined(seed) makes a loop with loops inside that the compiler can write in place of their calls, and calls in their
first values, guards, steps and results. Most words of the outer loop are read only behind the inner ones.

random_buffers(seed) makes functions that take a ByteBuf and return it, with up to eight arguments. Any call may move the
bytes to another address.

random_guards(seed) makes a loop with one to three states, in which every access to a slice lies behind a test of its
index, in any form and order, and the arm for an index behind the end mostly goes on with the loop.

random_states(seed) makes a function whose value depends on bools and on nested conditions: a loop with one to four
states, or a function without a loop. An arm may only go to another state, or only return a parameter, so a jump of its
condition ends at another jump. Some loops change a ByteBuf that a value-if chooses.

random_fields(seed) makes nested counts over records, whose fields ARM64 loads before the inner count and keeps in
registers over stores to a record that may be the same one.

random_arms(seed) makes a loop whose last parameter is its state, tested behind lets and other tests: a jump from one
round to the arm of the next state must not pass them.

word_loop(seed) makes the loops that compilers turn into vectors: Floats or u64 element by element, x + s * a, min and max,
`if` and sums, for 0 to 9, 15 to 17 and 31 to 33 rounds, over slices, a ByteBuf or a Buffer. system_loop(seed) loads and
stores through pointers, as only --system programs can.

Each program is compiled twice: with register loops, and by a compiler whose loops are switched off, so that the
ordinary path compiles it. On an x64 host --lib-reference gives the expected words: it has no register loops. On an
ARM64 host it has the same ones as --lib, so there the expected words come from a form of the program that calls
itself without a jump back.

x64 emits a function twice when it did not need every register it saved. The second emission must not see anything that
the first one left behind: a compiler that always emits twice must return the same objects as one that emits once.

The code of a function must not depend on the functions that were compiled before it in the same file: a pair of programs
has the same code for the second one as that one alone. This holds only if every cell of the compiler that a function
reads before it writes it is cleared; LEFT has one pair for each such cell.

Each program gets 48 inputs. Slices end before a guard page or start after one, and the bytes around them are compared too.
A ByteBuf and a Buffer end before one.
Targets: native, linux-x64-v3, linux-arm64 under qemu and windows-x64 with ms_abi when the host can run them.

  --programs N --seed S   the programs S .. S+N-1 of each kind, for a long run
  --kinds K               only of these kinds, like random_guards,random_calls
  --faults                puts each fault of FAULTS back into the compiler; one of the same programs must then fail
The first three programs that fail on a target are printed whole, all others with their seed.

One more fault cannot be put back by one text: until 3e196f4 x64 loops with eight parameters kept a word of a slice
in r11 over calls. The compiler before that commit fails on linux-x64 with seeds 51 and 102.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse
import itertools
import os
import random
import re
import struct
import subprocess
import sys
import tempfile

import check_byte_masks as masks
import check_loop_registers as shapes

ROOT = Path(__file__).resolve().parents[1]
STEP = 60  # programs in one executable
SAME = '''
partial def same(x: u64, k: u64) : u64 := if k = 0 then x else same(x, k - 1)'''
SWAP = '''
def swap(m: MutBytes, i: u64, x: u64) : u64 :=
  if byteLen(m) < 32 then i else
  let o := Bit.and(i, 24);
  let old := byteGet64(m, o);
  let w := byteSet64(m, o, Bit.add(Bit.mul(x, 5), 1));
  old'''
SUM = '''
partial def sum(b: Bytes, i: u64, x: u64) : u64 := if i >= byteLen(b) / 8 then x else sum(b, i + 1, Bit.add(Bit.mul(x, 31), byteGet64(b, i * 8)))'''
HOLDS = '''
def holds(t: bool, x: u64, y: u64) : bool := if t then x < y else !(x = y) || y < 9'''
INNER = '''
partial def fill(m: MutBytes, k: u64, x: u64) : u64 :=
  if k = 0 || byteLen(m) < 64 then x else
  let u := byteGet64(m, 16);
  let w := byteSet64(m, Bit.and(Bit.mul(k, 8), 24), Bit.xor(u, x));
  fill(m, k - 1, Bit.add(x, u))'''
MOVE = '''
def turn(m: MutBytes, i: u64) : u64 :=
  if byteLen(m) < 32 then i else
  let old := byteGet64(m, Bit.and(i, 24));
  let w := byteSet64(m, Bit.and(i, 24), byteGet64(m, 0));
  old
partial def move(m: MutBytes, k: u64, x: u64) : u64 :=
  if k = 0 || byteLen(m) < 32 then x else
  let u := byteGet64(m, 8);
  let w := byteSet64(m, Bit.and(Bit.mul(k, 8), 24), u);
  move(m, k - 1, Bit.add(x, u))'''

# The compiler without register loops: (file, text, text that never compiles one)
NO_LOOPS = [
    ('loop.fire', 'let e:=cell(d+6);if(cell(e)!=7&&cell(e)!=8)||cell(d+3)=3||', 'let e:=cell(d+6);if cell(e)<999||cell(d+3)=3||'),
    ('xloop.fire', 'if cell(4)>1||cell(d)>2||', 'if cell(4)<99||cell(d)>2||'),
]

# Register loops of x64 that save every register: emitted once, and always twice
FRAMED = 'xlEmit(d,g,0)&&(let u:=xlCs(0);u=cell(231)||(let r:=xlRw(a,o)+put(231,u);xlEmit(d,g,0)&&xlCs(0)=u))'
PROOFS = 'let j:=if a4()then 0 else proveAll(a);', 'let j:=0;'  # these two never run a program
ONCE, TWICE = 'xlEmit(d,g,0)', 'xlEmit(d,g,0)&&(let r:=xlRw(a,o);xlEmit(d,g,0))'

# What the compiler clears before a function: (where, cells, program, program before it whose cells would change its code)
CLEARED = {'lRe': ('loop.fire', 'linux-arm64'), 'xlZ': ('xloop.fire', 'linux-x64')}
LEFT = [
    ('lRe', (171,), 'random_states 9', 'calls_6_2'),
    ('lRe', (172, 173, 174, 175, 176, 177, 178, 179), 'store_in_value', 'random_guards 15'),
    ('lRe', (183, 218, 219), 'random_loop 2', 'random_buffers 12'),
    ('lRe', (184,), 'random_loop 5', 'random_calls 8'),
    ('lRe', (190,), 'random_loop 101', 'random_loop 128'),
    ('lRe', (192,), 'saved_once', 'bool_calls'),
    ('lRe', (195,), 'nested_sub', 'block_call'),
    ('lRe', (197,), 'turned_60', 'random_inlined 12'),
    ('lRe', (226,), 'moved_wrap', 'calls_6_2'),
    ('lRe', (268,), 'random_loop 15', 'call_between'),
    ('lRe', (279,), 'random_loop 9', 'random_states 5'),
    ('lRe', (280,), 'random_calls 11', 'random_buffers 5'),
    ('lRe', (281,), 'call_every_round', 'random_buffers 14'),
    ('lRe', (285,), 'random_fields 124', 'random_loop 142'),
    ('xlZ', (266,), 'random_states 115', 'random_fields 110'),
    ('xlZ', (270,), 'random_loop 9', 'random_states 5'),
    ('xlZ', (277,), 'compare_in_float_index', 'turned_81'),
    ('xlZ', (283,), 'random_states 6', 'saved_once'),
]
AFTER = [('random_fields 115', 'random_loop 168'), ('random_fields 169', 'random_fields 135'), ('random_arms 105', 'random_loop 132')]
# A fact without a key, left by the function before, must not count in a comparison of facts.
VOID = 'loop.fire', 'bool:=cell(s)=0||lGe(s,c,n)', 'bool:=lSn(s,c,n)'

# (what went wrong, target, with loops, file, text, text with the fault)
FAULTS = [
    ('a store keeps the remembered word of its offset', 'arm64', True, 'loop.fire', 'let l:=if cell(185)=g+1 then put(185,0)else 0;let m', 'let l:=if(!c||w!=8)&&cell(185)=g+1 then put(185,0)else 0;let m'),
    ('a length test of i * 8 tests i', 'arm64', True, 'loop.fire', 'else if q!=0&&cell(o+13)=qG(q)then', 'else if false then'),
    ('the second pointer register is a temporary too', 'arm64', True, 'loop.fire', 'if r>=19&&r=cell(184)+1 then put(216,0)+put(268,1)else 0', '0'),
    ('a loaded word moves on with the index', 'arm64', True, 'loop.fire', 'if cell(188)!=0&&cell(189)=b+1', 'if cell(189)=b+1'),
    ('an index in a temporary passes for a product', 'arm64', True, 'loop.fire', 'let pk:=(h=16||h=17)&&cell(277)=1;', 'let pk:=h=16||h=17;'),
    ('every round saves the callee-saved registers again', 'arm64', True, 'loop.fire', 'loopStateBody(e,d,8,pc(),0)', 'loopStateBody(e,d,8,b,0)'),
    ('a jump list ends at a jump that is removed', 'linux-x64', True, 'xloop.fire', '||cell(269)=c+4 then 0', ' then 0'),
    ('a ByteBuf store loses the handle', 'linux-x64', True, 'xloop.fire', 'let Q:=xlHold(o);let B', 'let Q:=cell(259);let B'),
    ('a call does not save r8', 'linux-x64', True, 'xloop.fire', '(if(r>2&&r<6)||!xlNd(r)then 0', '(if(r>2&&r<6)||r=8||!xlNd(r)then 0'),
    ('a call moves an argument over the source of another', 'linux-x64', True, 'xloop.fire', 'if x<2&&xlAs(h,d)then', 'if false then'),
    ('the search for a call ends at the first name', 'linux-x64', True, 'xloop.fire', '(c<6||(c!=6||xl7(e)=0&&a4())&&xlNE(xl2(e))&&xlNE(xl3(e))&&xlNE(xl4(e)))&&xlNE(xl5(e))', 'c<6||(c!=6||xl7(e)=0&&a4())&&xlNE(xl2(e))&&xlNE(xl3(e))&&xlNE(xl4(e))&&xlNE(xl5(e))'),
    ('a loop over vectors rounds x + s * a once', 'linux-x64-v3', True, 'xloop.fire', 'xlVex(89,1,1,0,5)+xlVex(88,2,2,1,5)', 'a3(196,226,245)+bA(184,208)'),
    ('a bound takes the register of another length', 'arm64', True, 'loop.fire', 'if cell(n)=v&&cell(n+4)=b then', 'if cell(n)=v then'),
    ('a bound before the loop, of a slice that changes', 'arm64', True, 'loop.fire', '&&lPk(cell(d+6),d,c)&&lHo(', '&&lHo('),
    ('an arm of || passes for the start of a round', 'arm64', True, 'loop.fire', 'brTo(h,1409286144+g,k);let t0:=put(165,0);', 'brTo(h,1409286144+g,k);let t0:=0;'),
    ('the first arm of an if passes for the start of a round', 'arm64', True, 'loop.fire', 'else 0;let z0:=put(165,0);let nz1', 'else 0;let z0:=0;let nz1'),
    ('a let passes for the start of a round', 'arm64', True, 'loop.fire', 'let cTop:=put(165,0);', ''),
    ('a store takes the pointer register and leaves the pointer remembered', 'arm64', True, 'loop.fire', 'put(285,1)+put(188,0);let pk', 'put(285,1);let pk'),
    ('a loaded word takes the pointer register and leaves the pointer remembered', 'arm64', True, 'loop.fire', 'let z:=lTx(d)+put(285,1)+put(188,0);let a', 'let z:=lTx(d)+put(285,1);let a'),
    ('a function finds the registers of the one before it in use', 'arm64', True, 'loop.fire', '+put(279,0)+put(285,0)+', '+put(279,0)+'),
    ('a function finds the pointers of the one before it', 'arm64', True, 'loop.fire', '+lCr(188,3)+', '+'),
    *[(f'{what} ({where})', where, True, 'fold.fire', *change) for where in ('arm64', 'linux-x64') for what, *change in (
        ('the opposite of > is <', 'o<17 then 31 else 37)', 'o<17 then 31 else 36)'),
        ('the opposite of a && b is !a && !b', '(if o>20 then 43 else', '(if o>20 then o+o else'),
        ('arms change places under half a condition', 'swI(c,false)&&swI(c,true)then put(e+3,b)+put(e+4,a)', 'swI(c,false)then put(e+3,b)+put(e+4,a)'))],
    ('an argument overwrites a parameter that a later one reads scaled', 'arm64', False, 'frame.fire', '(b6(e)=h||cgReads(loopScaleOf(e,8),h))', 'b6(e)=h'),
]

# A wrong scale, in the generated code of linux-x64, for every address of the form [base + index * scale + offset]:
# (what, kind of program that shows it, with loops, file, text, text with the fault)
SCALES = [
    ('get of a Buffer', 'word_loop', False, 'heapcode.fire', 'xSib(0,false,0,0,1,16,3)', 'xSib(0,false,0,0,1,16,2)'),
    ('set of a Buffer', 'word_loop', False, 'heapcode.fire', 'xSib(0,true,2,0,1,16,3)', 'xSib(0,true,2,0,1,16,2)'),
    ('get of a Buffer in a loop', 'word_loop', True, 'xloop.fire', 'xSib(0,false,b,c,d,16,3)', 'xSib(0,false,b,c,d,16,2)'),
    ('set of a Buffer in a loop', 'word_loop', True, 'xloop.fire', 'xSib(0,true,f,c,d,16,3)', 'xSib(0,true,f,c,d,16,2)'),
    ('byteEqual, first slice', 'word_loop', True, 'xbytes.fire', 'xSib(7,false,0,12,f,0,0)', 'xSib(7,false,0,12,f,0,1)'),
    ('byteEqual, second slice', 'word_loop', True, 'xbytes.fire', 'xSib(7,false,10,14,g,0,0)', 'xSib(7,false,10,14,g,0,1)'),
    ('rtByte', 'system_loop', True, 'xloop.fire', 'xSib(7,false,o,br,ir,0,0)', 'xSib(7,false,o,br,ir,0,1)'),
    ('rtLoad', 'system_loop', True, 'xloop.fire', 'xSib(0,false,o,br,ir,dp,3)', 'xSib(0,false,o,br,ir,dp,2)'),
    ('rtStore', 'system_loop', True, 'xloop.fire', 'xSib(0,true,vr,br,ir,dp,3)', 'xSib(0,true,vr,br,ir,dp,2)'),
    ('load of 8 bytes at j * 8', 'word_loop', True, 'xloop.fire', 'if h!=0 then S else if n=121', 'if h!=0 then 2 else if n=121'),
    ('load of 4 bytes at j * 4', 'word_loop', True, 'xloop.fire', 'if h!=0 then S else if n=121', 'if h!=0 then 3 else if n=121'),
    ('load of word j', 'word_loop', True, 'xloop.fire', 'if n=121 then 3 else 0', 'if n=121 then 2 else 0'),
    ('load at a byte offset', 'word_loop', True, 'xloop.fire', 'if n=121 then 3 else 0', 'if n=121 then 3 else 1'),
    ('store of 8 bytes at j * 8', 'word_loop', True, 'xloop.fire', 'if h!=0 then S else if n=122', 'if h!=0 then 2 else if n=122'),
    ('store of 4 bytes at j * 4', 'word_loop', True, 'xloop.fire', 'if h!=0 then S else if n=122', 'if h!=0 then 3 else if n=122'),
    ('store of word j', 'word_loop', True, 'xloop.fire', 'if n=122 then 3 else 0', 'if n=122 then 2 else 0'),
    ('store at a byte offset', 'word_loop', True, 'xloop.fire', 'if n=122 then 3 else 0', 'if n=122 then 3 else 1'),
    ('Float operand, word j', 'word_loop', True, 'xloop.fire', 'if d=121||k!=0 then 3 else 0', 'if d=121 then 2 else if k!=0 then 3 else 0'),
    ('Float operand at j * 8', 'word_loop', True, 'xloop.fire', 'if d=121||k!=0 then 3 else 0', 'if d=121 then 3 else if k!=0 then 2 else 0'),
    ('Float operand at a byte offset', 'word_loop', True, 'xloop.fire', 'if d=121||k!=0 then 3 else 0', 'if d=121||k!=0 then 3 else 1'),
    ('packed Floats at word j', 'word_loop', True, 'xloop.fire', 'if byte then 0 else 3', 'if byte then 0 else 1'),  # so it was in 04f04d6
    ('packed Floats at a byte offset', 'word_loop', True, 'xloop.fire', 'if byte then 0 else 3', 'if byte then 1 else 3'),
]
# The search in xbytes.fire and lqOp have their mutation in check_byte_masks.py, the two of xlBitEmit theirs in
# check_loop_registers.py.


def random_loop(seed, loops=True):
    """Loads and stores of 8, 4 and 1 byte over one to three slices, at literal offsets that repeat and overlap and at
    variable ones, in lets, conditions and both arms of an `if`, with calls and inner loops between them. Some loops walk
    over packed records, some test a scaled index before they use it, some compute with Floats.
    Without loops every call of the program waits for the next one, so there is no loop to compile."""
    odds = random.Random(seed).random  # the only method whose numbers are the same in every Python

    def some(seq):
        return seq[int(odds() * len(seq))]

    def mix(seq):
        return sorted(seq, key=lambda _: odds())

    def jump(call):
        return call if loops else f'same({call}, 1)'

    floats, records, full, tight = odds() < .3, odds() < .3, odds() < .2, odds() < .3  # full: eight parameters; tight: one offset
    calls, index = not floats and odds() < (.8 if full else .4), not records and odds() < .5  # poke, Bit.mul(w, 8)
    written = ['m', 'a'][:1 if full else some([1, 1, 2])]
    slices = written + ['b'] * (not full and odds() < .4)
    pool = mix(range(0, 32 if records else 48, 8))[:1 if tight else some([2, 2, 3])]
    size, room = some([24, 32, 40]), 160 if records else 64
    fixed = slices + ['n'] + ['i', 'j'] * records + ['acc'] + ['tag'] * (odds() < .5)
    count = 8 if full else some([1, 2, 3] if index else [0, 1, 2])
    params = [f'w{k}' for k in range(min(count, 8 - len(fixed)))]
    still = params[:1] if odds() < .4 else []  # does not change in the loop
    order = mix(slices) + mix(fixed[len(slices):] + params) if odds() < .7 else mix(fixed + params)
    crowded = odds() < .35  # more words in use than there are registers for them at first
    plain = not records and odds() < .5  # without a product
    rows = records and odds() < .6
    words, fresh, fits, serial = ['n', 'acc', *params], [], {}, itertools.count()

    def times(x, k):
        return f'Bit.shl({x}, 1)' if plain else f'Bit.mul({x}, {k})'

    def word():
        return some(words)

    def offset(width, s):
        x = odds()
        if x < .4 and fits.get(s):
            return some(fits[s])
        if x < (.45 if crowded and plain else .95 if tight else .75):
            return str(some(pool) + (some([0, 1, 4]) if not floats and odds() < (.1 if width == 8 else .5) else 0))
        if records:
            row = f'Bit.mul({some("ij")}, {size})'
            return some([row, f'Bit.add({row}, {some(pool)})'])
        x = word() if odds() < .6 else f'Bit.shl({word()}, {some([3, 4, 5])})'
        return f'Bit.and({x}, {some([8, 24, 56])})' if odds() < .4 else f'Bit.add(Bit.and({x}, 48), 8)'

    def access(op, width):
        s = some(written if op == 'Set' else slices)
        return f'byte{op}{width * 8 if width > 1 else ""}({s}, {offset(width, s)}'

    def load():
        return access('Get', 8 if floats else some([8, 8, 8, 8, 4, 1])) + ')'

    def store(new):
        width = 8 if floats else some([8, 8, 8, 8, 8, 4, 1])
        return access('Set', width) + f', {number(1) if floats else new if width == 8 else f"Bit.and({new}, {256 ** width - 1})"})'

    def number(depth):  # never a NaN: which one of two comes out depends on the order of the operands
        x = odds()
        if depth == 0 or x < .3:
            return load()
        a = number(depth - 1)
        return f'Float.{some(["add", "sub"])}({a}, {number(depth - 1)})' if x < .8 else f'Float.mul({a}, {shapes.HALF})'

    def value(depth):
        x = odds()
        if depth == 0 or x < .3:
            return load() if odds() < .6 else word()
        if x < .5:
            return number(1) if floats else f'Bit.{some(["add", "xor", "and", "or" if plain else "mul"])}({value(depth - 1)}, {value(depth - 1)})'
        if x < .7:
            return f'(if {test(depth - 1)} then {arm(depth - 1)} else {arm(depth - 1)})'
        return store(value(depth - 1)) if x < .8 else word()

    def arm(depth):
        if calls and odds() < .4:
            return f'poke({some(written)}, {some(pool)}, {word()})'
        return store(word()) if odds() < .4 else value(depth)

    def test(depth):
        x = odds()
        if crowded and plain and x < .7:  # an index that nothing keeps
            return f'byteGet64({some(slices)}, Bit.add(Bit.and(Bit.shl({word()}, {some([3, 4])}), 48), 8)) < {word()}'
        if x < (.4 if full else .1):
            return f'byteGet64({some(slices)}, {some(pool)}) {some(["<", "=", ">"])} {some(params or ["acc"])}'
        if x < .2:
            return f'({test(0)}) {some(["&&", "||"])} ({test(0)})'
        return f'Bit.and({word()}, {some([1, 3])}) = {some([0, 1])}' if x < .6 else f'{value(depth)} {some(["<", "=", "!=", ">"])} {word()}'

    def lets(count):
        text = ''
        for k in range(count):
            x, name = odds(), f't{next(serial)}'
            if rows and not fresh:  # a row, then a word at a fixed place
                new = f'byteGet64({some(slices)}, Bit.add(Bit.mul(j, {size}), {some(pool)}))'
            elif rows and len(fresh) == 1:
                new = f'byteGet64({some(slices)}, {some(pool)})'
            elif rows and len(fresh) == 2:
                new = f'byteGet64({some(slices)}, Bit.add(Bit.mul(i, {size}), {some(pool)}))'
            elif count > 5 and k < 6 and not records:
                new = f'byteGet64({some(slices)}, Bit.and(Bit.add({word()}, {k * 8}), 56))'
            else:
                new = (load() if x < .4 else store(value(1)) if x < .65 else f'if {test(1)} then {arm(1)} else {arm(1)}' if x < .82 else
                   value(2) if floats or x < .93 else f'fill({some(written)}, {some(["2", "Bit.and(n, 3)"])}, {word()})')
            text += f'let {name} := {new};\n  '
            words.append(name)
            fresh.append(name)
        return text

    def again(**fixed):
        acc, known = 'acc', [f'byteGet64({s}, {x})' for s in fits for x in fits[s]]
        for t in fresh[-9 if crowded else -5:] + ([some(known)] if known and odds() < .5 else []):
            acc = f'Bit.xor({times(acc, 31)}, {t})'
        new = {'n': 'n - 1', 'j': 'j + 1', 'acc': acc, 'tag': some('012')}
        for w in params:
            new[w] = w if w in still or odds() < .3 else some([f'Bit.add({w}, 1)', f'Bit.shr({w}, 1)', word(), value(1), some(fresh or words), some(known or fresh or words)])
        if rows and params and len(fresh) > 1:
            new[params[-1]] = fresh[1]
        return jump(f'go({", ".join((new | fixed).get(p, p) for p in order)})')

    def body(depth):
        known, seen, text = len(words), len(fresh), lets(some([0, 1, 2, 3, 4]) + (6 if crowded and not fresh else 0))
        if depth == 0 or odds() < .15:
            text += again()
        elif index and odds() < .6:
            w, s, off, before = some(params), some(slices), f't{next(serial)}', dict(fits)
            here = f'Bit.shl({w}, 3)' if plain or odds() < .5 else f'Bit.mul({w}, 8)'
            if top and odds() < .3:
                w, off = params[0], top
            elif odds() < .7:
                text += f'let {off} := {here};\n  '
                words.extend([off] * (odds() < .3))
            else:
                off = here
            bound = f'{off} > byteLen({s}) - 8' if odds() < .5 else f'{w} > (byteLen({s}) - 8) / 8'
            bound += f' || {test(0)}' if odds() < .3 else ''
            text += f'if {bound} then ({body(depth - 1)})\n  else '
            fits[s] = fits.get(s, []) + [off]
            text += body(depth - 1)
            fits.clear()
            fits.update(before)
        else:
            text += f'if {f"tag = {some([0, 1, 2])}" if "tag" in order and odds() < .6 else test(1)} then ({body(depth - 1)})\n  else {body(depth - 1)}'
        del words[known:], fresh[seen:]
        return text

    fill = INNER.replace('fill(m, k - 1, Bit.add(x, u))', jump('fill(m, k - 1, Bit.add(x, u))'))
    top = 'top' if index and odds() < .4 else ''
    out = 'Bit.add(acc, n)'
    for w in params:
        out = f'Bit.xor({times(out, 3)}, {w})'
    head = f'let top := {"Bit.shl(w0, 3)" if plain or odds() < .5 else "Bit.mul(w0, 8)"};\n  ' if top else ''
    head += f'if {" || ".join(["n = 0"] + [f"byteLen({s}) < {room}" for s in slices])} then {out} else\n  '
    if records:
        head += f'if i >= 4 then {out} else\n  if j >= 4 then {again(i="i + 1", j=some(["0", "i", "i + 1"]), **{w: w for w in params})} else\n  '
    kinds = {'b': 'Bytes', 'm': 'MutBytes', 'a': 'MutBytes'}
    first = {'n': 'Bit.and(n, 15)', 'i': '0', 'j': '1', 'acc': '1', 'tag': '0'} | {w: some(['p', 'q', 'Bit.and(p, 63)', 'Bit.and(q, 7)', 'Bit.shl(q, 60)']) for w in params}
    return (SAME * (not loops) + shapes.POKE * calls + fill * (not floats) + f'\npartial def go({", ".join(f"{p}: {kinds.get(p, "u64")}" for p in order)}) : u64 :=\n  {head}{body(2 if crowded else some([1, 1, 2]))}\n'
            + shapes.MAIN.replace('a: Bytes', 'a: MutBytes') + f'go({", ".join(first.get(p, p) for p in order)})')


def random_calls(seed, loops=True):
    """Three functions that call each other with one to eight arguments: in lets, conditions, arms, arguments, indexes,
    operands and stored words, on both sides of an operator, and as the value of a function without a loop. Some call
    themselves before their last step, some also in it. swap returns the word it overwrites, so the order of calls shows."""
    odds = random.Random(f'calls {seed}').random

    def some(seq):
        return seq[int(odds() * len(seq))]

    floats, made, total = odds() < .2, [('swap', ['m', 'w', 'w'])], set()
    text = SAME * (not loops) + SWAP

    def expression(words, own, depth):
        def word():
            return some(words) if odds() < .85 else str(some([0, 1, 3, 8, 255, 4294967296]))

        def call(depth):
            name, params = some(made if odds() < .7 else [own])
            fuel = 'k - 1' if name == own[0] else f'Bit.and({word()}, 1)'
            return f'{name}({", ".join({"m": "m", "k": fuel}.get(p) or term(depth - 1) for p in params)})'

        def term(depth):
            x = odds()
            if depth <= 0 or x < .25:
                return word()
            if x < .5:
                return call(depth)
            if x < .6:
                return f'byteGet64(m, Bit.and({term(depth - 1)}, 24))'
            if x < .68:
                return f'byteSet64(m, Bit.and({term(depth - 1)}, 24), {term(depth - 1)})'
            if x < .78:
                return f'(if {test(depth - 1)} then {term(depth - 1)} else {term(depth - 1)})'
            if floats and x < .88:
                a, b = (f'Float.fromU64(Bit.and({term(depth - 1)}, 1023))' for _ in '12')
                return f'Float.{some(["add", "sub", "mul"])}({a}, {b})'
            return f'Bit.{some(["add", "sub", "mul", "xor", "and"])}({term(depth - 1)}, {term(depth - 1)})'

        def test(depth):
            x = odds()
            if x < .2 and depth > 0:
                return f'({test(depth - 1)} {some(["&&", "||"])} {test(depth - 1)})'
            return f'Bit.and({term(depth)}, {some([1, 3, 6])}) {some(["=", "!="])} 0' if x < .6 else f'{term(depth)} {some(["<", ">=", "=", ">"])} {term(depth - 1)}'

        return term, test

    for name in ['one', 'two', 'three']:
        count, serial = some([0, 1, 2, 3, 4, 5, 6]), itertools.count()
        params = ['k', 'm', *['w'] * count]
        params = sorted(params, key=lambda _: odds())
        named = [p if p != 'w' else f'w{next(serial)}' for p in params]
        words = [p for p in named if p != 'm']
        term, test = expression(words, (name, params), 2)
        tail, body, shape = odds() < .4, '', odds()
        last = f'{name}({", ".join({"m": "m", "k": "k - 1"}.get(p) or term(1) for p in params)})'
        stop = f'if k = 0 || k > 3 || byteLen(m) < 32{" || " + test(1) if odds() < .3 else ""} then {some(words)} else\n  '
        for k in range(some([0, 1, 1, 2, 3])):
            body += f'let t{k} := {term(2)};\n  '
            words.append(f't{k}')
        value = (last if loops else f'same({last}, 1)') if tail else term(2)
        arms = [value, f'({term(2)})']
        body += value if shape < .3 else f'if {test(1)} then {arms[shape < .6]}\n  else {arms[shape >= .6]}'
        if all(f'{f}(' not in stop + body for f in ['one', 'two', 'three'] if f not in total):
            total.add(name)
        text += f'\n{"def" if name in total else "partial def"} {name}({", ".join(f"{p}: {'MutBytes' if p == 'm' else 'u64'}" for p in named)}) : u64 :=\n  {stop}{body}'
        made.append((name, params))
    name, params = made[-1]
    first = iter(['p', 'q', 'n', '7', 'Bit.xor(p, q)', 'Bit.and(q, 15)'])
    return text + '\n' + shapes.MAIN + f'{name}({", ".join({"m": "m", "k": "Bit.add(Bit.and(n, 1), 1)"}.get(p) or next(first) for p in params)})'


FAR = '''
partial def far(k: u64, x: u64, y: u64, z: u64, u: u64, v: u64) : u64 :=
  if k = 0 || k > 3 then Bit.add(Bit.mul(x, 3), Bit.xor(y, z)) else Bit.xor(far(k - 1, v, Bit.add(u, 1), x, Bit.mul(y, 7), z), Bit.add(u, v))
partial def near(k: u64, x: u64) : u64 := if k = 0 || k > 3 then x else Bit.add(near(k - 1, Bit.mul(x, 5)), k)'''


def random_inlined(seed, loops=True):
    """A loop with one to eight parameters that contains loops the compiler can write in its place: one or two after each
    other, one in an argument of the other. Their start values, guards, steps and results can call a function that uses
    every register it may. Most parameters and lets of the outer loop are read only behind the inner ones."""
    odds = random.Random(f'inlined {seed}').random
    late, text = odds() < .7, SAME * (not loops) + SWAP + AT + ATM + FAR

    def some(seq):
        return seq[int(odds() * len(seq))]

    def value(words, depth, calls=0.):  # calls: how likely one is; it is in any place, also behind a name
        x = odds()
        if calls and odds() < calls:
            return some([f'near({value(["1", "2"], 0)}, {value(words, depth - 1)})', f'far({some(["1", "Bit.and(" + some(words) + ", 1)"])}, {", ".join(value(words, 0) for _ in range(5))})'])
        if depth <= 0 or x < .35:
            return some(words) if odds() < .9 else str(some([0, 1, 7, 255, 4294967296]))
        if x < .85:
            return f'Bit.{some(["add", "sub", "mul", "xor", "and"])}({value(words, depth - 1, calls)}, {value(words, depth - 1, calls)})'
        return f'(if {value(words, 0)} {some(["<", "=", ">="])} {value(words, 0)} then {value(words, depth - 1, calls)} else {value(words, depth - 1)})'

    inner = []
    for name in ['scan', 'step']:
        words = [f'x{k}' for k in range(some([1, 2, 2, 3, 4]))]
        slice_, params = some(['', 'b', 'm']), ['i', *words]
        params = sorted(params + [slice_] * bool(slice_), key=lambda _: odds())
        place = some(['', 'guard', 'let', 'step', 'step', 'end'])  # where this loop calls, so that one call does not hide another
        load = {'b': ['at(b, i)'] * 2, 'm': ['atm(m, i)'] * 2}.get(slice_, [])
        guard = f'i >= {some([3, 5, 9])}' + (f' || {value(words, 1)} = {value(words, 1, .4 * (place == "guard"))}' if odds() < .4 or place == 'guard' else '')
        head = 'let y := ' + value(words + ['i'], 2, .3 * (place == 'let')) + ';\n  ' if odds() < .3 or place == 'let' else ''
        seen = words + ['i'] + load + ['y'] * bool(head)
        steps = [p if p == slice_ else 'i + 1' if p == 'i' else value(seen, 2, .3 * (place == 'step')) for p in params]
        last = f'{name}({", ".join(steps)})'
        end = value(words + ['i'], 1, .4 * (place == 'end'))
        middle = f'if {value(seen, 1)} = {value(seen, 1)} then {value(seen, 1)} else ' if odds() < .3 else ''
        types = {'b': 'Bytes', 'm': 'MutBytes'}
        text += (f'\npartial def {name}({", ".join(f"{p}: {types.get(p, 'u64')}" for p in params)}) : u64 :=\n  if {guard} then {end} else\n  '
                 f'{head}{middle}{last if loops else f"same({last}, 1)"}')
        inner.append((name, params))

    words = [f'w{k}' for k in range(some([0, 1, 2, 3, 4, 5]))]
    params = sorted(['k', *words] + ['b'] * (any('b' in p for _, p in inner)) + ['m'] * (any('m' in p for _, p in inner) or odds() < .4), key=lambda _: odds())
    early = words[:len(words) // 2] or ['k']  # the others wait until the loops are done

    def loop(which, names, nested=0.):
        name, wants = inner[which]
        args = [p if p in ('b', 'm') else f'Bit.and({value(names, 1, .2)}, 7)' if p == 'i' else
                loop(1 - which, names) if nested and odds() < nested else value(names, 1, .2) for p in wants]
        return f'{name}({", ".join(args)})'

    body, names = '', (early if late else ['k', *words])[:]
    for n in range(some([0, 1, 2])):
        body += f'let t{n} := {value(names, 2, .1)};\n  '
        words.append(f't{n}')
        if not late or odds() < .3:
            names.append(f't{n}')
    for n in range(some([1, 1, 2, 2, 3])):
        body += f'let r{n} := {loop(some([0, 1]), names, some([0, 0, .5]))};\n  '
        names.append(f'r{n}')
        words.append(f'r{n}')
        if odds() < .3:
            body += f'let s{n} := {value(words, 1, .3)};\n  '
            words.append(f's{n}')
    if 'm' in params and odds() < .7:
        body += f'let q := swap(m, {value(words, 1)}, {value(words, 1)});\n  '
        words.append('q')
    steps = [{'k': 'k - 1'}.get(p, p) if p in ('b', 'm', 'k') else some([p, f'Bit.xor({p}, {value(words, 1)})', value(words, 2, .1)]) for p in params]
    last = f'outer({", ".join(steps)})'
    last = last if loops else f'same({last}, 1)'
    end = value(words, 2, .1)
    body += last if odds() < .6 else f'if {value(words, 1)} < {value(words, 1, .1)} then {end} else {last}'
    types = {'b': 'Bytes', 'm': 'MutBytes'}
    first = value([w for w in params if w not in ('b', 'm')], 2)
    text += f'\npartial def outer({", ".join(f"{p}: {types.get(p, 'u64')}" for p in params)}) : u64 :=\n  if k = 0 || k > 3 then {first} else\n  {body}'
    given = iter(['p', 'q', 'n', '7', 'Bit.xor(p, q)'])
    start = ', '.join({'b': 'a', 'm': 'm', 'k': 'Bit.add(Bit.and(n, 1), 2)'}.get(p) or next(given) for p in params)
    return text + '\n' + shapes.MAIN + f'outer({start})'


AT = '''
def at(b: Bytes, i: u64) : u64 := if i >= Bit.shr(byteLen(b), 3) then i else byteGet64(b, Bit.shl(i, 3))'''
ATM = '''
def atm(m: MutBytes, i: u64) : u64 := if i >= Bit.shr(byteLen(m), 3) then i else byteGet64(m, Bit.shl(i, 3))'''
APPEND = AT + '''
partial def append(b: ByteBuf, k: u64, x: u64) : ByteBuf := if k = 0 || byteBufLen(b) > 1024 then b else append(byteBufPush64(b, x), k - 1, Bit.add(x, k))'''


def random_buffers(seed, loops=True):
    """Two functions with three to eight arguments that take a ByteBuf and return it. They store words, call themselves,
    each other and one that makes the buffer longer, and pass its bytes on as Bytes and as MutBytes. The bytes of a buffer
    that a call returns may be at another address. Some programs use an effect."""
    odds = random.Random(f'buffers {seed}').random

    def some(seq):
        return seq[int(odds() * len(seq))]

    effect, made, text = ' uses [Atomic]' * (odds() < .4), [], ''
    for name in ['one', 'two']:
        words = [f'w{k}' for k in range(some([1, 2, 3, 4, 5, 6]))]
        params, serial, buf = ['b', 'k', *words], itertools.count(), 'b'
        if odds() < .5:
            params.sort(key=lambda _: odds())

        def value(depth, read=True):  # read: the buffer has not moved yet
            x = odds()
            if depth == 0 or x < .4:
                return some(words) if odds() < .85 else str(some([0, 1, 7, 255, 4294967296]))
            if x < .7 or not read:
                return f'Bit.{some(["add", "sub", "mul", "xor", "and"])}({value(depth - 1, read)}, {value(depth - 1, read)})'
            return some([f'at(byteBufBytes({buf}), {value(0)})', f'sum(byteBufBytes({buf}), 0, {value(depth - 1)})', f'Bit.shr(byteBufLen({buf}), 3)'])

        def call(callee, own):
            return f'{callee[0]}({", ".join({"b": buf, "k": own}.get(p) or value(1, False) for p in callee[1])})'

        def test():
            return f'{value(1)} {some(["=", "!=", "<", ">="])} {value(1)}' if odds() < .5 else f'Bit.and({value(1)}, {some([1, 3])}) {some(["=", "!="])} 0'

        body = f'if k = 0 || k > 3 || byteBufLen(b) < 64{" || " + test() if odds() < .3 else ""} then b else\n  '
        for _ in range(some([0, 1, 2, 3, 4])):
            n, x = next(serial), odds()
            if x < .4:
                new = value(2) if x < .3 else f'swap(byteBufMutBytes({buf}), {value(1, False)}, {value(1, False)})'
                body += f'let t{n} := {new};\n  '
                words.append(f't{n}')
                continue
            itself = x < .85 or not made
            fuel = 'k - 1' if itself else f'Bit.and({some(words)}, 1)'
            new = (f'byteBufSet64({buf}, Bit.and({some(words)}, 7), {value(1, False)})' if x < .6 else f'append({buf}, Bit.and({some(words)}, 3), {value(1, False)})' if x < .75 else
                   call((name, params) if itself else made[0], fuel))
            body += f'let b{n} := {new};\n  '
            buf = f'b{n}'
            if x >= .6:
                body += f'if byteBufLen({buf}) < 64 then {buf} else\n  '
        last = call((name, params), 'k - 1')
        last = last if loops else f'same({last}, 1)'
        other = call(made[0], 'Bit.and(k, 1)') if made and odds() < .5 else buf
        shape = odds()
        body += last if shape < .3 else f'if {test()} then {last} else {other}' if shape < .6 else f'if {test()} then {other} else {last}' if shape < .9 else other
        types = {'b': 'ByteBuf'}
        text += f'\npartial def {name}({", ".join(f"{p}: {types.get(p, 'u64')}" for p in params)}) : ByteBuf{effect} :=\n  {body}'
        made.append((name, params))
    first = iter(['p', 'q', 'n', '7', 'Bit.xor(p, q)', 'Bit.and(q, 15)'])
    given = {'b': 'byteBuf(64)', 'k': 'Bit.add(Bit.and(n, 1), 1)'}
    return (SAME.replace('x: u64', 'x: ByteBuf').replace(') : u64', ') : ByteBuf') * (not loops) + SWAP + SUM + APPEND + text + '\n' + shapes.MAIN.replace(' :=', f'{effect} :=')
            + f'let c := two({", ".join(given.get(p) or next(first) for p in made[1][1])});\n  let r := sum(byteBufBytes(c), 0, n);\n  let z := byteBufDrop(c);\n  r')


def random_guards(seed, loops=True):
    """A loop with one to three states that walks over one to three slices. Each access lies behind a test of its index,
    written in any of the forms that say so: x >= L, L <= x, x < L, with other tests before or behind it, and with the arms
    either way round. Both arms mostly go on with the loop: the one for an index behind the end only changes the state,
    starts again at 0, moves on or computes. The bounds byteLen(s) - k have few different k, and some rounds exchange two
    slices, which ends what a register held about their lengths."""
    odds = random.Random(f'guards {seed}').random

    def some(seq):
        return seq[int(odds() * len(seq))]

    states = some([1, 2, 2, 3])
    slices = some([['a'], ['b'], ['m'], ['a', 'b'], ['a', 'b'], ['b', 'm'], ['a', 'b', 'm']])
    widths, turns, calls, flag = [some([1, 8, 32, 64]) for _ in range(some([1, 2]))] + [1], 'a' in slices and 'b' in slices and odds() < .3, odds() < .2, odds() < .3
    words = ['i', 'j', 'acc', 'w'][:some([3, 4])]
    if len(slices) + (states > 1) + len(words) + 1 + flag > 8:
        words, flag = words[:7 - len(slices) - (states > 1)], False
    params = slices + ['st'] * (states > 1) + words + ['n'] + ['t'] * flag
    if odds() < .5:
        params.sort(key=lambda _: odds())
    serial = itertools.count()

    def value(depth, seen):
        x = odds()
        if depth == 0 or x < .5:
            return some(seen) if odds() < .85 else str(some([1, 7, 255, 64]))
        return f'Bit.{some(["add", "xor", "mul", "and"])}({value(depth - 1, seen)}, {value(depth - 1, seen)})'

    def test(seen):
        if flag and odds() < .3:
            return some(['t', '!t'])
        return f'{some(seen)} {some(["=", "!=", "<", "<=", ">", ">="])} {value(1, seen)}' if odds() < .5 else f'Bit.and({some(seen)}, {some([1, 3])}) {some(["=", "!="])} 0'

    def guard(s, x, k):
        """(says that k bytes at x are not all in s, says that they are)"""
        size = f'byteLen({s})'
        if k == 1 and odds() < .8:
            return some([f'{x} >= {size}', f'{size} <= {x}', f'!({x} < {size})']), some([f'{x} < {size}', f'{size} > {x}', f'!({x} >= {size})'])
        return (f'{size} < {k} || ' + some([f'{x} > {size} - {k}', f'{size} - {k} < {x}']),
                some([f'{size} >= {k}', f'{k} <= {size}']) + ' && ' + some([f'{x} <= {size} - {k}', f'{size} - {k} >= {x}']))

    def step(state, seen, only=False):
        """only: nothing but the state changes, and a later one follows"""
        to = state + 1 + int(odds() * (states - state - 1)) if only else int(odds() * states)
        still = only or to > state and odds() < .3
        new = {'st': str(to), 'n': 'n' if still else 'n - 1', 't': some(['t', 'true', 'false']) if only or odds() < .5 else test(seen)}
        for w in words:
            x = odds()
            new[w] = (w if x < .8 else some(['0', '1'])) if only else some([f'Bit.add({w}, 1)', f'Bit.add({w}, {some(widths)})', w, '0']) if w in 'ij' and x < .7 else w if x < .2 else f'Bit.and({value(2, seen)}, 127)' if w in 'ij' and x < .95 else value(2, seen)
        if not only and odds() < .8:
            new['acc'] = f'Bit.add(Bit.mul(acc, 31), {value(1, seen)})'
        if turns and not only and odds() < .4:
            new |= {'a': 'b', 'b': 'a'}
        call = f'go({", ".join(new.get(p, p) for p in params)})'
        return call if loops else f'same({call}, 1)'

    def access(s, x, k, seen):
        name = f'v{next(serial)}'
        read = {1: f'byteGet({s}, {x})', 8: f'byteGet64({s}, {x})', 32: f'byteGet64({s}, Bit.add({x}, {some([0, 8, 24])}))', 64: f'byte{some(["Eq", "Lt"])}Mask({s}, {x}, {some([96, 97])})'}[k]
        if s == 'm' and k < 64 and odds() < .5:
            read = f'byteSet({s}, {x}, Bit.and({some(seen)}, 255))' if k == 1 else f'byteSet64({s}, {x}, {some(seen)})'
        if k == 32 and 'Bit.add' in read and odds() < .5:
            read = f'byteGet64({s}, {x})'
        return f'let {name} := {read};\n    ', seen + [name]

    def body(state, depth, seen):
        x = odds()
        if depth == 0 or x < .1:
            return step(state, seen) if odds() < .93 else value(2, seen)
        if x < .3:
            first = step(state, seen, True) if state < states - 1 and odds() < .5 else body(state, depth - 1, seen)
            return f'if {test(seen)} then ({first})\n    else ({body(state, depth - 1, seen)})'
        s, at, k = some(slices), some('ij'), some(widths)
        out, inside = guard(s, at, k)
        if odds() < .3:
            more = test(seen)
            out, inside = some([(f'{out} || {more}', f'{inside} && {more}'), (f'{more} || {out}', f'{more} && {inside}')])
        text, known = access(s, at, k, seen)
        if calls and 'm' in slices and odds() < .4:
            name = f'v{next(serial)}'
            text, known = text + f'let {name} := poke(m, {at}, {some(known)});\n    ', known + [name]
        behind = step(state, seen, True) if state < states - 1 and odds() < .6 else step(state, seen) if odds() < .7 else body(state, depth - 1, seen)
        here = text + body(state, depth - 1, known)
        return f'if {out} then ({behind})\n    else ({here})' if odds() < .75 else f'if {inside} then ({here})\n    else ({behind})'

    text = f'({body(states - 1, some([1, 2, 3]), words)})'
    for k in reversed(range(states - 1)):
        text = f'if st = {k} then ({body(k, some([1, 2, 2]), words)})\n  else {text}'
    kinds, out = {'a': 'Bytes', 'b': 'Bytes', 'm': 'MutBytes', 't': 'bool'}, 'Bit.xor(acc, Bit.add(Bit.mul(i, 5), j))'
    first = {'st': '0', 'i': some(['0', 'Bit.and(p, 127)']), 'j': some(['0', 'Bit.and(q, 63)', 'q']), 'acc': 'p', 'w': 'q', 't': 'p < q'}
    return (SAME * (not loops) + shapes.POKE * (calls and 'm' in slices) + f'\npartial def go({", ".join(f"{p}: {kinds.get(p, "u64")}" for p in params)}) : u64 :=\n  if n = 0 then {out} else\n  {text}\n'
            + shapes.MAIN + f'go({", ".join(first.get(p, p) for p in params)})')


def random_states(seed, loops=True):
    """A function over words and bools: a loop with one to four states, or no loop at all. Conditions nest && || ! and
    value-ifs, and are also values, arguments and results. A step keeps the counter only when it goes to a later state."""
    odds = random.Random(f'states {seed}').random

    def some(seq):
        return seq[int(odds() * len(seq))]

    plain = odds() < .6  # bools only as conditions
    shape = some(['word', 'word', 'buffer'] if plain else ['word', 'word', 'word', 'bool', 'buffer'])
    states, kind = some([0, 1, 2, 3, 3, 4, 4]), {'word': 'u64', 'bool': 'bool', 'buffer': 'ByteBuf'}[shape]
    words, bools = [f'w{k}' for k in range(some([1, 2, 3]))], [f't{k}' for k in range(0 if plain else some([0, 1, 2]))]
    params = ['st'] * (states > 1) + ['n'] * (states > 0) + words + bools + ['b'] * (shape == 'buffer')
    if odds() < .5:
        params.sort(key=lambda _: odds())
    serial, helper = itertools.count(), not plain and odds() < .4  # holds: a bool result and a bool argument
    stop = 'n = 0' * (states > 0) + ' || ' * (states > 0 and shape == 'buffer') + 'byteBufLen(b) < 64' * (shape == 'buffer')
    early = bool(stop) and odds() < .3  # the end is tested before the state
    readable = [shape == 'buffer' and 'b']  # not behind an argument that moves it

    def value(depth):
        x = odds()
        if depth == 0 or x < .5:
            return some(words) if odds() < .85 else str(some([0, 1, 3, 255, 4294967296]))
        if 'b' in readable and x < .6:
            return f'byteBufGet64(b, Bit.and({some(words)}, 7))'
        return f'(if {test(depth - 1)} then {value(depth - 1)} else {value(depth - 1)})' if x < .75 else f'Bit.{some(["add", "sub", "mul", "xor", "and"])}({value(depth - 1)}, {value(depth - 1)})'

    def test(depth):
        x = odds()
        if depth and x < .35:
            return f'({test(depth - 1)} {some(["&&", "||", "||"])} {test(depth - 1)})'
        if depth and x < .45:
            return f'!({test(depth - 1)})'
        if depth and x < .5 and not plain:
            return f'(if {test(0)} then {test(depth - 1)} else {test(0)})'
        if helper and depth and x < .58:
            return f'holds({test(0)}, {value(1)}, {some(words)})'
        if bools and x < .8:
            return some(['', '', '!']) + some(bools)
        return f'{some(words)} {some(["=", "!=", "<", "<=", ">", ">="])} {value(min(depth, 1))}' if odds() < .7 else f'Bit.and({some(words)}, {some([1, 2, 3])}) {some(["=", "!="])} 0'

    def buffer(depth):
        if depth == 0 or odds() < .3:
            return 'b'
        if odds() < .5:
            return f'(if {test(1)} then {buffer(depth - 1)} else {buffer(depth - 1)})'
        return some([f'byteBufSet64({buffer(depth - 1)}, Bit.and({some(words)}, 7), {some(words)})',
                     f'byteBufSet({buffer(depth - 1)}, Bit.and({some(words)}, 63), Bit.and({some(words)}, 255))'])

    def result():
        return buffer(2) if shape == 'buffer' else test(2) if shape == 'bool' else value(2) if odds() < .6 else some(words)

    def step(state, jump=False):  # jump: only to a later state
        to = state + 1 + int(odds() * (states - state - 1)) if jump else int(odds() * states)
        still = jump or to > state and odds() < .6
        new = {'st': str(to), 'n': 'n' if still else 'n - 1', 'b': 'b' if jump else buffer(2)}
        kept = [readable.pop()]
        for w in words:
            new[w] = w if jump or odds() < .4 else value(2)
        for t in bools:
            new[t] = t if jump or odds() < .4 else test(1)
        readable.extend(kept)
        call = f'go({", ".join(new[p] for p in params)})'
        return call if loops else f'same({call}, 1)'

    def body(state, depth):
        text, seen = '', (len(words), len(bools))
        for _ in range(some([0, 0, 0, 0, 1, 2])):
            name = f'x{next(serial)}'
            isbool = not plain and odds() < .25
            text += f'let {name} := {test(1) if isbool else value(2)};\n    '
            (bools if isbool else words).append(name)
        if depth and odds() < .8:
            arms = [f'({step(state, True)})' if state < states - 1 and odds() < .5 else f'({body(state, depth - 1)})', f'({body(state, depth - 1)})']
            text += f'if {test(2)} then {{}}\n    else {{}}'.format(*arms[::some([1, 1, -1])])
        else:
            text += step(state) if states and odds() < .85 else result()
        del words[seen[0]:], bools[seen[1]:]
        return text

    end = f'if {stop} then {"b" if shape == "buffer" else result()} else\n    '
    text = '' if early or not stop else end
    all_states = [f'({text}{body(k, some([1, 2, 2]))})' for k in range(max(states, 1))]
    if states > 1 and odds() < .5:
        all_states.append(result() if shape != 'buffer' else 'b')
    for k in reversed(range(len(all_states) - 1)):
        all_states[k:] = [f'if st = {k} then {all_states[k]}\n  else {all_states[k + 1]}']
    first = iter(['p', 'q', 'Bit.and(q, 15)'])
    given = {'st': str(int(odds() * max(states, 1))), 'n': 'Bit.and(n, 31)', 'b': 'byteBuf(64)', 't0': 'Bit.and(f, 1) = 0', 't1': 'p < g'}
    call = f'go({", ".join(given.get(p) or next(first) for p in params)})'
    if shape == 'buffer':
        call = f"""
  let c := {call};
  let r := sum(byteBufBytes(c), 0, n);
  let z := byteBufDrop(c);
  r"""
    types = {'b': 'ByteBuf', 't0': 'bool', 't1': 'bool'}
    return (SAME.replace('x: u64', f'x: {kind}').replace(') : u64', f') : {kind}') * (not loops) + SUM * (shape == 'buffer') + HOLDS * helper
            + f'\n{"partial def" if states else "def"} go({", ".join(f"{p}: {types.get(p, 'u64')}" for p in params)}) : {kind} :=\n  {end * early}{all_states[0]}\n'
            + shapes.MAIN + (f'if {call} then 1 else 0' if shape == 'bool' else call))


def random_fields(seed, loops=True):
    """Two or three nested counts written as one loop, over records m[i * K + 8 * k] as in n bodies. A field of record i is
    loaded before the inner count, unless a store may change it, and record j may be record i. Stores, calls, loops inside
    and arms lie between the uses. No product is rounded, since ARM64 rounds x + y * z once and x64 twice."""
    odds = random.Random(f'fields {seed}').random

    def some(seq):
        return seq[int(odds() * len(seq))]

    size, count = some([(16, 4), (24, 2), (24, 3), (24, 5), (32, 2), (40, 3), (48, 2), (56, 2), (56, 5)])
    outer, reads, serial = odds() < .3, some(['m', 'm', 'b']), itertools.count()
    params = ['m'] + ['b'] * (reads == 'b') + ['o'] * outer + ['i', 'j', 'acc'] + ['w'] * (odds() < .5)
    if odds() < .5:
        params.sort(key=lambda _: odds())
    calls, few = some([0, 0, 0, 0, .15]), [8 * int(odds() * (size // 8)) for _ in range(some([2, 3, 4]))]

    def field(s, record):
        k = some(few)
        at = some([f'{record} * {size}', f'Bit.mul({record}, {size})']) if odds() < .2 else f'{record} * {size}'
        return f'{s}, {at} + {k}' if k else f'{s}, {at}'

    def value(depth, seen):
        x = odds()
        if depth == 0 or x < .55:
            return f'byteGet64({field(some([reads, "m"]), some("iij"))})' if odds() < .6 or not seen else some(seen)
        if x < .7:
            return f'Float.mul({value(depth - 1, seen)}, {some([4602678819172646912, 13830554455654793216])})'  # 0.5 or -1
        return f'Float.{some(["add", "sub"])}({value(depth - 1, seen)}, {value(depth - 1, seen)})'

    def step(inner, seen):
        new = {'i': 'i', 'j': some(['j + 1', 'j + 1', 'j + 1', 'j + 2'])} if inner else {'i': 'i + 1', 'j': some(['0', '0', '1', 'i', 'i + 1', 'i + 1', 'i + 2'])}
        if inner and odds() < .1:
            new = {'i': 'i + 1', 'j': some(['0', 'j', 'i'])}
        mixed = some(seen) if seen else 'acc'
        new['acc'] = f'Bit.add(Bit.mul(acc, 31), {mixed})' if odds() < .8 else 'acc'
        new['w'] = f'Bit.xor(w, {mixed})' if odds() < .3 else 'w'
        call = f'go({", ".join(new.get(p, p) for p in params)})'
        return call if loops else f'same({call}, 1)'

    def body(depth, seen):
        text = ''
        for _ in range(some([1, 2, 3, 4, 5, 7])):
            name, x = f'x{next(serial)}', odds()
            if x < calls:
                text += f'let {name} := {some(["turn(m, i)", "turn(m, Bit.mul(j, 8))", "move(m, 2, i)", "move(m, j, acc)", "sum(b, 0, acc)" if reads == "b" else "move(m, i, j)"])};\n    '
            elif x < .55:
                text += f'let {name} := {value(2, seen)};\n    '
                seen = seen + [name]
            else:
                text += f'let {name} := byteSet64({field("m", some("ijj"))}, {value(2, seen)});\n    '
        if depth and odds() < .3:
            test = some([f'Bit.and({some(seen or ["i"])}, {some([1, 2, 8])}) = 0'] + ['i < j', 'i = j', 'Bit.and(j, 1) = 0'])
            return text + f'if {test} then ({body(depth - 1, seen)})\n    else ({body(depth - 1, seen)})'
        return text + step(True, seen)

    def either(name, end, then, other):
        return some([f'if {name} >= {end} then {then} else\n    {other}', f'if {end} <= {name} then {then} else\n    {other}', f'if {name} < {end} then ({other})\n  else {then}'])

    text = either('j', count, step(False, []), body(2, []))
    done = f'go({", ".join({"o": "o + 1", "i": "0", "j": "1"}.get(p, p) for p in params)})'
    text = either('i', count, (done if loops else f'same({done}, 1)') if outer else some(['0', '0', '0', 'acc']), text)
    text = f'if o >= 2 then {some(["0", "acc"])} else\n  {text}' if outer else text
    first = {'o': '0', 'i': '0', 'j': some(['0', '1']), 'acc': 'p', 'w': 'q'}
    need = f'byteLen(m) >= {size * count}' + f' && byteLen(b) >= {size * count}' * (reads == 'b')
    kinds = {'m': 'MutBytes', 'b': 'Bytes'}
    return (SAME * (not loops) + MOVE + SUM * (reads == 'b') + f'\npartial def go({", ".join(f"{p}: {kinds.get(p, "u64")}" for p in params)}) : u64\n  requires {need}\n:=\n  {text}\n'
            + shapes.MAIN + f'if {need} then go({", ".join(first.get(p, p) for p in params)}) else p')


def random_arms(seed, loops=True):
    """A loop whose last parameter is its state. A step that names the next state may go straight to the arm of that state,
    if nothing was computed or tested before it. So tests of the state stand behind other tests, that change or stay the
    same in every round, behind lets, in both arms and in conditions of two parts."""
    odds = random.Random(f'arms {seed}').random

    def some(seq):
        return seq[int(odds() * len(seq))]

    states, words, still, serial = some([2, 2, 3, 4]), ['x', 'y', 'z'][:some([1, 2, 3])], ['c', 'e'][:some([0, 1, 2])], itertools.count()
    params = ['n', *words, *still] + ['b'] * (odds() < .3)
    params.sort(key=lambda _: odds())
    params.append('st')

    def value(depth, seen):
        x = odds()
        if depth == 0 or x < .5:
            return some(seen) if odds() < .85 else str(some([0, 1, 3, 255]))
        return f'Bit.{some(["add", "sub", "mul", "xor", "and"])}({value(depth - 1, seen)}, {value(depth - 1, seen)})'

    def test(seen):
        x = odds()
        if 'b' in params and x < .3:
            at = some(words)
            return some([f'{at} >= byteLen(b)', f'Bit.shr({at}, 3) >= byteLen(b)'])
        if still and x < .55:
            return f'{some(still)} {some(["=", "!=", "<", ">", ">="])} {some(["0", "1", "3", "4"])}' if len(still) < 2 or odds() < .7 else f'c {some(["=", "<", ">="])} e'
        if x < .7:
            return f'{some(words)} {some(["=", "!=", ">"])} 0'
        return f'{some(seen)} {some(["=", "!=", "<", "<=", ">", ">="])} {some(["1", "7", "40", "n"])}' if x < .85 else f'Bit.and({some(seen)}, {some([1, 2, 3])}) {some(["=", "!="])} 0'

    def step(seen):
        new = {'n': 'n - 1', 'st': str(int(odds() * states)) if odds() < .85 else some(['st', f'Bit.and({some(seen)}, 1)'])}
        for w in words:
            new[w] = w if odds() < .5 else some([f'{value(1, seen)}', f'Bit.add({w}, 1)', f'Bit.and({value(1, seen)}, 63)'])
        call = f'go({", ".join(new.get(p, p) for p in params)})'
        return call if loops else f'same({call}, 1)'

    def body(depth, seen, ended, left):
        if not ended and (depth == 0 or odds() < .4):
            return f'if n = 0 then {value(1, seen)} else\n    {body(depth, seen, True, left)}'
        if depth == 0:
            return step(seen) if odds() < .85 else value(2, seen)
        x, text = odds(), ''
        if x < .15:
            name = f'v{next(serial)}'
            return f'let {name} := {value(2, seen)};\n    ' + body(depth - 1, seen + [name], ended, left)
        if x < .55 and len(left) > 1:
            k = some(left)
            return f'if st = {k} then ({body(depth - 1, seen, ended, [k])})\n    else ({body(depth - 1, seen, ended, [z for z in left if z != k])})'
        cond = test(seen)
        if odds() < .3:
            cond = f'{cond} {some(["&&", "||", "||"])} {test(seen)}'
        return f'if {cond} then ({body(depth - 1, seen, ended, left)})\n    else ({body(depth - 1, seen, ended, left)})'

    first = {'n': 'n', 'st': str(int(odds() * states)), 'x': 'p', 'y': 'q', 'z': 'Bit.and(q, 15)', 'c': 'Bit.and(p, 7)', 'e': 'Bit.and(q, 3)'}
    return (SAME * (not loops) + f'\npartial def go({", ".join(f"{p}: " + ("Bytes" if p == "b" else "u64") for p in params)}) : u64 :=\n  {body(some([3, 4, 5]), words, False, list(range(states)))}\n'
            + shapes.MAIN + f'go({", ".join(first.get(p, p) for p in params)})')


THREE, FACTOR = 4613937818241073152, 4610785298501913805 >> 27 << 27  # 3, and 1.8 cut to 26 bits
COPIES = """
partial def same(m: {T}, k: u64) : {T} := if k = 0 then m else same(m, k - 1)"""
OWNERS = {  # type: its functions, and a loop that fills one with the words of b
    'ByteBuf': ('byteBuf(Bit.mul({}, 8))', 'byteBufGet64', 'byteBufSet64', """
partial def take(m: ByteBuf, b: Bytes, j: u64) : ByteBuf :=
  if j > 4096 || Bit.add(Bit.mul(j, 8), 8) > byteBufLen(m) then m else
  let o := Bit.and(Bit.mul(j, 8), 248);
  let x := if byteLen(b) < 8 || o > byteLen(b) - 8 then 4607182418800017408 else byteGet64(b, o);
  @take(byteBufSet64(m, j, x), b, j + 1)@
partial def sum(m: ByteBuf, j: u64, x: u64) : u64 :=
  if j > 4096 || Bit.add(Bit.mul(j, 8), 8) > byteBufLen(m) then (let d := byteBufDrop(m); x) else
  let y := byteBufGet64(m, j);
  sum(m, j + 1, Bit.xor(Bit.mul(x, 31), y))"""),
    'Buffer': ('buffer({})', 'get', 'set', """
partial def take(m: Buffer, b: Bytes, j: u64) : Buffer :=
  if j >= len(m) then m else
  let o := Bit.and(Bit.mul(j, 8), 248);
  let x := if byteLen(b) < 8 || o > byteLen(b) - 8 then 4607182418800017408 else byteGet64(b, o);
  @take(set(m, j, x), b, j + 1)@
partial def sum(m: View, j: u64, x: u64) : u64 :=
  if j >= len(m) then x else
  let y := get(m, j);
  sum(m, j + 1, Bit.xor(Bit.mul(x, 31), y))"""),
}


BYTES = """
partial def put(m: ByteBuf, i: u64, b: Bytes, j: u64, n: u64) : ByteBuf :=
  if n = 0 then m else
  if i >= byteBufLen(m) || j >= byteLen(b) then m else
  @same|put(byteBufSet(m, i, byteGet(b, j)), i + 1, b, j + 1, n - 1)@
partial def equal(a: Bytes, i: u64, b: Bytes, j: u64, n: u64) : bool :=
  if n = 0 then true else
  if i >= byteLen(a) || j >= byteLen(b) then false else
  if byteGet(a, i) != byteGet(b, j) then false else
  @also|equal(a, i + 1, b, j + 1, n - 1)@
partial def find(a: Bytes, i: u64, stop: u64, x: u64) : u64 :=
  if i >= stop || i >= byteLen(a) then stop else
  if byteGet(a, i) = x then i else
  @so|find(a, i + 1, stop, x)@
"""


def byte_loop(some, loops):
    """Copies bytes of `a` to another offset of a ByteBuf, looks for one, and compares the two, with a changed byte too."""
    i, j, k = (some(['0', '1', '5', '16', 'Bit.and(p, 31)', 'Bit.and(q, 31)', 'n']) for _ in 'ijk')
    size = some(['n', 'n', 'Bit.mul(n, 2)', 'Bit.mul(n, 7)', 'Bit.add(Bit.mul(n, 8), 3)'])
    text = ''
    for at, part in enumerate(BYTES.split('@')):
        wait, _, call = part.rpartition('|') if at % 2 else ('', '', part)
        text += call if loops or not wait else f'{wait}({call}, 1)'
    waits = ''.join(f'\npartial def {name}(x: {t}, k: u64) : {t} := if k = 0 then x else {name}(x, k - 1)' for name, t in [('same', 'ByteBuf'), ('also', 'bool'), ('so', 'u64')])
    return (waits * (not loops) + text + shapes.MAIN + f"""if byteLen(a) > 4096 then 0 else
  let i := {i}; let j := {j}; let size := {size}; let at := {k};
  let found := find(a, j, Bit.add(j, size), Bit.and(g, 255));
  let v := put(byteBuf(byteLen(a)), i, a, j, size);
  let x := if equal(byteBufBytes(v), i, a, j, size) then 1 else 0;
  let w := if at < byteBufLen(v) then byteBufSet(v, at, 77) else v;
  let y := if equal(a, j, byteBufBytes(w), i, size) then 1 else 0;
  let d := byteBufDrop(w);
  Bit.add(Bit.mul(Bit.add(Bit.mul(x, 2), y), 65536), found)""")


def word_loop(seed, loops=True):
    """What vectors are used for, on Floats or on u64: a loop of n rounds over the words of slices, of a ByteBuf or of a
    Buffer. It loads one to three of them, at the index, a literal before or after it, at `n + j` or `k + j`, or at offsets
    that step by 8, and computes element by element, x + s * a, min and max, `if` and sums. u64 loops read bytes and
    4-byte words too. Buffers end at a guard page, often right after the last word that the loop reads. A few programs copy,
    compare and find bytes instead.

    ARM64 rounds `x + y * z` once and x64 twice. So in a product both factors come from memory that the loop does not
    write and have 26 bits (WORDS in the driver), or one is a power of two. On x64 those from memory have all 53 bits.
    There are no NaNs, whose bits depend on the CPU."""
    odds = random.Random(seed).random

    def some(seq):
        return seq[int(odds() * len(seq))]

    def jump(call):
        return call if loops else f'same({call}, 1)'

    if odds() < .06:
        return byte_loop(some, loops)
    axpy = odds() < .3  # nothing but x + s * a, which both CPUs compute in vectors
    real, owner = axpy or odds() < .55, some(['ByteBuf', 'ByteBuf', 'ByteBuf', 'ByteBuf' if axpy else 'Buffer', '', '', '' if axpy else 'Buffer', ''])  # '': only slices
    steps, down = not owner and odds() < (.9 if axpy else .5), odds() < (.05 if axpy else .15)  # offsets that step by 8; n counts down
    limit = some([128, 248, 256, 376]) if steps and odds() < (.9 if axpy else .5) else 0  # a length that `requires` promises
    slices = ['m'] * (not owner) + ['a', 'b'][:some([1, 1, 2] if not owner or odds() < .4 else [0])]
    slices = ([] if owner else ['m', 'a']) if axpy else slices
    room = 6 - max(1, len(slices)) - bool(owner) * len(slices) - 2 * steps  # of eight parameters
    scale = room > 0 and (axpy or odds() < .6)
    power = odds() < .6  # s is a power of two
    sums = 0 if axpy else min(room - scale, some([0, 0, 1, 1, 2]))
    shift = some([0, 0, 0, 0, 0, 0 if steps else 1] if axpy else [0, 0, 0, 1, 2, 3, 15, 16, 17])  # of the stores
    far, most = 1, shift  # words that the farthest load needs: far * n + most
    tests, lets, words = [], [], ['x', 'y'][:sums] + ['s'] * scale
    last, bound = bool(owner) and odds() < (.1 if axpy else .3), odds() < (.1 if axpy else .5)  # the owner is the last argument; what the loop computes is in lets
    inline = bound or not owner  # a load of the owner's words needs no let
    serial = itertools.count()

    def near():
        return some([0, 0, 0, 1, 1, 2, 3, 15, 16, 17])

    def place(store=False):
        """(index of a word, whether a load there never sees what the loop wrote)"""
        nonlocal far, most
        if store:
            return (f'Bit.add(j, {shift})' if shift else 'j'), False
        x, k = odds(), near()
        if x < .3 and not down:
            far = 2
            return some(['Bit.add(n, j)', 'Bit.add(j, n)']), shift == 0
        if x < .4 and room > scale + sums:
            most = max(most, 7)
            return 'Bit.add(k, j)', False
        most = max(most, k)
        if x < .5:
            return str(k), False
        return some([f'Bit.add(j, {k})', f'Bit.add({k}, j)', 'Bit.sub(j, 1)' if odds() < .3 else f'Bit.add(j, {k})']) if k else 'j', False

    def offset(s, store, width):
        """The same for the bytes of a slice."""
        nonlocal far, most
        if steps and width == 8:
            o, k = ('o' if store or odds() < .3 else 'p'), shift if store else 0 if limit or odds() < .7 else near()
            most = max(most, k)
            return f'Bit.add({o}, {k * 8})' if k else o
        index, _ = place(store)
        if width == 1:
            return some([index, f'Bit.add({index}, {some([1, 7, 127, 128, 129])})', 'Bit.add(n, j)'])
        times, shl = f'Bit.mul({{}}, {width})', f'Bit.shl({{}}, {3 if width == 8 else 2})'
        form = some([times, times, shl])
        if index.startswith('Bit.add(j, ') and index[11:-1].isdigit() and odds() < .7:
            return f'Bit.add({form.format("j")}, {int(index[11:-1]) * width})'
        if index == 'Bit.sub(j, 1)' and odds() < .7:
            return f'Bit.sub({form.format("j")}, {width})'
        return form.format(index)

    def access(store, new=''):
        """A load or a store, with its test: (text, whether a product may have it as a factor)"""
        width = 8 if real or odds() < .5 else some([1, 4, 4])
        if owner and (store or not slices or odds() < .7):
            index, clean = place(store)
            if owner == 'ByteBuf' and width == 1:
                index = offset('m', store, 1)
                tests.append(f'{index} >= byteBufLen(m)')
                return (f'byteBufSet(m, {index}, Bit.and({new}, 255))' if store else f'byteBufGet(m, {index})'), False
            most_words = [] if index.isdigit() else [f'{index} > {some([4096, 2199023255551])}']
            tests.extend([f'{index} >= len(m)'] if owner == 'Buffer' else most_words + [f'Bit.add(Bit.mul({index}, 8), 8) > byteBufLen(m)'])
            _, get, put, _ = OWNERS[owner]
            return (f'{put}(m, {index}, {new})' if store else f'{get}(m, {index})'), clean
        s = 'm' if store else some(slices[axpy:] + slices)
        off, bits = offset(s, store, width), '' if width == 1 else width * 8
        if limit and width == 8:
            tests.append(f'{off} > {limit}')
        else:
            tests.extend([f'{off} >= byteLen({s})'] if width == 1 else [f'byteLen({s}) < {width}', f'{off} > byteLen({s}) - {width}'])
        new = new if width == 8 else f'Bit.and({new}, {256 ** width - 1})'
        return (f'byteSet{bits}(m, {off}, {new})' if store else f'byteGet{bits}({s}, {off})'), s != 'm'

    def load():
        if not real and odds() < .15:  # a bit
            s = some(slices) if slices else 'm'
            size = f'byteLen({s})' if slices else 'len(m)' if owner == 'Buffer' else 'byteBufLen(m)'
            if owner != 'Buffer' or slices:
                tests.append(f'Bit.shr(j, 3) >= {size}')
                byte = f'byteGet({s}, Bit.shr(j, 3))' if slices else 'byteBufGet(m, Bit.shr(j, 3))'
                name = f't{next(serial)}'
                lets.append((name, f'Bit.and(Bit.shr({byte}, Bit.and(j, 7)), 1)'))
                return name if odds() < .5 else f'(if {name} = 0 then j else 7)', False
        text, clean = access(False)
        if odds() < .5 and (inline or '(m, ' not in text):  # a store and a call take the owner before the arguments after it
            return text, clean
        name = f't{next(serial)}'
        lets.append((name, text))
        return name, clean

    def value(depth):
        """(text, whether a product may have it as a factor)"""
        x = odds()
        if depth == 0 or x < .25:
            return load() if odds() < .75 or not words else (lambda w: (w, w == 's'))(some(words))
        a, b = value(depth - 1), value(depth - 1)
        if x < .4:
            return (f'(if {compare(a[0], b[0])} then {a[0]} else {b[0]})', a[1] and b[1])
        if not real:
            if x > .95:
                return f'({a[0]} {some("/%")} Bit.or({b[0]}, 1))', False
            return f'Bit.{some(["add", "sub", "mul", "mul", "xor", "and", "or"])}({a[0]}, {b[0]})', False
        if x < .6 and (a[1] and b[1]):
            return f'Float.mul({a[0]}, {b[0]})', False
        if x < .7:
            return some([f'Float.mul({a[0]}, {some([shapes.HALF, shapes.TWO, shapes.MINUS])})', f'Float.neg({a[0]})',
                         f'Float.div({a[0]}, {THREE})', f'Float.floor({a[0]})', 'Float.fromU64(j)']), False
        return f'Float.{some(["add", "add", "sub"])}({a[0]}, {b[0]})', False

    def compare(a, b):
        return f'Float.cmp({a}, {b}) {some(["= 0", "= 2", "= 1", "< 1", "!= 2"])}' if real else f'{a} {some(["<", ">", "<=", "="])} {b}'

    def scaled():  # x + s * a, where the store goes to x
        x = load()[0] if odds() < (.05 if axpy else .2) else OLD
        a, clean = load()
        by, exact = ('s', True) if scale and odds() < (.95 if axpy else .8) else load() if odds() < .3 else (str(some([shapes.ONE, FACTOR])), True)
        by = by if exact and (clean or power and by == 's') else str(shapes.HALF)
        times = f'Float.mul({by}, {a})' if odds() < .7 else f'Float.mul({a}, {by})'
        return f'Float.{some(["add", "add", "add", "add" if axpy else "sub"])}({", ".join([x, times] if odds() < .7 else [times, x])})'

    OLD = '@old@'
    stores = 1 if axpy or odds() < (.9 if owner else .75) or not sums else 0
    text = ''
    if stores:
        new = scaled() if real and (axpy or odds() < .4) else value(some([1, 1, 2]))[0]
        if bound and OLD not in new:
            lets.append(('new', new))
            new = 'new'
        text, _ = access(True, new)
        if OLD in new:
            old = text[:text.index(f', {new})')].replace('Set64', 'Get64').replace('set(', 'get(') + ')'
            if bound:
                lets.append(('new', new.replace(OLD, old)))
                text = text.replace(new, 'new')
            elif owner or odds() < .5:
                lets.append(('old', old))
                old = 'old'
            text = text.replace(OLD, old)
    follow, inline = {}, inline or last
    for w in ['x', 'y'][:sums]:
        v = value(1)[0]
        follow[w] = (some([f'Float.add({w}, {v})', f'Float.add({v}, {w})', f'Float.sub({w}, {v})', f'if {compare(w, v)} then {w} else {v}',
                           f'Float.add(Float.mul({w}, {shapes.HALF}), {v})']) if real else
                     some([f'Bit.add({w}, {v})', f'Bit.xor(Bit.mul({w}, 31), {v})', f'if {compare(w, v)} then {w} else {v}']))
        if bound:
            lets.append((f'{w}1', follow[w]))
            follow[w] = f'{w}1'
    slices = [s for s in slices if s == 'm' or any(f'byteLen({s})' in t for t in tests) or limit]
    params = [f'{s}: Bytes' for s in slices if s != 'm']
    names = ['j', 'n'] + ['k'] * any('k, j' in t for t in tests) + ['o', 'p'] * steps + ['s'] * scale + ['x', 'y'][:sums]
    if odds() < .5:
        names = sorted(names, key=lambda _: odds())
    params += [f'{x}: u64' for x in names]
    params.insert(len(params) if last else 0, f'm: {owner or "MutBytes"}')
    follow |= {'j': 'Bit.add(j, 1)', 'n': 'Bit.sub(n, 1)' if down else 'n', 'o': 'Bit.add(o, 8)', 'p': 'Bit.add(p, 8)'}
    left = 'n = 0' if down else 'j >= n'
    out = 'Bit.xor(x, Bit.mul(y, 3))' if sums == 2 else 'x' if sums else 'j' if down else '0'
    if owner:
        _, _, put, _ = OWNERS[owner]
        short = 'len(m) < 2' if owner == 'Buffer' else 'byteBufLen(m) < 16'
        out = f'if {short} then m else {put}({put}(m, 0, x), 1, {"y" if sums > 1 else "x"})' if sums else 'm'
    tests = sorted(set(tests), key=tests.index)
    parts, tests = tests, []
    for t in parts:  # a test and the one that it protects stay together
        if tests and tests[-1].count(' || ') == 0 and (' > 4096' in tests[-1] or '> 2199023255551' in tests[-1] or tests[-1].startswith('byteLen(')) and not limit:
            tests[-1] += f' || {t}'
        else:
            tests.append(t)
    known = [f'let {name} := {t};\n  ' for name, t in lets]
    args = [s for s in slices if s != 'm'] + [follow.get(x, x) for x in names]
    args.insert(len(args) if last else 0, text if owner and stores else 'm')
    call = f'go({", ".join(args)})'
    after = f'let w := {text};\n  ' if stores and not owner else ''
    if limit:
        head = f'if {left} then {out} else\n  ' + (f'if {" || ".join(tests)} then {out} else\n  ' if tests else '')
    elif odds() < .5:
        head = f'if {left} then {out} else\n  ' + ''.join(f'if {t} then {out} else\n  ' for t in tests)
    else:
        head = f'if {" || ".join([left] + tests)} then {out} else\n  '
    needs = '\n  requires ' + ' && '.join(f'byteLen({s}) >= {limit + 8}' for s in slices) + '\n' if limit else ' '
    first = {'n': 'n', 'k': 'Bit.and(p, 7)', 's': str(some([shapes.HALF, shapes.TWO, shapes.MINUS])) if power else 'f', 'x': some([str(shapes.ONE), 'g', '0']), 'y': some(['g', '0']), 'j': some(['0', '0', '0', '1'])}
    first |= {'o': '0', 'p': 'Bit.mul(n, 8)' if odds() < .3 else some(['0', '8'])}
    start = [s for s in slices if s != 'm'] + [first[x] for x in names]
    start = ', '.join(start + ['m1'] if last else ['m1' if owner else 'm'] + start)
    fix = lambda t: jump(t) if '(' in t else t
    if owner:
        make, _, _, more = OWNERS[owner]
        size = f'Bit.add({"Bit.mul(Bit.and(n, 63), 2)" if far > 1 else "Bit.and(n, 63)"}, {max(0, most + some([0, 0, 0, 1, -1]))})'
        lead = ''.join(jump(t) if k % 2 else t for k, t in enumerate(more.split('@')))
        main = f'let m1 := take({make.format(size)}, b, 0);\n  let m2 := go({start});\n  sum({"borrow(m2)" if owner == "Buffer" else "m2"}, 0, 7)'
    else:
        lead, main = '', f'go({start})'
        if limit:
            main = f'if {" || ".join(f"byteLen({s}) < {limit + 8}" for s in slices)} then 0 else\n  ' + main
    return ((COPIES.format(T=owner) if owner else SAME) * (not loops) + lead
            + f'\npartial def go({", ".join(params)}) : {owner or "u64"}{needs}:=\n  {head}{"".join(known)}{after}{fix(call)}\n'
            + shapes.MAIN + main)


def system_loop(seed, loops=None):
    """A loop in the dialect that the compiler is written in (--system), which has pointers: rtLoad(a + j * 8). The expected
    words, for which `loops` is given, come from the same loop over slices."""
    odds = random.Random(f'system {seed}').random
    system = loops is None

    def some(seq):
        return seq[int(odds() * len(seq))]

    def index(width):
        k = some([1, 1, 2, 15, 16, 17])
        text, checked = some([(f'j * {width}', f'Bit.mul(j, {width})'), (f'{width} * j', f'Bit.mul(j, {width})'), (f'(j - 1) * {width}', f'Bit.mul(Bit.sub(j, 1), {width})'),
                              (f'j * {width} - {width}', f'Bit.sub(Bit.mul(j, {width}), {width})'), (f'(j + {k}) * {width}', f'Bit.mul(Bit.add(j, {k}), {width})'),
                              (f'j * {width} + {k * width}', f'Bit.add(Bit.mul(j, {width}), {k * width})')] if width > 1 else
                             [('j', 'j'), ('j', 'j'), ('(j - 1)', 'Bit.sub(j, 1)'), (f'(j + {k})', f'Bit.add(j, {k})')])
        return text if system else checked

    def access(s, new=''):
        width = some([8, 8, 8, 1, 1, 4])
        at = index(width)
        tests.append(f'l{s} < {width} || {at} > l{s} - {width}' if system else f'byteLen({s}) < {width} || {at} > byteLen({s}) - {width}')
        if not new:
            return f'{ {8: "rtLoad", 4: "rtWord", 1: "rtByte"}[width] }({s} + {at})' if system else f'byteGet{ {8: "64", 4: "32", 1: ""}[width] }({s}, {at})'
        new = new if width == 8 else f'{new} % {256 ** width}' if system else f'Bit.and({new}, {256 ** width - 1})'
        return f'{ {8: "rtStore", 4: "rtSetWord", 1: "rtSetByte"}[width] }({s} + {at}, {new})' if system else f'byteSet{ {8: "64", 4: "32", 1: ""}[width] }({s}, {at}, {new})'

    def both(a, b, k):
        return f'{a} * {k} + {b}' if system else f'Bit.add(Bit.mul({a}, {k}), {b})'

    tests = []
    loads = [f'let t{k} := {access(some("ma"))};\n  ' for k in range(some([1, 2, 3]))]
    store = f'let w := {access("m", some(["x", "t0", "j"]))};\n  ' if odds() < .7 else ''
    acc = 'x'
    for k in range(len(loads)):
        acc = both(acc if k == 0 else f'({acc})' if system else acc, f't{k}', some([1, 31]))
    more = access(some('ma')) if odds() < .5 else 't0'
    text = f'{both("x", more, 3) if len(loads) == 1 else acc}'
    kinds, step = ('m: u64, a: u64' if system else 'm: MutBytes, a: Bytes'), 'j + 1' if system else 'Bit.add(j, 1)'
    call = f'go(m, a, {step}, n, {text}{", lm, la" * system})'
    main = ('partial def main(a: u64, b: u64, m: u64, n: u64, p: u64, q: u64, f: u64, g: u64) : u64 := go(rtLoad(m), rtLoad(a), 1, n, p, rtLoad(m + 8), rtLoad(a + 8))'
            if system else shapes.MAIN + 'go(m, a, 1, n, p)')
    return (SAME * (loops is False) + f'\npartial def go({kinds}, j: u64, n: u64, x: u64{", lm: u64, la: u64" * system}) : u64 :=\n  if j > n then x else\n  '
            + ''.join(f'if {t} then x else\n  ' for t in tests) + ''.join(loads) + store + (f'same({call}, 1)' if loops is False else call) + '\n' + main)


def differences(cmd, want):
    """The first call that differs, for each program: {number: text}."""
    res = subprocess.run(cmd, capture_output=True, text=True)
    got, bad = res.stdout.splitlines(), {}
    for a, b in zip(got, want):
        if a != b:
            k, t, *words = b.split()
            bad.setdefault(int(k), f'input {t}: got {" ".join(a.split()[2:]) or f"signal {-res.returncode}"} want {" ".join(words)}')
    assert bad or (len(got) == len(want) and res.returncode == 0), f'exit {res.returncode} after {len(got)} of {len(want)} lines'
    return bad


def emitted_twice(once, twice, work, pool):
    """The programs and tools whose x64 objects are not the same when every function is emitted a second time."""
    sources = [(f'{make.__name__}({k})', ['--lib', 'k'], make(k)) for make in KINDS if make is not system_loop for k in range(1, 61)]
    sources += [(name, ['--lib', 'k'], program[0]) for name, program in shapes.PROGRAMS.items()]
    sources += [(path.stem, [], path.read_text()) for path in sorted((ROOT / 'examples/tools/pure').glob('*.fire'))]
    todo = [(target, *source) for target in ('linux-x64', 'linux-x64-v3', 'macos-x64', 'windows-x64') for source in sources]

    def differs(case):
        target, _, form, text = case
        a, b = (subprocess.run([str(c), f'--{target}', *form], input=text.encode(), capture_output=True, timeout=600) for c in (once, twice))
        assert a.returncode == 0, f'{case[1]}: {a.stderr.decode()}'
        return a.stdout != b.stdout
    return len(todo), [f'{case[1]} on {case[0]}' for case, bad in zip(todo, pool.map(differs, todo)) if bad]



def program(name):
    kind, _, seed = name.partition(' ')
    return globals()[kind](int(seed)) if seed else shapes.PROGRAMS[name][0] if name in shapes.PROGRAMS else shapes.calls()[name]


def code(compiler, target, text):
    """What the compiler makes of a program: the code in its ELF object, without the zeros in front. Empty if it refuses."""
    res = subprocess.run([str(compiler), f'--{target}', '--lib', 'k'], input=text.encode(), capture_output=True, timeout=600)
    if res.returncode:
        return b''
    start, count = struct.unpack_from('<Q', res.stdout, 40)[0], struct.unpack_from('<H', res.stdout, 60)[0]
    for k in range(count):
        kind, flags, _, offset, size = struct.unpack_from('<IQQQQ', res.stdout, start + 64 * k + 4)
        if kind == 1 and flags & 4:
            return res.stdout[offset:offset + size].lstrip(b'\0')


def depends(compiler, target, first, second):
    """Whether the code of the first program changes when the functions of the second one stand before it."""
    text, before = program(first), program(second).replace('#eval', '--')
    for name in set(re.findall(r'^\s*(?:partial )?def (\w+)', before, re.M)):
        before = re.sub(rf'(?<![\w.]){name}(?=\()', f'before_{name}', before)
    alone = code(compiler, target, text)
    assert alone, f'{first} does not compile for {target}'
    return not code(compiler, target, f'{before}\n{text}').endswith(alone)


def uncleared(source, function, cell):
    """The source without this one cell in what the function clears."""
    at = source.index(f'partial def {function}(')
    line = source[at:source.index('\n', at)]

    def less(m):
        first = int(m[1] or m[3])
        last = first if m[1] else int(m[4]) if m[5] else first + int(m[4]) - 1
        if not first <= cell <= last:
            return m[0]
        if m[1]:
            return '0'
        return f'({m[2]}({first},{cell - 1}{m[5]})+{m[2]}({cell + 1},{last}{m[5]}))' if m[5] else f'(lCr({first},{cell - first})+lCr({cell + 1},{last - cell}))'

    left = re.sub(r'(?<!\w)(?:put\((\d+),\d+\)|(lCr|xlCl)\((\d+),(\d+)(,\d+)?\))', less, line)
    assert left != line, f'{function} does not clear {cell}'
    return source[:at] + left + source[at + len(line):]


KINDS = random_loop, random_calls, random_inlined, random_buffers, random_guards, word_loop, system_loop, random_states, random_fields, random_arms
# Later programs that show a fault which the first ones do not: always run.
SEEN = {random_loop: [207, 827, 1261], random_guards: [940, 1089], random_arms: [370, 397, 565, 880]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--firec', type=Path, default=masks.DEFAULT_FIREC)
    parser.add_argument('--programs', type=int, default=120)
    parser.add_argument('--seed', type=int, default=1)
    parser.add_argument('--targets', help='comma separated, instead of all that can run here')
    parser.add_argument('--kinds', help='comma separated names of the functions that make the programs, instead of all')
    parser.add_argument('--faults', action='store_true')
    parser.add_argument('--jobs', type=int, default=len(os.sched_getaffinity(0)) if hasattr(os, 'sched_getaffinity') else os.cpu_count())
    args = parser.parse_args()
    firec = args.firec.resolve()
    todo = list(masks.variants())
    reference = next(v for v in todo if v[0].startswith('reference'))
    todo = [v for v in todo if v[2] == '--lib' and (not args.targets or v[1] in args.targets.split(','))]
    assert todo, 'none of these targets can run here'
    loops = reference[1].endswith('x64')
    kinds = [make for make in KINDS if not args.kinds or make.__name__ in args.kinds.split(',')]
    sets = [[(make, k) for k in range(args.seed, args.seed + args.programs)] for make in kinds] + [[(make, k) for k in SEEN[make]] for make in kinds if make in SEEN]
    seeds = [case for some in sets for case in some]
    files = {p.name: p.read_text() for p in sorted((ROOT / 'bootstrap').glob('*.fire'))}
    plain = dict(files)
    for file, old, new in NO_LOOPS:
        assert plain[file].count(old) == 1, f'{file}: {plain[file].count(old)} copies of {old!r}'
        plain[file] = plain[file].replace(old, new)
    (ROOT / '.fire-build').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / '.fire-build', prefix='fire-random-loops-') as td, ThreadPoolExecutor(args.jobs) as pool:
        work = Path(td)

        def compiler(name, sources, file='loop.fire', old='partial def loopFunction(', new='partial def loopFunction('):
            (work / name).mkdir()
            return masks.mutant(firec, work / name, sources, file, old, new)

        def unproved(sources):
            assert sources['core.fire'].count(PROOFS[0]) == 1
            return sources | {'core.fire': sources['core.fire'].replace(*PROOFS)}

        def twice(sources):
            quick = unproved(sources)
            return emitted_twice(compiler('once', quick, 'xloop.fire', FRAMED, ONCE), compiler('twice', quick, 'xloop.fire', FRAMED, TWICE), work, pool)

        if args.faults:
            count, found = twice(files | {'xloop.fire': files['xloop.fire'].replace('+lCl(M);let z1', ';let z1')})
            assert found, 'NOT CAUGHT: the second emission sees the registers of the first one'
            print(f'CAUGHT the second emission sees the registers of the first one: {len(found)} of {count} objects differ', flush=True)
            quick = unproved(files)
            for where, cells, first, second in LEFT:
                file, target = CLEARED[where]
                for cell in cells:
                    one = compiler(f'{where}{cell}', quick | {file: uncleared(files[file], where, cell)})
                    assert depends(one, target, first, second), f'NOT CAUGHT: {where} leaves cell {cell}'
                    print(f'CAUGHT {where} leaves cell {cell}: {first} after {second}', flush=True)
            assert depends(compiler('void', quick, *VOID), 'linux-arm64', *AFTER[0]), 'NOT CAUGHT: words of a fact that says nothing are compared'
            print('CAUGHT words of a fact that says nothing are compared', flush=True)
            faults = [(what, target, None, *rest) for what, target, *rest in FAULTS] + [('a wrong scale: ' + what, 'linux-x64', *rest) for what, *rest in SCALES]
            runs = [(what, compiler(f'fault{k}', files if with_loops else plain, *change), v, kind)
                    for k, (what, target, kind, with_loops, *change) in enumerate(faults) for v in todo if v[1].endswith(target)]
            assert runs, 'no fault is for these targets'
        else:
            ordinary = compiler('plain', plain)
            runs = [(v[0], firec, v, None) for v in todo] + [(f'{v[0]}, no register loops', ordinary, v, None) for v in todo]
            count, found = twice(files)
            assert not found, f'a second emission differs: {", ".join(found)}'
            print(f'PASS a second emission returns the same {count} objects', flush=True)
            single = compiler('single', unproved(files))
            some, names = random.Random(9), [f'{make.__name__} {k}' for make in KINDS if make is not system_loop for k in range(1, 41)]
            pairs = [*AFTER, *((a, b) for _, _, a, b in LEFT), *((name, some.choice(names)) for name in names)]
            for target in ('linux-arm64', 'linux-x64', 'linux-x64-v3'):
                found = [f'{a} after {b}' for (a, b), bad in zip(pairs, pool.map(lambda pair: depends(single, target, *pair), pairs)) if bad]
                assert not found, f'{target}: the code depends on the function before it: {", ".join(found)}'
                print(f'PASS {target}: the code of {len(pairs)} programs does not depend on the functions before them', flush=True)
        bad = {name: {} for name, *_ in runs}
        for part in [some[k:k + STEP] for some in sets for k in range(0, len(some), STEP)]:
            words, system = part[0][0] in (word_loop, system_loop), part[0][0] is system_loop  # a part has programs of one kind
            now = [run for run in runs if not args.faults or (not bad[run[0]] and run[3] in (None, part[0][0].__name__))]
            if not now:
                continue
            cmd = shapes.build(firec, work, reference, [make(k, loops) for make, k in part], pool.map, words)
            # ARM64 rounds x + y * z once and x64 twice, so only x64 gets Floats of 53 bits.
            digits = {v[1]: ['53 bits'] * (words and 'x64' in v[1]) for _, _, v, _ in now}
            want = {len(more): subprocess.run(cmd + more, capture_output=True, text=True, check=True).stdout.splitlines() for more in digits.values()}
            assert all(len(w) == 48 * len(part) for w in want.values())
            sources = [make(k) for make, k in part]
            for name, binary, v, _ in now:
                form = v[:2] + ('--system',) + v[3:] if system else v
                more = digits[v[1]]
                for k, text in differences(shapes.build(binary, work, form, sources, pool.map, words) + more, want[len(more)]).items():
                    bad[name][part[k]] = text
                    if not args.faults:
                        print(f'FAIL {name} {part[k][0].__name__}({part[k][1]}) {text}' + (f'\n{sources[k]}\n' if len(bad[name]) <= 3 else ''), flush=True)
        for name, found in bad.items():
            if args.faults:
                print(f'CAUGHT {name}: ' + '{0.__name__}({1})'.format(*min(found, key=seeds.index)) if found else f'NOT CAUGHT {name}')
            else:
                print(f'{"FAIL" if found else "PASS"} {name}: {len(seeds) - len(found)} of {len(seeds)} programs, {48 * len(seeds)} calls')
    if args.faults:
        assert all(bad.values()), 'a fault went unnoticed'
    elif any(bad.values()):
        return 1
    print('OK random loops')
    return 0


if __name__ == '__main__':
    sys.exit(main())
