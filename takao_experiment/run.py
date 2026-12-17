"""Run the Takao reconstruction and Wada component comparison."""

import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import time

import numpy as np

from . import corpus, fit, jis, variants, wada
from .geometry import VIEW_MIN, VIEW_SIDE, Typeface, compare_masks, extract_medial, mask_contours, rasterize, rebuild_mask


def json_write(path, value):
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        handle.write("\n")
    temporary.replace(path)


def csv_write(path, rows):
    if rows:
        temporary = path.with_suffix(path.suffix + ".tmp")
        with temporary.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        temporary.replace(path)


def native(value):
    """Coerce NumPy arrays and scalars to compact JSON-ready objects."""
    if isinstance(value, np.ndarray):
        return value.round(3).tolist()
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, dict):
        return {key: native(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [native(item) for item in value]
    return value


def revision(repo):
    return subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--font", type=Path, required=True)
    parser.add_argument("--wada", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--characters", help="Concatenated Unicode characters (default: the study corpus)")
    selection.add_argument("--jis-audit", action="store_true", help="Analyze all changed signs and distinct-code pairs in the JIS catalog")
    parser.add_argument("--size", type=int, default=640, help="Sampling grid over the 448-unit analysis window")
    parser.add_argument("--evaluate-size", type=int, default=896, help="Independent outline validation grid")
    parser.add_argument("--reconstruct-only", action="store_true", help="Skip Wada fitting for resolution checks")
    args = parser.parse_args()
    if min(args.size, args.evaluate_size) < 224:
        parser.error("Sampling and validation grids must be at least 224 to resolve thin strokes")
    return args


def run(args):
    beginning = time.perf_counter()
    args.out.mkdir(parents=True, exist_ok=True)
    glyphs_path = args.out / "glyphs"
    glyphs_path.mkdir(exist_ok=True)
    font = Typeface(args.font)
    history = jis.index(jis.catalog())
    characters = ({character: record["class"] for character, record in history.items()}
                  if args.jis_audit else corpus.select(args.characters))
    included = {character: family for character, family in characters.items() if ord(character) in font.cmap}
    legacy, exclusions = ({}, {}) if args.reconstruct_only else wada.extract(args.wada, included)
    alternate_definitions = variants.alternate_recipes(legacy)
    historical_definitions = variants.historic_alternatives(legacy, history, wada.source_recipes(args.wada)) if legacy else {}
    alternatives, alternate_exclusions = ({}, {})
    if alternate_definitions:
        alternatives, alternate_exclusions = wada.extract(args.wada, alternate_definitions, alternate_definitions)
    historical, historical_exclusions = ({}, {})
    if historical_definitions:
        historical, historical_exclusions = wada.extract(args.wada, historical_definitions, historical_definitions)
    report_rows = []
    component_rows = []
    variant_rows = []
    history_rows = []
    skipped_font = sorted(set(characters) - set(included))

    for index, (character, family) in enumerate(included.items(), start=1):
        print(f"{index:03d}/{len(included):03d} {character} {family}", flush=True)
        codepoint = f"U+{ord(character):04X}"
        key = f"u{ord(character):04x}"
        glyph_name, contours = font.contours(character)
        if not contours:
            skipped_font.append(character)
            continue
        expected = rasterize(contours, args.size)
        if not expected.any():
            skipped_font.append(character)
            continue
        graph = extract_medial(expected)
        recovered = rebuild_mask(graph.drawing_paths, args.size)
        recovery_score = compare_masks(expected, recovered)
        checked_expected = rasterize(contours, args.evaluate_size)
        # Verify exported coordinates, independently of the grid used to extract the axis.
        checked_paths = [path.round(3) for path in graph.drawing_paths]
        checked_recovery = rebuild_mask(checked_paths, args.evaluate_size)
        checked_score = compare_masks(checked_expected, checked_recovery)
        vectorized = [path.round(3) for path in mask_contours(checked_recovery, tolerance=0.40)]
        vector_score = compare_masks(checked_expected, rasterize(vectorized, args.evaluate_size))
        artwork = {"reference_contours": contours, "reconstructed_contours": vectorized,
                   "skeleton": graph.to_json()}
        result = {"format": "wadalab-medial-study-v1", "character": character, "codepoint": codepoint,
                  "family": family, "font_glyph": glyph_name, "outline_metrics": recovery_score,
                  "validation_outline_metrics": checked_score, "vector_outline_metrics": vector_score,
                  "artwork": artwork}
        history_record = history.get(character)
        if history_record:
            result["jis_history"] = history_record
        row = {"character": character, "codepoint": codepoint, "family": family, "file": f"glyphs/{key}.json",
               "jis_class": history_record["class"] if history_record else None,
               "outline_iou": recovery_score["iou"], "outline_miss": recovery_score["miss"],
               "outline_excess": recovery_score["excess"], "boundary_p95": recovery_score["boundary_p95"],
               "target_ink_components": recovery_score["target_topology"][0],
               "target_holes": recovery_score["target_topology"][1],
               "recovered_ink_components": recovery_score["generated_topology"][0],
               "recovered_holes": recovery_score["generated_topology"][1],
               "validation_iou": checked_score["iou"], "validation_boundary_p95": checked_score["boundary_p95"],
               "validation_target_components": checked_score["target_topology"][0],
               "validation_target_holes": checked_score["target_topology"][1],
               "validation_recovered_components": checked_score["generated_topology"][0],
               "validation_recovered_holes": checked_score["generated_topology"][1],
               "vector_iou": vector_score["iou"], "vector_boundary_p95": vector_score["boundary_p95"],
               "vector_components": vector_score["generated_topology"][0], "vector_holes": vector_score["generated_topology"][1],
               "parts": None, "operation": None, "excluded": exclusions.get(character)}
        for model in fit.MODELS:
            row.update({f"{model}_mean": None, f"{model}_p95": None, f"{model}_recall_at_8": None})

        if character in legacy:
            glyph = legacy[character]
            parts, fits = fit.fit_glyph(glyph, graph)
            result["structure"] = glyph.structure
            result["legacy_parts"] = [{"reference": source.expression, "control_points": source.points,
                                       "elements": source.elements, "legacy_initial_affine": placement}
                                      for source, placement in zip(glyph.parts, glyph.placements, strict=True)]
            result["fits"] = {}
            row["parts"] = len(parts)
            row["operation"] = glyph.structure[0]
            for model, (linears, values, score) in fits.items():
                part_paths = fit.transformed_paths(linears, values)
                result["fits"][model] = {"metrics": score, "parameters": values, "paths": part_paths}
                row.update({f"{model}_mean": score["symmetric_mean"], f"{model}_p95": score["p95"],
                            f"{model}_recall_at_8": score["recall_at_8"]})
            for part_idx, (part, values) in enumerate(zip(parts, fits["warp"][1], strict=True)):
                model_rows = {f"{model}_forward_mean": fits[model][2]["parts_source_mean"][part_idx]
                              for model in fit.MODELS}
                component_rows.append({"character": character, "family": family, "operation": glyph.structure[0],
                                       "index": part_idx, "reference": part.reference, **model_rows,
                                       "span_x": values[2], "span_y": values[3], "shift_inner_x": values[6],
                                       "shift_inner_y": values[7], "change_tier_x": values[8], "change_tier_y": values[9]})
            if character in alternatives:
                alternate = variants.fit_alternate(glyph, alternatives[character], graph, expected, fits)
                result["variant_analysis"] = alternate
                variant_rows.append({"character": character, "codepoint": codepoint,
                                     "legacy_reference": glyph.structure[1], "alternate_reference": alternate["alternative_structure"][1],
                                     **{key: item for key, item in alternate.items()
                                        if key not in {"alternative_structure", "alternative_affine_paths", "alternative_warp_paths", "target_dot_boxes"}}})
            if character in historical:
                alternate = variants.score_alternative(historical[character], graph)
                result["historical_candidate"] = alternate
                history_rows.append({"character": character, "codepoint": codepoint, "jis_class": row["jis_class"],
                                     "legacy_structure": wada.lisp(glyph.structure), "candidate": wada.lisp(alternate["alternative_structure"]),
                                     "legacy_affine_mean": row["affine_mean"], "legacy_warp_mean": row["warp_mean"],
                                     "candidate_affine_mean": alternate["alternative_affine_mean"],
                                     "candidate_warp_mean": alternate["alternative_warp_mean"]})

        apparent_dot_change = ("variant_analysis" in result and
                               result["variant_analysis"]["choice_by_dot_count"] == result["variant_analysis"]["alternative_structure"][1])
        row["placement_study_eligible"] = bool(row["parts"] and row["jis_class"] not in jis.EXCLUDED_CLASSES
                                               and not apparent_dot_change)
        result["placement_study_eligible"] = row["placement_study_eligible"]

        json_write(glyphs_path / f"{key}.json", native(result))
        report_rows.append(row)
    csv_write(args.out / "glyph_metrics.csv", report_rows)
    csv_write(args.out / "part_metrics.csv", component_rows)
    csv_write(args.out / "variant_metrics.csv", variant_rows)
    csv_write(args.out / "historical_candidates.csv", history_rows)

    meta = {"format": "wadalab-medial-study-v1", "font_filename": args.font.name,
            "font_name": font.font["name"].getDebugName(1), "font_version": font.font["name"].getDebugName(5),
            "font_sha256": sha256(args.font.read_bytes()).hexdigest(), "upm": font.upm, "font_ascent": font.ascent,
            "wada_commit": revision(args.wada), "wada_backend": "python",
            "grid_size": args.size, "validation_grid_size": args.evaluate_size,
            "viewport": [VIEW_MIN, VIEW_MIN, VIEW_SIDE, VIEW_SIDE],
            "coordinate_system": "400 units per em, x right, y down, baseline at font_ascent × 400 / upm",
            "skeleton_units": "Each sample is [x, y, inscribed radius], edges join the indexed nodes",
            "requested": len(characters), "reconstructed": len(report_rows),
            "compound_fits": sum(row["parts"] is not None for row in report_rows),
            "variant_comparisons": len(variant_rows), "variant_exclusions": alternate_exclusions,
            "historical_candidate_comparisons": len(history_rows), "historical_candidate_exclusions": historical_exclusions,
            "placement_study_eligible": sum(row["placement_study_eligible"] for row in report_rows),
            "jis_sources": jis.SOURCES,
            "excluded_from_fitting": exclusions, "missing_glyphs": skipped_font}
    json_write(args.out / "manifest.json", native(meta))
    print(f"Reconstructed {len(report_rows)} glyphs, fitted {meta['compound_fits']} compounds in "
          f"{time.perf_counter() - beginning:.1f}s", flush=True)


if __name__ == "__main__":
    run(arguments())
