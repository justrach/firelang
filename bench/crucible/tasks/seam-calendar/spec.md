# Seam Calendar

Keep a booking calendar for a window of `C` consecutive time slots that moves forward in time.
Slots are numbered 0, 1, 2, ... The window is `[B, B+C)`, and each slot in it is either free or busy. At the start
every slot is free. `[x, y)` means the slots `x, x+1, ..., y-1`; it is empty when `x >= y`. All sums are exact integers.

## Input
Text on stdin. The first line is `C B N`. Then follow exactly `N` lines with one operation each:
- `R a b L`: reserve `L` slots inside `[a, b)`
- `F s L`: free the slots `[s, s+L)`
- `A d`: advance the window by `d` slots

Fields are separated by one space and every line ends with a newline. All numbers are unsigned 64-bit decimal
integers (0 to 18446744073709551615) without sign or leading zeros. The input is always well-formed.

## Output
One line, ended by a newline, for each operation in input order (nothing at all if `N` is 0):
- `R`: the number of the first reserved slot, or `-` if nothing was reserved
- `F`: `ok`, or `-` if nothing was freed
- `A`: the number of busy slots in the window after the move, or `-` if the advance was refused

## Rules
1. `R a b L` takes the lowest `s` for which all slots of `[s, s+L)` are free and lie both in `[a, b)` and in the
   window. Those `L` slots become busy. If there is no such `s`, nothing is reserved. `a` and `b` can be any numbers:
   `[a, b)` can start before the window, end after it, miss it completely or be empty.
2. `F s L` succeeds only if all slots of `[s, s+L)` lie in the window and are busy. Then they all become free.
   They do not have to match one earlier reservation: they can be a part of one, or cover several.
3. `R` and `F` with `L = 0` always print `-`.
4. `A d` is refused if `B + d + C` is greater than 18446744073709551615. Otherwise `B` becomes `B + d`. Slots below the
   new `B` leave the window for good. Slots that enter the window are free, and slots that stay in it keep their state.
   `d = 0` is allowed, and `d` can be larger than `C`.
5. An operation that prints `-` changes nothing.

## Limits
1 <= C <= 1048576, 0 <= N <= 100000, and the first line satisfies `B + C <= 18446744073709551615`.
The largest case must finish within 10 s.

## Examples
```input
10 7 6
R 0 100 4
R 12 17 3
F 8 2
A 5
R 0 100 6
F 11 4
```
```output
7
12
ok
3
15
-
```
```input
4 18446744073709551600 5
R 18446744073709551602 18446744073709551615 2
F 18446744073709551603 2
A 12
A 11
R 0 18446744073709551615 4
```
```output
18446744073709551602
-
-
0
18446744073709551611
```
