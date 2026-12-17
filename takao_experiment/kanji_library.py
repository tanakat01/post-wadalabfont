"""Validate, render, and compare the completed kanji recipes with shared placement rules."""

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import csv
from functools import lru_cache
import html
import json
from pathlib import Path

import numpy as np
from scipy import ndimage
from skimage.transform import resize

from .compact import graph_from_disk
from .geometry import Typeface, mask_contours, rasterize, rebuild_mask, topology
from .kanji_complete import revision, sha_file
from .kanji_ids import OPERATIONS
from .kanji_inventory import WadaInventory, ideographs
from .kanji_partition import GRID, WALLS, tight
from .run import csv_write, json_write
from .wada import LegacyPart
from .wada_ink import flatten_ink
from .wada_runtime import KitError


ARITY = {name: {count for other, count in OPERATIONS.values() if other == name}
         for name, _ in OPERATIONS.values()}
ARITY.update({"overlay-upper": {2}, "interlock-top-bottom": {2}})
WALLS_BY_NAME = {OPERATIONS[op][0]: sides for op, sides in WALLS.items()}
PAINTER = None


def is_legacy(ref):
    return ref.startswith(("wada:", "wada-patch:"))


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def references(recipe):
    if set(recipe) == {"ref"} and isinstance(recipe["ref"], str):
        yield recipe["ref"]
        return
    if set(recipe) != {"op", "children"} or recipe["op"] not in ARITY:
        raise ValueError(f"Invalid recipe node {recipe}")
    children = recipe["children"]
    if not isinstance(children, list) or len(children) not in ARITY[recipe["op"]]:
        raise ValueError(f"Invalid arity for {recipe['op']}")
    for child in children:
        yield from references(child)


def check_graph(graph):
    nodes, edges = graph["nodes"], graph["edges"]
    if not nodes:
        raise ValueError("Empty medial graph")
    positions = np.array([node["xyr"] for node in nodes])
    declared = np.array([node["degree"] for node in nodes])
    if not np.isfinite(positions).all() or np.any(positions[:, 2] <= 0):
        raise ValueError("Invalid skeleton node coordinate or radius")
    actual = np.zeros(len(nodes), dtype=int)
    for edge in edges:
        a, b = edge["nodes"]
        points = np.array(edge["samples"])
        if not (0 <= a < len(nodes) and 0 <= b < len(nodes) and len(points) >= 2):
            raise ValueError("Invalid skeleton edge")
        if not np.isfinite(points).all() or np.any(points[:, 2] <= 0):
            raise ValueError("Invalid skeleton sample coordinate or radius")
        if not (np.array_equal(points[0], positions[a]) and np.array_equal(points[-1], positions[b])):
            raise ValueError("Skeleton edge endpoints do not match their nodes")
        actual[a] += 1
        actual[b] += 1
    if np.any(actual != declared):
        raise ValueError("Skeleton node degrees do not match the edges")


class Library:
    def __init__(self, directory, repository):
        self.directory = directory
        self.repository = repository
        self.data = read_json(directory / "manifest.json")
        self.recipes = read_json(directory / "recipes.json")["glyphs"]
        self.parts = read_json(directory / "takao_components.json")["parts"]
        self.wada = WadaInventory(repository)
        with (directory / "coverage.csv").open(encoding="utf-8", newline="") as stream:
            self.rows = list(csv.DictReader(stream))

    def validate(self, font, font_path, *, partial=False):
        if sha_file(font_path) != self.data["font_sha256"]:
            raise ValueError("Different Takao source font")
        if revision(self.repository) != self.data["wada_commit"]:
            raise ValueError("Different Wada source revision")
        expected = set(ideographs(font.cmap))
        actual = set(self.recipes)
        if not actual <= expected or (not partial and actual != expected):
            raise ValueError(f"Inventory mismatch: {len(expected - actual)} missing, {len(actual - expected)} extra")
        ledger = {row["character"]: row for row in self.rows}
        if len(ledger) != len(self.rows) or ledger.keys() != actual:
            raise ValueError("Coverage ledger does not match the recipe keys")
        if Counter(row["status"] for row in ledger.values()) != self.data["after"]:
            raise ValueError("Coverage ledger does not match the manifest")
        used = Counter(ref for recipe in self.recipes.values() for ref in set(references(recipe)))
        missing = [ref for ref in used if not self.exists(ref)]
        if missing:
            raise ValueError(f"Undefined recipe references: {missing}")
        unused = self.parts.keys() - used.keys()
        if unused:
            raise ValueError(f"Unused new skeletons: {sorted(unused)}")
        for identifier, part in self.parts.items():
            if part["uses"] != used[identifier]:
                raise ValueError(f"{identifier}: recorded use count does not match the recipes")
            try:
                check_graph(part["skeleton"])
            except ValueError as error:
                raise ValueError(f"{identifier}: {error}") from error
        return {"glyphs_checked": len(actual), "distinct_references": len(used), "new_skeletons_checked": len(self.parts),
                "missing_characters": len(expected - actual), "undefined_references": 0, "unused_new_parts": 0}

    def exists(self, reference):
        if is_legacy(reference):
            kind, name = reference.split(":", 1)
            return self.wada.reference(name, patched=kind == "wada-patch") == reference
        return reference in self.parts


