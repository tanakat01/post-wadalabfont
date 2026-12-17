"""Fit reusable part masks with shared layout priors and bounded local deformations."""

from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
from PIL import Image
from scipy import ndimage

from .kanji_library import enclosure, ordered
from .kanji_partition import tight


GRID = 112
AXES = {"left-right": 1, "top-bottom": 0, "interlock-top-bottom": 0}
FRAME_SIDES = {
    "enclose": (1, 1, 1, 1), "enclose-top": (1, 0, 1, 1), "enclose-bottom": (0, 1, 1, 1),
    "enclose-left": (1, 1, 1, 0), "enclose-right": (1, 1, 0, 1),
    "enclose-top-left": (1, 0, 1, 0), "enclose-top-right": (1, 0, 0, 1),
    "enclose-bottom-left": (0, 1, 1, 0), "enclose-bottom-right": (0, 1, 0, 1),
}


def bounds(mask):
    ys, xs = np.nonzero(mask)
    return (int(xs.min()), int(ys.min()), int(xs.max()+1), int(ys.max()+1)) if len(xs) else None


def slices(rect):
    x, y, r, b = rect
    return np.s_[y:b, x:r]


def dimensions(rect):
    x, y, r, b = rect
    return r-x, b-y


def resized(mask, width, height):
    image = Image.fromarray(np.asarray(mask, dtype=np.uint8) * 255)
    return np.asarray(image.resize((width, height), Image.Resampling.BILINEAR)) >= 108


def place(mask, rect, shape=(GRID, GRID)):
    out = np.zeros(shape, dtype=bool)
    out[slices(rect)] = resized(mask, *dimensions(rect))
    return out


def iou(a, b):
    union = np.count_nonzero(a | b)
    return float(np.count_nonzero(a & b)/union) if union else 1.


def freeze(tree):
    if "ref" in tree:
        return tree["ref"]
    return tree["op"], *(freeze(c) for c in tree["children"])


class PartMasks:
    def __init__(self, masks):
        self.masks = masks

    @lru_cache(maxsize=8192)
    def coalesce(self, tree):
        if isinstance(tree, str):
            return self.masks.get(tree)
        op, *children = tree
        shapes = [self.coalesce(child) for child in children]
        if any(shape is None or not shape.any() for shape in shapes):
            return None
        if op in AXES:
            return ordered(shapes, AXES[op] == 1)
        if op in FRAME_SIDES:
            if len(shapes) > 2:
                shapes = [shapes[0], ordered(shapes[1:], True)]
            return enclosure(shapes, op)
        if op in ("mirror", "rotate"):
            return shapes[0][:, ::-1] if op == "mirror" else shapes[0][::-1, ::-1]
        left = resized(shapes[0], 112, 112)
        right = resized(shapes[1], 112, 112)
        if op == "subtract":
            result = tight(left & ~right)
            return result if result.any() else tight(left)
        if op == "overlay-upper":
            left[13:61, 11:101] |= resized(shapes[1], 90, 48)
            return tight(left)
        return tight(left | right)

    def layers(self, tree):
        frozen = freeze(tree)
        if isinstance(frozen, str) or frozen[0] in ("mirror", "rotate", "subtract"):
            return "single", [self.coalesce(frozen)]
        op, *children = frozen
        return op, [self.coalesce(child) for child in children]


def proportions(parts, axis, rule=None):
    widths = np.array([p.shape[axis]/p.shape[1-axis] for p in parts]) ** .48
    widths *= np.array([.8 + .2*p.mean() for p in parts])
    if rule is not None:
        widths *= rule
    return widths / widths.sum()


def choose_cuts(mask, rect, parts, axis, rule=None):
    region = mask[slices(rect)]
    density = np.count_nonzero(region, axis=1-axis)
    width = len(density)
    fractions = proportions(parts, axis, rule)
    priors = np.cumsum(fractions)[:-1]*width
    peaks = max(1., np.quantile(density, .8))
    separation = max(3, int(width / (len(parts)*3)))
    cuts = []
    for index, prior in enumerate(priors):
        lower = max(cuts[-1] + separation if cuts else separation, round(prior - .17*width))
        upper = min(width-separation*(len(priors)-index), round(prior + .17*width))
        if upper < lower:
            return np.rint(np.r_[0., np.cumsum(fractions)]*width).astype(int)
        cut = min(range(lower, upper+1), key=lambda i:
                  .36*min(density[i-1], density[i])/peaks + abs(i-prior)/width)
        cuts.append(cut)
    return np.array((0, *cuts, width))


def make_rules(observations):
    rules = {}
    for key, samples in sorted(observations.items()):
        if len(samples) < 5:
            continue
        factors = np.median(np.array(samples), axis=0)
        rules[key] = {"samples": len(samples), "span_multipliers": np.clip(factors, .70, 1.42).round(5).tolist()}
    return rules


