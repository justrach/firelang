"""Emit a standalone WebAssembly module from checked, total scalar Fire definitions."""

from syntax import Def


_VALTYPE = {'u64': b'\x7e', 'bool': b'\x7f'}  # i64, i32
_I64_OP = {
    '==': 0x51, '!=': 0x52, '<': 0x54, '>': 0x56, '<=': 0x58, '>=': 0x5a,
    '+': 0x7c, '-': 0x7d, '*': 0x7e, '/': 0x80, '%': 0x82,  # unsigned div/rem
}
_I32_OP = {'==': 0x46, '!=': 0x47}
_TRAP_IF = b'\x04\x40\x00\x0b'  # if (void); unreachable; end


def _u32(n):
    """Unsigned LEB128 for indices, lengths and counts."""
    out = bytearray()
    while n >= 128:
        out.append(0x80 | (n & 0x7f))
        n >>= 7
    out.append(n)
    return bytes(out)


def _i64(n):
    # i64.const takes signed LEB128, even for an unsigned Fire bit pattern.
    if n >= 1 << 63:
        n -= 1 << 64
    out = bytearray()
    while not -64 <= n < 64:
        out.append(0x80 | (n & 0x7f))
        n >>= 7
    out.append(n & 0x7f)
    return bytes(out)


def _sized(data):
    return _u32(len(data)) + data


def _vector(items):
    return _u32(len(items)) + b''.join(items)


def _section(number, items):
    return bytes([number]) + _sized(_vector(items))


def _body(d, checked, indices):
    types = checked.types
    bindings = {name: i for i, (name, _) in enumerate(d.params)}
    locals_ = []
    code = bytearray()

    def local(ty):
        index = len(d.params) + len(locals_)
        locals_.append(b'\x01' + _VALTYPE[ty])
        return index

    def emit(e):
        op, args = e.op, e.args
        if op == 'int':
            code.extend(b'\x42' + _i64(int(e.value.lstrip('0') or '0')))
        elif op == 'bool':
            code.extend((0x41, int(e.value == 'true')))
        elif op == 'var':
            code.extend(b'\x20' + _u32(bindings[e.value]))  # local.get
        elif op == 'let':
            emit(args[0])
            index = local(types[args[0].pos])
            code.extend(b'\x21' + _u32(index))  # local.set
            bindings[e.value] = index
            emit(args[1])
            del bindings[e.value]
        elif op == 'call':
            for arg in args:
                emit(arg)
            if e.value == 'printWord':
                # The host cannot change the proved return value.
                saved = _u32(local('u64'))
                code.extend(b'\x22' + saved + b'\x10\x00\x20' + saved)
            else:
                code.extend(b'\x10' + _u32(indices[e.value]))
        elif op == '!':
            emit(args[0])
            code.append(0x45)  # i32.eqz
        elif op in ('if', '&&', '||', '->'):
            # Only evaluate a guarded expression on the path proved safe by Fire.
            emit(args[0])
            if op == '||':
                code.append(0x45)  # evaluate the RHS when the LHS is false
            code.extend(b'\x04' + _VALTYPE[types[e.pos]])  # if (result ...)
            emit(args[1])
            code.append(0x05)  # else
            if op == 'if':
                emit(args[2])
            else:
                code.extend((0x41, int(op != '&&')))
            code.append(0x0b)  # end
        elif (op == '%' and args[1].op == 'int'
              and (m := int(args[1].value.lstrip('0') or '0')) > 0 and m & (m - 1) == 0):
            # Unsigned remainder by a literal power of two needs no branch or local.
            emit(args[0])
            code.extend(b'\x42' + _i64(m - 1) + b'\x83')  # i64.and
        elif op == '%' and e.pos in checked.fast_mod:
            # The proof bounds the quotient by one. Evaluate each operand once,
            # and only subtract on the path where the unsigned result fits.
            reset = checked.fast_mod[e.pos] == 'reset'
            a = _u32(local('u64'))
            emit(args[0])
            code.extend(b'\x22' + a)  # local.tee
            emit(args[1])
            if not reset:
                b = _u32(local('u64'))
                code.extend(b'\x22' + b)
            code.append(_I64_OP['==' if reset else '>='])
            code.extend(b'\x04\x7e')  # if (result i64)
            if reset:
                code.extend(b'\x42\x00')
            else:
                code.extend(b'\x20' + a + b'\x20' + b + b'\x7d')
            code.extend(b'\x05\x20' + a + b'\x0b')
        elif op in _I64_OP:
            emit(args[0])
            emit(args[1])
            ops = _I32_OP if types[args[0].pos] == 'bool' else _I64_OP
            code.append(ops[op])
        else:
            raise RuntimeError(f"unsupported WebAssembly operation '{op}'")

    # Validate the host ABI before evaluating even the first requirement. Each
    # subsequent clause may rely on all previous ones (e.g. for safe division).
    for i, (_, ty) in enumerate(d.params):
        if ty == 'bool':
            code.extend(b'\x20' + _u32(i))
            code.extend(b'\x41\x01\x4b' + _TRAP_IF)  # i32.gt_u(param, 1)
    for clause in d.requires:
        emit(clause)
        code.extend(b'\x45' + _TRAP_IF)  # i32.eqz
    emit(d.body)
    code.append(0x0b)
    return _sized(_vector(locals_) + code)


def emit_wasm(declarations, checked) -> bytes:
    """Export each definition by name; proofs and #eval have no runtime entries."""
    functions = [d for d in declarations if isinstance(d, Def)]
    if not functions:
        raise RuntimeError('no functions to export to WebAssembly')
    for d in functions:
        if d.recursive:
            raise RuntimeError(f"WebAssembly does not support recursive definition '{d.name}'")
        if d.ty not in _VALTYPE or any(ty not in _VALTYPE for _, ty in d.params):
            raise RuntimeError(f"WebAssembly supports only u64 and bool, not nat in '{d.name}'")

    console = any('Console.Write' in d.effects for d in functions)
    indices = {d.name: i for i, d in enumerate(functions, int(console))}
    signatures = {}
    imports = b''
    if console:
        signatures[b'\x60\x01\x7e\x00'] = 0  # (i64) -> void
        imports = _section(2, [_sized(b'fire') + _sized(b'printWord') + b'\x00\x00'])
    type_indices, exports, bodies = [], [], []
    for d in functions:
        params = _vector([_VALTYPE[ty] for _, ty in d.params])
        signature = b'\x60' + params + b'\x01' + _VALTYPE[d.ty]
        type_indices.append(_u32(signatures.setdefault(signature, len(signatures))))
        exports.append(_sized(d.name.encode('utf-8')) + b'\x00' + _u32(indices[d.name]))
        bodies.append(_body(d, checked, indices))

    return (b'\x00asm\x01\x00\x00\x00' + _section(1, signatures) + imports + _section(3, type_indices)
            + _section(7, exports) + _section(10, bodies))
