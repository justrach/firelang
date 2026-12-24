# Crucible round 2, December 2026: Fire again, and Blood

After [round 1](../2026-12/README.md) the compiler and its documentation were changed because of what had gone wrong there. Then the same three models wrote the 16 programs in Fire again, from nothing. They also wrote them in [Blood](https://github.com/anomalyco/blood), which was not in round 1. **Fire solved 46 of 48 instead of 43, and 31 were right at the first try instead of 22. Blood solved 45 and had 30 right at the first try.** The Rust, Zig and Go programs are those of round 1; here they were graded with new hidden cases and got 48, 47 and 48. Fire is close behind them when a model may try as often as it likes. At the first try it is still far behind.

**For Fire this is not a second independent measurement.** The tasks were known when Fire was changed. The changes are general, but they were chosen because of these tasks, and nobody did the same for the other languages. Read it as "did the changes help", not as "how good is Fire on new tasks". For Blood it is a first round.

|  | Fire, round 1 | Fire, round 2 | Blood | Rust | Zig | Go |
|---|---|---|---|---|---|---|
| **solved** | 43/48 = 90% [78, 95] | 46/48 = 96% [86, 99] | 45/48 = 94% [83, 98] | 48/48 = 100% [93, 100] | 47/48 = 98% [89, 100] | 48/48 = 100% [93, 100] |
| **first try** | 22/48 = 46% [33, 60] | 31/48 = 65% [50, 77] | 30/48 = 62% [48, 75] | 46/48 = 96% [86, 99] | 41/48 = 85% [73, 93] | 46/48 = 96% [86, 99] |
| examples pass at the first attempt | 22/48 = 46% [33, 60] | 32/48 = 67% [53, 78] | 31/48 = 65% [50, 77] | 46/48 = 96% [86, 99] | 42/48 = 88% [75, 94] | 46/48 = 96% [86, 99] |
| attempts until the examples pass, median (most) | 2 (9) | 1 (5) | 1 (7) | 1 (2) | 1 (2) | 1 (2) |


| solved / first try, of 16 | Fire, round 1 | Fire, round 2 | Blood | Rust | Zig | Go |
|---|---|---|---|---|---|---|
| small | 12 / 2 | 14 / 3 | 13 / 4 | 16 / 14 | 15 / 11 | 16 / 14 |
| medium | 15 / 10 | 16 / 13 | 16 / 13 | 16 / 16 | 16 / 14 | 16 / 16 |
| large | 16 / 10 | 16 / 15 | 16 / 13 | 16 / 16 | 16 / 16 | 16 / 16 |


Not solved:

| model | language | task | what happened |
|---|---|---|---|
| small | Fire | chunk-redactor | wrong on 9 of 50 hidden cases |
| small | Fire | ouroboros-log | too slow: more than 60 s on the large case |
| small | Zig | span-ledger | wrong on 5 of 49 hidden cases |
| small | Blood | ouroboros-log | too slow: more than 60 s on the large case |
| small | Blood | smear-clock | wrong on 32 of 49 hidden cases |
| small | Blood | tail-unpacker | wrong on 1 of 58 hidden cases |


## What had changed in Fire

- A [cookbook](../../../../examples/cookbook) with tested blocks: input, output, numbers, a growing table, sorting, a hash table, queues. In round 1 every program had its own.
- The error messages for the most common mistakes of round 1 (a function used above its definition, a buffer moved in only one branch, a partial function in a contract) say what to do.
- The compiler: wrong floating-point loops fixed, faster proofs, and more loops and small functions in registers.

Of the 17 first attempts in Fire that were not right, 16 did not build, 1 was too slow. Of Blood's 18, 14 did not build, 4 gave wrong answers. What the Fire compiler rejected most: a push or append to a `ByteBuf` without a limit on its length, a partial function where a total one is needed, and a `ByteBuf` that was moved before.

## Planted mistakes

As in round 1: 160 random mistakes for each language, one at a time, in the programs of the large model, with the seed of round 1 (1598791934). Fire and Blood are new here, the other columns are from round 1.

| who notices | Fire | Blood | Rust | Rust, checked | Zig | Zig, checked | Go |
|---|---|---|---|---|---|---|---|
| compiler | 67 | 21 | 27 | 27 | 26 | 26 | 20 |
| stopped | 1 | 32 | 25 | 43 | 11 | 37 | 27 |
| hangs | 6 | 6 | 5 | 2 | 5 | 3 | 7 |
| **nobody: wrong output, no message** | 62 = 39% | 85 = 53% | 93 = 58% | 78 = 49% | 93 = 58% | 72 = 45% | 86 = 54% |
| no effect | 24 | 16 | 10 | 10 | 25 | 22 | 20 |
| silent, of the mistakes that had an effect | 46% | 59% | 62% | 52% | 69% | 52% | 61% |


Fire let the fewest mistakes through in silence. The difference from Rust, Zig and Go as they are normally built, and from Blood, is larger than chance would explain. The difference from Rust and Zig built with their checks (45% and 49%) is not. Fire's compiler rejects most of what it catches; in the others the running program stops. In Fire, not every rejected mistake was recognised as one: sometimes the compiler could no longer prove that a number stays in its range.

What the checks of a careful build cost, on the same programs:

|  | Fire | Rust | Rust, checked | Zig | Zig, checked | Go | Blood |
|---|---|---|---|---|---|---|---|
| time, geometric mean, relative to the fastest | 2.78× | 1.25× | 1.31× | 1.27× | 1.35× | 1.81× | 1.36× |
| mistakes that ended in a silent wrong answer | 39% | 58% | 49% | 58% | 45% | 54% | 53% |


## Speed

Median time on the large case, divided by the fastest of Rust, Zig and Go. In brackets the number of programs that solved the task.

|  | Fire, round 1 | the same programs, new compiler | Fire, round 2 | Blood |
|---|---|---|---|---|
| small | 13.6× (12) | 12.0× (13) | 6.4× (14) | 1.6× (13) |
| medium | 2.9× (15) | 2.5× (15) | 2.4× (16) | 1.3× (16) |
| large | 2.7× (16) | 2.1× (16) | 1.9× (16) | 1.3× (16) |


The second column shows what the compiler alone gave: the unchanged Fire programs of round 1, built with the compiler of today. The small model often keeps its whole state in memory and reads it again at every step, which no compiler removes.

| large model’s programs | Fire | Rust | Zig | Go | Blood |
|---|---|---|---|---|---|
| build time, median | 0.11 s | 0.21 s | 13.76 s | 0.14 s | 0.37 s |
| size after `strip`, median | 47 kB | 352 kB | 537 kB | 1,400 kB | 113 kB |


All times. The last two columns are Fire and Blood divided by the fastest of Rust, Zig and Go.

small:

|  | Fire | Rust | Zig | Go | Blood | Fire | Blood |
|---|---|---|---|---|---|---|---|
| chunk-redactor | wrong | 368 ms | 934 ms | 1.3 s | 5.7 s |  | 15.6× |
| edge-histogram | 2.3 s | 938 ms | 646 ms | 708 ms | 750 ms | 3.6× | 1.2× |
| exact-total | 1.6 s | 152 ms | 191 ms | 470 ms | 188 ms | 10.4× | 1.2× |
| leaky-hierarchy | 1.2 s | 175 ms | 148 ms | 350 ms | 3.0 s | 8.4× | 20.0× |
| one-slip | 379 ms | 260 ms | 163 ms | 238 ms | 2.7 s | 2.3× | 16.7× |
| ouroboros-log | slow | 375 ms | 463 ms | 529 ms | slow |  |  |
| photo-finish | 493 ms | 196 ms | 193 ms | 255 ms | 279 ms | 2.6× | 1.4× |
| quarantine-shelf | 4.2 s | 681 ms | 429 ms | 340 ms | 545 ms | 12.5× | 1.6× |
| quota-sift | 370 ms | 221 ms | 200 ms | 208 ms | 190 ms | 1.8× | 0.9× |
| residue-dividends | 765 ms | 119 ms | 97 ms | 173 ms | 4.9 s | 7.9× | 50.3× |
| seam-calendar | 909 ms | 172 ms | 104 ms | 139 ms | 275 ms | 8.7× | 2.6× |
| smear-clock | 1.0 s | 430 ms | 401 ms | 447 ms | wrong | 2.6× |  |
| span-ledger | 408 ms | 145 ms | wrong | 364 ms | 110 ms | 2.8× | 0.8× |
| tail-unpacker | 1.0 s | 267 ms | 205 ms | 338 ms | wrong | 4.9× |  |
| torus-blit | 4.9 s | 762 ms | 271 ms | 347 ms | 1.1 s | 18.0× | 4.1× |
| trap-vm | 5.9 s | 484 ms | 448 ms | 641 ms | 614 ms | 13.2× | 1.4× |


medium:

|  | Fire | Rust | Zig | Go | Blood | Fire | Blood |
|---|---|---|---|---|---|---|---|
| chunk-redactor | 227 ms | 366 ms | 251 ms | 432 ms | 211 ms | 0.9× | 0.8× |
| edge-histogram | 787 ms | 246 ms | 640 ms | 786 ms | 704 ms | 3.2× | 2.9× |
| exact-total | 411 ms | 143 ms | 215 ms | 283 ms | 154 ms | 2.9× | 1.1× |
| leaky-hierarchy | 556 ms | 117 ms | 103 ms | 203 ms | 260 ms | 5.4× | 2.5× |
| one-slip | 126 ms | 129 ms | 122 ms | 283 ms | 219 ms | 1.0× | 1.8× |
| ouroboros-log | 458 ms | 432 ms | 370 ms | 592 ms | 482 ms | 1.2× | 1.3× |
| photo-finish | 405 ms | 199 ms | 182 ms | 226 ms | 194 ms | 2.2× | 1.1× |
| quarantine-shelf | 497 ms | 134 ms | 133 ms | 235 ms | 183 ms | 3.7× | 1.4× |
| quota-sift | 450 ms | 168 ms | 194 ms | 165 ms | 205 ms | 2.7× | 1.2× |
| residue-dividends | 462 ms | 92 ms | 92 ms | 189 ms | 238 ms | 5.0× | 2.6× |
| seam-calendar | 171 ms | 108 ms | 120 ms | 108 ms | 112 ms | 1.6× | 1.0× |
| smear-clock | 511 ms | 286 ms | 262 ms | 401 ms | 362 ms | 1.9× | 1.4× |
| span-ledger | 239 ms | 163 ms | 107 ms | 132 ms | 281 ms | 2.2× | 2.6× |
| tail-unpacker | 219 ms | 191 ms | 165 ms | 255 ms | 211 ms | 1.3× | 1.3× |
| torus-blit | 518 ms | 227 ms | 205 ms | 292 ms | 229 ms | 2.5× | 1.1× |
| trap-vm | 768 ms | 210 ms | 256 ms | 196 ms | 202 ms | 3.9× | 1.0× |


large:

|  | Fire | Rust | Zig | Go | Blood | Fire | Blood |
|---|---|---|---|---|---|---|---|
| chunk-redactor | 253 ms | 157 ms | 115 ms | 322 ms | 167 ms | 2.2× | 1.5× |
| edge-histogram | 718 ms | 95 ms | 653 ms | 120 ms | 143 ms | 7.5× | 1.5× |
| exact-total | 140 ms | 87 ms | 74 ms | 232 ms | 122 ms | 1.9× | 1.6× |
| leaky-hierarchy | 658 ms | 105 ms | 90 ms | 179 ms | 141 ms | 7.3× | 1.6× |
| one-slip | 133 ms | 114 ms | 129 ms | 256 ms | 181 ms | 1.2× | 1.6× |
| ouroboros-log | 377 ms | 335 ms | 321 ms | 530 ms | 211 ms | 1.2× | 0.7× |
| photo-finish | 285 ms | 193 ms | 118 ms | 119 ms | 210 ms | 2.4× | 1.8× |
| quarantine-shelf | 567 ms | 137 ms | 141 ms | 192 ms | 114 ms | 4.1× | 0.8× |
| quota-sift | 269 ms | 155 ms | 90 ms | 163 ms | 129 ms | 3.0× | 1.4× |
| residue-dividends | 434 ms | 80 ms | 98 ms | 162 ms | 70 ms | 5.5× | 0.9× |
| seam-calendar | 152 ms | 80 ms | 81 ms | 95 ms | 70 ms | 1.9× | 0.9× |
| smear-clock | 430 ms | 222 ms | 274 ms | 288 ms | 354 ms | 1.9× | 1.6× |
| span-ledger | 156 ms | 107 ms | 103 ms | 150 ms | 83 ms | 1.5× | 0.8× |
| tail-unpacker | 200 ms | 163 ms | 169 ms | 251 ms | 204 ms | 1.2× | 1.2× |
| torus-blit | 377 ms | 222 ms | 206 ms | 255 ms | 204 ms | 1.8× | 1.0× |
| trap-vm | 324 ms | 216 ms | 193 ms | 186 ms | 196 ms | 1.7× | 1.1× |


## How it was run

- Fire was at commit `faa2f8c` when the models wrote the programs, and Blood at version 0.0.19. The times are from Fire at commit `b50267b`.
- Prompt, tasks and `attempt.py` were those of round 1. Each language had the documentation that ships with it.
- The seed of the hidden cases, 39472486, was drawn after all Fire programs were finished and their checksums taken. Blood's programs were written later, by contestants who never saw a hidden case.
- The transcripts were searched as in round 1. Nobody read other files of the project. The small model edited its files with short Python scripts in most of its runs. Once, in Blood, it also took a test input of `ouroboros-log` apart in Python. That program counts; it was too slow anyway.
- Times are medians of five runs, one program at a time, on a virtual machine with 4 CPUs (Intel Xeon, 2.3 GHz) with nothing else running.
- Versions: fire 0.0.3.12; rustc 1.100.1 (20ddd0171 2026-11-25); 0.17.1; go version go1.27.5 linux/amd64; blood 0.0.19 (#5e13f0cd, store vintage #c0ae8ad1).

## Files

`small.json`, `medium.json` and `large.json` are the output of `grade.py`, `first/` holds the first attempts of Fire and Blood, `round-1-programs/` the Fire programs of round 1 with the new compiler, `attempts.json` which attempts passed the examples, `mistakes.json` the planted mistakes, `checked.json` and `builds.json` the output of `checked.py` and `builds.py`, and `programs.tar.xz` the programs of Fire and Blood (`final/` and `first/`).
