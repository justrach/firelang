# Native regression checks

[Regression tests](../.github/workflows/regressions.yml) runs on relevant pull requests and pushes to `main` and `dropin-hillclimb`. The path filters include `bootstrap/`, `runtime/`, `firec` and `bench/miscompiled/`. Editing a regression case alone triggers the macOS checks. A manual dispatch can check another branch. New commits cancel obsolete runs on the same pull request.

## Incremental builds

[Function cache](../.github/workflows/function-cache.yml) tests the POSIX cache
helper on Linux x64. It compares edited objects with clean builds for all six
targets and Linux x64-v3, checks proof reuse and invalidation in one-shot
and resident builds, tests watch recovery, and passes the edited Windows
x64 COFF object from a resident session to the Windows runner. Windows builds the compiler from its
seed, compares a clean native object with the one from Linux, then links
and runs the cached object. The helper itself requires a POSIX host.
Manual dispatches and pushes to the function cache test branch also replay
five historical edits each to fgrep and fawk on Linux x64. They compare fresh
builds, one-shot incremental builds, and two resident sessions, one using
the compiler at `ade05c09` and one using the proposed changes. The script
checks full executable equality and reports wall time without a speed gate.

A separate Linux job runs the [compiler settings search](resident-tuning.md)
in an isolated checkout. It uses `--skip 12` to reserve a separate set of
validation edits. The `linux-compiler-search` artifact contains an
offline HTML comparison, the decisions, raw samples and a self-build
experiment. An inconclusive speed result is a normal outcome. Failed builds,
changed executables, altered proof counts and missed contract violations
fail the job. No runner settings are published to other machines.

## Linux

The x64 job installs LLVM, QEMU, the ARM64 cross compiler and its libc development headers. The [code generation jobs](../.github/workflows/codegen.yml) on x64 and ARM64 use `llvm-objdump` for the six-target SIMD test. GNU objdump on Linux may lack Mach-O support.

For the full audit, install the Lean toolchain in `lean-toolchain`, Z3 4.15.4, the native build dependencies and the reference tools in [fire-setup](../.github/actions/fire-setup/action.yml). Run the following from the repository root as a regular user.

```sh
sh bootstrap/build.sh --seed
FIRE_TOOLS_V3=0 sh examples/tools/build.sh
python3 -B bench/check_bulk.py
python3 -B bench/check_audit_policy.py --require-lean --os-targets linux
```

The full audit runs the six differential suites, proof cache, hbench, Lean and trust checks. Building the tools first makes their binary and differential checks available. Review any reported skips or inconclusive proofs. The separate proof workflow checks Lean and source policy without building the tools.

The Linux runtime job also runs `check_bulk.py`. It simulates Darwin bulk directory reads, compares `fdu` with GNU `du` and checks that deliberately broken record handling changes the result. The script checks every mutation site before deciding whether the host can run the simulator.

The [OS shim checks](../examples/tools/README.md) limit `runtime/os.c` to 400 physical lines. The combined limit for `os.c`, `os_win.c` and `os.h` is 1,104 physical lines. Each macOS and Linux target also has a limit of 400 nonblank preprocessed lines, including the shared implementation in `os.h`. The check fails if either source contributes no code. Linux checks ARM64 and x64 with glibc and musl. The macOS script checks both architectures with Xcode.

## Apple Silicon

The macOS release checks run [standalone compiler regressions](../bench/miscompiled/) in three code layouts, including [a zero-bit count that changes its own loop bound](../bench/miscompiled/bit_scan_moving.fire). The [runner](../bench/check_miscompiled.py) reports any programs it skips because they require GMP. Apple Silicon also runs [optimized and fallback comparison trees](../bench/check_threshold.py) and [floating-point rounding checks](../bench/check_float_rounding.py).

The [download smoke test](../tools/smoke_cli.py) builds and runs the zero-bit count with each installed compiler in both default and release mode. On compatible Linux x64 hosts it also checks the x64-v3 target.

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

