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

Cold-process wall time, 1 warmup + 2 timed, median. `clang 21 -O3` is the paired C baseline from the same run. Round-1 Fire times are the previous pass on this VM.

| Kernel | Fire (round 1) | Fire (now) | C | vs C (now) |
|---|---:|---:|---:|---:|
| `01_sieve` | 148.8 ms | 135.6 ms | 77.0 ms | 1.76x |
| `02_nbody` | 1758.4 ms | 1309.4 ms | 389.1 ms | 3.37x |
| `03_matmul` | 146.2 ms | 72.1 ms | 19.5 ms | 3.69x |
| `04_mandelbrot` | 3026.4 ms | 3032.6 ms | 788.7 ms | 3.84x |
| `05_quicksort` | 329.4 ms | 342.7 ms | 97.9 ms | 3.50x |

General compiler work behind the matmul/nbody/sieve drops (not kernel matchers): wrapping `Bit.add`/`Bit.sub` as in-place ADD/SUB immediate, SIMD `ldr`/`str` `d` for `byteGet64`/`byteSet64` of `Float` trees, unused-argument-register slice data-pointer pins, `requires`-based loop-invariant `byteLen` checks, and `x*x` / `x+x` in one d-register. Inner `03_matmul` is now `fmadd` + `ldr d`/`str d` with `add #8` bumps. Remaining gap vs clang is still scalar vs `fmla.2d` plus GPR↔FP shuffling on mandelbrot/nbody.
