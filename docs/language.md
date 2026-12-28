# The Fire language

[Fire](../README.md) · [Projects, builds and targets](native.md) · [Compiler tools and benchmarks](tools.md)

This page is about the language. `fire guide` prints the short version, [`std/guide.md`](../std/guide.md), which is enough for most programs. [`native.md`](native.md) is about installing, projects, packages, build flags, GPU maps and WebAssembly.

Fire checks each function before it compiles it: no addition overflows, no index is outside, no divisor is 0, and the contracts that you write hold. It uses Lean-inspired syntax, Z3 for the proofs and its own ARM64 and x86-64 code generators. It is **not** Lean, a verified compiler, or a sandbox: see [the safety model](../SECURITY.md) before you use it with outside input.

## Statements and loops

A body is one expression, or statements in braces that end with a value:

```fire
def colon(s: Bytes) : u64 := {
  for i in 0..len(s) {
    if s[i] = ':' { return i; }
  }
  len(s)
}

def digits(s: Bytes) : u64 := {
  let n := 0;
  let i := 0;
  while i < len(s) {
    if s[i] >= '0' && s[i] <= '9' { n += 1; }
    i += 1;
  }
  n
}
```

| Statement | Meaning |
|---|---|
| `let x := e;` | begins the name `x`, which ends with its block. It may hide an `x` from outside. If the block then never uses the new one, that is an error, because `x := e;` was probably meant |
| `x := e;` or `x = e;` | changes a name that exists already |
| `x += e;` `-=` `*=` | wrap at 2^64 like `+% -% *%` |
| `x +%= e;` `-%=` `*%=` | explicit spellings of the same wrapping assignments |
| `x /= e;` `%=` | divide or take the remainder. Fire must prove that the divisor is nonzero |
| `push(b, 1);` | assigns the returned buffer to `b`. If a function returns another argument, that name gets the result. `add(b, 1);` with any other result changes `b` too, if `add` does |
| `if c { } else if d { } else { }` | without a value; `if c then a else b` is a value |
| `while c { }` | |
| `for line in lines(s) { }` | every line without its `\n`, as a part of `s`; also `words(s)`, and `split(s, c)` for the parts between the bytes `c` |
| `for x in items(xs) { }` | every number of a list; `bytes(s)`: every byte of a text |
| `let a, b := words(s);` | names the first words; also `split(s, c)`, `lines(s)`, `items(xs)` and `bytes(s)`, including `bytes("AB")`. What is not there is `""` or 0, what is left over is ignored |
| `for i in a..b { }` | `i` from `a` to `b - 1`; `b` is read once; `i += 1;` in the body skips one (if the body sets `i` to 2^64 - 1, the next round has 0) |
| `break;` `continue;` `return e;` `throw E;` | `return` and `throw` leave the function |
| `s += try f(x);` | a `try` may stand inside of a value; without `catch`, its error leaves the function |

For a subtraction that must stay nonnegative, write `left = left - used;`.
Fire rejects it unless the surrounding conditions or the function's requirements
prove that `used <= left`. Both `left -= used;` and `left -%= used;` give
`18446744073709551614` when `left` is 3 and `used` is 5. The same choice
between a proved expression and wrapping assignment applies to addition and multiplication.

`f"{n}: {name}\n"` builds a text: a new `ByteBuf` with the parts one after the other. A value in braces is a `u64`, which is written in decimal, or `Bytes` or a `ByteBuf`. A width follows a colon: `{n:6}` puts spaces in front of a number, `{n:06}` zeros, and `{name:20}` puts spaces behind a text. `{{` and `}}` stand for braces. `append(b, f"...")` writes the parts to `b` without a buffer in between.

A program that reads input is a loop too. See [`examples/stdin.fire`](../examples/stdin.fire) and [`examples/lines.fire`](../examples/lines.fire). [`examples/cookbook`](../examples/cookbook) has an array, sorting, hash map, priority queue, ordered map and 128-bit arithmetic to copy.

## Buffers

A `ByteBuf` is a buffer that grows. It has one owner. A function may read it, change it, or take it away:

```fire
def line(b: ByteBuf, x: u64) : ByteBuf := append(b, f"{x}\n")     -- changes b
def total(xs: ByteBuf) : u64 := { let t := 0; for x in items(xs) { t += x; } t }   -- only reads xs
def take(xs: ByteBuf) : u64 := { let x := last(xs); pop(xs); x }                    -- changes xs and gives a number

def main() : u64 uses [Io] := {
  let xs := byteBuf(0);
  let out := byteBuf(0);
  for i in 0..5 {
    push64(xs, i);
    line(out, total(xs));
  }
  line(out, take(xs));
  print(out)
}
```

