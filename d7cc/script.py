"""Follows skill scripts to learn when they play sounds and place the background.

Scripts are Lua 5.3, as text or compiled. They are not really run: everything the tool does
not know (the battle, the target, most functions of the game) is an Unknown. An Unknown
counts as true and as different from everything else, and a list of unknown length has one
entry. Nothing in a script can reach files or anything else outside of this module.
"""
import math
import operator
import re
import struct

from .archive import DAMAGE, AssetError

MAX_STEPS = 150000
MAX_DEPTH = 40


class Stop(Exception):
    """The script takes too long or does something odd. What happened before still counts."""


class Unknown:
    def __init__(self, label="", count=None):
        """count: how many numbered parts it has, if that is known."""
        self.label, self.parts, self.count = label, {}, count

    def put(self, key, value):
        """What scripts store in things that are not known does not matter."""

    def part(self, key):
        if self.count is not None and type(key) is int and not 0 < key <= self.count:
            return None
        if key not in self.parts:
            if len(self.parts) > 1000:
                raise Stop
            self.parts[key] = Unknown("%s.%s" % (self.label, key) if self.label and type(key) in (str, int) else "")
        return self.parts[key]


class Name(Unknown):
    """Something global that the script does not define itself, such as a function or a constant."""


class Table:
    def __init__(self, values=()):
        self.values = dict(enumerate(values, 1))
        self.count = 0

    def __len__(self):
        while self.count + 1 in self.values:
            self.count += 1
        while self.count and self.count not in self.values:
            self.count -= 1
        return self.count

    def list(self):
        return [self.values[n] for n in range(1, len(self) + 1)]


def _numbers(a, b):
    return type(a) in (int, float) and type(b) in (int, float)


def _whole(work):
    def run(a, b):
        if type(a) is float and a.is_integer():
            a = int(a)
        if type(b) is float and b.is_integer():
            b = int(b)
        return work(a, b) if type(a) is int and type(b) is int else Unknown()
    return run


def _shift(a, b):
    return 0 if abs(b) >= 64 else ((a & (1 << 64) - 1) << b if b >= 0 else (a & (1 << 64) - 1) >> -b) & (1 << 64) - 1


ARITHMETIC = {
    "+": operator.add, "-": operator.sub, "*": operator.mul, "%": operator.mod, "/": operator.truediv,
    "^": lambda a, b: float(a) ** b, "//": operator.floordiv,
    "&": _whole(operator.and_), "|": _whole(operator.or_), "~": _whole(operator.xor),
    "<<": _whole(_shift), ">>": _whole(lambda a, b: _shift(a, -b))}


def arithmetic(kind, a, b):
    if not _numbers(a, b):
        return Unknown()
    try:
        out = ARITHMETIC[kind](a, b)
    except (ArithmeticError, ValueError):
        return Unknown()
    if isinstance(out, complex) or type(out) is int and abs(out) >= 1 << 64 or type(out) is float and not math.isfinite(out):
        return Unknown()
    return out


def true(value):
    return value is not None and value is not False


def equal(a, b):
    if _numbers(a, b) or type(a) is type(b) and type(a) in (str, bool):
        return a == b
    if isinstance(a, Name) and isinstance(b, Name):
        return a.label == b.label
    return a is b


def less(a, b, same):
    if _numbers(a, b) or type(a) is type(b) is str:
        return a <= b if same else a < b
    return False


def size(value):
    return len(value) if isinstance(value, (Table, str)) else 1 if getattr(value, "count", None) is None else value.count


