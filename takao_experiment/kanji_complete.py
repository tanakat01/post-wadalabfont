"""Infer topology-only recipes for every Takao Mincho kanji without a Wada combination."""

import argparse
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import subprocess
import unicodedata

import numpy as np
from scipy import ndimage
from skimage.transform import resize

from .geometry import Typeface, extract_medial, rasterize, topology
from .kanji_ids import Candidate, OPERATIONS, StructureSources, ids_text
from .kanji_inventory import WadaInventory
from .kanji_partition import (STROKE_PROFILES, OutlineAtlas, crossing_components, geometric_candidate,
                              single_stroke_region, split_tree, tight)
from .run import csv_write, json_write


RADICALS = {
    "亻": ("人", "にんべん"), "氵": ("水", "さんずい"), "忄": ("心", "りっしんべん"),
    "扌": ("手", "てへん"), "艹": ("艸", "くさかんむり"), "⺾": ("艸", "くさかんむり"),
    "宀": (None, "うかんむり"), "刂": ("刀", "りっとう"), "冫": ("冰", "にすい"),
    "犭": ("犬", "けものへん"), "礻": ("示", "しめすへん"), "衤": ("衣", "ころもへん"),
    "⺮": ("竹", "たけかんむり"), "广": (None, "まだれ"), "疒": (None, "やまいだれ"),
    "尸": (None, "しかばねかんむり"), "囗": ("口", "くにがまえ"),
    "⺅": ("人", "にんべん"), "⺡": ("水", "さんずい"), "⺖": ("心", "りっしんべん"),
    "⺘": ("手", "てへん"), "⺭": ("礻", "しめすへん"), "⻂": ("衤", "ころもへん"),
    "⻖": ("阝", "こざとへん"), "⻏": ("阝", "おおざと"),
    "⻌": ("辶", "しんにゅう"), "⻍": ("辶", "旧しんにゅう"), "⻎": ("辶", "旧しんにゅう"),
    "⺣": ("灬", "れっか"), "釒": ("金", "かねへん"), "訁": ("言", "ごんべん"),
    "糹": ("糸", "いとへん"), "𥫗": ("竹", "たけかんむり"), "牜": ("牛", "うしへん"),
    "⺩": ("王", "おうへん"),
}
STROKE_EQUIVALENTS = {"㇐": "一", "㇑": "丨", "㇒": "丿", "㇔": "丶", "㇚": "亅", "㇏": "乀"}
PROTOTYPE_EQUIVALENTS = {"𠂆": "厂", "𫜹": "ヨ", "{43}": "ヨ"}
POSITIONAL = {
    ("⿰", 0, "木"): "きへん", ("⿰", 0, "口"): "くちへん", ("⿰", 0, "山"): "やまへん",
    ("⿰", 0, "金"): "かねへん", ("⿰", 0, "糸"): "いとへん", ("⿰", 0, "言"): "ごんべん",
    ("⿰", 0, "阝"): "こざとへん", ("⿰", 1, "阝"): "おおざと",
    ("⿱", 0, "竹"): "たけかんむり", ("⿱", 0, "雨"): "あめかんむり",
    ("⿵", 0, "門"): "もんがまえ", ("⿺", 0, "辶"): "しんにゅう",
}
NO_STRUCTURE = {
    "〇": "ideographic zero",
    "𠆢": "person-head radical",
    "辶": "walk radical, compatibility form",
    "扌": "connected hand radical",
}
REFINED_OPERATORS = {"upper-overlaid-marks": "overlay-upper", "interlocking-axis": "interlock-top-bottom"}


def branch_leaves(tree):
    if isinstance(tree, str):
        yield tree
    else:
        for child in tree[1:]:
            yield from branch_leaves(child)


def sha_file(path):
    return sha256(path.read_bytes()).hexdigest()


@dataclass
class Specimen:
    identifier: str
    token: str
    character: str
    source_kind: str
    mask: np.ndarray | None
    quality: float


class Unresolved(ValueError):
    pass


