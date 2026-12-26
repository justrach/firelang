# Incremental proofs and native function caching

On macOS and Linux, opt in per invocation. The first run builds a helper with
`cc` and SQLite. It uses CommonCrypto on macOS. On Linux, install the SQLite and
OpenSSL development packages first. Only the helper links these libraries.
After upgrading the checkout, rebuild the compiler with `sh bootstrap/build.sh --seed`
so the compiler and helper agree on the protocol.

```sh
./fire check --incremental example.fire
./fire check --incremental example.fire --json
./fire -C my-project check --incremental --json
./fire -C my-project test --incremental --json
./fire -C my-project build --incremental --release
```

With no file, project resolution and `fire.lock` composition work as for
`fire check`. The text command prints `proof cache: hits=2 misses=1` on stderr.
JSON keeps the ordinary result and adds a `cache` object once the helper runs.
A successful check can return the following JSON.

```json
{"command":"check","ok":true,"output":"checked example.fire","cache":{"hits":2,"misses":1}}
```

A hit is a question to the solver whose answer was known. A miss was asked and
answered in this run. On a failed proof, `ok` is false, `diagnostic` replaces
`output` and the process exits nonzero. The counts cover questions up to the
failure. Check and test accept `--json`. A text-mode test reports counts for
each compilation. Its JSON result adds the counts across all files.

A check can warm the store for a later test or build. Project tests still
check each combination of the program and an individual test file. Unchanged
questions about the program use the answers from the first pass, while new or
changed questions still go to Z3. Tests execute the examples on every run.

An incremental build runs the proof helper and emits a fresh checked object
every time, including for checked `--lib` builds and `--target`. On macOS a
native executable can skip linking if that object, the existing executable
and all other link inputs match the previous incremental build. A comment
edit often qualifies. Ordinary builds keep separate records. `FIRE_CACHE=0`
turns off link and runtime reuse while leaving explicit proof and function
reuse enabled.
A failed proof or an incomplete helper exchange leaves the previous output in place.

Only `--incremental`, `--watch` and `--resident` read this proof store. Runs,
package admission, the editor, `--system` builds and `explain` never use it.

## Keeping the compiler open

In a macOS or Linux source checkout with Python 3, use `--watch` to build
immediately and whenever you save the file. Stop it with Ctrl-C.

```sh
FIRE_CACHE_STATS=1 ./fire build --watch example.fire -o example
./fire check --watch example.fire
```

Both modes imply incremental checking for one explicit source file plus
`std/std.fire`. Native builds support profiles and `--lib NAME -o OUT.o`.
For a cross-target object, combine `--target` with `--lib`. Use a separate
invocation for a project, cross-linked executable or JSON report.
The watcher polls every 50 ms. A failed edit leaves the last successful
binary in place. A second live session in the same checkout cannot take
over that destination.

An editor can use `--resident` instead. Send one line containing `build`
for each saved revision. A check session also accepts `check`. Wait for
`built`, `checked` or `failed` on stdout before sending another request.
Read diagnostics and counts on stderr. The status line reports each
request's result. EOF ends the session, even after a failed request.
Restart after changing the compiler, helper or solver.

```sh
printf 'check\ncheck\n' | FIRE_CACHE_STATS=1 ./fire check --resident example.fire
```

The foreground process retains the linked compiler and a bounded table
of 65,536 proof answers. Each edit forks fresh compiler state. A hit in
memory avoids a database lookup and a round trip to the helper. The
`resident proofs` count is included in `proof cache` hits. Entries enter
memory only after a completed successful request. The ordinary SQLite
rules still apply, including reuse after a restart. The two helper binaries
have distinct fingerprints, so the first resident build can be cold even
after an ordinary incremental build.

### Choosing settings locally

The optional [resident settings search](resident-tuning.md) compares
worker limits, worker startup and two ways to produce the same proof text.
Only a verified improvement can replace the local setting. The profile
applies to future resident and watch sessions in this checkout.
An explicit `FIRE_JOBS` takes precedence over the saved worker count.

### Auditing a resident session

