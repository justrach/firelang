"""Restore the isolated resident sources. This never builds or installs a compiler."""
import argparse
import hashlib
import importlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
INPUTS = json.loads((HERE / "inputs.json").read_text())
STUDIES = json.loads((HERE / "experiments.json").read_text())


def check(condition, message):
    if not condition:
        raise ValueError(message)


def profiles():
    folder = HERE / "profiles"
    records = [json.loads(line) for line in (folder / "records.jsonl").read_text().splitlines()]
    order = json.loads((folder / "order.json").read_text())
    return {key: "\n\n".join(records[i] for i in ids) for key, ids in order.items()}


def manifest(tree, expected):
    files = {}
    for path in sorted(tree.rglob("*")):
        check(not path.is_symlink(), path)
        if path.is_file() and path != tree / "source.json":
            files[path.relative_to(tree).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    raw = (json.dumps(files, indent=2) + "\n").encode()
    check(hashlib.sha256(raw).hexdigest() == expected, f"Source mismatch in {tree.name}")
    (tree / "source.json").write_bytes(raw)


def parent(tree, data):
    tree.mkdir(mode=0o700)
    blobs = INPUTS["blobs"]
    pinned = INPUTS["revision"]
    query = "".join(f"{pinned}:{name}\n" for name in blobs)
    raw = subprocess.check_output(["git", "cat-file", "--batch"], cwd=HERE, input=query.encode())
    stream = io.BytesIO(raw)
    for name, digest in blobs.items():
        header = stream.readline().decode().split()
        check(header[:2] == [digest, "blob"], f"Missing or changed {pinned}:{name}")
        target = tree / name
        check(target.resolve().is_relative_to(tree), name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(stream.read(int(header[2])))
        check(stream.read(1) == b"\n", name)
    check(not stream.read(), "Unexpected Git output")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_CEILING_DIRECTORIES"] = str(tree.parent)
    subprocess.run(["git", "apply", "-p2", "--unidiff-zero", HERE / "parent.patch"],
                   cwd=tree, env=env, check=True)
    (tree / "bootstrap/live_ir/training.txt").write_text(data["parent"])
    for path in tree.rglob("*"):
        if path.suffix == ".sh" or path.name in ("fire", "firec", "fire-edit"):
            path.chmod(0o700)
    manifest(tree, INPUTS["manifest"])


def restore_options(name, base, root, options, data):
    # Modules such as mail and orderfront have different meanings between studies.
    src = root / "changes" / name
    shutil.copytree(HERE / "changes" / name, src)
    for key, text in data.items():
        if key.startswith(name + "/"):
            path = root / "changes" / key
            check(path.resolve().is_relative_to(src), key)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
    spec = STUDIES[name]
    sys.path.insert(0, str(src))
    try:
        for tag in options:
            tree = root / f"{name}-{tag}"
            shutil.copytree(base, tree)
            args, expected = spec["options"][tag]
            for arg in args:
                if spec["module"]:
                    importlib.import_module(spec["module"]).apply(tree, arg)
                else:
                    importlib.import_module(arg).apply(tree)
            if name == "layout":
                profile = tree / "bootstrap/live_ir/training.txt"
                text, _ = importlib.import_module("refresh").combine(profile.read_text(), tag)
                profile.write_text(text)
            manifest(tree, expected)
    finally:
        sys.path.pop(0)
        for path in src.glob("*.py"):
            sys.modules.pop(path.stem, None)


def main():
    if not __debug__:
        sys.exit("Run without -O. The overlays use assertions.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("study", choices=["check", "parent", *STUDIES])
    parser.add_argument("destination", nargs="?", type=Path)
    parser.add_argument("--mode", choices=["m0", "m1", "m2", "m3"])
    args = parser.parse_args()
    dest = args.destination
    if args.study == "check":
        if dest or args.mode:
            parser.error("check takes no other arguments")
    else:
        if not dest or bool(args.mode) != (args.study != "parent"):
            parser.error("Choose a new destination and specify --mode for a study only")
        dest = dest.absolute()
        if dest.is_symlink() or dest.exists():
            parser.error("The destination already exists")
    os.umask(0o077)
    with tempfile.TemporaryDirectory(dir=dest.parent if dest else None) as tmp:
        root = Path(tmp).resolve()
        tree = root / "parent"
        data = profiles()
        parent(tree, data)
        if args.study == "check":
            results = json.loads((HERE / "timings/studies.json").read_text())
            check(STUDIES.keys() == results.keys(), "Study list differs from timing records")
            print("Verified parent")
            for name, study in STUDIES.items():
                check(study["options"].keys() == results[name]["unmet"].keys(), name)
                with tempfile.TemporaryDirectory(dir=root) as sub:
                    restore_options(name, tree, Path(sub), study["options"], data)
                print(f"Verified {name} ({len(study['options'])} variants)")
        else:
            if args.mode:
                restore_options(args.study, tree, root, [args.mode], data)
                tree = root / f"{args.study}-{args.mode}"
            check(not dest.is_symlink() and not dest.exists(), dest)
            tree.rename(dest)
            print(f"Verified and restored sources to {dest}")


if __name__ == "__main__":
    main()
