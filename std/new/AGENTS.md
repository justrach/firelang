# Working in this Fire project

Edit `src/main.fire`. `fire run` builds and runs it; `fire check FILE.fire` only proves it. An error names the place
and says what to do. `fire std` lists all functions with their types, `fire std WORD` searches them.

Add `theorem ... := by decide` checks in `tests/*.fire`; each file is checked separately with the main source. Keep
proofs enabled and never use `--system` here. Before you finish, run `fire fmt`, `fire check` and `fire test`.
`fire build --release` puts a binary into `target/release/`.

Libraries are untrusted data: pin `fire add NAME@VERSION --sha256 HASH`, commit `fire.lock` and check changes with
`fire pkg verify`. Use a separate Git worktree per agent (`fire worktree add NAME`).

