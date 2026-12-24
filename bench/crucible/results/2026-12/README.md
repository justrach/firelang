# Crucible, December 2026

Three models of one family (small, medium, large) wrote the 16 programs in Fire, Rust, Zig and Go: 192 programs. **Fire came last.** Rust and Go programs were right every time, Zig programs all but once, Fire programs 43 times out of 48. Only 22 of the 48 were right at the first try, against 41 to 46 for the others, and the finished programs were slower. One thing went better: when random mistakes were planted in right programs, fewer of them stayed unnoticed in Fire (39%) than in the others (45% to 58%).

Seed 1709474091, 16 tasks, 3 models.

|  | Fire | Rust | Zig | Go |
|---|---|---|---|---|
| **solved** | 43/48 = 90% [78, 95] | 48/48 = 100% [93, 100] | 47/48 = 98% [89, 100] | 48/48 = 100% [93, 100] |
| **first try** | 22/48 = 46% [33, 60] | 46/48 = 96% [86, 99] | 41/48 = 85% [73, 93] | 46/48 = 96% [86, 99] |
| **escaped** | 5/48 = 10% [5, 22] | 0/48 = 0% [0, 7] | 1/48 = 2% [0, 11] | 0/48 = 0% [0, 7] |
| **caught** | 0/48 = 0% [0, 7] | 0/48 = 0% [0, 7] | 0/48 = 0% [0, 7] | 0/48 = 0% [0, 7] |
| attempts until the examples pass, median (most) | 2 (9) | 1 (2) | 1 (2) | 1 (2) |
| all attempts, median (most) | 5 (18) | 1 (3) | 1 (3) | 1 (2) |

Solved, by model:

|  | Fire | Rust | Zig | Go |
|---|---|---|---|---|
| small | 12/16 = 75% [51, 90] | 16/16 = 100% [81, 100] | 15/16 = 94% [72, 99] | 16/16 = 100% [81, 100] |
| medium | 15/16 = 94% [72, 99] | 16/16 = 100% [81, 100] | 16/16 = 100% [81, 100] | 16/16 = 100% [81, 100] |
| large | 16/16 = 100% [81, 100] | 16/16 = 100% [81, 100] | 16/16 = 100% [81, 100] | 16/16 = 100% [81, 100] |

Not solved:

| model | language | task | what happened |
|---|---|---|---|
| small | Fire | ouroboros-log | too slow: more than 60 s on the large case |
| small | Fire | seam-calendar | too slow: more than 60 s on the large case |
| small | Fire | span-ledger | too slow: more than 60 s on the large case |
| small | Zig | span-ledger | wrong on 5 of 49 hidden cases |
| small | Fire | tail-unpacker | wrong on 24 of 58 hidden cases |
| medium | Fire | leaky-hierarchy | wrong on the large case |

Time on the large case, median of 5 runs. The last column is Fire divided by the fastest other language.

small (median ratio 13.6×):

|  | Fire | Rust | Zig | Go | ratio |
|---|---|---|---|---|---|
| chunk-redactor | 21.6 s | 408 ms | 1.1 s | 1.4 s | 52.8× |
| edge-histogram | 3.2 s | 1.1 s | 841 ms | 767 ms | 4.2× |
| exact-total | 2.6 s | 234 ms | 260 ms | 542 ms | 11.3× |
| leaky-hierarchy | 8.1 s | 204 ms | 191 ms | 413 ms | 42.7× |
| one-slip | 42.0 s | 321 ms | 226 ms | 273 ms | 185.8× |
| ouroboros-log | slow | 456 ms | 539 ms | 604 ms |  |
| photo-finish | 806 ms | 188 ms | 183 ms | 240 ms | 4.4× |
| quarantine-shelf | 6.6 s | 714 ms | 455 ms | 352 ms | 18.8× |
| quota-sift | 711 ms | 246 ms | 232 ms | 296 ms | 3.1× |
| residue-dividends | 4.1 s | 165 ms | 139 ms | 193 ms | 29.2× |
| seam-calendar | slow | 176 ms | 117 ms | 152 ms |  |
| smear-clock | 3.7 s | 483 ms | 460 ms | 441 ms | 8.4× |
| span-ledger | slow | 166 ms | wrong | 383 ms |  |
| tail-unpacker | wrong | 275 ms | 222 ms | 316 ms |  |
| torus-blit | 4.7 s | 844 ms | 309 ms | 368 ms | 15.1× |
| trap-vm | 5.4 s | 479 ms | 448 ms | 706 ms | 12.1× |

