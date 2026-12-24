# Edge-true histogram

Count IEEE 754 binary64 values into bins whose edges are defined by a fixed sequence of rounded operations.

## Input

Tokens are separated by one or more spaces or newlines; line breaks have no other meaning. A hex token is exactly 16 lowercase hexadecimal digits, most significant digit first. Every other token is an unsigned decimal integer below 2^64 without leading zeros. The first token is T, the number of histograms. T histograms follow, each of the form
```
lo hi n p q
v                      (p tokens)
seed count keep set    (q groups of four tokens)
```
- `lo`, `hi` and each `v` are hex tokens, the bit patterns of binary64 numbers (3ff0000000000000 is 1.0). `n`, `p`, `q`, `seed` and `count` are decimal. `keep` and `set` are hex tokens used as 64-bit integers.
- Each group stands for `count` further values, one for each i = 0, 1, ..., count-1. The bit pattern of value i is computed as follows on unsigned integers modulo 2^64, where `>>` is a logical shift and the two long constants are hexadecimal:
```
z = seed + i * 9e3779b97f4a7c15
z = z xor (z >> 32)
z = z * d6e8feb86659fd93
z = z xor (z >> 29)
bits = (z and keep) or set
```

## Output

For each histogram in input order, print either the single line `invalid`, or the line `under over nan used` followed by `used` lines `k count`. `used` is the number of bins with a nonzero count, and the lines after it list exactly those bins in increasing order of k. Numbers are decimal and separated by one space. Every line ends with one newline. There is no other output.

## Rules

- Floating-point arithmetic is binary64, round to nearest, ties to even. Each operation is rounded on its own before the next one starts: no fused operations, no extra precision or range, no flushing of subnormal numbers.
- Comparisons are numeric: -0 equals +0, and the infinities are below and above every finite number.
- A histogram is `invalid` if n = 0, if lo or hi is NaN or infinite, if lo >= hi, or if hi - lo rounds to infinity. Its values are still present in the input and are ignored.
- Otherwise W = hi - lo, and for each integer k with 0 <= k < n, edge(k) = ((W * k) / n) + lo: first the product, then the quotient, then the sum. k and n are converted to binary64, which is exact. A product that overflows is +infinity, and then edge(k) is +infinity.
- Each listed or generated value v is counted once, by the first of these rules that applies: if v is NaN (any sign, any payload), in `nan`; if v < lo, in `under`; if v >= hi, in `over`; otherwise in the bin with the largest k, 0 <= k < n, for which edge(k) <= v. Edges may be equal to each other; the largest such k still decides. There is no bin n, whatever the formula would give for k = n.
- Equal values count as often as they occur. Histograms are independent of each other. The input always follows this grammar and the limits.

## Limits

0 <= T <= 1000 (T = 0 gives empty output) and 0 <= n <= 65536. The sums over all histograms are at most 1000000 for n, 500000 for p, 10000 for q and 10000000 for `count`.
The largest case must finish within 10 s. Work proportional to n for each value is too slow.

## Examples

```input
1
0000000000000000 3ff0000000000000 4 9 0
0000000000000000 8000000000000000 3fd0000000000000 3fcfffffffffffff
3fe8000000000000 3fefffffffffffff 3ff0000000000000 bff0000000000000 7ff8000000000000
```
```output
1 1 1 3
0 3
1 1
3 2
```

```input
2
4000000000000000 4000000000000000 3 1 0
4000000000000000
bff0000000000000 4008000000000000 5 1 1
3fe3333333333333
18446744073709551615 1000 800fffffffffffff 3ff0000000000000
```
```output
invalid
511 0 0 3
1 1
2 224
3 265
```