Set `FIRE_CACHE_VERIFY=1` with `--resident` or `--watch` to run the same
snapshot through the clean compiler as well. The driver compares acceptance
and, for successful builds, every object byte before linking or publishing.
A mismatch stops the session and preserves the previous output. This
diagnostic mode adds a clean compilation to every request. Leave it off
when measuring speed. The idea follows [FTLC's code cache verification](https://github.com/rysana-os/ftlc/blob/7e83658721a3a8f8b9e15603f3093cfc84bf8e0a/src/arch/x64/codegen.cpp#L8512-L8536).

### What the front end reuses

With `FIRE_CACHE_STATS=1`, the `front cache` line reports three separate
counts for the current request, including standard library code.

* `parsed` counts declarations restored from the unchanged prefix. The
  parser checks the bytes it looked ahead at, including an observed end
  of file. A changed forward declaration of a ByteBuf function can
  invalidate an earlier statement. Parsing resumes at a safe boundary.
* `typed` counts reused scalar bodies. The cache compares source bytes,
  expression trees, parameter bindings and freshly resolved callee
  signatures. A hit rebinds references to the current arena. Signatures,
  recursion, ownership and contracts still go through their normal checks.
  Bodies with loops, effects, or unsupported types take the ordinary path.
* `proved` counts reused SMT term constructions. A template records the
  syntax of a pure expression and substitutes the current variable names
  when it is emitted again. The compiler still constructs each obligation
  in its current context. See `proof cache` for the number of solver
  answers reused. One question can contain many cached terms.

The controller publishes front-end state only after a successful compiler
request. A failed check leaves the last accepted snapshots intact. Tables
are bounded, private to one session, and optional. A miss uses the regular
compiler. Every build still emits an object and executable builds link
again. On macOS the driver looks up the toolchain and SDK during compilation
and releases the linker only once the entire object has been written.
No live Z3 context crosses an edit boundary.

The standard worker policy applies to the resident compiler. Workers
consult the inherited proof-answer table. They cannot publish front-end
entries or approve a build. Only the main compiler consumes the results,
checking the current query, solver mode and context.

[FrontCache.lean](../proofs/FrontCache.lean) models the prefix and replay
invariants. It assumes the implementation tracks every input and restores
the relevant state. [The differential test](../bench/check_front_cache.py)
compares complete object bytes and diagnostics, including deliberately
broken contracts and changes to shadowed bindings.

## Which functions get rebuilt

Use `FIRE_CACHE_STATS=1` to see the number of native functions reused,
recompiled after a lookup, and skipped by the cache.

```sh
FIRE_CACHE_STATS=1 ./fire build --incremental example.fire -o example
```

For example, if `score` calls `steady` and `changed`, editing the body of
`changed` rebuilds `changed` and `score`. The compiler can reuse `steady`.
This holds even if `changed` gets inlined into `score`. Changes to a helper
used in a precondition can also change the code selected by the prover.

The compiler still parses and type-checks the program, constructs all proof
questions and runs the folding pass. Before folding it records the exact
declaration span, parameter and return types, typed tree including proof
rewrites, and resolved calls from requirements, postconditions, measures
and the body. Each callee contributes its own key, recursively. A self-call
is local to its declaration. The target, ISA, library mode, compiler and
helper identities, solver identity and ARM outgoing frame size also matter.

The compiler requests eligible fragments in one batch. It copies unpatched
instructions into the new layout and restores relative call sites. The usual
backend resolves those calls against the current entry points. The entry
wrapper, evaluations, symbol table and final object are built afresh.

This covers ordinary scalar definitions, self-recursion, bit operations and
selected reads on borrowed `Words` and `Bytes`. Generated loops, effectful
code, maps, unsupported nodes and callers with an unresolved dependency use
fresh code generation. Fragments with external relocations or position-sensitive
tables are never stored. A lookup that needs fresh code counts as a miss even
if the emitter later finds that it cannot save the fragment. Skipped definitions
also compile normally. Proof reuse is independent of all three counts.

The [Lean model](../proofs/FunctionCache.lean) proves reuse for a deterministic
backend with complete inputs and models rebasing of call sites. It assumes
faithful key collection and storage. The [differential tests](../bench/check_function_cache.py)
exercise those implementation details on ARM64 and x86-64.

## Measuring an edit

Run `python3 -B bench/build_edits.py examples/tools/pure/fgrep.fire` after
bootstrapping. The script warms private caches on the oldest of six source
revisions and times five edits, rotating build order. Plain and incremental
builds start fresh processes. Add `--resident` to include a long-lived compiler
with a separate private store. Its first build includes session startup.
Subsequent timings run from sending a command through receiving its reply,
including atomic publication. They exclude the file watcher's polling delay.
It compares the complete executable bytes before reporting each sample.
Use `--at COMMIT` to pin the history or `--baseline PATH` to include another
bootstrapped checkout's incremental driver. To measure a change to the
resident compiler, use `--resident-baseline PATH` to include both the older
resident checkout and the current one in independent sessions. The times include checking,
object generation and any linking. They exclude Git, source writes and
program execution. A first build has to populate the proof cache and can
take longer than an ordinary build.

## What is remembered

Before asking Z3 about a proof obligation, the compiler checks whether the
helper already knows the answer. For a bit-vector query it keeps proofs and counterexamples. It
tries an inconclusive bit-vector query again on the next check.

For an integer approximation it remembers whether the claim was proved. A
failed or inconclusive integer proof triggers the same fallback as on a fresh
check. The compiler asks the bit-vector solver for a required claim and skips
an optional rewrite. A failed integer proof alone cannot refute the original
claim.

Z3 learns from earlier questions. A check that reuses answers may therefore
resolve a claim that a fresh check finds inconclusive, or conversely. Only a
successful proof allows the compiler to accept a required claim.

The SHA-256 key of a question covers

- its text, solver mode and resource budget,
- every definition it uses, directly or indirectly, and any constraints on
  the constants in those definitions,
- every other command that may affect the answer,
- the compiler and helper binaries, the loaded Z3 version and the linked
  solver library when dynamically linked.

The driver fingerprints the solver once per invocation, including project
tests. A solver rebuilt under the same version gets new keys. If the driver
cannot resolve a dynamic install name, it disables persistence for that run.

Generated names such as `v2051` end in a source position. The key numbers them in
order of first use instead, so an edit does not change the keys of other
functions. If `a` calls `b`, a change to the contract of `b` changes the questions
about `a`. A change to the body of a total function does too. Some code depends on its
position in other ways (error tags, buffer sizes), and is then checked again.

An unused definition cannot affect an answer. Unrelated length constraints
may also be left out when they can always be satisfied. The helper recognizes
only the compiler's length bounds and literal lengths, and at most one exact
length per constant. Every other assertion and the definitions it depends on
remain part of the key. Unsupported syntax disables reuse for that context.

Each question is independent of the declaration that generated it. On large
inputs, the compiler starts the usual workers when new questions outnumber
known ones by 64.

## Storage and trust

The trusted compiler checkout owns `.fire-build/proof-cache/checks.sqlite3`,
even with `-C`. The store holds proof receipts and, after successful builds,
unpatched native instructions with relative call records. It does not store
source files or solver scripts. Treat the store like the compiler. Checksums
detect accidental damage. Anyone with write access can supply false proof
answers or machine code. The compiler's `.fire-build` directory must belong
to the current user and disallow group and other writes. Bootstrap sets this
on creation and leaves existing permissions alone.

Do not import a cache from another user or a project. An unsafe directory or
symlink, a locked database or an SQLite error produces a warning and disables
further reuse. A broken compiler/helper exchange fails the check. The helper
looks up new answers from this run by their full digest in memory. It shares
one SQLite read transaction across up to 128 consecutive hits and releases it
before requesting a solver answer. Concurrent checks take a write lock only at
their end to add new answers in one transaction. Each answer stands on its own,
so those of a check that fails are added too. Native fragments are published
only after a complete object exchange and successful compiler exit.

To clear the cache, stop active checks and remove `.fire-build/proof-cache`
from the compiler checkout. A store of more than 128 MiB starts over at the next
check. To exercise the protocol and invalidation tests after building the
compiler, run the following checks. Each uses an isolated temporary store.

```sh
python3 -B bench/check_proof_cache.py
python3 -B bench/check_function_cache.py
python3 -B bench/check_function_windows.py
python3 -B bench/check_resident.py
python3 -B bench/check_front_cache.py
```
