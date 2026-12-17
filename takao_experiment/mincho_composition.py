"""Expand Wada recipes to topology and rasterize their reusable component prototypes."""

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from .geometry import Typeface, rasterize, rebuild_mask
from .compact import graph_from_disk
from .kanji_inventory import supplemental_symbols
from .kanji_library import Library, LegacyPainter, is_legacy
from .kanji_partition import tight
from .run import json_write
from .wada import ATTRIBUTES, UNARY
from .wada_data import Pair, items


WADA_OPS = {"yoko": "left-right", "tate": "top-bottom", "tare": "enclose-top-left",
            "nyou": "enclose-bottom-left", "kamae": "enclose", "kamae2": "enclose"}
ATLAS = None
PAINTER = None
SUPPLEMENTAL = None


def ref(symbol, style, inventory):
    if style == "mincho-patch" and symbol in inventory.patches:
        resolved = inventory.reference(symbol, patched=True)
    else:
        resolved = inventory.reference(symbol)
    return {"ref": resolved} if resolved is not None else None


def legacy_tree(reference, inventory):
    """Keep named reusable parts and expand only each glyph's own top-level recipe."""
    prefix, name = reference.split(":", 1)
    style = "mincho-patch" if prefix == "wada-patch" else "mincho"
    definitions = inventory.patched if style == "mincho-patch" else inventory.plain

    def expand(value, root=False):
        if isinstance(value, str):
            return expand(definitions.get(value), root=True) if root else ref(value, style, inventory)
        if not isinstance(value, Pair) or not isinstance(value.head, str):
            return None
        op = value.head
        args = list(items(value.tail))
        if op in UNARY:
            return expand(args[-1], root=root)
        if op == "joint":
            operands = list(items(args[1]))[1]
            op, args = "overlay", list(items(operands))
        if op not in WADA_OPS and op != "overlay":
            return None
        children = [expand(arg) for arg in args
                    if not (isinstance(arg, Pair) and isinstance(arg.head, str) and arg.head in ATTRIBUTES)]
        if any(child is None for child in children) or len(children) < 2:
            return None
        relation = WADA_OPS.get(op, op)
        if op == "kamae2":
            children = [children[0], {"op": "left-right", "children": children[1:]}]
        if op == "kamae" and isinstance(args[0], str):
            outer = args[0]
            if any(part in outer for part in ("やまがまえ", "かんがまえ")):
                relation = "enclose-bottom"
            elif any(part in outer for part in ("どうがまえ", "けいがまえ", "どうの", "ひらがまえ")):
                relation = "enclose-top"
            elif any(part in outer for part in ("はこがまえ", "かくしがまえ")):
                relation = "enclose-left"
        return {"op": relation, "children": children}

    return expand(name, root=True) or {"ref": reference}


def plan_glyphs(font, library, characters=None):
    selected = set(characters) if characters else None
    plans = {}
    for character, recipe in library.recipes.items():
        if selected is not None and character not in selected:
            continue
        name = font.cmap[ord(character)]
        if name in plans:
            plans[name]["aliases"].append(character)
            continue
        direct = recipe.get("ref", "")
        tree = legacy_tree(direct, library.wada) if is_legacy(direct) else recipe
        plans[name] = {"character": character, "aliases": [], "tree": tree}
    return plans


def component_references(tree):
    if "ref" in tree:
        yield tree["ref"]
    else:
        for child in tree["children"]:
            yield from component_references(child)


def init_prototypes(repository, font_path):
    global ATLAS, PAINTER, SUPPLEMENTAL
    ATLAS = Typeface(font_path)
    PAINTER = LegacyPainter(repository)
    SUPPLEMENTAL = {symbol: char for char, symbol in supplemental_symbols().items()}


def paint_wada(reference):
    try:
        region, kind = PAINTER.paint(reference)
        if region.any():
            return reference, region, kind
    except (ArithmeticError, ValueError, TypeError, IndexError, KeyError, RecursionError, RuntimeError):
        pass
    symbol = reference.split(":", 1)[1]
    character = SUPPLEMENTAL.get(symbol, symbol)
    if len(character) == 1 and ord(character) in ATLAS.cmap:
        _, curves = ATLAS.contours(character)
        region = tight(rasterize(curves, 192))
        if region.any():
            return reference, region, "takao-part"
    return reference, None, "missing"


def prepare_atlas(plans, library, font_path, jobs):
    needed = sorted({name for plan in plans.values() for name in component_references(plan["tree"])})
    old = [name for name in needed if is_legacy(name)]
    assets = {name: tight(rebuild_mask(graph_from_disk(library.parts[name]["skeleton"]).drawing_paths, 192))
              for name in needed if not is_legacy(name)}
    kind = dict.fromkeys(assets, "new-skeleton")
    print(f"Drawing {len(old)} Wada parts and {len(assets)} new skeletons for {len(plans)} kanji glyphs", flush=True)
    with ProcessPoolExecutor(max_workers=max(1, jobs), initializer=init_prototypes,
                             initargs=(library.repository, font_path)) as pool:
        for index, (refname, region, label) in enumerate(pool.map(paint_wada, old, chunksize=1), 1):
            if region is not None and region.any():
                assets[refname] = region
            kind[refname] = label
            if index % 300 == 0:
                print(f"Drew {index}/{len(old)} Wada parts", flush=True)
    return assets, kind


def cache_assets(args):
    library = Library(args.library, args.wada)
    font = Typeface(args.font)
    plans = plan_glyphs(font, library, args.characters)
    parts, sources = prepare_atlas(plans, library, args.font, args.jobs)
    ordered = sorted(parts)
    args.out.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(args.out / "alpha.npz", *(parts[key] for key in ordered))
    from .kanji_complete import sha_file
    json_write(args.out / "atlas.json", {"keys": ordered, "sources": sources, "plans": plans,
               "font_sha256": sha_file(args.font), "recipes_sha256": sha_file(args.library / "recipes.json"),
               "new_parts_sha256": sha_file(args.library / "takao_components.json"),
               "wada_commit": library.data["wada_commit"]})
    print(f"Part atlas ready: {dict(Counter(sources.values()))}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("font", "wada", "library", "out"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=16)
    parser.add_argument("--characters")
    cache_assets(parser.parse_args())
