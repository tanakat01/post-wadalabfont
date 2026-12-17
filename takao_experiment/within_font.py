"""Compare repeated part shapes within Takao, controlling for cross-font differences."""

import argparse
import csv
from collections import Counter, defaultdict
from dataclasses import dataclass
import json
from pathlib import Path

import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree

from . import fit, jis
from .geometry import VIEW_MIN, VIEW_SIDE, compare_masks, rasterize, rebuild_mask, sample_path
from .run import csv_write, json_write, native


@dataclass
class ObservedPart:
    character: str
    index: int
    reference: str
    operation: str
    paths: list
    ink_pieces: int
    holes: int
    coverage: float
    target_coverage: float
    mask: np.ndarray

    def key(self):
        return self.operation, self.index, self.reference, self.ink_pieces, self.holes

    def samples(self, step):
        points, tangent = zip(*(fit.path_samples(path, step) for path in self.paths), strict=True)
        return np.concatenate(points), np.concatenate(tangent)


def assign_complete_shapes(result, grid_size, use_historical=False):
    artwork = result["artwork"]
    contours = [np.asarray(path) for path in artwork["reference_contours"]]
    mask = rasterize(contours, grid_size)
    labels, _ = ndimage.label(mask, structure=np.ones((3, 3)))
    label_bounds = ndimage.find_objects(labels)
    nodes = artwork["skeleton"]["nodes"]
    pitch = VIEW_SIDE / grid_size
    pixel_positions = np.floor((np.array([node["xyr"][:2] for node in nodes]) - VIEW_MIN) / pitch).astype(int)
    node_labels = labels[pixel_positions[:, 1], pixel_positions[:, 0]]
    paths_by_label = defaultdict(list)
    for segment in artwork["skeleton"]["edges"]:
        node_a, node_b = segment["nodes"]
        region = int(node_labels[node_a])
        if region and region == node_labels[node_b]:
            paths_by_label[region].append(np.asarray(segment["samples"]))
    for i, node in enumerate(nodes):
        if node["degree"] == 0 and node_labels[i]:
            paths_by_label[int(node_labels[i])].append(np.asarray([node["xyr"]]))

    references = result["structure"][1:]
    fit_paths = result["fits"]["affine"]["paths"]
    variant = result.get("variant_analysis")
    if variant and variant["choice_by_dot_count"] == variant["alternative_structure"][1]:
        references = variant["alternative_structure"][1:]
        fit_paths = variant["alternative_affine_paths"]
    historical = result.get("historical_candidate")
    if use_historical and historical:
        references = historical["alternative_structure"][1:]
        fit_paths = historical["alternative_affine_paths"]
    axes = [np.concatenate([np.asarray(stroke) for stroke in part]) for part in fit_paths]
    fitted_trees = [cKDTree(points) for points in axes]
    assigned = defaultdict(list)
    ambiguous = []
    for region, paths in paths_by_label.items():
        observed = np.concatenate([sample_path(path, 3.)[:, :2] for path in paths])
        if len(observed) < 3:
            continue
        distances = np.stack([tree.query(observed)[0] for tree in fitted_trees], axis=1)
        winner = np.argmin(distances, axis=1)
        votes = np.bincount(winner, minlength=len(axes))
        part_index = int(np.argmax(votes))
        vote_share = votes[part_index] / len(observed)
        close_share = np.mean(distances[:, part_index] <= 19.)
        if vote_share >= 0.88 and close_share >= 0.73:
            assigned[part_index].append(region)
        else:
            ambiguous.append(region)

    observed_parts = []
    unresolved = []
    for i, reference in enumerate(references):
        candidate_labels = assigned[i]
        if not candidate_labels or not isinstance(reference, str):
            unresolved.append(i)
            continue
        paths = [path for label in candidate_labels for path in paths_by_label[label]]
        actual = np.concatenate([sample_path(path, 3.)[:, :2] for path in paths])
        coverage = float(np.mean(cKDTree(actual).query(axes[i])[0] <= 16.))
        target_coverage = float(np.mean(fitted_trees[i].query(actual)[0] <= 19.))
        if coverage < 0.83 or target_coverage < 0.78:
            unresolved.append(i)
            continue
        holes = 0
        for region in candidate_labels:
            silhouette = labels[label_bounds[region - 1]] == region
            holes += int(ndimage.label(~np.pad(silhouette, 1))[1] - 1)
        part_mask = np.isin(labels, candidate_labels)
        observed_parts.append(ObservedPart(result["character"], i, reference, result["structure"][0], paths,
                                          len(candidate_labels), holes, coverage, target_coverage, part_mask))
    return observed_parts, unresolved, ambiguous


def bounds(paths):
    points = np.concatenate(paths)[:, :2]
    return points.min(axis=0), points.max(axis=0)


def glyph_exemplar(source, destination):
    source_lo, source_hi = bounds(source.paths)
    target_lo, target_hi = bounds(destination.paths)
    points, tangent = source.samples(fit.MATCH_STEP)
    model = fit.FitPart(source.reference, [("medial-edge", path[:, :2]) for path in source.paths], points, tangent,
                        (source_lo + source_hi) / 2, np.maximum(source_hi - source_lo, 1),
                        (target_lo + target_hi) / 2, np.maximum(target_hi - target_lo, 1))
    target, direction = destination.samples(fit.MATCH_STEP)
    dense_target, _ = destination.samples(3.)
    values = {}
    shapes = {}
    previous = None
    for mode in ("scale", "affine", "warp"):
        linears, previous = fit.fit_model([model], target, direction, mode, previous)
        values[mode] = fit.score_fit(linears, previous, dense_target)
        ink_paths = []
        for path in source.paths:
            samples = sample_path(path, 3.)
            positions = linears[0].transform(samples[:, :2], previous[0])
            # Hold stroke widths constant within one typeface to isolate geometry in the comparison.
            ink_paths.append(np.column_stack((positions, samples[:, 2])))
        shapes[mode] = ink_paths
    return values, shapes


