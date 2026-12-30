"""Patch only the disposable resident host created for this experiment."""
from hashlib import sha256
from pathlib import Path
import sys

BEFORE = "6dfc02ce96890d5984986b1a2346f2df2a73dc5787fb06fedbf5c8c5862796be"

def apply(root):
    path = Path(root) / "bootstrap/live/type.h"
    if path.is_symlink() or sha256(path.read_bytes()).hexdigest() != BEFORE:
        raise ValueError("unexpected type.h, refusing to patch")
    s = path.read_text()
    def replace(old, new):
        nonlocal s
        if s.count(old) != 1:
            raise ValueError(old)
        s = s.replace(old, new)
    replace("    TypeNode tree[TYPE_NODES];",
            "    uint32_t head, tail;\n    TypeNode tree[TYPE_NODES];")
    replace("    type_work.nodes = type_work.call = type_work.marks = 0;",
            "    type_work.nodes = type_work.call = type_work.marks = 0;\n    type_work.head = type_work.tail = 0;")
    replace("""    if (!type_word(e - type_work.d) || !type_word(op) || !type_token(r, r[e+1]) ||
        !type_word(r[e+8]) || !type_word(r[e+9])) return 0;
    type_work.tree[type_work.nodes++] = (TypeNode){ (uint32_t)e, (uint32_t)op, 0 };
    if (op == 6) {""",
"""    // Reserve the full six-word header at once. fire_type_start bounds
    // source length by sizeof key - 4, so both token fields fit in a word.
    size_t t = r[e+1];
    if (type_work.length > 16 * TYPE_NODES - 6 || e - type_work.d > UINT32_MAX ||
        t < 1024 || t > r[1] - 3 || r[t] < type_work.begin || r[t] >= type_work.end ||
        !r[t+1] || r[t+1] > type_work.end - r[t]) return 0;
    const uint32_t fields[6] = {
        (uint32_t)(e - type_work.d), (uint32_t)op,
        (uint32_t)(r[t] - type_work.begin), (uint32_t)r[t+1],
        (uint32_t)r[e+8], (uint32_t)r[e+9]
    };
    memcpy(type_work.key + type_work.length, fields, sizeof fields);
    type_work.length += 6;
    type_work.tree[type_work.nodes++] = (TypeNode){ (uint32_t)e, (uint32_t)op, 0 };
    if (op == 6) {
        // A one-based chain in private scratch preserves preorder, including
        // repeated calls. type_call consumes each link before binding it.
        uint32_t index = (uint32_t)type_work.nodes;
        if (type_work.tail) type_work.tree[type_work.tail-1].callee = index;
        else type_work.head = index;
        type_work.tail = index;""")
    replace("""    while (type_work.call < type_work.nodes) {
        TypeNode *n = &type_work.tree[type_work.call++];
        if (n->op == 6) return n->at;
    }
    return 0;""",
"""    if (!type_work.head) {
        type_work.call = type_work.nodes;
        return 0;
    }
    type_work.call = type_work.head;
    TypeNode *n = &type_work.tree[type_work.call-1];
    type_work.head = n->callee;
    n->callee = 0;
    return n->at;""")
    path.write_text(s)

if __name__ == '__main__':
    apply(sys.argv[1])
