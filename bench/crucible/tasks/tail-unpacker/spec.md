# Tail-Fed Unpacker

Decode small token streams, find how much slack each needs to be decoded in place, and digest it.

## Input
The first line is T, the number of streams. Then follows one line per stream, `D N HEX`: D is the declared
decoded size, N the number of stream bytes, HEX the stream bytes as exactly 2N lowercase hex digits. When N is 0
the line is only `D N`. Fields are separated by one space and every line ends with a newline. This text is
always well formed; the stream bytes can be anything. Numbers are unsigned decimal without leading zeros.

## Output
One line per stream, in input order:

- `OK m h` for a valid stream: m is the margin in decimal, h the digest as 16 lowercase hex digits.
- `BAD p` for a malformed stream: p is the offset (0-based, in stream bytes) of the first byte of the first
  token at fault.

## Rules
A stream is a sequence of tokens. Decoding starts with an empty output.

- A varint is 1 to 10 bytes. Each byte holds 7 bits of the value, least significant group first; bit 7 is set on
  every byte but the last. Extra zero groups are allowed: `82 00` is 2. A varint is at fault if it has more than
  10 bytes, if its value is 2^64 or more, or if the stream ends inside it.
- The first byte of a token gives the kind in bit 7 (0 literal, 1 copy) and a number c in bits 0-6. If c is
  below 127, the length L is c. If c is 127, a varint E follows and L is the exact integer 127 + E. L may be 0.
- Literal token: the next L stream bytes are appended to the output. It is at fault if fewer than L remain.
- Copy token: a varint V follows the length. If V is not 0, the distance is V. If V is 0, the distance is that
  of the previous copy token in the same stream, even if literal tokens lie in between; the token is at fault if
  there is none. The token is also at fault if the distance exceeds the number of bytes output before this
  token. Then L times: append the byte that lies `distance` places before the end of the output (1 is the last
  byte). The distance may be smaller than L. When L is 0 the distance must still be valid, and it still counts
  as the previous distance for later tokens.
- A token of either kind is at fault if a varint in it is, or if it would make the output longer than D bytes.
- Tokens are read until all N bytes are used, even after D bytes have been output. If no token is at fault but
  the output has fewer than D bytes, the stream is malformed and p is N.
- Margin: take a buffer of D + m bytes, with D + m >= N, whose last N positions hold the stream. Output byte k
  (0-based) is stored at buffer position k. The first byte and the varints of a token are read before it stores
  anything. A literal token then reads one byte and stores it, L times; a copy token stores one byte at a time.
  The margin is the smallest m >= 0 for which no byte is ever stored at a position that holds a stream byte not
  yet read.
- Digest: start with h = 14695981039346656037. For each output byte b in order, set
  h = ((h xor b) * 1099511628211) mod 2^64.

## Limits
T is 0 to 1000. D is at most 67108864 per stream and 100000000 summed over all streams. N is at most 7500000
summed over all streams. The largest case must finish within 10 s.

## Examples
```input
3
12 5 0261628a02
10 9 026162860201630164
130 6 0161ff820001
```
```output
OK 0 d1fc179e835a8c91
OK 2 89a42480e0d6ee6a
OK 0 4380c3fc95199537
```
```input
3
0 0
6 5 0261628403
6 5 0261628301
```
```output
OK 0 cbf29ce484222325
BAD 3
BAD 5
```
