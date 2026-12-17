"""Audit the Takao cmap against named and JIS X 0212 definitions in the Wada kit."""

from functools import lru_cache
from pathlib import Path
import unicodedata

from .wada import ATTRIBUTES, OPERATORS, UNARY
from .wada_data import Pair, Reader, items
from .wada_kit import WadaKit, data_value


def ideographs(cmap):
    return [chr(code) for code in sorted(cmap)
            if code == 0x3007 or unicodedata.name(chr(code), "").startswith(
                ("CJK UNIFIED IDEOGRAPH-", "CJK COMPATIBILITY IDEOGRAPH-"))]


def supplemental_symbols():
    """The kit's 1-ku-ten names represent EUC-JP SS3, as in 丂 and 踧."""
    symbols = {}
    for row in range(16, 78):
        for cell in range(1, 95):
            try:
                character = bytes((0x8F, row + 0xA0, cell + 0xA0)).decode("euc_jp")
            except UnicodeDecodeError:
                continue
            symbols[character] = f"1-{row:02}-{cell:02}"
    return symbols


def patch_definitions(repository, frame):
    """Read only the definitions activated by the historical default loader."""
    path = Path(repository) / "kit/jointdata/joint-patch.l"
    definitions = {}
    for form in Reader(path.read_bytes()).forms():
        if not isinstance(form, Pair):
            continue
        op, *args = items(form)
        if op in ("defjoint", "defprimitive") and args[0] in (None, "mincho", "mincho-patch"):
            definitions[args[1]] = data_value(args[2], frame)
    return definitions


def unwrap_symbol(name, definitions):
    visited = {name}
    value = definitions.get(name)
    while isinstance(value, str):
        if value in visited:
            return "invalid", None
        visited.add(value)
        value = definitions.get(value)
        if value is None:
            return "invalid", None
    if value is None:
        return "absent", None
    if isinstance(value, bytes):
        return "primitive", None
    if isinstance(value, Pair):
        if isinstance(value.head, str):
            return "combination", value.head
        return "primitive", None
    return "invalid", None


def used_symbols(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, Pair):
        operator, *args = items(value)
        if operator == "joint":
            # The second argument holds the quoted list of component expressions.
            operands = list(items(args[1]))[1]
            for operand in items(operands):
                yield from used_symbols(operand)
        elif isinstance(operator, str) and operator in UNARY:
            yield from used_symbols(args[-1])
        elif isinstance(operator, str) and operator in OPERATORS:
            for child in args:
                if not isinstance(child, Pair) or not isinstance(child.head, str) or child.head not in ATTRIBUTES:
                    yield from used_symbols(child)


class WadaInventory:
    def __init__(self, repository):
        self.kit = WadaKit(repository)
        self.symbols = supplemental_symbols()
        self.plain = self.kit.frame.values
        self.patches = patch_definitions(repository, self.kit.frame)
        self.patched = {**self.plain, **self.patches}

    @lru_cache(maxsize=None)
    def reference_error(self, symbol, style="mincho", ancestors=()):
        definitions = self.patched if style == "mincho-patch" else self.plain
        if symbol in ancestors:
            return "circular reference: " + " → ".join((*ancestors, symbol))
        if symbol not in definitions:
            return f"undefined legacy part: {symbol}"
        for dependency in used_symbols(definitions[symbol]):
            error = self.reference_error(dependency, style, (*ancestors, symbol))
            if error:
                return error
        return None

    def resolve_symbol(self, symbol):
        for style, definitions in (("mincho", self.plain), ("mincho-patch", self.patched)):
            state, _ = unwrap_symbol(symbol, definitions)
            if state in ("combination", "primitive") and self.reference_error(symbol, style) is None:
                return style
        return None

    def reference(self, symbol, *, patched=False):
        if patched:
            if symbol in self.patches and self.reference_error(symbol, "mincho-patch") is None:
                return f"wada-patch:{symbol}"
            return None
        style = self.resolve_symbol(symbol)
        if style is None:
            return None
        return f"{'wada-patch' if style == 'mincho-patch' else 'wada'}:{symbol}"

    def describe(self, character):
        """Prefer the named form, then the old supplementary-charset symbol."""
        possible = (character, self.symbols.get(character))
        primitive = None
        invalid = None
        for symbol in possible:
            if symbol is None:
                continue
            for definitions, style in ((self.plain, "mincho"), (self.patched, "mincho-patch")):
                state, operation = unwrap_symbol(symbol, definitions)
                if state == "absent":
                    continue
                problem = self.reference_error(symbol, style)
                if problem:
                    state = "invalid"
                result = {"state": state, "symbol": symbol, "style": style, "operator": operation,
                          "encoding": "JIS X 0212" if symbol != character else "named"}
                if problem:
                    result["reference_error"] = problem
                if state == "combination":
                    return result
                if state == "primitive" and primitive is None:
                    primitive = result
                if state == "invalid" and invalid is None:
                    invalid = result
        return primitive or invalid or {"state": "absent", "symbol": None, "style": None,
                                       "operator": None, "encoding": None}

    def review(self, cmap):
        return {character: self.describe(character) for character in ideographs(cmap)}