The older names `loopBtGet` and `xlBitWord` refer to the packed-bit scan code now in `loBG`, `lBw` and `xlBW` in [loop.fire](../bootstrap/loop.fire) and [xloop.fire](../bootstrap/xloop.fire). The shared guard checks a byte index, the corresponding bit offset and the bound of the same buffer. Both branches advance by one bit. The only other update allowed is an increment of one counter on a zero bit, and that counter cannot be the loop bound. The masked popcount therefore counts exactly the selected zero bits. Loops with a second update, including an XOR of odd indices, use ordinary loop lowering. [Differential and mutation tests](../bench/check_loop_registers.py) check these restrictions on both backends.

The interval optimization formerly called `wordIntervals` uses `thFu`, `tB` and `tC` in [threshold.fire](../bootstrap/threshold.fire). It accepts ordered comparisons of one unsigned parameter with constant leaves. It checks each leading-zero bucket for at most one split, and the result must increase by one at a split. The cuts come from the program's comparisons. They are independent of any one data set, literal table or CLI.

## Runtime checks and language proposals

[`bench/check_run_time_checks.py`](../bench/check_run_time_checks.py) tests the shipping `checks` clause. To check a candidate, pass `--compiler` and the path to a native Fire compiler. The suite links and runs objects from that compiler. A crash or an inconclusive proof during random testing stops the run. Only a proof rejection counts as an ordinary negative result.

[Automatic runtime checks](https://github.com/justrach/firelang/issues/168) and [changes to language defaults](https://github.com/justrach/firelang/issues/186) remain separate proposals. A prototype test must first pass with the unmodified compiler, using the same input and target as the planted fault. The ordering test illustrates why the target matters. In the prototype at `0eb0b7d`, removing the ordering step caused an empty-input crash with macOS x86-64 code under Rosetta. The same test still passed on native ARM64. The ARM64 result gives no evidence that the test detects this fault on that target.

## Utility and release coverage

The [regression workflow](../.github/workflows/regressions.yml) runs the six reference suites on baseline Linux x64 and in a separate Linux x64-v3 job. The [download workflow](../.github/workflows/downloads.yml) exercises the packaged tools on native Linux ARM64 and macOS ARM64. The Windows smoke jobs exercise x64 and ARM64 archives. The release workflow uses the notes in `docs/releases/v<VERSION>.md` and checks that the tested commit is still the head of `main` before publishing.

The [stream editor workflow](../.github/workflows/fsed.yml) builds one Fire source for macOS ARM64, Linux x64 and Windows x64. It defaults to the macOS 15 release image. Select `macos_26` to check the newer Apple sed behavior and measure on macOS 26. After extracting the corpus, either image can wait up to 40 consecutive 30-second windows for the Mac to settle. The minimum idle percentage must reach 90 and the median must reach 95. Both commands run once. A single closing window must meet the same thresholds. The workflow verifies the xPack archive digest, compares `fsed` with GNU and Apple sed, and records a single-worker measurement only after both suites pass. Use the `fsed-macos` artifact to check host load, command arguments, corpus hashes, proof mode, imported symbols and linked libraries. Accept timings only when `idle.jsonl` ends with a successful command and `quiet_before_and_after` is true. Linux and Windows use the [Daytona runner’s offline fixtures](../tools/daytona_sed.py) without a cloud key. Windows also checks shell output, sandbox rejection and refusal of in-place edits.

For independent Linux timing, dispatch [the held-out comparison](../.github/workflows/dropin-held.yml) on `main`. It records benchmark results separately from the build and conformance jobs.

Apple Silicon measurements default to `macos-26`. Choose `release_image` to run on the same `macos-15` image as the [downloads workflow](../.github/workflows/downloads.yml). Both images use the same checks. Choose the image before launching a comparison and report its OS version with the results. Keep results from different hosts separate.

For the [Apple Silicon comparison](../.github/workflows/measure-macos.yml), select `primary_only` to compare four-worker file search and the other four tools at one worker. Select `grep_definitions_only` for a separate session covering [four recursive source lookups](../bench/dropin/README.md#optional-recursive-source-lookups) at four workers. Select `complete_only` to run both worker tables, those four source lookups and the six everyday awk programs on one Mac. All three selections accept `macos_source` to build Blood directly from its live `dev` branch with the pinned upstream compiler. This option creates local executables only. It checks Darwin signatures and records the build method in `blood.json`. The default still requires upstream release archives. All three require the same host checks, idle windows and fresh commit at launch.