def calibration_sample(parts, operation, mask):
    if operation not in AXES or len(parts) < 2 or any(p is None for p in parts):
        return None
    rect = bounds(mask)
    if rect is None:
        return None
    axis = AXES[operation]
    cuts = choose_cuts(mask, rect, parts, axis)
    if min(np.diff(cuts)) < 3:
        return None
    seen = np.diff(cuts) / cuts[-1]
    return seen / proportions(parts, axis)


def learn_rules(plans, masks, targets):
    observations = defaultdict(list)
    for plan, target in zip(plans, targets, strict=True):
        op, parts = masks.layers(plan["tree"])
        sample = calibration_sample(parts, op, target)
        if sample is not None:
            observations[f"{op}/{len(parts)}"].append(sample)
    return make_rules(observations)


def axis_boxes(mask, rect, parts, op, rule):
    axis = AXES[op]
    x, y, r, b = rect
    cuts = choose_cuts(mask, rect, parts, axis, rule)
    boxes = []
    for start, end in zip(cuts, cuts[1:]):
        strip = (x+start, y, x+end, b) if axis == 1 else (x, y+start, r, y+end)
        observed = bounds(mask[slices(strip)])
        if observed is None:
            boxes.append(strip)
        else:
            a, b1, c, d = observed
            boxes.append((strip[0]+a, strip[1]+b1, strip[0]+c, strip[1]+d))
    return boxes


def frame_boxes(mask, rect, op, count):
    x, y, r, b = rect
    w, h = dimensions(rect)
    top, bottom, left, right = FRAME_SIDES[op]
    # Keep a full old frame and look for detached marks in its interior. A crop
    # also provides a bounded initial position when it shares strokes with the frame.
    margin = max(1, round(min(w, h)*.08))
    trim = (x+round(w*(.25 if left else .07)), y+round(h*(.24 if top else .07)),
            r-round(w*(.24 if right else .07)), b-round(h*(.21 if bottom else .08)))
    outer, labels_count = ndimage.label(mask[slices(rect)], structure=np.ones((3, 3)))
    if labels_count > 1:
        touching = set()
        for wall, edges in zip((top, bottom, left, right), (outer[:margin], outer[-margin:],
                                                           outer[:, :margin], outer[:, -margin:]), strict=True):
            if wall:
                touching.update(np.unique(edges))
        touching.discard(0)
        inside = np.where(np.isin(outer, list(touching)), False, outer != 0)
        hit = bounds(inside)
        if hit is not None and 0.06*mask.sum() < inside.sum() < .80*mask.sum():
            a, c, d, e = hit
            trim = x+a, y+c, x+d, y+e
    if count == 2:
        return [rect, trim]
    a, c, d, e = trim
    divisions = np.rint(np.linspace(a, d, count)).astype(int)
    return [rect, *((l, c, max(l+1, rr), e) for l, rr in zip(divisions, divisions[1:]))]


def guessed_boxes(mask, rect, parts, operation, rules):
    if operation in AXES:
        rule = rules.get(f"{operation}/{len(parts)}", {}).get("span_multipliers")
        return axis_boxes(mask, rect, parts, operation, rule)
    if operation in FRAME_SIDES:
        return frame_boxes(mask, rect, operation, len(parts))
    if operation == "overlay-upper":
        x, y, r, b = rect
        w,h = dimensions(rect)
        return [rect, (x+round(w*.11),y+round(h*.15),r-round(w*.11),y+round(h*.56))]
    return [rect] * len(parts)


def soften(mask, steps=1):
    return ndimage.binary_dilation(mask, iterations=steps)


def crop_score(mask, rect, target, halo, base, base_hit, base_count, target_count, reference):
    window = slices(rect)
    added = mask & ~base[window]
    hit = np.count_nonzero(added & target[window])
    found = base_hit + hit
    union = target_count + base_count + np.count_nonzero(added) - found
    off = np.count_nonzero(added & ~halo[window])
    change = sum(abs(a-b) for a,b in zip(rect, reference, strict=True))/GRID
    return found / max(union,1) - .16*off/max(target_count,1) - .045*change


def legal_box(rect, reference, dimensions_mask):
    x, y, r, b = rect
    rw, rh = dimensions(reference)
    w, h = dimensions(rect)
    nrows, ncols = dimensions_mask
    if not (0 <= x < r <= ncols and 0 <= y < b <= nrows and min(w,h) >= 2):
        return False
    if not (.58*rw <= w <= 1.55*rw and .58*rh <= h <= 1.55*rh):
        return False
    left, top, right, bottom = reference
    return (abs(x+r-left-right) <= 2+rw*.55 and abs(y+b-top-bottom) <= 2+rh*.55)