class Machine:
    """What text and compiled scripts share. host(name, arguments) answers the game's functions."""

    def __init__(self, host):
        self.host, self.steps, self.depth, self.globals = host, 0, 0, {}

    def step(self, count=1):
        self.steps += count
        if self.steps > MAX_STEPS:
            raise Stop

    def glob(self, name):
        if name not in self.globals:
            if len(self.globals) > 20000:
                raise Stop
            self.globals[name] = Name(name) if type(name) is str else Unknown()
        return self.globals[name]

    def index(self, thing, key):
        if isinstance(thing, Table):
            return thing.values.get(self.key(key))
        if isinstance(thing, Name) and thing.label == "_G":
            return self.glob(key)
        if isinstance(thing, Name) and type(key) is str:
            return self.glob(thing.label + "." + key)
        return thing.part(self.key(key)) if isinstance(thing, Unknown) else Unknown()

    def store(self, thing, key, value):
        if isinstance(thing, Name) and thing.label == "_G":
            self.globals[key if type(key) is str else ""] = value
        elif isinstance(thing, Table):
            if len(thing.values) > 20000:
                raise Stop
            thing.values[self.key(key)] = value
        elif isinstance(thing, Unknown):
            thing.put(key, value)

    @staticmethod
    def key(key):
        if type(key) is float and key.is_integer():
            return int(key)
        return key if isinstance(key, (str, int, float, bool)) else id(key)

    def call(self, work, given):
        """Always returns a list."""
        self.step()
        if callable(work):
            if self.depth >= MAX_DEPTH:
                raise Stop
            self.depth += 1
            try:
                return work(given)
            finally:
                self.depth -= 1
        if not isinstance(work, Name):
            return [Unknown()]
        name, first = work.label, given[0] if given else None
        if name == "rawget" and len(given) > 1:
            return [self.index(first, given[1])]
        if name == "pcall":
            return [True] + (self.call(first, given[1:]) if given else [])
        if name in ("math.floor", "math.ceil") and type(first) in (int, float):
            return [getattr(math, name[5:])(first)]
        if name in ("math.max", "math.min") and given and all(type(v) in (int, float) for v in given):
            return [(max if name == "math.max" else min)(given)]
        if name in ("ipairs", "pairs") and isinstance(first, Table):
            entries = list(first.values.items()) if name == "pairs" else list(enumerate(first.list(), 1))
            self.step(len(entries))
            entries = iter(entries)
            return [lambda _: list(next(entries, (None,)))]
        if name == "table.insert" and isinstance(first, Table) and len(given) == 2:
            self.store(first, size(first) + 1, given[1])
            return []
        return [self.host(name, given)]


# ---- text

TOKEN = re.compile(r"""\s*(?:
    (?P<number>0[xX][0-9a-fA-F]+|(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)
    |(?P<name>[A-Za-z_]\w*)
    |(?P<string>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')
    |(?P<sign>\.\.\.|\.\.|==|~=|<=|>=|<<|>>|//|::|[-+*/%^\#&~|<>=(){}\[\];:,.])
    )""", re.X | re.S)
SPACE = re.compile(r"(?:\s+|--\[(=*)\[.*?\]\1\]|--(?!\[=*\[)[^\n]*)+", re.S)
WORDS = set("and break do else elseif end false for function goto if in local nil not or repeat return then "
            "true until while".split())
BEFORE = {"or": 1, "and": 2, "<": 3, ">": 3, "<=": 3, ">=": 3, "~=": 3, "==": 3, "|": 4, "~": 5, "&": 6, "<<": 7,
          ">>": 7, "..": 8, "+": 9, "-": 9, "*": 10, "/": 10, "//": 10, "%": 10, "^": 12}
UNARY = 11


class Break(Exception):
    pass


class Return(Exception):
    def __init__(self, values):
        super().__init__()
        self.values = values


class Scope:
    def __init__(self, above=None):
        self.names, self.above = {}, above

    def find(self, name):
        scope = self
        while scope and name not in scope.names:
            scope = scope.above
        return scope


