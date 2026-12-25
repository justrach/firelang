"""Fire syntax. Positions are character offsets in the original source."""

from dataclasses import dataclass
import re


class FireError(Exception):
    def __init__(self, pos: int, message: str):
        super().__init__(message)
        self.pos = pos


@dataclass(frozen=True)
class Expr:
    op: str
    args: tuple["Expr", ...] = ()
    value: str = ""
    pos: int = 0


@dataclass
class Def:
    name: str
    params: list[tuple[str, str]]
    ty: str
    requires: list[Expr]
    ensures: list[Expr]
    body: Expr
    pos: int
    partial: bool = False
    param_positions: tuple[int, ...] = ()
    effects: frozenset[str] = frozenset()
    decreases: 'Expr | None' = None

    @property
    def recursive(self):
        return self.partial or self.decreases is not None


@dataclass
class Theorem:
    name: str
    params: list[tuple[str, str]]
    body: Expr
    pos: int
    param_positions: tuple[int, ...] = ()


@dataclass
class Eval:
    body: Expr
    pos: int
    label: str


@dataclass(frozen=True)
class _Token:
    text: str
    pos: int


_KEYWORDS = set("def partial theorem requires ensures by decide u64 nat bool true false if then else let".split())
_ALIASES = {"→": "->", "≤": "<=", "≥": ">=", "≠": "!=", "∧": "&&", "∨": "||", "=": "=="}
_PRECEDENCE = {
    "->": 1, "||": 2, "&&": 3,
    "==": 4, "!=": 4,
    "<": 5, "<=": 5, ">": 5, ">=": 5,
    "+": 6, "-": 6,
    "*": 7, "/": 7, "%": 7,
}
_TOKEN = re.compile(
    r"--[^\r\n]*|\s+|#eval\b|\w+|:=|->|\|\||&&|==|!=|<=|>="
    r"|[\[\].(),:;!<>+*/%=→≤≥≠∧∨-]|(?P<bad>.)", re.ASCII
)


def _lex(source):
    for match in _TOKEN.finditer(source):
        text, pos = match.group(), match.start()
        if text.isspace() or text.startswith("--"):
            continue
        if match.lastgroup == "bad":
            hint = '; this tool reads expressions only, statements in braces are for fire check, build and run' if text == '{' else ''
            raise FireError(pos, f"unexpected character {text!r}{hint}")
        if text[0].isdigit():
            if re.fullmatch(r"0x[0-9A-Fa-f]+(?:_[0-9A-Fa-f]+)*", text):
                text = str(int(text, 16))
            elif not re.fullmatch(r"[0-9]+(?:_[0-9]+)*", text):
                raise FireError(pos, f"invalid integer {text!r}")
            text = text.replace("_", "")
        yield _Token(_ALIASES.get(text, text), pos)
    yield _Token("", len(source))


