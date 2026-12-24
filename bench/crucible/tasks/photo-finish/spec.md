# Photo finish

Many claims are made on a set of slots. For each slot, find the best and the second-best claim.
A claim is a triple (slot, score, id). All numbers are unsigned 64-bit integers, written in decimal. All arithmetic is on unsigned 64-bit integers and wraps modulo 2^64.

## Input
The first line is `T S W B`. T is the number of threads that the program may use. S is the number of slots, numbered 0 to S-1. W is the number of slots to print. B is the number of blocks that follow. Fields on a line are separated by one space, and every line ends with a newline. The input always has this form and stays inside the limits below. There are two kinds of block:
- A list block is a line `L n`, followed by n lines `slot score id`, one claim each.
- A generated block is one line `G n seed first R`. It stands for n claims, one for each i = 0, 1, ..., n-1:

      a = mix(seed + i * 11400714819323198485)
      b = mix(a + 11400714819323198485)
      slot = a mod S,  score = b mod R (or b itself if R is 0),  id = first XOR i

mix(z) is computed in three steps, where >> is the logical shift right. For example, mix(1) = 6238072747940578789.

      z = (z XOR (z >> 30)) * 13787848793156543929
      z = (z XOR (z >> 27)) * 10723151780598845931
      mix(z) = z XOR (z >> 31)

## Output
First, one line for each slot s = 0, 1, ..., W-1: `s` if the slot has no claim, `s score id` if it has exactly one claim, and `s score1 id1 score2 id2` (best claim, then second-best claim) if it has two or more. Then three lines `photo P`, `void V` and `digest D`. Numbers have no leading zeros. Fields are separated by one space, and every line ends with a newline. P, V and D are:

- P is the number of slots, out of all S slots, that have two or more claims and whose best and second-best claims have equal scores.
- V is the number of void claims (see the rules).
- D covers all S slots. For slot s, let k (0, 1 or 2) be the number of claims that its line shows, or would show if s is W or more. Take the list s, k, followed by the score and id of these claims, best first. Start with w = 1, and for each number v of the list, in order, set w = mix(w XOR v). D is the sum of the final w of all S slots, modulo 2^64.

## Rules
- The claim with the higher score is better. If the scores are equal, the claim with the lower id is better.
- Every claim counts separately, even if it equals another claim in slot, score and id. So the best and the second-best claim of a slot can have the same score and the same id.
- A listed claim whose slot is S or more is void. It is counted in V and has no other effect.
- n can be 0 in both kinds of block. The claims of all blocks together form one set. The output is the same for every T.

## Limits
- 1 <= T <= 8, 1 <= S <= 1048576, 0 <= W <= S, W <= 65536, 0 <= B <= 1000.
- At most 200000 claims in all list blocks together, and at most 16000000 claims in all blocks together.
- seed, first, R, and the slot, score and id of a listed claim can be any value from 0 to 2^64-1.
- The largest case must finish within 10 s.

## Examples
```input
2 4 3 1
L 5
2 50 9
0 70 3
2 50 4
4 99 1
2 10 1
```
```output
0 70 3
1
2 50 4 50 9
photo 1
void 1
digest 4859276017718739882
```
```input
3 3 2 3
G 5 42 6 10
L 0
G 2 42 1 10
```
```output
0 9 5 1 2
1 8 0 8 7
photo 2
void 0
digest 12560221213309578473
```
