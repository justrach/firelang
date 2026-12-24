# Tests for every part of the language

```bash
python3 -B bench/check_language.py                      # all of them, and the list of what has no test
python3 -B bench/check_language.py --only loops.fire    # one file
python3 -B bench/check_language.py --arm64              # as Linux ARM64 code under qemu-aarch64
```

| Files | What they hold |
|---|---|
| `*.fire` | One subject each. `#eval f(3)  -- = 7` is a call and the value that it must have. |
| `programs/*.fire` | Programs with a `main`. Lines at the top give arguments and standard input, and the output, errors and exit status that must come out. |
| `rejected/*.txt` | Programs that must not compile, each below `### LINE:COLUMN MESSAGE`. Place and message must match exactly. |
| `untested.txt` | What has no test, with the reason. |

Accepted programs run twice: as optimized machine code and as the slow `--reference` code. Both must give the value in the file, which was worked out from the documentation and not copied from a run.

The check compares the tests with the language: words, operators, types and services, the built-in functions in [`std/builtins.txt`](../../std/builtins.txt), the functions in [`std/std.fire`](../../std/std.fire), and every message in the source of the compiler. A new function or message without a test fails the check. So does an entry in `untested.txt` that has a test by now.

The tests say what the language does with programs that somebody thought of. [`bench/fuzz_statements.py`](../../bench/fuzz_statements.py), [`bench/fuzz_giving.py`](../../bench/fuzz_giving.py) and the other random tests look for the rest.
