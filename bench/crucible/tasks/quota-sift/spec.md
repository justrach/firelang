# Quota sift

A stream of items is offered to a store with a fixed number of words and a quota for each key. Report which items are stored, and where.
All numbers are unsigned 64-bit integers, written in decimal without leading zeros. Where a formula says "mod 2^64", the arithmetic wraps. Everything else is exact.

## Input
The input is a list of tokens, separated by single spaces or single newlines, with a newline at the end. Line breaks have no other meaning. The input always has the form below and stays inside the limits. The tokens are, in order:
- `T K C F B`. T is the number of threads that the program may use (the output is the same for every T), K the number of keys, C the capacity of the store in words, F the number of stored items to print, and B the number of blocks.
- K numbers, the quotas of the keys 0, 1, ..., K-1.
- B blocks of two kinds. A list block is `L n`, followed by n items of three numbers each: `key size id`. A generated block is `G n seed M R first`. It stands for n items, one for each i = 0, 1, ..., n-1:

      a = mix((seed + i * 11400714819323198485) mod 2^64)
      key = a mod M,  size = mix(a) mod R,  id = (first + i) mod 2^64

mix(z) is computed in three steps, where >> is the logical shift right. For example, mix(1) = 6866073966979089171.

      z = ((z XOR (z >> 33)) * 18397679294719823053) mod 2^64
      z = ((z XOR (z >> 29)) * 14181476777654086739) mod 2^64
      mix(z) = z XOR (z >> 32)

## Output
- The first line is `N U D`: the number of stored items, the number of used words at the end, and the digest.
- Then one line `id offset` for each of the first F stored items, in the order in which they were stored. If N is less than F, there is one line for each stored item.
- Fields are separated by one space, and every line ends with a newline. There is no other output.

## Rules
- The store starts empty, with U = 0 used words. The items are offered one after the other: the blocks in input order, and the items of a block in list order or in the order of i.
- An offered item is stored if all three conditions hold at that moment. Otherwise it is dropped.
  1. Its key is less than K.
  2. The number of items with this key that are already stored is less than the quota of the key.
  3. Its size is at most C - U, the number of free words.
- A stored item gets the offset U (the value before it is stored). Then U grows by its size.
- A dropped item changes nothing: it uses no words and does not count towards any quota. The items after it are offered as usual.
- An item of size 0 needs no free word. It counts towards N and towards the quota of its key like any other item.
- Nothing is reset between blocks. Equal items count separately.
- The digest covers all stored items, not only the printed ones. Number them j = 0, 1, ..., N-1 in the order in which they were stored. D is the sum of (2 * j + 1) * mix((mix(id) + offset) mod 2^64) over all of them, mod 2^64. If N = 0, then D = 0.

## Limits
- 1 <= T <= 8, 0 <= K <= 1048576, 0 <= F <= 1000, 0 <= B <= 1000. M and R are at least 1. n can be 0.
- At most 200000 items in all list blocks together, and at most 16000000 items in all blocks together.
- C, seed, M, R, first, the quotas, and the key, size and id of a listed item can be any value up to 2^64-1.
- The largest case must finish within 10 s.

## Examples
```input
2 2 10 3 1
2 2
L 6 0 4 70 1 7 71 2 1 72
0 0 73 0 1 74 1 6 75
```
```output
3 10 8303576459161037975
70 0
73 4
75 4
```
```input
3 2 60 5 2
3 18446744073709551615
G 9 5 3 20 18446744073709551614
L 1 1 1 1000
```
```output
5 60 10667536949391868690
18446744073709551614 0
18446744073709551615 2
0 15
1 30
5 44
```
