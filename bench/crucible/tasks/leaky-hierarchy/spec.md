# Leaky hierarchy
Serve requests from a tree of token buckets that fill at fractional rates and borrow from the buckets above them.

## Input
All numbers are unsigned 64-bit decimal integers without leading zeros. Every line ends with a newline and its fields are separated by one space. The input always has this form:
- Line 1: `n q`, the number of buckets and the number of commands.
- Then `n` lines `f c p d`, for buckets 1 to n: the parent `f`, the capacity `c` in tokens, and the rate `p / d` in tokens per tick. `f` is 0 if the bucket has no parent, and otherwise the number of an earlier bucket. `d` is at least 1.
- Then `q` lines, one command each, where `t` is a time in ticks and `b` is a bucket from 1 to n:
  - `T t b a` takes `a` tokens, starting at bucket `b`.
  - `P t b a` puts back `a` tokens, starting at bucket `b`.
  - `W t b a` asks when `a` tokens can be taken, starting at bucket `b`.
  - `S t b c p d` sets a new capacity `c` and a new rate `p / d` for bucket `b`. `d` is at least 1.

## Output
A level is printed as `w r`: two numbers separated by one space, so that the level is exactly w + r / d tokens and r is less than `d`. Here `d` is the current `d` of the bucket, as given in the input, even if `p` and `d` have common factors.
- First one line for each command, in input order: `T` prints the borrowed amount or `deny`, `P` the lost amount, `W` a time or `never`, and `S` the new level of the bucket.
- Then `n` lines: the levels of buckets 1 to n at the final time of the clock.

## Rules
- There is one clock. It starts at 0, and at that time every bucket is full: its level is equal to its capacity.
- Each command first moves the clock to its `t`. If `t` is less than the clock, the clock stays as it is and the command is carried out at the time of the clock. This holds for every command, also for a `T` that is denied and for a `W`.
- When the clock moves by x ticks, the level of every bucket rises by x * p / d, but not above its capacity. Levels are exact fractions. Nothing is rounded, except as stated for `S`.
- The chain of bucket `b` is `b`, the parent of `b`, the parent of that bucket and so on, up to and including a bucket without a parent.
- `T t b a`: the buckets of the chain of `b` pay in that order. Each one pays as many whole tokens as it can without going below 0, but not more than are still missing. If the chain can pay `a` tokens in total, the levels fall by what each bucket pays, and the borrowed amount is the part of `a` that was not paid by `b` itself. Otherwise the output is `deny` and no level changes.
- `P t b a`: the tokens are offered to the buckets of the chain of `b` in that order. Each one accepts as many whole tokens as it can without going above its capacity, but not more than are still left. The lost amount is the number of tokens that no bucket accepted.
- `W t b a` prints the smallest time u, not less than the clock, for which `T u b a` would be granted if it were the next command. If there is no such u up to 18446744073709551615, it prints `never`. It changes no level, and it does not move the clock to u.
- `S t b c p d`: up to the time of the clock, the old capacity and the old rate apply; from then on the new ones do. The new level is the largest multiple of 1 / `d`, with the new `d`, that is greater than neither the old level nor the new capacity.
- `a`, `c` and `p` can be 0. With `a` = 0, `T` prints 0, `P` prints 0 and `W` prints the time of the clock.

## Limits
1 <= n <= 20000 and 0 <= q <= 200000. At most 20000 commands are `W`. A chain has at most 32 buckets. The input has at most 16777216 bytes. The largest case must finish within 10 s.

## Examples
```input
2 6
0 6 1 4
1 5 2 3
T 0 2 8
W 2 2 5
T 1 2 5
S 4 2 9 1 5
T 9 2 4
P 9 2 12
```
```output
3
3
deny
2 3
1
3
5 1
8 3
```
```input
1 4
0 18446744073709551615 18446744073709551615 18446744073709551614
T 18446744073709551000 1 18446744073709551615
W 18446744073709551000 1 615
W 18446744073709551000 1 616
P 18446744073709551600 1 18446744073709551615
```
```output
0
18446744073709551615
never
601
18446744073709551614 600
```
