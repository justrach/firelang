# Count matching lines with Metal

Search one file for several literals on an Apple Silicon Mac with macOS 26 or later and a Metal 4 device. Run these commands from the root of a trusted Fire checkout. The program compiles [count.metal](count.metal) from that directory at startup.

```sh
mkdir -p .fire-build/metal-search
./fire build --release examples/metal-search/count.fire -o .fire-build/metal-search/count
.fire-build/metal-search/count examples/tools/pure/fgrep.fire 'partial def' 'byteGet' 'no such literal @@'
python3 -B examples/metal-search/check.py .fire-build/metal-search/count
```

The program prints one line count per pattern in argument order. Each line contributes at most once to each count, even when matches overlap. Patterns are case-sensitive byte strings of 1 to 256 bytes. LF separates lines, NUL cannot appear in an argument, and a final line without LF counts. A zero count succeeds.

Use a regular file smaller than 4 GiB that fits the device's buffer limit. Keep it unchanged while the program is running. Empty files produce zeros without opening Metal.

## What runs on the GPU

[Fire](count.fire) maps the input once and reuses the Metal pipeline and buffers across queries. The shader examines possible starting positions in parallel. Each group owns 1,024 positions and can read ahead to finish a match. It returns one 32-bit word with the count, whether it saw a newline, and whether the first and last fragments matched. Fire combines those summaries in file order so a long line spanning many groups counts once.

For a nonempty input the program checks the number of Metal 4 dispatches. Fire checks the host code. The shader, file mapping, and Metal driver are outside that proof. The test compares the output with literal byte searches on the CPU.

This experiment explores repeated searches over large inputs. Pipeline setup, synchronization, and reading the file can outweigh the work saved on a small search. It implements only literal counts. The five standalone CLI tools keep their standard runtime, and the [Blood comparison](../../docs/blood-dev-macos.md) excludes this example.
