# Smear clock round trip
Convert between ticks and the readings of a clock whose rate changes over time, and measure how well ticks survive the round trip.

## Input
All numbers are unsigned 64-bit decimal integers without leading zeros. Every line ends with a newline and its fields are separated by one space. The input always has this form:
- Line 1: `n q e`, the number of segments, the number of commands and the last tick.
- Then `n` lines `t c p d`, one per segment: its first tick `t`, its first reading `c` and its rate `p / d`. `d` is at least 1. The values of `t` are strictly increasing from line to line, and the last one is at most `e`.
- Then `q` lines, one command each:
  - `R x` asks for the reading at tick `x`.
  - `B r` asks for the tick that belongs to the reading `r`.
  - `S x s k` sweeps over `k` ticks, starting at `x` with step `s`.

## Output
One line for each command, in input order. `R` prints a reading or `none`. `B` prints a tick or `none`. `S` prints `z m`: two numbers separated by one space. If `q` is 0, the output is empty.

## Rules
- A segment contains the ticks from its own `t` up to the tick just before the `t` of the next segment. The last segment contains the ticks from its `t` up to and including `e`. The valid ticks are those in some segment: from the first `t` to `e`.
- The reading at a valid tick `x` in the segment `t c p d` is c + floor((x - t) * p / d), computed in exact arithmetic. If this value is greater than 18446744073709551615, the reading is 18446744073709551615. `p` can be 0, and `p` and `d` can have common factors.
- The first reading `c` of a segment can be greater than, equal to or less than the last reading of the segment before it. So the clock can jump forwards or backwards between segments, and a reading can occur in several segments.
- `R x` prints the reading at `x`, or `none` if `x` is not a valid tick.
- `B r` prints the largest valid tick whose reading is less than or equal to `r`, or `none` if no valid tick has such a reading. The reading at the printed tick does not have to be equal to `r`.
- The slack of a valid tick `x` is y - x, where y is the tick that `B r` prints for r = the reading at `x`. It is never negative.
- `S x s k` looks at the `k` ticks x, x + s, x + 2s, ..., x + (k - 1)s, computed in exact arithmetic. Those that are not valid ticks are ignored. `z` is how many of the valid ones have slack 0, and `m` is the largest slack among the valid ones, or 0 if there are none. If `s` is 0, the same tick is looked at `k` times and counts `k` times in `z` if its slack is 0. `k` can be 0.

## Limits
1 <= n <= 100000 and 0 <= q <= 200000. The sum of `k` over all `S` commands is at most 2000000. The input has at most 16777216 bytes. The largest case must finish within 10 s.

## Examples
```input
4 7 40
10 100 1 1
20 110 2 3
29 114 0 1
33 112 5 2
R 28
R 9
B 111
B 113
B 99
S 20 1 9
S 5 7 100
```
```output
115
none
22
33
none
2 10
4 8
```
```input
2 6 18446744073709551615
0 0 18446744073709551615 18446744073709551614
9223372036854775808 18446744073709551000 7 1
R 9223372036854775807
R 9223372036854775896
B 18446744073709551614
B 18446744073709551615
S 18446744073709551613 1 5
S 0 9223372036854775807 4
```
```output
9223372036854775807
18446744073709551615
9223372036854775895
18446744073709551615
1 2
2 1
```
