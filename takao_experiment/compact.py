"""Prune low-support medial branches while protecting the outline's topology."""

import argparse
import csv
import json
from pathlib import Path

import numpy as np

from .geometry import MedialGraph, compare_masks, rasterize, rebuild_mask, topology
from .run import csv_write, json_write, native


def graph_from_disk(data):
    return MedialGraph(np.array([node["xyr"] for node in data["nodes"]]),
                       [node["degree"] for node in data["nodes"]],
                       [edge["nodes"] for edge in data["edges"]],
                       [np.array(edge["samples"]) for edge in data["edges"]])


def retain(graph, active):
    existing = set(node for keep, edge in zip(active, graph.edges, strict=True) if keep for node in edge)
    existing.update(i for i, degree in enumerate(graph.degrees) if degree == 0)
    kept = sorted(existing)
    used = {node: index for index, node in enumerate(kept)}
    edges = [tuple(used[node] for node in edge) for keep, edge in zip(active, graph.edges, strict=True) if keep]
    degrees = [0] * len(kept)
    for edge in edges:
        for end in edge:
            degrees[end] += 1
    return MedialGraph(graph.nodes[kept], degrees, edges,
                       [path for keep, path in zip(active, graph.paths, strict=True) if keep])


def compact_graph(graph, target_mask, ink_budget):
    shape = target_mask.shape
    assert shape[0] == shape[1]
    radius_grid = shape[0]
    target = target_mask.ravel()
    indices = [np.flatnonzero(rebuild_mask([path], radius_grid)) for path in graph.paths]
    counts = np.zeros(target.size, dtype=np.int16)
    for support in indices:
        counts[support] += 1
    for index, degree in enumerate(graph.degrees):
        if degree == 0:
            support = np.flatnonzero(rebuild_mask([graph.nodes[index:index + 1]], radius_grid))
            counts[support] += 1
    required = topology(counts.reshape(shape) > 0)
    budget = int(np.count_nonzero(target) * ink_budget)
    lengths = [float(np.linalg.norm(np.diff(path[:, :2], axis=0), axis=1).sum()) for path in graph.paths]
    degree = graph.degrees.copy()
    active = [True] * len(graph.paths)
    total_loss = 0
    while True:
        candidates = []
        for i, ((a, b), length, support) in enumerate(zip(graph.edges, lengths, indices, strict=True)):
            if not active[i] or a == b or min(degree[a], degree[b]) != 1 or max(degree[a], degree[b]) < 2:
                continue
            base = b if degree[a] == 1 else a
            if length > min(50, max(13., graph.nodes[base, 2] * 2.45)):
                continue
            ink_loss = int(np.count_nonzero((counts[support] == 1) & target[support]))
            if total_loss + ink_loss <= budget:
                candidates.append((ink_loss / max(length, 1), ink_loss, i))
        removed = False
        for _, lost, i in sorted(candidates):
            support = indices[i]
            counts[support] -= 1
            if topology(counts.reshape(shape) > 0) == required:
                total_loss += lost
                active[i] = False
                for node in graph.edges[i]:
                    degree[node] -= 1
                removed = True
                break
            counts[support] += 1
        if not removed:
            return retain(graph, active), total_loss


def walk_candidates(graph):
    """Connect near-opposite incident edges through junctions, without assigning stroke order."""
    ends = [[] for _ in graph.nodes]
    directions = {}
    for index, ((first, last), path) in enumerate(zip(graph.edges, graph.paths, strict=True)):
        for side, node, oriented in ((0, first, path), (1, last, path[::-1])):
            half = index, side
            ends[node].append(half)
            delta = oriented[:, :2] - oriented[0, :2]
            norm = np.linalg.norm(delta, axis=1)
            viable = np.flatnonzero(norm >= 4.)
            index_of_tangent = viable[0] if len(viable) else int(np.argmax(norm))
            directions[half] = delta[index_of_tangent] / max(norm[index_of_tangent], 1e-6)

    pair = {}
    for incident in ends:
        straightness = sorted((float(directions[a] @ directions[b]), a, b)
                              for i, a in enumerate(incident) for b in incident[i + 1:])
        for dot, a, b in straightness:
            if dot < -0.70 and a not in pair and b not in pair:
                pair[a], pair[b] = b, a
    walked = set()
    candidates = []
    open_ends = [half for half in sorted(directions) if half not in pair]
    for initial in open_ends + sorted(directions):
        path = []
        current = initial
        while current is not None and current[0] not in walked:
            index, side = current
            walked.add(index)
            path.append({"edge": index, "reverse": bool(side)})
            current = pair.get((index, 1 - side))
        if path:
            candidates.append({"chain": path, "closed": current == initial})
    return candidates


def main(output, characters, budgets):
    metadata = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    with (output / "glyph_metrics.csv").open(encoding="utf-8") as handle:
        rows = [row for row in csv.DictReader(handle) if row["character"] in characters]
    metrics = []
    artifacts = {}
    for row in rows:
        character = row["character"]
        record = json.loads((output / row["file"]).read_text(encoding="utf-8"))
        reference = [np.array(path) for path in record["artwork"]["reference_contours"]]
        graph = graph_from_disk(record["artwork"]["skeleton"])
        budget_grid = metadata["grid_size"]
        validation_grid = metadata.get("validation_grid_size", 896)
        truth_sample = rasterize(reference, budget_grid)
        truth_validation = rasterize(reference, validation_grid)
        for budget in budgets:
            reduced, loss = compact_graph(graph, truth_sample, budget)
            restored = rebuild_mask(reduced.drawing_paths, validation_grid)
            score = compare_masks(truth_validation, restored)
            walks = walk_candidates(reduced)
            metrics.append({"character": character, "budget": budget, "edges_before": len(graph.paths),
                            "edges_after": len(reduced.paths), "point_samples_before": sum(map(len, graph.paths)),
                            "point_samples_after": sum(map(len, reduced.paths)), "fit_walks": len(walks),
                            "native_ink_loss": loss / np.count_nonzero(truth_sample), "vector_sample_iou": score["iou"],
                            "boundary_p95": score["boundary_p95"], "topology_match": score["target_topology"] == score["generated_topology"]})
            artifacts.setdefault(character, []).append({"budget": budget, "skeleton": reduced.to_json(), "continuations": walks})
    csv_write(output / "compact_metrics.csv", metrics)
    json_write(output / "compact_skeletons.json", native({"format": "wadalab-compact-medial-v1", "glyphs": artifacts}))
    print(f"Pruned {len(rows)} glyph graphs at {len(budgets)} budgets")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--characters", default="亜明仁休林校相品晶森器国囚回圄問閣闕広庇尾尼近道辻逢鬱あア一")
    parser.add_argument("--budgets", type=float, nargs="+", default=(0.005, 0.015))
    args = parser.parse_args()
    main(args.output, args.characters, args.budgets)
