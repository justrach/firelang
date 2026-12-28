"""Validate complete run.sh JSONL on stdin and report per-edit elapsed times."""
from statistics import median
import json
import sys

if not __debug__:
    raise SystemExit('Keep assertions enabled')
edits = [f'{tool}-{i}' for tool in ('fdu','ffd','fjq') for i in (1,2,3)]
keys = ['cpu_ns', 'resident_ns', 'staged_ns']
rows = [json.loads(s) for s in sys.stdin]
assert [r['edit'] for r in rows[:9]] == edits
for r in rows[:9]:
    assert r['kind']=='input' and r['requests']==r['hits']+r['empty']+r['exhausted']
    assert 0<=r['with_collision']<=r['collisions']<=8*r['requests']
validated, setup = rows[9:11]
assert validated['kind']=='validated' and validated['edge_cases']==44 and validated['edits']==9
assert setup['kind']=='setup' and setup['ns']>0 and setup['rounds']>0
rounds = range(1,setup['rounds']+1)
assert len(rows)==11+9*len(rounds)
times = {(r['round'],r['edit']):r for r in rows[11:]}
for n in rounds:
    for e in edits:
        t=times[n,e]
        assert t['kind']=='time' and all(type(t[k])==int and t[k]>0 for k in keys)
requests, hits, collisions, displaced, exhausted = (sum(r[k] for r in rows[:9]) for k in
    ('requests','hits','collisions','with_collision','exhausted'))
print(f"On {validated['device']}, {len(rounds)} rounds of nine edits, Metal setup {setup['ns']/1e6:.3f} ms once.")
print(f"Each round has {requests:,} requests, {hits:,} hits and {exhausted:,} exhausted searches.")
print(f"{displaced:,} requests encountered {collisions:,} occupied slots with different keys.")
print()
print('| Median lookup time (µs) | CPU | Metal resident | Metal staged |')
print('| --- | --- | --- | --- |')
for edit in edits:
    vals = [median(times[n,edit][k] for n in rounds)/1e3 for k in keys]
    print('| '+edit+' | '+' | '.join(f'{v:,.3f}' for v in vals)+' |')
totals = [median(sum(times[n,e][k] for e in edits) for n in rounds)/1e3 for k in keys]
print('| Whole round | '+' | '.join(f'{v:,.3f}' for v in totals)+' |')
print()
print('Whole round uses the median of nine-edit sums. All queries are ready before each dispatch. These are standalone lookup timings.')
for k,label in zip(keys[1:],('Resident','Staged')):
    faster=sum(t[k]<t['cpu_ns'] for t in times.values())
    print(f'{label} Metal beat the CPU on {faster} of {len(times)} paired batches.')
