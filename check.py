"""Type-check Fire and discharge proof obligations before emitting any code."""
from dataclasses import dataclass

from proof import SORT, Solver, ZERO, apply
from syntax import Def, Theorem, Eval, FireError


@dataclass(frozen=True)
class Term:
    ty: str
    smt: str


class Checker:
    def __init__(self, solver=None):
        self.solver = Solver() if solver is None else solver
        self.functions = {}
        self.names = set()
        self.types = {}           # Source offset -> checked expression type
        self.fast_mod = {}        # % offset -> proven reduction (reset or subtract)
        self.report = []
        self.term_budget = 4 * 1024 * 1024

    def check(self, declarations):
        for d in declarations:
            self.allow_partial = False
            self.effects = frozenset()
            self.solver.facts = []
            self.solver.params = [] if isinstance(d, Eval) else d.params
            self.env = {}
            for key, ty in self.solver.params:
                if key == 'result' or key in self.env:
                    raise FireError(d.pos, f"reserved or duplicate parameter '{key}'")
                if ty not in SORT:
                    raise FireError(d.pos, f"'{ty}' is native-only; use the native fire check command")
                self.env[key] = Term(ty, f'arg_{key}')

            if isinstance(d, Eval):
                self.effects = frozenset({'Console.Write'})
                self.allow_partial = True
                value = self.expr(d.body)
                self.report.append(f'#eval {d.label} : {value.ty}')
                continue
            if d.name == 'printWord':
                raise FireError(d.pos, "'printWord' is a reserved console operation")
            if d.name in self.names:
                raise FireError(d.pos, f"duplicate declaration '{d.name}'")
            self.names.add(d.name)
            if isinstance(d, Theorem):
                goal = self.expr(d.body, 'bool')
                self.solver.prove(goal.smt, d.body.pos, f"theorem '{d.name}'")
                self.report.append(f'proved {d.name}')
            else:
                self.definition(d)
        return self

    def definition(self, d):
        if d.partial and d.ensures:
            raise FireError(d.pos, 'the portable checker does not support postconditions on partial definitions; use the native fire check')
        for i, clause in enumerate(d.requires):
            term = self.expr(clause, 'bool').smt
            self.solver.define(f'pre_{i}_{d.name}', 'bool', term)
            self.solver.facts.append(term)
        if d.requires:
            self.solver.consistent(d.requires[-1].pos)

        # Recursion has no defining equation in the logic. Even safety checks in
        # a partial body must work for an arbitrary result of a recursive call.
        if d.partial:
            self.solver.opaque(f'fn_{d.name}', d.ty)
            self.functions[d.name] = d
            self.allow_partial = True
        self.effects = d.effects
        body = self.expr(d.body, d.ty)
        self.effects = frozenset()
        if not d.partial:
            self.env['result'] = body
            for clause in d.ensures:
                goal = self.expr(clause, 'bool')
                self.solver.prove(goal.smt, clause.pos, f"postcondition of '{d.name}'")
            self.solver.define(f'fn_{d.name}', d.ty, body.smt)
            self.functions[d.name] = d
        self.report.append(('partial ' if d.partial else 'checked ') + d.name)

    def call(self, e):
        if e.value.startswith(('Float.', 'Bit.')):
            raise FireError(e.pos, f"'{e.value}' is native-only; use the native fire check command")
        d = self.functions.get(e.value)
        if e.value == 'printWord':
            if 'Console.Write' not in self.effects:
                raise FireError(e.pos, 'printWord requires uses [Console.Write]')
            if len(e.args) != 1:
                raise FireError(e.pos, 'printWord expects one u64 argument')
            return self.expr(e.args[0], 'u64')  # The value is independent of I/O success.
        if not d:
            raise FireError(e.pos, f"unknown function '{e.value}' (recursion needs 'partial def')")
        if not d.effects <= self.effects:
            raise FireError(e.pos, f"'{d.name}' requires uses [Console.Write]")
        if d.partial and not self.allow_partial:
            raise FireError(e.pos, f"partial function '{d.name}' is not allowed in proofs or total definitions")
        if len(d.params) != len(e.args):
            raise FireError(e.pos, f"'{d.name}' expects {len(d.params)} arguments")
        args = [self.expr(a, t).smt for a, (_, t) in zip(e.args, d.params)]
        for i in range(len(d.requires)):
            pre = apply(f'pre_{i}_{d.name}', args)
            self.solver.prove(pre, e.pos, f"requirement {i + 1} of '{d.name}'")
        term = apply(f'fn_{d.name}', args)
        if d.partial and d.ty == 'nat':
            term = f'(ite (< {term} 0) 0 {term})'
        return Term(d.ty, term)

    def hint(self, e):
        """Give decimal literals their context's numeric type, defaulting to u64."""
        if e.op == 'var' and e.value in self.env:
            return self.env[e.value].ty
        if e.op == 'call' and e.value in self.functions:
            return self.functions[e.value].ty
        if e.op in ('+', '-', '*', '/', '%'):
            return self.hint(e.args[0]) or self.hint(e.args[1])
        if e.op == 'if':
            return self.hint(e.args[1]) or self.hint(e.args[2])
        return None

    def expr(self, e, expected=None):
        value = self.translate(e, expected)
        # Limit substitution growth from repeated uses of let-bound terms.
        self.term_budget -= len(value.smt)
        if self.term_budget < 0 or len(value.smt) > 131072:
            raise FireError(e.pos, 'proof expression budget exceeded; split this definition')
        if expected and value.ty != expected:
            raise FireError(e.pos, f'expected {expected}, found {value.ty}')
        self.types[e.pos] = value.ty
        return value

    def guarded(self, condition, e, expected):
        self.solver.facts.append(condition)
        result = self.expr(e, expected)
        self.solver.facts.pop()
        return result

    def translate(self, e, expected):
        op, args = e.op, e.args
        if op == 'int':
            digits = e.value.lstrip('0') or '0'
            if expected == 'nat':
                return Term('nat', digits)
            if len(digits) > 20 or int(digits) >= 2**64:
                raise FireError(e.pos, 'integer does not fit u64; use a nat context')
            return Term('u64', f'(_ bv{digits} 64)')
        if op == 'bool':
            return Term('bool', e.value)
        if op == 'var':
            if e.value not in self.env:
                raise FireError(e.pos, f"unknown variable '{e.value}'")
            return self.env[e.value]
        if op == 'call':
            return self.call(e)
        if op == 'let':
            if e.value == 'result' or e.value in self.env:
                raise FireError(e.pos, f"reserved or duplicate binding '{e.value}'")
            self.env[e.value] = self.expr(args[0])
            body = self.expr(args[1], expected)
            del self.env[e.value]
            return body
        if op == '!':
            return Term('bool', f'(not {self.expr(args[0], "bool").smt})')
        if op == 'if':
            c = self.expr(args[0], 'bool').smt
            yes = self.guarded(c, args[1], expected or self.hint(e))
            no = self.guarded(f'(not {c})', args[2], yes.ty)
            return Term(yes.ty, f'(ite {c} {yes.smt} {no.smt})')
        if op in ('&&', '||', '->'):
            left = self.expr(args[0], 'bool').smt
            guard = f'(not {left})' if op == '||' else left
            right = self.guarded(guard, args[1], 'bool').smt
            return Term('bool', apply({'&&': 'and', '||': 'or', '->': '=>'}[op], [left, right]))

        hint = expected if op in ('+', '-', '*', '/', '%') else None
        left = self.expr(args[0], hint or self.hint(args[1]))
        right = self.expr(args[1], left.ty)
        a, b = left.smt, right.smt
        if op in ('==', '!='):
            return Term('bool', apply('=' if op == '==' else 'distinct', [a, b]))
        if left.ty == 'bool':
            raise FireError(e.pos, f"'{op}' requires numbers")
        if op in ('<', '<=', '>', '>='):
            cmp = {'<': 'bvult', '<=': 'bvule', '>': 'bvugt', '>=': 'bvuge'}
            return Term('bool', apply(cmp[op] if left.ty == 'u64' else op, [a, b]))
        return self.arithmetic(e, left.ty, a, b)

    def arithmetic(self, e, ty, a, b):
        op = e.op
        prove = self.solver.prove
        if op in ('/', '%'):
            zero = ZERO if ty == 'u64' else '0'
            prove(f'(distinct {b} {zero})', e.pos, 'divisor is nonzero')
        if ty == 'nat':
            if op == '-':
                return Term('nat', f'(ite (< {a} {b}) 0 (- {a} {b}))')
            return Term('nat', apply({'/': 'div', '%': 'mod'}.get(op, op), [a, b]))
        name = {'+': 'bvadd', '-': 'bvsub', '*': 'bvmul', '/': 'bvudiv', '%': 'bvurem'}[op]
        term = apply(name, [a, b])
        if op == '+':
            prove(f'(bvuge {term} {a})', e.pos, 'addition fits u64')
        elif op == '-':
            prove(f'(bvuge {a} {b})', e.pos, 'subtraction stays nonnegative')
        elif op == '*':
            wide = f'(bvmul ((_ zero_extend 64) {a}) ((_ zero_extend 64) {b}))'
            prove(f'(= ((_ extract 127 64) {wide}) {ZERO})', e.pos, 'multiplication fits u64')
        elif op == '%' and prove(f'(bvule {a} {b})', e.pos, '', optional=True):
            # For 0 <= a <= b, b > 0, the only possible quotients are 0 and 1.
            self.fast_mod[e.pos] = 'reset'
            term = f'(ite (= {a} {b}) {ZERO} {a})'
        elif op == '%' and prove(f'(bvult (bvlshr {a} (_ bv1 64)) {b})', e.pos, '', optional=True):
            # floor(a/2) < b proves a < 2*b without overflowing the bound.
            self.fast_mod[e.pos] = 'subtract'
            term = f'(ite (bvuge {a} {b}) (bvsub {a} {b}) {a})'
        return Term('u64', term)
