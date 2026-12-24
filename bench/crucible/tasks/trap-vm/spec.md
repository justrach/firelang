# Trap VM
Run a small bytecode program several times with different register values. Every run ends with a value or a trap.
## Input
Text on stdin. All numbers are unsigned 64-bit decimal integers without leading zeros. Numbers on a line are
separated by one space and every line ends with a newline (byte 10). The input is always well-formed.
- Line 1: `n S q`: the number of program words, the stack limit and the number of runs.
- Line 2: the `n` program words, at positions 0 to n-1. A word can be any number from 0 to 18446744073709551615.
- Then `q` lines, one per run: `B k v0 v1 ... v(k-1)`: the step budget `B`, a count `k` from 0 to 8 and `k` values.
## Output
One line, ended by a newline, for each run in input order. If `q` is 0 the output is empty.
- `HALT v s`: the run ended with value `v` after `s` completed instructions, or
- `TRAP c p s`: the run ended with trap code `c` at position `p` after `s` completed instructions.
## Rules
- The machine has registers 0 to 7 and a stack of at most `S` values. All values are unsigned 64-bit integers.
- Each run starts at position 0 with an empty stack. Registers 0 to k-1 hold `v0` to `v(k-1)`, the others hold 0.
  Nothing is carried over from an earlier run, and a trap ends only its own run.
- The word at the current position `p` is the opcode. An instruction with an operand also takes the next word `x`.
  The next position is `p+1`, or `p+2` with an operand, unless the instruction jumps.
- Below, `b` is the value on top of the stack and `a` is the value directly under it. An instruction that uses `b`,
  or `a` and `b`, removes them from the stack before it pushes anything. The opcodes are:
  - 0 HALT: ends the run with value `b`. 1 PUSH x: pushes `x`.
  - 2 GET x: pushes the value of register `x`. 3 SET x: stores `b` in register `x`.
  - 4 PICK x: pushes a copy of the value that has exactly `x` values above it on the stack.
  - 5 ADD, 6 SUB, 7 MUL: pushes `a + b`, `a - b`, `a * b`.
  - 8 DIV, 9 MOD: pushes the quotient of `a / b` rounded down, or the remainder.
  - 10 LT: pushes 1 if `a < b`, otherwise 0.
  - 11 JMP x: jumps to position `x`. 12 JZ x: jumps to position `x` if `b` is 0, otherwise it does not jump.
  - 13 CALL x: pushes `p+2`, then jumps to position `x`. 14 RET: jumps to position `b`.
- Before each instruction these checks are made in the order of their codes. The first one that applies ends the run
  with that code. The output then has the current position `p`, and `s` does not count the instruction that trapped.
  - 1: `s` is equal to `B`.
  - 2: `p` is `n` or more.
  - 3: the opcode is above 14, or the operand is missing because `p+1` is `n`, or GET or SET has an `x` above 7.
  - 4: the stack has fewer values than the instruction removes. For PICK: it has `x` values or fewer.
  - 5: the instruction is PUSH, GET, PICK or CALL and the stack already holds `S` values.
  - 6: ADD or MUL has an exact result above 18446744073709551615. 7: SUB has `a < b`. 8: DIV or MOD has `b` = 0.
  - 9: the instruction jumps and its target is `n` or more. A JZ that does not jump may have any `x`.
- If no check applies, the instruction completes and `s`, which starts at 0, grows by 1. HALT counts as completed too.
- Every position below `n` is a valid target, even the operand of an instruction: that word is then the opcode.
## Limits
1 <= n <= 65536, 1 <= S <= 65536, 0 <= q <= 100000. All runs together complete at most 200000000 instructions.
The input has at most 16777216 bytes. The largest case must finish within 10 s.
## Examples
The result is `v1` plus the squares of all numbers from 1 to `v0`.
```input
26 3 4
2 0 12 23 2 1 2 0 2 0 7 5 3 1 2 0 1 1 6 3 0 11 0 2 1 0
43 1 3
42 1 3
9 0
50 2 1 18446744073709551615
```
```output
HALT 14 43
TRAP 1 25 42
HALT 0 4
TRAP 6 11 6
```
`CALL 1` jumps to the operand of the first PUSH. That word is 14, a RET.
```input
9 3 2
1 14 2 0 13 1 2 1 14
20 2 5 9
20 2 5 1
```
```output
TRAP 9 8 5
TRAP 2 9 9
```
