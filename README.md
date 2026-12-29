<a id="fire"></a>
<p align="center">
  <a href="https://firelang.si"><img src="docs/assets/fire.png" width="100%" alt="Fire. A programming language for AI agents."></a>
</p>

<p align="center">
  <a href="https://firelang.si/#examples"><strong>Try Fire in your browser</strong></a> ·
  <a href="#downloads">Downloads</a> ·
  <a href="#build-from-a-checkout">Quickstart</a> ·
  <a href="#command-line-tools">CLI tools</a> ·
  <a href="docs/language.md">Language guide</a>
</p>

**Fire is a programming language for people and coding agents.** You can specify what a function must do, let Fire check the implementation, and compile it to a native program for ARM64 or x86-64.

Start with a buffer of eight slots. The next slot after 6 is 7. What happens at the end?

![Eight slots numbered from 0 through 7. The next slot after 6 is 7, and the next slot after 7 is 0.](docs/assets/ring.svg)

## One function, one promise

Here’s the function from [examples/ring.fire](examples/ring.fire).

```fire
def next(i: u64, n: u64) : u64
  requires i < n
  ensures result < n
:= (i + 1) % n

theorem wraps(n: u64) :
  n > 0 → next(n - 1, n) = 0 := by decide
```

The caller supplies a valid slot, so the buffer cannot be empty. The function promises that the next slot also fits. The theorem checks that the final slot wraps to zero for every positive buffer size.

Try removing `% n`. Fire can no longer prove the promise. With eight slots, `next(7, 8)` would give 8, one past the end.

## Downloads

