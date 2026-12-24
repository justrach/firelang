# Fire cookbook

Six small blocks to copy into your own program, for what the [standard library](../../std/std.fire) lacks. The library already has lists of numbers, `sort`, `sortRows`, maps with texts as keys and numbers of 128 bits (`fire std`). Each file explains its functions, cost and limits in its first lines, then comes the block, then an example program.

| File | What it adds | Functions | Cost |
|---|---|---|---|
| [words.fire](words.fire) | Lists of `u64`: how to use those of the library, and a few more functions | `wordsMake`, `wordsGet`, `wordsLast`, `wordsLowerBound` | O(1); `wordsMake` O(n), `wordsLowerBound` O(log n) |
| [sort.fire](sort.fire) | Stable radix sort of pairs by key | `sortPairs` | O(n) for every input |
| [map.fire](map.fire) | Hash map from `u64` to `u64` | `mapNew`, `mapSet`, `mapAdd`, `mapRemove`, `mapGet`, `mapHas`, `mapSize`, `mapKey`, `mapValue` | O(1) on average |
| [queue.fire](queue.fire) | Priority queue of pairs, the smallest key first | `queueNew`, `queuePush`, `queuePop`, `queueKey`, `queueValue`, `queueSize` | O(log n); reading the first pair O(1) |
| [ordered.fire](ordered.fire) | Map with keys in ascending order: next, previous, nearest key | `ordNew`, `ordSet`, `ordRemove`, `ordGet`, `ordFind`, `ordAtLeast`, `ordAtMost`, `ordNext`, `ordPrev`, `ordKey`, `ordVal`, `ordSize` | O(log n) on average |
| [wide.fire](wide.fire) | Numbers of 128 bits: sum, difference, order and quotient | `wideAddHigh`, `wideSubHigh`, `wideLess`, `wideDivHigh` | O(1) |

The hash of `map.fire` and `ordered.fire` is fixed. Someone who chooses the keys can make each call take O(n), so do not use these two for keys from people you do not trust. `map.fire` has functions with the same names as the maps of the library. They hide those, which you can still call as `std.mapGet` and so on.

## Copy a block

Copy everything above the line `-- Example and test`. The blocks do not need each other, and all six fit into one program.

This program uses two blocks. Save it as `most.fire`:

```fire
-- The ten most frequent numbers of the input, each with its count.
def main() : u64 uses [Io] := {
  let m := mapNew();
  for x in items(numbers(readStdin())) { mapAdd(m, x, 1); }
  -- The queue gives the smallest key first, so the key is 2^64 - 1 minus the count.
  let q := queueNew();
  for i in 0..mapSize(m) { queuePush(q, 0xffffffffffffffff - mapValue(m, i), mapKey(m, i)); }
  let b := byteBuf(0);
  for i in 0..min(queueSize(q), 10) {
    append(b, f"{queueValue(q)} {0xffffffffffffffff - queueKey(q)}\n");
    queuePop(q);
  }
  print(b)
}
```

Put the parts together, in the root directory of the repository:

```sh
for f in map queue; do sed '/^-- Example and test/,$d' examples/cookbook/$f.fire; done > top.fire
cat most.fire >> top.fire
```

```sh
./fire build --release top.fire -o top
printf '3 1 3 2 1 3\n' | ./top
```

It prints:

```text
3 3
1 2
2 1
```

`python3 -B bench/check_cookbook.py` compares all six blocks and the program above with Python.
