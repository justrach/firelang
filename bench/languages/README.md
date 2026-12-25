# Fire against other languages

Fire programs for the four benchmarks of [bddicken/languages](https://github.com/bddicken/languages): `fibonacci`, `loops`, `levenshtein` and `hello-world`, measured against C, C++, Rust, Zig, Java, Go and Node.

**That repository has no licence, so nothing of it is copied here**: no program, no word list, no script. The Fire, Go and Node programs in this directory were written from its written rules. The runner takes the path of a clone, unpacks commit `48fce55` into `.fire-build/languages/` and takes the other programs, their build commands (`languages.sh`), the inputs and the checks of the results (`check-output.sh`) from there. It writes nothing into the clone.

## Run

From the checkout root, after `sh bootstrap/build.sh --seed`:

```sh
# Fire only, no clone needed: results against small Python versions, output, arguments, symbols
python3 -B bench/check_languages.py

git clone https://github.com/bddicken/languages /tmp/languages
python3 -B bench/languages/run.py --languages-dir /tmp/languages --json /tmp/languages.json
python3 -B bench/languages/run.py --languages-dir /tmp/languages --rounds 0   # build and check only
```

A language whose compiler is missing is left out. Upstream's C++ needs `<print>` (GCC 14) and its Zig needs 0.13; `--tools DIR` names a directory to search first. `--variants` adds C and C++ with other flags, `--instructions` counts instructions with callgrind (not for AVX-512 code, Java or Node), `--prefix 'taskset -c 3'` puts a command before each timed one.

Every program must pass upstream's `check-output.sh` before anything is timed. The rounds then go through all programs in turn, every other round backwards.

## Rules

| | One timed call |
|---|---|
| `fibonacci` | `fibonacci(37)` with two recursive calls and an early return for `n < 2`; nothing that memoizes or loops |
| `loops` | 10,000 × 10,000 updates of an array of 32-bit numbers, `a[i] += j % 40`, then `a[i] += r`; `r` is drawn outside the timed part |
| `levenshtein` | the distance of each pair of 72 words once, Wagner-Fischer with two rows, the shorter word across, rows allocated by each call; the sum is taken outside the timed part |
| `hello-world` | the whole process, from its start to its exit |

A program takes `RUN_MS WARMUP_MS INPUT` and prints `mean,std-dev,min,max,times,result` in milliseconds. It calls the function until the times add up to `RUN_MS`, and reads a monotonic clock around the function only.

Upstream has Go and Node programs without a clock inside; `ports/` has versions with one. Their numbers are those of this suite's ports, not of upstream's programs.

## What is like for like

| Fire | Other |
|---|---|
| `Fire` (x86-64 without extensions) | C (`gcc -O3`), Rust, Go; with `--variants` also `C clang` and `C++ no -march` |
| `Fire v3` (`--target linux-x64-v3`) | `C x86-64-v3` (`--variants`) |

Upstream builds C++ with `-march=native -Ofast` and Zig for the CPU it runs on. Java and Node choose instructions while they run. None of these has a Fire counterpart. Fire counts in 64 bits where the C programs use `int`. In `loops`, where nearly all the time goes into the remainder, Fire tests whether both operands fit in 32 bits and then divides in 32 bits.

## The clock

The three timed programs call `Clock.ns()` before and after each measured function. The clock now imports `fire_os_clock_ns` from `runtime/os.c`. The older revision named in the results below used `fire_sys_clock_ns` from `runtime/sys_io.c`. The `hello-world` program makes no clock calls.

`run.py` prints `./firec --axioms` for each program. `check_languages.py` requires all Fire imports to come from the OS, heap or floating-point runtime.

`fibonacci` is a `partial def`: Fire proves its bounds and effects but not that it ends, and its additions wrap (`Bit.add`), because a `partial def` cannot promise how large its result is.

## Results

Linux x86_64, Intel Xeon at 2.30 GHz nominal (about 3.85 GHz measured), four processors shared with other work, one of them kept for the timed program. Fire `04f04d6`, 2026-12-23, `--variants --rounds 5 --run-ms 600 --warmup-ms 150 --starts 20`. gcc 13.3.0, g++ 14.2.0, clang 18.1.3, rustc 1.97.0, zig 0.13.0, go 1.27.5, OpenJDK 21.0.13.1, node 22.24.0. Milliseconds, mean / minimum. The other work makes the means noisy, more so in this run than in the one before; compare the minima.

| | fibonacci | loops | levenshtein | hello-world |
|---|---:|---:|---:|---:|
| **Fire** | 166.2 / 157.1 | 175.5 / 156.4 | 108.4 / 94.3 | 1.04 / 0.87 |
| **Fire v3** | 161.9 / 155.9 | 176.7 / 154.8 | 107.8 / 94.4 | 1.10 / 0.87 |
| C | 42.3 / 35.1 | 161.5 / 153.0 | 66.4 / 58.5 | 1.15 / 0.91 |
| C x86-64-v3 | 41.4 / 35.1 | 160.9 / 156.8 | 64.2 / 58.6 | 1.19 / 0.92 |
| C clang | 63.1 / 59.0 | 160.5 / 156.9 | 71.2 / 59.2 | 1.13 / 0.92 |
| C++ | 39.8 / 32.5 | 163.2 / 156.8 | 54.5 / 46.4 | 1.40 / 1.08 |
| C++ no -march | 39.3 / 33.6 | 159.9 / 156.9 | 50.8 / 45.2 | 1.25 / 1.09 |
| Rust | 49.6 / 46.7 | 160.3 / 157.1 | 57.2 / 50.6 | 1.35 / 1.05 |
| Zig | 51.4 / 48.6 | 160.4 / 156.8 | 60.7 / 51.9 | 0.24 / 0.16 |
| Go (port) | 103.1 / 98.3 | 171.3 / 155.9 | 114.8 / 105.6 | 1.12 / 0.76 |
| Java | 80.1 / 75.5 | 166.3 / 157.0 | 104.0 / 93.7 | 44.42 / 35.35 |
| Node (port) | 249.3 / 201.5 | 198.0 / 183.8 | 319.7 / 259.6 | 26.92 / 17.93 |

Millions of instructions of one call (callgrind, with the start of the process):

| | fibonacci | loops | levenshtein |
|---|---:|---:|---:|
| Fire | 1407 | 1800 | 1016 |
| C | 809 | 700 | 702 |
| C clang | 860 | 575 | 699 |
| C++ no -march | 794 | 701 | 808 |
| Rust | 791 | 576 | 790 |

Before the two changes to the x86-64 compiler of `c1170cb` (32-bit division) and `04f04d6` (addresses), with `c2051b6`, the minima of Fire were 156.9, 261.4 and 101.5 ms. Why Fire is behind C where it is:

- `fibonacci`: gcc nests several levels of the recursion in one function of 321 instructions with loops and a single call. Fire makes both calls, with a stack frame for each.
- `levenshtein`: each cell loads the number that the cell before it has just stored. gcc keeps it, and the one diagonally above, in registers: 14 instructions per cell, Fire 22. A Fire program that passes the number on as an argument takes 1.4 ns per cell instead of 2.1; the one here stays close to upstream's.

**Known to be missing: the second call of `fibonacci` as a loop.** A tail `E op f(args)` with an associative `op` can become a jump: f gets an accumulator in front of its parameters, starts with the neutral value, and returns `a op` what it returned before.
A trial in `bootstrap/fold.fire`, after the proofs, took 1.14 ns per call instead of 1.97 (short runs on the shared machine), and every back end and the compiler itself would have it.
It is left out for its size: 2,104 bytes of a compiler that may have 524,288, for a gain that hardly any program here but `fibonacci` would see.

These are microbenchmarks of generated code, not results of the command line tools (`bench/dropin/`).
