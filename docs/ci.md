# Native regression checks

[Regression tests](../.github/workflows/regressions.yml) runs on relevant pull requests and pushes to `main` and `dropin-hillclimb`. The path filters include `bootstrap/`, `runtime/` and `firec`. A manual dispatch can check another branch. New commits cancel obsolete runs on the same pull request.

## Linux

The x64 job installs LLVM, QEMU, the ARM64 cross compiler and its libc development headers. The [code generation jobs](../.github/workflows/codegen.yml) on x64 and ARM64 use `llvm-objdump` for the six-target SIMD test. GNU objdump on Linux may lack Mach-O support.

For the full audit, install the Lean toolchain in `lean-toolchain`, Z3 4.15.4, the native build dependencies and the reference tools in [fire-setup](../.github/actions/fire-setup/action.yml). Run the following from the repository root as a regular user.

```sh
sh bootstrap/build.sh --seed
FIRE_TOOLS_V3=0 sh examples/tools/build.sh
python3 -B bench/check_audit_policy.py --require-lean
```

The full audit runs the five differential suites, proof cache, hbench, Lean and trust checks. Building the tools first makes their binary and differential checks available. Review any reported skips or inconclusive proofs. The separate proof workflow checks Lean and source policy without building the tools.

## Apple Silicon

The pull request job uses macOS 26 and checks the installed SDK before compiling all Metal services with and without the build cache. The [macOS script](../bench/macos_checks.sh) is shared with release packaging. After the seed build, reproduce the checks with the following commands.

```sh
python3 -B bench/metal_ci.py
sh bench/macos_checks.sh
sh examples/tools/build.sh
python3 -B bench/check_compiled_security.py --tools-dir .fire-build/tools
```

The Metal include tests and compilation run even without a GPU. The device probe checks for a Metal 4 queue independently of the Fire runtime. A runner with that queue runs the primitives and FP4 probe. The acceleration and residency tests need ray tracing. Missing capabilities are reported.

A fallback result of 142 covers MSL 4.0 only. On Apple10 hardware with macOS 27 and SDK 27 or newer, `python3 -B bench/metal_ci.py --require-apple10` requires 42 from the native FP4 computation and 142 with the MSL 4.0 override. This command fails on machines without the required hardware or software. Hosted macOS 26 checks alone cannot establish Apple10 coverage.

## Windows

The Linux job uses Zig to cross-build the checked Fire runtime cases and the two Windows utility kits once. Windows x64 and ARM64 runners execute the programs natively. `check_os_fire.py --run-windows DIR` covers command-line arguments and status, the monotonic clock, float formatting, file I/O, worker synchronization and the R5 and R7 buffer cases. The directory must come from `check_os_fire.py --build-windows DIR` on the POSIX builder. POSIX shell and permission cases and the compiler's axiom reports run on their native builders. `check_os_win.py` separately tests mapping and buffer handling on Linux and Windows.

## Compiler review notes

ARM64 and x64 round each binary64 multiplication before adding. Contracting those steps into one fused instruction could change the last digit. See [the float implementation](native-cli-runtime.md) and [the rounding model](../proofs/FloatRound.lean).

The older names `loopBtGet` and `xlBitWord` refer to the packed-bit scan code now in `loBG`, `lBw` and `xlBW` in [loop.fire](../bootstrap/loop.fire) and [xloop.fire](../bootstrap/xloop.fire). The shared guard checks a byte index, the corresponding bit offset and the bound of the same buffer. The scan also recognizes a count and an optional XOR of odd indices. This last shape is unusually specific. Keep changes to these recognizers subject to the generality rule in [AGENTS.md](../AGENTS.md). A differential test alone cannot establish generality.

The interval optimization formerly called `wordIntervals` uses `thFu`, `tB` and `tC` in [threshold.fire](../bootstrap/threshold.fire). It accepts ordered comparisons of one unsigned parameter with constant leaves. It checks each leading-zero bucket for at most one split, and the result must increase by one at a split. The cuts come from the program's comparisons. They are independent of any one data set, literal table or CLI.

## Utility and release coverage

The [regression workflow](../.github/workflows/regressions.yml) runs the five reference suites on baseline Linux x64 and in a separate Linux x64-v3 job. The [download workflow](../.github/workflows/downloads.yml) exercises the packaged tools on native Linux ARM64 and macOS ARM64. The Windows smoke jobs exercise x64 and ARM64 archives. The release workflow uses the notes in `docs/releases/v<VERSION>.md` and checks that the tested commit is still the head of `main` before publishing.

For independent Linux timing, dispatch [the held-out comparison](../.github/workflows/dropin-held.yml) on `main`. It records benchmark results separately from the build and conformance jobs.
