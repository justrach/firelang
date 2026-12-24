# Span ledger

Keep a ledger of who owns each of 2^64 positions while spans of positions are painted and erased, and answer
questions about it. The program reads all of stdin, writes to stdout and exits with code 0.

## Input
- Line 1: `M`, the number of operations. Then M lines with one operation each: `p A B W` paints the span from A to B
  for owner W, `e A B` erases the span from A to B, `o X` asks who owns position X, `t W` asks how many positions
  owner W has, and `r` asks how many runs there are.
- Numbers are unsigned decimal integers without extra leading zeros. Fields are separated by one space, and every
  line ends with a newline. The input always follows this format and the limits below.

## Output
- One line for each `o`, `t` and `r`, in the order of the input. `p` and `e` print nothing. If the input asks
  nothing, the output is empty (0 bytes).
- `o X` prints the number of the owner, or `none` if the position has no owner.
- `t W` prints the exact number of positions, a decimal integer from 0 to 18446744073709551616.
- `r` prints the number of runs as a decimal integer.

## Rules
- The positions are the integers 0 to 2^64-1. Each position has one owner or none. At the start no position has an
  owner. The owners are numbered 0 to 65535.
- The span from A to B consists of all positions X with A <= X <= B, so both ends belong to it. If A > B, the span
  is empty and the operation changes nothing.
- After `p A B W`, every position of the span is owned by W, whoever owned it before. After `e A B`, no position of
  the span has an owner. Positions outside the span keep what they had.
- A run is a block of consecutive positions that all have the same owner and that cannot be extended on either side.
  Positions without an owner belong to no run. Only the present owners count, not the operations that led to them:
  touching positions of one owner are in the same run even if they were painted separately, and touching positions of
  two different owners are in two runs. Positions 0 and 2^64-1 do not touch.
- An answer takes into account all operations before it and none after it. Questions change nothing.

## Limits
- 0 <= M <= 200000, 0 <= A, B, X <= 2^64-1, 0 <= W <= 65535. There are at most 20000 runs after each operation.
- The largest case must finish within 10 s.

## Example 1
```input
8
p 10 19 7
p 20 24 7
r
p 15 16 3
e 0 12
r
o 12
t 7
```
```output
1
3
none
10
```
## Example 2
```input
6
p 18446744073709551000 18446744073709551615 2
p 50 18446744073709551000 1
p 60 40 2
o 18446744073709551615
t 1
t 2
```
```output
2
18446744073709550951
615
```