def fit_canvas(mask, height, width, *, fill=False):
    if not mask.any():
        return np.zeros((height, width), dtype=bool)
    if not fill:
        scale = min(height/mask.shape[0], width/mask.shape[1])
        h, w = min(height, max(1, round(scale*mask.shape[0]))), min(width, max(1, round(scale*mask.shape[1])))
    else:
        h, w = height, width
    block = resize(mask.astype(float), (h, w), order=1, preserve_range=True) >= .40
    canvas = np.zeros((height, width), dtype=bool)
    y, x = (height-h)//2, (width-w)//2
    canvas[y:y+h, x:x+w] = block
    return canvas


def ordered(children, across):
    stripes = [c if across else c.T for c in children]
    aspects = np.array([c.shape[1] / c.shape[0] for c in stripes])
    weights = aspects**.48 * np.array([.80 + .2*c.mean() for c in stripes])
    normalized = weights / weights.sum()
    width = round(GRID * (.86 if len(children) == 2 else .98))
    gap = max(2, round(width * .041))
    usable = width - gap*(len(children)-1)
    cuts = np.r_[0, np.rint(np.cumsum(normalized)*usable).astype(int)]
    slots = np.maximum(np.diff(cuts), 1)
    natural_cross = slots / aspects
    cross_scales = np.clip((natural_cross / natural_cross.max()) ** .22, .72, 1.)
    blocks = []
    for index, (shape, slot, cross_scale) in enumerate(zip(stripes, slots, cross_scales, strict=True)):
        band = round(GRID * .86 * cross_scale)
        block = fit_canvas(shape, band, int(slot), fill=True)
        page = np.zeros((GRID, int(slot)), dtype=bool)
        start = (GRID-block.shape[0])//2
        page[start:start+block.shape[0]] = block
        if index:
            blocks.append(np.zeros((GRID, gap), dtype=bool))
        blocks.append(page)
    result = tight(np.hstack(blocks))
    return result if across else result.T


def enclosure(children, operation):
    frame, inner = children
    height, width = GRID, GRID
    base = fit_canvas(frame, height, width, fill=True)
    top, bottom, left, right = WALLS_BY_NAME[operation]
    cut_top, cut_bottom = round(height*(.24 if top else .075)), round(height*(.22 if bottom else .068))
    cut_left, cut_right = round(width*(.22 if left else .068)), round(width*(.22 if right else .068))
    dest = base[cut_top:height-cut_bottom, cut_left:width-cut_right]
    dest |= fit_canvas(inner, *dest.shape)
    return tight(base)


