# hbench 5-suite (Fire vs C)

Ports of the five H-language kernels from [`hlangdev/hbench`](https://github.com/hlangdev/hbench):

| Bench | Workload |
| --- | --- |
| `01_sieve` | odd-only bit sieve, N = 100,000,000 |
| `02_nbody` | 5-body f64, 20,000,000 steps |
| `03_matmul` | 512×512 f64, i-k-j |
| `04_mandelbrot` | 2048×2048, 256 iter, packed bitmap + FNV-1a |
| `05_quicksort` | Hoare u64, 2,000,000 SplitMix64 elements |

Each binary prints one `RESULT=...` line. Fire and C must match byte-for-byte. `bench/check_hbench.py` checks that parity. Every process has a per-run timeout so a hung partition cannot pin the host.

## Run

From the repository root, after `./bootstrap/build.sh --seed` or `.\bootstrap\build.ps1 -Seed`:

```sh
python bench/hbench/run.py
python bench/check_hbench.py
python bench/hbench/run.py --json hbench.json
python bench/hbench/run.py --only 01_sieve --only 03_matmul
```

Protocol: **1 warmup process + 2 timed processes**, cold-process wall time (same as the H chart against Fire 0.0.3.6). Fire is `firec build --release`. C is `zig cc -O3` on Windows or `cc -O3` (`-lm` for n-body) on Unix.

The H chart (Linux x86_64, AMD Ryzen 9 7950X, Fire 0.0.3.6) is the published before-number. That tree had no wrapping `Bit.add`/`Bit.mul`, no LLVM, and `Float.*` went through `runtime/float.c`.

## Linux results (PR #30)

Host: Linux x86_64, Intel Xeon (Cloud Agent VM). Protocol: 1 warmup + 2 timed cold processes. C is `cc -O3` (`-lm` for n-body). Exact `RESULT=` parity held on all five.

| Bench | C ms | Fire 0.0.3.6 (7950X chart) | Fire now (this VM) | vs C | vs 0.0.3.6 Fire |
| --- | ---: | ---: | ---: | ---: | ---: |
| `01_sieve` | 161.25 | 1461.67 | 883.96 | 5.48× | 0.605× |
| `02_nbody` | 1070.51 | 21642.31 | 11512.87 | 10.75× | 0.532× |
| `03_matmul` | 46.45 | 2470.94 | 1409.43 | 30.34× | 0.570× |
| `04_mandelbrot` | 1270.03 | 3558.92 | 11824.94 | 9.31× | 3.32× |
| `05_quicksort` | 167.37 | 2555.45 | 1094.51 | 6.54× | 0.428× |

Mandelbrot is slower than the 7950X chart in wall ms because this VM’s C baseline is also ~1.7× slower than the chart’s gcc -O3; the ratio vs C is the comparable number.

Compiler changes behind the speedups (general, not benchmark-shaped): wrapping `bitAdd`/`bitMul` in the x64 scalar path (the old encoding was `imul rax, rax`), ByteBuf `get`/`set`/`get64`/`set64`/`len` in register loops, nested-`if` register loops, XMM-resident `f64` lets, `r12` ByteBuf data-pointer hoist, and inlined SSE2 `Float` add/sub/mul/div/neg/sqrt plus saturating `toI64` / `fromU64` / `cmp` / `floor`.

## Linux results (Round 4)

Same Xeon VM and protocol as Round 3 (PR #34). C is `cc -O3`. Exact `RESULT=` parity held on all five.

| Bench | C ms | Fire R4 ms | R3 vs C | R4 vs C |
| --- | ---: | ---: | ---: | ---: |
| `01_sieve` | 159.60 | 469.06 | 3.07× | 2.94× |
| `02_nbody` | 1076.89 | 2243.56 | 2.08× | 2.08× |
| `03_matmul` | 44.49 | 62.82 | 1.95× | 1.41× |
| `04_mandelbrot` | 1290.30 | 1613.35 | 1.31× | 1.25× |
| `05_quicksort` | 164.10 | 605.06 | 3.78× | 3.69× |

Round 4 compiler (general x64 register loops only): 4-wide `f64x2` axpy, `ucomisd`+`jbe` for `Float.cmp = 2` with hoisted float literals, param-stride induction (`j+p`), skip iv-independent leading bound-exits so Hoare `scanI` probes `i >= n`, `AND`/`OR`/`XOR` imm, `BTS` for `1<<x`, and `shl`/`lea` for `*2/3/4/5/8/9`. Stage 2 = stage 3, compiler 499,610 B / 512 KiB.

## Windows results (this tree)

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
