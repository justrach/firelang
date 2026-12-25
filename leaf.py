"""Register-only AArch64 path for checked, straight-line Fire definitions."""


_ARITH = {'+': 'add', '-': 'sub', '*': 'mul', '/': 'udiv'}
_COND = {'==': 'eq', '!=': 'ne', '<': 'lo', '<=': 'ls', '>': 'hi', '>=': 'hs'}
_WORD = ('u64', 'bool')


class _Fallback(Exception):
    pass


def _scratch(reg):
    if reg > 15:
        raise _Fallback
    return reg


def _literal(e):
    return int(e.value.lstrip('0') or '0')


def emit_leaf(a, d, checked) -> bool:
    """Emit a complete private function, or leave the emitter untouched."""
    if d.recursive or len(d.params) > 8 or d.ty not in _WORD:
        return False
    if any(ty not in _WORD for _, ty in d.params):
        return False
    env = {name: i for i, (name, _) in enumerate(d.params)}
    code = []

    def expr(e, free, final=False):
        # Registers below free stay live. Only the last instruction can write x0.
        op, args = e.op, e.args
        if checked.types[e.pos] not in _WORD:
            raise _Fallback
        if op == 'var':
            return env[e.value]
        if op == 'let':
            value = expr(args[0], free)
            env[e.value] = value
            result = expr(args[1], max(free, value + 1), final)
            del env[e.value]
            return result

        rd = 0 if final else _scratch(free)
        if op in ('int', 'bool'):
            value = _literal(e) if op == 'int' else int(e.value == 'true')
            code.append(('imm', rd, value))
            return rd
        if op == '!':
            src = expr(args[0], free)
            code.append(('cmp', src, 31))
            code.append(('cset', rd, 'eq'))
            return rd
        if op not in _ARITH and op not in _COND and op != '%':
            raise _Fallback

        left, right = args
        if op == '+' and left.op == 'int':
            left, right = right, left
        rn = expr(left, free)
        if op in ('+', '-') and right.op == 'int' and _literal(right) <= 4095:
            code.append((_ARITH[op] + '_imm', rd, rn, _literal(right)))
            return rd
        rm = expr(right, max(free, rn + 1))
        if op in _ARITH:
            code.append((_ARITH[op], rd, rn, rm))
        elif op in _COND:
            code.append(('cmp', rn, rm))
            code.append(('cset', rd, _COND[op]))
        elif e.pos in checked.fast_mod:
            if checked.fast_mod[e.pos] == 'reset':
                code.append(('cmp', rn, rm))
                code.append(('csel', rd, 31, rn, 'eq'))
            else:
                # Keep the original dividend live until the conditional select.
                diff = _scratch(max(free, rn + 1))
                code.append(('subs', diff, rn, rm))
                code.append(('csel', rd, diff, rn, 'hs'))
        else:
            quotient = _scratch(max(free, rn + 1, rm + 1))
            code.append(('udiv', quotient, rn, rm))
            code.append(('msub', rd, quotient, rm, rn))
        return rd

    try:
        result = expr(d.body, 8, final=True)
    except _Fallback:
        return False
    for name, *operands in code:
        getattr(a, name)(*operands)
    if result != 0:
        a.mov(0, result)
    a.ret()
    return True
