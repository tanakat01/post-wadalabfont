"""Read legacy recipes and obtain geometry from the Python port."""

from dataclasses import dataclass
from pathlib import Path
import re
import numpy as np

from .wada_kit import load_kit
from .wada_runtime import KitError


TOKEN = re.compile(r'''\s+|;[^\n]*|"(?:[^"\\]|\\.)*"|#\(|[()'`]|[^\s();'`"]+''')
NAME = re.compile(r"[\w\-/ヶ々ー]+\Z", re.UNICODE)
OPERATORS = {"tate", "yoko", "kamae", "kamae2", "tare", "nyou"}
UNARY = {"xscale", "yscale", "xshift", "yshift", "kashira", "nocenter", "add-center",
         "transprim", "changexunit", "changeyunit"}
ATTRIBUTES = {"xlimit", "ylimit", "xunit", "yunit", "center", "xlimitratio", "ylimitratio"}


def parse_sexpressions(text):
    tokens = iter(match.group() for match in TOKEN.finditer(text)
                  if not (match.group().isspace() or match.group().startswith(";")))

    def one(token):
        if token in ("(", "#("):
            values = []
            for nested in tokens:
                if nested == ")":
                    return values
                values.append(one(nested))
            raise ValueError("Incomplete UtiLisp list")
        if token in ("'", "`"):
            return ["quote", one(next(tokens))]
        if token == ")":
            raise ValueError("Unexpected UtiLisp list terminator")
        return token

    return [one(token) for token in tokens]


def source_recipes(repo):
    data = (repo / "kit/jointdata/alljoint.l").read_text(encoding="euc_jp")
    return {form[1]: form[2][1] for form in parse_sexpressions(data)
            if isinstance(form, list) and len(form) == 3 and form[0] == "setq"
            and isinstance(form[1], str) and isinstance(form[2], list)
            and len(form[2]) == 2 and form[2][0] == "quote"}


def structure_only(node):
    if isinstance(node, str):
        if NAME.fullmatch(node) and not node.isascii():
            return node
        if re.fullmatch(r"/?[12]-\d{2}-\d{2}|jis[0-9A-Fa-f]{4}", node):
            return node
        raise ValueError(f"Unsupported reference {node}")
    if not node:
        raise ValueError("Empty compound")
    op = node[0]
    if op in UNARY:
        return structure_only(node[-1])
    if op not in OPERATORS:
        raise ValueError(f"Unsupported expression {op}")
    children = [structure_only(child) for child in node[1:]
                if not isinstance(child, list) or not child or child[0] not in ATTRIBUTES]
    if ((op == "kamae2" and len(children) != 3) or
        (op in {"kamae", "tare", "nyou"} and len(children) != 2) or
        len(children) < 2):
        raise ValueError(f"Unexpected arity for {op}: {len(children)}")
    return [op, *children]


def lisp(node):
    if isinstance(node, list):
        return "(" + " ".join(map(lisp, node)) + ")"
    return node


def number(s):
    return float(s.replace("^", "e"))


@dataclass
class LegacyPart:
    expression: str
    points: np.ndarray
    elements: list
    ink: list | None = None

    def centerlines(self):
        paths = []
        for element in self.elements:
            kind, indices = element[:2]
            if kind in {"outline", "xlimit", "ylimit"}:
                # A closed outline or an invisible placement guide is not a stroke.
                continue
            path = self.points[[int(index) for index in indices]]
            if len(path):
                paths.append((kind, path))
        return paths


@dataclass
class LegacyGlyph:
    character: str
    structure: list
    parts: list
    placements: list


def extract(repo: Path, characters, structure_overrides=None, with_ink=False):
    """Import original structure, skip position patches, and compute legacy initial placements."""
    recipes = source_recipes(repo)
    if structure_overrides:
        recipes.update(structure_overrides)
    structures = {}
    excluded = {}
    for character in characters:
        try:
            recipe = structure_only(recipes[character])
            if isinstance(recipe, str):
                raise ValueError("Alias; no direct compound")
            structures[character] = recipe
        except KeyError:
            excluded[character] = "No direct compound in alljoint.l"
        except ValueError as error:
            excluded[character] = str(error)

    usable = {}
    if not structures:
        return usable, excluded
    kit = load_kit(repo.resolve())
    # The translated functions share the kit's dynamically scoped variables.
    with kit.lock:
        for character, structure in structures.items():
            try:
                placements = [np.array(matrix) for matrix in kit.placements(structure)]
                parts = []
                for expression in structure[1:]:
                    points, elements, ink = kit.part(expression, with_ink=with_ink)
                    part = LegacyPart(lisp(expression), np.array(points), elements, ink)
                    if not part.centerlines():
                        raise KitError("Part has no centerline elements")
                    parts.append(part)
                usable[character] = LegacyGlyph(character, structure, parts, placements)
            except (KitError, ArithmeticError) as error:
                excluded[character] = str(error)
    return usable, excluded