medium (median ratio 2.9×):

|  | Fire | Rust | Zig | Go | ratio |
|---|---|---|---|---|---|
| chunk-redactor | 878 ms | 320 ms | 247 ms | 389 ms | 3.6× |
| edge-histogram | 353 ms | 275 ms | 735 ms | 942 ms | 1.3× |
| exact-total | 2.2 s | 244 ms | 294 ms | 398 ms | 9.0× |
| leaky-hierarchy | wrong | 214 ms | 183 ms | 236 ms |  |
| one-slip | 401 ms | 210 ms | 174 ms | 357 ms | 2.3× |
| ouroboros-log | 1.5 s | 549 ms | 484 ms | 627 ms | 3.0× |
| photo-finish | 906 ms | 323 ms | 295 ms | 393 ms | 3.1× |
| quarantine-shelf | 386 ms | 154 ms | 135 ms | 236 ms | 2.9× |
| quota-sift | 579 ms | 264 ms | 284 ms | 247 ms | 2.3× |
| residue-dividends | 884 ms | 115 ms | 100 ms | 182 ms | 8.9× |
| seam-calendar | 407 ms | 165 ms | 183 ms | 180 ms | 2.5× |
| smear-clock | 862 ms | 289 ms | 261 ms | 347 ms | 3.3× |
| span-ledger | 332 ms | 187 ms | 115 ms | 161 ms | 2.9× |
| tail-unpacker | 544 ms | 210 ms | 186 ms | 257 ms | 2.9× |
| torus-blit | 1.1 s | 326 ms | 302 ms | 395 ms | 3.7× |
| trap-vm | 601 ms | 224 ms | 267 ms | 208 ms | 2.9× |

large (median ratio 2.7×):

|  | Fire | Rust | Zig | Go | ratio |
|---|---|---|---|---|---|
| chunk-redactor | 510 ms | 207 ms | 199 ms | 414 ms | 2.6× |
| edge-histogram | 310 ms | 135 ms | 812 ms | 145 ms | 2.3× |
| exact-total | 332 ms | 132 ms | 118 ms | 357 ms | 2.8× |
| leaky-hierarchy | 560 ms | 123 ms | 105 ms | 214 ms | 5.3× |
| one-slip | 398 ms | 142 ms | 180 ms | 274 ms | 2.8× |
| ouroboros-log | 423 ms | 376 ms | 385 ms | 550 ms | 1.1× |
| photo-finish | 493 ms | 236 ms | 119 ms | 149 ms | 4.1× |
| quarantine-shelf | 422 ms | 149 ms | 154 ms | 237 ms | 2.8× |
| quota-sift | 328 ms | 189 ms | 119 ms | 209 ms | 2.8× |
| residue-dividends | 568 ms | 106 ms | 113 ms | 164 ms | 5.4× |
| seam-calendar | 190 ms | 118 ms | 118 ms | 107 ms | 1.8× |
| smear-clock | 939 ms | 310 ms | 303 ms | 312 ms | 3.1× |
| span-ledger | 290 ms | 131 ms | 107 ms | 161 ms | 2.7× |
| tail-unpacker | 244 ms | 189 ms | 194 ms | 268 ms | 1.3× |
| torus-blit | 523 ms | 228 ms | 295 ms | 293 ms | 2.3× |
| trap-vm | 240 ms | 221 ms | 238 ms | 197 ms | 1.2× |

## The Rust programs with Rattle

