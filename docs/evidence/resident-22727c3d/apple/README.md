# Apple silicon probes

These standalone development programs compare CPU and Metal implementations of three operations. They do not run inside Fire or supply proof answers to the compiler. Use a full Fire Git clone with Python 3, Apple silicon and Xcode with the Metal tools. Run from the repository root, replacing `$apple` with this directory. Choose a fresh output directory for each command.

```sh
python3 -B "$apple/replay.py" /tmp/fire-source-pairs --prepare-only
python3 -B "$apple/replay.py" /tmp/fire-source-run
```

The first command verifies the nine historical edit pairs in [pairs.json](metal_diff/pairs.json) without running benchmarks. The second measures the first changed byte. The script extracts the source reader and standard library from revision `5fef2a445fbc77e95931ff25f452473ab5fd5021` so local edits cannot change the comparison.

The other two probes require the original private trace archive. The following command runs all three probes on the machine that recorded it. Add `--prepare-only` to validate just the inputs.

```sh
python3 -B "$apple/replay.py" /tmp/fire-apple-run \
  --traces .fire-build/reports/resident-metal-5fef2a44/inputs
```

The trace directory contains `hits/` and `scans/`. Each has nine files named `{fdu,ffd,fjq}-{1,2,3}.bin`, optionally zlib-compressed with a `.z` suffix. [Trace sizes and digests](traces.json) identify the input bytes. Lookup files contain 65,536 table records followed by requests. Each record holds a 32-byte key and one answer byte. Scan files contain repeated little-endian 32-bit lengths followed by that many bytes of proof text.

Each probe writes `results.jsonl` in its own output subdirectory. The lookup and scan probes assume all queries for an edit are available together. Their elapsed times include waiting for results. The GPU kernel interval alone cannot predict a checked build time.
