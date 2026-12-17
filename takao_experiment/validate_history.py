"""Check a few JIS variants with stronger evidence than cross-font fit rank."""

import argparse
import csv
import json
from pathlib import Path

import numpy as np

from . import fit, rules, wada
from .geometry import Typeface, compare_masks, extract_medial, rasterize, rebuild_mask, topology
from .run import csv_write, json_write, native
from .within_font import ObservedPart, assign_complete_shapes, glyph_exemplar


# Choose literal, independently encoded Takao comparison glyphs for detached parts.
TEMPLATE_CHECKS = {"噌": (1, ("曽", "曾")), "祇": (0, ("礻", "示")), "祁": (0, ("礻", "示"))}
# The values are structural hypotheses for distinct Unicode code points, with no placement data.
SEPARATE_CODE_RECIPES = {
    "鴎": ["yoko", "区", "鳥"], "鷗": ["yoko", "區", "鳥"],
    "唖": ["yoko", "くちへん", "亜"], "啞": ["yoko", "くちへん", "亞"],
    "呑": ["tate", "夭", "口"], "吞": ["tate", "天", "口"],
}


def isolate_horizontal_contours(result, index, grid):
    """Undo a left/right layout only when whole contours separate with little overlap."""
    if result.get("structure", [None])[0] != "yoko" or len(result["structure"]) != 3:
        return None
    fitted = result.get("historical_candidate", {}).get("alternative_affine_paths", result["fits"]["affine"]["paths"])
    if len(fitted) != 2:
        return None
    centers = [float(np.median(np.concatenate(part)[:, 0])) for part in fitted]
    split = np.mean(centers)
    contours = [np.asarray(path) for path in result["artwork"]["reference_contours"]]
    grouped = [[], []]
    for contour in contours:
        xs = contour[:, 0]
        grouped[int((xs.min() + xs.max()) / 2 >= split)].append(contour)
    if not all(grouped):
        return None
    full = rasterize(contours, grid)
    left, right = [rasterize(group, grid) for group in grouped]
    if (np.count_nonzero((left | right) ^ full) > np.count_nonzero(full) * 0.004 or
            np.count_nonzero(left & right) > np.count_nonzero(full) * 0.015):
        return None
    mask = (left, right)[index]
    graph = extract_medial(mask)
    pieces, holes = topology(mask)
    return ObservedPart(result["character"], index, "isolated-whole-contours", "yoko", graph.drawing_paths,
                        pieces, holes, 1., 1., mask)


def compare_literal_parts(output, font, grid):
    rows = []
    observations = []
    for character, (index, candidates) in TEMPLATE_CHECKS.items():
        pathname = output / "glyphs" / f"u{ord(character):04x}.json"
        if not pathname.exists():
            continue
        result = json.loads(pathname.read_text(encoding="utf-8"))
        candidates_in_glyph, _, _ = assign_complete_shapes(result, grid, use_historical=True)
        extracted = next((part for part in candidates_in_glyph if part.index == index), None)
        if extracted is None:
            candidates_in_glyph, _, _ = assign_complete_shapes(result, grid)
            extracted = next((part for part in candidates_in_glyph if part.index == index), None)
        method = "whole ink components"
        if extracted is None:
            extracted = isolate_horizontal_contours(result, index, grid)
            method = "whole contours by horizontal role"
        if extracted is None:
            continue
        for candidate in candidates:
            if ord(candidate) not in font.cmap:
                continue
            _, contours = font.contours(candidate)
            mask = rasterize(contours, grid)
            graph = extract_medial(mask)
            pieces, holes = topology(mask)
            independent = ObservedPart(candidate, 0, candidate, "literal", graph.drawing_paths, pieces, holes,
                                       1., 1., mask)
            measured, placed = glyph_exemplar(independent, extracted)
            iou = compare_masks(extracted.mask, rebuild_mask(placed["affine"], grid))["iou"]
            row = {"character": character, "part_index": index, "literal_glyph": candidate, "extraction": method,
                   "target_pieces": extracted.ink_pieces, "target_holes": extracted.holes,
                   "reference_pieces": pieces, "reference_holes": holes, "affine_mean": measured["affine"]["symmetric_mean"],
                   "warp_mean": measured["warp"]["symmetric_mean"], "constant_width_affine_iou": iou}
            rows.append(row)
            observations.append({**row, "target_paths": extracted.paths, "affine_paths": placed["affine"],
                                 "warp_paths": placed["warp"]})
    csv_write(output / "jis_literal_component_check.csv", rows)
    json_write(output / "jis_literal_component_check.json", native(observations))
    return len(rows)


def fit_separate_codes(output, repo):
    legacy, exclusions = wada.extract(repo, SEPARATE_CODE_RECIPES, SEPARATE_CODE_RECIPES)
    artifacts = []
    rows = []
    for character, definition in legacy.items():
        path = output / "glyphs" / f"u{ord(character):04x}.json"
        if not path.exists():
            continue
        result = json.loads(path.read_text(encoding="utf-8"))
        target = rules.recast_target(result)
        # The positioning target here is the reconstructed Takao glyph for the same code point.
        parts = fit.prepare(definition, target)
        tangent = np.zeros_like(target)
        fits = fit.fit_model(parts, target, tangent, "affine")
        data = {"character": character, "codepoint": result["codepoint"],
                "jis_class": result.get("jis_history", {}).get("class"), "structure": wada.lisp(definition.structure),
                "affine_mean": fit.score_fit(*fits, target)["symmetric_mean"]}
        rows.append(data)
        artifacts.append({**data, "paths": fit.transformed_paths(*fits)})
    csv_write(output / "jis_separate_code_fits.csv", rows)
    json_write(output / "jis_separate_code_fits.json", native({"glyphs": artifacts, "unavailable": exclusions}))
    return len(rows)


def selected_structures(output):
    """Save topology selections as reusable recipes, with no offsets or scales."""
    variants = {}
    evidence = {}
    with (output / "glyph_metrics.csv").open(encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            result = json.loads((output / row["file"]).read_text(encoding="utf-8"))
            character = row["character"]
            dots = result.get("variant_analysis")
            historical = result.get("historical_candidate")
            if dots and dots["choice_by_dot_count"] == dots["alternative_structure"][1]:
                variants[character] = dots["alternative_structure"]
                evidence[character] = "isolated dot count"
            elif historical and (character in TEMPLATE_CHECKS or character in "榊禰"):
                variants[character] = historical["alternative_structure"]
                evidence[character] = "JIS example shape and separately checked part family"
            elif character in SEPARATE_CODE_RECIPES:
                variants[character] = SEPARATE_CODE_RECIPES[character]
                evidence[character] = "distinct Unicode code point"
    json_write(output / "jis_selected_structures.json", variants)
    json_write(output / "jis_structure_evidence.json", evidence)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--font", type=Path, required=True)
    parser.add_argument("--wada", type=Path, required=True)
    args = parser.parse_args()
    meta = json.loads((args.output / "manifest.json").read_text(encoding="utf-8"))
    tested = compare_literal_parts(args.output, Typeface(args.font), meta["grid_size"])
    separate = fit_separate_codes(args.output, args.wada)
    selected_structures(args.output)
    print(f"Checked {tested} independent Takao part candidates and {separate} separate-code recipes")
