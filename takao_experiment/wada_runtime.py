"""Operations used by the translated Python geometry, without a Lisp evaluator."""

import math
import operator
import re
from functools import cmp_to_key, reduce

from .wada_data import Pair, Vector, chain, items, key, split


class KitError(ValueError):
    pass


class LoopExit(Exception):
    pass


class TaggedExit(Exception):
    pass


def truth(predicate):
    return "t" if predicate else None


def head(pair):
    if isinstance(pair, Pair):
        return pair.head
    if pair is None:
        return None
    raise KitError(f"Expected a list, got {pair!r}")


def tail(pair):
    if isinstance(pair, Pair):
        return pair.tail
    if pair is None:
        return None
    raise KitError(f"Expected a list, got {pair!r}")


def eq(a, b):
    return a is b or type(a) is type(b) and isinstance(a, (str, int)) and a == b


def equal(a, b):
    if isinstance(a, Pair) and isinstance(b, Pair):
        return equal(a.head, b.head) and equal(a.tail, b.tail)
    return type(a) is type(b) and a == b


def take(sequence, n):
    if not isinstance(n, int) or n < 0:
        raise KitError(f"Invalid list index {n}")
    while n:
        if not isinstance(sequence, Pair):
            raise KitError("List index beyond the end")
        sequence = sequence.tail
        n -= 1
    return sequence


def nth(sequence, n):
    sequence = take(sequence, n)
    if not isinstance(sequence, Pair):
        raise KitError("List index beyond the end")
    return sequence.head


def last(sequence):
    if not isinstance(sequence, Pair):
        raise KitError("last needs a list")
    while isinstance(sequence.tail, Pair):
        sequence = sequence.tail
    return sequence


def append(*sequences):
    if not sequences:
        return None
    result = sequences[-1]
    for sequence in reversed(sequences[:-1]):
        result = chain(items(sequence), result)
    return result


def nconc(*sequences):
    if not sequences:
        return None
    result = sequences[-1]
    for sequence in reversed(sequences[:-1]):
        if sequence is not None:
            last(sequence).tail = result
            result = sequence
    return result


def nreverse(sequence):
    result = None
    while isinstance(sequence, Pair):
        after, sequence.tail = sequence.tail, result
        result, sequence = sequence, after
    return result


def replace_head(pair, value):
    if not isinstance(pair, Pair):
        raise KitError("Cannot replace car of an atom")
    pair.head = value
    return pair


def replace_tail(pair, value):
    if not isinstance(pair, Pair):
        raise KitError("Cannot replace cdr of an atom")
    pair.tail = value
    return pair


def assoc(item, sequence, same):
    for value in items(sequence):
        if isinstance(value, Pair) and same(item, value.head):
            return value
    return None


def member(item, sequence, same):
    while isinstance(sequence, Pair):
        if same(item, sequence.head):
            return sequence
        sequence = sequence.tail
    return None


def copy_pairs(value):
    if not isinstance(value, Pair):
        return value
    elements, suffix = split(value)
    return chain(map(copy_pairs, elements), suffix)


def remq(item, sequence, _count=None):
    values, suffix = split(sequence)
    return chain((value for value in values if not eq(item, value)), suffix)


def vector(size, initializer=None):
    values = list(initializer) if isinstance(initializer, Vector) else list(items(initializer))
    return Vector((values + [None] * size)[:size])


def change_vector(value, index, item):
    value[index] = item
    return item


def divide(*values):
    if not values:
        raise KitError("Division needs an argument")
    result, *rest = values
    for divisor in rest:
        if isinstance(result, int) and isinstance(divisor, int):
            q = abs(result) // abs(divisor)
            result = -q if (result < 0) != (divisor < 0) else q
        else:
            result /= divisor
    return result


def subtract(a, *rest):
    return reduce(operator.sub, rest, a)


def find_tate_center(frame, args):
    centers, center = args
    center_types = frame.read("centerpart")
    closest = None
    for candidate in items(centers):
        values = list(items(candidate))
        if len(values) != 2 or member(head(values[1]), center_types, eq) is None:
            continue
        position = values[0]
        # Start with the first eligible stroke. The old comparison converted its
        # uninitialized symbol to a large integer based on its memory address.
        if center is None or closest is None or abs(closest - center) > abs(position - center):
            closest = position
    return closest