class _Parser:
    def __init__(self, source):
        self.source = source
        self.refinements = set()
        self.tokens = _lex(source)
        self.current = next(self.tokens)

    def advance(self):
        token = self.current
        self.current = next(self.tokens)
        return token

    def accept(self, text):
        if self.current.text != text:
            return False
        self.advance()
        return True

    def expected(self, description):
        got = repr(self.current.text) if self.current.text else "end of input"
        raise FireError(self.current.pos, f"expected {description}, got {got}")

    def expect(self, text):
        if not self.accept(text):
            self.expected(repr(text))

    def identifier(self):
        text = self.current.text
        if not text.isidentifier() or text in _KEYWORDS:
            self.expected("an identifier")
        return self.advance().text

    def type_name(self, binding, pos, clauses):
        token = self.current
        if token.text in self.refinements:
            self.advance()
            arg = Expr('var', value=binding, pos=pos)
            clauses.append(Expr('call', (arg,), token.text, token.pos))
            return 'u64'
        if token.text not in ('u64', 'nat', 'bool', 'Words', 'MutWords'):
            self.expected("'u64', 'nat', 'bool', 'Words', 'MutWords' or an earlier refinement")
        return self.advance().text

    def effects(self):
        if not self.accept('uses'):
            return frozenset()
        self.expect('[')
        if self.accept(']'):
            return frozenset()
        self.expect('Console')
        self.expect('.')
        self.expect('Write')
        self.expect(']')
        return frozenset({'Console.Write'})

    def parens(self, item):
        self.expect("(")
        if self.accept(")"):
            return []
        items = [item()]
        while self.accept(","):
            items.append(item())
        self.expect(")")
        return items

    def declaration(self):
        token = self.current
        if self.accept("#eval"):
            start = self.current.pos
            body = self.expr()
            raw = self.source[start:self.current.pos]
            label = " ".join(re.sub(r"--[^\r\n]*", "", raw).split())
            return Eval(body, token.pos, label)

        # A refinement is a total predicate in its own lexical scope. Using
        # it adds a contract, never a cast or an unchecked assumption.
        if self.accept('type'):
            name = self.identifier()
            self.expect(':=')
            self.expect('u64')
            self.expect('where')
            self.self_pos = None
            predicate = self.expr()
            if self.self_pos is None:
                raise FireError(token.pos, "refinement must reference 'self'")
            self.refinements.add(name)
            return Def(name, [('self', 'u64')], 'bool', [], [], predicate, token.pos,
                       param_positions=(self.self_pos,))

        partial = self.accept("partial")
        if partial:
            self.expect("def")
        elif token.text in ("def", "theorem"):
            self.advance()
        else:
            self.expected("'def', 'partial def', 'theorem' or '#eval'")
        name = self.identifier()
        positions, requires, ensures = [], [], []

        def located_parameter():
            positions.append(self.current.pos)
            key = self.identifier()
            self.expect(':')
            return key, self.type_name(key, positions[-1], requires)

        params = self.parens(located_parameter)
        colon = self.current.pos
        self.expect(":")
        if token.text == "theorem":
            body = self.expr()
            for pre in reversed(requires):
                body = Expr('->', (pre, body), pos=pre.pos + len(pre.value))
            self.expect(":=")
            self.expect("by")
            self.expect("decide")
            return Theorem(name, params, body, token.pos, tuple(positions))

        ty = self.type_name('result', colon, ensures)
        effects = self.effects()
        while self.accept("requires"):
            requires.append(self.expr())
        while self.accept("ensures"):
            ensures.append(self.expr())
        if self.current.text == "checks":
            raise FireError(self.current.pos, "'checks' needs the native compiler. Use fire check.")
        if partial and self.current.text == "decreases":
            raise FireError(self.current.pos, "'decreases' needs def, not partial def")
        decreases = self.expr() if self.accept("decreases") else None
        if decreases and self.current.text == ",":
            raise FireError(self.current.pos, "'decreases' takes one number")
        if decreases and self.current.text == "ensures":
            raise FireError(self.current.pos, "'decreases' must come after 'ensures'")
        if self.current.text == "requires":
            raise FireError(self.current.pos, "'requires' must come before 'ensures' and 'decreases'")
        self.expect(":=")
        return Def(name, params, ty, requires, ensures, self.expr(), token.pos, partial,
                   tuple(positions), effects, decreases)

    def expr(self, minimum=1):
        left = self.prefix()
        while _PRECEDENCE.get(self.current.text, 0) >= minimum:
            op = self.advance()
            level = _PRECEDENCE[op.text]
            # Only implication can absorb another operator at the same level.
            right = self.expr(level if op.text == "->" else level + 1)
            left = Expr(op.text, (left, right), pos=op.pos)
        return left

    def prefix(self):
        token = self.current
        text, pos = token.text, token.pos
        if self.accept("!"):
            return Expr("!", (self.prefix(),), pos=pos)
        if self.accept("("):
            body = self.expr()
            self.expect(")")
            return body
        if self.accept("if"):
            cond = self.expr()
            self.expect("then")
            yes = self.expr()
            self.expect("else")
            return Expr("if", (cond, yes, self.expr()), pos=pos)
        if self.accept("let"):
            name = self.identifier()
            self.expect(":=")
            value = self.expr()
            self.expect(";")
            return Expr("let", (value, self.expr()), name, pos)
        if text.isdigit():
            return Expr("int", value=self.advance().text, pos=pos)
        if text in ("true", "false"):
            return Expr("bool", value=self.advance().text, pos=pos)
        if text.isidentifier() and text not in _KEYWORDS:
            name = self.identifier()
            # zig-lib --symbol parses the signature here but gives the original
            # source to native firec for checking and code generation.
            if name in ('Float', 'Bit') and self.accept('.'):
                name += '.' + self.identifier()
                return Expr("call", tuple(self.parens(self.expr)), name, pos)
            if self.current.text == "(":
                return Expr("call", tuple(self.parens(self.expr)), name, pos)
            if name == 'self':
                self.self_pos = pos
            return Expr("var", value=name, pos=pos)
        self.expected("an expression")


def parse(source: str) -> list:
    parser = _Parser(source)
    declarations = []
    while parser.current.text:
        declarations.append(parser.declaration())
    return declarations