def proposals(rect, step):
    a,b,c,d = rect
    for t in (-step,step):
        yield a+t,b,c+t,d
        yield a,b+t,c,d+t
        yield a-t,b,c+t,d
        yield a,b-t,c,d+t
        yield a+t,b,c,d
        yield a,b,c+t,d
        yield a,b+t,c,d
        yield a,b,c,d+t


def join_layers(rects, parts, shape):
    ink = np.zeros(shape, dtype=bool)
    for rect, part in zip(rects, parts, strict=True):
        ink[slices(rect)] |= part
    return ink


def align(target, parts, initial, *, candidates=proposals):
    rects = list(initial)
    tiles = [resized(shape, *dimensions(rect)) for shape, rect in zip(parts, rects, strict=True)]
    halo = soften(target)
    target_count = np.count_nonzero(target)
    for step in (4, 2, 1):
        for index, original in enumerate(parts):
            base = join_layers(rects[:index]+rects[index+1:], tiles[:index]+tiles[index+1:], target.shape)
            base_hit, base_count = np.count_nonzero(base & target), np.count_nonzero(base)
            reference = initial[index]
            rect = rects[index]
            score = crop_score(tiles[index], rect, target, halo, base, base_hit, base_count, target_count, reference)
            for candidate in candidates(rect, step):
                if not legal_box(candidate, reference, target.shape):
                    continue
                tile = resized(original, *dimensions(candidate))
                accuracy = crop_score(tile, candidate, target, halo, base, base_hit, base_count, target_count, reference)
                if accuracy > score + .0007:
                    rects[index], tiles[index], score = candidate, tile, accuracy
    return rects, tiles


def quantile_map(original, desired, axis):
    count = original.shape[axis]
    if count < 9:
        return np.arange(count, dtype=float)
    mass1 = original.sum(axis=1-axis).cumsum()
    mass2 = desired.sum(axis=1-axis).cumsum()
    if not mass1[-1] or not mass2[-1]:
        return np.arange(count, dtype=float)
    pins = np.array((0., count*.25, count*.50, count*.75, count-1))
    p = pins[1:-1]
    q = np.interp(p, np.arange(count), mass2/mass2[-1])
    old = np.interp(q, mass1/mass1[-1], np.arange(count))
    delta = np.clip(old-p, -count*.065, count*.065)
    return np.interp(np.arange(count), pins, pins + np.r_[0., delta, 0.])


def local_warp(target, rects, parts):
    current = join_layers(rects, parts, target.shape)
    changed = 0
    for index, (rect, piece) in enumerate(zip(rects, parts, strict=True)):
        base = join_layers(rects[:index]+rects[index+1:], parts[:index]+parts[index+1:], target.shape)
        window = slices(rect)
        desired = (target & ~base)[window]
        ys = quantile_map(piece, desired, 0)
        xs = quantile_map(piece, desired, 1)
        yy, xx = np.meshgrid(ys,xs,indexing="ij")
        warped = ndimage.map_coordinates(piece.astype(float), [yy,xx], order=1) >= .5
        trial = base.copy()
        trial[window] |= warped
        if iou(trial, target) > iou(current, target) + .002:
            current, parts[index] = trial, warped
            changed += 1
    return current, changed


@dataclass
class Alignment:
    baseline_iou: float | None
    affine_iou: float | None
    shaped_iou: float | None
    fitted: np.ndarray | None
    parts: int
    warped_parts: int


def fit_components(tree, masks, target, rules):
    op, parts = masks.layers(tree)
    if any(asset is None or not asset.any() for asset in parts):
        return Alignment(None, None, None, None, len(parts), 0)
    rect = bounds(target)
    if rect is None:
        return Alignment(None, None, None, None, len(parts), 0)
    baseline = masks.coalesce(freeze(tree))
    w, h = dimensions(rect)
    aspect = min(w/baseline.shape[1], h/baseline.shape[0])
    sw, sh = max(1, round(baseline.shape[1]*aspect)), max(1, round(baseline.shape[0]*aspect))
    x, y, _, _ = rect
    dx, dy = (w-sw)//2, (h-sh)//2
    baseline = place(baseline, (x+dx, y+dy, x+dx+sw, y+dy+sh), target.shape)
    initial = guessed_boxes(target, rect, parts, op, rules)
    if any(min(dimensions(box)) < 2 for box in initial):
        return Alignment(iou(baseline,target), None, None, None, len(parts), 0)
    rectangles, tiles = align(target, parts, initial)
    affine = join_layers(rectangles, tiles, target.shape)
    shaped, count = local_warp(target, rectangles, tiles) if op in AXES else (affine, 0)
    return Alignment(iou(baseline,target), iou(affine,target), iou(shaped,target), shaped, len(parts), count)
