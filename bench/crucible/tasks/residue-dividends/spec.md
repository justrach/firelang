# Residue-true dividends
Keep the books of a pool that shares deposits among weighted claimants, while the weights change over time.

## Input
All numbers are unsigned 64-bit decimal integers without leading zeros. Every line ends with a newline and its fields are separated by one space. The input always has this form:
- Line 1: `n q`, the number of claimants and the number of commands.
- Line 2: `n` initial weights, for claimants 1 to n. Their sum is at most 18446744073709551615.
- Then `q` lines, one command each:
  - `D a` deposits the amount `a`.
  - `W i w` sets the weight of claimant `i` to `w`.
  - `Q i` asks for the available amount of claimant `i`.
  - `T i m` pays claimant `i` an amount of at most `m`.

## Output
- An accepted `D` prints nothing. An accepted `W` prints the carried amount, `Q` the available amount and `T` the amount paid, each on its own line. Every rejected command prints the line `reject`.
- After the last command, one more line `A U`: the sum of the available amounts of all claimants, one space, and the undistributed amount of the current period.

## Rules
- Time is divided into periods. The first period starts before the first command, with a pool of 0. Every accepted `W` ends the current period and starts the next one. An accepted `D a` adds `a` to the pool of the current period.
- Let P be the pool, w the current weight of a claimant and V the sum of all current weights. The due of the claimant in the current period is floor(w * P / V) in exact arithmetic, or 0 if V is 0.
- The undistributed amount of the current period is P minus the sum of the dues of all claimants.
- An accepted `W i w` does this, in order: (1) every claimant's due in the current period, under the old weights, becomes final; (2) the undistributed amount becomes the carried amount, which is printed; (3) claimant `i` gets weight `w`; (4) the next period starts, and its pool is the carried amount. All of this also happens if `w` equals the old weight.
- The carried amount is an ordinary part of the new pool, so it counts in the dues of the new period at once.
- The available amount of a claimant is the sum of its final dues, plus its due in the current period, minus everything paid to it so far. This holds for a claimant with weight 0 too.
- `T i m` pays the smaller of `m` and the available amount of claimant `i`; this can be 0. It does not change the pool or any weight.
- `D a` is rejected if the sum of all accepted deposits so far plus `a` exceeds 18446744073709551615. Amounts that were paid out still count in that sum.
- `W i w` is rejected if the sum of all weights after the change would exceed 18446744073709551615.
- `W`, `Q` and `T` are rejected if `i` is 0 or greater than `n`.
- A rejected command changes nothing; in particular it does not end the period.

## Limits
1 <= n <= 2000 and 0 <= q <= 600000. At most 8000 commands are `W`. The input has at most 16777216 bytes. Every printed number is at most 18446744073709551615. The largest case must finish within 10 s.

## Examples
```input
3 6
1 2 4
D 10
Q 3
W 3 1
D 5
T 2 4
Q 2
```
```output
5
2
4
1
9 2
```
```input
2 7
0 0
D 18446744073709551000
W 1 9223372036854775808
W 2 9223372036854775808
W 2 9223372036854775807
D 616
D 615
T 1 18446744073709551615
```
```output
18446744073709551000
reject
0
reject
18446744073709551307
307 1
```