class Text:
    """Turns a script into nested functions: expressions take a scope and give a value."""

    def __init__(self, source, machine):
        self.tokens, at = [], 0
        while True:
            space = SPACE.match(source, at)
            at = space.end() if space else at
            if at >= len(source):
                break
            token = TOKEN.match(source, at)
            if not token:
                raise ValueError("unknown text")
            self.tokens.append((token.lastgroup, token[token.lastgroup]))
            at = token.end()
        self.tokens.append(("end", ""))
        self.at, self.deep, self.machine = 0, 0, machine

    def is_(self, *words):
        kind, word = self.tokens[self.at]
        return word in words and kind != "string"

    def take(self, *words):
        if self.is_(*words):
            self.at += 1
            return self.tokens[self.at - 1][1]
        return None

    def need(self, word):
        if not self.take(word):
            raise ValueError("%s expected" % word)

    def name(self):
        kind, word = self.tokens[self.at]
        if kind != "name" or word in WORDS:
            raise ValueError("name expected")
        self.at += 1
        return word

    def names(self):
        out = [self.name()]
        while self.take(","):
            out.append(self.name())
        return out

    def block(self, *ends):
        self.deep += 1
        if self.deep > 60:
            raise ValueError("too deep")
        work = []
        while not self.is_(*ends):
            if self.tokens[self.at][0] == "end":
                raise ValueError("unfinished")
            made = self.statement()
            if made:
                work.append(made)
        self.deep -= 1
        machine = self.machine

        def run(scope):
            for item in work:
                machine.step()
                item(scope)
        return run

    def statement(self):
        machine = self.machine
        if self.take(";"):
            return None
        if self.take("break"):
            def leave(scope):
                raise Break
            return leave
        if self.take("do"):
            body = self.block("end")
            self.need("end")
            return lambda scope: body(Scope(scope))
        if self.take("return"):
            values = [] if self.is_("end", "else", "elseif", "until", ";") or self.tokens[self.at][0] == "end" \
                else self.many()
            self.take(";")

            def give(scope):
                raise Return(self.values(values, scope))
            return give
        if self.take("if"):
            return self.choice()
        if self.take("while"):
            test = self.value()
            self.need("do")
            body = self.block("end")
            self.need("end")

            def again(scope):
                try:
                    while true(test(scope)):
                        machine.step()
                        body(Scope(scope))
                except Break:
                    pass
            return again
        if self.take("repeat"):
            body = self.block("until")
            self.need("until")
            test = self.value()

            def until(scope):
                try:
                    while True:
                        machine.step()
                        inner = Scope(scope)
                        body(inner)
                        if true(test(inner)):
                            break
                except Break:
                    pass
            return until
        if self.take("for"):
            return self.loop()
        if self.take("function"):
            path = [self.name()]
            while self.take(".", ":"):
                path.append(self.name())
            made = self.function(self.tokens[self.at - 2][1] == ":" and len(path) > 1)
            return lambda scope: self.store_path(path, made(scope), scope)
        if self.take("local"):
            if self.take("function"):
                name, made = self.name(), self.function()

                def named(scope):
                    scope.names[name] = None
                    scope.names[name] = made(scope)
                return named
            names = self.names()
            values = self.many() if self.take("=") else []

            def local(scope):
                got = self.values(values, scope)
                scope.names.update((n, got[k] if k < len(got) else None) for k, n in enumerate(names))
            return local
        targets = [self.suffixed()]
        if not self.is_("=", ","):
            if targets[0][0] != "call":
                raise ValueError("statement expected")
            return targets[0][1]
        while self.take(","):
            targets.append(self.suffixed())
        self.need("=")
        values = self.many()
        if any(t[2] is None for t in targets):
            raise ValueError("cannot assign")

        def assign(scope):
            got = self.values(values, scope)
            for k, target in enumerate(targets):
                target[2](scope, got[k] if k < len(got) else None)
        return assign

    def choice(self):
        cases = []
        while True:
            test = self.value()
            self.need("then")
            cases.append((test, self.block("elseif", "else", "end")))
            word = self.take("elseif", "else", "end")
            if word == "else":
                cases.append((lambda scope: True, self.block("end")))
                self.need("end")
            if word != "elseif":
                break

        def choose(scope):
            for test, body in cases:
                if true(test(scope)):
                    return body(Scope(scope))
            return None
        return choose

    def loop(self):
        names, machine = self.names(), self.machine
        ranged = self.take("=")
        if not ranged:
            self.need("in")
        values = self.many()
        self.need("do")
        body = self.block("end")
        self.need("end")

        def run(scope):
            got = self.values(values, scope) + [None] * 3

            def turn(items):
                machine.step()
                inner = Scope(scope)
                inner.names.update((n, items[k] if k < len(items) else None) for k, n in enumerate(names))
                body(inner)
            try:
                if ranged:
                    first, last, step = got[0], got[1], 1 if got[2] is None else got[2]
                    if not _numbers(first, last) or type(step) not in (int, float) or not step:
                        return turn([first])
                    while first <= last if step > 0 else first >= last:
                        turn([first])
                        first += step
                elif isinstance(got[0], Unknown) or not callable(got[0]):
                    turn([Unknown() for _ in names])
                else:
                    last = got[2]
                    while True:
                        items = machine.call(got[0], [got[1], last])
                        if not items or items[0] is None:
                            break
                        last = items[0]
                        turn(items)
            except Break:
                pass
            return None
        return run

    def store_path(self, path, value, scope):
        if len(path) == 1:
            return self.assign_name(path[0], value, scope)
        thing = self.read_name(path[0], scope)
        for key in path[1:-1]:
            thing = self.machine.index(thing, key)
        return self.machine.store(thing, path[-1], value)

    def read_name(self, name, scope):
        home = scope.find(name)
        return home.names[name] if home else self.machine.glob(name)

    def assign_name(self, name, value, scope):
        home = scope.find(name)
        (home.names if home else self.machine.globals)[name] = value

    def function(self, own=False):
        self.need("(")
        names, rest = ["self"] if own else [], False
        while not self.take(")"):
            if self.take("..."):
                rest = True
            else:
                names.append(self.name())
            if not self.is_(")"):
                self.need(",")
        body = self.block("end")
        self.need("end")

        def make(scope):
            def run(given):
                inner = Scope(scope)
                inner.names.update((n, given[k] if k < len(given) else None) for k, n in enumerate(names))
                inner.names["..."] = given[len(names):] if rest else []
                try:
                    body(inner)
                except Return as result:
                    return result.values
                return []
            return run
        return make

    # Expressions. Those that can give several values have an "all" next to them.
    def many(self):
        out = [self.value()]
        while self.take(","):
            out.append(self.value())
        return out

    @staticmethod
    def values(items, scope):
        out = []
        for n, item in enumerate(items):
            if n == len(items) - 1 and hasattr(item, "all"):
                out.extend(item.all(scope))
            else:
                out.append(item(scope))
        return out

    def value(self, above=0):
        self.deep += 1
        if self.deep > 60:
            raise ValueError("too deep")
        machine, sign = self.machine, self.take("not", "-", "#", "~")
        if sign:
            inner = self.value(UNARY)
            left = {"not": lambda scope: not true(inner(scope)), "#": lambda scope: size(inner(scope)),
                    "-": lambda scope: arithmetic("-", 0, inner(scope)),
                    "~": lambda scope: arithmetic("~", inner(scope), -1)}[sign]
        else:
            left = self.simple()
        while True:
            kind, word = self.tokens[self.at]
            if kind == "string" or BEFORE.get(word, 0) <= above:
                break
            self.at += 1
            right = self.value(BEFORE[word] - (word in ("..", "^")))
            left = self.joined(word, left, right, machine)
        self.deep -= 1
        return left

    @staticmethod
    def joined(word, left, right, machine):
        def run(scope):
            a = left(scope)
            if word == "and":
                return right(scope) if true(a) else a
            if word == "or":
                return a if true(a) else right(scope)
            b = right(scope)
            if word in ("==", "~="):
                return equal(a, b) == (word == "==")
            if word in ("<", "<="):
                return less(a, b, word == "<=")
            if word in (">", ">="):
                return less(b, a, word == ">=")
            return join(a, b) if word == ".." else arithmetic(word, a, b)
        return run

    def simple(self):
        kind, word = self.tokens[self.at]
        if kind == "number":
            self.at += 1
            value = int(word, 16) if word[:2] in ("0x", "0X") else int(word) if word.isdigit() else float(word)
            return lambda scope: value
        if kind == "string":
            self.at += 1
            value = re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t"}.get(m[1], m[1]), word[1:-1], flags=re.S)
            return lambda scope: value
        if self.take("nil", "true", "false"):
            value = {"nil": None, "true": True, "false": False}[word]
            return lambda scope: value
        if self.take("function"):
            return self.function()
        if self.take("{"):
            return self.table()
        if self.take("..."):
            def rest(scope):
                return (rest.all(scope) or [None])[0]
            rest.all = lambda scope: self.read_name("...", scope) if scope.find("...") else []
            return rest
        return self.suffixed()[1]

    def table(self):
        items = []
        while not self.take("}"):
            if self.take("["):
                key = self.value()
                self.need("]")
                self.need("=")
            elif self.tokens[self.at][0] == "name" and self.tokens[self.at + 1] == ("sign", "="):
                word = self.name()
                self.need("=")
                key = lambda scope, word=word: word
            else:
                key = None
            items.append((key, self.value()))
            if not self.is_("}") and not self.take(",", ";"):
                raise ValueError("unfinished table")
        plain = [item for key, item in items if key is None]

        def make(scope):
            out = Table(self.values(plain, scope))
            for key, item in items:
                if key is not None:
                    self.machine.store(out, key(scope), item(scope))
            return out
        return make

    def suffixed(self):
        """(kind, get, set) of a name with calls and fields after it."""
        machine = self.machine
        if self.take("("):
            inner = self.value()
            self.need(")")
            out = ("value", lambda scope: inner(scope), None)
        else:
            name = self.name()
            out = ("name", lambda scope: self.read_name(name, scope),
                   lambda scope, value: self.assign_name(name, value, scope))
        while True:
            get = out[1]
            if self.take("."):
                word = self.name()
                key = lambda scope, word=word: word
                out = self.field(get, key, machine)
            elif self.take("["):
                key = self.value()
                self.need("]")
                out = self.field(get, key, machine)
            elif self.is_("(", "{", ":") or self.tokens[self.at][0] == "string":
                method = self.name() if self.take(":") else None
                if self.take("("):
                    given = [] if self.is_(")") else self.many()
                    self.need(")")
                else:
                    given = [self.simple()]
                out = self.invoke(get, method, given, machine)
            else:
                return out

    @staticmethod
    def field(get, key, machine):
        return ("field", lambda scope: machine.index(get(scope), key(scope)),
                lambda scope, value: machine.store(get(scope), key(scope), value))

    def invoke(self, get, method, given, machine):
        def every(scope):
            work, values = get(scope), []
            if method:
                work, values = machine.index(work, method), [work]
            return machine.call(work, values + self.values(given, scope))

        def one(scope):
            return (every(scope) or [None])[0]
        one.all = every
        return ("call", one, None)


