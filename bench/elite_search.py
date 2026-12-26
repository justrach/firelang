"""Quality-diversity search over Fire's resident build policies."""
from dataclasses import asdict, dataclass, replace
from math import prod
import os
import re
import sys

from build_edits import ROOT, driver
from resident_profile import FEATURES, LIVE_FEATURES, SETTINGS, THRESHOLDS, cpu_count, overlay, setting_name


CPU = ('1–4', '5–8', '9–16')
BEHAVIOR = ('Light edits', 'Balanced', 'Heavy edits')
LEVELS = sorted((*THRESHOLDS, 64))
ACTIVE_FEATURES = tuple(f for f in FEATURES[4:] if f not in ('link', 'fastlink', 'bind', 'overlap', 'ahead') or sys.platform == 'darwin')


@dataclass(frozen=True)
class Variant:
    emit: bool = False
    scan: bool = False
    jobs: int = 0
    threshold: int = 64
    names: bool = False
    span: bool = False
    solver: bool = False
    proofs: bool = False
    link: bool = False
    keys: bool = False
    slice: bool = False
    share: bool = False
    terms: bool = False
    reparse: bool = False
    quick: bool = False
    fastlink: bool = False
    batch: bool = False
    bind: bool = False
    overlap: bool = False
    owner: bool = False
    sites: bool = False
    ahead: bool = False
    queue: bool = False
    witness: bool = False
    edges: bool = False
    tokens: bool = False
    front: bool = False
    arena: bool = False

    @property
    def name(self):
        return setting_name((getattr(self, f) for f in FEATURES), self.jobs,
                            0 if self.threshold == 64 else self.threshold)

    @classmethod
    def parse(cls, name):
        if name not in SETTINGS:
            raise ValueError('unknown policy')
        emit, scan, jobs, threshold, *others = SETTINGS[name]
        return cls(emit, scan, jobs, threshold or 64, *others)

    def setup(self, dest, root=ROOT):
        fire = driver(root, dest)
        overlay(self.name, dest / 'bootstrap/live', root)
        env = {key: value for key, value in os.environ.items() if not key.startswith('FIRE_')}
        env['FIRE_CACHE'] = env['FIRE_CACHE_STATS'] = '1'
        for feature in LIVE_FEATURES:
            if getattr(self, feature):
                env['FIRE_LIVE_' + feature.upper()] = '1'
        if self.jobs:
            env['FIRE_JOBS'] = str(self.jobs)
        return fire, env


def limit(v):
    return v.jobs or min(16, cpu_count())


def describe(v, control, logs, parent=None, generation=0):
    # Split on proof misses, never on which mode was faster. Use each
    # project's own median rank to avoid confounding input size and workload.
    relative, cold, light, heavy, single = [], [], [], [], []
    for samples in logs.values():
        warm, *edits = samples
        edits.sort(key=lambda s: int(re.search(r'proofs \d+ hits, (\d+) misses',
                                               s['counters'][control.name])[1]))
        def speed(group):
            def total(policy):
                return sum(s['ms'][policy.name] for s in group)
            return total(control) / total(v)
        split = len(edits) // 2
        relative.append(speed(edits))
        cold.append(speed([warm]))
        light.append(speed(edits[:split]))
        heavy.append(speed(edits[split:]))
        single.extend(speed([e]) for e in edits)
    def mean(vals):
        return prod(vals) ** (1 / len(vals))
    bias = mean(light) / mean(heavy)
    cap = limit(v)
    return dict(asdict(v), name=v.name, parent=parent.name if parent else None, generation=generation,
                cpu_band=CPU[0 if cap <= 4 else 1 if cap <= 8 else 2], limit=cap,
                behavior_band=BEHAVIOR[0 if bias > 1.03 else 2 if bias < 1 / 1.03 else 1],
                quality=mean(relative), light=mean(light), heavy=mean(heavy),
                cold=mean(cold), worst=min(single), elite=False)


def archive(rows):
    cells = {}
    for row in rows:
        row['elite'] = False
        cell = row['cpu_band'], row['behavior_band']
        if cell not in cells or cells[cell]['quality'] < row['quality']:
            cells[cell] = row
    for row in cells.values():
        row['elite'] = True
    return [Variant.parse(row['name']) for row in cells.values()]


def seed(control):
    # Span worker limits and startup thresholds independently at first.
    initial = [control, Variant(), Variant(jobs=4), Variant(jobs=8), Variant(scan=True),
               Variant(emit=True), Variant(threshold=4), Variant(threshold=16), Variant(threshold=128),
               Variant(names=True), Variant(span=True),
               *(replace(control, **{f: not getattr(control, f)}) for f in ACTIVE_FEATURES)]
    return dict.fromkeys(initial)


def neighbors(v):
    # One knob per mutation makes the direction of each step inspectable.
    yield replace(v, emit=not v.emit)
    yield replace(v, scan=not v.scan)
    yield replace(v, names=not v.names)
    yield replace(v, span=not v.span)
    for feature in ACTIVE_FEATURES:
        yield replace(v, **{feature: not getattr(v, feature)})
    for j in (0, 2, 4, 6, 8, 12, 16):
        if j != v.jobs:
            yield replace(v, jobs=j)
    for m in LEVELS:
        if m != v.threshold:
            yield replace(v, threshold=m)


def offspring(rows, rng, count):
    # Draw parents uniformly by occupied cell, cycling before a second
    # child. Stop once every one-step neighbor has been evaluated.
    used = {r['name'] for r in rows}
    parents = archive(rows)
    children = {}
    while parents and len(children) < count:
        rng.shuffle(parents)
        for p in parents.copy():
            choices = [c for c in neighbors(p) if c.name not in used]
            if not choices:
                parents.remove(p)
            else:
                c = rng.choice(choices)
                children[c] = p
                used.add(c.name)
                if len(children) == count:
                    break
    return children
