"""SMT-LIB interface: machine words are bitvectors; naturals are nonnegative Ints."""
import re
import subprocess
import time

from syntax import FireError

SORT = {"u64": "(_ BitVec 64)", "bool": "Bool", "nat": "Int"}
ZERO = "(_ bv0 64)"


def apply(name, terms):
    return f"({name} {' '.join(terms)})" if terms else name


def parse_model(output, params):
    """Accept one complete Z3 get-value response for exactly the requested scalars."""
    status, _, body = output.partition('\n')
    body = body.strip()
    if status != 'sat' or not body.startswith('(') or not body.endswith(')'):
        raise RuntimeError('expected a satisfiable Z3 model')
    forms = {'u64': r'#x[0-9a-f]{16}', 'nat': r'[0-9]+', 'bool': r'true|false'}
    pair = re.compile(r'\s*\(arg_(\w+)\s+([^()\s]+)\)', re.ASCII)
    expected = dict(params)
    values = {}
    offset = 1
    for _ in params:
        match = pair.match(body, offset)
        if not match:
            raise RuntimeError('missing or malformed Z3 model entry')
        key, value = match.groups()
        ty = expected.pop(key, None)
        if not ty or not re.fullmatch(forms[ty], value):
            raise RuntimeError('unexpected, duplicate or mistyped Z3 model entry')
        values[key] = value
        offset = match.end()
    if body[offset:-1].strip():
        raise RuntimeError('unexpected trailing Z3 model data')
    return values


class Inconclusive(FireError):
    """Z3 returned unknown on a required universal obligation, not a counterexample."""


class Solver:
    def __init__(self):
        self.definitions = []
        self.params = []
        self.facts = []
        self.promises = []       # What earlier calls ensured, on their own path
        self.stating = None      # Collects what a clause's arithmetic needs, instead of proving it
        self.proved = 0
        self.deadline = time.monotonic() + 30

    def define(self, name, ty, term):
        args = " ".join(f"(arg_{k} {SORT[t]})" for k, t in self.params)
        self.definitions.append(f"(define-fun {name} ({args}) {SORT[ty]} {term})")

    def opaque(self, name, ty):
        args = " ".join(SORT[t] for _, t in self.params)
        self.definitions.append(f"(declare-fun {name} ({args}) {SORT[ty]})")

    def assumptions(self):
        return [f'(>= arg_{k} 0)' for k, ty in self.params if ty == 'nat'] + self.promises + self.facts

    def script(self, extra=(), model=False):
        lines = ["(set-logic ALL)", "(set-option :timeout 3000)", *self.definitions]
        for k, t in self.params:
            lines.append(f"(declare-const arg_{k} {SORT[t]})")
        lines.extend(f"(assert {fact})" for fact in [*self.assumptions(), *extra])
        lines.append("(check-sat)")
        if model:
            names = " ".join(f"arg_{k}" for k, _ in self.params)
            lines.append(f"(get-value ({names}))")
        return '\n'.join(lines)

    def query(self, extra=(), model=False):
        script = self.script(extra, model)
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError('proof time budget exhausted')
        p = subprocess.run(["z3", "-in", "-smt2", "-memory:512"], input=script,
                           capture_output=True, text=True, timeout=min(8, remaining))
        output = p.stdout.strip()
        if not model and 'out of memory' in output:
            return 'unknown'  # A limit, like the time limit. Never a proof.
        if p.returncode or p.stderr.strip():
            raise RuntimeError(f"Z3 error: {(p.stderr or output)[:1024]}")
        if model:
            return parse_model(output, self.params)
        if output not in ('sat', 'unsat', 'unknown'):
            raise RuntimeError('expected exactly one Z3 status')
        return output

    def consistent(self, pos):
        status = self.query()
        if status == "unsat":
            raise FireError(pos, "no input satisfies these requirements")
        if status == "unknown":
            raise FireError(pos, "could not establish that these requirements are satisfiable")

    def prove(self, goal, pos, description, optional=False):
        """Prove by excluding counterexamples. Never accept 'unknown' as a proof."""
        if self.stating is not None:
            if not optional:
                self.stating.append(f'(=> (and true {" ".join(self.facts)}) {goal})')
            return False
        negation = [f"(not {goal})"]
        status = self.query(negation)
        if status == "unsat":
            self.proved += 1
            return True
        if optional:
            return False
        if status == "unknown":
            raise Inconclusive(pos, f"could not prove {description} (solver inconclusive)")
        message = f"cannot prove {description}"
        if self.params:
            values = self.query(negation, model=True)
            example = [f"{k} = {int(v[2:], 16) if v.startswith('#x') else v}" for k, v in values.items()]
            message += "\n  counterexample: " + ", ".join(example)
        raise FireError(pos, message)