- **A call as a statement changes the buffer**: `line(out, 7);` means `out := line(out, 7);`. Inside of an expression, `print(push(b, 1))`, the call takes `b` away, and `let c := push(b, 1);` gives the buffer the name `c`.
- **A function that only reads its buffer borrows it.** The caller keeps the buffer. Reading is `len(x)`, `x[i]`, `x[i..j]`, a loop over it, a value in `f"{x}"`, or handing it to a function that only reads. The compiler finds this out from the body, or you write `Bytes` for the parameter, which also takes texts and parts of them.
- **A fresh buffer needs a destination when the function only borrows its input.** If `reads(b, 3)` only reads `b` and returns a new buffer, write `b := reads(b, 3);` to replace it, `let c := reads(b, 3);` to keep both, or `let _ := reads(b, 3);` to discard the result.
- **A function that changes its buffer hands it back.** After `let n := add(b, 1);` the caller has `b` with the change, whatever `add` returns and however many buffers it changes. The function may also assign to the name, `b := byteBuf(0);`, or change the buffer through other functions. Operands are evaluated from left to right, so `add(b, 1) * 10 + add(b, 2)` is what it looks like. The two buffers of one call must be different ones.
- **It takes the buffer away** if it returns it, gives it another name (`let c := b`), or hands it to a function that takes it away. So do functions that change it and have `throws` or `ensures`, or stand in a contract, a theorem or a parallel loop: these have no way to hand it back. Return the buffer there. If only one branch of an `if` takes a buffer, it is gone behind the `if`.
- A new buffer without a name can be an argument too, `f(push(byteBuf(0), 1))`. It is freed after the call. So is a buffer whose name ends.
- A name for a part, `let s := b[0..4];`, keeps `b` unchanged as long as `s` is used below. A part cannot be returned: return `i` and `j`, or `f"{s}"`, which is a copy.
- No proof is needed that a buffer stays below 2^44 bytes: `byteBuf(n)`, `push`, `append` and `push64` stop the program there, as they do when memory runs out. A function in which `n` is not proved to be below that has no value for contracts and theorems, because it might not return.

## Expressions, texts and the standard library

- The body of a definition is one expression; braces with statements are one too. `let x := e; rest` binds a name, which may be a name that is in use: the new one hides the old one up to the end of `rest`. `let x: u64 := e; rest` checks the type too. `e; rest` runs `e` and goes on. It binds weaker than `if`, and inside the value of a `let` the first `;` ends that value: `let x := (print(s); 3); x`.
- `"text"` is a `Bytes` and `'a'` is the number of one byte. `len(x)`, `x[i]` and `x[i..j]` work on every text and buffer, `set(b, i, v)` changes a byte of a buffer.
- Numbers are decimal (`1_000_000`) or, in versions after 0.0.3.12, hexadecimal (`0xFF`, `0x7ff0_0000_0000_0000`).
- `+ - *` are proved to stay in range. `+% -% *%` wrap at 2^64. `& | ^ << >>` are the operators for `Bit.and`, `Bit.or`, `Bit.xor`, `Bit.shl` and `Bit.shr`, with the precedence of Rust; a shift distance is proved to be below 64.

[`std/std.fire`](../std/std.fire) is the standard library, about 330 lines of checked Fire: input and output, numbers as text, search, lists of numbers, sorting, and maps from texts to numbers. Every program can use it without an import; `fire std` lists it. Fire checks and compiles only the functions that a program uses. A definition of your own with the same name wins, and `std.NAME` still means the one of the library. No function in it asks its caller for a proof. A place outside a text or a list reads as 0. Library packages and `--system` code do not get it. The hash of its maps is fixed, so someone who chooses the keys can make them slow.

An error of the compiler comes with its place and, for the common ones, with help from [`std/help.txt`](../std/help.txt): what the message means, the names closest to an unknown one, and the type of the function in question. `fire check --json` has the same text in `diagnostic`.

