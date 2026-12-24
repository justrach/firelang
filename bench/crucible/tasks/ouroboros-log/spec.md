# Ouroboros Log

Find the longest intact run of log records in images of a ring buffer.

## Input
The first line is T, the number of images. Then follows one line per image, `N HEX`: N is the number of bytes in
the image, HEX the bytes as exactly 2N lowercase hex digits. The two fields are separated by one space and every
line ends with a newline. T and N are unsigned decimal without leading zeros. This text is always well formed; the
image bytes can be anything.

## Output
One line per image, in input order (nothing at all if T is 0):

- `k p s u c` if the image holds at least one valid record. For the best chain, k is its number of records, p the
  offset of its first record, s the seq of its last record, u the total size of its records in bytes (all four in
  decimal), and c the CRC of the payloads of its records joined in chain order, as 8 lowercase hex digits.
- `NONE` if the image holds no valid record.

## Rules
The image is a ring: offsets run from 0 to N-1, and the byte after offset N-1 is the byte at offset 0. Everything
below can cross that seam at any point.

- A record at offset p is a header of 20 bytes, directly followed by a payload of len bytes. The header holds four
  unsigned little-endian integers in this order: len (4 bytes), seq (8 bytes), prev (4 bytes), chk (4 bytes). The
  size of the record is 20 + len.
- A record is valid if its size is at most N and chk equals the CRC of the string made of the first 16 header bytes
  (len, seq, prev) followed by the payload.
- A valid record can start at any offset. Valid records can overlap, and one can lie inside the payload of another.
- Record B follows record A if both are valid, B starts at the offset right after the last byte of A, the seq of B
  is the seq of A plus 1, and the prev of B equals the chk of A. The sum is exact: no record follows one whose seq
  is 18446744073709551615.
- A chain is a list of one or more valid records in which each record follows the one before it, and whose total
  size is at most N. The prev of its first record can be anything. A chain can start at any valid record, also at one
  that follows another record.
- The best chain is the one with the most records. Among those, it is the one whose last record has the largest seq.
  Among those, it is the one whose first record has the smallest offset.

The CRC of a byte string is the common CRC-32. Start with the 32-bit value r = ffffffff (hex). For each byte in
order: set r = r xor byte, then 8 times: if the lowest bit of r is 1, set r = (r >> 1) xor edb88320 (hex), else set
r = r >> 1. The CRC is r xor ffffffff (hex). The CRC of the 9 ASCII bytes `123456789` is cbf43926, and that of the
empty string is 00000000.

## Limits
T is 0 to 1000. N is at least 1, and the sum of N over all images is at most 6000000. The largest case must
finish within 10 s, whatever the image bytes are.

## Examples
```input
2
60 000000eea785ce6869000000000800000000000000eea785cefcc3083a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a2a02000000070000000000000005
19 00000000000000000000000000000000000000
```
```output
2 47 8 42 d8932aac
NONE
```
```input
1
64 030000002c0100000000000000000000c5609c83010203000000002d01000000000000c4609c831b8caa0b010000002e010000000000001b8caa0ba05bbd1c04
```
```output
1 43 302 21 d56f2b94
```
