"""Verify and summarize without rebuilding or dispatching GPU work."""
import json
from pathlib import Path
from statistics import median

root=Path(__file__).resolve().parent
modes=["retained","memcmp","neon","ready","copy","full"]
manifest=json.loads((root/"pairs.json").read_text())
edits={p["edit"]:p["offset"] for p in manifest["pairs"]}
lines=[json.loads(row) for row in (root/"results.jsonl").read_text().splitlines()]
sessions=sorted(set(r["session"] for r in lines))
if not sessions or len(edits)!=9: raise ValueError("Incomplete inputs")
samples={}
slots=set()
for r in lines:
    k=(r["session"],r["mode"],r["edit"])
    slot=(r["session"],r["order"])
    if (k in samples or r["mode"] not in modes or r["offset"]!=edits[r["edit"]] or
        slot in slots or not 0<=slot[1]<len(edits)*len(modes) or r["ns"]<=0):
        raise ValueError(r)
    if r["mode"]=="full" and r["setup_ns"]+r["buffer_ns"]+r["first_command_ns"]!=r["ns"]:
        raise ValueError(r)
    samples[k]=r["ns"]
    slots.add(slot)

by_edit={e:{m:median(samples[s,m,e] for s in sessions) for m in modes} for e in edits}
totals={m:[sum(samples[s,m,e] for e in edits) for s in sessions] for m in modes}
timing={m:dict(edit_median_ns=median(r["ns"] for r in lines if r["mode"]==m),
               nine_edit_rounds_ns=totals[m],round_median_ns=median(totals[m]),
               faster_than_retained=sum(by_edit[e][m]<by_edit[e]["retained"] for e in edits))
        for m in modes}
setup={k:median(r[k] for r in lines if r["mode"]=="full")
       for k in ("setup_ns","buffer_ns","first_command_ns")}
summary=dict(rounds=len(sessions),samples=len(samples),timing=timing,
             full_components_median=setup,edit_median_ns=by_edit)
(root/"summary.json").write_text(json.dumps(summary,indent=2)+"\n")
print("edit offset",*modes)
for e,row in by_edit.items():
    print(e,edits[e],*(row[m] for m in modes))
print("all medians",*(timing[m]["edit_median_ns"] for m in modes))
print("round medians",*(timing[m]["round_median_ns"] for m in modes))
print("full components",setup)