def compare(function, *args):
    return truth(all(function(left, right) for left, right in zip(args, args[1:])))


def bind_pattern(pattern, value, bindings):
    if isinstance(pattern, str):
        bindings[pattern] = value
        return True
    if not isinstance(pattern, Pair):
        return eq(pattern, value)
    if pattern.head == "quote":
        return eq(head(pattern.tail), value)
    return (isinstance(value, Pair) and bind_pattern(pattern.head, value.head, bindings)
            and bind_pattern(pattern.tail, value.tail, bindings))


class Frame:
    __slots__ = ("root", "parent", "values")

    def __init__(self, root, parent=None, values=None):
        self.root = root
        self.parent = parent
        self.values = {} if values is None else values

    def read(self, name):
        frame = self
        while frame is not None:
            if name in frame.values:
                return frame.values[name]
            frame = frame.parent
        raise KitError(f"Unbound kit variable {name}")

    def bound(self, name):
        frame = self
        while frame is not None:
            if name in frame.values:
                return True
            frame = frame.parent
        return False

    def write(self, name, value):
        frame = self
        while frame.parent is not None and name not in frame.values:
            frame = frame.parent
        frame.values[name] = value
        return value

    def assign(self, bindings):
        # Multi-variable assignments compute all values before storing any of them.
        for name, value in reversed(bindings):
            self.write(name, value)
        return bindings[-1][1] if bindings else None

    def call(self, name, *args):
        function = self.root.functions.get(name)
        if function is not None:
            return function(self, args)
        primitive = PRIMITIVES.get(name)
        if primitive is not None:
            return primitive(*args)
        return self.context_call(name, args)

    def invoke(self, function, *args):
        if isinstance(function, str):
            return self.call(function, *args)
        if isinstance(function, Pair):
            callback = self.root.callbacks.get(key(function))
            if callback is not None:
                return callback(self, args)
        elif callable(function):
            return function(self, args)
        raise KitError(f"No translated Python callback for {key(function)}")

    def arguments(self, actual, required, optional, rest=None):
        n = len(required)
        if len(actual) < n or (rest is None and len(actual) > n + len(optional)):
            raise KitError(f"Invalid number of arguments ({len(actual)} for {required})")
        scope = Frame(self.root, self, dict(zip(required, actual)))
        for i, (name, default) in enumerate(optional, start=n):
            scope.values[name] = actual[i] if i < len(actual) else default(scope)
        if rest is not None:
            scope.values[rest] = chain(actual[n + len(optional):])
        return scope

    def let(self, definitions, body, sequential=False):
        scope = Frame(self.root, self)
        for name, init in definitions:
            scope.values[name] = init(scope if sequential else self)
        return body(scope)

    def iterate(self, declarations, condition, result, body, sequential=False):
        scope = Frame(self.root, self)
        for name, init, _ in declarations:
            scope.values[name] = init(scope if sequential else self)
        steps = [(name, step) for name, _, step in declarations if step is not None]
        try:
            while condition(scope) is None:
                body(scope)
                if sequential:
                    for name, step in steps:
                        scope.write(name, step(scope))
                else:
                    scope.assign([(name, step(scope)) for name, step in steps])
            return result(scope)
        except LoopExit as stop:
            return stop.args[0]

    def loop(self, body):
        try:
            while True:
                body(self)
        except LoopExit as stop:
            return stop.args[0]

    def match(self, value, cases):
        for pattern, body in cases:
            bindings = {}
            if bind_pattern(pattern, value, bindings):
                return body(Frame(self.root, self, bindings))
        return None

    def select(self, value, cases):
        for pattern, body in cases:
            if pattern == "t" or (member(value, pattern, eq) is not None if isinstance(pattern, Pair) else eq(value, pattern)):
                return body(self)
        return None

    def catch(self, tag, body):
        try:
            return body(self)
        except TaggedExit as stop:
            if eq(stop.args[0], tag):
                return stop.args[1]
            raise

    def context_call(self, name, args):
        if name == "funcall":
            function, *arguments = args
            return self.invoke(function, *arguments)
        if name == "apply":
            function, *arguments, final = args
            return self.invoke(function, *arguments, *items(final))
        if name in {"mapcar", "maplist", "mapcan", "mapcon", "mapc"}:
            sequence, fn = args
            if name in {"maplist", "mapcon"}:
                values = []
                current = sequence
                while isinstance(current, Pair):
                    values.append(current)
                    current = current.tail
            else:
                values = items(sequence)
            output = [self.invoke(fn, value) for value in values]
            if name == "mapc":
                return sequence
            if name in {"mapcan", "mapcon"}:
                return nconc(*output)
            return chain(output)
        if name in {"every", "some", "filter"}:
            sequence, fn = args
            if name == "every":
                return truth(all(self.invoke(fn, value) is not None for value in items(sequence)))
            if name == "some":
                while isinstance(sequence, Pair):
                    if self.invoke(fn, sequence.head) is not None:
                        return sequence
                    sequence = sequence.tail
                return None
            return chain(value for value in items(sequence) if self.invoke(fn, value) is not None)
        if name in {"sort", "sortl"}:
            sequence, compare_function = args

            def order(a, b):
                if self.invoke(compare_function, a, b) is not None:
                    return -1
                return 1 if self.invoke(compare_function, b, a) is not None else 0

            return chain(sorted(items(sequence), key=cmp_to_key(order)))
        if name == "putprop":
            symbol, value, name = args
            self.root.properties[(symbol, name)] = value
            return value
        if name == "get":
            return self.root.properties.get(args)
        if name == "remprop":
            return self.root.properties.pop(args, None)
        if name == "eval":
            value, = args
            if isinstance(value, str):
                return self.read(value)
            if not isinstance(value, Pair):
                return value
            callback = self.root.callbacks.get(key(value))
            if callback is not None:
                return callback(self, ())
            raise KitError("The port does not evaluate uncompiled kit code")
        if name == "boundp":
            return truth(isinstance(args[0], str) and self.bound(args[0]))
        if name == "definedp":
            return truth(args[0] in self.root.functions or args[0] in PRIMITIVES)
        if name == "set":
            return self.write(*args)
        raise KitError(f"Untranslated kit operation {name}")