class LegacyPainter:
    def __init__(self, repository):
        self.inventory = WadaInventory(repository)
        frame = self.inventory.kit.frame
        frame.root.properties["mincho-patch", "parent"] = "mincho"
        for symbol, value in self.inventory.patches.items():
            frame.root.properties[symbol, "mincho-patch"] = value

    def paint(self, reference):
        kind, name = reference.split(":", 1)
        patched = kind == "wada-patch"
        style = "mincho-patch" if patched else "mincho"
        if self.inventory.reference(name, patched=patched) != reference:
            raise ValueError(f"No usable legacy definition for {name}")
        kit = self.inventory.kit
        try:
            points, elements, ink = kit.part(name, with_ink=True, style=style)
            contours = flatten_ink(ink or [])
            if contours:
                coords = np.concatenate(contours)
                lo, hi = coords.min(axis=0), coords.max(axis=0)
                scale = 330 / max(float(max(hi-lo)), 1.)
                mask = tight(rasterize([(part-(lo+hi)/2)*scale+200 for part in contours], GRID))
                if mask.any():
                    return mask, "legacy-ink"
        except (KitError, ValueError, ArithmeticError, TypeError, IndexError):
            pass
        points, elements, _ = kit.part(name, style=style)
        strokes = LegacyPart(name, np.array(points), elements).centerlines()
        if not strokes:
            raise ValueError(f"No Wada strokes for {name}")
        coords = np.concatenate([stroke for _, stroke in strokes])
        lo, hi = coords.min(axis=0), coords.max(axis=0)
        scale = 330 / max(float(max(hi-lo)), 1.)
        paths = [np.column_stack(((stroke-(lo+hi)/2)*scale+200, np.full(len(stroke), 5.)))
                 for _, stroke in strokes]
        return tight(rebuild_mask(paths, GRID)), "legacy-strokes"


def start_painter(repo):
    global PAINTER
    PAINTER = LegacyPainter(repo)


def paint_legacy(reference):
    return reference, PAINTER.paint(reference)