class CompleteKanji:
    def __init__(self, inventory, font, sources):
        self.inventory = inventory
        self.font = font
        self.sources = sources
        equivalents = {name: data[0] for name, data in RADICALS.items() if data[0]}
        equivalents.update(PROTOTYPE_EQUIVALENTS)
        self.atlas = OutlineAtlas(font, equivalents)
        self.parts = {}
        self.contexts = {}
        self.records = {}
        self.rows = []

    def legacy_ref(self, token, role=None):
        token = STROKE_EQUIVALENTS.get(token, token)
        if role is not None:
            operator, index = role
            if operator == "⿲" and index == 0:
                operator = "⿰"
            elif operator == "⿳" and index == 0:
                operator = "⿱"
            alias = POSITIONAL.get((operator, index, token))
            if alias and (reference := self.inventory.reference(alias)):
                return {"ref": reference}
        alias = RADICALS.get(token, (None, None))[1]
        if alias and (reference := self.inventory.reference(alias)):
            return {"ref": reference}
        definition = self.inventory.describe(token) if len(token) == 1 else None
        if not definition or definition["state"] not in ("primitive", "combination"):
            return None
        return {"ref": self.inventory.reference(definition["symbol"])}

    def leaf(self, token, character, path, mask, quality, role=None):
        if token == "辶" and role == ("⿺", 0) and mask is not None:
            labels, count = ndimage.label(mask, structure=np.ones((3, 3)))
            dots = 0
            for i, region in enumerate(ndimage.find_objects(labels), 1):
                if region is None:
                    continue
                box_y, box_x = region
                area = np.count_nonzero(labels[region] == i)
                if (1 <= area <= .13 * mask.sum() and box_y.stop < .58 * mask.shape[0]
                        and box_x.stop < .68 * mask.shape[1]):
                    dots += 1
            if count > 2 and dots >= 2:
                token = "⻍"
        if existing := self.legacy_ref(token, role):
            return existing, []
        if len(token) == 1 and self.atlas.mask(token) is not None:
            identifier = f"takao:u{ord(token):04x}"
            specimen = Specimen(identifier, token, token, "standalone-outline", None, 1.)
        elif mask is not None and mask.any():
            if token in STROKE_PROFILES or (len(token) == 1 and unicodedata.name(token, "").startswith("CJK STROKE")):
                stroke_quality, mask = single_stroke_region(mask, token)
                quality = .40 * quality + .60 * stroke_quality
            if "？" in token or "?" in token:
                identifier = f"crop:u{ord(character):04x}:{'.'.join(map(str, path))}"
            else:
                identifier = f"crop:{token}"
            specimen = Specimen(identifier, token, character, "component-region", mask, quality)
        else:
            raise Unresolved(f"No geometry for IDS component {token}")
        return {"ref": identifier}, [specimen]

    def lower(self, tree, character, path, mask, quality, role=None, ancestry=(), observed=None):
        if isinstance(tree, str):
            try:
                return self.leaf(tree, character, path, mask, quality, role)
            except Unresolved:
                if len(tree) == 1 and tree not in ancestry and len(ancestry) < 3:
                    for candidate in self.sources.candidates(tree, allow_kvg=False)[:3]:
                        if tree not in branch_leaves(candidate.tree):
                            try:
                                return self.lower(candidate.tree, character, path, mask, quality, role, (*ancestry, tree))
                            except Unresolved:
                                continue
                raise
        op, *children = tree
        split = observed or (split_tree(mask, tree, self.atlas) if mask is not None and mask.any() else None)
        pieces = split.masks if split else [None] * len(children)
        level_quality = min(quality, split.evidence) if split else quality * .65
        recipes, specimens = [], []
        for index, (child, piece) in enumerate(zip(children, pieces, strict=True)):
            try:
                subtree, requests = self.lower(child, character, (*path, index), piece, level_quality, (op, index), ancestry)
            except Unresolved:
                if not path or mask is None or not mask.any():
                    raise
                # Preserve the enclosing IDS relation when an inner cluster can
                # be isolated but its constituent strokes cannot be separated.
                return self.leaf(ids_text(tree), character, path, mask, level_quality*.82)
            recipes.append(subtree)
            specimens.extend(requests)
        operator = REFINED_OPERATORS.get(split.method, OPERATIONS[op][0]) if split else OPERATIONS[op][0]
        return {"op": operator, "children": recipes}, specimens

    def register_parts(self, specimens, used_in):
        for item in specimens:
            contexts = self.contexts.setdefault(item.identifier, set())
            contexts.add(used_in)
            incumbent = self.parts.get(item.identifier)
            rank = (item.quality, item.mask.sum() if item.mask is not None else 0)
            if incumbent is None or rank > (incumbent.quality, incumbent.mask.sum() if incumbent.mask is not None else 0):
                self.parts[item.identifier] = item

    def rank_candidates(self, character, mask):
        for candidate in self.sources.candidates(character):
            if character in branch_leaves(candidate.tree):
                continue
            split = split_tree(mask, candidate.tree, self.atlas)
            quality = split.evidence if split else .38
            yield quality + candidate.priority, candidate, split

    def infer(self, character, previous):
        mask = self.atlas.mask(character)
        if mask is None:
            raise ValueError(f"Takao cmap entry U+{ord(character):04X} has no rasterized ink")
        ranked = sorted(self.rank_candidates(character, mask), key=lambda entry: -entry[0])
        if previous["state"] in ("absent", "invalid") and not ranked and character not in NO_STRUCTURE:
            if tree := geometric_candidate(mask):
                hypothesis = Candidate(tree, "Takao:disjoint-ink", 0., True)
                split = split_tree(mask, tree, self.atlas)
                if split is not None:
                    ranked.append((split.evidence, hypothesis, split))
        trials = ranked.copy() if character not in NO_STRUCTURE else []
        for _, candidate, split in ranked if character not in NO_STRUCTURE else ():
            if split is None and (fallback := crossing_components(mask, candidate.tree, self.atlas)):
                trials.append((0., candidate, fallback))
        for _, candidate, split in trials:
            try:
                recipe, specimens = self.lower(candidate.tree, character, (), mask, 1., ancestry=(character,), observed=split)
            except Unresolved:
                continue
            self.register_parts(specimens, character)
            quality = split.evidence if split else None
            method = split.method if split else "IDS-without-separable-ink"
            has_fused_part = any(item.source_kind == "component-region" and len(item.token) > 1
                                 and item.token[0] in OPERATIONS for item in specimens)
            if (quality is None or candidate.approximate or quality < .63 or has_fused_part or
                    (not split.template_count and candidate.source != "Takao:checked")):
                confidence = "review"
            elif (quality >= .74 and split.template_count >= 2) or candidate.source == "Takao:checked":
                confidence = "supported"
            else:
                confidence = "plausible"
            candidates = [ids_text(item[1].tree) for item in ranked if item[1] != candidate][:3]
            return recipe, {"status": "inferred", "source": candidate.source, "ids": ids_text(candidate.tree),
                            "method": method, "confidence": confidence, "score": quality, "alternatives": candidates}
        if previous["state"] == "primitive":
            recipe = {"ref": self.inventory.reference(previous["symbol"], patched=previous["style"] == "mincho-patch")}
        else:
            recipe, specimens = self.leaf(character, character, (), mask, 1.)
            self.register_parts(specimens, character)
        source = "WadaLab:primitive" if previous["state"] == "primitive" else "Takao:standalone"
        note = NO_STRUCTURE.get(character)
        return recipe, {"status": "standalone", "source": source, "ids": None,
                        "method": "documented-primitive" if note else "no-supported-cut",
                        "confidence": "review" if ranked and not note else "atomic", "score": None,
                        "alternatives": [ids_text(entry[1].tree) for entry in ranked[:3]], "note": note}

    def record(self, character, previous):
        if previous["state"] == "combination":
            recipe = {"ref": self.inventory.reference(previous["symbol"], patched=previous["style"] == "mincho-patch")}
            audit = {"status": "inherited", "source": f"WadaLab:{previous['encoding']}", "ids": None,
                     "method": previous["operator"], "confidence": "inherited", "score": None, "alternatives": []}
        else:
            recipe, audit = self.infer(character, previous)
        self.records[character] = recipe
        key = f"U+{ord(character):04X}"
        self.rows.append({"codepoint": key, "character": character, "glyph": self.font.cmap[ord(character)],
                          "unicode_name": unicodedata.name(character), "wada_state": previous["state"],
                          "wada_symbol": previous["symbol"], "wada_style": previous["style"],
                          "wada_reference_error": previous.get("reference_error"), **audit,
                          "alternatives": " ".join(audit["alternatives"]), "note": audit.get("note") or ""})

    def create_geometry(self):
        """Store reusable part geometry in a common coordinate system."""
        output = {}
        for identifier, part in sorted(self.parts.items()):
            if part.source_kind == "standalone-outline":
                _, outlines = self.font.contours(part.character)
                region = tight(rasterize(outlines, 384))
            else:
                region = tight(part.mask)
            graph, target_topology = normalized_geometry(region)
            output[identifier] = {"token": part.token, "source": part.source_kind,
                                  "source_character": part.character,
                                  "uses": len(self.contexts[identifier]),
                                  "ink_topology": target_topology, "skeleton": graph}
        return output


