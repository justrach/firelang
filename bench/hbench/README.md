# hbench: 20 kernels in Fire, C, Rust, Zig, Go and Blood

[hlangdev/hbench](https://github.com/hlangdev/hbench) is a public suite of 20 small programs. The Fire programs here are ports of its C programs. The C programs in `c/` are copies of the ones there (BSD-3-Clause, see [`c/LICENSE`](c/LICENSE)). Each program prints one `RESULT=` line, and Fire's must be the same as C's.

Each port starts with a list of what it does differently from C. Fire has no structs, no pointers, no `malloc` for single nodes, no float literals and no sine, and it checks indexes that it reads from memory.

These are microbenchmarks for work on the compiler. They say little about whole programs: for those see [`bench/dropin/`](../dropin) and [`bench/crucible/`](../crucible).

## Run

After `sh bootstrap/build.sh --seed` (Windows: `.\bootstrap\build.ps1 -Seed`), from the root of the checkout:

```sh
python3 -B bench/check_hbench.py                          # same results as C? CI runs this too
python3 -B bench/hbench/run.py                            # times of Fire and C
python3 -B bench/hbench/run.py --upstream PATH/TO/hbench  # also the Rust, Zig and Go programs of the suite
python3 -B bench/hbench/run.py --upstream PATH/TO/hbench --langs fire,c,rs,zig,go,blood
```

`run.py` starts each program once to warm up and then five times, always as a new process, and takes the median. The languages take turns. If two results differ it stops. C is built with `gcc -O3 -ffp-contract=off` (`clang` on macOS, `zig cc` on Windows), Rust with `rustc -C opt-level=3`, Zig with `-O ReleaseFast` and Go with `go build`, as the suite does. On Windows only kernels 01 to 15 have a C program that compiles, because the rest use POSIX threads.

### Compare two compiler revisions

On native macOS or Linux, build both compilers from their seeds. For
[#182](../../docs/formal-compiler-proofs.md#code-generators-reviewed-in-182)
the baseline is `915e978`. Both builds use its shell launcher because
newer launchers append a `#std` directive the old compiler cannot parse.
The harness stages the two native compilers separately and uses the current
linker and runtime for both, with the build cache disabled.

```sh
git worktree add --detach ../fire-915e978 915e978
(cd ../fire-915e978 && sh bootstrap/build.sh --seed)
python3 -B bench/hbench/run.py --baseline-tree ../fire-915e978 --check-only \
    --json .fire-build/paired-check.json
```

Only kernels with identical Fire and C sources in both trees qualify.
The runner lists exclusions and fails on an explicitly requested kernel
with missing or different sources. Before measuring anything it checks
every selected kernel for an exact one-line `RESULT=` match between both
checked Fire builds and the C reference. A mismatch stops the run.
The JSON records the compiler and input hashes, proof manifests, symbols
and linked libraries. Keep that disclosure with any results.

The old compiler fails the Mandelbrot check on Apple Silicon. To compare
the four kernels that passed there, select them explicitly. Use a native
x86-64 host for x86-64 results and check parity there independently.

```sh
python3 -B bench/hbench/run.py --baseline-tree ../fire-915e978 \
    --only 01_sieve --only 02_nbody --only 03_matmul --only 05_quicksort \
    --json .fire-build/paired.json
```

This runs one warmup and five timed processes per program. The Fire /
baseline column compares the two median wall times. Results cover all
changes between the compilers and cannot isolate a single optimization.

## Results

[See the Fire 0.0.3.13 measurements on Apple Silicon](../../docs/measurements-0.0.3.13.md#compiler-kernels-on-the-same-mac) for all 20 programs, their C baselines and the build details.

### Earlier Linux comparison

Linux x86-64, Intel(R) Xeon(R) Processor @ 2.30GHz, 4 CPUs. 1 warmup and 5 timed runs, median wall time in ms; CPU time in brackets for the threaded kernels. Fire at commit `b50267b`, gcc 13.3.0, rustc 1.100.1, Zig 0.17.1, Go 1.27.5, [Blood](https://github.com/anomalyco/blood) 0.0.19, December 2026.

| kernel | Fire | C | Rust | Zig | Go | Blood | Fire / C | Fire / fastest | Rattle / Rust |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `01_sieve` | 174 | 225 | 171 | 171 | 223 | 147 | 0.78× | 1.19× | 1.14× |
| `02_nbody` | 939 | 840 | 1013 | 975 | 2575 | 646 | 1.12× | 1.45× | 0.91× |
| `03_matmul` | 48 | 39 | 39 | 57 | 83 | 37 | 1.22× | 1.29× | 0.85× |
| `04_mandelbrot` | 1093 | 983 | 978 | 984 | 1003 | 987 | 1.11× | 1.12× | 1.07× |
| `05_quicksort` | 185 | 144 | 147 | 145 | 153 | 149 | 1.28× | 1.28× | 0.99× |
| `06_sha256` | 687 | 448 | 474 | 678 | 538 | 319 | 1.53× | 2.16× | 0.98× |
| `07_hashmap` | 378 | 238 | 240 | 242 | 273 | 236 | 1.59× | 1.60× | 0.98× |
| `08_binary_trees` | 277 | 198 | 242 | 252 | 296 | 215 | 1.40× | 1.40× | 0.52× |
| `09_json_parse` | 37 | 20 | 18 | 14 | 27 | 17 | 1.84× | 2.61× | 1.02× |
| `10_dijkstra` | 193 | 146 | 184 | 154 | 203 | 143 | 1.32× | 1.35× | 0.97× |
| `11_fft` | 134 | 112 | 121 | 109 | 117 | 110 | 1.19× | 1.23× | 0.99× |
| `12_raytrace` | 26 | 18 | 18 | 16 | 22 | 18 | 1.40× | 1.58× | 0.93× |
| `13_lz77` | 68 | 60 | 63 | 61 | 82 | 64 | 1.13× | 1.13× | 0.79× |
| `14_blake3` | 208 | 159 | 170 | 180 | 458 | 152 | 1.30× | 1.37× | 1.11× |
| `15_regex_nfa` | 621 | 486 | 514 | 478 | 608 | 339 | 1.28× | 1.83× | 0.99× |
| `16_mt_mandelbrot` | 1141 (4530) | 981 (3870) | 996 (3920) | 998 (3920) | 1016 (3980) | 1015 (3950) | 1.16× | 1.16× | 1.09× |
| `17_mt_matmul` | 176 (670) | 108 (370) | 139 (490) | 133 (470) | 172 (630) | 95 (320) | 1.63× | 1.85× | 0.81× |
| `18_mt_raytrace` | 336 (1270) | 282 (1090) | 279 (1070) | 270 (1030) | 341 (1320) | 273 (1070) | 1.19× | 1.25× | 1.00× |
| `19_mt_blake3` | 118 (430) | 90 (320) | 101 (370) | 96 (360) | 252 (960) | 88 (310) | 1.31× | 1.34× | 1.15× |
| `20_mt_binary_trees` | 32 (110) | 235 (850) | 256 (950) | 8980 (35770) | 320 (1120) | 221 (810) | 0.13× | 0.14× | 0.32× |

Fire takes 1.28× as long as C in the median and 1.35× as long as the fastest language. It is the fastest in one kernel, and the furthest behind in `09_json_parse`, `06_sha256`, `17_mt_matmul` and `15_regex_nfa`. Differences under 5% mean nothing on a virtual machine.

- **`20_mt_binary_trees` does not compare the same thing.** The C program calls `malloc` for each node from four threads. The Fire port keeps a free list of its own in one block per thread, which is much less work, so it does not measure an allocator. `08_binary_trees` does the same with one thread. Leave `20_mt_binary_trees` out when you average: then Fire takes 1.28× as long as C and 1.44× as long as the fastest (geometric means).
- The Blood programs in [`blood/`](blood) are our ports too; the suite has none. The Rust, Zig and Go programs are those of the suite.
- Zig's allocator spends its time on locks in that kernel. The number was the same in a second run.
- [Rattle](https://github.com/anthropics/rattle) compiles the Rust programs. It ran on another machine (Xeon at 2.1 GHz, rustc 1.97.0, Rattle at commit `3237c149`, `-O3 --unproved`), so only its ratio to `rustc` there is given.
- `bench/check_hbench.py` checks the results of Fire and C on Linux x86-64 and, in CI, on a real ARM64 machine. The historical table above covers x86-64.

## Earlier results, kernels 01 to 05

From older compilers, other machines and two timed runs instead of five. `Round 4` and so on count the passes over the compiler at that time. The H chart of 0.0.3.6 comes from an AMD Ryzen 9 7950X.

### macOS M4 Pro (ARM64, Rounds 1–5)

Cold-process wall time, 1 warmup + 2 timed, median. `clang 21 -O3` is the paired C baseline from the same run. Round-4 Fire times are the previous pass on this VM.

| Kernel | Fire (round 4) | Fire (round 5) | C | vs C (round 5) |
|---|---:|---:|---:|---:|
| `01_sieve` | 127.8 ms | 133.6 ms | 74.1 ms | 1.80x |
| `02_nbody` | 844.5 ms | 753.7 ms | 376.3 ms | 2.00x |
| `03_matmul` | 23.0 ms | 22.4 ms | 19.5 ms | 1.15x |
| `04_mandelbrot` | 1061.8 ms | 1055.1 ms | 769.8 ms | 1.37x |
| `05_quicksort` | 201.4 ms | 203.0 ms | 97.0 ms | 2.09x |

Round-5 compiler work (not kernel matchers): scaled `LDR`/`STR` `[Xn, Xm, lsl #log2(width)]`; `*(2^a-2^b)` such as `56=64-8` as `LSL` + `SUB …, lsl`; `FMOV Dd, #imm8`; mixed-home `FMADD`/`FMSUB` into `d16..`; `FDIV` evaluates the divisor first. Round-4 work kept 8-arg tail-recursive state machines in `x19..x28` so `qs` is frame-free, d-home FMA, and stride-8 f64 axpy as four `ldr q` / `fmla.2d` / `str q` steps. Remaining gap vs clang is mostly `05_quicksort` partition/insertion vs C’s pointer Hoare loops, nbody offset rematerialization, and sieve wrap/`uxtb` on the bit-set.

### Linux x86_64 (PR #30, merged)

Host: Linux x86_64, Intel Xeon (Cloud Agent VM). Protocol: 1 warmup + 2 timed cold processes. C is `cc -O3` (`-lm` for n-body). Exact `RESULT=` parity held on all five. “Before” is the first pass on that PR; “now” is the squash that landed on `main`.

| Bench | C ms | Fire before | vs C before | Fire now | vs C now | vs 0.0.3.6 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `01_sieve` | 165.91 | 883.96 | 5.48× | 513.86 | 3.10× | 0.352× |
| `02_nbody` | 1071.61 | 11512.87 | 10.75× | 2278.49 | 2.13× | 0.105× |
| `03_matmul` | 44.30 | 1409.43 | 30.34× | 249.77 | 5.64× | 0.101× |
| `04_mandelbrot` | 1270.74 | 11824.94 | 9.31× | 2460.55 | 1.94× | 0.691× |
| `05_quicksort` | 165.80 | 1094.51 | 6.54× | 955.73 | 5.76× | 0.374× |

x64 compiler work (general, not benchmark-shaped): wrapping `bitAdd`/`bitSub`/`bitMul` in the scalar and register-loop paths (IMUL binds the destination register; the old encoding was `imul rax, rax`), ByteBuf `get`/`set`/`get64`/`set64`/`len` in register loops, XMM-resident f64, nested `if` / `||` / `Float.cmp` so early-exit loops stay frame-free, r12 ByteBuf data hoist, and inlined SSE2 `Float` add/sub/mul/div/neg/sqrt plus saturating `toI64` / `fromU64` / `cmp` / `floor`. Opcode map is shared with ARM64: 136..141 bit logic/shifts/ctz, 142 add, 143 sub, 144 mul.

### Linux results (Round 4)

Same Xeon VM and protocol as Round 3 (PR #34). C is `cc -O3`. Exact `RESULT=` parity held on all five.

| Bench | C ms | Fire R4 ms | R3 vs C | R4 vs C |
| --- | ---: | ---: | ---: | ---: |
| `01_sieve` | 159.60 | 469.06 | 3.07× | 2.94× |
| `02_nbody` | 1076.89 | 2243.56 | 2.08× | 2.08× |
| `03_matmul` | 44.49 | 62.82 | 1.95× | 1.41× |
| `04_mandelbrot` | 1290.30 | 1613.35 | 1.31× | 1.25× |
| `05_quicksort` | 164.10 | 605.06 | 3.78× | 3.69× |

Round 4 compiler (general x64 register loops only): 4-wide `f64x2` axpy, `ucomisd`+`jbe` for `Float.cmp = 2` with hoisted float literals, param-stride induction (`j+p`), skip iv-independent leading bound-exits so Hoare `scanI` probes `i >= n`, `AND`/`OR`/`XOR` imm, `BTS` for `1<<x`, and `shl`/`lea` for `*2/3/4/5/8/9`.

### Windows results (PR #31, merged)

Host: Windows AMD64, Intel Xeon (Cloud Agent VM). Protocol: 1 warmup + 2 timed cold processes. C is `zig cc -O3 -ffp-contract=off`. Exact `RESULT=` parity held on all five.

Round 2 takes Linux PR #30’s nested-`if` register loops, XMM-resident `f64` lets, and `r12` ByteBuf data-pointer hoist and runs them on Win64 (4 GP args, extra callee-saved `rsi`/`rdi`, thin `runtime/os_win.c`).

| Bench | C ms | Fire Round 1 | Fire Round 2 | vs C | vs Round 1 Fire |
| --- | ---: | ---: | ---: | ---: | ---: |
| `01_sieve` | 158.64 | 905.52 | 513.03 | 3.23× | 0.567× |
| `02_nbody` | 1084.02 | 11544.29 | 2352.39 | 2.17× | 0.204× |
| `03_matmul` | 50.59 | 1403.37 | 265.13 | 5.24× | 0.189× |
| `04_mandelbrot` | 1359.49 | 12411.88 | 2513.23 | 1.85× | 0.202× |
| `05_quicksort` | 172.86 | 1157.43 | 963.25 | 5.57× | 0.832× |

Round 1 (before merging Linux nested-`if` / XMM / `r12` hoist):

| Bench | C ms | Fire 0.0.3.6 (7950X chart) | Fire Round 1 (this VM) | vs C | vs 0.0.3.6 Fire |
| --- | ---: | ---: | ---: | ---: | ---: |
| `01_sieve` | 159.62 | 1461.67 | 905.52 | 5.67× | 0.620× |
| `02_nbody` | 1140.60 | 21642.31 | 11544.29 | 10.12× | 0.533× |
| `03_matmul` | 51.57 | 2470.94 | 1403.37 | 27.21× | 0.568× |
| `04_mandelbrot` | 1357.69 | 3558.92 | 12411.88 | 9.14× | 3.49× |
| `05_quicksort` | 171.11 | 2555.45 | 1157.43 | 6.76× | 0.453× |

Windows-only pieces: thin `Io.write` + ByteBuf shim (`runtime/os_win.c`) and Win64 ABI (4 GP argument registers, extra callee-saved `rsi`/`rdi`).
