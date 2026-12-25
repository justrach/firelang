"""Lower checked Fire directly to Darwin ARM64 instructions and a Mach-O object.

The general path spills values to a fixed frame. A word holds a scalar or
an incoming pointer; a local nat owns a 16-byte GMP integer. No live values
need to survive an ABI call in volatile registers. Simple leaves skip the frame.
"""
from arm64 import Arm64
from leaf import emit_leaf
from macho import object_file
from syntax import Def, Eval
from zig_bindings import exportable

SP, FP, ZR = 31, 29, 31
UNSIGNED = {'==': 'eq', '!=': 'ne', '<': 'lo', '<=': 'ls', '>': 'hi', '>=': 'hs'}
SIGNED = {'==': 'eq', '!=': 'ne', '<': 'lt', '<=': 'le', '>': 'gt', '>=': 'ge'}


def nodes(expr):
    yield expr
    for arg in expr.args:
        yield from nodes(arg)


class Frame:
    def __init__(self, a, checked, roots, params=(), nat_result=False):
        self.a = a
        self.checked = checked
        self.env = {}
        self.nats = set()
        self.temps = {}
        self.params = params
        expressions = [e for root in roots for e in nodes(root)]
        # Reserve space at SP for stack parameters. Apple's variadic ABI also
        # puts both anonymous arguments to printf on the stack, not in x1/x2.
        arity = len(params) + int(nat_result)
        for e in expressions:
            if e.op == 'call':
                arity = max(arity, len(e.args) + int(checked.types[e.pos] == 'nat'))
        self.size = max(16, (arity - 8) * 8)
        self.out = self.alloc() if nat_result else None
        self.inputs = {name: self.alloc() for name, _ in params}
        for name, ty in params:
            self.env[name] = self.alloc('nat') if ty == 'nat' else self.inputs[name]
        for e in expressions:
            if e.op not in ('let', 'var'):
                self.temps[e.pos] = self.alloc(checked.types[e.pos])

    def alloc(self, ty='u64'):
        offset = self.size
        if ty == 'nat':
            self.nats.add(offset)
        self.size += 16 if ty == 'nat' else 8
        return offset

    def value(self, reg, slot):
        """Pass a nat by address and a word by value."""
        if slot not in self.nats:
            self.a.load(reg, SP, slot)
            return
        base = SP
        while slot > 4095:
            self.a.add_imm(reg, base, 4095)
            base, slot = reg, slot - 4095
        self.a.add_imm(reg, base, slot)

    def copy(self, dest, src):
        if dest in self.nats:
            self.value(0, dest)
            self.value(1, src)
            self.a.external('__gmpz_set')
        else:
            self.value(9, src)
            self.a.store(9, SP, dest)

    def enter(self):
        a = self.a
        remaining = (self.size + 15) & ~15
        if remaining > 32768:
            raise RuntimeError('native frame exceeds 32 KiB; split the function or use --backend c')
        a.word(0xa9bf7bfd)  # stp x29, x30, [sp, #-16]!
        a.add_imm(FP, SP, 0)
        while remaining:
            step = min(4080, remaining)
            a.sub_imm(SP, SP, step)
            remaining -= step
            if remaining:
                a.store(ZR, SP, 0)  # touch each page of a large frame
        incoming = ([self.out] if self.out is not None else []) + list(self.inputs.values())
        for i, slot in enumerate(incoming):
            if i >= 8:
                a.load(9, FP, 16 + 8 * (i - 8))
            a.store(i if i < 8 else 9, SP, slot)
        for slot in sorted(self.nats):
            self.value(0, slot)
            a.external('__gmpz_init')
        for name, ty in self.params:
            if ty == 'nat':
                self.copy(self.env[name], self.inputs[name])

    def leave(self, *results):
        for slot in sorted(self.nats):
            self.value(0, slot)
            self.a.external('__gmpz_clear')
        for reg, slot in enumerate(results):
            self.value(reg, slot)
        self.a.add_imm(SP, FP, 0)
        self.a.word(0xa8c17bfd)  # ldp x29, x30, [sp], #16
        self.a.ret()

    def call(self, name, args, dest):
        # Like the C backend, private functions returning nat take a leading
        # pointer into the caller's frame, never returning a pointer to locals.
        if dest in self.nats:
            args = [dest, *args]
        for i, slot in enumerate(args):
            self.value(i if i < 8 else 9, slot)
            if i >= 8:
                self.a.store(9, SP, 8 * (i - 8))
        self.a.bl(name)
        if dest not in self.nats:
            self.a.store(0, SP, dest)

    def number(self, digits, dest):
        a = self.a
        digits = digits.lstrip('0') or '0'
        if dest not in self.nats:
            a.imm(9, int(digits))
            a.store(9, SP, dest)
        else:
            self.value(0, dest)
            if len(digits) <= 20 and int(digits) < 2**64:
                a.imm(1, int(digits))
                a.external('__gmpz_set_ui')
            else:
                a.literal(1, digits.encode('ascii'))
                a.imm(2, 10)
                a.external('__gmpz_set_str')

    def nat_binary(self, op, left, right, dest):
        a = self.a
        if op in SIGNED or op == '-':
            self.value(0, left)
            self.value(1, right)
            a.external('__gmpz_cmp')
            a.word(0x93407c00)  # sxtw x0, w0 (GMP returns a signed C int)
            a.cmp(0, ZR)
            if op in SIGNED:
                a.cset(9, SIGNED[op])
                a.store(9, SP, dest)
                return
            # Natural subtraction saturates at zero, unlike GMP subtraction.
            subtract, done = object(), object()
            a.b_cond('ge', subtract)
            self.number('0', dest)
            a.b(done)
            a.label(subtract)
        self.value(0, dest)
        self.value(1, left)
        self.value(2, right)
        fn = {'+': 'add', '-': 'sub', '*': 'mul', '/': 'fdiv_q', '%': 'mod'}[op]
        a.external('__gmpz_' + fn)
        if op == '-':
            a.label(done)

    def binary(self, e, left, right, dest):
        a, op = self.a, e.op
        if left in self.nats:
            self.nat_binary(op, left, right, dest)
            return
        self.value(9, left)
        self.value(10, right)
        if op in UNSIGNED:
            a.cmp(9, 10)
            a.cset(9, UNSIGNED[op])
        elif e.pos in self.checked.fast_mod:
            if self.checked.fast_mod[e.pos] == 'reset':
                a.cmp(9, 10)
                a.csel(9, ZR, 9, 'eq')
            else:
                a.subs(11, 9, 10)
                a.csel(9, 11, 9, 'hs')
        elif op == '%':
            a.udiv(11, 9, 10)
            a.msub(9, 11, 10, 9)
        else:
            {'+': a.add, '-': a.sub, '*': a.mul, '/': a.udiv}[op](9, 9, 10)
        a.store(9, SP, dest)

    def expr(self, e, tail=False):
        a, op, args = self.a, e.op, e.args
        if op == 'var':
            return self.env[e.value]
        if op == 'let':
            self.env[e.value] = self.expr(args[0])
            result = self.expr(args[1], tail)
            del self.env[e.value]
            return result
        dest = self.temps[e.pos]
        if op == 'int':
            self.number(e.value, dest)
        elif op == 'bool':
            self.number('1' if e.value == 'true' else '0', dest)
        elif op == 'call':
            values = [self.expr(arg) for arg in args]
            if tail and e.value == self.recursive_name:
                # Simultaneous updates, including swaps and aliased nat inputs.
                for tmp, src in zip(self.staged, values):
                    self.copy(tmp, src)
                for (name, _), tmp in zip(self.params, self.staged):
                    self.copy(self.env[name], tmp)
                a.b(self.loop)
                return None  # This path doesn't return a value to its parent.
            if e.value == 'printWord':
                self.copy(dest, values[0])
                self.value(9, dest)
                a.store(9, SP, 0)
                a.literal(0, b'%llu\n')
                a.external('printf')
            else:
                self.call(e.value, values, dest)
        elif op == 'if':
            otherwise, done = object(), object()
            self.value(9, self.expr(args[0]))
            a.cbz(9, otherwise)
            yes = self.expr(args[1], tail)
            if yes is not None:
                self.copy(dest, yes)
                a.b(done)
            a.label(otherwise)
            no = self.expr(args[2], tail)
            if no is not None:
                self.copy(dest, no)
            a.label(done)
        elif op in ('&&', '||', '->'):
            # The RHS is only proved safe on the path where it executes.
            done = object()
            self.value(9, self.expr(args[0]))
            a.imm(10, int(op != '&&'))
            a.store(10, SP, dest)
            (a.cbnz if op == '||' else a.cbz)(9, done)
            self.copy(dest, self.expr(args[1]))
            a.label(done)
        elif op == '!':
            self.value(9, self.expr(args[0]))
            a.cmp(9, ZR)
            a.cset(9, 'eq')
            a.store(9, SP, dest)
        else:
            self.binary(e, self.expr(args[0]), self.expr(args[1]), dest)
        return dest

    def function(self, d):
        if d.recursive:
            self.recursive_name = d.name
            self.staged = [self.alloc(ty) for _, ty in d.params]
            self.loop = object()
        self.enter()
        if d.recursive:
            self.a.label(self.loop)
        value = self.expr(d.body, tail=d.recursive)
        if value is None:
            return  # unconditional tail jump
        if self.out is None:
            self.leave(value)
        else:
            self.copy_to_caller(value)
            self.leave()

    def copy_to_caller(self, value):
        self.value(0, self.out)
        self.value(1, value)
        self.a.external('__gmpz_set')

    def wrapper(self, d):
        """Checked C/Zig entry. Return the FireResult pair in x0 and x1."""
        a = self.a
        result, ok = self.alloc(), self.alloc()
        invalid, done = object(), object()
        self.enter()
        for name, ty in d.params:
            if ty == 'bool':
                self.value(9, self.env[name])
                a.imm(10, 1)
                a.cmp(9, 10)
                a.b_cond('hi', invalid)
        for clause in d.requires:
            self.value(9, self.expr(clause))
            a.cbz(9, invalid)
        self.call(d.name, list(self.inputs.values()), result)
        a.imm(9, 1)
        a.store(9, SP, ok)
        a.b(done)
        a.label(invalid)
        a.store(ZR, SP, result)
        a.store(ZR, SP, ok)
        a.label(done)
        self.leave(result, ok)

    def evaluation(self, d):
        a = self.a
        self.enter()
        result = self.expr(d.body)
        ty = self.checked.types[d.body.pos]
        a.literal(9, d.label.encode('utf8'))
        a.store(9, SP, 0)
        self.value(9, result)
        if ty == 'bool':
            a.literal(10, b'true')
            a.literal(11, b'false')
            a.cmp(9, ZR)
            a.csel(9, 10, 11, 'ne')
        a.store(9, SP, 8)
        fmt = {'bool': b'%s', 'nat': b'%Zd', 'u64': b'%llu'}[ty]
        a.literal(0, b'%s = ' + fmt + b'\n')
        a.external('__gmp_printf' if ty == 'nat' else 'printf')
        self.leave()


def emit_object(declarations, checked, executable=False):
    """Return relocatable object bytes and whether the linker needs GMP."""
    a = Arm64()
    exports = {}
    evaluations = []
    for d in declarations:
        if isinstance(d, Def):
            a.label(d.name)
            if not emit_leaf(a, d, checked):
                Frame(a, checked, [d.body], d.params, d.ty == 'nat').function(d)
            if not executable and exportable(d):
                exports['fire_' + d.name] = a.pc
                Frame(a, checked, d.requires, d.params).wrapper(d)
        elif executable and isinstance(d, Eval):
            entry = object()
            evaluations.append(entry)
            a.label(entry)
            Frame(a, checked, [d.body]).evaluation(d)
    if executable:
        exports['main'] = a.pc
        main = Frame(a, checked, [])
        result = main.alloc()
        main.enter()
        for entry in evaluations:
            a.bl(entry)
        a.store(ZR, SP, result)
        main.leave(result)
    text = a.finish()
    obj = object_file(text, exports, a.calls, a.literals)
    return obj, any(name.startswith('__gmp') for _, name in a.calls)
