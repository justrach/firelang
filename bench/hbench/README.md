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
