"""Read Japanese IDS candidates without folding compatibility code points."""

from dataclasses import dataclass
from pathlib import Path
import re
from typing import TypeAlias
import unicodedata
from xml.etree import ElementTree


Tree: TypeAlias = str | tuple["Tree", ...]
OPERATIONS = {
    "⿰": ("left-right", 2), "⿱": ("top-bottom", 2), "⿲": ("left-right", 3), "⿳": ("top-bottom", 3),
    "⿴": ("enclose", 2), "⿵": ("enclose-top", 2), "⿶": ("enclose-bottom", 2),
    "⿷": ("enclose-left", 2), "⿼": ("enclose-right", 2), "⿸": ("enclose-top-left", 2),
    "⿹": ("enclose-top-right", 2), "⿺": ("enclose-bottom-left", 2),
    "⿽": ("enclose-bottom-right", 2), "⿻": ("overlay", 2), "㇯": ("subtract", 2),
    "⿾": ("mirror", 1), "⿿": ("rotate", 1),
}
TOKENS = re.compile(r"&[^;]+;|\{[0-9]+\}|[^\s]")
BABEL = re.compile(r"\^(.+?)\$\(([^)]*)\)")
VARIANT = re.compile(r"^(.*?)(?:\[([A-Z0-9]+)\])?$")
KVG = "{http://kanjivg.tagaini.net}"
SVG = "{http://www.w3.org/2000/svg}"

# The Takao repetitions and separate-code forms were checked against its own outlines.
TAKAO_FORMS = {
    "呑": "⿱夭口", "吞": "⿱天口", "剝": "⿰彔刂", "𠮟": "⿰口七",
    "﨑": "⿰山竒", "啞": "⿰口亞", "鷗": "⿰區鳥", "俱": "⿰亻具",
}
TAKAO_ALTERNATIVES = {"㐆": "⿱⿸𠂆𫜹𠃌"}


@dataclass(frozen=True)
class Candidate:
    tree: Tree
    source: str
    priority: float
    approximate: bool = False


def parse_ids(text):
    tokens = iter(TOKENS.findall(text.lstrip("〾")))

    def consume():
        token = next(tokens)
        if token in OPERATIONS:
            children = [consume() for _ in range(OPERATIONS[token][1])]
            return (token, *children)
        return token

    try:
        result = consume()
        return result if next(tokens, None) is None else None
    except StopIteration:
        return None


def ids_text(tree):
    return tree if isinstance(tree, str) else "".join(map(ids_text, tree))


def read_babel(path):
    entries = {}
    with path.open(encoding="utf-8-sig") as stream:
        for line in stream:
            if not line.startswith("U+"):
                continue
            _, character, *fields = line.rstrip().split("\t")
            candidates = []
            for field in fields:
                match = BABEL.fullmatch(field)
                if match is None:
                    continue
                text, regions = match.groups()
                tree = parse_ids(text)
                if tree is None or tree == character:
                    continue
                japanese = "J" in re.sub(r"\[[^\]]*\]", "", regions)
                approximate = text.startswith("〾")
                candidates.append(Candidate(tree, "BabelStone:J" if japanese else "BabelStone",
                                            (0.13 if japanese else 0.01) - .06 * approximate, approximate))
            entries[character] = candidates
    return entries


def read_cjkvi(path):
    entries = {}
    with path.open(encoding="utf-8-sig") as stream:
        for line in stream:
            if not line.startswith("U+"):
                continue
            _, character, *fields = line.rstrip().split("\t")
            candidates = []
            for field in fields:
                match = VARIANT.fullmatch(field)
                if match is None:
                    continue
                text, regions = match.groups()
                tree = parse_ids(text)
                if tree is None or tree == character:
                    continue
                japanese = regions and "J" in regions
                candidates.append(Candidate(tree, "CJKVI:J" if japanese else "CJKVI",
                                            .12 if japanese else .035 if not regions else -.035))
            entries[character] = candidates
    return entries


def kanjivg_candidate(root, character):
    path = root / "kanji" / f"{ord(character):05x}.svg"
    if not path.is_file():
        return None
    top = ElementTree.parse(path).find(f".//{SVG}g[@{KVG}element='{character}']")
    if top is None:
        return None
    groups = [(g.get(KVG + "element"), g.get(KVG + "position")) for g in top
              if g.tag == SVG + "g"]
    if any(g.tag == SVG + "path" for g in top) or not 2 <= len(groups) <= 3:
        return None
    if any(not name or len(name) != 1 or name == character for name, _ in groups):
        return None
    positions = tuple(position for _, position in groups)
    simple = {("left", "right"): "⿰", ("top", "bottom"): "⿱",
              ("left", "middle", "right"): "⿲", ("top", "middle", "bottom"): "⿳"}
    operation = simple.get(positions)
    if operation is None:
        return None
    return Candidate((operation, *(name for name, _ in groups)), "KanjiVG:group", .10)


class StructureSources:
    def __init__(self, babel, cjkvi, kanjivg):
        self.babel = read_babel(babel)
        self.cjkvi = read_cjkvi(cjkvi)
        self.kanjivg = kanjivg

    def candidates(self, character, *, allow_kvg=True, allow_canonical=True):
        # Distinct compatibility code points can have different radicals or dot counts.
        own = [*self.babel.get(character, ()), *self.cjkvi.get(character, ())]
        if character in TAKAO_FORMS:
            own.append(Candidate(parse_ids(TAKAO_FORMS[character]), "Takao:checked", .4))
        if character in TAKAO_ALTERNATIVES:
            own.append(Candidate(parse_ids(TAKAO_ALTERNATIVES[character]), "Takao:alternative", .085, True))
        if allow_kvg and self.kanjivg and (variant := kanjivg_candidate(self.kanjivg, character)):
            own.append(variant)
        canonical = unicodedata.normalize("NFKC", character)
        if allow_canonical and len(canonical) == 1 and character != canonical:
            for entry in self.candidates(canonical, allow_kvg=False, allow_canonical=False):
                own.append(Candidate(entry.tree, f"Unicode compatibility / {entry.source}", -.12, True))
        good = {}
        for entry in sorted(own, key=lambda x: -x.priority):
            # A root alias alone is not structural evidence.
            if not isinstance(entry.tree, str):
                good.setdefault(entry.tree, entry)
        return list(good.values())
