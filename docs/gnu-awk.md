# GNU awk features in `fawk`

Linux and Windows builds use the GNU dialect. macOS builds follow BSD awk, where names such as `IGNORECASE`, `RT` and `BEGINFILE` are ordinary identifiers. For example, `printf 'ABC\n' | fawk 'BEGIN { IGNORECASE = 1 } /abc/'` prints `ABC` in GNU mode and nothing on macOS.

## Supported in GNU mode

| Feature | Use and cost |
| --- | --- |
| `IGNORECASE` | Matches mixed-case text in comparisons, searches and regular expressions. Switching modes can finish splitting the current record and recompile patterns. Single-character literal separators remain case-sensitive. An assignment inserted into `ARGV` at runtime requires the program or command line to mention `IGNORECASE` beforehand. |
| `BEGINFILE`, `ENDFILE`, `ARGIND` | Run setup and totals once per input file and identify its position in `ARGV`. The extra work happens at file boundaries, including for empty files. |
| `ERRNO` | Reports common file and redirection errors. Diagnosing a failed open may require additional path checks. Messages come from a fixed English list, so other errors and localized wording can differ from GNU awk. |
| `RT` | Preserves the actual text matched by `RS`. Programs that reference it save the separator for each record. Longer matches require more storage. |
| `systime()` | Reads the system clock once per call and returns whole seconds since the Unix epoch. |

## Unsupported GNU features

In GNU mode, `fawk` names the unsupported variable or function on stderr and exits with status 2. An undefined function fails only when called. Scripts may define their own functions with these names.

| Feature | Work the missing feature would require |
| --- | --- |
| `gensub()` | Track captured text, select matches and build the replacement string. |
| `strftime()` | Convert timestamps to calendar fields and apply timezone and formatting rules. |
| `asort()`, `asorti()` | Store and compare array values or keys to produce a sorted array. |
| `PROCINFO["sorted_in"]` | Compare keys or values before iteration. `fawk` rejects all of `PROCINFO`. Default traversal targets GNU awk 5.2.1 and can differ with custom hash settings or repeated sparse integer deletions. |
| `FPAT` | Run a regular expression to find each field. |
| `FIELDWIDTHS` | Count characters to locate each fixed-width field. |

`SYMTAB` and `FUNCTAB` also trigger a named diagnostic in GNU mode. They would require exposing the program’s variables and functions as arrays.

## Distant fields

In both dialects, `BEGIN { $100000000 = "x"; print NF, $NF }` prints `100000000 x`. Empty gaps take no individual field slots. Reading `$0` rebuilds the record with `OFS` between fields, so a single assignment can still produce a large string. Field numbers stop at 1,073,741,823 and each string must be shorter than 1 GiB.

See the [implementation](../examples/tools/pure/fawk.fire) and [regression tests](../bench/dropin/test_fawk.py).
