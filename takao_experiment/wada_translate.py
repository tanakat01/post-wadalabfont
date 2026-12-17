"""Build the checked-in Python port from the pinned upstream geometry source.

The experiment imports the generated Python module. This build-time translator
does not run legacy code and is not used when processing font data.
"""

import argparse
from io import StringIO
from pathlib import Path
from tokenize import OP, generate_tokens

from .wada_data import PRIMITIVE_FILES, Pair, Reader, Vector, chain, items, key, split


SOURCES = (
    "pack", "lib", "disp", "yokosort", "mincho", "sym", "type1", "gothic", "newjoint", "center",
    "limit", "unit", "transform", "naal", "hiranew", "region", "out2ps", "outline", "limitrule",
)
SOURCE_COMMIT = "41b4b80b31c43342d1c59d3f46a322f8fb31244b"


def call(name, *args):
    return chain((name, *args))


def quoted(value):
    return call("quote", value)


def tuple_code(values):
    return "(" + ", ".join(values) + ("," if values else "") + ")"


def bindings(value):
    for item in items(value):
        if isinstance(item, Pair):
            yield item.head, list(items(item.tail))
        else:
            yield item, []


def identifier(value):
    return "".join(c if c.isascii() and c.isalnum() else "_" for c in value).strip("_") or "operator"


def wrap_python(line, width=110):
    """Break wide generated expressions at commas inside brackets."""
    if len(line) <= width:
        return line
    breaks = []
    depth = 0
    for token in generate_tokens(StringIO(line).readline):
        if token.type != OP:
            continue
        if token.string in ("(", "[", "{"):
            depth += 1
        elif token.string in (")", "]", "}"):
            depth -= 1
        elif token.string == "," and depth:
            breaks.append((token.end[1], depth))
    indent = len(line) - len(line.lstrip())
    output = []
    start = 0
    prefix = ""
    last = None
    for position, depth in breaks:
        if position - start + len(prefix) > width and last is not None:
            end, nesting = last
            output.append(prefix + line[start:end].lstrip() if start else line[:end])
            start = end
            prefix = " " * (indent + 4 * min(nesting, 5))
        last = (position, depth)
    output.append(prefix + line[start:].lstrip() if start else line)
    return "\n".join(output)