def normalized_geometry(region):
    size = 256
    height, width = region.shape
    factor = .76 * size / max(height, width)
    shape = (max(1, round(height*factor)), max(1, round(width*factor)))
    normalized = resize(region.astype(float), shape, order=1, preserve_range=True) >= .5
    canvas = np.zeros((size, size), dtype=bool)
    y, x = (size-shape[0])//2, (size-shape[1])//2
    canvas[y:y+shape[0], x:x+shape[1]] = normalized
    graph = extract_medial(canvas)
    return graph.to_json(), topology(canvas)


def revision(repo):
    return subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()


def run(args):
    args.out.mkdir(parents=True, exist_ok=True)
    inventory = WadaInventory(args.wada)
    font = Typeface(args.font)
    sources = StructureSources(args.babel, args.cjkvi, args.kanjivg)
    completion = CompleteKanji(inventory, font, sources)
    scope = inventory.review(font.cmap)
    if args.characters:
        scope = {c:scope[c] for c in args.characters}
    count = 0
    for character, previous in scope.items():
        completion.record(character, previous)
        if previous["state"] != "combination":
            count += 1
            if count % 100 == 0:
                print(f"Examined {count} non-combination entries through U+{ord(character):04X}", flush=True)
    print(f"Creating {len(completion.parts)} new component skeletons", flush=True)
    geometries = completion.create_geometry()
    recipes = {"format": "wadalab-kanji-recipes-v1", "glyphs": completion.records}
    json_write(args.out / "recipes.json", recipes)
    json_write(args.out / "takao_components.json", {"format": "wadalab-kanji-components-v1", "parts": geometries})
    csv_write(args.out / "coverage.csv", completion.rows)
    meta = {"format": "wadalab-kanji-completion-v1", "font": args.font.name, "font_sha256": sha_file(args.font),
            "wada_commit": revision(args.wada), "babel_sha256": sha_file(args.babel), "cjkvi_sha256": sha_file(args.cjkvi),
            "kanjivg_commit": revision(args.kanjivg) if args.kanjivg else None,
            "characters": len(scope), "unique_font_glyphs": len({font.cmap[ord(c)] for c in scope}),
            "compatibility_ideographs": sum(unicodedata.name(c).startswith("CJK COMPATIBILITY") for c in scope),
            "before": dict(Counter(v["state"] for v in scope.values())),
            "after": dict(Counter(row["status"] for row in completion.rows)),
            "confidence": dict(Counter(row["confidence"] for row in completion.rows if row["status"] != "inherited")),
            "new_components": dict(Counter(p["source"] for p in geometries.values()))}
    json_write(args.out / "manifest.json", meta)
    print(meta, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for parameter in ("font", "wada", "babel", "cjkvi", "out"):
        parser.add_argument(f"--{parameter}", type=Path, required=True)
    parser.add_argument("--kanjivg", type=Path)
    parser.add_argument("--characters", help="Limit processing to a diagnostic sample")
    run(parser.parse_args())