[Rattle](https://github.com/anthropics/rattle) is a Rust compiler with machine-checked proofs. It built 47 of the 48 Rust programs, unchanged, and all 47 were correct on every hidden case. The time on the large case was 1.01 times that of `rustc` in the median, from 0.62 (`span-ledger`) to 1.70 (`leaky-hierarchy`). One program does not build: `trap-vm` by the large model needs `TryFrom<Box<[u64]>>` for `Box<[u64; 65536]>`, which Rattle's standard library does not have.

So for this contest Rattle is in the same place as Rust, and Fire is as far behind it.

Milliseconds on the large case, `rustc` / Rattle, median of 5 runs, one program at a time:

| | small | medium | large |
|---|---|---|---|
| chunk-redactor | 431 / 434 | 378 / 350 | 188 / 181 |
| edge-histogram | 1146 / 1152 | 356 / 345 | 131 / 134 |
| exact-total | 191 / 226 | 217 / 212 | 122 / 136 |
| leaky-hierarchy | 209 / 345 | 166 / 162 | 128 / 219 |
| one-slip | 303 / 329 | 212 / 254 | 158 / 180 |
| ouroboros-log | 443 / 407 | 569 / 538 | 376 / 407 |
| photo-finish | 249 / 273 | 322 / 282 | 240 / 283 |
| quarantine-shelf | 854 / 993 | 161 / 182 | 150 / 184 |
| quota-sift | 277 / 289 | 275 / 256 | 196 / 196 |
| residue-dividends | 141 / 191 | 112 / 110 | 99 / 98 |
| seam-calendar | 197 / 185 | 136 / 123 | 98 / 101 |
| smear-clock | 500 / 768 | 358 / 336 | 313 / 317 |
| span-ledger | 182 / 112 | 215 / 139 | 138 / 97 |
| tail-unpacker | 318 / 261 | 256 / 281 | 194 / 234 |
| torus-blit | 944 / 920 | 339 / 259 | 234 / 248 |
| trap-vm | 577 / 738 | 257 / 302 | 255 / does not build |

This ran on another machine of the same kind (Xeon at 2.1 GHz, 4 CPUs), with rustc 1.97.0 and Rattle at commit `3237c149`, `-O3 --unproved`. Unproved means that the compiler was built without checking its proofs, so nothing here is a verified binary. The Rattle programs use AVX2 instructions; `rustc` and all others in this report compile for plain x86-64. Do not compare these times with the tables above.

## Planted bugs

`mutate.py` put 160 random mistakes into the large model's 16 programs of each language, one at a time, and ran the hidden cases. The large model was taken because all of its programs were right.

**Fire lets the fewest of them through in silence: 39%, against 45% to 58%.** Compared with the two checked builds (Rust with overflow checks, Zig `ReleaseSafe`) the intervals overlap, so that much could be chance. The difference in kind is clear: Fire found all of its 66 while building, 44 because a proof failed and 22 because of types. Rust with overflow checks noticed as many (70), but 43 of those only when the program ran into them.

Seed 1598791934, up to 2 edits of each of the 5 kinds in each program.

|  | Fire | Rust | Rust, overflow checks | Zig ReleaseFast | Zig ReleaseSafe | Go |
|---|---|---|---|---|---|---|
| edits | 160 | 160 | 160 | 160 | 160 | 160 |
| does not build | 66/160 = 41% [34, 49] | 27/160 = 17% [12, 23] | 27/160 = 17% [12, 23] | 26/160 = 16% [11, 23] | 26/160 = 16% [11, 23] | 20/160 = 12% [8, 19] |
| stops with an error | 0/160 = 0% [0, 2] | 25/160 = 16% [11, 22] | 43/160 = 27% [21, 34] | 11/160 = 7% [4, 12] | 37/160 = 23% [17, 30] | 27/160 = 17% [12, 23] |
| more than 10 s | 5/160 = 3% [1, 7] | 5/160 = 3% [1, 7] | 2/160 = 1% [0, 4] | 5/160 = 3% [1, 7] | 3/160 = 2% [1, 5] | 7/160 = 4% [2, 9] |
| **silent: wrong output** | 62/160 = 39% [32, 46] | 93/160 = 58% [50, 65] | 78/160 = 49% [41, 56] | 93/160 = 58% [50, 65] | 72/160 = 45% [37, 53] | 86/160 = 54% [46, 61] |
| no effect | 27/160 = 17% [12, 23] | 10/160 = 6% [3, 11] | 10/160 = 6% [3, 11] | 25/160 = 16% [11, 22] | 22/160 = 14% [9, 20] | 20/160 = 12% [8, 19] |

Silent, by kind of edit:

|  | Fire | Rust | Rust, overflow checks | Zig ReleaseFast | Zig ReleaseSafe | Go |
|---|---|---|---|---|---|---|
| limit | 13/32 | 18/32 | 14/32 | 20/32 | 16/32 | 14/32 |
| condition | 20/32 | 22/32 | 22/32 | 24/32 | 22/32 | 26/32 |
| sign | 11/32 | 22/32 | 16/32 | 23/32 | 11/32 | 20/32 |
| number | 14/32 | 26/32 | 21/32 | 19/32 | 17/32 | 19/32 |
| name | 4/32 | 5/32 | 5/32 | 7/32 | 6/32 | 7/32 |

- Contracts were left alone, and the programs have only the contracts that they needed to build.
- "No effect" is more common in Fire, probably because its programs test limits that cannot be reached, to satisfy the checker. Without those edits, silent are 47% in Fire, 52% in the two checked builds, 61% in Go, 62% in Rust and 69% in Zig `ReleaseFast`.
- There were two edits of each kind per program, not the tool's default of eight, to save time. That was decided before the first result.
- Fire was at commit `c56b686` here, not the frozen one. The unedited programs built and passed first in every language.

## What went wrong in Fire

All five programs are wrong or slow by themselves. The contest compiler, the same compiler without its loop optimizer (`--reference`) and the later, corrected compiler give the same output for each, so no compiler fault is involved.

- Three are too slow on the large case, all by the small model: `ouroboros-log`, `seam-calendar`, `span-ledger`.
- `tail-unpacker` (small) is wrong on 24 hidden cases, `leaky-hierarchy` (medium) on the large case. Both passed the examples.

What the compiler and the examples stopped before that, from the attempt logs: wrong output on an example (26 times), a function used above its definition (about 14), a value moved in only one branch (about 14), "partial function not allowed here" (11), and borrowing or moving a `ByteBuf` in the wrong order (about 10). Most of the rest were bounds that Fire could not prove. Fire has no standard library, so the programs also contain their own hash tables, sorting and number formatting.

A proof covers the contract that was written, not the specification. None of the five programs states the violated property as a contract.

## How it was run

- The compiler was frozen at commit `c8225fe` before the first model started. Each contestant had 8 tasks, so there were 24 runs.
- Contestants had the specification, the documentation that comes with each toolchain, and `attempt.py`. The hidden cases come from a seed drawn after all programs were finished and their checksums taken.
- The transcripts were searched for reads of the references, generators, mutants, the repository and the network. There were none. Smaller breaches, all still counted: one small Fire run listed the compiler's folder; three runs (small Zig, twice; medium Fire) printed the source of `attempt.py`; some used Python, Perl or awk to edit text.
- All contestants, in every language, were shown this repository's `AGENTS.md` by the tool they ran in.
- The large model also used `attempt.py` for stress tests of its own, so for that model the number of all attempts says little. The number of attempts until the examples pass is the better figure.
- Grading had two of the four CPUs. Compiler builds were running on the other two. Times are medians of five and are good for factors, not for percents.
- "First try" grades the first program sent to `attempt.py`, with the same seed.

## Files

`small.json`, `medium.json` and `large.json` are the output of `grade.py`, `first/` holds the same for the first attempts, and `attempts.json` says for each attempt whether the examples passed. `programs.tar.xz` holds all 384 programs (`final/` and `first/`). `mistakes.json` has every planted bug with its place and what happened. The tables above come from:

```sh
python3 bench/crucible/report.py bench/crucible/results/2026-12
python3 bench/crucible/mistakes.py bench/crucible/results/2026-12/mistakes.json
```