[Get the latest release](https://github.com/justrach/firelang/releases/latest) for macOS, Linux or Windows.

> [!WARNING]
> **Rebuild affected programs with [Fire 0.0.3.14](docs/releases/v0.0.3.14.md) or later.** Fire 0.0.3.13 can silently miscount zero bits on ARM64 and Linux x64-v3 when the count also controls when the loop stops. Recompile the affected objects and relink the program. [See the example and affected targets](https://github.com/justrach/firelang/issues/192).

- **To write Fire programs**, choose the native kit for your OS and CPU. It includes the compiler and Z3. Keep the hidden `.fire-build` directory when extracting it. You’ll also need a system linker, or Zig on Windows.
- **To use the five utilities**, choose a tools archive. On Linux x64, choose the baseline build unless your CPU supports x86-64-v3.
- **To try the coding agent on Apple Silicon**, choose the executables archive with `firecode`.

Check the archive against `SHA256SUMS`, then follow the [local installation guide](docs/native.md#install-a-local-native-kit). Once `fire` is on your path, start a project with these commands.

```sh
fire init hello
cd hello
fire check
fire test
fire run
```

## Build from a checkout

| Host | What to install first |
| --- | --- |
| macOS | Xcode Command Line Tools, then `brew install pkg-config z3` |
| Debian or Ubuntu | `sudo apt install build-essential libz3-dev` |
| Windows | PowerShell, Zig and a matching `libz3.dll` on your path. See the [Windows instructions](docs/native.md#build-from-a-checkout). |

On macOS or Linux, the first command that needs the compiler builds it from a C11 seed.

```sh
git clone https://github.com/justrach/firelang.git
cd firelang
./fire check examples/ring.fire
./fire run examples/ring.fire
```

You should see these two evaluations.

```text
next(6, 8) = 7
next(7, 8) = 0
```

On Windows, use `.\firec.cmd` in place of `./fire`. For an additional check with Lean 4, see [the proof guide](docs/formal-compiler-proofs.md). You can run `./fire verify examples/ring.fire -o ring-proof` with the [pinned Lean toolchain](lean-toolchain) and Z3 installed.

## Command-line tools

The utilities are [standalone Fire programs](examples/tools/pure/). The checkout includes [`fsed`](examples/tools/fsed.md) for stream editing. Release archives through 0.0.3.15 contain the original five tools. To build them from the checkout on macOS or Linux, run the following in the same shell.

```sh
sh bootstrap/build.sh --seed
sh examples/tools/build.sh
export PATH="$PWD/.fire-build/tools:$PATH"
```

![Terminal session. ffd locates examples/ring.fire, fgrep finds the precondition on line 3, and fire run prints 7 and 0.](docs/assets/shell.svg)

| Tool | Use it to | Try it in the checkout |
| --- | --- | --- |
| `ffd` | Find files by name and extension | `ffd -t f -e fire ring examples` |
| `fgrep` | Search inside files | `fgrep -nF 'requires' examples/ring.fire` |
| `fdu` | Count disk usage in KiB | `fdu -sk examples` |
| `fjq` | Select a value from JSON | `echo '{"slots":[6,7,0]}' \| fjq '.slots[-1]'` |
| `fawk` | Sum a column | `printf 'oak,4\noak,7\n' \| fawk -F, '{ total += $2 } END { print total }'` |
| [`fsed`](examples/tools/fsed.md) | Replace text in a stream | `printf 'oak,4\n' \| fsed 's/oak/elm/g'` |

Each tool has its own [compatibility tests](bench/dropin/) against host utilities. Behavior can vary by platform, locale and reference version. See the [tool guide](examples/tools/README.md) for supported options and the [benchmark protocol](bench/dropin/README.md#normalized-benchmark-runner) for how we compare performance.

On Apple Silicon with macOS 26 or later, try [counting matching lines with Metal](examples/metal-search/README.md). This separate example runs several literal searches over one file. The performance figures below use the five standalone tools on the CPU.

### How fast are the tools?

[The first `fsed` report](docs/evidence/fsed-c3d7d2dc/README.md) compares seven stream edits with xPack GNU sed 4.9. It includes the slower cases and explains how host load affected the Linux VM measurements.

In the [December 29 Apple Silicon comparison](docs/blood-dev-macos.md#fire-47b42524-on-macos-15), Fire matched the host on 44 of 44 primary queries and Blood dev matched 41. Both file finders passed all seven four-worker searches. The hosted Mac missed the closing idle requirement by one percentage point, so there’s no speed verdict from this run.

On [macOS 15 with Fire `c0eac523`](docs/blood-dev-macos.md#apple-silicon-source-builds-on-fire-c0eac523), Fire matched all 44 file queries and Blood dev matched 41. Both file finders passed all seven four-worker searches. The Mac was busy at the end, so we excluded the timings. On macOS 26, Blood dev changed before a quiet run could start.

On a [hosted Apple M1 with one worker](docs/blood-dev-macos.md#single-worker-results-on-the-merged-compiler), Fire matched all 44 file queries and pinned Blood `889a66e2` matched 34. Fire was faster on **29 of those 34**. Blood’s output differed from the host on all seven file searches, so this run gives no speed comparison for `ffd`.

On an M3 Ultra, all five utilities packaged with Fire 0.0.3.13 led their primary comparisons with the pinned stable Blood releases. With four workers, `ffd` won 31 of 56 searches against `bfd` and led by about **0.9%** overall. `bfd` led on the comparable single-worker searches and in a separate four-worker UTF-8 test on one tree. [See every comparison, including slower runs and output differences](docs/measurements-0.0.3.13.md).

On the [M3 Ultra with Blood dev at abc646a5](docs/blood-dev-macos.md#fire-d59cf64f-and-blood-dev-at-abc646a5), Fire matched all 136 reference cases and Blood matched 128. Fire led four of five averages on comparable cases. **Four-worker file search was effectively tied.** `ffd` took 0.71% less time overall, but the lead changed with tree order. `fdu` took 0.73% more time than `bdu`. The Mac missed both idle checks, so this run cannot qualify a release.

On a [hosted M1](docs/blood-dev-macos.md#hosted-mac-with-blood-dev-at-632b1b66), `ffd` won all seven four-worker searches and took 6.9% less time overall. The hosted run used a different Blood commit and a smaller dataset. Both idle checks passed for that session. Two recursive grep cases failed output checks, so the full comparison remains open.

In [separate compiler tests](docs/blood-dev-macos.md#compiler-and-weather-checks), all 20 hbench programs matched C on both Macs. Fire was faster on the two binary tree kernels. C was faster on the other 18. The weather example matched the reference on 3,746,704 real temperature readings. [See the measured compiler revisions and idle checks](docs/blood-dev-macos.md#post-merge-coverage).

<a id="fire-code--a-terminal-coding-agent-in-fire"></a>

## Fire Code

[Fire Code](docs/fire-code.md) is a terminal coding agent written in Fire. It can search a project, propose edits and run checks. Try its offline demo from a checkout on Apple Silicon. It catches a possible overflow and solves the eight queens puzzle.

```sh
brew install cjson
./fire code --demo
```

For a live session, follow the [setup and sign-in guide](docs/fire-code.md). Editors can connect over [ACP v2](docs/fire-code.md#agent-client-protocol-v2).

## How Fire evolves

An agent can try different implementations of the same function. A contract rules out some wrong answers. Tests catch behavior the contract leaves unspecified. Then a benchmark can measure what changed. A maintainer reviews the result before it lands.

[Read the design story](https://firelang.si/blog/manifesto) or run `./fire code lab evolve --seed 42` to explore [how Fire Code selects which lines to keep from a long build log](docs/fire-code.md#evolving-fire-code-in-an-offline-lab).

**Fire is experimental.** Proofs cover the properties you specify. The compiler itself and the foreign runtime functions are outside that guarantee. Programs run with your permissions. Read the [safety model](SECURITY.md) before running unfamiliar code.

## Explore Fire

| If you want to… | Start here |
| --- | --- |
| Learn the language | [Guide](docs/language.md) · [Examples](examples/) · [Cookbook](examples/cookbook/) |
| Set up an editor or use packages | [Editor](docs/native.md#fire-in-your-editor) · [Packages](https://firelang.si/packages) · [Upgrades](docs/native.md#packages-and-upgrades) |
| Work with an agent | [Agent instructions](web/public/skill.md) · [Fire Code](docs/fire-code.md) |
| Bring code from Rust or Zig | [Porting guide](docs/tools.md#port-rust-and-zig-functions-to-checked-fire) |
| Use Fire in a browser | [TypeScript and WebAssembly](docs/native.md#webassembly-for-checked-functions) |
| Work on the compiler | [Design](bootstrap/DESIGN.md) · [Lean models](docs/formal-compiler-proofs.md) · [CI checks](docs/ci.md) |

In the agent programming experiments, Fire programs passed on the first attempt in 32 of 48 cases in [round 3](bench/crucible/results/2026-12-round-3/README.md) and 42 of 48 with an experimental compiler in [round 4](bench/crucible/results/2026-12-round-4/README.md). These trials measure generated programs and agent behavior separately from native CLI performance.

## Contribute a better test

A small failing program is a great first contribution. [Open an issue](https://github.com/justrach/firelang/issues/new) with the exact command, input, expected result, actual result and your OS and CPU. For compiler or performance work, read the [engineering and benchmarking rules](AGENTS.md) first.

## License

Fire is available under the [MIT License](LICENSE).
