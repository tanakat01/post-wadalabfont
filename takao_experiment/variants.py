"""Evaluate structural alternatives for dot counts in the shinnyū component."""

import numpy as np
from scipy import ndimage

from . import fit
from . import wada
from .geometry import VIEW_MIN, VIEW_SIDE


DOT_VARIANTS = {"しんにゅう": (1, "旧しんにゅう"), "旧しんにゅう": (2, "しんにゅう")}
HISTORIC_PARTS = {"しめすへん": "示へん", "曽": "曾"}


def alternate_recipes(glyphs):
    alternatives = {}
    for char, glyph in glyphs.items():
        op, first, *remaining = glyph.structure
        if op == "nyou" and isinstance(first, str) and first in DOT_VARIANTS:
            alternatives[char] = [op, DOT_VARIANTS[first][1], *remaining]
    return alternatives


def historic_alternatives(glyphs, history, source_recipes):
    def substitute(node, depth):
        if isinstance(node, list):
            return [node[0], *[substitute(child, depth) for child in node[1:]]]
        if node in HISTORIC_PARTS:
            return HISTORIC_PARTS[node]
        if depth == 0 or node not in source_recipes:
            return node
        try:
            nested = wada.structure_only(source_recipes[node])
        except ValueError:
            return node
        if not isinstance(nested, list):
            return node
        candidate = substitute(nested, depth - 1)
        return candidate if candidate != nested else node

    result = {}
    for character, glyph in glyphs.items():
        if history.get(character, {}).get("class") != "jis2004-example-change":
            continue
        candidate = substitute(glyph.structure, 2)
        if candidate != glyph.structure:
            result[character] = candidate
    return result


def isolated_shinnyu_dots(mask):
    """Find small disconnected marks in the expected left shoulder of the glyph."""
    labels, _ = ndimage.label(mask, structure=np.ones((3, 3)))
    pitch = VIEW_SIDE / mask.shape[0]
    dots = []
    for label, region in enumerate(ndimage.find_objects(labels), start=1):
        if region is None:
            continue
        yy, xx = region
        x0, y0 = xx.start * pitch + VIEW_MIN, yy.start * pitch + VIEW_MIN
        x1, y1 = xx.stop * pitch + VIEW_MIN, yy.stop * pitch + VIEW_MIN
        width, height = x1 - x0, y1 - y0
        if x0 < 8 or x1 > 143 or y0 < 12 or y1 > 181 or not (19 <= width <= 102 and 21 <= height <= 103):
            continue
        area = float(np.count_nonzero(labels[region] == label) * pitch ** 2)
        if 620 <= area <= 3250 and 0.55 <= width / height <= 1.75 and 0.19 <= area / (width * height) <= 0.79:
            dots.append([float(x0), float(y0), float(x1), float(y1)])
    dots.sort(key=lambda region: region[1])
    if len(dots) == 2 and (dots[1][1] - dots[0][1] < 34 or abs(dots[1][0] - dots[0][0]) > 51):
        return None, dots
    return (len(dots) if len(dots) in {1, 2} else None), dots


def score_alternative(alternative, graph):
    matched, tangents = fit.target_samples(graph)
    target, _ = fit.target_samples(graph, dense=True)
    alt_parts = fit.prepare(alternative, matched)
    scaled = fit.fit_model(alt_parts, matched, tangents, "scale")
    affine = fit.fit_model(alt_parts, matched, tangents, "affine", scaled[1])
    warp = fit.fit_model(alt_parts, matched, tangents, "warp", affine[1])
    scale_score = fit.score_fit(*scaled, target)
    affine_score = fit.score_fit(*affine, target)
    warp_score = fit.score_fit(*warp, target)
    return {"alternative_structure": alternative.structure, "alternative_scale_mean": scale_score["symmetric_mean"],
            "alternative_affine_mean": affine_score["symmetric_mean"], "alternative_warp_mean": warp_score["symmetric_mean"],
            "alternative_affine_paths": fit.transformed_paths(*affine), "alternative_warp_paths": fit.transformed_paths(*warp)}


def fit_alternate(original, alternative, graph, mask, original_fits):
    target_count, regions = isolated_shinnyu_dots(mask)
    legacy_name = original.structure[1]
    base_count = DOT_VARIANTS[legacy_name][0]
    chosen = alternative.structure[1] if target_count and base_count != target_count else legacy_name
    return {"target_dot_count": target_count, "target_dot_boxes": regions, "legacy_dots": base_count,
            "choice_by_dot_count": chosen, "legacy_affine_mean": original_fits["affine"][2]["symmetric_mean"],
            "legacy_warp_mean": original_fits["warp"][2]["symmetric_mean"], **score_alternative(alternative, graph)}
