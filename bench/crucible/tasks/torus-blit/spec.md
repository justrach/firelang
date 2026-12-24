# Torus Blit
Copy rectangles inside a byte grid whose edges are joined, and print digests of the grid.
## Input
Text on stdin. Numbers on a line are separated by one space. Every line ends with a newline (byte 10).
All numbers are unsigned 64-bit decimal integers without leading zeros. The lines are, in this order:
- `W H N K`
- H grid rows, row 0 first. A row is W cells, column 0 first, each cell one byte as 2 lowercase hex digits,
  with nothing between cells.
- N commands `sx sy dx dy w h`, one per line.
## Output
- For every command whose 1-based position is a multiple of K: the digest of the grid after that command.
- After all commands: the digest of the final grid. This last line is always printed, also when N is 0
  and also when the digest was just printed for command N. In total there are floor(N / K) + 1 lines.

The digest covers all W * H cells in row-major order (row 0 first, in each row column 0 first). Start with
v = 14695981039346656037 and for each cell set v = ((v xor cell) * 1099511628211) mod 2^64.
Print v as exactly 16 lowercase hex digits and a newline.
## Rules
- Column numbers are taken modulo W and row numbers modulo H.
- Commands run in order. Let G be the grid before a command. For all integers i, j with 0 <= i < w and
  0 <= j < h, the command sets the cell in column (dx + i) mod W, row (dy + j) mod H to the value that G
  has in column (sx + i) mod W, row (sy + j) mod H. All other cells keep their value.
- The result is as if the whole source were read before the first cell is written. Source and destination
  may overlap in any way.
- sx, sy, dx, dy, w and h can each be any value from 0 to 2^64 - 1. The sums above are exact integers,
  they are not reduced modulo 2^64.
- w can be larger than W and h larger than H. A cell that is set more than once by one command gets the
  same value each time.
- If w is 0 or h is 0 the command changes nothing. It still has a position and counts for K.
- The input always follows this description, so there is no malformed input to handle.
## Limits
- 1 <= W, 1 <= H, W * H <= 4194304, 0 <= N <= 100000, 1 <= K <= 2^64 - 1.
- Summed over all commands, min(h, H) is at most 2^25 and min(w, W) * min(h, H) is at most 2^29.
- The number of output lines times W * H is at most 2^27. The input has at most 26000000 bytes.
- Commands may be numerous and thin on a large grid. The time for one command must be proportional to
  min(w, W) * min(h, H) + min(h, H), not to W * H. The largest case must finish within 10 s.
## Example 1
Rows of the grid after command 1: 2420020323, 1011121314, 1410222313. Only row 0 changes in
command 2: 2324200203.
```input
5 3 2 1
0001020304
1011121314
2021222324
3 1 4 2 3 2
0 0 1 0 5 1
```
```output
d2a4054e4ad5fb5f
8ff600bf12bcd341
8ff600bf12bcd341
```
## Example 2
```input
3 3 5 2
a0a1a2
b0b1b2
c0c1c2
18446744073709551615 0 1 18446744073709551615 2 2
1 1 0 0 0 9
0 0 1 0 7 1
2 2 2 2 3 3
0 0 0 1 1 18446744073709551615
```
```output
5d39f9d525fe2c62
c5a2987bf6d2d06a
24ac51978ddd5518
```
