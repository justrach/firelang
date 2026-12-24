# Tokens per snippet

How many tokens does a model need until a small program is right, in Fire, Rust, Zig, Go and [Blood](https://github.com/anomalyco/blood)? Speed and correctness benchmarks do not show that price, and whoever lets agents write code pays it for every change.

`snippets.py` has twelve everyday programs of 10 to 60 lines (sum the lines, count words, check a configuration file and so on), each with a Python reference and fixed tests. A model gets the text, one tool that builds a program and runs all its tests, and the documentation of the language. It works through the snippets one after the other until each passes.

## Rules, fixed before the first measurement

1. The snippets were written and committed before any model saw them and before the compiler changes that this benchmark is meant to judge. No snippet is changed or dropped for how a language does on it.
2. The number is the **output tokens** that the API reports for the model's messages, thinking included, from the first message to the last. `count.py` reads them from the logs. Nothing is estimated, and code size is not a stand-in for it.
3. A snippet that is given up counts as unsolved, and its tokens stay in the total.
4. The prompt is the same for every language and does not mention that tokens are counted.
5. One model with one language is one run. The three models are called small, medium and large.
6. Fire runs twice more: once **without documentation**, with only the files that `fire ainit` puts into a new project ("day 0"), and again after compiler changes. The other languages are in the training data of the models, Fire is not; that is a real disadvantage and not corrected for.
7. The library, the guide and the help of the compiler were written after the first runs with Fire, so the twelve snippets are the set they were developed on. The number that counts for them is that of a **second set of twelve**, written by a model that saw only `snippets.py`. Its author was asked not to describe it, and nobody who works on Fire opened it before the measurement. The SHA-256 of that file is `e0e764e205c3270c43c1c926e074778c94670873a59f1455fc150fa1a58d72dc`; compiler, library and guide are those of the commit that adds this line.
8. The second set stopped being held out when the compiler was changed for what went wrong in it. A **third set of twelve** (`third.py`) was written in the same way as the second, by a model that saw only the two files before it, and sealed: SHA-256 `b680108095ff9f1277209540b634b6d674f43e21ac58b5ddd36dffd81a5c86e1`. It compares Fire at `911691d`, before statements like `f"{n}"`, `for line in lines(s)` and `let a, b := words(s);` and before the compiler found loop invariants by itself, with Fire at the commit that adds this line: two runs per model and version, and one per model for Go and Rust. This rule was written before any of these runs, and the result is reported whatever it is.

## Results, December 2026

Output tokens for twelve snippets. All twelve were solved unless the cell says otherwise. "Before" is commit `5ab060d`, without the library, the guide and the help. "Day 0" is without documentation, except for what `fire ainit` writes and `fire std` prints.

The third set (`third.py`, rule 8), which compares Fire before and after the statements, the loop invariants and the new library. All 18 runs solved all twelve snippets:

| Language | small | medium | large | first try |
|---|---|---|---|---|
| Go | 19,320 | 10,249 | 10,421 | 35 of 36 |
| Rust | 21,938 | 9,448 | 10,948 | 33 of 36 |
| Fire at `7b69734`, two runs | 64,703 and 84,294 | 15,003 and 16,370 | 16,172 and 17,309 | 55 of 72 |
| Fire at `911691d`, two runs | 118,920 and 111,641 | 19,888 and 20,369 | 22,768 and 24,204 | 59 of 72 |

- The changes save 22% of the tokens with the medium model, 29% with the large one and 35% with the small one. For medium and large both new runs are below both old ones by more than the runs differ among themselves; for the small model the two new runs lie 20,000 tokens apart.
- Fire is still not the cheapest: it takes 1.6 times the tokens of Go and Rust with the medium and the large model, and 3.6 times with the small one.
- Three things explain most of the rest for medium and large. The library had no heap, so everybody wrote one. Everybody numbered names by hand. And all of them wrote the edit distance with a bit-parallel algorithm of 40 lines, where Go got the table of 10 lines, because nothing told them how fast a loop is. Three of the five programs of these two models that Fire refused hit the limit of sixteen names in a loop.
- The programs of the small model in Fire are a fifth to a third longer than its programs in Go. What it spends is thinking, and the refusals: 14 of 24 programs did not pass at once, half of them for a sum, a product or an index without a proof.
- Four runs were thrown away and repeated from the start, because the disk of the machine was full while they ran, which made commands fail: one of `911691d` (27,079 tokens until then), two of `7b69734` (99,641 and 14,057) and one of Rust (15,514), all of the small model. What decided was whether a command had failed, not the number of tokens. The run with 99,641 tokens had done most of its work, so take the smaller number of the small model with care.

After these runs the limit went to 32 names, the library got `heapPush`, `heapPop`, `mapNew` and `addItem`, and the guide says how long a loop takes. So this set is not held out any more either.

The second set, which was held out for the first round (`held_out.py`):

| Language | small | medium | large | first try, of 36 |
|---|---|---|---|---|
| Go | 14,814 | 7,644 | 8,875 | 35 |
| Rust | 14,454 | 7,665 | 9,183 | 36 |
| Zig | 32,399 | 11,304 | 12,740 | 30 |
| Blood | 49,208 | 15,644 | 16,906 | 32 |
| Fire | 78,775 | 13,034 | 15,050 | 28 |
| Fire, day 0 | 65,186 | 13,698 | 16,257 | 24 |
| Fire before | 183,922 | 21,198 | 35,882 | 27 |
| Fire before, day 0 | 13,065 (0 of 12) | 63,703 | 66,577 | 16 |
| Fire after | 92,318 | 15,441 | 16,152 | 25 |
| Fire after, day 0 | 69,477 | 13,745 | 14,512 | 30 |

The first set, on which library, guide and help were developed (`snippets.py`):

| Language | small | medium | large | first try, of 36 |
|---|---|---|---|---|
| Go | 11,382 | 5,398 | 6,670 | 36 |
| Rust | 7,537 | 5,308 | 5,037 | 35 |
| Zig | 19,457 | 8,317 | 9,540 | 35 |
| Blood | 35,886 | 8,783 | 14,468 | 28 |
| Fire | 30,130 | 7,508 | 10,504 | 33 |
| Fire, day 0 | 29,121 | 7,737 | 9,027 | 32 |
| Fire before | 106,763 | 16,294 | 27,858 | 29 |
| Fire before, day 0 | 5,656 (0 of 12) | 66,617 | 61,249 | 18 |

- Go and Rust are the cheapest with every model. With the medium and the large model Fire takes 1.7 and 1.6 times as many tokens as Rust. That is a little less than Blood and more than Zig.
- With the small model Fire is the most expensive of all, 5.5 times Rust. Its programs are half as long again as those of the medium model, and it needs more attempts, but that explains little: everything it sent, programs and commands, is 33 KB. Most of its tokens must be thinking, whose text the logs do not contain.
- Without documentation Fire now costs about the same as with it. Before, the small model gave up, and the other two needed 64,000 and 67,000 tokens, most of them for guessing how a program reads its input.
- The medium and the large model solve the first set with less than the second, in every language, so its tasks are easier. Compare languages within a set, not across the sets.

The compiler of the second set is commit `e34e945`. "Fire after" is the version of the commit that adds this table. It removes what stopped the models in the second set (a `def` could not call a loop, `if` between two new buffers, three unclear messages), so the set is no longer held out for it. It brought no saving that this benchmark can show: more tokens with the documentation, more programs right at the first try without it, and both within chance.

The runs paid off in another way. One program of the medium model crashed on a long input: its loop made a temporary buffer in every round, and Fire freed it only after the recursive call, so the stack grew with every line. The fix changes the machine code of 28 of the 338 Fire programs from these runs. Following that up turned up a loop that could read a buffer after it was freed. Both are fixed (`bench/check_moves.py`), and these tables were made before that.

## Not claimed

One run per model and language, so chance matters: do not read anything into differences under 20%. The authors work on Fire. The runs took place in an agent that also showed the models the `AGENTS.md` of this repository, in every language; it names a few Fire functions and the banned shortcuts, but no syntax. Rule 2 of the prompt was not always kept. Ten runs, nine of them with the small model and seven of them with Fire, changed the text of a program with a line of Python or Perl instead of the editor; three runs started Python with nothing to do. None of them built or ran a program that way. Four runs listed the names of the other folders and opened none. All runs count. The two models that found their way into the old Fire without documentation report that they guessed names in the style of those in `AGENTS.md`; the others had no use for that. Rattle compiles Rust, so its number is that of Rust.

## Running it

```sh
python3 bench/tokens/snippets.py --check          # the references on their own tests
python3 bench/tokens/snippets.py                  # the text for the model
python3 bench/tokens/attempt.py NAME SOURCE       # in a run folder with run.json, {"lang": "fire"}; "set": "held_out" for the second set and "third" for the third
python3 bench/tokens/count.py RUNS LOGS --json report.json
```
