# Crucible round 3, December 2026: Fire with statements

After [round 2](../2026-12-round-2/README.md) Fire got a new surface: loops with `while` and `for`, assignment, a standard library, `f"..."`, and error messages with help. The same three models wrote the 16 programs in Fire a third time, from nothing. **All 48 were solved, after 43 and 46. But only 32 were right at the first try, after 22 and 31, where Rust and Go have 46. And the new programs hide more mistakes: of 160 planted ones, 101 gave a wrong answer without a message, after 62 in round 2.** That is the worst figure of all languages here, though within chance of Zig's.

**This is not an independent measurement of Fire.** The tasks were known while Fire was changed, for the third time, and nobody did the same for the other languages. Read it as "did the changes help", not as "how good is Fire on new tasks". The programs in Rust, Zig, Go and Blood are those of rounds 1 and 2, graded and timed again with new hidden cases.

|  | Fire, round 1 | Fire, round 2 | Fire, round 3 | Blood | Rust | Zig | Go |
|---|---|---|---|---|---|---|---|
| **solved** | 43/48 = 90% [78, 95] | 46/48 = 96% [86, 99] | 48/48 = 100% [93, 100] | 45/48 = 94% [83, 98] | 48/48 = 100% [93, 100] | 47/48 = 98% [89, 100] | 48/48 = 100% [93, 100] |
| **first try** | 22/48 = 46% [33, 60] | 31/48 = 65% [50, 77] | 32/48 = 67% [53, 78] | 30/48 = 62% [48, 75] | 46/48 = 96% [86, 99] | 41/48 = 85% [73, 93] | 46/48 = 96% [86, 99] |
| attempts until the examples pass, median (most) | 2 (9) | 1 (5) | 1 (18) | 1 (7) | 1 (2) | 1 (2) | 1 (2) |


| solved / first try, of 16 | Fire, round 1 | Fire, round 2 | Fire, round 3 | Blood | Rust | Zig | Go |
|---|---|---|---|---|---|---|---|
| small | 12 / 2 | 14 / 3 | 16 / 8 | 13 / 4 | 16 / 14 | 15 / 11 | 16 / 14 |
| medium | 15 / 10 | 16 / 13 | 16 / 11 | 16 / 13 | 16 / 16 | 16 / 14 | 16 / 16 |
| large | 16 / 10 | 16 / 15 | 16 / 13 | 16 / 13 | 16 / 16 | 16 / 16 | 16 / 16 |