class KitProgram:
    def __init__(self):
        self.functions = {}
        self.callbacks = {}
        self.properties = {}
        self.frame = Frame(self, values={"t": "t", "terminal-output": None, "standard-output": None})


def all_of(*thunks):
    value = "t"
    for get in thunks:
        value = get()
        if value is None:
            break
    return value


def any_of(*thunks):
    for get in thunks:
        value = get()
        if value is not None:
            return value
    return None


def conditional(*clauses):
    for condition, body in clauses:
        test = condition()
        if test is not None:
            return body() if body is not None else test
    return None


def exit_loop(*args):
    raise LoopExit(args[0] if args else None)


def throw(tag, value=None):
    raise TaggedExit(tag, value)


def noop(*args):
    return args[0] if args else None


def list_access(path):
    def access(value):
        for side in reversed(path):
            value = head(value) if side == "a" else tail(value)
        return value
    return access


PRIMITIVES = {
    "car": head, "cdr": tail, "cons": Pair, "list": lambda *values: chain(values),
    "ncons": lambda value: Pair(value, None), "nth": lambda index, value: nth(value, index),
    "nthcdr": lambda index, value: take(value, index),
    "last": last, "length": lambda value: sum(1 for _ in items(value)),
    "append": append, "nconc": nconc, "reverse": lambda value: chain(reversed(list(items(value)))),
    "nreverse": nreverse, "rplaca": replace_head, "rplacd": replace_tail,
    "copy": copy_pairs, "remq": remq,
    "atom": lambda value: truth(not isinstance(value, Pair)), "consp": lambda value: truth(isinstance(value, Pair)),
    "listp": lambda value: truth(isinstance(value, Pair)), "symbolp": lambda value: truth(value is None or isinstance(value, str)),
    "stringp": lambda value: truth(isinstance(value, bytes)), "numberp": lambda value: truth(isinstance(value, (int, float))),
    "floatp": lambda value: truth(isinstance(value, float)),
    "vectorp": lambda value: truth(isinstance(value, Vector)), "null": lambda value: truth(value is None),
    "not": lambda value: truth(value is None), "eq": lambda a, b: truth(eq(a, b)), "neq": lambda a, b: truth(not eq(a, b)),
    "equal": lambda a, b: truth(equal(a, b)), "assq": lambda a, b: assoc(a, b, eq), "assoc": lambda a, b: assoc(a, b, equal),
    "memq": lambda a, b: member(a, b, eq), "member": lambda a, b: member(a, b, equal), "mem": lambda a, b: member(a, b, equal),
    "vector": vector, "vref": operator.getitem, "vset": change_vector, "vsize": len,
    "string": lambda *values: bytes(values), "string-length": len, "sref": operator.getitem,
    "substring": lambda value, start, end=None: value[start:end], "string-append": lambda *values: b"".join(values),
    "string-equal": lambda a, b: truth(a == b), "number-value": lambda value: float(value.replace(b"^", b"e")),
    "pname": lambda name: name.encode("euc_jp", errors="surrogateescape"),
    "plus": lambda *values: sum(values), "times": lambda *values: math.prod(values),
    "difference": subtract, "minus": operator.neg, "quotient": divide,
    "remainder": lambda a, b: a - b * divide(a, b) if type(a) is type(b) is int else math.fmod(a, b),
    "max": max, "min": min, "abs": abs, "float": float, "fix": int, "sin": math.sin,
    "cos": math.cos, "atan": math.atan, "asin": math.asin, "acos": math.acos, "arccos": math.acos, "sqrt": math.sqrt,
    "exp": math.exp, "expt": pow, "log": math.log, "floor": math.floor, "ceiling": math.ceil,
    "fixp": lambda v: truth(type(v) is int), "zerop": lambda v: truth(v == 0),
    "plusp": lambda v: truth(v > 0), "minusp": lambda v: truth(v < 0),
    "0<": lambda v: truth(0 < v), "0>": lambda v: truth(0 > v), "0=": lambda v: truth(0 == v),
    "1+": lambda v: v + 1, "1-": lambda v: v - 1, "evenp": lambda v: truth(v % 2 == 0),
    "oddp": lambda v: truth(v % 2 != 0),
    "lessp": lambda *xs: compare(operator.lt, *xs), "greaterp": lambda *xs: compare(operator.gt, *xs),
    "=": lambda *xs: compare(operator.eq, *xs), "<=": lambda *xs: compare(operator.le, *xs),
    ">=": lambda *xs: compare(operator.ge, *xs),
    "logand": lambda *xs: reduce(operator.and_, xs), "logor": lambda *xs: reduce(operator.or_, xs),
    "logxor": lambda *xs: reduce(operator.xor, xs), "logshift": lambda n, shift: n << shift if shift >= 0 else n >> -shift,
    "exit": exit_loop, "throw": throw, "print": noop, "prind": noop, "princ": noop, "terpri": noop,
    "format": noop, "flush": noop, "break": noop,
}

