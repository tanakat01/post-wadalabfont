"""Measure IDS hypotheses against Takao ink and isolate candidate components."""

from dataclasses import dataclass
from functools import lru_cache
from itertools import combinations

import numpy as np
from scipy import ndimage
from skimage.draw import line
from skimage.transform import resize

from .geometry import rasterize
from .kanji_ids import OPERATIONS


GRID = 192
SIGNATURE = 30
STROKE_PROFILES = {
    "𠃌": ((6, 2), (6, 24), (22, 23), (26, 19), (23, 16)),
    "𠃍": ((6, 2), (6, 24), (26, 23)),
    "㇀": ((20, 3), (8, 27)),
    "㇟": ((2, 6), (21, 6), (24, 10), (23, 23), (18, 26)),
}
WALLS = {
    "⿴": (True, True, True, True), "⿵": (True, False, True, True),
    "⿶": (False, True, True, True), "⿷": (True, True, True, False),
    "⿼": (True, True, False, True), "⿸": (True, False, True, False),
    "⿹": (True, False, False, True), "⿺": (False, True, True, False),
    "⿽": (False, True, False, True),
}


def tight(mask):
    y, x = np.nonzero(mask)
    if not len(x):
        return np.zeros((0, 0), dtype=bool)
    return mask[y.min():y.max() + 1, x.min():x.max() + 1]


def signature(mask):
    mask = tight(mask)
    if not mask.size:
        return None
    reduced = resize(mask.astype(float), (SIGNATURE, SIGNATURE), order=1, preserve_range=True)
    return ndimage.maximum_filter(reduced, size=3) * .6 + reduced * .4


def agreement(actual, template):
    if actual is None or template is None:
        return None
    # Fuzzy Dice tolerates moderate differences in contrast and pen terminals.
    return float(2 * np.minimum(actual, template).sum() / (actual.sum() + template.sum()))


def stroke_profile(token):
    if token not in STROKE_PROFILES:
        return None
    drawing = np.zeros((SIGNATURE, SIGNATURE), dtype=bool)
    points = STROKE_PROFILES[token]
    for (y, x), (yy, xx) in zip(points, points[1:]):
        rows, cols = line(y, x, yy, xx)
        drawing[rows, cols] = True
    return signature(ndimage.binary_dilation(drawing, iterations=1))


def single_stroke_region(region, token):
    """Choose a single connected trace for a component known to be one stroke."""
    template = stroke_profile(token)
    labels, _ = ndimage.label(region, structure=np.ones((3, 3)))
    choices = []
    total = region.sum()
    for index, bounds in enumerate(ndimage.find_objects(labels), 1):
        mask = labels[bounds] == index
        portion = mask.sum() / total
        if portion < .07:
            continue
        similarity = agreement(signature(mask), template) if template is not None else portion
        choices.append((.76 * similarity + .24 * portion, mask))
    return max(choices, key=lambda item: item[0]) if choices else (0., region)


def operator_mask(mask, operation):
    if operation == "⿾":
        return mask[:, ::-1]
    if operation == "⿿":
        return mask[::-1, ::-1]
    raise ValueError(f"Unknown unary IDS operator {operation}")