A definition may be used above the place where it is defined; the order in the file does not matter. Functions may call themselves and each other, also from a loop. Unless a self-call has a [proved decreasing measure](#loops-that-end), such a function is *partial*, like one with a loop and like every function that calls a partial one: Fire does not prove that it ends. So theorems and contracts cannot use it, and its callers know only its `ensures`. What it promises is proved as usual, and a call in the circle may use the promises of the function that it calls. `partial def` says the same to the reader; the compiler does not need it. A function that calls itself as its last step runs as a loop. Every other call uses about 100 bytes of stack, also between the functions of a circle, so 8 MB are enough for some 50,000 calls inside each other. A deeper recursion ends the program with a segmentation fault: use a loop for work on every byte of a file.

## Contracts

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

`i < n` implies `n` is nonzero and `i + 1` fits in 64 bits. Since `i + 1 ≤ n`, the only time `%` changes the value is when it equals `n`. Fire emits a comparison and reset instead of division. `wraps` proves the reset at the last slot for every positive `u64` size. `advances` proves forward progress everywhere else, ruling out a function that always returns zero.

### Refinements and effects

```fire
type Stop := u64 where self < 8
def next(i: Stop) : Stop uses [] := (i + 1) % 8
def announce(i: Stop) : Stop uses [Console.Write] := printWord(next(i))
#eval announce(7)
```

`Stop` is a reusable, total predicate on `u64`, also callable as `Stop(i)`. Declare it before use. A refined parameter adds a requirement; a refined return adds a postcondition. Theorems can quantify over refined inputs. These are structural constraints, not nominal types. `next(8)` and returning `i + 1` without wrapping both fail before code generation. Foreign callers still get runtime guards.

Definitions are pure by default (`uses []`). `Console.Write` permits `printWord(x)` to print a decimal `u64` and return `x`. Checked native programs can also use `Disk.Read`, `Disk.Write`, `Disk.Test` and `Lock` on POSIX, [`Atomic`](#atomic-counters) on every native target, and [`Files.Read`](../examples/tools/README.md#as-checked-functions) on Apple Silicon and Linux (`linux-x64` and `linux-arm64`). List multiple capabilities with commas. Callers must declare every effect too. `#eval` is a service root; proofs, predicates, contracts and `@parallel` bodies are pure. See [the line](../examples/town.fire), [the dispatcher](../examples/dispatch.fire) and [the film](../film/README.md).

### When a proof fails

`fire check` names the place and the obligation that it could not prove. For a failed proof, Fire also tries to find an input that breaks the function. A report might include the following lines.

```
firec: byte 184: cannot prove call requirement
broken: sum, line 1
  i = 0
  n = 1
  a = 0
  sum(i + 1, n, a + i) requires i <= n && a * 2 = i * (i + 1)
  but it is called with i = 1, n = 1, a = 0
```

- **broken** means that the input meets every `requires`. The report shows what goes wrong when the interpreter runs the function.
- **undecided** means that the search found no such input. The function may be right and the proof too hard, or a `requires` or `ensures` may be too weak to prove the next step. It is not a proof, however many inputs were tried.
- The search only explains a failure. It never makes a check pass. It uses a fixed memory budget and a deterministic sequence of inputs.
- The interpreter stops a trial when it reaches an unsupported operation. System calls, floating point, `Stat` and atomics are among the operations it cannot run.

The search is a second program, `.fire-build/firetry`, built from [`bootstrap/try`](../bootstrap/try/run.fire) and the parser and type checker of the compiler. `fire build`, `run` and `test` show the same explanation. The native Windows driver does not have it yet.

`firetry` runs in unproved `--system` mode. The helper interprets the source without running its system calls. Its own foreign imports on macOS are `alarm`, `atoi`, `calloc`, `exit`, `memcmp`, `memcpy`, `memset`, `read`, `strcmp`, `strlen` and `write`. To inspect the trust manifest for your build, run these commands from the repository root.

```sh
awk -f bootstrap/try/shake.awk bootstrap/try/*.fire bootstrap/*.fire > .fire-build/try.fire
./firec --axioms .fire-build/try.fire --system
nm -u .fire-build/firetry
```

### Runtime checks

A `checks` clause tests a condition each time the function returns. In this example the first call returns 3. The second stops the program with exit code 1 and prints `Fire: check failed in half: result * 2 = x` to standard error.

```fire
def half(x: u64) : u64
  ensures result <= x
  checks result * 2 = x
:= x / 2

#eval half(6)
#eval half(7)
```

A caller can rely on the condition after a successful call. Fire still proves that each test can run safely, including its arithmetic, function calls and reads of owned values. The test runs even if its caller discards the result.

`checks` takes effect **on return**. A clause such as `checks result <= size`
cannot make `size - used` safe inside the function. Both `fire check` and
`fire build` require a proof before accepting the subtraction. The proposed
[`--checked` mode](https://github.com/justrach/firelang/issues/168) for inserting
tests automatically is still experimental and unavailable in this compiler.

- Write `checks` after any `ensures` clauses. Each test runs in declaration order. A recursive function can have its result tested by wrapping the call in another function.
- The native compiler accepts these tests on nonrecursive `def` and `partial def` functions without `decreases`, `throws`, `@parallel` or `@grid`. Contracts and theorems cannot call a function that depends on a runtime test. Packages and `--lib` entries cannot depend on one either.
- `fire check`, `fire build` and `fire test` report each unproved condition. On macOS and Linux, `fire check` and `fire test` also look for an input that breaks it. Finding such an input leaves the runtime check in place. `fire run` prints a diagnostic only when the condition fails.
- `fire axioms` discloses the unproved conditions and `fire_os_stop`, the foreign operation that ends the process. The portable checker behind `fire lint` rejects `checks`.

## What the compiler knows inside of a loop

There are no variables underneath. The compiler turns each loop into a `partial def` that calls itself, an assignment into a `let` that uses the name again, and an `if` with blocks into one value for each name that it changes ([`bootstrap/stmt.fire`](../bootstrap/stmt.fire)). Proofs, ownership and the code generators work on that, so everything on this page about loops as definitions holds for these as well.

- Inside a loop the solver knows its condition, the tests around the place, and what held for names that the loop does not change. `for i in a..b` gives `a <= i && i < b`. Behind `while c` it knows that `c` is false, if `c` compares names, numbers and lengths and neither `break` nor `return` leaves the loop.
- About a name that the loop changes, the compiler finds these facts by itself, and the solver proves them:
  - a counter that goes up stays between its start and the limit: `let j := i; while j < len(s) && ... { j += 1; }`. So `s[i..j]` needs no test behind the loop. Steps of more than one need the room in the test: `while i + 1 < len(s) { ... i += 2; }`;
  - a counter that goes down, `while i > 0 { i -= 1; ... }`, stays below its start;
  - a name that only gets values with a ceiling, like `a = (a + x) % 65521;` or `c & 255`, stays below it;
  - two ends that move towards each other, `while i < j`, and binary search with `(lo + hi) / 2`, stay between their starts;
  - a buffer made with `let b := byteBuf(n);` has `n` bytes, also in and behind loops that `set(b, i, x)`, one in another too, and beside other names that the loops change (not behind an inner loop with `break` that changes other names as well: test `len(b)` there). So a sieve, `for i in 0..n { ... b[i] ... }`, needs no contract;
  - what a test or `requires` said about the name before the loop, if each round keeps it: `if i <= len(s) { while i > 0 { i -= 1; ... s[i] ... } }`.
- Behind the loop these facts hold for the name that the loop returns. That is one name, best a number; if a loop changes several that are used behind it, nothing is known about the others there.
- The limit of a `for` is known in its body, `for j in i..i + w` behind a test `i + w <= n`, and so are the length of a text such as `let d := "0123456789abcdef";` and that `max(w, 1)` is not 0. For other facts about a changed name, test it, or write the loop as a definition with `requires` and `ensures`. The programs in [`tests/language/bounds.fire`](../tests/language/bounds.fire) show what is proved, and [`rejected/bounds.txt`](../tests/language/rejected/bounds.txt) what is not.
- A loop can use 32 names from outside of it, among them those that it changes, and a function can have 32 parameters. Up to eight they stay in registers; put the inner part of a larger loop that has to be fast into a function.
- A part of a text (`Bytes`) cannot be changed in a loop. Keep the numbers `i` and `j`, and take `s[i..j]` inside.
- `for line in lines(s)` is a `while` loop with `lineEnd`, `words` with `skipSpace` and `wordEnd`, `split` with `find`. `for x in items(xs)` asks for `count(xs)` in every round, so it also visits what the body appends to `xs`.
- `fire explain` shows the plan of a loop like that of a definition.
- `fire lint`, `fire wasm` and `fire verify` are separate tools in Python. They read the form with expressions only, no statements in braces.

## Loops with a contract

A **definition as a loop** is the form with a contract: a `partial def` that calls itself in tail position. The compiler turns the call into a jump, so it uses no stack. A buffer that was made for one round is freed before the jump. Only a call that lends a buffer of this round to the next one, as in `go(i - 1, b[0..])`, is a real call, because the buffer has to outlive it. `partial` means that Fire does not prove that the loop ends.

```fire
partial def find(b: Bytes, i: u64, c: u64) : u64
  requires i <= len(b)
  ensures i <= result && result <= len(b)
  ensures result = len(b) || b[result] = c
:= if i = len(b) then i
  else if b[i] = c then i
  else find(b, i + 1, c)
```

- `requires` is the loop invariant. Fire proves it for the first call and for every recursive call, and may use it in the body. Here it makes `b[i]` and `i + 1` safe without extra tests.
- `ensures` states what holds **if the loop returns**. Fire proves it on each return path and may use it for the recursive calls on that path. Callers get it too: after `let i := find(b, 0, 58)`, the test `i < len(b)` is enough for `b[i]`. Without `ensures`, a caller knows nothing about the result.
- State it for a returned buffer as well, such as `ensures len(result) = n`. It saves the caller a length test.
- A loop that throws is slower than one that does not (about 2 times in a loop over bytes), because the result travels with an error word. In a hot loop, return the place of the problem and throw outside.
- A partial definition cannot be called in a contract or theorem, and one with a `MutByteBuf` or `MutStat` parameter cannot have `ensures`. Contracts cannot read the bytes of a `MutBytes`.

### Loops that end

A function can call itself and still be available to theorems. Put a single `decreases` expression after the other clauses. It must be a `u64` or `nat` computed from the parameters. Fire checks that every recursive call satisfies the requirements and strictly reduces this value before using its postconditions.

```fire
def count(b: Bytes, i: u64, x: u64, n: u64) : u64
  requires i <= byteLen(b) && n <= i
  ensures n <= result && result <= byteLen(b)
  decreases byteLen(b) - i
:= if i = byteLen(b) then n else count(b, i + 1, x, if byteGet(b, i) = x then n + 1 else n)
```

Each step increases `i` by one, so the number of remaining bytes decreases. Changing the second argument back to `i` would fail the termination check. In [square_root.fire](../examples/square_root.fire), a binary search decreases the width of an interval instead.

To state an invariant that Fire cannot infer for a `for` or `while` loop,
write the loop as a recursive function. The current grammar puts the invariant
in `requires`. For example, `biggest(s, 0, 0)` starts with a maximum below 256.
At every recursive call, `m` is either the previous maximum or a byte of `s`.

```fire
def biggest(s: Bytes, i: u64, m: u64) : u64
  requires i <= len(s) && m < 256
  ensures result < 256
  decreases len(s) - i
:= if i = len(s) then m else biggest(s, i + 1, if s[i] > m then s[i] else m)
```

The bound `result < 256` also holds for a function that always returns zero.
[maximum_byte.fire](../examples/maximum_byte.fire) adds the stronger promise
`ensures result = greater(m, maxFrom(s, i))`. The function `maxFrom` describes
the largest remaining byte, with zero for an empty suffix. Changing `s[i] > m`
to `s[i] < m` still preserves the range, but Fire rejects the changed loop
because it can no longer prove the equation.

Callers use a loop's explicit postconditions. To describe the value computed by a recursive function, the postcondition itself can refer to a smaller call.

```fire
def above(b: Bytes, i: u64, limit: u64) : u64
  requires i <= byteLen(b)
  ensures result <= byteLen(b) - i
  ensures result = if i = byteLen(b) then 0 else (if byteGet(b, i) > limit then 1 else 0) + above(b, i + 1, limit)
  decreases byteLen(b) - i
:= if i = byteLen(b) then 0 else (if byteGet(b, i) > limit then 1 else 0) + above(b, i + 1, limit)
```

A measured definition cannot call partial code, take part in mutual recursion, declare `throws`, or serve as a map or parallel callback. A termination proof assumes enough stack for non-tail calls and that any external operation returns. The portable checker lacks some native types and may return inconclusive on nonlinear arithmetic. `fire verify` does not replay measured recursion.

## Checked errors and scoped cleanup

```fire
def divide(a: u64, b: u64) : u64 throws [Zero]
  ensures result <= a
:= if b = 0 then throw Zero else a / b

def half(a: u64) : u64 := divide(a, 2)
def safe(a: u64, b: u64) : u64 := try divide(a, b) catch Zero then 0

-- An error can carry a number, and a loop can throw.
partial def digits(s: Bytes, i: u64, x: u64) : u64 throws [BadDigit(u64)] :=
  if i >= len(s) then x
  else if !isDigit(s[i]) then throw BadDigit(i)
  else try digits(s, i + 1, x *% 10 +% (s[i] - '0'))

def main() : u64 uses [Io] :=
  let x := try digits("12x", 0, 0) catch BadDigit(k) then 100 + k % 100;
  let y := try digits("12", 0, 0) catch _ then return eprint("no number\n");
  print(f"{x +% y}\n")
```

The native compiler checks a closed list of up to 32 distinct error names per definition returning `u64`, `bool`, `nat` or an owned `Buffer`. Borrowed views and slices still cannot escape. An error declared as `Name(u64)` carries a number: `throw Name(x)`, and `catch Name(k) then ...` binds it. Such a definition returns `u64` or `bool`. Put `throws` after `uses`, before contracts. `throw` is a return expression; `ensures` constrains successes only. A bare call must be proved unable to fail on that path, as in `half`. Otherwise use `try f(...)` with one `catch Name then expression` per handled case. At a return or `let x := try f(...); rest`, uncaught errors propagate only if declared by the caller. A handler gives the value of the call: after `let x := try f(...) catch Bad then 0; rest`, `x` is 0 and `rest` runs. `catch Bad then return e` leaves the function with `e` instead. `catch _` handles every error without a handler of its own. (Up to 0.0.3.12 a handler in the `let` form always left the function; add `return` to keep that.) A nested call cannot implicitly return from an arbitrary subexpression. Unknown or duplicate cases and unused error declarations are rejected. An inconclusive proof never excuses a missing case.

`defer cleanup; body` evaluates `body` once and then evaluates `cleanup` on success **or** a returned error, innermost first. For instance `let h := acquire(); defer release(h); use(borrow(h))` with an owned `Buffer` lets the checker reject transfers that would leave cleanup without its owner. `with lock(slot) do body` evaluates the key once and releases the slot mutex on either exit. It needs `uses [Lock]`. Neither construct unwinds a process crash or a fatal runtime error.

The implementation uses an internal owned two-word result (`value`, `error`) for `u64` and `bool`, not a reserved scalar value. `nat` uses a disjoint range below the encoded successes without bounding the payload. A `Buffer` carries a private status: the success arm takes the owner and a handled error drops the failed owner. A surrounding owner that only one arm moves is dropped in the other. These are not C scalar exports. Run `./fire run examples/error_payloads.fire` to exercise the payloads (GMP required for `nat`). Error syntax and services are native features, not part of the portable lint, WebAssembly or Lean frontends. Run `./fire run examples/errors.fire` and, with `FIRE_DISK_DIR` unset, `./fire run examples/crash_recovery.fire`. See [storage, fault points and recovery](disk.md).

## Parallel loops over rows and sums

`parRows` splits a `ByteBuf` into rows and gives each row to one worker, so no two threads can write the same byte. `parSum` adds up what the workers return. Run `./fire run examples/rows.fire` from a source checkout.

```fire
partial def brighter(y: u64, row: MutBytes, picture: Bytes, more: u64) : u64
  requires y < 480 && byteLen(picture) = 307200 && byteLen(row) = 640 && more <= 255
:= brighten(row, picture, more, y * 640, 0)

let b := parRows(byteBuf(307200), 480, 640, brighter, a, 100);
let white := parSum(307200, isWhite, b);
```

- `parRows(owner, count, width, worker, shared...)` consumes a `ByteBuf` that nobody reads, calls `worker(i, row, shared...)` for every `i < count`, and returns the owner. `row` is a `MutBytes` over the bytes from `i * width` up to `i * width + width`. Fire proves that `count * width` does not overflow and fits the buffer, and the worker's `requires` for every index and every row of that width. In the caller's proofs the buffer keeps its length; its bytes are unknown until you read them.
- `parSum(count, worker, shared...)` calls `worker(i, shared...)` for every `i < count` and returns the sum of the results modulo 2^64. The sum is the same for any number of threads. Its value is unknown to the prover.
- Up to four shared values follow the worker's name, here and in `parFor`. They are `u64`, `Bytes` or `View`. All workers read the same ones. Fire rejects a shared value that reads the owner itself.
- Workers are ordinary definitions, with the rules of `parFor` below: they use at most `Atomic`, `Files.Read`, `Cli`, `Io`, `Dir` and `Proc`, and the caller declares what they use. Threads start only if work remains after 50 microseconds.

`bench/check_parallel.py` checks the rejected programs, breaks accepted ones on purpose, and compares results with a Python model on x86-64, ARM64 and Windows.

## Atomic counters

When workers need to share words, `parFor` lends one owner to every worker as `Atomics`. Run `./fire run examples/atomics.fire` from a source checkout for a histogram, a running maximum and a first-writer-wins claim.

```fire
def tally(i: u64, counts: Atomics) : u64 uses [Atomic]
  requires len(counts) = 16
:= atomicAdd(counts, i % 16, 1)

def histogram(n: u64) : Buffer uses [Atomic]
  ensures len(result) = 16
:= parFor(buffer(16), n, tally)
```

- `parFor(owner, n, worker, shared...)` consumes a unique, unborrowed owner, calls `worker(i, counters, shared...)` for every `i < n`, and returns the owner when all have finished. The calling thread starts alone and hands out blocks to as many threads as there are processors (at most 16) only if work remains after 50 microseconds, or on Linux if the pace so far predicts 40 more, so a small loop costs no threads and items may take very different times. On Linux these threads are reused by later loops. A loop inside a worker runs on that worker. A worker must not wait for another one: they may run one after the other. Pure ARM64 workers without shared values compile inline to frame-free `RangeFn` loops via `fire_heap_for_range`. The worker is a `(u64, Atomics, shared...) → u64` definition: a `def`, or a `partial def` with loops of its own. It uses at most `Atomic`, `Files.Read`, `Cli`, `Io`, `Dir` and `Proc`, handles every error itself, and requires the caller to declare every service the worker uses. Fire proves its requirements for every index below `n`.
- `parFor(owner, n, worker, threads)` runs on exactly `min(threads, n)` threads, up to 1,024. The calling thread is one of them and each has an 8 MiB stack. Every thread takes one contiguous range of indices, so `parFor(b, n, worker, n)` gives each index its own thread. If the system refuses a thread, the caller runs the remaining indices itself, one after another: an index must not wait for a later index to start. These threads are new ones that only this call uses, so here a worker may wait for another one. See [a parallel `find`](../examples/parallel_walk.fire) for a shared work queue.
- A worker may end the program with `Cli.exit(code)`, and every caller up to `main` then declares `Cli`. An `Io.write` that another thread has begun is completed first, and none begins after that. Otherwise nothing waits for the other threads: they stop wherever they are, and what they have not passed to `Io.write` is lost. If several workers call it, the exit code is that of the first. A program whose work is done saves the time in which the threads give back their memory.
- `atomicWait(c, i, seen)` sleeps until word `i` differs from `seen` and returns the word it saw. It may never return, so only a `partial def` can use it. `atomicWake(c, i)` wakes the sleepers after a change; without it they may sleep through the change. Load the word first and pass that value as `seen`: a change between the two is then never missed.
- `atomicAdd(c, i, x)`, `atomicSub(c, i, x)`, `atomicAnd(c, i, x)`, `atomicOr(c, i, x)`, `atomicXor(c, i, x)`, `atomicMax(c, i, x)`, `atomicMin(c, i, x)` and `atomicSwap(c, i, x)` update word `i` and return its previous value. Addition and subtraction wrap modulo 2^64. `atomicStore(c, i, x)` atomically stores `x` at word `i` and returns `x`. `atomicCas(c, i, expected, desired)` stores `desired` only if the word equals `expected` and returns the previous value, so it succeeded exactly when that equals `expected`. `atomicLoad(c, i)` reads the word. Every index needs a proof that `i < len(c)`.
- `len(c)` and passing `c` to another `(…, Atomics)` function are allowed. `get`, `set`, `borrow`, storing or returning `Atomics`, and atomics in contracts or theorems are rejected. Every caller up to `#eval` declares `uses [Atomic]`.
- Each operation compiles inline (and frame-free in registers on ARM64 when scalar) to sequentially consistent hardware instructions with no lock or runtime call: `LDADDAL`, `LDCLRAL`, `LDSETAL`, `LDEORAL`, `LDUMAXAL`, `LDUMINAL`, `SWPAL`, `CASAL`, `LDAR` and `STLR` on Apple Silicon (using zero-register writeback `xzr` on single pure discarded constant-index RMW workers), an `LDAXR`/`STLXR` loop (`STLR` for stores) on other ARM64 targets, and `XCHG`, `LOCK XADD` or `LOCK CMPXCHG` on x86-64.
- The prover treats every atomic result as unknown, because other workers can change the word at any time. Two loads of the same word are different values. The owner returned by `parFor` keeps its length, but its words are unknown until you read them.

A worker that never returns proves nothing: `parFor` does not return either, so no statement about its result is ever reached. The result of a partial call is an unknown value to the prover, a theorem cannot mention one, and what a worker did to the shared words is unknown after the join.

`bench/check_atomics.py` checks the rejected programs, exact totals under contention, thread counts and the instructions emitted for each target. `bench/check_parallel_walk.py` compares the parallel walk with `find`.

## Arrays of words

Run `./fire run examples/ownership.fire` from a source checkout. Fire proves that the [example](../examples/ownership.fire) returns `42` for every nonzero length if allocation succeeds. Try changing `buffer(n)` in the destination to `input`: the compiler rejects the overlapping read and write before running any workers.

```fire
let input := initialize(buffer(n));
let output := parMap(buffer(n), input, bump);
first(borrow(output))
```

- `buffer(n)` owns `n` zeroed `u64` words. Binding, passing or returning a `Buffer` moves it. `set(b, i, x)` consumes `b` and returns the updated owner. `drop(b)` consumes it early and returns `0`; otherwise Fire frees remaining owners at scope exit, or before the self-call that ends the scope. If only one branch of an `if` moves an owner, the other branch drops it, so it is gone after the `if` either way. `&&` and `||` cannot move an owner. An owner that stands alone among the arguments moves at the call, after all arguments are evaluated: `f(b, len(b))` is fine, `f(set(b, 0, 1), len(b))` is not.
- `len(b)` and `get(b, i)` read a named owner or `View`. `borrow(b)` shares read access for a call or the rest of a `let` scope. Views cannot be returned. A loan that a `let` holds ends after the last expression that mentions the view, or a slice made from it: `let v := borrow(b); let x := get(v, 0); set(b, 1, x)` is fine. Fire checks bounds and rejects moves or writes during a loan.
- `parMap(dst, src, fn)` consumes and returns the destination. It borrows a distinct source of provably equal length. Passing the same buffer twice is rejected.
- `parMapInPlace(owner, fn)` consumes a unique, unborrowed owner and returns it updated without allocating a second buffer. Each worker reads and writes only its assigned indices. Both maps join all workers before returning.

Both maps take a pure, total `u64 → u64` function. Fire must prove its `requires` clauses and parameter refinements for every source element. For example, `all(b, Byte)` justifies passing each word to `invert`:

```fire
type Byte := u64 where self <= 255
def invert(x: Byte) : Byte := 255 - x

def invertBytes(b: Buffer) : Buffer
  requires all(b, Byte)
  ensures all(result, Byte)
:= parMapInPlace(b, invert)
```

`all(buf, predicate)` is a compile-time-only `bool` in `requires`, `ensures` and theorems. Use a named `Buffer` or `View`, or a buffer `result`, and a pure, total `u64 → bool` predicate without preconditions. Fire proves the predicate for every valid index without a runtime scan. Empty buffers satisfy `all`.

Both maps are available in checked native definitions and `#eval`. They do not expose raw pointers, arbitrary heap object graphs or unrestricted threads. See [buffer contracts](../examples/buffer_contracts.fire) and the [safety model](../SECURITY.md).

A loop can take and return a `Buffer`, and can take a `View` or `Atomics`.

### Checked local arrays and slices

The native compiler supports immutable local arrays of up to 256 `u64` values. A `slice` borrows a half-open range without copying. `get` uses a zero-based index within that view. Both operations require proof of their bounds before code generation. Owners and views stay in the current frame and cannot be passed or returned as scalar values. See [examples/slices.fire](../examples/slices.fire).

```fire
def read(i: u64) : u64
  requires i < 2
:= let a := [10, 20, 30];
   let b := slice(a, 1, len(a));
   get(b, i)

#eval read(0)  -- 20
```

## Wrapping `Bit.*` operations

Checked `+`, `-` and `*` on `u64` must prove they stay in range. `Bit.add`, `Bit.sub` and `Bit.mul` are wrapping modulo 2^64 (SMT `bvadd` / `bvsub` / `bvmul`) and compile to `ADD`/`SUB`/`MUL` (ARM64) or `add`/`sub`/`imul` (x64). They sit next to the bitwise ops:

- `Bit.and`, `Bit.or`, `Bit.xor`
- `Bit.shl`, `Bit.shr` (logical; a constant distance below 64 becomes UBFM / SHR)
- `ctz` (count trailing zeros; 64 when the word is 0)

On x64 the scalar backend keeps the left operand in `RAX` and the right operand in `R8+r` with REX.B, so `Bit.mul` is `IMUL RAX, r8` — never `IMUL RAX, RAX`. `bench/check_bit_wrap.py` checks wraparound identities for `Bit.add` / `Bit.sub` / `Bit.mul` and that a frame-free `Float.sqrt` loop emits a legal `fsqrt` (not the unallocated 1-source encoding `0x1E62C000`).

## Rounding of Floats

Each `Float` operation rounds its result to the nearest binary64 (ties to even), on every target. A product inside a sum, as in `Float.add(Float.mul(a, b), c)`, is rounded before the sum, so a `let` that names the product changes nothing and a program gives the same digits on ARM64 and on x64. The prover relies on it: it takes both forms for the same number. No code uses fused multiply-add instructions, which round only once. `bench/check_float_rounding.py` checks sums and differences of products, straight and in loops.

## Byte masks

A byte mask compares 64 bytes of a slice at once and returns one bit for each:

- `byteEqMask(s, i, c)`: bit `j` is set exactly when `s[i + j] = c`. No byte equals a `c` above 255, so the mask is then 0.
- `byteLtMask(s, i, c)`: bit `j` is set exactly when `s[i + j] < c`, unsigned. Every byte is below a `c` above 255, so all 64 bits are then set.

`s` is a named `Bytes` or `MutBytes`. Each call needs a proof of `byteLen(s) >= 64 && i <= byteLen(s) - 64`. Masks of several bytes combine with `Bit.or`, and a range is `Bit.xor(byteLtMask(s, i, hi + 1), byteLtMask(s, i, lo))`.

This loop stores the position of every line end. `m` holds the hits of the block before `i` that are still to be stored: `ctz(m)` is the first one, and `Bit.and(m, Bit.sub(m, 1))` removes it.

```fire
partial def lineEnds(b: Bytes, i: u64, m: u64, out: MutBytes, n: u64) : u64 :=
  if m = 0 then
    if byteLen(b) < 64 || i > byteLen(b) - 64 then n else
    lineEnds(b, i + 64, byteEqMask(b, i, 10), out, n)
  else if byteLen(out) < 8 || n > byteLen(out) - 8 then n else
  let w := byteSet64(out, n, Bit.add(Bit.sub(i, 64), ctz(m)));
  lineEnds(b, i, Bit.and(m, Bit.sub(m, 1)), out, Bit.add(n, 8))
```

It covers whole blocks. Test the last `byteLen(b) % 64` bytes one at a time, or with the block at `byteLen(b) - 64`, whose mask shifted right by `64 - byteLen(b) % 64` holds only the bytes that are left. Keep the loop over blocks and the loop over bits in one function, as here: it then runs in registers. Call the masks in that loop itself, because a helper that takes a slice can be a real call. A literal `c` below 256 is the cheapest, because its vector is set once before the loop.

The number of set bits needs no operation of its own. This runs in registers in the same loop:

```fire
let p := Bit.sub(m, Bit.and(Bit.shr(m, 1), 6148914691236517205));
let q := Bit.add(Bit.and(p, 3689348814741910323), Bit.and(Bit.shr(p, 2), 3689348814741910323));
let r := Bit.and(Bit.add(q, Bit.shr(q, 4)), 1085102592571150095);
let count := Bit.shr(Bit.mul(r, 72340172838076673), 56);
```

To the prover a mask is an unknown word. Two masks of a `MutBytes` are two unknown words, because the bytes can change between them, even when nothing changes. The mask of a `Bytes` depends on the slice, `i` and `c` only, and nothing relates it to `byteGet`. So neither operation can be used in a contract or a theorem, and a value that needs a bound has to be tested: from `m != 0` alone Fire proves `ctz(m) < 64`, which is enough for `byteGet(b, i + ctz(m))`.

`bench/check_byte_masks.py` compares both operations with byte-by-byte C, and [SimdBytes.lean](../proofs/SimdBytes.lean) proves what each bit means for the x64 and the ARM64 instructions.

## Counting a byte

`byteCount(s, i, stop, c)` is the number of bytes of `s[i .. stop)` that equal `c`. `s` is a named `Bytes` or `MutBytes`, and each call needs a proof of `i <= stop && stop <= byteLen(s)`. A `c` above 255 gives 0.

```fire
def lines(b: Bytes) : u64 := byteCount(b, 0, byteLen(b), 10)
```

The prover knows that the result is at most `stop - i`, so a count can be an index or a length without another test. Beyond that it is an unknown word, like a mask: the count of a `Bytes` depends on the slice, `i`, `stop` and `c` only, two counts of a `MutBytes` are two unknown words, and neither can stand in a contract or a theorem.

The call compares 64 bytes at a time (128 on [x86-64-v3](native.md#x86-64-v3)) and never reads outside the range. Its work is a loop of its own: use it once for a long range. In a self-tail loop that calls it directly, the loop keeps its state in the frame, so for a few bytes per step a plain loop is the better choice. `bench/check_byte_masks.py` compares it with byte-by-byte C, and [WideBytes.lean](../proofs/WideBytes.lean) proves why the vector lanes have to be added up every 63 rounds.

## Mixing byte blocks

`simdMix8(d, i, bias, shift, s, j, weight, ...)` writes 64 bytes at offset `i` and returns 0.
Supply 1 to 32 triples `(s, j, weight)`. For each lane `k` from 0 through 63, Fire adds
`bias` and all the products `s[j + k] * weight` modulo 65536, shifts the unsigned sum
right by `shift`, and stores the low byte at `d[i + k]`.

Use a named `MutBytes` parameter for `d` and named `Bytes` parameters for the sources.
The numbers are `u64`, with a literal from 0 through 15 for `shift`. Prove that each
block fits, for example `len(s) >= 64 && j <= len(s) - 64`. Use the operation in a
function body only. This example averages two blocks, rounding halves up.

```fire
def average64(d: MutBytes, a: Bytes, b: Bytes) : u64
  requires len(d) >= 64 && len(a) >= 64 && len(b) >= 64
:= simdMix8(d, 0, 1, 1, a, 0, 1, b, 0, 1)
```

## Changes that can affect old programs

Changes after 0.0.3.12 that can affect old programs: a handler after `let` gives a value (add `return` to leave the function), and names of the library are known everywhere, so a misspelled name can mean one of them. Nothing changes for a `def` that is total: only a `def` that calls a loop, which was refused before, counts as partial.

Up to 0.0.3.12 a loop that lent a buffer parameter to its own next round freed the buffer first, so the next round read memory that was gone, in a program that had passed all checks. Such programs should be compiled again.