The small model gained at the first try, the other two lost. With a second set of hidden cases (seeds in the files' order small, medium, large: 1313335314, 1553360816, 235578254) all 48 programs passed again.

Not solved: small / Zig / span-ledger (wrong on 5 of 49 hidden cases), small / Blood / ouroboros-log (more than 60 s), small / Blood / smear-clock (wrong on 29 of 49), small / Blood / tail-unpacker (wrong on 1 of 58).

## Why first attempts failed

Of the 16 first attempts that were not right, 15 did not build and 1 was wrong. In all, 33 of 148 attempts did not build. Two of the six contestants met faults of the compiler itself: it crashed once, and it stopped seven times without a message, so that they had to guess. Both are repaired since `fdb6aaf`.

What the compiler refused fell into two groups:

- **Things that the language could have allowed**: a function that changes a `ByteBuf` and returns a number, a call that changes a buffer inside of an expression, a loop with many names. The compiler of today accepts 16 of the 33 refused attempts, and 7 of the 15 refused first attempts are right with it. This was tried afterwards, with programs that nobody wrote for it, and changes no number above.
- **Things that it could not prove**: a divisor that is not 0 (7), a sum, product or difference that fits (5), an index of a 32-bit read (5). In most of them the program was right, and the reason stood in the text of the task.

## Planted mistakes

160 random mistakes, one at a time, in the programs of the large model, with the seed of rounds 1 and 2 (1598791934). The other columns are from those rounds.

| who notices | Fire, round 2 | Fire, round 3 | Blood | Rust | Rust, checked | Zig | Zig, checked | Go |
|---|---|---|---|---|---|---|---|---|
| compiler | 67 | 33 | 21 | 27 | 27 | 26 | 26 | 20 |
| stopped | 1 | 1 | 32 | 25 | 43 | 11 | 37 | 27 |
| hangs | 6 | 8 | 6 | 5 | 2 | 5 | 3 | 7 |
| **nobody: wrong output, no message** | 62 = 39% | 101 = 63% | 85 = 53% | 93 = 58% | 78 = 49% | 93 = 58% | 72 = 45% | 86 = 54% |
| no effect | 24 | 17 | 16 | 10 | 10 | 25 | 22 | 20 |


In round 2 Fire was the best of all here. The cause of the loss can be counted. In round 2 the large model's 16 programs had 613 plain `+`, `-` and `*`, for each of which the compiler proves that the result fits, and no wrapping ones. In round 3 they had 207 plain ones and 624 wrapping ones, `+%`, `-%` and `*%`, and they read lists with `item` and `at`, which give 0 for a place that does not exist. A mistake there is no error for anyone. The guide for the new surface recommends just that, as a way around a proof. So Fire became easier to write by proving less. That was not intended, and it is the first thing to repair.

## Speed

Time on the large case, divided by the fastest of Rust, Zig and Go: median, and in brackets the geometric mean and the number of programs.

|  | Fire, round 2, compiler of today | Fire, round 3 | Blood | Rust | Zig | Go |
|---|---|---|---|---|---|---|
| small | 5.3× (4.7×, 14) | 2.6× (3.8×, 16) | 1.6× (3.4×, 13) | 1.1× (1.3×, 16) | 1.0× (1.1×, 15) | 1.4× (1.6×, 16) |
| medium | 2.0× (2.1×, 16) | 2.2× (2.3×, 16) | 1.3× (1.4×, 16) | 1.1× (1.1×, 16) | 1.0× (1.1×, 16) | 1.6× (1.6×, 16) |
| large | 2.0× (2.3×, 16) | 1.8× (2.1×, 16) | 1.3× (1.2×, 16) | 1.0× (1.1×, 16) | 1.1× (1.2×, 16) | 1.6× (1.6×, 16) |


Fire is still the slowest. The small model's `chunk-redactor` takes 36 times as long as Rust's, because it moves its whole buffer for each match.

All times. The last two columns are Fire and Blood divided by the fastest of Rust, Zig and Go.

small:

|  | Fire | Rust | Zig | Go | Blood | Fire | Blood |
|---|---|---|---|---|---|---|---|
| chunk-redactor | 12.1 s | 336 ms | 878 ms | 1.2 s | 5.6 s | 36.1× | 16.8× |
| edge-histogram | 1.0 s | 958 ms | 661 ms | 727 ms | 765 ms | 1.6× | 1.2× |
| exact-total | 1.7 s | 150 ms | 186 ms | 465 ms | 182 ms | 11.5× | 1.2× |
| leaky-hierarchy | 602 ms | 165 ms | 141 ms | 312 ms | 2.8 s | 4.3× | 20.0× |
| one-slip | 211 ms | 229 ms | 156 ms | 238 ms | 2.4 s | 1.3× | 15.4× |
| ouroboros-log | 825 ms | 331 ms | 417 ms | 500 ms | slow | 2.5× |  |
| photo-finish | 441 ms | 166 ms | 157 ms | 200 ms | 223 ms | 2.8× | 1.4× |
| quarantine-shelf | 2.0 s | 677 ms | 429 ms | 336 ms | 544 ms | 6.0× | 1.6× |
| quota-sift | 327 ms | 188 ms | 169 ms | 227 ms | 159 ms | 1.9× | 0.9× |
| residue-dividends | 244 ms | 113 ms | 95 ms | 138 ms | 4.8 s | 2.6× | 50.4× |
| seam-calendar | 201 ms | 147 ms | 96 ms | 132 ms | 243 ms | 2.1× | 2.5× |
| smear-clock | 378 ms | 372 ms | 346 ms | 440 ms | wrong | 1.1× |  |
| span-ledger | 245 ms | 137 ms | wrong | 320 ms | 91 ms | 1.8× | 0.7× |
| tail-unpacker | 503 ms | 252 ms | 193 ms | 327 ms | wrong | 2.6× |  |
| torus-blit | 3.1 s | 696 ms | 228 ms | 322 ms | 1.0 s | 13.4× | 4.5× |
| trap-vm | 7.5 s | 468 ms | 431 ms | 625 ms | 593 ms | 17.5× | 1.4× |

medium:

|  | Fire | Rust | Zig | Go | Blood | Fire | Blood |
|---|---|---|---|---|---|---|---|
| chunk-redactor | 476 ms | 291 ms | 224 ms | 365 ms | 155 ms | 2.1× | 0.7× |
| edge-histogram | 704 ms | 244 ms | 641 ms | 802 ms | 706 ms | 2.9× | 2.9× |
| exact-total | 731 ms | 142 ms | 206 ms | 278 ms | 151 ms | 5.1× | 1.1× |
| leaky-hierarchy | 314 ms | 117 ms | 102 ms | 200 ms | 248 ms | 3.1× | 2.4× |
| one-slip | 135 ms | 125 ms | 117 ms | 287 ms | 195 ms | 1.1× | 1.7× |
| ouroboros-log | 666 ms | 419 ms | 346 ms | 602 ms | 454 ms | 1.9× | 1.3× |
| photo-finish | 381 ms | 173 ms | 159 ms | 189 ms | 168 ms | 2.4× | 1.1× |
| quarantine-shelf | 198 ms | 125 ms | 123 ms | 225 ms | 176 ms | 1.6× | 1.4× |
| quota-sift | 266 ms | 157 ms | 157 ms | 149 ms | 153 ms | 1.8× | 1.0× |
| residue-dividends | 197 ms | 84 ms | 85 ms | 197 ms | 229 ms | 2.3× | 2.7× |
| seam-calendar | 169 ms | 100 ms | 110 ms | 96 ms | 99 ms | 1.8× | 1.0× |
| smear-clock | 395 ms | 254 ms | 244 ms | 383 ms | 325 ms | 1.6× | 1.3× |
| span-ledger | 187 ms | 161 ms | 106 ms | 127 ms | 281 ms | 1.8× | 2.7× |
| tail-unpacker | 448 ms | 184 ms | 165 ms | 266 ms | 210 ms | 2.7× | 1.3× |
| torus-blit | 480 ms | 227 ms | 201 ms | 300 ms | 228 ms | 2.4× | 1.1× |
| trap-vm | 742 ms | 202 ms | 249 ms | 188 ms | 196 ms | 3.9× | 1.0× |

large:

|  | Fire | Rust | Zig | Go | Blood | Fire | Blood |
|---|---|---|---|---|---|---|---|
| chunk-redactor | 208 ms | 147 ms | 109 ms | 271 ms | 145 ms | 1.9× | 1.3× |
| edge-histogram | 850 ms | 96 ms | 667 ms | 120 ms | 141 ms | 8.8× | 1.5× |
| exact-total | 213 ms | 82 ms | 74 ms | 225 ms | 113 ms | 2.9× | 1.5× |
| leaky-hierarchy | 324 ms | 92 ms | 83 ms | 185 ms | 134 ms | 3.9× | 1.6× |
| one-slip | 177 ms | 100 ms | 119 ms | 240 ms | 162 ms | 1.8× | 1.6× |
| ouroboros-log | 521 ms | 295 ms | 285 ms | 487 ms | 195 ms | 1.8× | 0.7× |
| photo-finish | 236 ms | 161 ms | 105 ms | 97 ms | 157 ms | 2.4× | 1.6× |
| quarantine-shelf | 159 ms | 123 ms | 136 ms | 195 ms | 110 ms | 1.3× | 0.9× |
| quota-sift | 204 ms | 132 ms | 84 ms | 154 ms | 124 ms | 2.4× | 1.5× |
| residue-dividends | 141 ms | 78 ms | 98 ms | 190 ms | 69 ms | 1.8× | 0.9× |
| seam-calendar | 112 ms | 77 ms | 78 ms | 92 ms | 68 ms | 1.5× | 0.9× |
| smear-clock | 382 ms | 214 ms | 261 ms | 287 ms | 339 ms | 1.8× | 1.6× |
| span-ledger | 114 ms | 105 ms | 100 ms | 149 ms | 78 ms | 1.1× | 0.8× |
| tail-unpacker | 229 ms | 158 ms | 169 ms | 254 ms | 201 ms | 1.4× | 1.3× |
| torus-blit | 393 ms | 174 ms | 194 ms | 235 ms | 197 ms | 2.3× | 1.1× |
| trap-vm | 260 ms | 207 ms | 183 ms | 173 ms | 183 ms | 1.5× | 1.1× |


## How it was run

- Fire's compiler and documentation were frozen at commit `5d3eb45` before the first contestant began, and all numbers above are from that compiler.
- Prompt, tasks and `attempt.py` were those of rounds 1 and 2. There were two contestants for each model, with eight tasks each.
- The seed of the hidden cases, 202652737, was drawn after all programs were finished.
- The transcripts were searched as before. Nobody read other files of the project. Python was used only to edit text.
- Times are medians of five runs, one program at a time, on a virtual machine with 4 CPUs (Intel Xeon, 2.3 GHz) with nothing else running.
- Versions: fire 0.0.3.12 at `5d3eb45`; rustc 1.100.1; zig 0.17.1; go 1.27.5; blood 0.0.19.

## Files

`small.json`, `medium.json` and `large.json` are the output of `grade.py`, `first/` holds the first attempts, `round-2-programs/` the Fire programs of round 2 with the compiler of this round, `attempts.json` which attempts passed the examples, `mistakes.json` the planted mistakes, and `programs.tar.xz` the Fire programs (`final/` and `first/`).