def join(a, b):
    if all(type(v) in (str, int, float) for v in (a, b)):
        out = "".join(v if type(v) is str else "%.14g" % v for v in (a, b))
        return out if len(out) < 10000 else Unknown()
    return Unknown()


# ---- compiled scripts

class Code:
    """One function of a compiled script."""

    def __init__(self, read, deep=0):
        if deep > 30:
            raise ValueError("too deep")
        read.text()
        read.take(8)
        self.given, self.rest, self.registers = read.take(3)
        self.work = read.list("I")
        self.fixed = [read.constant() for _ in range(read.number())]
        self.ups = [tuple(read.take(2)) for _ in range(read.number())]
        self.inner = [Code(read, deep + 1) for _ in range(read.number())]
        read.list("i")
        for _ in range(read.number()):
            read.text()
            read.take(8)
        for _ in range(read.number()):
            read.text()


class CodeReader:
    HEAD = b"\x1bLua\x53\0\x19\x93\r\n\x1a\n\4\x08\4\x08\x08" + struct.pack("<qd", 0x5678, 370.5)

    def __init__(self, data):
        if data[:len(self.HEAD)] != self.HEAD:
            raise ValueError("another kind of compiled script")
        self.data, self.at = data, len(self.HEAD) + 1

    def take(self, count):
        if count < 0 or self.at + count > len(self.data):
            raise ValueError("cut off")
        self.at += count
        return self.data[self.at - count:self.at]

    def number(self):
        value = struct.unpack("<i", self.take(4))[0]
        if not 0 <= value <= len(self.data):
            raise ValueError("damaged")
        return value

    def list(self, kind):
        count = self.number()
        return struct.unpack("<%d%s" % (count, kind), self.take(4 * count))

    def text(self):
        length = self.take(1)[0]
        if length == 0xFF:
            length = struct.unpack("<Q", self.take(8))[0]
        return self.take(length - 1).decode("utf-8", "replace") if length else None

    def constant(self):
        kind = self.take(1)[0]
        if kind in (0, 1):
            return bool(self.take(1)[0]) if kind else None
        if kind in (3, 0x13):
            return struct.unpack("<d" if kind == 3 else "<q", self.take(8))[0]
        if kind in (4, 0x14):
            return self.text()
        raise ValueError("unknown constant")


