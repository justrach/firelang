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

Cold-process wall time, 1 warmup + 2 timed, median. `clang 21 -O3` is the paired C baseline from the same run. Round-2 Fire times are the previous pass on this VM.

| Kernel | Fire (round 2) | Fire (now) | C | vs C (now) |
|---|---:|---:|---:|---:|
| `01_sieve` | 135.6 ms | 125.4 ms | 74.8 ms | 1.68x |
| `02_nbody` | 1309.4 ms | 917.0 ms | 377.5 ms | 2.43x |
| `03_matmul` | 72.1 ms | 30.7 ms | 17.5 ms | 1.75x |
| `04_mandelbrot` | 3032.6 ms | 1528.3 ms | 762.9 ms | 2.00x |
| `05_quicksort` | 342.7 ms | 337.2 ms | 96.6 ms | 3.49x |

Round-3 compiler work (not kernel matchers): Float-only `u64` params and `Float` lets live in caller-saved `d16..d31` so trees use `fmul d0, d16, d16` / `fmadd` from homes instead of GPR↔FPR shuttles; a general stride-8 f64 axpy (`dst[i] += scale * src[i]`) emits `ldr q` / `fmla.2d` / `str q` with a scalar tail; 8-arg loops pin slice data in saved `x19`/`x20` when the self-call forwards that argument in the same slot. Inner `03_matmul` is now `fmla.2d v0, v1, v16[0]` over pairs of f64 lanes. Merged `main`'s deferred literals, `bitAnd` immediates, folded byte offsets, and read-only `Bytes` pointer hoist (WAVE3D). Remaining gap vs clang is mostly `05_quicksort` still taking the framed backend, plus sieve bit-set overhead.