class Renderer:
    def __init__(self, library, legacy=None):
        self.library = library
        self.legacy = legacy or {}
        self.painter = None

    @lru_cache(maxsize=None)
    def leaf(self, ref):
        if is_legacy(ref):
            if ref not in self.legacy:
                if self.painter is None:
                    self.painter = LegacyPainter(self.library.repository)
                self.legacy[ref] = self.painter.paint(ref)
            return self.legacy[ref][0]
        graph = graph_from_disk(self.library.parts[ref]["skeleton"])
        return tight(rebuild_mask(graph.drawing_paths, GRID))

    def render(self, recipe):
        if "ref" in recipe:
            return self.leaf(recipe["ref"])
        operation = recipe["op"]
        children = [self.render(child) for child in recipe["children"]]
        if operation in ("left-right", "top-bottom"):
            return ordered(children, operation == "left-right")
        if operation in WALLS_BY_NAME:
            return enclosure(children, operation)
        if operation == "mirror":
            return children[0][:, ::-1]
        if operation == "rotate":
            return children[0][::-1, ::-1]
        if operation == "overlay-upper":
            canvas = fit_canvas(children[0], GRID, GRID)
            region = canvas[GRID//8:GRID*5//9, GRID//10:GRID*9//10]
            region |= fit_canvas(children[1], *region.shape, fill=True)
            return tight(canvas)
        if operation == "interlock-top-bottom":
            canvas = np.zeros((GRID, GRID), dtype=bool)
            upper = canvas[:GRID*5//9]
            lower = canvas[GRID*4//9:]
            upper |= fit_canvas(children[0], *upper.shape, fill=True)
            lower |= fit_canvas(children[1], *lower.shape, fill=True)
            return tight(canvas)
        left, right = (fit_canvas(part, GRID, GRID) for part in children)
        if operation == "overlay":
            return tight(left | right)
        if operation == "subtract":
            result = tight(left & ~right)
            return result if result.any() else tight(left)
        raise ValueError(f"Unsupported composition {operation}")


def normalized_mask(mask):
    return fit_canvas(tight(mask), GRID, GRID)


def target_ink(font, character):
    _, curves = font.contours(character)
    return normalized_mask(rasterize(curves, GRID))


def evaluate(library, font, jobs):
    pending = [row for row in library.rows if row["status"] != "inherited"]
    refs = sorted({ref for entry in pending for ref in references(library.recipes[entry["character"]])
                   if is_legacy(ref)})
    print(f"Drawing {len(refs)} existing Wada parts and {len(pending)} completion entries", flush=True)
    if jobs > 1:
        with ProcessPoolExecutor(jobs, initializer=start_painter, initargs=(library.repository,)) as pool:
            painted = {}
            for index, (ref, drawing) in enumerate(pool.map(paint_legacy, refs, chunksize=1), 1):
                painted[ref] = drawing
                if index % 100 == 0:
                    print(f"Drew {index} existing parts", flush=True)
    else:
        start_painter(library.repository)
        painted = dict(map(paint_legacy, refs))
    renderer = Renderer(library, painted)
    rows = []
    for entry in pending:
        character = entry["character"]
        result = normalized_mask(renderer.render(library.recipes[character]))
        expected = target_ink(font, character)
        union = np.count_nonzero(expected | result)
        if not result.any() or not union:
            raise ValueError(f"No composited ink for {entry['codepoint']}")
        hits = ndimage.distance_transform_edt(~expected)[result] <= 4
        recovered = ndimage.distance_transform_edt(~result)[expected] <= 4
        precision, recall = float(hits.mean()), float(recovered.mean())
        coverage_f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.
        target_components, target_holes = topology(expected)
        composed_components, composed_holes = topology(result)
        rows.append({"character": character, "codepoint": entry["codepoint"],
                     "status": entry["status"], "confidence": entry["confidence"],
                     "normalized_iou": float(np.count_nonzero(result & expected) / union),
                     "ink_f1_within_4_pixels": coverage_f1,
                     "target_components": target_components, "target_holes": target_holes,
                     "composed_components": composed_components, "composed_holes": composed_holes})
    csv_write(library.directory / "render_metrics.csv", rows)
    return {"rendered_completions": len(rows), "distinct_legacy_parts_drawn": len(painted),
            "legacy_part_drawing": dict(Counter(kind for _, kind in painted.values())),
            "normalized_iou_median": float(np.median([row["normalized_iou"] for row in rows])),
            "normalized_iou_p10": float(np.quantile([row["normalized_iou"] for row in rows], .1)),
            "ink_f1_within_4_pixels_median": float(np.median([row["ink_f1_within_4_pixels"] for row in rows]))}


def outline_data(mask):
    paths = mask_contours(mask)
    return " ".join("M " + " L ".join(f"{x:.2f} {y:.2f}" for x, y in points) + " Z"
                    for points in paths if len(points) >= 3)


def preview(library, font, characters, output):
    renderer = Renderer(library)
    blocks = ['<svg xmlns="http://www.w3.org/2000/svg" width="770" '
              f'height="{62+len(characters)*112}" viewBox="0 0 770 {62+len(characters)*112}">',
              '<rect width="100%" height="100%" fill="#faf9f5"/>',
              '<g fill="#222" font-family="sans-serif"><text x="26" y="31" font-size="18">漢字</text>'
              '<text x="118" y="31" font-size="18">Takao 明朝</text>'
              '<text x="263" y="31" font-size="18">共通規則による合成</text></g>']
    for index, character in enumerate(characters):
        row = 52 + 112 * index
        recipe = library.recipes[character]
        blocks.append(f'<path d="M 25 {row} H 742" stroke="#ddd8ce"/>')
        blocks.append(f'<text x="27" y="{row+46}" font-family="sans-serif" font-size="24">{html.escape(character)}</text>')
        for offset, mask in ((117, target_ink(font, character)), (271, normalized_mask(renderer.render(recipe)))):
            path = outline_data(mask)
            blocks.append(f'<path d="{path}" transform="translate({offset} {row+13}) scale(.19) translate(24 24)" '
                          'fill="#211e1b" fill-rule="evenodd"/>')
        blocks.append(f'<text x="435" y="{row+35}" font-family="sans-serif" font-size="15">U+{ord(character):04X}</text>')
    blocks.append("</svg>")
    output.write_text("\n".join(blocks), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--font", type=Path, required=True)
    parser.add_argument("--wada", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--evaluate", action="store_true")
    parser.add_argument("--partial", action="store_true")
    parser.add_argument("--preview", type=Path)
    parser.add_argument("--characters", default="㐂㐆剝𠮟﨑辶")
    args = parser.parse_args()
    library = Library(args.directory, args.wada)
    font = Typeface(args.font)
    validation = library.validate(font, args.font, partial=args.partial)
    if args.evaluate:
        validation.update(evaluate(library, font, max(1, args.jobs)))
    if args.preview:
        preview(library, font, args.characters, args.preview)
    json_write(args.directory / "validation.json", validation)
    print(validation)


if __name__ == "__main__":
    main()
