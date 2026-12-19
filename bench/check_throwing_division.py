#!/usr/bin/env python3
"""Native postconditions on guarded, throwing word division."""
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[1]
FIREC = ROOT / '.fire-build/firec'
EXAMPLE = ROOT / 'examples/errors.fire'


def divide(post='result <= a', payload='a / b', *, reverse=False, extra='', requires=''):
    body = (f'if b != 0 then {payload} else throw Zero' if reverse else
            f'if b = 0 then throw Zero else {payload}')
    return f'''def divide(a: u64, b: u64{extra}) : u64 throws [Zero]
  {requires}
  ensures {post}
:= {body}
'''


def check(source, error=None, mode='--check'):
    run = subprocess.run([FIREC, mode], input=source, text=True, capture_output=True, timeout=15)
    if error is None:
        assert run.returncode == 0, (source, run.stderr)
    else:
        assert run.returncode == 1 and f': {error}' in run.stderr, (source, run.stderr)
        assert 'inconclusive' not in run.stderr, (source, run.stderr)
    return run.stderr


def main():
    # A fast CPU can finish the old query before the deadline. Check the proof
    # route explicitly instead of imposing a machine-dependent time limit.
    report = check(divide(), mode='--explain')
    assert 'proved postcondition with guarded quotient bound' in report, report
    check(EXAMPLE.read_text())
    notes = check(divide(), mode='--editor')
    for note in ('Divisor proved nonzero', 'Buffer index proved in bounds', 'Postcondition proved'):
        assert note in notes, notes

    # A local name, another success path or another error must preserve the proof.
    for payload in ('let c := b; a / c',
                    'if a = 0 then 0 else a / b',
                    'if b > a then throw Big else a / b',
                    'if b = 1 then a / b else a / (b - 1)'):
        source = divide(payload=payload)
        if 'throw Big' in payload:
            source = source.replace('[Zero]', '[Zero, Big]')
        trace = check(source, mode='--explain')
        assert 'proved postcondition with guarded quotient bound' in trace, (source, trace)
        check(source.replace('result <= a', 'result < a'), 'cannot prove postcondition')

    for reverse in (False, True):
        check(divide('a >= result', reverse=reverse))
        # Equality is reachable at b = 1. A different dividend changes the bound.
        check(divide('result < a', reverse=reverse), 'cannot prove postcondition')
        check(divide(payload='b / b', reverse=reverse), 'cannot prove postcondition')
        check(divide(payload='a / a', reverse=reverse), 'cannot prove divisor is nonzero')

    # Throwing on zero makes this true. A second successful return refutes it.
    guarded = divide('b != 0')
    check(guarded)
    check(guarded.replace('throw Zero', 'if a = 0 then throw Zero else 1'),
          'cannot prove postcondition')
    # Keep the declaration's assumptions for the full claim, not the scalar lemma.
    check(divide('result <= b', requires='requires a <= b', extra=', unused: Words'))
    check(divide('result <= b'), 'cannot prove postcondition')

    # The bound alone permits q = 0 when b = 1. The exact quotient is needed.
    exact = divide('result <= a\n  ensures b = 1 -> result = a')
    assert 'retrying postcondition with exact division' in check(exact, mode='--explain')
    check(exact.replace('result = a', 'result != a'), 'cannot prove postcondition')
    # No speculative proof may skip postcondition safety or leak into callers.
    check(divide('result / a <= b'), 'cannot prove divisor is nonzero')
    check(divide('result <= get(buf, 0)', extra=', buf: Buffer'),
          'cannot prove buffer index < length')
    check(divide() + 'def bad(a: u64) : u64 := divide(a, 0)\n', 'unhandled error Zero')
    print('guarded throwing division, exact fallback and negative controls passed')


if __name__ == '__main__':
    main()
