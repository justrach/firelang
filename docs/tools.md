# Compiler tools and benchmarks

[Fire](../README.md) · [The Fire language](language.md) · [Projects, builds and targets](native.md) · [Fire Code](fire-code.md)

## Original compiler and developer tools

The optional `python3 fire` driver requires Python 3.9+ and `z3`. Its native builds on arm64 macOS use the system SDK, `xcrun` and Apple `ld` from the Command Line Tools. Other hosts use the portable C11 backend. Natural numbers need `pkg-config` and GMP. The Zig examples use Zig 0.17.0. No Python packages required.

```sh
python3 fire check examples/ring.fire
python3 fire run examples/ring.fire          # 7, then 0
python3 fire run examples/midpoint.fire
python3 fire check examples/broken.fire      # intentionally fails: addition can overflow
python3 fire run examples/factorial.fire
python3 fire run examples/counters.fire
python3 fire build examples/ring.fire -o demo
./demo
```

`#eval` forms run in source order. `build` creates a native executable, `emit-c` prints a C11 library without `#eval`, and `check` does not execute the program.

## Choosing a backend with `python3 fire`

```sh
python3 fire build examples/ring.fire --backend native -o ring
./ring
python3 fire run examples/ring.fire --backend c   # compare with the original backend
```

On arm64 macOS, `build`, `run` and `zig-lib` default to `native`. Like [Forge](https://github.com/0xtlt/forge), Fire keeps the language frontend and replaces LLVM code generation. Forge plugs into `rustc`; Fire doesn't need Rust, Forge, Clang, LLVM IR or an assembler on this path. This original driver remains Python-based. Use `./firec` for the self-hosted path.

`native.py` lowers checked expressions, including short-circuiting, tail jumps, GMP calls and checked foreign entry points. `leaf.py` keeps simple scalar functions in registers. `arm64.py` encodes instructions and `macho.py` writes the relocatable object. `zig-lib` delivers that object directly. `darwin.py` links executables against libSystem and, when needed, GMP using Apple `ld` without LTO. The deployment target defaults to the host macOS major version; set `MACOSX_DEPLOYMENT_TARGET` to override it.

Explicit `--backend native` never falls back to C. The initial native backend limits each stack frame to 32 KiB and rejects out-of-range local branches. Use `--backend c` for the C11 path or for other platforms. `emit-c` always emits C.

## Lint Fire programs

```sh
./fire lint examples/ring.fire examples/factorial.fire
./fire lint --strict --json examples/ring.fire
```

`lint` parses, type-checks and checks proofs for each file independently. It never runs `#eval` or compiles a binary. If a file fails to check, it reports that error and continues to the next file. Warnings include a file, line, column and rule code:

- `F001` / `F002`: unused parameter or `let` binding. Names starting with `_` indicate deliberate non-use. References in contracts count.
- `F101`–`F103`: repeated contract, literal `true` contract or theorem, or an `ensures` that does not mention `result`.
- `F201`–`F203`: literal `if` condition, identical branches or a comparison of an expression with itself.
- `F301` / `F302`: non-tail self-recursion that can consume stack, or `partial` with no partial calls.
- `F401` (`--mutants` only): a constant or a parameter in place of the body still passes every contract and theorem. This automates the mutation check of `AGENTS.md` rule 9; no warning does not prove a specification complete.

Warnings are advisory unless `--strict` is set. Errors always fail the command. `--json` prints an array of diagnostics, with one-based `line` and `column` values, for editors and CI.

## Port Rust and Zig functions to checked Fire

`fire port` (alias `fire transpile`) translates pure `u64` and `bool` functions without invoking Rust or Zig. Start with well-typed input: this isn't a source-language compiler. The examples below run from a checkout; the portable zipapp and native kits also include the translator. It infers the language from `.rs` or `.zig`; use `--from rust` or `--from zig` to override it. Pass files in dependency order, with unique function names. By default you get one checked Fire module on stdout. `-o` writes a new file and refuses to overwrite one.

`./fire port` uses the portable Python checker and Z3. Select `--native-check` in a checkout or native kit to use the native compiler (the default for `./firec port` on Unix). Put `// fire: requires ...` and `// fire: ensures ...` comments directly above a function, using Fire expressions. Fire checks the generated code for safety and the stated contracts, **not** equivalence to the original. Compare both implementations before switching callers.

### Rust: move a list selection

[selection.rs](../examples/selection.rs) moves one row at a time and stops at either end. `index < count` guarantees both that `count - 1` is safe and that `index + 1` fits. The visibility test uses `&&` to skip subtraction when the selection is above the viewport.

```sh
./fire port examples/selection.rs                 # preview checked Fire
if ./fire transpile examples/selection.rs -o selection.fire; then
    printf '\n#eval move_selection(2, 3, true)\n#eval move_selection(1, 3, false)\n' >> selection.fire
    ./fire run selection.fire                    # 2, then 0
fi
```

The Rust subset accepts `fn`, `pub fn` and `const fn` with explicit `-> u64` or `-> bool` results, immutable `let`, early `if ... { return ...; }`, and explicit or tail returns including `if`/`else` expressions. Use arithmetic, comparisons, short-circuit boolean operators, `u64::MAX` and `u64` methods `.min()`, `.max()`, `.abs_diff()`, `.saturating_add()` and `.saturating_sub()`. Signed types, references, structs, macros, casts, mutation, wrapping arithmetic and `unsafe` are unsupported.

### Convert Zig functions to checked Fire

Start with pure arithmetic. In existing Zig, add the input assumptions as comments directly above a function.

```zig
// fire: requires i < n
// fire: ensures result < n
pub fn next(i: u64, n: u64) u64 {
    return (i + 1) % n;
}
```

```sh
./examples/zig-demo.sh   # complete round trip, including a rejected call

# Batch into one module in source order, checking before creating the output:
./firec port bench/ring.zig bench/stride.zig -o cursors.fire
python3 fire check cursors.fire       # show proof-based optimizations

# Or use the portable Python checker and call the result from Zig:
./fire port bench/ring.zig                  # preview checked Fire
./fire port bench/ring.zig -o ring.fire
./fire zig-lib ring.fire -o bridge          # bridge.zig + bridge.o
```

Put `bridge.zig` next to the Zig caller, import it and link the object (`zig run main.zig bridge.o -lc`). Use fresh output paths. The generated interface returns an error instead of assuming the caller obeyed the contract:

```zig
const ring = @import("bridge.zig");
const next = try ring.zig_mod(7, 8); // 0
// ring.zig_mod(8, 8) returns error.PreconditionFailed
```

To export a scalar `main` that uses native `Float.*` or `Bit.*` calls, run `./fire zig-lib schedule.fire --symbol warmup_lr -o schedule`. This path sends the original source to native `firec --lib` for checking and compilation. Use `try schedule.call(step)` in Zig. Invalid inputs return `error.InvalidInput`. Floating-point results use binary64 bits in a `u64`. The portable checker and Lean replay still reject these intrinsics.

`port` reads a subset of well-typed Zig **without running Zig or using a model**: pure `u64`/`bool` functions, `const`, arithmetic, comparisons, boolean operators, integer literals in decimal/hex/binary/octal, calls to earlier functions, conditional expressions and chains of early returns with optional braces.

The translator also accepts `u64` saturating `+|` and `-|` (not narrower types), and two-operand `u64` calls to `@min`, `@max`, `@divFloor`, `@divTrunc`, `@rem` and `@mod`. For a pure unary `u64 → u64` function, use `./firec port` with one input and `--map NAME:COUNT` to generate a checked `@parallel` map and a `range(COUNT).map(NAME).sum()` evaluation. `--map` requires native checking (`--native-check`); the portable checker does not support it. Repeat up to 64 times, with 1–16,777,216 inputs per map. The native checker must prove the requirements over every range.

```sh
./firec port examples/pixels.zig --map expose:8192  # inspect the generated Fire
./firec evolve examples/pixels.zig --map expose:4097 --map expose:8192 \
  --map expose:262143 --map expose:1048576 --map expose:4194304 -o pixels
./pixels
```

`tune` and `evolve` accept these Zig maps directly with a fresh `-o` path. They run the checked translation repeatedly and select among execution plans, not changes to the algorithm. On one M4 Pro run of `pixels`, 13 plans passed validation. The challenger (10.90 ms) missed the 3% improvement threshold over the CPU incumbent (11.12 ms), so Fire retained the CPU plan. This is not a comparison with Zig's optimizer.

One terminal loop is recognized: `var r = x; while (r >= n) { r -= n; } return r;` becomes `x % n`. Fire must prove the invariant divisor is nonzero, for example after `if (n == 0) return x;`. If the dividend is provably below twice the divisor, the compiler can replace division with one conditional subtraction. Other loops, general mutation, pointers, imports, casts and wrapping arithmetic are unsupported. Local types are inferred.

On one M4 Pro run with the four functions above, in-process translation took 0.26 ms median. Including startup and proofs, `./firec port` took 513 ms versus 606 ms for `./fire port` (nine alternating rounds, identical output).

## What can you write?

The native compiler also supports [runtime checks](language.md#runtime-checks). The build reports which promises the program will test at runtime.

- `def` defines a function. [A decreasing measure](language.md#loops-that-end) lets Fire prove that a recursive definition terminates. `requires` clauses are checked in order at calls; `ensures` clauses must follow from the body. `theorem ... := by decide` asks Z3 to exclude counterexamples. There is no unchecked proof escape hatch.
- Expressions include `let x := value; body`, `if ... then ... else ...`, calls, `+ - * / %`, comparisons, `!`, `&&`, `||`, `->`. Use `=` or `==` for equality. `≤ ≥ ≠ ∧ ∨ →` are also accepted. `--` starts a comment.
- `u64` arithmetic must fit, even in optimized builds. `nat` is arbitrary precision; its subtraction stops at zero. Division truncates, and division or remainder by zero must be ruled out for both types. Decimal literals default to `u64` unless given a `nat` context. `bool` is distinct from numbers.
- `partial def` allows general self-recursion, including nontermination. Only partial functions and `#eval` may call partial code. Tail self-calls reuse the current frame; other recursive calls consume stack.

### Why the computational language is Turing complete

With the usual idealization of unbounded memory, any finite two-counter machine can be translated to `partial def machine(pc: nat, a: nat, b: nat) : nat`. Dispatch on the instruction label `pc` with `if`. Increment-and-jump becomes `machine(k, a + 1, b)`. Zero-test/decrement-and-jump becomes `if a = 0 then machine(z, a, b) else machine(k, a - 1, b)`. Swap `a` and `b` roles for the other counter; return a counter to halt. These instructions suffice for universal computation. No fixed-width counter or fixed recursion depth is part of that model.

[The counter example](../examples/counters.fire) executes one such program: it transfers A into B, goes past `u64` maximum, and also runs a million transfers. The general translation above is the argument for universality, not the size of the demonstration. Real machines have finite resources, and the total proof fragment deliberately cannot express arbitrary recursion.

## Benchmark

### Levenshtein distance

On Apple Silicon, bootstrap Fire and install Zig 0.17. The harness downloads and SHA-256 checks [Ben Dicken’s pinned word lists](https://github.com/bddicken/languages/tree/48fce55eef1aab3d88cbc969ae0824d6fca31fcc/levenshtein) on first use. Omit `--metal` and `--rounds 12` for a CPU-only comparison with automatic round counts.

```sh
python3 -B bench/levenshtein.py --blocked --tuned --neon --metal --rounds 12
# To build a standalone checked program instead:
python3 -B bench/levenshtein.py --emit-grid > .fire-build/words.fire
./fire build .fire-build/words.fire --release -o .fire-build/words
FIRE_TRACE=1 .fire-build/words
```

[Fire](../bench/grid.fire) and [Zig](../bench/levenshtein.zig) evaluate the full unit-cost Wagner–Fischer matrix. Adjacent edit distances differ by at most one, so the new value is the diagonal plus one only on a mismatch when neither neighbor is cheaper than the diagonal. The Fire benchmark derives that rule from the same checked nested loops for all three paths, not the historical `--system` kernels. The [C scheduler](../runtime/distances.c) handles word validation, pair enumeration and rolling storage. CPU sweeps process independent anti-diagonals; Metal assigns a SIMD group to each pair. The compiler generates the cell computation, not the scheduler.

The current input has 72 words and 2,556 unordered pairs (sum 554,324); legacy has 88 words and 7,656 ordered pairs (sum 2,908,328). The runner checks **every** distance against an independent Myers bit-vector implementation outside the timer. Builds, parsing and freeing the final output are excluded. Metal includes packing, dispatch, wait and readback with warm buffers, not pipeline creation. The table shows selected medians in milliseconds on an Apple M4 Pro, Zig 0.17.0 `-O fast` native, one warm-up and 12 rotated rounds across 12 variants.

| Workload | Fire scalar | Fire NEON | Zig SIMD | Fire Metal (GPU) |
| --- | ---: | ---: | ---: | ---: |
| Current | 19.83 | 6.17 | 5.59 | 2.54 |
| Legacy | 202.17 | 49.83 | 45.78 | 10.13 |

Zig SIMD was the fastest CPU implementation. Metal had the lowest medians; legacy Metal samples ranged from 8.05 to 10.71 ms. These are local measurements, not a GPU-to-GPU comparison or a ranking against results from other machines. The standalone driver and Daytona probes verify totals and time individual process runs, not this warm in-process comparison. `bench/climb.py` remains a separate experiment with the older trusted row kernel.

### Circular buffer

Run `./bench/run.sh 1009`. On Apple Silicon the harness compares five one-slot variants and three variable-stride variants, bootstrapping the Fire compiler before timing. Elsewhere it compares the C and Zig variants only. The benchmark harness itself requires Python, Clang and Zig. One local arm64 macOS run with Clang 21 `-O3` and Zig 0.17 `-O fast`, native CPU, frame pointers omitted and no LTO:

| Trusted inner step | Median ns/step |
| --- | ---: |
| Fire/Clang | 0.756 |
| Fire native (Python frontend) | 0.726 |
| Fire self (`./firec`) | 0.750 |
| Zig, `(i + 1) % n` | 2.981 |
| Zig, hand-written compare/reset | 0.747 |

Fifteen rounds of ten million dependent scalar calls, warmed up and rotated, with edge and final-value checks. For the self-hosted variant the harness copies the first straight-line leaf from the emitted object unchanged into a benchmark-only object. Each variant receives valid inputs, so this measures the inner function including call overhead, **not** foreign-input validation, build or proof time. On this example the proven optimization is faster than plain modulo and effectively tied with tuned Zig. This does not predict whole-application performance.

### Advancing a batch in a circular buffer

Run `./firec run examples/stride.fire`. For example, advancing 32 positions from 994 in a 1,009-slot queue leaves the cursor at 17. The source writes `(i + stride) % n` with `i < n`, `stride < n`, and `n ≤ 2^63`. The self-hosted compiler checks for overflow and a nonzero divisor, then proves that the sum needs at most one subtraction. It checks `floor(sum / 2) < n` rather than doubling `n` in a 64-bit register. The emitted leaf is `add; subs; csel; ret`, down from 32 to 16 bytes. When the proof is unavailable Fire retains general division.

| Dynamic stride, n = 1009, stride = 337 | Median ns/step | ARM64 bytes including return |
| --- | ---: | ---: |
| Fire self, converted from Zig | 0.765 | 16 |
| Zig, `(i + stride) % n` | 3.043 | 16 |
| Zig, hand-written conditional subtraction | 1.021 | 20 |

`./bench/run.sh 1009` imports `zig_stride_mod` directly from [bench/stride.zig](../bench/stride.zig), including its `// fire:` assumptions, and checks and compiles it with the self-hosted compiler. One M4 Pro run: nine rotated rounds of ten million dependent calls per variant with the same inputs, including checks at `n = 1` and `n = 2^63` outside timing. This measures cursor arithmetic, not queue memory traffic or concurrency. The size column excludes alignment, caller and executable metadata. See [Fire](../examples/stride.fire) and [Zig](../bench/stride.zig) sources.
