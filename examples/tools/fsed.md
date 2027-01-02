# Edit text with `fsed`

`fsed` reads a stream of records, applies a sed script and writes to standard output. Try a substitution first. This example prints `elm,4` and leaves the input alone.

```sh
./firec build --release examples/tools/pure/fsed.fire -o .fire-build/fsed-cli
printf 'oak,4\n' | .fire-build/fsed-cli 's/oak/elm/g'
```

For the full set of tools, run `sh examples/tools/build.sh` and put `.fire-build/tools` on your path. You can keep your existing `sed` command.

| Task | Example |
| --- | --- |
| Keep lines 3 through 8 | `fsed -n '3,8p' notes.txt` |
| Swap two CSV fields without quoted commas | `fsed -E 's/^([^,]+),([^,]+)/\2,\1/' data.csv` |
| Apply a script to standard input | `fsed -f edits.sed < input.txt` |
| Remove blank lines, then change a heading | `fsed -e '/^$/d' -e 's/^Title:/Name:/' notes.txt` |
| Trace a script on macOS or Linux | `fsed --gnu --debug '2p' notes.txt` |

## Choose a dialect

macOS defaults to Apple sed syntax. In Apple mode, `fsed` reads the system version once to select the older handling of unterminated text and empty substitutions on releases before macOS 26. Put `--gnu` first or invoke the binary through a symlink named `gsed` to select GNU syntax. Linux and Windows default to GNU syntax. The GNU reference is [xPack GNU sed](https://github.com/xpack-dev-tools/sed-xpack), a distribution of [GNU sed 4.9](https://www.gnu.org/software/sed/manual/sed.html). Its packages target macOS and Linux.

* Use `-n`, `-e`, `-f`, `-E` or `-r` for quiet mode, scripts and extended expressions. GNU mode also accepts `--posix`, `--debug`, `--sandbox`, `-s`, `-u`, `-b`, `-z` and `-l N`. Run `fsed --help` to see long options. Apple mode supports `-a`, `-H`, `-I` and line buffering with `-l`.
* Select records by line number, final line, regular expression, range, negation or GNU step address. Use braces, labels, `b`, `t` and `T` for control flow.
* Edit with `s`, `y`, `a`, `i`, `c`, `d`, `D` and `z`. Use capture references, occurrence numbers, global replacement, case conversion and GNU regular expression modifiers. Combine records with `n`, `N`, `h`, `H`, `g`, `G` and `x`.
* Inspect output with `p`, `P`, `l`, `=` and `F`. Work with files using `r`, `R`, `w` and `W`. GNU mode handles `v`, `q` and `Q` with version or status arguments where applicable.

In GNU mode a repeated group can expose different captures to the search pattern and to the replacement. For example, this script leaves `src/src/file` unchanged and shortens `src/lib/lib/file` to `src/lib/file`. The reference to group 2 in the pattern can use the second optional copy when both copies matched.

```sh
printf 'src/src/file\nsrc/lib/lib/file\n' | fsed --gnu -E 's#^(([^/]+/){0,2})\2#\1#'
```

A start anchor can also match an empty prefix, but only at the beginning of the line. This GNU script leaves `us-node/us-cache` unchanged and shortens `eu-us-node/us-cache` to `eu-us-node/cache`.

```sh
printf 'us-node/us-cache\neu-us-node/us-cache\n' | fsed --gnu -E 's#^((^|eu-|us-){2,3}node/)*\2(.*)$#\1\3#'
```

A repeated capture may have several ways to match the same input. In GNU mode, `fsed` keeps the original match boundaries when it retries an empty backreference. For example, this command prints `xyy x yyx`. The first capture includes both `y` characters.

```sh
printf 'xyyxyyx\n' | fsed --gnu -E 's/((x*)?y)*\2(.+)/\1 \2 \3/'
```

An empty alternative can match without consuming a prefix, even when it appears first or between two other alternatives. In this GNU example, the backreference asks for the last captured region again after the slash. The first path stays unchanged. The second becomes `eu-us-node/cache`.

```sh
printf 'us-node/us-cache\neu-us-node/us-cache\n' | fsed --gnu -E 's#^((|eu-|us-){2,3}node/)*\2(.*)$#\1\3#'
```

## Changing files and running commands

Preview the output first. To keep a backup on macOS or Linux, run `fsed --gnu -i.bak 's/old/new/g' notes.txt`. Apple syntax takes a separate suffix, as in `fsed -i .bak 's/old/new/g' notes.txt`. GNU `--follow-symlinks` edits a link's target. Without that option a GNU edit replaces the link.

Only use trusted scripts and data with GNU `e` or the `e` flag on a substitution. Those commands run shell input. GNU `--sandbox` rejects script commands that run programs or open additional files. It still accepts explicitly named input and script files and the command-line in-place option.

The [Fire source](pure/fsed.fire) implements parsing, matching, execution and buffered I/O. Its 128 KiB input windows can split a record. The interpreter carries the pattern and instruction pointer into the next window. It batches complete records when script operations allow it. The working arena has a 256 MiB limit across live data, scripts and allocation history. File size can exceed this limit. An unusually large pattern, hold space or expression can exhaust it.

For literal substitutions and addresses, `fsed` can test 64 possible starting positions at a time. It compares the first and last bytes, ignores positions past the end of the record and checks the bytes between them. Overlapping candidates are checked in order. Replacement text is never searched again by the same substitution.

Some scripts let `fsed` pass whole stretches of records at once:

* A single `p` or `d` with a line number or a numeric range handles each stretch up to the next boundary together. When nothing after that boundary can be printed and the input is the last named regular file, the rest of that file stays unread. Standard input, pipes, in-place edits and names below `/dev/` and `/proc/` are still read to the end.
* When only records holding one of up to eight literal texts can be affected, `fsed` searches the window for those texts and runs the script on the matching records alone. If matches are frequent, it goes back to handling every record for a while.
* A `y` command that shifts one range of ASCII bytes by a constant amount, such as a change of case, translates eight bytes at a time.

The [trust table](README.md#trust-and-axiom-transparency-agentsmd-rule-10) describes the checked Fire boundary. The OS shims and programs invoked through `Proc.run` or `Proc.popen` are unproved. In-place edits use standard POSIX programs with separate arguments for paths, including `mktemp`, `ln`, `chmod`, `chown`, `mv`, `rm` and `rmdir`. Link resolution uses `readlink`. Explicit shell commands use `/bin/sh` on macOS and Linux.

## Compatibility limits

* On Windows, GNU `e` and `s///e` use the Windows command interpreter (`cmd.exe`). Use UTF-8 commands without embedded NULs. The shell inherits stdin and stderr. Its stdout is read as bytes, even if the command exits with a nonzero status. A literal `e command` writes those bytes unchanged. Pattern evaluation removes one final record separator, so with LF records a preceding CR stays in the pattern.
* Windows rejects `-i` before opening input or output files. Its runtime lacks file replacement support.
* In-place editing checks file identity and ordinary permissions before replacement. It does not preserve extended attributes, ACLs or special mode bits. Use it in directories you control. A failed multi-file edit can leave previously completed files changed.
* Some nested or ambiguous quantified groups choose different captures. For example, with `-E 's/((a*)?b)*\2b*(a|$)/(&:\1:\2:\3)/g'` on `abbabb`, GNU mode produces `(abbabb:b:a:)` and GNU sed produces `(abbabb:abb:a:)`. Locale-dependent collation, malformed input and diagnostic wording can differ. `--version` identifies Fire.
* On macOS, quitting an in-place edit leaves later files untouched. Duplicate deferred writers share a descriptor. Explicit writes to `/dev/stdout` can interleave differently with ordinary output.
* Final-line lookahead skips empty regular files. A trailing stdin or device is treated as a possible input without a blocking read.

## Verify the build

The [December 30 checks](../../docs/evidence/macos-88a2fbc3/README.md) cover GNU and Apple sed on macOS, GNU sed on Linux and a smaller Windows smoke suite. They predate the changes to leading and interior empty alternatives and Windows shell support.

[See the cross-platform test results and the first Linux VM measurements](../../docs/evidence/fsed-c3d7d2dc/README.md).

The [differential tests](../../bench/dropin/test_fsed.py) compare output bytes, exit status, file contents, permissions and link targets. The [benchmark instructions](../../bench/dropin/README.md#stream-editor) cover seven distinct public files. The [manual workflow](../../.github/workflows/fsed.yml) checks both references on macOS, measures on a quiet host and runs the cross-built programs on Linux and Windows. The default macOS 15 image exercises the older Apple behavior. Select `macos_26` to exercise the newer one. Select `compatibility_only` to check all three systems without starting the timing session.

For private Daytona guests, cross-build on a bootstrapped host with Zig. The runner uses a hidden prompt or the local `DAYTONA_API_KEY` environment variable. It sends the selected binary and fixed test data, checks output hashes and exit codes, and requires confirmed guest destruction.

```sh
mkdir -p .fire-build/fsed/linux-x64 .fire-build/fsed/windows-x64
./firec build --release --target linux-x64 examples/tools/pure/fsed.fire -o .fire-build/fsed/linux-x64/fsed
./firec build --release --target windows-x64 examples/tools/pure/fsed.fire -o .fire-build/fsed/windows-x64/fsed.exe
uv run --no-project --python 3.13 --with 'daytona[v0-sdk]==2.12.0' python -I -B tools/daytona_sed.py
```
