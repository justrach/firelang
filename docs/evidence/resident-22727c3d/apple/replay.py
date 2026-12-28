"""Recreate source pairs from Git and optionally unpack pinned proof traces."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import zlib

HERE = Path(__file__).resolve().parent
BASE = "5fef2a445fbc77e95931ff25f452473ab5fd5021"


def unpack(traces, output):
    for rel, (size, expected) in json.loads((HERE / "traces.json").read_text()).items():
        path = traces / rel
        if path.exists():
            raw = path.read_bytes()
        else:
            raw = zlib.decompress(Path(str(path) + ".z").read_bytes())
        if len(raw) != size or hashlib.sha256(raw).hexdigest() != expected:
            raise ValueError(f"Wrong trace for {rel}")
        dst = output / rel
        dst.parent.mkdir(exist_ok=True)
        dst.write_bytes(raw)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New directory for this replay")
    parser.add_argument("--traces", type=Path, help="Captured hits/ and scans/ directories")
    parser.add_argument("--prepare-only", action="store_true", help="Check inputs without building or timing")
    args = parser.parse_args()
    repo = Path(subprocess.check_output(["git", "rev-parse", "--show-toplevel"], text=True).strip())
    out = args.output.resolve()
    out.mkdir()
    py = [sys.executable, "-B"]
    for rel in ("bootstrap/live/driver.py", "std/std.fire"):
        path = out / rel
        path.parent.mkdir(parents=True)
        path.write_bytes(subprocess.check_output(["git", "show", f"{BASE}:{rel}"], cwd=repo))
    if args.traces:
        unpack(args.traces, out)
    diff = out / "metal_diff"
    shutil.copytree(HERE / "metal_diff", diff)
    cmd = py + ["run.py", str(repo), "--live", str(out)]
    if args.prepare_only:
        subprocess.run(cmd + ["--prepare-only"], cwd=diff, check=True)
        return
    if args.traces:
        for name, extra in (("metal_hits", ["../hits", "7"]), ("metal_scan", [])):
            folder = out / name
            shutil.copytree(HERE / name, folder)
            with (folder / "results.jsonl").open("w") as results:
                subprocess.run(["sh", "run.sh", *extra], cwd=folder, stdout=results, check=True)
        hits = out / "metal_hits"
        with (hits / "results.jsonl").open() as rows:
            subprocess.run(py + ["summary.py"], cwd=hits, stdin=rows, check=True)
    subprocess.run(cmd + ["--rounds", "9"], cwd=diff, check=True)
    subprocess.run(py + ["summarize.py"], cwd=diff, check=True)


if __name__ == "__main__":
    main()