SIGNS = ("+", "-", "*", "%", "^", "/", "//", "&", "|", "~", "<<", ">>")


def compiled(code, ups, machine):
    """A function that follows the instructions of Lua 5.3."""

    def run(given):
        r = (given[:code.given] + [None] * 256)[:256]
        rest, at, top, turned = given[code.given:] if code.rest else [], 0, 0, set()

        def rk(n):
            return code.fixed[n - 256] if n >= 256 else r[n]

        def up(n):
            return ups[n][0][ups[n][1]]

        def put(first, values, count):
            """count: how many are wanted, or -1 for all."""
            if first + len(values) > 250:
                raise Stop
            if count >= 0:
                values = (values + [None] * count)[:count]
            r[first:first + len(values)] = values
            return first + len(values)

        while True:
            machine.step()
            word = code.work[at]
            at += 1
            op, a, c, b = word & 63, word >> 6 & 255, word >> 14 & 511, word >> 23
            bx = word >> 14
            jump = bx - 131071
            if op == 0:
                r[a] = r[b]
            elif op == 1:
                r[a] = code.fixed[bx]
            elif op == 2:
                r[a] = code.fixed[code.work[at] >> 6]
                at += 1
            elif op == 3:
                r[a] = bool(b)
                at += bool(c)
            elif op == 4:
                r[a:a + b + 1] = [None] * (b + 1)
            elif op == 5:
                r[a] = up(b)
            elif op == 6:
                r[a] = machine.index(up(b), rk(c))
            elif op == 7:
                r[a] = machine.index(r[b], rk(c))
            elif op == 8:
                machine.store(up(a), rk(b), rk(c))
            elif op == 9:
                ups[b][0][ups[b][1]] = r[a]
            elif op == 10:
                machine.store(r[a], rk(b), rk(c))
            elif op == 11:
                r[a] = Table()
            elif op == 12:
                r[a + 1] = r[b]
                r[a] = machine.index(r[b], rk(c))
            elif op <= 24:
                r[a] = arithmetic(SIGNS[op - 13], rk(b), rk(c))
            elif op == 25:
                r[a] = arithmetic("-", 0, r[b])
            elif op == 26:
                r[a] = arithmetic("~", r[b], -1)
            elif op == 27:
                r[a] = not true(r[b])
            elif op == 28:
                r[a] = size(r[b])
            elif op == 29:
                value = r[c]
                for n in range(c - 1, b - 1, -1):
                    value = join(r[n], value)
                r[a] = value
            elif op == 30:
                at += jump
            elif op in (31, 32, 33):
                left, right = rk(b), rk(c)
                if (equal(left, right) if op == 31 else less(left, right, op == 33)) != bool(a):
                    at += 1
            elif op == 34:
                if true(r[a]) != bool(c):
                    at += 1
            elif op == 35:
                if true(r[b]) == bool(c):
                    r[a] = r[b]
                else:
                    at += 1
            elif op in (36, 37):
                values = machine.call(r[a], r[a + 1:a + b] if b else r[a + 1:top])
                if op == 37:
                    return values
                top = put(a, values, c - 1)
            elif op == 38:
                return r[a:a + b - 1] if b else r[a:top]
            elif op == 39:
                r[a] += r[a + 2]
                if r[a] <= r[a + 1] if r[a + 2] > 0 else r[a] >= r[a + 1]:
                    at += jump
                    r[a + 3] = r[a]
            elif op == 40:
                if not _numbers(r[a], r[a + 1]) or type(r[a + 2]) not in (int, float) or not r[a + 2]:
                    r[a:a + 3] = [1, 1, 1]  # one turn
                r[a] -= r[a + 2]
                at += jump
            elif op == 41:
                if callable(r[a]):
                    values = machine.call(r[a], r[a + 1:a + 3])
                elif at in turned:
                    values = [None]
                    turned.discard(at)
                else:  # one turn with something unknown
                    values = [Unknown() for _ in range(c)]
                    turned.add(at)
                put(a + 3, values, c)
            elif op == 42:
                if r[a + 1] is not None:
                    r[a] = r[a + 1]
                    at += jump
            elif op == 43:
                more = c
                if not c:
                    more = code.work[at] >> 6
                    at += 1
                machine.step(b or max(0, top - a))
                for n, value in enumerate(r[a + 1:a + 1 + b] if b else r[a + 1:top], (more - 1) * 50 + 1):
                    machine.store(r[a], n, value)
            elif op == 44:
                inner = code.inner[bx]
                r[a] = compiled(inner, [(r, n) if here else ups[n] for here, n in inner.ups], machine)
            elif op == 45:
                top = put(a, list(rest), b - 1)
            else:
                raise Stop
    return run


def follow(data, host, targets=1):
    """Follow the function "main" of a script. False if the script cannot be read at all.

    targets: how many enemies are hit.
    """
    arg = Unknown("arg")
    for name in ("target", "baseTarget"):
        arg.parts[name] = Unknown("arg." + name, targets)
    machine = Machine(host)
    try:
        if data.startswith(b"\x1bLua"):
            chunk = compiled(Code(CodeReader(data)), [([Name("_G")], 0)], machine)
        else:
            text = Text(data.decode("utf-8-sig", "replace"), machine)
            text.tokens.append(("name", "end"))
            text.tokens[-2:] = [("name", "end"), ("end", "")]
            body = text.block("end")
            if text.tokens[text.at + 1][0] != "end":
                raise ValueError("more after the end")

            def chunk(given):
                try:
                    body(Scope())
                except Return as result:
                    return result.values
                return []
    except (*DAMAGE, RecursionError):
        return False
    try:
        made = (machine.call(chunk, []) or [None])[0]
        main = made.values.get("main") if isinstance(made, Table) else machine.globals.get("main")
        if not callable(main):
            return False
        machine.call(main, [arg, Unknown()])
    except (Stop, Break, AssetError, RecursionError, *DAMAGE):
        pass
    return True
