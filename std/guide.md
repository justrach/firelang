# Fire in one page

A program reads its input, computes and writes text:

```fire
-- Print each line of standard input that is not empty with its number, and at the end the sum of all numbers in it.
def main(): u64 uses [Io] := {
  let s := readStdin();
  let b := byteBuf(0);
  let n := 0;
  let sum := 0;
  for line in lines(s) {
    if len(line) = 0 { continue; }
    n += 1;
    for x in items(numbers(line)) { sum += x; }
    append(b, f"{n}: {line}\n");
  }
  append(b, f"sum {sum}\n");
  print(b)
}
```

- **Statements** end with `;`. `let x := e;` begins a name, `x := e;` changes it, and so do `x += e;`, `-=`, `*=`, `/=`,
  `%=`. `if c { ... } else if d { ... } else { ... }`, `while c { ... }`, `for i in a..b { ... }` without `b`, `break;`,
  `continue;`, `return e;`. A function ends with its value, without `;`. A `let` in a block begins a name that ends with
  the block; to change a name from outside, leave out the `let`. Comments start with `--`. The order of definitions is free.
- **Loops over data**: `for line in lines(s) { ... }`, `for w in words(s)`, `for field in split(s, ',')`: each a part of the
  text. `for c in bytes(s)`: each byte. `for x in items(xs)`: each number of a list.
- **Several names**: `let op, name, amount := words(line);` names the first parts, also with `split(s, ',')`, `lines(s)`
  and `items(xs)`. A part that is not there is `""`, a number 0.
- **Texts with values**: `f"{n}: {name}\n"` is a new `ByteBuf`. In the braces stands a number or a text of any kind,
  `{count(xs)}`, `{s[i..j]}`. `{n:6}` has at least 6 places, `{n:02}` zeros in front, `{name:20}` spaces behind. `{{` is a
  brace. Write it as `append(b, f"...");`, `print(f"...")` or `return f"...";`.
- **Values**: `if c then a else b`, or `if c { a } else { b }`. A function can also be one expression:
  `def half(x: u64): u64 := x / 2`.
- **Types**: `u64` for all numbers and bytes, `bool`, `Bytes` (text to read), `ByteBuf` (a buffer that grows; also for
  lists of numbers and for maps), `nat`. No structs, tuples, floats or generics. To give several numbers back, return a
  list: `push64(push64(byteBuf(0), a), b)`. `'a'` is a number, `"abc"` is `Bytes`. Escapes: `\n \t \r \0 \\ \" \'`.
- **Operators**: `+ - * / %`, `+% -% *%`, `& | ^ << >>`, `= != < <= > >=`, `&& || !`. A negative number is `0 -% x`; the
  library calls that signed.
- **Proofs**: before it builds, Fire proves that no `+ - *` overflows, no index is outside and no divisor is 0. It uses the
  conditions around: `while i < len(s) { ... s[i] ... i + 1 ...}`, `if d != 0 { ... x / d ... }`, or
  `requires i < len(s)` at the function. Or avoid the question: `+= -= *=` and `+% -% *%` wrap at 2^64 and need no proof,
  `at(s, i)` and `item(xs, i)` are 0 outside.
- **Without a proof**: `fire run --checked FILE` and `fire build --checked FILE` accept a place without a proof. The program
  tests it when it runs and stops there: `stopped at line 7, column 12: index 5 is outside, the length is 5`. With it
  `+= -= *=` do not wrap either, and `at`, `item`, `setAt`, `setItem`, `last` and `pop` stop if the place does not exist, so
  it also finds mistakes in a program that builds without it. `+%= -%= *%=` always wrap; `atOr(s, i, d)` and
  `itemOr(xs, i, d)` are `d` outside.
- **Buffers**: `push(b, x);` changes `b`. A function of yours may change its `ByteBuf` parameters too, and the caller has
  them behind the call: `def add(b: ByteBuf, x: u64): u64 := { push(b, x); len(b) }`, then `let n := add(b, 7);`. One that
  returns its buffer is a statement, `line(b, 7);`; within an expression, `print(push(b, x))`, it takes `b` away. So does
  a function that names its buffer anew, `let c := b;`, and one with `throws` or `ensures`, if they change it.
- **Parts**: `s[i..j]` is a part of a text, without a copy. Fire has to prove `i <= j` and `j <= len(s)`. It knows that
  `lineEnd`, `wordEnd`, `skipSpace`, `find`, `findText` and `numberEnd` give a place from `i` to `len(s)`, so this needs no test:
  `let e := wordEnd(s, 0); let i := skipSpace(s, e); let t := s[i..wordEnd(s, i)];`. It also follows loops
  like `let j := i; while j < len(s) && s[j] != ',' { j += 1; }`, `while i > 0 { i -= 1; ... s[i] ... }`, `for j in i..i + w`
  behind a test `i + w <= n`, two ends that meet, and binary search. `let b := byteBuf(n);` has `n` bytes, so
  `for i in 0..n { if b[i] = 0 { set(b, i, 1); } }` is fine. Only behind other arithmetic, cut: `let j := min(j, len(s));`.
  A part cannot be returned: return `i` and `j`, or `f"{t}"`, which is a copy.