class Translator:
    def __init__(self):
        self.functions = []
        self.install = []
        self.callback_ids = {}
        self.ordinal = 0

    def allocate(self, name):
        self.ordinal += 1
        return f"_{identifier(name)}_{self.ordinal}"

    def literal(self, value):
        if isinstance(value, Vector):
            return "Vector(" + tuple_code([self.literal(v) for v in value]) + ")"
        if not isinstance(value, Pair):
            return repr(value)
        values, tail = split(value)
        return "chain(" + tuple_code([self.literal(v) for v in values]) + ", " + self.literal(tail) + ")"

    def sequence(self, forms):
        values = [self.expr(form) for form in forms]
        if not values:
            return "None"
        if len(values) == 1:
            return values[0]
        return tuple_code(values) + "[-1]"

    def block(self, forms):
        return "lambda e: " + self.sequence(forms)

    def expr(self, form):
        if isinstance(form, str):
            return "'t'" if form == "t" else f"e.read({form!r})"
        if not isinstance(form, Pair):
            return self.literal(form)

        op, *args = items(form)
        if op == "quote":
            self.scan_callbacks(args[0])
            return self.literal(args[0])
        if op == "quasiquote":
            return self.quasiquote(args[0])
        if op in {"function", "lambda"}:
            fn = args[0] if op == "function" else form
            if isinstance(fn, str):
                return repr(fn)
            if not isinstance(fn, Pair) or fn.head != "lambda":
                raise ValueError(f"Unsupported function form: {key(fn)}")
            formal, *body = items(fn.tail)
            return self.function("callback", formal, body)
        if op in {"comment", "declare"}:
            return "None"
        if op == "progn":
            return self.sequence(args)
        if op == "prog1":
            return tuple_code([self.expr(arg) for arg in args]) + "[0]"
        if op == "prog2":
            return tuple_code([self.expr(arg) for arg in args]) + "[1]"
        if op == "setq":
            pairs = [(name, value) for name, value in zip(args[::2], args[1::2], strict=True)]
            if len(pairs) == 1:
                name, value = pairs[0]
                return f"e.write({name!r}, {self.expr(value)})"
            return "e.assign(" + tuple_code([f"({name!r}, {self.expr(value)})" for name, value in pairs]) + ")"
        if op == "push":
            value, name = args
            return f"e.write({name!r}, Pair({self.expr(value)}, e.read({name!r})))"
        if op == "pop":
            name, = args
            return f"(head(e.read({name!r})), e.write({name!r}, tail(e.read({name!r}))))[0]"
        if op in {"and", "or"}:
            helper = "all_of" if op == "and" else "any_of"
            return helper + "(" + ", ".join(f"lambda: {self.expr(arg)}" for arg in args) + ")"
        if op == "cond":
            clauses = []
            for condition, *forms in map(lambda node: list(items(node)), args):
                body = f"lambda: {self.sequence(forms)}" if forms else "None"
                clauses.append(f"(lambda: {self.expr(condition)}, {body})")
            return "conditional(" + ", ".join(clauses) + ")"
        if op in {"let", "lets"}:
            parameters = [f"({name!r}, {self.block(forms)})" for name, forms in bindings(args[0])]
            return f"e.let({tuple_code(parameters)}, {self.block(args[1:])}, sequential={op == 'lets'})"
        if op in {"do", "do*", "dos"}:
            variables, end, *body = args
            definitions = []
            for name, forms in bindings(variables):
                init = self.block(forms[:1])
                step = self.block(forms[1:2]) if len(forms) >= 2 else "None"
                definitions.append(f"({name!r}, {init}, {step})")
            trigger = list(items(end))
            return (f"e.iterate({tuple_code(definitions)}, {self.block(trigger[:1])}, "
                    f"{self.block(trigger[1:])}, {self.block(body)}, sequential={op != 'do'})")
        if op == "loop":
            return f"e.loop({self.block(args)})"
        if op == "catch":
            return f"e.catch({self.expr(args[0])}, {self.block(args[1:])})"
        if op in {"selectq", "match"}:
            clauses = [f"({self.literal(pattern)}, {self.block(body)})"
                       for pattern, *body in (list(items(branch)) for branch in args[1:])]
            return f"e.{'select' if op == 'selectq' else 'match'}({self.expr(args[0])}, {tuple_code(clauses)})"
        if op == "if":
            test, yes, *no = args
            return f"({self.expr(yes)} if {self.expr(test)} is not None else {self.sequence(no)})"
        if op in {"when", "unless", "while"}:
            test, *body = args
            if op == "while":
                return self.expr(call("loop", call("or", test, call("exit")), *body))
            return self.expr(call("if", call("not", test) if op == "unless" else test, call("progn", *body)))
        if op == "plus2":
            value, *remaining = args
            for argument in remaining:
                value = call("_plus2", argument, value)
            return self.expr(value)
        if op in {"p", "x", "y"}:
            element, point = args
            element_args = call("cadr", "e" + str(element))
            index = call("car", call("last", element_args)) if point < 0 else call("nth", point - 1, element_args)
            value = call("nth", index, "points" + str(element))
            return self.expr(call("car" if op == "x" else "cadr", value) if op != "p" else value)
        if op in {"incr", "decr"}:
            name, *increment = args
            return self.expr(call("setq", name, call("plus" if op == "incr" else "difference", name, *increment)))
        return "e.call(" + ", ".join([repr(op), *map(self.expr, args)]) + ")"

    def quasiquote(self, value):
        if not isinstance(value, Pair):
            return self.literal(value)
        if value.head == "unquote":
            return self.expr(value.tail.head)
        if value.head == "lambda":
            self.register_source_callback(value)
        # A dotted unquote is a tail, not two additional list elements.
        components = []
        while isinstance(value, Pair) and value.head != "unquote":
            item = value.head
            if isinstance(item, Pair) and item.head == "splice":
                components.append("*items(" + self.expr(item.tail.head) + ")")
            else:
                components.append(self.quasiquote(item))
            value = value.tail
        return "chain(" + tuple_code(components) + ", " + self.quasiquote(value) + ")"

    def function(self, name, formal, body):
        py_name = self.allocate(name)
        values, tail = split(formal)
        required = [value for value in values if isinstance(value, str)]
        defaults = [f"({name!r}, {self.block(forms)})" for name, forms in bindings(chain(v for v in values if isinstance(v, Pair)))]
        lines = [f"def {py_name}(e, args):", f"    e = e.arguments(args, {tuple(required)!r}, {tuple_code(defaults)}, {tail!r})"]
        useful = [form for form in body if not isinstance(form, Pair) or form.head not in {"declare", "comment"}]
        for statement in useful[:-1]:
            lines.append("    " + self.expr(statement))
        lines.append("    return " + (self.expr(useful[-1]) if useful else "None"))
        self.functions.append("\n".join(lines))
        return py_name

    def register_source_callback(self, form):
        signature = key(form)
        if signature not in self.callback_ids:
            formal, *body = items(form.tail)
            fn = self.function("data_hook", formal, body)
            self.callback_ids[signature] = fn
            self.install.append(f"e.root.callbacks[{signature!r}] = {fn}")

    def scan_callbacks(self, value):
        while isinstance(value, Pair):
            if value.head == "lambda":
                self.register_source_callback(value)
            self.scan_callbacks(value.head)
            value = value.tail

    def top_level(self, form):
        if not isinstance(form, Pair):
            return
        op, *args = items(form)
        if op in {"macro", "defmacro", "declare", "comment", "def-type1-hint"}:
            return
        if op == "defun":
            name, formal, *body = args
            function = "find_tate_center" if name == "find-tate-center" else self.function(name, formal, body)
            self.install.append(f"e.root.functions[{name!r}] = {function}")
        elif op == "defelement":
            style, kind, *body = args
            function = self.function(f"{style}_{kind}", chain(("points", "alist")), body)
            self.install.append(f"e.root.properties[{(kind, style)!r}] = {function}")
        elif op == "defkazari":
            style, conditions, *body = args
            fn = self.function(f"{style}_decoration", chain(("cross",)), body)
            entry = self.literal(conditions)
            self.install.append(f"e.call('putprop', 'allkazari', Pair(append({entry}, Pair({fn}, None)), e.call('get', 'allkazari', {style!r})), {style!r})")
        elif op == "deflimit":
            rule = self.literal(form.tail.tail)
            self.install.append(f"e.call('putprop', 'alllimit', Pair({rule}, e.call('get', 'alllimit', 'limit')), 'limit')")
        elif op == "deftypehook":
            self.install.append(f"e.root.properties[{('typehook', args[0])!r}] = {self.expr(args[1])}")
        elif op == "subfont":
            self.install.append(f"e.root.properties[{(args[0], 'parent')!r}] = {args[1]!r}")
        else:
            self.install.append(self.expr(form))


