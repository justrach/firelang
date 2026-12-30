"""A stale CFG makes the old counter vector unusable. Reuse all exact matches."""
import hashlib,sys,collections,json
from pathlib import Path
assert __debug__
h='# IR level Instrumentation Flag\n:ir\n'
here=Path(__file__).resolve().parent
original='dfa7c5cff849d613fed86b4b799b0103bd1fbefb0b1ca34229754872375a5799'
def parts(data):
    assert data.startswith(h)
    records={}
    for rec in data[len(h):].strip().split('\n\n'):
        name,tag,digest,number,n,values,*counts=rec.splitlines()
        assert tag=='# Func Hash:' and number=='# Num Counters:' and values=='# Counter Values:'
        assert 0<int(n)<=len(counts) and name not in records
        records[name]=((int(digest),int(n)),rec)
    return records
def combine(seed,tag):
    assert hashlib.sha256(seed.encode()).hexdigest()==original
    assert tag in ('m0','m1','m2','m3')
    work=here/'profiles'/tag
    old=parts(seed)
    new=parts((work/'whole.txt').read_text())
    c=collections.Counter()
    records=[]
    for name,(key,row) in new.items():
        if old.get(name,(None,))[0]==key:
            c['kept']+=1
            row=old[name][1]
        elif name in old:c['changed']+=1
        else:c['new']+=1
        records.append(row)
    c['retired']=len(old.keys()-new.keys())
    c['records']=len(records)
    assert len(old)==1746 and c['kept'] and c['changed'] and all(k.startswith('fire-live-compiler.fire;') or k=='fire_compile' for k in set(old)^set(new))
    out=h+'\n\n'.join(records)+'\n\n'
    c['sha256']=hashlib.sha256(out.encode()).hexdigest()
    return out,dict(c)
