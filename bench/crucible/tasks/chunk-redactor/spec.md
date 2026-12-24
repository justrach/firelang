# Chunk redactor

Mask every pattern occurrence in a text that arrives in chunks, and after each chunk report how many output
bytes are already decided. The program reads all of stdin, writes to stdout and exits with code 0.

## Input
- Line 1: two decimal integers separated by one space, the number of patterns P and the number of chunks C.
- Then P lines with one pattern each, then C lines with one chunk each, in stream order.
- A pattern is a non-empty byte string in lowercase hex, two digits per byte. A chunk is a byte string in the
  same notation, and an empty chunk is written as a single `-`.
- Every line ends with a newline. There are no other characters, and the input always follows this grammar.

## Output
- C lines: line k holds the number of decided bytes (defined below) after chunk k, in decimal.
- One last line: the redaction of the whole text (all chunks joined) in lowercase hex, or a single `-` if the
  text is empty. Every line ends with a newline.

## Rules
- Patterns and text consist of arbitrary bytes 00 to ff, compared exactly. The byte 2a (`*`) can occur in both
  and is matched like any other byte.
- The redaction R(X) of a byte string X is defined by a scan that starts at position i = 0:
  - If at least one pattern occurs in X starting at position i and ending within X, take the longest of these.
    With n as its length, write n bytes 2a and continue at position i + n.
  - Otherwise write the byte X[i] unchanged and continue at position i + 1. Stop at the end of X.
- So R(X) is as long as X. Matching looks only at X, never at written bytes. Chunk borders do not affect it.
- Decided bytes: let S be chunks 1 to k joined. The number of decided bytes after chunk k is the largest d, with
  d <= length of S, such that the first d bytes of R(S + T) are the same for every finite byte string T. Here
  S + T is S followed by T. T can be empty and can hold any bytes. It does not depend on the chunks that really
  follow, on C, or on the limits below. The definition is the same after the last chunk.
- A pattern can be listed more than once, with no effect. A pattern can be a part of another one.
- P = 0 is valid: nothing is masked. C = 0 is valid: the output is only the last line.

## Limits
- 0 <= P <= 64, 0 <= C <= 1000000. A pattern has 1 to 256 bytes. The whole text has at most 4000000 bytes, and
  one chunk can hold all of it.
- The largest case must finish within 10 s. It has both very many tiny chunks and some very large ones.

## Example 1: the patterns are the ASCII strings `ab` and `bcd`, the chunks are `xa`, `bcbc` and `d`
```input
2 3
6162
626364
7861
62636263
64
```
```output
1
4
7
782a2a632a2a2a
```

## Example 2: the pattern is `aaa`, the chunks are `aaaa`, empty and `b`
```input
1 3
616161
61616161
-
62
```
```output
3
3
5
2a2a2a6162
```
