<a id="fire"></a>
<p align="center">
  <a href="https://firelang.si"><img src="docs/assets/fire.png" width="100%" alt="Fire. A programming language for AI agents."></a>
</p>

<p align="center">
  <a href="https://firelang.si/#examples"><strong>Try Fire</strong></a> &nbsp; · &nbsp;
  <a href="https://firelang.si/blog/manifesto">Manifesto</a> &nbsp; · &nbsp;
  <a href="#build-from-a-checkout">Quickstart</a> &nbsp; · &nbsp;
  <a href="#fire-code">Fire Code</a> &nbsp; · &nbsp;
  <a href="https://firelang.si/packages">Packages</a> &nbsp; · &nbsp;
  <a href="https://firelang.si/skill.md">Agent guide</a>
</p>

## What if we could use natural selection to build a programming language?

**Fire is a programming language for AI agents, built to evolve with them.** You write down what a program must do. Agents try different ways to do it. Fire checks each candidate against that promise. The winners become the starting point for the next generation.

Who decides what counts as a win? For a teacher running a reading app on old phones, it might be getting through a school day on one charge. We want her test to shape the compiler just as much as a benchmark written by a computer scientist.

[Read A Darwinian language](https://firelang.si/blog/manifesto) and try switching off the sparks. You’ll see how a program can pass a check and still miss the point.

## One function, one promise

Take a [circular buffer](examples/ring.fire) with eight slots. After slot seven, the next slot must be zero. What if the buffer has a million slots?

```fire
def next(i: u64, n: u64) : u64
  requires i < n
  ensures result < n
:= (i + 1) % n

theorem wraps(n: u64) :
  n > 0 → next(n - 1, n) = 0 := by decide

theorem advances(i: u64, n: u64) :
  i < n → i + 1 < n → next(i, n) = i + 1 := by decide

#eval next(6, 8)
#eval next(7, 8)
```

Fire uses Z3 to check the contract. The examples return `7` and `0`. The two theorems cover **every valid cursor position**. `wraps` checks the last slot; `advances` checks every earlier slot. Fire rejects both `i + 1` (out of bounds at the end) and `0` (no forward progress).

The compiler can use the same reasoning to remove the division. Since `i + 1` can never exceed `n`, a comparison and a reset are enough.

[Run the example in your browser](https://firelang.si/#examples) · [See the compiler](bootstrap/) · [Get the editor extension](editor/README.md)

### Check a theorem with both Z3 and Lean

`check` and `build` are unchanged. The optional `verify` command uses the portable scalar checker, the `z3` executable and Lean 4 (`lean-toolchain` pins the tested version for elan). From this checkout, with a fresh output prefix:

```sh
./fire verify examples/ring.fire -o ring-proof
lean ring-proof.lean          # independent replay and axiom audit with stock Lean 4
z3 -smt2 ring-proof.smt2      # expect sat for witnesses, unsat for negated goals
./fire verify proofs/Extract.lean --trust-lean  # trusted native code, not an SMT check
```

Z3 looks for counterexamples and supplies concrete witnesses for `requires`; [Fire's Lean tactics](proofs/Replay.lean) reconstruct proofs of the same obligations without accepting a solver verdict as an axiom. Lean checks every generated theorem’s dependencies, including witness proofs, before Fire reports success. `-o` is optional. Its two standalone files include source line numbers; neither is overwritten. If Lean automation fails, the command fails and leaves the exported goals for manual proof. A false Fire goal stops at Z3 with a counterexample when available. Fire `#eval` expressions are checked, not executed.

By default, an inconclusive Z3 result fails a required goal. `./fire verify FILE.fire --lean-fallback` can defer a Z3 `unknown` to Lean. The summary separates Lean-only goals from dual proofs. It never overrides a counterexample, inconsistent requirements, a missing witness, a failed process or a Lean error. This does not enable native compilation of a program rejected by `fire check`.

Dual verification covers the portable `u64`, `bool` and `nat` fragment, including contracts, short-circuit guards and eligible modulo rewrites. Not every true statement is automated. Native-only arrays, owners, maps and trusted system code are outside this mode. For induction, dependent types or custom tactics, `--trust-lean` sends a `.lean` file directly to Lean in the current project environment (use `lake env` when needed). This is not a translation of arbitrary Lean to SMT. Only run trusted Lean files; see [the trust boundary](SECURITY.md#optional-dual-verification).

## How Fire evolves

Two agents worked on the same [compiler challenge](tools/climb.md) in separate checkouts on one Apple Silicon Mac. The first shared a small recipe in a draft pull request. The second reproduced it and started the next search **before either change merged**.

| Generation | What changed | ARM64 instructions across two functions |
| :-- | :-- | --: |
| Original | Compile the two programs | 34 |
| First agent | Select a smaller instruction sequence | 21 |
| Second agent | Start from the first agent’s recipe | **9** |

Each compiler passed 352 checks. GitHub independently replayed both proposals. People decide what gets merged. This trial measured code size. [Inspect the results](dist/in-this-town/Fire-GitHub-Climbs.json) or [run a round](tools/climb.md#try-one-round).

### Can the same source run faster?

We lost these three runtime tests on the first try. We changed the compiler, kept the programs the same and ran them again on an Apple M4 Pro.

| Workload | Fire before | Fire after | Comparison in the rematch | Speed ratio |
| :-- | --: | --: | --: | --: |
| Integer square root | 5.37 ns | **1.19 ns** | Rust 3.98 ns | **3.34×** |
| Integer log10 | 2.06 ns | **0.92 ns** | Rust 1.84 ns | **1.99×** |
| Edit distance, 2,556 pairs | 6.94 ms | **5.29 ms** | Tuned Zig SIMD 6.24 ms | **1.18×** |

These historical medians use predictable integer inputs (time per call) and one edit-distance batch. The ARM64 backend recognizes a bounded Newton iteration, ordered threshold trees and a specific grid recurrence. The ratios describe those optimized paths, not general language performance. [Original methods and raw results](dist/in-this-town/benchmarks/Results.md) · [Repeat with mixed magnitudes and equivalent spellings](bench/upstream_int/README.md#mixed-inputs-and-equivalent-spellings).

**Linux x86-64:** In the [paired Fire, Mojo and Rust benchmark](bench/mojo/README.md#register-loops-on-linux-x86-64), register loops made scalar edit distance **6.8–7.2× faster than Fire v0.1.0**. Fire beat Mojo’s scalar port on both word lists; Mojo still led on SIMD. To compare against v0.1.0 on one CPU, enable `compare_release` in the [benchmark workflow](https://github.com/justrach/firelang/actions/workflows/mojo.yml).

**Build times** matter when an agent makes hundreds of edits. Changing one of 32 functions took a median of **64.51 ms** to rebuild in Fire, **96.99 ms** with Rust via Cargo and **1,051.02 ms** with Zig. That’s 30 warm development rebuilds per tool on the same Mac. The build profiles differ. [Inspect all 30 samples](film/art/fire-rebuilds.txt) · [Run the benchmark](bench/builds.py)

## Downloads

[Release assets](https://github.com/justrach/firelang/releases) · [Build downloads](https://github.com/justrach/firelang/actions/workflows/downloads.yml)

For the **`fire` CLI**, download `fire-0.0.3.12-<os>-<arch>` for macOS, Linux or Windows on x64 or ARM64. Verify `SHA256SUMS`, extract the archive including `.fire-build`, then add its directory to `PATH` or use the [offline installer](docs/native.md#install-a-local-native-kit). The compiler and Z3 are included. Building and running programs needs a system linker (Zig on Windows). Linting, rule lookup and [Zig/Rust transpilation](docs/tools.md#port-rust-and-zig-functions-to-checked-fire) use Python 3.9+.

```sh
fire --help
fire init hello
cd hello
fire guide                # the language on one page
fire std sort             # functions of the standard library
fire fmt --check
fire check
fire test
fire run                  # the answer is 42
fire build --release
```

For the coding agent, the Apple Silicon `fire-executables` archive includes `fire`, `firelang` and **`firecode`**, including [ACP v2](docs/fire-code.md#agent-client-protocol-v2). Keep that directory together too. The separate `fire-tools` archives contain [five standalone utilities](examples/tools/README.md) and need no Fire installation. Starting with **v0.0.3.11**, all six utility archives use the same checked Fire sources. In v0.0.3.10, only the Apple Silicon macOS archive used Fire.

```sh
firelang --version
firelang check examples/ring.fire   # inside the unpacked kit
firecode --demo-tools
firecode login                       # approve the matching code on codegraff.com
firecode                             # default: codegraff/mimo-v2.6-pro
firecode acp                         # for an ACP v2 editor after sign-in
```

**Build native Fire tools for all six targets.** From the checkout root on a POSIX host, use a bootstrapped `./firec`, Zig 0.15.2 and Python 3.9+. Run `sh tools/package_tools.sh dist/utilities` to compile each of the five `examples/tools/pure/*.fire` programs with `./firec build --release --target` for macOS, Linux and Windows on both x64 and arm64, and once more for x64 Linux on CPUs with AVX2 (`linux-x64-v3`). No Go toolchain is needed. Windows uses the unproved generic OS shim `runtime/os_win.c`. See [how to verify and smoke-test the archives](examples/tools/README.md#build-or-test-the-archives).

Maintainers: run **Fire downloads** on `main` for a dry run, or select **Publish** to create the `VERSION` tag and release after all six smoke jobs pass. A matching `vX.Y.Z` or `vX.Y.Z.W` tag push also triggers publication. Existing assets are never overwritten. To build all downloads locally on Apple Silicon, install Go (for the package manager), Zig 0.15.2, Python 3.9+, `cjson` and the compiler dependencies below:

```sh
sh bootstrap/build.sh --seed
sh tools/package_executables.sh dist/agent
sh tools/package_tools.sh dist/utilities
python3 -I tools/release_solvers.py .fire-build/solvers
FIRE_Z3_DIR=.fire-build/solvers sh tools/package_native.sh dist/native
```

## Build from a checkout

Fire’s [self-hosted compiler](bootstrap/DESIGN.md) emits native code for ARM64 and x86-64. The first native command builds the compiler from a C11 seed. The compiler then rebuilds itself.

| Host | Install first |
| :-- | :-- |
| macOS | Xcode Command Line Tools, then `brew install pkg-config z3` |
| Debian or Ubuntu | `sudo apt install build-essential libz3-dev`; Ubuntu 24.04 has an old Z3, [a newer one is much faster](docs/native.md#a-newer-z3-on-linux) |
| Windows | PowerShell, Zig and a matching `libz3.dll` on `PATH` |

```sh
git clone https://github.com/justrach/firelang.git
cd firelang
./fire check examples/ring.fire
./fire run examples/ring.fire
```

On Windows, use `.\firec.cmd` in place of `./fire`. For another target, see the [native build guide](docs/native.md#build-from-a-checkout).

**Fire is experimental.** Proofs cover the properties you specify. The compiler itself is unverified. Programs run with your permissions. Read the [safety model](SECURITY.md) before working with unfamiliar code.

<a id="fire-code--a-terminal-coding-agent-in-fire"></a>

## Fire Code

We wrote [our terminal coding agent](harness/agent.fire) in Fire. It searches a project, proposes edits and runs checks. On an Apple Silicon Mac, try a scripted session with the real compiler from your Fire checkout.

```sh
brew install cjson
./fire code --demo
```

The demo catches an arithmetic operation that could overflow, then finds all 92 solutions to the eight queens puzzle. It runs offline without a model key. [Configure a live session](docs/fire-code.md) · [Explore the agent tools](examples/tools/README.md)

### Evolving Fire Code in an offline lab

A build fails. The model has room for 4,096 bytes of output. Which part should the agent keep?

We started with an even split between the beginning and end of the log. Fire tried 38 variations over five generations. On 40 previously unseen synthetic logs, the original rule kept **65 of 80** clues. The winner kept **all 80** in the same space.

[Try both rules in your browser](https://firelang.si/blog/manifesto#fire-code), or repeat the experiment from the checkout on Apple Silicon macOS with `sandbox-exec`, Node 24, Python 3.9+ and Z3.

```sh
./fire code lab evolve --seed 42
```

The lab prints the winning recipe. You choose whether to use it. [Inspect the selection rules](docs/fire-code.md#evolving-fire-code-in-an-offline-lab) · [Change the test cases](harness/lab/fixtures.py)

## Explore Fire

| I want to… | Start here |
| :-- | :-- |
| Write a checked program | [Language guide](docs/language.md) · [Examples](examples/) |
| Start a project, build for another target | [Projects, builds and targets](docs/native.md) |
| Port pure Rust or Zig functions to Fire | [From a checkout](docs/tools.md#port-rust-and-zig-functions-to-checked-fire): `./fire port examples/selection.rs` or `./fire port bench/ring.zig` |
| Give an agent the essentials | [Agent instructions](web/public/skill.md) · [Fire Code guide](docs/fire-code.md) |
| Use a library | [Package registry](https://firelang.si/packages) · [Check an upgrade](docs/native.md#packages-and-upgrades) |
| Run Fire on the web | [TypeScript and Wasm](docs/native.md#webassembly-for-checked-functions) · [How the sparks work](web/renderer/kernel.fire) |
| Improve the compiler | [Compiler design](bootstrap/DESIGN.md) · [GitHub experiments](tools/climb.md) |
| Measure a change | [Compiler tools and benchmarks](docs/tools.md) · [Reproduce the comparisons](dist/in-this-town/benchmarks/Results.md) |

## Contribute a better test

A good first contribution is a small program that fails on your machine. Tell us what should happen, what happened instead, and which device you used. A test that catches a wrong answer can change what every future agent learns to optimize.

[Open an issue](https://github.com/justrach/firelang/issues/new) · [Browse pull requests](https://github.com/justrach/firelang/pulls) · [Read the manifesto](https://firelang.si/blog/manifesto)

## License

Fire is available under the [MIT License](LICENSE).
