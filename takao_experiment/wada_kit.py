"""Load the old kit's data and assemble glyphs with the translated Python code."""

from functools import lru_cache
from pathlib import Path
from threading import Lock

from . import _wada_port
from .wada_data import PRIMITIVE_FILES, Pair, Reader, chain, items, split
from .wada_runtime import Frame, KitError, KitProgram, head, nth, tail


def old_number(value):
    if not isinstance(value, float):
        return str(value)
    exponent = 0
    mantissa = value
    if mantissa != 0:
        if abs(mantissa) >= 1:
            while abs(mantissa) >= 1:
                exponent += 1
                mantissa /= 10
        else:
            while abs(mantissa) < 1:
                exponent -= 1
                mantissa *= 10
            exponent += 1
            mantissa /= 10
    return f"{mantissa:+.7f}^{exponent:+03d}"


def numeric(value):
    return float(old_number(value).replace("^", "e"))


def serial_list(value):
    if isinstance(value, Pair):
        elements, dotted = split(value)
        result = list(map(serial_list, elements))
        return result if dotted is None else [*result, ".", serial_list(dotted)]
    if isinstance(value, (int, float)):
        return old_number(value)
    if value is None:
        return "nil"
    return value


def data_value(form, frame):
    if isinstance(form, Pair):
        op, *args = items(form)
        if op == "quote" and len(args) == 1:
            return args[0]
        if op == "quasiquote" and len(args) == 1:
            pending = [args[0]]
            while pending:
                value = pending.pop()
                if isinstance(value, Pair):
                    if value.head in ("unquote", "splice"):
                        raise KitError("Unexpected interpolation in kit data")
                    pending.extend((value.head, value.tail))
            return args[0]
        if op == "append":
            return frame.call("append", *(data_value(item, frame) for item in args))
        raise KitError(f"Unexpected computed data value {op}")
    if isinstance(form, str):
        return frame.read(form)
    return form


def load_data(path, frame):
    """The runtime data path handles definitions, not executable Lisp programs."""
    for form in Reader(path.read_bytes()).forms():
        if not isinstance(form, Pair):
            continue
        op, *args = items(form)
        if op == "setq":
            frame.assign([(name, data_value(value, frame))
                          for name, value in zip(args[::2], args[1::2], strict=True)])
        elif op == "defprimitive":
            style, name, definition = args
            value = data_value(definition, frame)
            if style is None:
                frame.write(name, value)
            else:
                frame.root.properties[name, style] = value
        elif op in {"comment", "and"}:
            # prim-pack.l has an unused conditional character index for the old editor.
            continue
        elif path.name == "all.l" and op in {"defun", "exfile"}:
            continue
        else:
            raise KitError(f"Unsupported definition {op} in {path.name}")


def internal_recipe(value):
    if isinstance(value, list):
        return chain(map(internal_recipe, value))
    if value.startswith("/") and len(value) > 1 and value[1].isdigit():
        return value[1:]
    return value


class WadaKit:
    def __init__(self, repository):
        self.lock = Lock()
        program = KitProgram()
        self.frame = program.frame
        _wada_port.install(self.frame)
        kit = Path(repository) / "kit"
        load_data(kit / "primdata/prim-pack.l", self.frame)
        for part in ("alljoint", "jis3-0", "jis3-1", "jis3-2", "jis3-3"):
            load_data(kit / "jointdata" / f"{part}.l", self.frame)
        for part in PRIMITIVE_FILES[1:4]:
            load_data(kit / "primdata" / f"{part}.l", self.frame)
        load_data(kit / "lisp/all.l", self.frame)
        self.frame.write("hirawidth", 0.6)
        self.frame.write("*default-hirawidth*", 8)
        for part in PRIMITIVE_FILES[4:]:
            load_data(kit / "primdata" / f"{part}.l", self.frame)

    def placements(self, expression):
        recipe = internal_recipe(expression)
        expanded = self.frame.call("expandkanji", recipe, "mincho")
        if head(expanded) != "joint":
            raise KitError("No affine placement for this legacy combination")
        placement = list(items(nth(nth(expanded, 1), 1)))[:len(expression) - 1]
        if len(placement) != len(expression) - 1 or any(len(matrix) != 6 for matrix in placement):
            raise KitError("Incomplete affine placement")
        return [[numeric(value) for value in matrix] for matrix in placement]

    def part(self, expression, *, with_ink=False, style="mincho"):
        recipe = internal_recipe(expression)
        shape = self.frame.call("applykanji", recipe, style)
        raw_points, raw_elements = head(shape), head(tail(shape))
        if raw_points is None or raw_elements is None:
            raise KitError("No skeleton for this legacy part")
        points = [[numeric(head(point)), numeric(head(tail(point)))] for point in items(raw_points)]
        elements = [serial_list(element) for element in items(raw_elements)]
        ink = None
        if with_ink:
            scope = Frame(self.frame.root, self.frame, {"meshsize": 0.4})
            outlines = scope.call("skelton2list", shape, style)
            ink = [serial_list(contour) for contour in items(outlines)]
        return points, elements, ink


@lru_cache(maxsize=2)
def load_kit(repository):
    return WadaKit(repository)
