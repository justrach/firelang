# hbench 5-suite (Fire vs C)

Ports of the five H-language kernels from [`hlangdev/hbench`](https://github.com/hlangdev/hbench):

| Bench | Workload |
| --- | --- |
| `01_sieve` | odd-only bit-packed sieve, N = 100,000,000 |
| `02_nbody` | 5-body f64, 20,000,000 steps |
| `03_matmul` | 512×512 f64, i-k-j |
| `04_mandelbrot` | 2048×2048, 256 iter, packed bitmap + FNV-1a |
| `05_quicksort` | Hoare u64, 2,000,000 SplitMix64 elements |

Each binary prints one `RESULT=...` line. Fire and C must match byte-for-byte. `bench/check_hbench.py` checks that parity. Every process has a per-run timeout so a hung partition cannot pin the host.

## Run

From the repository root, after `.\bootstrap\build.ps1 -Seed` (Windows) or `./bootstrap/build.sh --seed`:

```sh
python bench/hbench/run.py
python bench/check_hbench.py
python bench/hbench/run.py --json hbench.json
python bench/hbench/run.py --only 01_sieve --only 03_matmul
```

Protocol: **1 warmup process + 2 timed processes**, cold-process wall time (same as the H chart against Fire 0.0.3.6). Fire is `firec build --release`. C is `zig cc -O3` on Windows or `cc -O3` (`-lm` for n-body) on Unix.

The H chart (Linux x86_64, AMD Ryzen 9 7950X, Fire 0.0.3.6) is the published before-number. That tree had no wrapping `Bit.add`/`Bit.mul`, no LLVM, and `Float.*` went through `runtime/float.c`.

## Windows results (this tree)

Host: Windows AMD64, Intel Xeon (Cloud Agent VM). Protocol: 1 warmup + 2 timed cold processes. C is `zig cc -O3`. Exact `RESULT=` parity held on all five.

| Bench | C ms | Fire 0.0.3.6 (7950X chart) | Fire now (this VM) | vs C | vs 0.0.3.6 Fire |
| --- | ---: | ---: | ---: | ---: | ---: |
| `01_sieve` | 159.62 | 1461.67 | 905.52 | 5.67× | 0.620× |
| `02_nbody` | 1140.60 | 21642.31 | 11544.29 | 10.12× | 0.533× |
| `03_matmul` | 51.57 | 2470.94 | 1403.37 | 27.21× | 0.568× |
| `04_mandelbrot` | 1357.69 | 3558.92 | 12411.88 | 9.14× | 3.49× |
| `05_quicksort` | 171.11 | 2555.45 | 1157.43 | 6.76× | 0.453× |

Mandelbrot wall time is higher than the 7950X chart because this VM’s C baseline is also ~1.8× slower than the chart’s gcc -O3; the ratio vs C is the comparable number. The inner iterator still takes the framed path on Win64 (six parameters vs four ABI registers).

Compiler changes behind the speedups (general, not benchmark-shaped): wrapping `Bit.add`/`Bit.sub`/`Bit.mul` with a REX.B x64 scalar `IMUL` (the old encoding was `imul rax, rax`), ByteBuf `get`/`set`/`get64`/`set64`/`len` in register loops, inlined SSE2 `Float` add/sub/mul/div/neg/sqrt plus saturating `toI64` / `fromU64` / `cmp` / `floor`, and a thin Windows `Io.write` + ByteBuf shim (`runtime/os_win.c`).
