# One Billion Row Challenge

[The task](https://github.com/gunnarmorling/1brc): read lines like `Hamburg;12.0`, then print the least, the mean and the largest temperature of each name, sorted by name. `1brc.fire` is ordinary checked Fire: no C helper, no assembly, no `--system`. Its imports are `runtime/os.c` and `runtime/heap.c`.

```sh
./firec build --release bench/1brc/1brc.fire -o 1brc && ./1brc measurements.txt
python3 -B bench/check_1brc.py                        # against an exact Python version; CI runs this
python3 -B bench/1brc/run.py --blood PATH/TO/blood    # against C, Rust and Blood
```

The C, Rust and Blood programs that `run.py` compares with, and the generator of the file, are those of [Blood's repository](https://github.com/anomalyco/blood/tree/main/bench/1brc). They are not copied here.

## Results

[See the Fire 0.0.3.13 run on Apple Silicon](../../docs/measurements-0.0.3.13.md#weather-aggregation). It uses 3,746,704 daily temperature readings and checks every station against an integer reference. The input and hardware differ from the earlier comparison.

### Earlier Linux comparison

100 million rows (1.4 GB in memory, a tenth of the challenge) on an Intel Xeon at 2.3 GHz with 4 processors, median of 5 runs, December 2026. Fire at commit `b50267b`, gcc 13.3.0 `-O3`, rustc 1.100.1, Blood 0.0.19.

| | 4 processors | 1 processor | 1 processor, relative to Blood |
|---|---:|---:|---:|
| Blood | 139 ms | 514 ms | 1.00× |
| Fire | 202 ms | 714 ms | 1.39× |
| Rust | 206 ms | 765 ms | 1.49× |
| C | 210 ms | 797 ms | 1.55× |

On four processors Fire is level with C and Rust, on one it is 10% and 7% faster. Blood is the fastest: Fire takes 1.4 to 1.5 times as long. The programs are written in different ways, so this compares programs and not only compilers. Use the Blood checkout that belongs to the installed Blood release: its program uses parts of the language that change between releases.

## How it works

`parRows` gives each segment of the mapped file a table of its own. One thread adds the tables, sorts the names and prints. The loop over the rows works on three places of the file in turn, so that the processor can overlap them, and stays in registers. It compares names up to 31 bytes exactly and without a jump that depends on their length. Longer names, and names with the byte 0xbb, take a slower way.

Limits: at most 12,000 different names, else exit status 2. The challenge has at most 10,000.