# The old source uses both generic arithmetic and the fixnum/flonum spellings.
for alias, operation in {
    "+": "plus", "+$": "plus", "/+": "plus", "-": "difference", "-$": "difference", "/-": "difference",
    "*": "times", "*$": "times", "/*": "times", "/": "quotient", "//": "quotient", "/$": "quotient", "//$": "quotient",
    "\\": "remainder", "\\\\": "remainder", "/=": "=", "<$": "lessp", ">$": "greaterp", "<": "lessp", ">": "greaterp",
    "=$": "=", "<=$": "<=", ">=$": ">=", "fixnum": "fix", "minusp$": "minusp", "floornum": "floor",
    "0<$": "0<", "0>$": "0>", "0=$": "0=", "add1": "1+", "sub1": "1-",
}.items():
    PRIMITIVES[alias] = PRIMITIVES[operation]
for name in ("-", "-$", "/-"):
    PRIMITIVES[name] = lambda a, *rest: subtract(a, *rest) if rest else -a
for depth in range(2, 5):
    for bits in range(1 << depth):
        accessor = "".join("d" if bits & (1 << i) else "a" for i in range(depth))
        PRIMITIVES[f"c{accessor}r"] = list_access(accessor)
for index, name in enumerate(("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth")):
    PRIMITIVES[name] = list_access("a" + "d" * index)
