# hbench 5-kernel suite (Fire vs C)

Pure-Fire ports of the five `hlangdev/hbench` kernels that H published against Fire 0.0.3.6, plus the original C sources. Each program prints one `RESULT=` line. Fire and the host C compiler (`clang -O3` on Darwin, `cc -O3` elsewhere) must match **byte-for-byte**.

| Kernel | Workload |
|---|---|
| `01_sieve` | Odd-only bit sieve, limit 100M |
| `02_nbody` | 5-body f64 solar system, 20M steps of dt=0.01 |
| `03_matmul` | 512×512 f64 i-k-j |
| `04_mandelbrot` | 2048×2048, 256 iter, FNV-1a of the bitmap |
| `05_quicksort` | Hoare u64, 2M SplitMix64 elements, insertion cutoff 16 |

C kernels are copied from [hlangdev/hbench](https://github.com/hlangdev/hbench) (BSD-3-Clause) into `c/` (and duplicated at this directory’s top level). Fire programs live here and compile with `./fire build --release` or `./firec build --release`.

## Run

From the checkout root, after `sh bootstrap/build.sh --seed`:

```sh
# RESULT= parity vs the host C compiler (also used in CI)
python3 -B bench/check_hbench.py

# Cold-process wall time: 1 warmup + 2 timed passes, median
python3 -B bench/hbench/run.py
python3 -B bench/hbench/run.py --json /tmp/hbench.json
python3 -B bench/hbench/run.py --only 01_sieve --only 03_matmul
```

`run.py` builds into `.fire-build/hbench/` and prints a table. Lower is faster. Do not treat these numbers as held-out CLI drop-in results; they are microkernels for compiler/runtime hill-climbing (`AGENTS.md` rules 1, 5, 6 still apply: no benchmark-shape matchers, matched concurrency, no synthetic-only headlines).

The H chart (Linux x86_64, AMD Ryzen 9 7950X, Fire 0.0.3.6) is the published before-number, not a number from this machine. This harness records C and Fire on the host CPU.

## macOS M4 Pro (ARM64, this PR)

Cold-process wall time, 1 warmup + 2 timed, median. `clang 21 -O3` is the paired C baseline from the same run. Round-3 Fire times are the previous pass on this VM.

| Kernel | Fire (round 3) | Fire (now) | C | vs C (now) |
|---|---:|---:|---:|---:|
| `01_sieve` | 125.4 ms | 127.8 ms | 75.9 ms | 1.68x |
| `02_nbody` | 917.0 ms | 844.5 ms | 374.4 ms | 2.26x |
| `03_matmul` | 30.7 ms | 23.0 ms | 17.6 ms | 1.31x |
| `04_mandelbrot` | 1528.3 ms | 1061.8 ms | 759.3 ms | 1.40x |
| `05_quicksort` | 337.2 ms | 201.4 ms | 94.5 ms | 2.13x |

Round-4 compiler work (not kernel matchers): 8-arg tail-recursive state machines save `x19..x28` once and allocate temps there so `qs` is frame-free with pinned `MutBytes` data in `x19`/`x20`; float lets write `fmul d20, d16, d16` / `fmadd d23, …` into d-homes (no d0 shuttle) and `Float.cmp(x, k) = 2` is `fcmp` + `b.gt`; the general stride-8 f64 axpy emits four `ldr q` / `fmla.2d` / `str q` steps per trip. Remaining gap vs clang is mostly `05_quicksort` partition/insertion vs C’s pointer Hoare loops, nbody offset rematerialization, and sieve wrap/`uxtb` on the bit-set.

## Linux x86_64 (PR #30, merged)

Host: Linux x86_64, Intel Xeon (Cloud Agent VM). Protocol: 1 warmup + 2 timed cold processes. C is `cc -O3` (`-lm` for n-body). Exact `RESULT=` parity held on all five. “Before” is the first pass on that PR; “now” is the squash that landed on `main`.

| Bench | C ms | Fire before | vs C before | Fire now | vs C now | vs 0.0.3.6 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `01_sieve` | 165.91 | 883.96 | 5.48× | 513.86 | 3.10× | 0.352× |
| `02_nbody` | 1071.61 | 11512.87 | 10.75× | 2278.49 | 2.13× | 0.105× |
| `03_matmul` | 44.30 | 1409.43 | 30.34× | 249.77 | 5.64× | 0.101× |
| `04_mandelbrot` | 1270.74 | 11824.94 | 9.31× | 2460.55 | 1.94× | 0.691× |
| `05_quicksort` | 165.80 | 1094.51 | 6.54× | 955.73 | 5.76× | 0.374× |

x64 compiler work (general, not benchmark-shaped): wrapping `bitAdd`/`bitSub`/`bitMul` in the scalar and register-loop paths (IMUL binds the destination register; the old encoding was `imul rax, rax`), ByteBuf `get`/`set`/`get64`/`set64`/`len` in register loops, XMM-resident f64, nested `if` / `||` / `Float.cmp` so early-exit loops stay frame-free, r12 ByteBuf data hoist, and inlined SSE2 `Float` add/sub/mul/div/neg/sqrt plus saturating `toI64` / `fromU64` / `cmp` / `floor`. Opcode map is shared with ARM64: 136..141 bit logic/shifts/ctz, 142 add, 143 sub, 144 mul.
