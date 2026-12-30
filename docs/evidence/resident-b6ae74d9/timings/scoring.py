"""All results describe development builds. No option in this trial changes a default."""
from statistics import median
history_names=['replay_fdu','replay_ffd','fdu','ffd','fjq']
cohorts={'replay':history_names[:2],'routine':history_names[2:],'all':history_names}
rounds=6
def order(names,t,n,i):
    # With six rounds every revision visits every position once.
    x=(history_names.index(t)*2+3*i+n)%len(names)
    # For the six measured modes, also balance every ordered neighbor pair.
    if len(names)==6:return [names[(x+j)%6] for j in (0,1,5,2,4,3)]
    return names[x:]+names[:x]
def groups(n):
    offset=n%len(history_names)
    return history_names[offset:]+history_names[:offset]
def performance(rows,profiles,extra):
    keys=list(profiles)
    ms={(r['n'],r['t'],r['i']):r['ms'] for r in rows if 'ms' in r}
    assert len(ms)==20*rounds
    med={(t,i):{k:median(ms[n,t,i][k] for n in range(rounds)) for k in keys} for t in history_names for i in range(4)}
    def total(k,jobs,first=False,n=None):
        return sum((med[t,i] if n is None else ms[n,t,i])[k] for t in jobs for i in ([0] if first else (1,2,3)))
    results={}
    for k in keys:
        e=total(k,history_names)
        f=total(k,history_names,True)
        result=dict(edit=e,first=f,full=e+f,speed=total('auto',history_names)/e,
                    complete=(total('auto',history_names)+total('auto',history_names,True))/(e+f),
                    hits=sum(v[k]*50<=v['auto'] for (t,i),v in med.items() if i),
                    by_history={t:total(k,[t]) for t in history_names})
        results[k]=result
    def diff(x,y):return 100*(1-y/x)
    def paired(a,b,jobs):
        changes=[diff(total(a,jobs,n=n),total(b,jobs,n=n)) for n in range(rounds)]
        gain=diff(total(a,jobs),total(b,jobs))
        starts=diff(total(a,jobs,True),total(b,jobs,True))
        wins=sum(med[t,i][b]<med[t,i][a] for t in jobs for i in (1,2,3))
        pairs=sum(r[b]<r[a] for (_,t,i),r in ms.items() if i and t in jobs)
        mad=median(abs(median(changes)-z) for z in changes)
        successes=sum(r>0 for r in changes)
        checks=dict(improvement=gain>3,majority=wins>1.5*len(jobs),consistent=successes>=5,spread=median(changes)>2*mad,
                    starts=starts>=-5,projects=all(total(b,[t])<=total(a,[t])*1.05 for t in jobs))
        return dict(percentage=gain,starts=starts,edits=wins,pairs=pairs,rounds=successes,deltas=changes,mad=mad,
                    checks=checks,passes=all(checks.values()))
    comparisons={f'{a}-{b}':{name:paired(a,b,jobs) for name,jobs in cohorts.items()} for a in keys for b in keys if a!=b}
    finalists={}
    for k in keys[2:]:
        m=int(k[1:])
        refs=['scope']+list(extra[m])
        finalists[k]=[f'{a}-{name}' for a in refs for name in ['replay','routine'] if not comparisons[a+'-'+k][name]['passes']]
    return dict(modes=results,comparisons=comparisons,unmet=finalists,
                best=min(keys,key=lambda k:results[k]['edit']),
                cells={t:[med[t,i] for i in range(4)] for t in history_names})
