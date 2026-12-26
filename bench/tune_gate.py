"""Decide whether a single development finalist earned promotion on unseen edits."""
from math import isfinite
from statistics import median


def positive(value):
    try:
        return type(value) in (int, float) and value > 0 and isfinite(value)
    except OverflowError:
        return False


def validate(data, tools, names):
    if not isinstance(data, dict) or data.keys() != set(tools):
        raise ValueError(f'expected edit histories for {tools}')
    sizes = {}
    for tool, series in data.items():
        if not isinstance(series, dict) or not names <= series.keys():
            raise ValueError(f'{tool} lacks required build modes')
        for name, times in series.items():
            if not isinstance(name, str) or not name or not isinstance(times, list) or not times:
                raise ValueError(f'{tool} needs a named, nonempty list of edit times')
            if sizes.setdefault(tool, len(times)) != len(times):
                raise ValueError(f'{tool} has unpaired edit times')
            if not all(map(positive, times)):
                raise ValueError(f'{tool} {name} needs finite positive edit times')
    return sizes


def assess(screen, trials, candidate):
    """Compare sums of per-edit medians in ms. Each trial is a fresh replay.

    The runner checks parity, revision identity and freshness before calling.
    A development loss cannot be rescued by the validation timings.
    """
    if not isinstance(candidate, str) or not candidate or candidate in ('default', 'clean'):
        raise ValueError('expected a named challenger')
    names = {'clean', 'default', candidate}
    validate(screen, ('fdu', 'ffd'), names)
    if screen['fdu'].keys() != screen['ffd'].keys():
        raise ValueError('incomplete development grid')
    if not isinstance(trials, list) or len(trials) < 3:
        raise ValueError('at least three independent validation rounds are required')
    tools = ('fgrep', 'fawk')
    sizes = [validate(trial, tools, names) for trial in trials]
    if any(s != sizes[0] for s in sizes):
        raise ValueError('edit counts changed across validation rounds')
    if any(series.keys() != names for trial in trials for series in trial.values()):
        raise ValueError('validation must compare exactly one challenger')

    def total(data, name):
        result = sum(sum(series[name]) for series in data.values())
        if not positive(result):
            raise ValueError('invalid timing total')
        return result

    def summary(data):
        clean, default, new = (total(data, name) for name in ('clean', 'default', candidate))
        result = dict(clean_ms=clean, default_ms=default, candidate_ms=new,
                      speedup=default / new, clean_speedup=clean / new)
        if not all(map(positive, result.values())):
            raise ValueError('invalid speed ratio')
        return result

    medians = {}
    per_tool = {}
    edit_wins = 0
    reasons = []
    if total(screen, candidate) >= total(screen, 'default'):
        reasons.append('no development win')
    for tool in tools:
        series = {name: [median(edit) for edit in zip(*(r[tool][name] for r in trials))]
                  for name in names}
        medians[tool] = series
        result = per_tool[tool] = summary({tool: series})
        edit_wins += sum(a < b for a, b in zip(series[candidate], series['default']))
        if result['candidate_ms'] > result['default_ms'] * 1.01:
            reasons.append(f'{tool} regressed by more than 1%')
    aggregate = summary(medians)
    if aggregate['candidate_ms'] > aggregate['default_ms'] * 0.97:
        reasons.append('saved less than 3% overall')
    edit_count = sum(sizes[0].values())
    if edit_wins * 2 <= edit_count:
        reasons.append('did not win a majority of edits')
    # Each pair shares the same edit order and machine conditions. Compare
    # fractional savings across whole replays, so a slow round has one vote.
    ratios = [total(r, candidate) / total(r, 'default') for r in trials]
    if not all(map(positive, ratios)):
        raise ValueError('invalid round ratio')
    savings = [1 - ratio for ratio in ratios]
    round_wins = sum(s > 0 for s in savings)
    typical = median(savings)
    mad = median(abs(s - typical) for s in savings)
    if round_wins * 2 <= len(trials):
        reasons.append('did not win a majority of rounds')
    if typical <= 2 * mad:
        reasons.append('median round saving did not exceed twice the median absolute deviation')
    return dict(aggregate, accepted=not reasons, reasons=reasons, per_tool=per_tool,
                edit_wins=edit_wins, edit_count=edit_count, round_wins=round_wins,
                round_median_saving=typical, round_mad=mad)
