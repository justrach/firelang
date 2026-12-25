# Fire Language for VS Code and Cursor

Open a `.fire` file to get syntax highlighting, completion, local Go to Definition and contract hovers. In a trusted workspace the language server also asks the native Fire compiler to check the current buffer without running the program.

## Install privately

Choose **Extensions: Install from VSIX…** in the command palette and select `fire-vscode.vsix`. The extension includes the language server, not a native toolchain. Use a current Fire kit on `PATH`, or set **Fire: Compiler Path** in **User** settings to the absolute path of the trusted native `.fire-build/firec` (`firec.exe` on Windows). Do not use the `fire` or `firec` launcher. Older kits without `--editor` need a compiler update.

Try this in a new Fire document:

```fire
def next(i: u64, n: u64) : u64
  requires i < n
  ensures result < n
:= (i + 1) % n

#eval next(7, 8)
```

Hover on `+` to see the overflow proof and `%` to see why the divisor is safe. Hover on the call to see its contract. Change `7` to `8`: the compiler reports the failed requirement at the call, even before saving. Set `fire.checkOnChange` to `false` to check on open and save instead.

## What gets checked

- Native `firec --editor` reads the current source on stdin. It runs the ordinary checked-language proof pass, not `--system`, an executable build or `#eval`. It reports the first failure. A proof note belongs to one operation under the assumptions of its reachable paths, not to the whole program. Notes are cleared on edit and shown only after a successful check of that version.
- In a project with `fire.toml`, `src/main.fire` and `tests/*.fire` include the pinned libraries from the saved `fire.lock`. The matching `firepkg` next to `firec` checks hashes and package proofs offline. Tests also include main, preferring its open buffer. The combined source limit is 1 MiB of UTF-8, including the library and main prefixes. Other documents are checked individually. Use `fire test` for the entire project. Trusted bootstrap fragments that require concatenation or system mode aren't standalone checked programs.
- Completion and declaration hovers use a lightweight source index, not a type checker. Restricted Mode keeps syntax and local names without invoking native tools or loading the project. Trust only reviewed code and toolchains: the compiler isn't a sandbox.

## Build from a checkout

From the repository root, build the native compiler and package helper first. For example, on macOS or Linux with the Fire build prerequisites, Go and Node 22.15+:

```sh
./bootstrap/build.sh --seed
CGO_ENABLED=0 GOWORK=off go build -trimpath -o .fire-build/firepkg bootstrap/packages.go
cd editor
npm ci --ignore-scripts
npm test
npm run package
```

The result is `editor/fire-vscode.vsix`. Packaging does not publish it. Tests use real compiler processes over the Language Server Protocol and VS Code's TextMate tokenizer; no editor window is needed.

## Other LSP clients

Run `node /path/to/editor/fire-lsp.js --stdio` after installing the editor dependencies. Use language ID `fire` and the `.fire` extension. Pass `compilerPath`, `trusted` and `checkOnChange` in `initializationOptions`. Without a configured path the server uses `FIRE_COMPILER` or looks for the installed kit on `PATH`. Standalone clients default to trusted; explicitly send `trusted: false` for untrusted sources. Forward watched changes for `fire.lock`, `fire.toml` and `src/main.fire` to refresh project checks.
