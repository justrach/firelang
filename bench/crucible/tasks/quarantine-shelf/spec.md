# Quarantine shelf

Simulate a memory allocator that always takes the lowest possible address and keeps freed blocks out of use for a
while. The program reads all of stdin, writes to stdout and exits with code 0.

## Input
- Line 1: `N K B Q M`: N addresses, K slots, a quarantine limit of B blocks and of Q bytes, and M operations.
- Then M lines with one operation each: `a SLOT SIZE ALIGN` to allocate a block, or `f SLOT` to free one.
- Numbers are unsigned decimal integers without extra leading zeros. Fields are separated by one space, and every
  line ends with a newline. The input always follows this format and the limits below.

## Output
- One line for each operation, in order, as described in the rules.
- Then one line with the number of free ranges after the last operation, and one line `START LENGTH` for each of
  them in increasing order. A free range is a run of consecutive free addresses that is as long as possible.

## Rules
- The addresses are 0 to N-1, one byte each. An address is free, live or quarantined. At the start all addresses
  are free, all slots are empty, and the quarantine holds no blocks. All arithmetic is on exact integers.
- `a SLOT SIZE ALIGN`: if the slot is not empty, print `busy`. Otherwise find the smallest multiple A of ALIGN (0 is
  one) such that all of A to A+SIZE-1 are addresses and are free. If there is none, print `full`. In both cases
  nothing changes. If there is one, print A. These SIZE addresses, and no others, become live, held by the slot.
- `f SLOT`: if the slot is empty, print `empty`, and nothing changes. Otherwise the slot becomes empty at once,
  its addresses become quarantined, and they join the quarantine as its newest block. Then, as long as there are
  more than B blocks or more than Q bytes in quarantine, the oldest block leaves it and its addresses become free.
  This can include the block that has just joined. Then print the total number of bytes still in quarantine.
- Blocks leave the quarantine in no other way: not when `a` prints `full`, and not after the last operation.

## Limits
- 0 <= N, Q < 2^64, 1 <= K <= 2000, 0 <= B <= 2000, 0 <= M <= 300000, 0 <= SLOT < K, 1 <= SIZE < 2^64. SIZE can be
  more than N. ALIGN is a power of two from 1 to 2^63. The largest case must finish within 10 s.

## Example 1
```input
60 2 1 99 5
a 0 10 1
a 1 20 16
a 1 5 1
f 0
f 0
```
```output
0
16
busy
10
empty
2
10 6
36 24
```
## Example 2
```input
32 2 5 8 6
a 0 8 1
a 1 16 16
f 1
f 0
a 1 25 1
a 1 24 8
```
```output
0
16
0
8
full
8
0
```