def choose_reusable_template(candidates):
    def proportions(part):
        minimum, maximum = bounds(part.paths)
        width, height = np.maximum(maximum - minimum, 1)
        return np.array([np.log(width / height), np.sqrt(width * height) / 170])

    median = np.median([proportions(part) for part in candidates], axis=0)
    exemplar = min(candidates, key=lambda part: (np.linalg.norm(proportions(part) - median), ord(part.character)))
    minimum, maximum = bounds(exemplar.paths)
    extent = maximum - minimum
    scale = 400. / max(max(extent), 1)
    translation = (400 - extent * scale) / 2 - minimum * scale
    native_paths = exemplar.paths
    normalized = [np.column_stack((path[:, :2] * scale + translation, path[:, 2] * scale)) for path in native_paths]
    return {"source_character": exemplar.character, "source_size": extent, "normalized_paths": normalized,
            "centerline_units": "Square 400-unit frame. Radius is scaled by the same factor as both axes."}


def check(output):
    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    groups = defaultdict(list)
    assignment_rows = []
    with (output / "glyph_metrics.csv").open(encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            if not row["parts"]:
                continue
            specimen = json.loads((output / row["file"]).read_text(encoding="utf-8"))
            if (specimen.get("jis_history", {}).get("class") in jis.EXCLUDED_CLASSES and
                    not specimen.get("variant_analysis", {}).get("target_dot_count")):
                assignment_rows.append({"character": row["character"], "assigned": 0,
                                        "unassigned_indices": "JIS shape under review", "ambiguous_ink_pieces": 0})
                continue
            assigned, unresolved, ambiguous = assign_complete_shapes(specimen, manifest["grid_size"])
            for part in assigned:
                groups[part.key()].append(part)
            assignment_rows.append({"character": row["character"], "assigned": len(assigned),
                                    "unassigned_indices": " ".join(map(str, unresolved)), "ambiguous_ink_pieces": len(ambiguous)})

    pairs = []
    case_data = []
    templates = []
    for key, candidates in sorted(groups.items()):
        unique = {part.character: part for part in candidates}
        if len(unique) < 3:
            continue
        sorted_parts = sorted(unique.values(), key=lambda part: ord(part.character))
        templates.append({"operation": key[0], "index": key[1], "reference": key[2], "ink_pieces": key[3],
                          "holes": key[4], "observed_glyphs": len(unique), **choose_reusable_template(sorted_parts)})
        for destination in sorted_parts:
            peers = [part for part in sorted_parts if part.character != destination.character]
            # Test fixed, evenly spaced exemplars without using destination fit errors.
            chosen = np.unique(np.linspace(0, len(peers) - 1, min(3, len(peers))).round().astype(int))
            for selected in chosen:
                source = peers[selected]
                values, paths = glyph_exemplar(source, destination)
                row = {"source": source.character, "target": destination.character, "operation": key[0],
                       "part_index": key[1], "reference": key[2], "ink_pieces": key[3], "holes": key[4],
                       "source_part_coverage": source.coverage, "target_part_coverage": destination.coverage,
                       **{f"{mode}_mean": value["symmetric_mean"] for mode, value in values.items()},
                       "affine_p95": values["affine"]["p95"], "warp_p95": values["warp"]["p95"]}
                pairs.append(row)
                case_data.append((row, source, destination, paths))
    csv_write(output / "within_font_assignment.csv", assignment_rows)
    csv_write(output / "within_font_metrics.csv", pairs)
    ranked = sorted(case_data, key=lambda item: item[0]["affine_mean"] - item[0]["warp_mean"], reverse=True)
    # Preserve concrete success and control pairs, with their reconstructed silhouettes scored too.
    chosen = ranked[:22]
    for reference in sorted({item[0]["reference"] for item in ranked}):
        family = [item for item in ranked if item[0]["reference"] == reference]
        chosen.extend([family[0], min(family, key=lambda item: item[0]["affine_mean"])])
    seen = set()
    best_cases = []
    for row, source, destination, paths in chosen:
        key = (row["source"], row["target"], row["reference"], row["part_index"])
        if key in seen:
            continue
        seen.add(key)
        grid_size = destination.mask.shape[0]
        ious = {f"{mode}_outline_iou": compare_masks(destination.mask, rebuild_mask(path_sets, grid_size))["iou"]
                for mode, path_sets in paths.items()}
        best_cases.append({**row, **ious, "source_paths": source.paths, "target_paths": destination.paths,
                           "affine_paths": paths["affine"], "warp_paths": paths["warp"]})
    json_write(output / "within_font_cases.json", native(best_cases))
    json_write(output / "part_library.json", native({"format": "wadalab-observed-part-v1", "parts": templates}))
    print("Within-font pairs", len(pairs), "families", Counter(row["reference"] for row in pairs), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    check(parser.parse_args().output)