class OutlineAtlas:
    def __init__(self, font, equivalent=None, grid=GRID):
        self.font = font
        self.equivalent = equivalent or {}
        self.grid = grid

    @lru_cache(maxsize=3072)
    def mask(self, character):
        if len(character) != 1 or ord(character) not in self.font.cmap:
            return None
        _, contours = self.font.contours(character)
        raster = tight(rasterize(contours, self.grid))
        return raster if raster.size else None

    @lru_cache(maxsize=8192)
    def prototype(self, tree):
        if isinstance(tree, str):
            mask = self.mask(tree)
            if mask is None and tree in self.equivalent:
                mask = self.mask(self.equivalent[tree])
            if mask is None and tree in ("㇐", "㇑", "㇒", "㇓", "㇔", "㇏", "㇟", "㇉", "㇙", "㇆"):
                equivalents = {"㇐":"一", "㇑":"丨", "㇒":"丿", "㇓":"丿", "㇔":"丶",
                               "㇏":"乀", "㇟":"乚", "㇉":"乙", "㇙":"乚", "㇆":"亅"}
                mask = self.mask(equivalents[tree])
            if mask is not None:
                return signature(mask)
            return stroke_profile(tree)
        op, *children = tree
        shapes = [self.prototype(child) for child in children]
        if any(shape is None for shape in shapes):
            return None
        if op in ("⿰", "⿲"):
            return signature(np.hstack(shapes) > .5)
        if op in ("⿱", "⿳"):
            return signature(np.vstack(shapes) > .5)
        if op in ("⿾", "⿿"):
            return operator_mask(shapes[0], op)
        if op in WALLS:
            frame = shapes[0].copy()
            height, width = frame.shape
            top, bottom, left, right = WALLS[op]
            y1, y2 = (height // 4 if top else 0), (height * 3 // 4 if bottom else height)
            x1, x2 = (width // 4 if left else 0), (width * 3 // 4 if right else width)
            frame[y1:y2, x1:x2] = np.maximum(frame[y1:y2, x1:x2], resize(shapes[1], (y2-y1, x2-x1)))
            return frame
        return np.maximum(*shapes) if op == "⿻" else np.maximum(shapes[0] - shapes[1], 0.)


@dataclass
class Split:
    masks: list
    evidence: float
    method: str
    template_count: int


def evidence(shapes, templates):
    scores = [agreement(signature(image), template) for image, template in zip(shapes, templates, strict=True)
              if template is not None and image.any()]
    return (float(np.mean(scores)) if scores else .51, len(scores))


def axis_split(mask, axis, templates):
    stripes = mask if axis == 0 else mask.T
    length = len(stripes)
    child_count = len(templates)
    mass = np.count_nonzero(stripes, axis=1)
    worst = max(float(np.quantile(mass, .75)), 1.)
    if length < 2 * child_count:
        return None
    choices = []
    for border in range(1, child_count):
        center = length * border / child_count
        lower = max(2, round(center - length / child_count * .57))
        upper = min(length - 2, round(center + length / child_count * .57))
        cuts = range(lower, upper + 1)
        ranked = sorted(cuts, key=lambda x: (min(mass[x-1], mass[x]) / worst + .37 * abs(x - center) / length, x))
        # Keep several separated minima and the expected central cut.
        local = []
        for cut in ranked:
            if all(abs(cut - x) > max(2, length // 18) for x in local):
                local.append(cut)
            if len(local) == (7 if child_count == 2 else 4):
                break
        choices.extend(local)
        if lower <= round(center) <= upper:
            choices.append(round(center))
    best = None
    shape_cache = {}
    for cuts in combinations(sorted(set(choices)), child_count - 1):
        ends = (0, *cuts, length)
        if min(np.diff(ends)) < max(2, length * .12):
            continue
        shapes = []
        comparisons = []
        for index, (lo, hi) in enumerate(zip(ends, ends[1:])):
            key = index, lo, hi
            if key not in shape_cache:
                tile = stripes[lo:hi]
                shape = tight(tile if axis == 0 else tile.T)
                score = agreement(signature(shape), templates[index]) if templates[index] is not None else None
                shape_cache[key] = shape, score
            shape, score = shape_cache[key]
            shapes.append(shape)
            if score is not None:
                comparisons.append(score)
        if any(not shape.any() for shape in shapes):
            continue
        cross = sum(min(mass[x-1], mass[x]) / worst for x in cuts) / len(cuts)
        matching = float(np.mean(comparisons)) if comparisons else .51
        quality = .80 * matching + .20 * max(0., 1 - cross)
        quality -= .08 * sum(abs(x - length*n/child_count) / length for n,x in enumerate(cuts, 1))
        if best is None or quality > best.evidence:
            best = Split(shapes, quality, "axis-gap" if cross < .14 else "axis-template", len(comparisons))
    return best


def enclosure_split(mask, operation, templates):
    walls = WALLS[operation]
    top, bottom, left, right = walls
    height, width = mask.shape
    margin = max(1, round(min(height, width) * .065))
    labels, n = ndimage.label(mask, structure=np.ones((3, 3)))
    edge_ids = set()
    for active, side in zip(walls, (labels[:margin], labels[-margin:], labels[:, :margin], labels[:, -margin:])):
        if active:
            edge_ids.update(np.unique(side))
    edge_ids.discard(0)
    proposals = []
    if 0 < len(edge_ids) < n:
        shell = np.isin(labels, list(edge_ids))
        proposals.append((shell, mask & ~shell, "detached-enclosure", .12))
    for fraction in (.16, .24, .32):
        for open_fraction in (.0, .10):
            y0 = round((fraction if top else open_fraction) * height)
            y1 = height - round((fraction if bottom else open_fraction) * height)
            x0 = round((fraction if left else open_fraction) * width)
            x1 = width - round((fraction if right else open_fraction) * width)
            inside = np.zeros_like(mask)
            inside[y0:y1, x0:x1] = mask[y0:y1, x0:x1]
            proposals.append((mask & ~inside, inside, "enclosure-template", 0.))
    best = None
    total = mask.sum()
    for outside, inside, method, bonus in proposals:
        if min(outside.sum(), inside.sum()) < .045 * total:
            continue
        shapes = [tight(outside), tight(inside)]
        score, count = evidence(shapes, templates)
        split = Split(shapes, .86 * score + bonus, method, count)
        if best is None or split.evidence > best.evidence:
            best = split
    return best


def overlay_split(mask, templates):
    if all(template is None for template in templates):
        return None
    if any(template is None for template in templates):
        known = 0 if templates[0] is not None else 1
        height, width = mask.shape
        best = None
        for ratio in (.70, .87, 1.):
            h, w = max(1, round(height * ratio)), max(1, round(width * ratio))
            drawing = resize(templates[known], (h, w)) > .47
            for anchor_y in (0., .5, 1.):
                for anchor_x in (0., .5, 1.):
                    y, x = round(anchor_y * (height-h)), round(anchor_x * (width-w))
                    expanded = np.zeros_like(mask)
                    expanded[y:y+h, x:x+w] = drawing
                    nearby = ndimage.binary_dilation(expanded, iterations=max(1, min(height, width)//45))
                    seen = mask & nearby
                    remainder = mask & ~nearby
                    if min(seen.sum(), remainder.sum()) < .07 * mask.sum():
                        continue
                    precision = (expanded & mask).sum() / max(1, expanded.sum())
                    parts = [tight(seen), tight(remainder)]
                    if known == 1:
                        parts.reverse()
                    sim, count = evidence(parts, templates)
                    result = Split(parts, float((.60 + .40 * precision) * sim * .82),
                                   "overlay-one-template", count)
                    if best is None or result.evidence > best.evidence:
                        best = result
        return best
    shapes = [resize(template, mask.shape) > .43 for template in templates]
    distances = [ndimage.distance_transform_edt(~shape) for shape in shapes]
    parts = [tight(mask & (distance <= distances[1-i] + 1)) for i, distance in enumerate(distances)]
    if any(not shape.any() for shape in parts):
        return None
    quality, count = evidence(parts, templates)
    return Split(parts, quality * .88, "overlay-template", count)


def split_tree(mask, tree, atlas):
    op, *children = tree
    if op in ("⿾", "⿿"):
        return Split([operator_mask(mask, op)], .72, "rigid-transform", 1)
    templates = [atlas.prototype(child) for child in children]
    if op in ("⿰", "⿲", "⿱", "⿳"):
        return axis_split(mask, 1 if op in ("⿰", "⿲") else 0, templates)
    if op in WALLS:
        return enclosure_split(mask, op, templates)
    if op == "⿻":
        return overlay_split(mask, templates)
    if op == "㇯" and all(template is not None for template in templates):
        # Subtraction requires a separately available operand. The removed stroke
        # is absent from the observed ink, so it provides no crop of its own.
        base = resize(templates[0], mask.shape) > .44
        deleted = resize(templates[1], mask.shape) > .44
        score = agreement(signature(mask), signature(base & ~deleted))
        if score is not None:
            return Split([None, None], score * .81, "subtraction-template", 2)
    return None


def geometric_candidate(mask):
    """Split disjoint clusters only when a gap and substantial ink support both sides."""
    best = None
    for op, stripes in (("⿱", mask), ("⿰", mask.T)):
        present = stripes.any(axis=1)
        for gap in ndimage.find_objects(ndimage.label(~present)[0]):
            lo, hi = gap[0].start, gap[0].stop
            if hi-lo < max(2, round(.014*len(stripes))) or lo < .19*len(stripes) or hi > .81*len(stripes):
                continue
            ink = min(stripes[:lo].sum(), stripes[hi:].sum()) / mask.sum()
            if ink < .19:
                continue
            quality = float(ink * (hi-lo) / len(stripes))
            if best is None or quality > best[0]:
                best = (quality, (op, "？", "？"))
    return best[1] if best else None


def crossing_components(mask, tree, atlas):
    """Recover two observed regions when an overlay has no usable template pair."""
    if tree[0] != "⿻":
        return None
    if tree[2] == "丷":
        labels, _ = ndimage.label(mask, structure=np.ones((3, 3)))
        masses = np.bincount(labels.ravel())
        if len(masses) == 4:
            body = np.argmax(masses[1:]) + 1
            marks = mask & (labels != body)
            y, x = np.nonzero(marks)
            if (y.max() < .63 * mask.shape[0] and x.min() < mask.shape[1] / 2 < x.max()
                    and .09 <= marks.sum() / mask.sum() <= .37):
                return Split([tight(labels == body), tight(marks)], .82, "upper-overlaid-marks", 2)
    candidate = axis_split(mask, 0, [atlas.prototype(child) for child in tree[1:]])
    if candidate is not None:
        return Split(candidate.masks, min(.54, candidate.evidence), "interlocking-axis", candidate.template_count)
    return None
