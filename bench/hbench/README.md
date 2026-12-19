# hbench 5-kernel suite (Fire vs C)

Pure-Fire ports of the five `hlangdev/hbench` kernels that H published against Fire 0.0.3.6, plus the original C sources. Each program prints one `RESULT=` line. Fire and `clang -O3` must match **byte-for-byte**.

| Kernel | Workload |
|---|---|
| `01_sieve` | Odd-only bit sieve, limit 100M |
| `02_nbody` | 5-body f64 solar system, 20M steps of dt=0.01 |
| `03_matmul` | 512×512 f64 i-k-j |
| `04_mandelbrot` | 2048×2048, 256 iter, FNV-1a of the bitmap |
| `05_quicksort` | Hoare u64, 2M SplitMix64 elements, insertion cutoff 16 |

C kernels are copied from [hlangdev/hbench](https://github.com/hlangdev/hbench) (BSD-3-Clause). Fire programs live in this directory and compile with `./fire build --release`.

## Run

From the checkout root, after `sh bootstrap/build.sh --seed` (or an installed `./fire`):

```sh
# RESULT= parity vs clang -O3 (also used in CI)
python3 -B bench/check_hbench.py

# Cold-process wall time: 1 warmup + 2 timed passes, median
python3 -B bench/hbench/run.py
```

`run.py` builds into `.fire-build/hbench/` and prints a markdown table. Lower is faster. Do not treat these numbers as held-out CLI drop-in results; they are microkernels for compiler/runtime hill-climbing (`AGENTS.md` rules 1, 5, 6 still apply: no benchmark-shape matchers, matched concurrency, no synthetic-only headlines).

## macOS M4 Pro (this PR)

Cold-process wall time, 1 warmup + 2 timed, median. `clang 21 -O3` is the paired C baseline from the same run. Round-3 Fire times are the previous pass on this VM.

| Kernel | Fire (round 3) | Fire (now) | C | vs C (now) |
|---|---:|---:|---:|---:|
| `01_sieve` | 125.4 ms | 127.8 ms | 75.9 ms | 1.68x |
| `02_nbody` | 917.0 ms | 844.5 ms | 374.4 ms | 2.26x |
| `03_matmul` | 30.7 ms | 23.0 ms | 17.6 ms | 1.31x |
| `04_mandelbrot` | 1528.3 ms | 1061.8 ms | 759.3 ms | 1.40x |
| `05_quicksort` | 337.2 ms | 201.4 ms | 94.5 ms | 2.13x |

Round-4 compiler work (not kernel matchers): 8-arg tail-recursive state machines save `x19..x28` once and allocate temps there so `qs` is frame-free with pinned `MutBytes` data in `x19`/`x20`; float lets write `fmul d20, d16, d16` / `fmadd d23, …` into d-homes (no d0 shuttle) and `Float.cmp(x, k) = 2` is `fcmp` + `b.gt`; the general stride-8 f64 axpy emits four `ldr q` / `fmla.2d` / `str q` steps per trip. Remaining gap vs clang is mostly `05_quicksort` partition/insertion vs C’s pointer Hoare loops, nbody offset rematerialization, and sieve wrap/`uxtb` on the bit-set.
