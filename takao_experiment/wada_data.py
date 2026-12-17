"""Read the byte-oriented source and data syntax of the legacy font kit."""

from dataclasses import dataclass
import re
import sys


PRIMITIVE_FILES = (
    "prim-pack", "prim-patch", "prim-jis2", "prim-jis3", "prim-hira", "prim-kata", "prim-sym",
    "prim-gothic", "prim-hira-gothic", "prim-kata-gothic",
)


@dataclass(slots=True, eq=False)
class Pair:
    head: object
    tail: object


class Vector(list):
    """The kit keeps affine matrices distinct from lists of points."""


def chain(values, tail=None):
    for value in reversed(list(values)):
        tail = Pair(value, tail)
    return tail


def items(node):
    while isinstance(node, Pair):
        yield node.head
        node = node.tail


def split(node):
    values = []
    while isinstance(node, Pair):
        values.append(node.head)
        node = node.tail
    return values, node


def plain(node):
    """Convert kit lists to the existing experiment JSON form, retaining dotted tails."""
    if isinstance(node, Pair):
        values, tail = split(node)
        result = [plain(item) for item in values]
        return result if tail is None else [*result, ".", plain(tail)]
    if isinstance(node, Vector):
        return [plain(item) for item in node]
    if node is None:
        return "nil"
    if isinstance(node, bytes):
        return node.decode("euc_jp", errors="backslashreplace")
    return node


def key(node):
    """Match embedded, pre-translated callbacks to their source notation."""
    if isinstance(node, Pair):
        values, tail = split(node)
        return tuple(map(key, values)), key(tail)
    if isinstance(node, Vector):
        return ("vector", *map(key, node))
    return node


_INTEGER = re.compile(rb"[+-]?\d+")
_FLOAT = re.compile(rb"[+-]?\d+(?:\.\d*)?(?:\^[+-]?\d+)?")
_DELIMITERS = b" \t\r\n\x1c()'`\",;"


class Reader:
    def __init__(self, data):
        self.data = data
        self.offset = 0

    def peek(self):
        return self.data[self.offset:self.offset + 1]

    def skip(self):
        while self.offset < len(self.data):
            ch = self.peek()
            if ch in b" \t\n\r\x1c":
                self.offset += 1
            elif ch == b";":
                end = self.data.find(b"\n", self.offset)
                self.offset = end + 1 if end >= 0 else len(self.data)
            else:
                return

    def forms(self):
        self.skip()
        while self.peek():
            if self.peek() == b")":
                self.offset += 1  # The historical reader ignores surplus top-level closers.
            else:
                yield self.read()
            self.skip()

    def read(self):
        self.skip()
        ch = self.peek()
        if not ch:
            raise ValueError("Unexpected end of kit data")
        if ch == b"(":
            self.offset += 1
            return self.read_list()
        if self.data.startswith(b"#(", self.offset):
            self.offset += 2
            return Vector(items(self.read_list()))
        if self.data.startswith(b"#'", self.offset):
            self.offset += 2
            return chain(("function", self.read()))
        unary = {b"'": "quote", b"`": "quasiquote", b",": "unquote"}
        if ch in unary:
            self.offset += 1
            operation = unary[ch]
            if ch == b"," and self.peek() == b"@":
                self.offset += 1
                operation = "splice"
            return chain((operation, self.read()))
        if ch == b'"':
            return self.read_string()
        return self.read_atom()

    def read_list(self):
        values = []
        while True:
            self.skip()
            ch = self.peek()
            if not ch:
                raise ValueError("Unclosed list in kit data")
            if ch == b")":
                self.offset += 1
                return chain(values)
            if ch == b".":
                self.offset += 1
                tail = self.read()
                self.skip()
                if self.peek() != b")":
                    raise ValueError(f"Invalid dotted list at byte {self.offset}")
                self.offset += 1
                return chain(values, tail)
            values.append(self.read())

    def read_string(self):
        self.offset += 1
        value = bytearray()
        while True:
            end = self.data.find(b'"', self.offset)
            if end < 0:
                raise ValueError("Unclosed byte string in kit data")
            value.extend(self.data[self.offset:end])
            self.offset = end + 1
            if self.peek() != b'"':
                return bytes(value)
            self.offset += 1
            value.append(ord('"'))

    def read_atom(self):
        token = bytearray()
        escaped = False
        while (ch := self.peek()) and ch not in _DELIMITERS:
            self.offset += 1
            if ch == b"/" and self.peek():
                escaped = True
                ch = self.peek()
                self.offset += 1
            token.extend(ch)
        if not token:
            raise ValueError(f"Unexpected byte at offset {self.offset}")
        if not escaped and _INTEGER.fullmatch(token):
            return int(token)
        if not escaped and _FLOAT.fullmatch(token):
            return float(bytes(token).replace(b"^", b"e"))
        if token == b"nil":
            return None
        try:
            return sys.intern(token.decode("euc_jp"))
        except UnicodeDecodeError:
            return sys.intern(token.decode("euc_jis_2004", errors="surrogateescape"))
