"""Replay the portable checker's scalar obligations in Lean. Never execute Fire input."""
from contextlib import ExitStack
from pathlib import Path
import os
import re
import subprocess

from check import Checker
from proof import Inconclusive, Solver
from syntax import FireError


TYPES = {'u64': 'BitVec 64', 'nat': 'Int', 'bool': 'Bool'}
INFIX = {'bvadd': '+', 'bvsub': '-', 'bvmul': '*', 'bvurem': '%',
         'and': '&&', 'or': '||', '+': '+', '-': '-', '*': '*', 'div': '/', 'mod': '%'}
COMPARE = {'bvult': '<', 'bvule': '≤', 'bvugt': '>', 'bvuge': '≥',
           '<': '<', '<=': '≤', '>': '>', '>=': '≥', '=': '=', 'distinct': '≠'}


def expression(text):
    """Translate only the internal term grammar in check.py, never user SMT-LIB."""
    tokens = iter(re.findall(r'[^()\s]+|[()]', text))

    def read(token):
        if token != '(':
            return token
        parts = []
        for item in tokens:
            if item == ')':
                return parts
            parts.append(read(item))
        raise RuntimeError('unterminated SMT term')

    def render(term):
        if isinstance(term, str):
            if term.isdecimal():
                return f'({term} : Int)'
            if term in ('true', 'false') or re.fullmatch(r'(?:fn|arg|pre)_\w+', term, re.ASCII):
                return term
        else:
            op, *args = term
            if op == ['_', 'zero_extend', '64']:
                return f'(BitVec.setWidth 128 {render(args[0])})'
            if op == ['_', 'extract', '127', '64']:
                return f'(BitVec.extractLsb 127 64 {render(args[0])})'
            if op == '_' and args[1] == '64' and re.fullmatch(r'bv[0-9]+', args[0]):
                return f'(BitVec.ofNat 64 {args[0][2:]})'
            if isinstance(op, str):
                values = [render(a) for a in args]
                if op == 'not':
                    return f'(!{values[0]})'
                if op == 'ite':
                    return f'(if {values[0]} then {values[1]} else {values[2]})'
                if re.fullmatch(r'(?:fn|pre)_\w+', op, re.ASCII):
                    return f"({op} {' '.join(values)})"
                a, b = values
                if op == '=>':
                    return f'(!{a} || {b})'
                if op in INFIX:
                    return f'({a} {INFIX[op]} {b})'
                if op in COMPARE:
                    return f'(decide ({a} {COMPARE[op]} {b}))'
                if op == 'bvudiv':
                    return f'(BitVec.smtUDiv {a} {b})'
                if op == 'bvlshr':
                    return f'({a} >>> {b}.toNat)'
        raise RuntimeError(f'unsupported Fire verification term: {term!r}')

    tree = read(next(tokens))
    if next(tokens, None) is not None:
        raise RuntimeError('trailing SMT term')
    return render(tree)


# Include the same checked lemmas in every standalone replay, even from a zipapp.
PRELUDE = Path(__file__).with_name('proofs') / 'Replay.lean'


def binders(params):
    return ' '.join(f'(arg_{name} : {TYPES[ty]})' for name, ty in params)


