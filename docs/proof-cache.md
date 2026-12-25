# Incremental proofs for native checks, tests and builds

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

An incremental build uses one compiler process for verification and object
generation. It also supports checked `--lib` builds and `--target`. On macOS
it skips the shortcut for an existing executable so the helper always runs.
The runtime caches work independently. A failed proof or an incomplete helper
exchange leaves the previous output in place.

Without `--incremental`, no command reads this proof store. Runs, package
admission, the editor, `--system` builds and `explain` never use it.

## What is remembered

The compiler still parses, type-checks and lowers the whole input and builds
every question. Before it asks Z3, it checks whether the helper already knows
the answer. For a bit-vector query it keeps proofs and counterexamples. It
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
even with `-C`. The store holds digests, answers and matching checksums. Source,
solver scripts and executable code stay out of the store. Treat this directory
like the compiler. Checksums detect damage. Anyone with write access to the store
can supply false answers.

Do not import a cache from another user or a project. An unsafe directory or
symlink, a locked database or an SQLite error produces a warning and disables
further reuse. A broken compiler/helper exchange fails the check. Concurrent
checks take a write lock only at their end, to add their new answers in one
transaction. Each answer stands on its own, so those of a check that fails are
added too.

To clear the cache, stop active checks and remove `.fire-build/proof-cache`
from the compiler checkout. A store of more than 128 MiB starts over at the next
check. To exercise the protocol and invalidation tests after building the
compiler, run
`python3 -B bench/check_proof_cache.py`. It uses an isolated temporary store.
