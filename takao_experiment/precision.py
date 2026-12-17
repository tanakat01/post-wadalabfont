"""Refine medial radii using distance to the actual vector contours."""

import argparse
import csv
import json
from pathlib import Path

import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree

from .compact import graph_from_disk
from .geometry import VIEW_MIN, VIEW_SIDE, MedialGraph, compare_masks, rasterize, rebuild_mask, sample_path, simplify
from .run import csv_write, json_write, native


class BoundaryDistance:
    def __init__(self, contours, step=3.5):
        segments = []
        for contour in contours:
            closed = np.vstack((contour, contour[0]))
            for start, end in zip(closed[:-1], closed[1:], strict=True):
                length = float(np.linalg.norm(end - start))
                if length <= 1e-6:
                    continue
                small = np.linspace(start, end, int(np.ceil(length / step)) + 1)
                segments.extend(zip(small[:-1], small[1:], strict=True))
        vertices = np.array(segments)
        self.starts = vertices[:, 0]
        self.vectors = vertices[:, 1] - self.starts
        self.squared = np.einsum("ij,ij->i", self.vectors, self.vectors)
        self.index = cKDTree(vertices.mean(axis=1))
        self.max_half_span = float(np.sqrt(self.squared.max()) / 2)

    def segment_distances(self, points, indices):
        delta = points[:, None, :] - self.starts[indices]
        projection = np.sum(delta * self.vectors[indices], axis=-1) / self.squared[indices]
        foot = self.vectors[indices] * np.clip(projection, 0., 1.)[:, :, None]
        return np.linalg.norm(delta - foot, axis=-1)

    def distance(self, points):
        count = min(16, len(self.starts))
        if count == 1:
            return self.segment_distances(points, np.zeros((len(points), 1), dtype=int))[:, 0]
        midpoint_distance, indices = self.index.query(points, k=count)
        best = self.segment_distances(points, indices).min(axis=1)
        if count < len(self.starts):
            for i in np.flatnonzero(midpoint_distance[:, -1] - self.max_half_span < best):
                # A segment whose midpoint lies farther away cannot beat this bound.
                candidates = self.index.query_ball_point(points[i], best[i] + self.max_half_span + 1e-8)
                best[i] = self.segment_distances(points[i:i + 1], np.array(candidates)[None, :]).min()
        return best


def refine(graph, contours, outline_mask, analysis_grid):
    distance = BoundaryDistance(contours)
    pitch = VIEW_SIDE / analysis_grid
    test_pitch = VIEW_SIDE / outline_mask.shape[0]

    def adjusted_path(xy):
        radii = distance.distance(xy)
        pixel = np.floor((xy - VIEW_MIN) / test_pitch).astype(int)
        pixel = np.clip(pixel, 0, outline_mask.shape[0] - 1)
        inside = outline_mask[pixel[:, 1], pixel[:, 0]]
        # The medial path remains as measured. This cap prevents a straying interpolant from gaining ink.
        radii[~inside] = min(0.20, test_pitch * 0.25)
        return np.column_stack((xy, radii))

    nodes = adjusted_path(graph.nodes[:, :2])
    paths = []
    for path in graph.paths:
        xy = sample_path(path[:, :2], pitch * 0.55)
        paths.append(simplify(adjusted_path(xy), pitch * 0.23))
    return MedialGraph(nodes, graph.degrees, graph.edges, paths)


def topology_areas(mask):
    foreground, _ = ndimage.label(mask, structure=np.ones((3, 3)))
    background, _ = ndimage.label(~np.pad(mask, 1))
    return sorted(np.bincount(foreground.ravel())[1:]), sorted(np.bincount(background.ravel())[2:])


def study(output, characters, evaluation_size=1120):
    meta = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    with (output / "glyph_metrics.csv").open(encoding="utf-8") as handle:
        records = [r for r in csv.DictReader(handle) if characters is None or r["character"] in characters]
    checked = []
    skeletons = []
    topology_notes = []
    for row in records:
        record = json.loads((output / row["file"]).read_text(encoding="utf-8"))
        contours = [np.asarray(path) for path in record["artwork"]["reference_contours"]]
        expected = rasterize(contours, evaluation_size)
        baseline = graph_from_disk(record["artwork"]["skeleton"])
        improved = refine(baseline, contours, expected, meta["grid_size"])
        serialized = improved.to_json()
        old = compare_masks(expected, rebuild_mask(baseline.drawing_paths, evaluation_size))
        refined_mask = rebuild_mask(improved.drawing_paths, evaluation_size)
        fresh = compare_masks(expected, refined_mask)
        topology_matches = fresh["target_topology"] == fresh["generated_topology"]
        checked.append({"character": row["character"], "baseline_iou": old["iou"], "refined_iou": fresh["iou"],
                        "baseline_miss": old["miss"], "refined_miss": fresh["miss"],
                        "baseline_excess": old["excess"], "refined_excess": fresh["excess"],
                        "baseline_p95": old["boundary_p95"], "refined_p95": fresh["boundary_p95"],
                        "baseline_topology": old["target_topology"] == old["generated_topology"],
                        "refined_topology": topology_matches})
        if not topology_matches:
            original_components, original_holes = topology_areas(expected)
            exported = graph_from_disk(serialized)
            exported_mask = rebuild_mask(exported.drawing_paths, evaluation_size)
            refined_components, refined_holes = topology_areas(exported_mask)
            min_area = round((evaluation_size / VIEW_SIDE) ** 2)
            relevant_original = [sum(area >= min_area for area in count) for count in (original_components, original_holes)]
            relevant_refined = [sum(area >= min_area for area in count) for count in (refined_components, refined_holes)]
            topology_notes.append({"character": row["character"],
                                   "target_component_areas_px": " ".join(map(str, original_components)),
                                   "refined_component_areas_px": " ".join(map(str, refined_components)),
                                   "target_hole_areas_px": " ".join(map(str, original_holes)),
                                   "refined_hole_areas_px": " ".join(map(str, refined_holes)),
                                   "same_over_one_square_unit": relevant_original == relevant_refined})
        skeletons.append({"character": row["character"], "codepoint": row["codepoint"], "skeleton": serialized})
    csv_write(output / "radius_refinement.csv", checked)
    csv_write(output / "topology_differences.csv", topology_notes)
    json_write(output / "radius_refined_skeletons.json", native({"format": "wadalab-vector-radius-v1",
                                                                 "evaluation_grid": evaluation_size, "glyphs": skeletons}))
    print(f"Refined radii of {len(checked)} glyphs via vector-contour distance")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--characters", default="明仁休林校相品晶森器回囚国困圄問閣闕閂尼尾広庇近造辻迂逢祇噌榊葛鬱あア")
    selection.add_argument("--all", action="store_true")
    parser.add_argument("--evaluate-size", type=int, default=1120)
    args = parser.parse_args()
    study(args.output, None if args.all else args.characters, args.evaluate_size)
