# Exact weighted totals

Multiply every count list by every value list and print each total, rounded once.

## Input

Text made of tokens. Tokens are separated by one or more spaces or newlines, which may also come before
the first and after the last token. Line breaks have no other meaning. The tokens are, in this order:

1. `r`, `c` and `n`, three unsigned decimal integers.
2. `r` count lists of `n` counts each. A count is a decimal integer from -2147483648 to 2147483647, with
   an optional `-` but no `+`, no extra leading zeros and no `-0`.
3. `c` value lists of `n` values each. A value is 16 lowercase hex digits, the bit pattern of an
   IEEE 754 binary64 number, most significant digit first.

## Output

`r * c` lines, each with one result as 16 lowercase hex digits (the same form as a value) and a newline.
The order is count list 1 with value lists 1 to `c`, then count list 2 with value lists 1 to `c`, and so on.
If `r * c` is 0, the output is empty.

## Rules

- The total of a count list and a value list is the sum of `count[k] * value[k]` for `k` from 1 to `n`,
  taken as an exact real number. The result is that number, rounded once to binary64.
- Rounding is to the nearest binary64 number. Of two equally near ones, the even bit pattern is taken.
- If the absolute value of the exact total is 2^1024 - 2^970 or more, the result is infinity with its
  sign: `7ff0000000000000` or `fff0000000000000`. Any smaller total has a finite result, maybe subnormal.
- If the exact total is zero, the result is `0000000000000000`, whatever the signs of the values.
- The input always follows this format, so no error handling is needed. Every value is finite: its 11
  exponent bits are never all ones. Subnormal values and zeros of both signs can occur.

## Limits

- `r` and `c` are from 0 to 1000, and `n` is from 0 to 10000. The input is at most 15 MB.
- `r * n` and `c * n` are at most 400000, and `r * c * n` is at most 50000000.
- The largest case must finish within 10 s.

## Examples

```input
2 2 3
3 -1 2
100 0 -7
3fb999999999999a 3fc999999999999a 3fd3333333333333
4024000000000000 bff8000000000000 0000000000000000
```
```output
3fe6666666666666
403f800000000000
401f99999999999a
408f400000000000
```
The second value list is 10, -1.5 and 0, so line 2 is 30 + 1.5 + 0 = 31.5.

```input
4 1 3
1 1 -1
1 0 -1
2 5 0
0 -3 0
7fe0000000000000 0000000000000001 7fe0000000000000
```
```output
0000000000000001
0000000000000000
7ff0000000000000
8000000000000003
```
The values are 2^1023, 2^-1074 and 2^1023. The totals are 2^-1074, 0, 2^1024 + 5 * 2^-1074, -3 * 2^-1074.
