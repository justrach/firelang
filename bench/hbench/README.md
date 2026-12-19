# hbench 5-kernel suite (Fire vs C)

Pure-Fire ports of the five `hlangdev/hbench` kernels that H published against Fire 0.0.3.6, plus the original C sources. Each program prints one `RESULT=` line. Fire and the host C compiler (`clang -O3` on Darwin, `cc -O3` elsewhere, `zig cc -O3 -ffp-contract=off` on Windows) must match **byte-for-byte**. `bench/check_hbench.py` checks that parity. Every process has a per-run timeout so a hung partition cannot pin the host.

| Kernel | Workload |
|---|---|
| `01_sieve` | Odd-only bit sieve, limit 100M |
| `02_nbody` | 5-body f64 solar system, 20M steps of dt=0.01 |
| `03_matmul` | 512×512 f64 i-k-j |
| `04_mandelbrot` | 2048×2048, 256 iter, FNV-1a of the bitmap |
| `05_quicksort` | Hoare u64, 2M SplitMix64 elements, insertion cutoff 16 |

C kernels are copied from [hlangdev/hbench](https://github.com/hlangdev/hbench) (BSD-3-Clause) into `c/` (and duplicated at this directory’s top level). Fire programs live here and compile with `./fire build --release` or `./firec build --release` (`firec.cmd` on Windows).

## Run

From the checkout root, after `sh bootstrap/build.sh --seed` or `.\bootstrap\build.ps1 -Seed`:

```sh
# RESULT= parity vs the host C compiler (also used in CI)
python3 -B bench/check_hbench.py

# Cold-process wall time: 1 warmup + 2 timed passes, median
python3 -B bench/hbench/run.py
python3 -B bench/hbench/run.py --json /tmp/hbench.json
python3 -B bench/hbench/run.py --only 01_sieve --only 03_matmul
```

`run.py` builds into `.fire-build/hbench/` and prints a table. Lower is faster. Do not treat these numbers as held-out CLI drop-in results; they are microkernels for compiler/runtime hill-climbing (`AGENTS.md` rules 1, 5, 6 still apply: no benchmark-shape matchers, matched concurrency, no synthetic-only headlines).

The H chart (Linux x86_64, AMD Ryzen 9 7950X, Fire 0.0.3.6) is the published before-number, not a number from this machine. That tree had no wrapping `Bit.add`/`Bit.sub`/`Bit.mul`, no LLVM, and `Float.*` went through `runtime/float.c`. This harness records C and Fire on the host CPU.

## macOS M4 Pro (ARM64, Rounds 1–5)

Cold-process wall time, 1 warmup + 2 timed, median. `clang 21 -O3` is the paired C baseline from the same run. Round-4 Fire times are the previous pass on this VM.

| Kernel | Fire (round 4) | Fire (round 5) | C | vs C (round 5) |
|---|---:|---:|---:|---:|
| `01_sieve` | 127.8 ms | 133.6 ms | 74.1 ms | 1.80x |
| `02_nbody` | 844.5 ms | 753.7 ms | 376.3 ms | 2.00x |
| `03_matmul` | 23.0 ms | 22.4 ms | 19.5 ms | 1.15x |
| `04_mandelbrot` | 1061.8 ms | 1055.1 ms | 769.8 ms | 1.37x |
| `05_quicksort` | 201.4 ms | 203.0 ms | 97.0 ms | 2.09x |

Round-5 compiler work (not kernel matchers): scaled `LDR`/`STR` `[Xn, Xm, lsl #log2(width)]`; `*(2^a-2^b)` such as `56=64-8` as `LSL` + `SUB …, lsl`; `FMOV Dd, #imm8`; mixed-home `FMADD`/`FMSUB` into `d16..`; `FDIV` evaluates the divisor first. Round-4 work kept 8-arg tail-recursive state machines in `x19..x28` so `qs` is frame-free, d-home FMA, and stride-8 f64 axpy as four `ldr q` / `fmla.2d` / `str q` steps. Remaining gap vs clang is mostly `05_quicksort` partition/insertion vs C’s pointer Hoare loops, nbody offset rematerialization, and sieve wrap/`uxtb` on the bit-set.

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

## Linux results (Round 4)

Same Xeon VM and protocol as Round 3 (PR #34). C is `cc -O3`. Exact `RESULT=` parity held on all five.

| Bench | C ms | Fire R4 ms | R3 vs C | R4 vs C |
| --- | ---: | ---: | ---: | ---: |
| `01_sieve` | 159.60 | 469.06 | 3.07× | 2.94× |
| `02_nbody` | 1076.89 | 2243.56 | 2.08× | 2.08× |
| `03_matmul` | 44.49 | 62.82 | 1.95× | 1.41× |
| `04_mandelbrot` | 1290.30 | 1613.35 | 1.31× | 1.25× |
| `05_quicksort` | 164.10 | 605.06 | 3.78× | 3.69× |

Round 4 compiler (general x64 register loops only): 4-wide `f64x2` axpy, `ucomisd`+`jbe` for `Float.cmp = 2` with hoisted float literals, param-stride induction (`j+p`), skip iv-independent leading bound-exits so Hoare `scanI` probes `i >= n`, `AND`/`OR`/`XOR` imm, `BTS` for `1<<x`, and `shl`/`lea` for `*2/3/4/5/8/9`.

## Windows results (PR #31, merged)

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

## Windows results (Round 5)

Host: Windows AMD64, Intel Xeon (Cloud Agent VM). Protocol: 1 warmup + 2 timed cold processes. C is `zig cc -O3 -ffp-contract=off`. Exact `RESULT=` parity held on all five. “Main” is `10bf297` (Linux R6 / macOS R8 already merged) measured on this VM before the Round 5 compiler.

| Bench | C ms | Fire main ms | Fire R5 ms | vs C (R5) | vs main Fire |
| --- | ---: | ---: | ---: | ---: | ---: |
| `01_sieve` | 155.6 | 508.4 | 505.4 | 3.25× | 0.994× |
| `02_nbody` | 1050.9 | 1545.6 | 1402.9 | 1.33× | 0.908× |
| `03_matmul` | 48.9 | 181.5 | 59.8 | 1.22× | 0.329× |
| `04_mandelbrot` | 1338.0 | 1389.0 | 1395.7 | 1.04× | 1.005× |
| `05_quicksort` | 170.6 | 664.7 | 684.0 | 4.01× | 1.029× |

Round 5 compiler (general x64, not kernel matchers): MutBytes nested `set64(add(get64, mul(get64, k)))` 4-wide `f64x2` axpy with scale-1 SIB; counted-loop IV prefers a `+1` bump that appears in the header so a trip counter can coexist with byte-offset pointers; `i > K` literal is a bound-exit (not `>= K`, which is a loop header); Win64 hoist temps use `rsi`/`rdi` instead of arg `r8`/`r9`. Remaining gap vs `zig cc -O3` is mostly `05_quicksort` (8-arg Win64 stack home / partition) and sieve bit-set vs C’s word-wise mark.

## Windows results (Round 6)

Host: Windows AMD64, Intel Xeon (Cloud Agent VM). Protocol: 1 warmup + 2 timed cold processes. C is `zig cc -O3 -ffp-contract=off`. Exact `RESULT=` parity held on all five. Branched off rebased Round 5 (`2c1eff5` on `190622e`).

| Bench | C ms | Fire R5 ms | Fire R6 ms | vs C (R6) | vs R5 Fire |
| --- | ---: | ---: | ---: | ---: | ---: |
| `01_sieve` | 179.5 | 505.4 | 389.4 | 2.17× | 0.770× |
| `02_nbody` | 1069.5 | 1402.9 | 1390.6 | 1.30× | 0.991× |
| `03_matmul` | 47.6 | 59.8 | 59.8 | 1.25× | 1.000× |
| `04_mandelbrot` | 1417.0 | 1395.7 | 1394.4 | 0.98× | 0.999× |
| `05_quicksort` | 165.9 | 684.0 | 653.9 | 3.94× | 0.956× |

Round 6 compiler (general x64, not kernel matchers): non-leaf `if` expressions in register loops (5-arg sieve `tally` now frame-free); skip the dead `shr-by-3` let when BTS already uses the bit index; fall-through self-tail hops rewind a `jmp +0`; saturating `if x=0 then 0 else x-1` as TEST+CMOVZ; `i > (len-8)/8` compares against `len>>3`; `shr(x,3) >= byteLen` as `x >= len<<3`. `05_quicksort` is still a framed 8-arg Win64 state machine (4 GP args + stack home); that remains the main gap vs C.

## Windows results (Round 7)

Host: Windows AMD64, Intel Xeon (Cloud Agent VM). Protocol: 1 warmup + 2 timed cold processes. C is `zig cc -O3 -ffp-contract=off`. Exact `RESULT=` parity held on all five. Branched off rebased Round 6 (`c7a80db` on `43a60c7`).

| Bench | C ms | Fire R6 ms | Fire R7 ms | vs C (R7) | vs R6 Fire |
| --- | ---: | ---: | ---: | ---: | ---: |
| `01_sieve` | 152.7 | 389.4 | 354.7 | 2.32× | 0.911× |
| `02_nbody` | 1051.9 | 1390.6 | 1377.3 | 1.31× | 0.990× |
| `03_matmul` | 48.2 | 59.8 | 59.1 | 1.22× | 0.988× |
| `04_mandelbrot` | 1305.9 | 1394.4 | 1385.1 | 1.06× | 0.993× |
| `05_quicksort` | 168.3 | 653.9 | 644.2 | 3.83× | 0.985× |

Round 7 compiler (general x64, not kernel matchers): wrapping `let n := x+y; if n < x` uses the ADD’s CF (`jc`) instead of a second CMP; skip a `shr-by-3` let when the next let is a BTS set **or** a BT bit-test `if`. `05_quicksort` now writes `p * 8` at the `get64`/`set64` site (same scale-8 SIB the register loop already has) instead of materializing offset lets. `qs` itself is still a framed 8-arg Win64 state machine (4 GP args + `r10`/`r11` homes for args 6–7 leave only `rbx`/`rbp`/`rax` as temps).

Windows-only pieces: thin `Io.write` + ByteBuf shim (`runtime/os_win.c`) and Win64 ABI (4 GP argument registers, extra callee-saved `rsi`/`rdi`).
