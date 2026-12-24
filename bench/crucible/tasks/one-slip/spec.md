# One-Slip Mender
Find the one slip that explains why a received message does not have the two check sums its sender stated.

## Input
All numbers are unsigned 64-bit decimal integers without leading zeros. Every line ends with a newline and its fields
are separated by one space. The input always has this form:
- Line 1: `P M n q`: the modulus, the largest legal symbol, the length of the tape and the number of messages.
- Line 2: the tape, `n` received symbols. Each is at most `M`. The first one is at tape place 1.
- Then `q` lines, one message each: `s k A B`. The message is the `k` symbols at tape places s, s+1, ..., s+k-1.
  `A` and `B` are its two stated sums.

## Output
One line per message, in input order: `CLEAN`, `SUB i v`, `SWAP i`, `AMBIGUOUS` or `BEYOND`.

## Rules
- Positions count inside the message: the symbols of a message are m_1, m_2, ..., m_k, and m_1 is at tape place s.
- The sums of a message are, in exact integer arithmetic:
  - a = (m_1 + m_2 + ... + m_k) mod P
  - b = (1*m_1 + 2*m_2 + ... + k*m_k) mod P
- A message fits if a = A and b = B. If k is 0, both sums are 0.
- If the message fits as received, the answer is `CLEAN`, even if some changed message would fit too.
- Otherwise look at all repairs. A repair is one of these two changes to the received message:
  - Substitution (i, v), with 1 <= i <= k and 0 <= v <= M: m_i is replaced by v.
  - Swap i, with 1 <= i <= k-1: m_i and m_(i+1) are exchanged.
- A repair works if the message fits after it. Substitutions that differ in i or in v are different repairs.
  - If exactly one repair works, the answer is `SUB i v` for a substitution and `SWAP i` for a swap.
  - If two or more repairs work, the answer is `AMBIGUOUS`. If none works, it is `BEYOND`.
- `A` and `B` are compared as they are stated. If `A` or `B` is P or more, no message fits, so the answer is `BEYOND`.
- Messages can overlap. The tape never changes: every message is judged on the tape as received.

## Limits
P is a prime with n < P <= 18446744073709551557. M is 0 to 18446744073709551615. 1 <= n <= 200000 and
0 <= q <= 200000. For every message k >= 0, s >= 1 and s+k-1 <= n, so s can be n+1 only if k is 0. A and B are 0 to
18446744073709551615. The input has at most 16777216 bytes. The largest case must finish within 10 s.

## Examples
```input
101 60 8 6
5 9 5 9 60 0 7 7
1 4 28 74
1 4 28 78
1 4 28 70
3 5 12 100
5 4 75 5
9 0 0 0
```
```output
CLEAN
SWAP 2
AMBIGUOUS
SUB 2 41
BEYOND
CLEAN
```
```input
18446744073709551557 18446744073709551615 5 5
18446744073709551615 9223372036854775808 3 0 18446744073709551556
1 5 9223372036854775868 121
1 3 78 101
2 4 9223372036854775806 9223372036854775802
4 2 18446744073709551556 18446744073709551556
4 1 18446744073709551557 18446744073709551557
```
```output
CLEAN
AMBIGUOUS
SUB 2 18446744073709551556
SWAP 1
BEYOND
```