- **Input and output** need `uses [Io]` at the function and all its callers. The result of `main` is the exit status.
- **Errors**: `def f(x: u64): u64 throws [Empty, Bad(u64)] := { if x = 0 { throw Empty; } ... throw Bad(x); ... }`.
  The caller handles them, `let n := try f(x) catch Bad(k) then k catch _ then 0;`, leaves the function,
  `catch Empty then return 1;`, or declares the same `throws` and hands them on: `let n := try f(x);`, `sum += try f(x);`.
  A function that throws returns a number or a `bool`, no `ByteBuf`.
- **Files, arguments, threads**: `let f := try openFile("a.txt") catch _ then return eprint("no a.txt\n");` and
  `readAll(f, byteBuf(0))`. With `uses [Cli, Io]`: `if 1 < Cli.argc() { let name := Cli.arg(1); ... }`.
  `parRows` and `parSum` run a function on all processors, see `fire std thread`.
- **Speed**: programs are native code. A round of a simple loop over a text or a list takes 1 to 3 nanoseconds, so take the
  simple algorithm if it has less than 10^9 steps. Two numbers below 2^32 fit into one, `a << 32 | b`: so `sort`,
  `lowerBound` and `heapPush` work for pairs too.
- **Recursion** needs nothing special: functions may call themselves and each other, also in a loop. It uses the stack,
  so take a loop for every byte or line of a file.
- **Contracts**: after the signature `requires i <= len(s)` and `ensures result <= len(s)`. A caller knows only the
  `ensures` of a function with a loop. `theorem small(x: u64) : f(x) < 9 := by decide` is proved for every x.

The library, without an import (`fire std` lists it, `fire std WORD` searches it):

| For | Functions |
|---|---|
| Input, output | `readStdin()`, `print(s)`, `eprint(s)`: `print` returns 0 if all went well |
| Numbers to text | `f"{x}"`, `f"{x:6}"`, `pushNumber(b, x)`, `pushSigned(b, x)`, `pushHex(b, x, digits)` |
| Text to numbers | `number(s, i)`, `numberEnd(s, i)`, `signed(s, i)`, `numbers(s)` and `signedNumbers(s)` (lists), `parseNumber(s)` |
| Walk through text | `lineEnd(s, i)`, `skipSpace(s, i)`, `wordEnd(s, i)`, `find(s, i, c)`, `findText(s, i, t)`: a place, `len(s)` if none |
| Compare | `equal(s, t)`, `startsWith(s, t)`, `compare(s, t)`: 0 less, 1 equal, 2 greater |
| Build text | `byteBuf(0)`, `push(b, c)`, `append(b, s)`, `pushMany(b, c, n)`, `setAt(b, i, c)` |
| Lists of numbers | `byteBuf(0)`, `push64(xs, x)`, `count(xs)`, `item(xs, i)`, `itemOr(xs, i, d)`, `setItem(xs, i, x)`, `addItem(xs, i, x)`: adds x, a shorter list grows, `insertItem(xs, i, x)`, `removeItem(xs, i)`, `last(xs)`, `pop(xs)` |
| Sort | `sort(xs)`, `sortRows(xs, w)` for rows of w numbers, `sortTexts(s, xs, w)` for texts `s[a..b]` |
| Search a sorted list | `lowerBound(xs, x)`: how many are less than x, `upperBound(xs, x)`: how many are at most x |
| Smallest first | `heapPush(h, x)`, `item(h, 0)` is the smallest, `heapPop(h)` takes it away; begin with `byteBuf(0)` |
| Above 64 bits | `mulHigh(a, b)`, `divWide(h, l, d)`, `modWide(h, l, d)`, `mulMod(a, b, m)`, `powMod(a, e, m)`, `pushWide(b, h, l)` |
| Maps, text to number | `byteBuf(0)`, `mapAdd(m, key, x)`, `mapSet(m, key, x)`, `mapGet(m, key)`, `mapFind(m, key)`, `mapCount(m)` |
| Names to 0, 1, 2, ... | `mapNew(m, key)` gives a new key the next number, `mapGet(m, key)` tells it: its place in lists about the keys |
| Go through a map | `mapNext(m, 0)`, `mapByKey(m)`, `mapByValue(m)`, `pushKey(b, m, e)`, `mapValue(m, e)` for an entry e |
| Others | `isDigit(c)`, `isLetter(c)`, `isSpace(c)`, `toLower(c)`, `toUpper(c)`, `min(a, b)`, `max(a, b)` |

Count the words of a text, and go through the entries of a map:

```fire
def counts(s: Bytes): ByteBuf := {
  let m := byteBuf(0);
  for w in words(s) { mapAdd(m, w, 1); }
  m
}

def main(): u64 uses [Io] := {
  let m := counts(readStdin());
  let b := byteBuf(0);
  for e in items(mapByKey(m)) {
    pushKey(b, m, e);
    append(b, f" {mapValue(m, e)}\n");
  }
  print(b)
}
```

`fire run FILE.fire` checks, builds and runs. An error names the place and says what to do.