def translate(repo):
    compiler = Translator()
    for source in SOURCES:
        compiler.install.append(f"# kit/lisp/{source}.l")
        path = repo / "kit/lisp" / f"{source}.l"
        for form in Reader(path.read_bytes()).forms():
            compiler.top_level(form)
    compiler.install.append("# Embedded callbacks in the source data")
    data_paths = [repo / "kit/primdata" / f"{source}.l" for source in PRIMITIVE_FILES]
    data_paths += sorted((repo / "kit/jointdata").glob("jis3-*.l"))
    data_paths += [repo / "kit/jointdata/alljoint.l"]
    for path in data_paths:
        for form in Reader(path.read_bytes()).forms():
            compiler.scan_callbacks(form)
    chunks = [f'''"""Generated Python translation of the Wadalab font-kit geometry.

Source commit: {SOURCE_COMMIT}
Upstream: https://github.com/tanakat01/wadalabfont/blob/{SOURCE_COMMIT}/LICENSE.md
Generated by takao_experiment.wada_translate. Edit the translator and regenerate.
"""

from .wada_data import Pair, Vector, chain, items
from .wada_runtime import all_of, any_of, append, conditional, find_tate_center, head, tail
''', *compiler.functions, "def install(e):\n" + "\n".join("    " + line for line in compiler.install)]
    return "\n".join(map(wrap_python, "\n\n\n".join(chunks).splitlines())) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repository", type=Path)
    parser.add_argument("--out", type=Path, default=Path(__file__).with_name("_wada_port.py"))
    args = parser.parse_args()
    python = translate(args.repository)
    compile(python, str(args.out), "exec")
    args.out.write_text(python, encoding="utf-8")
