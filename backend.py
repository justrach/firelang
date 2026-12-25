"""Lower checked Fire expressions to C11. Proofs have no runtime representation."""
import json

from syntax import Def, Eval
from zig_bindings import exportable

C_TYPE = {'u64': 'uint64_t', 'bool': 'bool', 'nat': 'mpz_t'}


class Frame:
    """Each activation owns its GMP temporaries, even across tail jumps."""
    def __init__(self, checked):
        self.types = checked.types
        self.fast_mod = checked.fast_mod
        self.env = {}
        self.locals = []
        self.cleanup = []
        self.lines = []
        self.indent = 1

    def write(self, line):
        self.lines.append('    ' * self.indent + line)

    def temp(self, ty):
        name = f't{len(self.locals)}'
        decl = f'{C_TYPE[ty]} {name};'
        if ty == 'nat':
            decl += f' mpz_init({name});'
            self.cleanup.append(f'    mpz_clear({name});')
        self.locals.append('    ' + decl)
        return name

    def assign(self, dest, src, ty):
        if ty == 'nat':
            self.write(f'mpz_set({dest}, {src});')
        else:
            self.write(f'{dest} = {src};')

    def branch(self, cond, yes, no):
        self.write(f'if ({cond}) {{')
        self.indent += 1
        yes()
        self.indent -= 1
        self.write('} else {')
        self.indent += 1
        no()
        self.indent -= 1
        self.write('}')

    def expr(self, e):
        op, args, ty = e.op, e.args, self.types[e.pos]
        if op == 'var':
            return self.env[e.value]
        if op == 'bool':
            return e.value
        if op == 'int':
            if ty == 'u64':
                return f'UINT64_C({e.value.lstrip("0") or "0"})'
            dest = self.temp(ty)
            self.write(f'mpz_set_str({dest}, "{e.value}", 10);')
            return dest
        if op == 'let':
            self.env[e.value] = self.expr(args[0])
            out = self.expr(args[1])
            del self.env[e.value]
            return out

        dest = self.temp(ty)
        if op == 'call':
            params = [self.expr(arg) for arg in args]
            if e.value == 'printWord':
                self.assign(dest, params[0], ty)
                self.write(f'printf("%" PRIu64 "\\n", {dest});')
                return dest
            if ty == 'nat':
                params.insert(0, dest)
            prefix = '' if ty == 'nat' else dest + ' = '
            self.write(f'{prefix}local_{e.value}({", ".join(params)});')
            return dest

        a = self.expr(args[0])
        if op == 'if':
            self.branch(a, lambda: self.assign(dest, self.expr(args[1]), ty),
                        lambda: self.assign(dest, self.expr(args[2]), ty))
        elif op in ('&&', '||', '->'):
            # The checker assumes the RHS executes only on this path.
            self.write(f'{dest} = {"false" if op == "&&" else "true"};')
            self.write(f'if ({"!" if op == "||" else ""}{a}) {{')
            self.indent += 1
            self.assign(dest, self.expr(args[1]), ty)
            self.indent -= 1
            self.write('}')
        elif op == '!':
            self.write(f'{dest} = !{a};')
        else:
            b = self.expr(args[1])
            if self.types[args[0].pos] == 'nat':
                if ty == 'bool':
                    self.write(f'{dest} = mpz_cmp({a}, {b}) {op} 0;')
                else:
                    fn = {'+': 'add', '-': 'sub', '*': 'mul', '/': 'fdiv_q', '%': 'mod'}[op]
                    self.write(f'mpz_{fn}({dest}, {a}, {b});')
                    if op == '-':
                        self.write(f'if (mpz_sgn({dest}) < 0) mpz_set_ui({dest}, 0);')
            elif e.pos in self.fast_mod:
                if self.fast_mod[e.pos] == 'reset':
                    self.write(f'{dest} = {a} == {b} ? UINT64_C(0) : {a};')
                else:
                    self.write(f'{dest} = {a} >= {b} ? {a} - {b} : {a};')
            else:
                self.write(f'{dest} = {a} {op} {b};')
        return dest

    def tail(self, e, d, result):
        """Lower tail self-calls to simultaneous parameter replacement and a jump."""
        if e.op == 'if':
            self.branch(self.expr(e.args[0]), lambda: self.tail(e.args[1], d, result),
                        lambda: self.tail(e.args[2], d, result))
        elif e.op == 'let':
            self.env[e.value] = self.expr(e.args[0])
            self.tail(e.args[1], d, result)
            del self.env[e.value]
        elif e.op == 'call' and e.value == d.name:
            updates = []
            for (key, ty), arg in zip(d.params, e.args):
                scratch = self.temp(ty)
                self.assign(scratch, self.expr(arg), ty)
                updates.append((self.env[key], scratch, ty))
            for update in updates:
                self.assign(*update)
            self.write('continue;')
        else:
            self.assign(result, self.expr(e), d.ty)
            self.write('break;')

    def function(self, d):
        result = 'out' if d.ty == 'nat' else self.temp(d.ty)
        ret = 'void' if d.ty == 'nat' else C_TYPE[d.ty]
        params = ['mpz_ptr out'] if d.ty == 'nat' else []
        for key, ty in d.params:
            name = f'arg_{key}'
            params.append(f'{"mpz_srcptr" if ty == "nat" else C_TYPE[ty]} {name}')
            if d.recursive and ty == 'nat':
                self.env[key] = self.temp(ty)
                self.assign(self.env[key], name, ty)
            else:
                self.env[key] = name
        header = f'static {ret} local_{d.name}({", ".join(params) or "void"}) {{'
        if d.recursive:
            self.write('for (;;) {')
            self.indent += 1
            self.tail(d.body, d, result)
            self.indent -= 1
            self.write('}')
        else:
            self.assign(result, self.expr(d.body), d.ty)
        ending = [] if d.ty == 'nat' else [f'    return {result};']
        return '\n'.join([header, *self.locals, *self.lines, *self.cleanup, *ending, '}'])

    def wrapper(self, d):
        """Accept only scalar words at the ABI. Check guards in proof order."""
        self.env = {name: 'arg_' + name for name, _ in d.params}
        params = ', '.join('uint64_t ' + arg for arg in self.env.values()) or 'void'
        header = f'FireResult fire_{d.name}({params}) {{'
        self.write('FireResult answer = {0, 0};')
        for name, ty in d.params:
            if ty == 'bool':
                self.write(f'if ({self.env[name]} > 1) goto done;')
        for clause in d.requires:
            predicate = self.expr(clause)
            self.write(f'if (!{predicate}) goto done;')
        self.write(f'answer.value = local_{d.name}({", ".join(self.env.values())});')
        self.write('answer.ok = 1;')
        if d.requires or any(t == 'bool' for _, t in d.params):
            self.lines.append('done:')
        return '\n'.join([header, *self.locals, *self.lines, *self.cleanup, '    return answer;', '}'])

    def evaluation(self, d):
        out = self.expr(d.body)
        label = json.dumps(d.label, ensure_ascii=False)
        ty = self.types[d.body.pos]
        if ty == 'nat':
            self.write(f'gmp_printf("%s = %Zd\\n", {label}, {out});')
        elif ty == 'bool':
            self.write(f'printf("%s = %s\\n", {label}, {out} ? "true" : "false");')
        else:
            self.write(f'printf("%s = %" PRIu64 "\\n", {label}, {out});')


def emit(declarations, checked, executable=False):
    blocks = ['#include <stdint.h>\n#include <stdbool.h>\n#include <stdio.h>\n#include <inttypes.h>']
    if uses_gmp(checked):
        blocks.append('#include <gmp.h>')
    if not executable:
        blocks.append('typedef struct { uint64_t value; uint64_t ok; } FireResult;')
    main = Frame(checked)
    for d in declarations:
        if isinstance(d, Def):
            blocks.append(Frame(checked).function(d))
            if not executable and exportable(d):
                blocks.append(Frame(checked).wrapper(d))
        elif executable and isinstance(d, Eval):
            main.evaluation(d)
    if executable:
        blocks.append('\n'.join(['int main(void) {', *main.locals, *main.lines, *main.cleanup,
                                 '    return 0;', '}']))
    return '\n\n'.join(blocks) + '\n'


def uses_gmp(checked):
    return 'nat' in checked.types.values() or any(
        ty == 'nat' for d in checked.functions.values() for _, ty in d.params)
