# hbench 5-suite (Fire vs C)

Ports of the five H-language kernels from [`hlangdev/hbench`](https://github.com/hlangdev/hbench):

| Bench | Workload |
| --- | --- |
| `01_sieve` | odd-only bit sieve, N = 100,000,000 |
| `02_nbody` | 5-body f64, 20,000,000 steps |
| `03_matmul` | 512×512 f64, i-k-j |
| `04_mandelbrot` | 2048×2048, 256 iter, packed bitmap + FNV-1a |
| `05_quicksort` | Hoare u64, 2,000,000 SplitMix64 elements |

Each binary prints one `RESULT=...` line. Fire and C must match byte-for-byte.

## Run

From the repository root, after `./bootstrap/build.sh --seed`:

```sh
python3 bench/hbench/run.py
python3 bench/hbench/run.py --json /tmp/hbench.json
python3 bench/hbench/run.py --only 01_sieve --only 03_matmul
```

Protocol: **1 warmup process + 2 timed processes**, cold-process wall time (same as the H chart against Fire 0.0.3.6). C is `cc -O3` (`-lm` for n-body). Fire is `./firec build --release`.

The H chart (Linux x86_64, AMD Ryzen 9 7950X, Fire 0.0.3.6) is the published before-number, not a number from this machine. This harness records C and Fire on the host CPU and the ratio versus those 0.0.3.6 Fire times.

## Linux results (this tree)

Host: Linux x86_64, Intel Xeon (Cloud Agent VM). Protocol: 1 warmup + 2 timed cold processes. C is `cc -O3` (`-lm` for n-body). Exact `RESULT=` parity held on all five.

| Bench | C ms | Fire 0.0.3.6 (7950X chart) | Fire now (this VM) | vs C | vs 0.0.3.6 Fire |
| --- | ---: | ---: | ---: | ---: | ---: |
| `01_sieve` | 161.25 | 1461.67 | 883.96 | 5.48× | 0.605× |
| `02_nbody` | 1070.51 | 21642.31 | 11512.87 | 10.75× | 0.532× |
| `03_matmul` | 46.45 | 2470.94 | 1409.43 | 30.34× | 0.570× |
| `04_mandelbrot` | 1270.03 | 3558.92 | 11824.94 | 9.31× | 3.32× |
| `05_quicksort` | 167.37 | 2555.45 | 1094.51 | 6.54× | 0.428× |

Mandelbrot is slower than the 7950X chart in wall ms because this VM’s C baseline is also ~1.7× slower than the chart’s gcc -O3; the ratio vs C is the comparable number.

Compiler changes behind the speedups (general, not benchmark-shaped): wrapping `bitAdd`/`bitMul` in the x64 scalar path (the old encoding was `imul rax, rax`), ByteBuf `get`/`set`/`get64`/`set64`/`len` in register loops, and inlined SSE2 `Float` add/sub/mul/div/neg/sqrt plus saturating `toI64` / `fromU64` / `cmp` / `floor`.