class Replay(Solver):
    def __init__(self, source, fallback):
        super().__init__()
        self.source = source
        self.fallback = fallback
        self.deferred = 0
        self.lean = [__loader__.get_data(str(PRELUDE)).decode('utf8'), 'namespace FireReplay\n']
        self.smt = []
        self.opaque_types = {}
        self.outputs = 0
        self.budget = 16 * 1024 * 1024

    def define(self, name, ty, term):
        super().define(name, ty, term)
        self.lean.append(f'@[simp] def {name} {binders(self.params)} : {TYPES[ty]} :=\n  {expression(term)}\n')

    def opaque(self, name, ty):
        super().opaque(name, ty)
        # Arbitrary functions are quantified, not assumed definitions or axioms.
        self.opaque_types[name] = ' → '.join([TYPES[t] for _, t in self.params] + [TYPES[ty]])

    def record(self, pos, label, statement, extra=()):
        line = self.source.count('\n', 0, pos) + 1
        self.outputs += 1
        comment = f'Fire line {line}: {label}'
        query = f'; {comment}\n(reset)\n{self.script(extra)}\n'
        proof = f'-- {comment}\ntheorem obligation_{self.outputs} {statement}\n'
        self.budget -= len(query) + len(proof)
        if self.budget < 0:
            raise RuntimeError('proof replay budget exceeded; split the input')
        self.smt.append(query)
        self.lean.append(proof)

    def consistent(self, pos):
        super().consistent(pos)
        # For an existential, Z3 provides data, never a proof. Reject malformed
        # or missing witnesses before constructing any Lean source from them.
        facts = ' ∧ '.join(f'{expression(f)} = true' for f in self.assumptions())
        if self.params:
            values = self.query(model=True)
            witnesses = []
            for key, ty in self.params:
                v = values[key]
                if ty == 'u64':
                    v = f'BitVec.ofNat 64 {int(v[2:], 16)}'
                witnesses.append(v)
            facts = f"∃ {binders(self.params)}, {facts} := by\n  refine ⟨{', '.join(witnesses)}, ?_⟩\n  decide"
        else:
            facts += ' := by decide'
        self.record(pos, 'requirements have a witness (expect sat)', ': ' + facts)

    def prove(self, goal, pos, description, optional=False):
        expected = 'expect unsat'
        try:
            if not super().prove(goal, pos, description, optional):
                return False
        except Inconclusive:
            if not self.fallback:
                raise
            # Only collect this goal. Nothing is accepted or compiled here;
            # success requires the entire generated Lean file to pass below.
            self.deferred += 1
            expected = 'Z3 unknown; Lean proof required'
        facts = [expression(f) for f in self.assumptions()]
        conclusion = expression(goal)
        names = set(re.findall(r'\b(?:pre|fn)_\w+', ' '.join(facts + [conclusion])))
        params = [binders(self.params)]
        params.extend(f'({n} : {t})' for n, t in self.opaque_types.items() if n in names)
        params.extend(f'(h{i} : {fact} = true)' for i, fact in enumerate(facts))
        statement = f"{' '.join(params)} :\n    {conclusion} = true := by fire_prove"
        label = description or 'modulo rewrite guard'
        self.record(pos, f'{label} ({expected})', statement, [f'(not {goal})'])
        return True


def verify(declarations, source, prefix, fallback=False):
    for d in declarations:
        if getattr(d, 'decreases', None):
            raise FireError(d.pos, "fire verify does not replay loops with 'decreases' yet; use fire check")
    solver = Replay(source, fallback)
    Checker(solver).check(declarations)
    if not solver.outputs:
        raise RuntimeError('no proof obligations; add a theorem or a contract')
    lean = '\n'.join([*solver.lean, 'end FireReplay\n', f'run_cmd FireReplay.audit {solver.outputs}\n'])
    if prefix:
        # Save even if Lean automation fails, so the user can finish the proof.
        with ExitStack() as rollback:
            for suffix, data in [('.lean', lean), ('.smt2', '\n'.join(solver.smt))]:
                target = Path(f'{prefix}{suffix}')
                with open(target, 'x', encoding='utf8', opener=lambda p, f: os.open(p, f, 0o600)) as out:
                    rollback.callback(target.unlink)
                    out.write(data)
            rollback.pop_all()
        print(f'exported {prefix}.lean and {prefix}.smt2', flush=True)
    # Generated replays need only the toolchain, not project-local imports.
    env = os.environ.copy()
    env.pop('LEAN_PATH', None)
    env.pop('LEAN_SRC_PATH', None)
    result = subprocess.run(['lean', '-j2', '-M1024', '--stdin'], input=lean, encoding='utf8',
                            capture_output=True, env=env, timeout=60)
    receipt = f'FireReplay: audited {solver.outputs} obligations'
    if result.returncode or result.stderr.strip() or result.stdout.strip() != receipt:
        detail = (result.stderr or result.stdout).strip()[:2048]
        raise RuntimeError(f'Lean did not confirm every obligation: {detail or "missing audit result"}')
    witnesses = solver.outputs - solver.proved - solver.deferred
    print(f'Verified: Z3 + Lean={solver.proved}, Lean only={solver.deferred}, witnesses={witnesses}')
