"""Rebuild the standalone macOS experiment and reproduce the nine edit pairs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import random
import runpy
import subprocess

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)
WORK = Path(".work")
WORK.mkdir(exist_ok=True)
os.environ.update(TMPDIR=str(WORK.resolve()), CLANG_MODULE_CACHE_PATH=str((WORK/"cache").resolve()))
BINARY = WORK / "diff"
MODES = ("retained","memcmp","neon","ready","copy","full")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def prepare(repo, live):
    driver_path=live/"bootstrap/live/driver.py"
    driver=runpy.run_path(str(driver_path))
    assert '(read_source(source) + b"\\n#std\\n" + read_source(STD))[:LIMIT]' in driver_path.read_text()
    read=driver["read_source"]
    std=read(driver["STD"])
    saved=ROOT/"pairs.json"
    pinned=json.loads(saved.read_text())
    pairs=[]
    for tool in ("fdu","ffd","fjq"):
        matched=[pair for pair in pinned["pairs"] if pair["edit"].startswith(tool+"-")]
        rows=[matched[0]["old"]]+[pair["new"] for pair in matched]
        if len(rows)!=4: raise ValueError(tool)
        original=WORK / f"{tool}.fire"
        for i,row in enumerate(rows):
            revision=row["revision"]
            raw=subprocess.check_output(["git","-C",str(repo),"show",f"{revision}:examples/tools/pure/{tool}.fire"])
            if sha(raw)!=row["source"]: raise ValueError((tool,revision,sha(raw)))
            original.write_bytes(raw)
            snapshot=(read(original)+b"\n#std\n"+std)[:driver["LIMIT"]]
            file=WORK/f"{tool}-{i}.source"
            file.write_bytes(snapshot)
            item=dict(revision=revision,source=sha(raw),expanded=sha(snapshot),bytes=len(snapshot),file=str(file))
            if i:
                offset=next((j for j,(x,y) in enumerate(zip(before,snapshot)) if x!=y),min(len(before),len(snapshot)))
                pairs.append(dict(edit=f"{tool}-{i}",old=previous,new=item,offset=offset))
            before=snapshot
            previous=item
    manifest=dict(std_sha256=sha(std),limit=driver["LIMIT"],pairs=pairs)
    if manifest!=pinned:
        raise ValueError("Expanded sources differ from recorded pairs.json")
    return pairs


def validate(pairs):
    subprocess.run(["xcrun","clang","-O3","-fobjc-arc","-arch","arm64","-Wall","-Wextra","-Werror",
                    "-framework","Foundation","-framework","Metal","diff.m","-o",BINARY],check=True)
    cmd=[BINARY,"check"]
    for p in pairs: cmd.extend([p["old"]["file"],p["new"]["file"],str(p["offset"])])
    subprocess.run(cmd,check=True)


def measure(pairs, rounds):
    if rounds<1: raise ValueError(rounds)
    rng=random.Random(20261227)
    with (ROOT/"results.jsonl").open("w") as out:
        for session in range(rounds):
            tasks=[(mode,p) for p in pairs for mode in MODES]
            rng.shuffle(tasks)
            for order,(mode,p) in enumerate(tasks):
                res=subprocess.check_output([BINARY,mode,p["old"]["file"],p["new"]["file"]],text=True,timeout=30)
                offset,ns,setup,copy=map(int,res.split())
                if offset!=p["offset"] or ns<=0:
                    raise RuntimeError((session,mode,p["edit"],offset,ns,p["offset"]))
                record=dict(session=session+1,order=order,mode=mode,edit=p["edit"],offset=offset,ns=ns)
                if mode=="full":
                    record.update(setup_ns=setup,buffer_ns=copy,first_command_ns=ns-setup-copy)
                print(json.dumps(record),file=out,flush=True)
            print(f"Finished round {session+1}/{rounds}",flush=True)


if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("repo",type=Path)
    ap.add_argument("--live",type=Path)
    ap.add_argument("--rounds",type=int,default=0)
    ap.add_argument("--prepare-only",action="store_true")
    args=ap.parse_args()
    pairs=prepare(args.repo,args.live or args.repo)
    print([(p["edit"],p["offset"]) for p in pairs],flush=True)
    if args.prepare_only: raise SystemExit(0)
    validate(pairs)
    if args.rounds: measure(pairs,args.rounds)
