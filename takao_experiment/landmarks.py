"""Test a monotone band deformation for parts with repeated horizontal levels."""

import argparse
from collections import defaultdict
import csv
import json
from pathlib import Path

import numpy as np
from scipy.linalg import lstsq

from . import fit, rules
from .run import csv_write, json_write, native
from .within_font import assign_complete_shapes


def rail_levels(paths):
    points = np.concatenate(paths)
    low, high = points.min(axis=0), points.max(axis=0)
    span_x, span_y = high - low
    if min(span_x, span_y) < 90:
        return None
    samples = [fit.path_samples(path, 2.) for path in paths]
    p = np.concatenate([s[0] for s in samples])
    directions = np.concatenate([s[1] for s in samples])
    x, y = ((p - low) / (high - low)).T
    horizontal = (directions[:, 0] > 0.90) & (y < 0.47)
    tracks = []
    for start, end in ((0.12, 0.37), (0.63, 0.88)):
        ordered_y = np.sort(p[horizontal & (x > start) & (x < end), 1])
        separated = np.split(ordered_y, np.flatnonzero(np.diff(ordered_y) > max(4., span_y * 0.021)) + 1)
        tracks.append([float(np.median(cluster)) for cluster in separated if len(cluster) >= max(5, span_x / 40)])
    levels = []
    for left in tracks[0]:
        if not tracks[1]:
            break
        right = min(tracks[1], key=lambda y: abs(left - y))
        if abs(left - right) < max(9, 0.028 * span_y):
            level = (left + right) / 2
            if not levels or level - levels[-1] >= 0.067 * span_y:
                levels.append(level)
    return (low, high, levels) if len(levels) >= 2 else None


def pattern(operation, rails):
    if operation == "kamae" and len(rails) == 3:
        return "paired_upper_panels"
    if operation == "tare" and len(rails) == 2:
        return "two_rail_canopy"
    return None


def context_features(inner, frame):
    lo, hi, levels = frame
    unit = hi - lo
    inside = (np.concatenate([fit.path_samples(path, 4.)[0] for paths in inner for path in paths]) - lo) / unit
    x, y = inside.T
    overlap = y[(x < 0.40) | (x > 0.60)]
    support = float(len(overlap) / len(y))
    occupied_top = float(np.percentile(overlap, 8)) if len(overlap) >= 4 else float(np.percentile(y, 8))
    return np.array([1., float(np.percentile(y, 8)) - 0.32, occupied_top - 0.37,
                     float(np.ptp(x)) - 0.62, support - 0.4])


def bend_rails(paths, frame, target_ratio):
    low, high, levels = frame
    y_top, y_rail, y_bottom = levels[0], levels[-1], high[1]
    target = float(np.clip(low[1] + target_ratio * (high[1] - low[1]),
                           max(y_rail - 39, y_top + (y_rail - y_top) * 0.65),
                           min(y_rail + 30, y_bottom - (y_bottom - y_rail) * 0.65)))
    warped = []
    for path in paths:
        copy = path.copy()
        y = path[:, 1]
        in_zone = (y >= y_top) & (y <= y_bottom)
        copy[in_zone, 1] = np.interp(y[in_zone], [y_top, y_rail, y_bottom], [y_top, target, y_bottom])
        warped.append(copy)
    return warped, target


def apply_learned_bands(parts, operation, learned, context_parts=None):
    frame = rail_levels(parts[0])
    if not frame:
        return parts, None
    shape = pattern(operation, frame[2])
    if shape not in learned:
        return parts, None
    context = context_parts if context_parts is not None else parts
    context_frame = rail_levels(context[0])
    if not context_frame or pattern(operation, context_frame[2]) != shape:
        return parts, None
    ratio = context_features(context[1:], context_frame) @ np.array(learned[shape]["coefficients"])
    warped, _ = bend_rails(parts[0], frame, ratio)
    return [warped, *parts[1:]], shape


def measure(output):
    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    examples = []
    with (output / "glyph_metrics.csv").open(encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            if row["operation"] not in {"kamae", "tare"}:
                continue
            glyph = json.loads((output / row["file"]).read_text(encoding="utf-8"))
            parts, _, _ = assign_complete_shapes(glyph, manifest["grid_size"])
            outer = next((part for part in parts if part.index == 0), None)
            if not outer:
                continue
            outer_paths = [path[:, :2] for path in outer.paths]
            expected = rail_levels(outer_paths)
            if not expected or not (shape := pattern(row["operation"], expected[2])):
                continue
            legacy = rules.legacy_from_result(glyph)
            candidates = fit.prepare(legacy, rules.DESIGN_BOX)
            initial = [fit.linear_model(part, "scale") for part in candidates]
            prior = fit.transformed_paths(*map(list, zip(*initial)))
            placed = rail_levels(prior[0])
            if not placed or pattern(row["operation"], placed[2]) != shape:
                continue
            features = context_features(prior[1:], placed)
            low, high, levels = expected
            desired = (levels[-1] - low[1]) / (high[1] - low[1])
            examples.append({"shape": shape, "ref": outer.reference, "glyph": glyph, "features": features,
                             "desired": desired, "source_frame": placed, "expected_frame": expected,
                             "paths": prior, "outer_paths": outer_paths})
    return examples


def regress(examples):
    group = defaultdict(list)
    for item in examples:
        group[item["shape"]].append(item)
    learned = {}
    for shape, rows in group.items():
        if len(rows) < 8:
            continue
        x = np.stack([row["features"] for row in rows])
        y = np.array([row["desired"] for row in rows])
        prior = np.array([0.35, 0, 0, 0, 0])
        penalty = np.diag([0.32, 0.60, 0.55, 0.55, 0.55])
        coeff = lstsq(np.vstack((x, penalty)), np.r_[y, penalty @ prior], lapack_driver="gelsy")[0]
        learned[shape] = {"coefficients": coeff, "glyphs": len(rows)}
    return learned


def align_frame_only(outer, source_frame, target_frame):
    """Normalize shared exterior bounds to isolate internal contour proportions in the evaluation."""
    source_lo, source_hi, _ = source_frame
    target_lo, target_hi, _ = target_frame
    gain = (target_hi - target_lo) / (source_hi - source_lo)
    return [(path - source_lo) * gain + target_lo for path in outer]


def study(output):
    examples = measure(output)
    folds = {fold: regress([e for e in examples if rules.fold_of(e["glyph"]["character"]) != fold])
             for fold in range(rules.FOLDS)}
    _, all_observations = rules.load_data(output)
    shared_folds = {fold: rules.learn([observation for observation in all_observations
                                      if rules.fold_of(observation.character) != fold])
                    for fold in range(rules.FOLDS)}
    rows = []
    specimens = []
    for item in examples:
        character = item["glyph"]["character"]
        fold = rules.fold_of(character)
        model = folds[fold].get(item["shape"])
        if not model:
            continue
        predicted = float(item["features"] @ model["coefficients"])
        paths = item["paths"]
        changed, rail = bend_rails(paths[0], item["source_frame"], predicted)
        lo, hi, levels = item["source_frame"]
        base_ratio = (levels[-1] - lo[1]) / (hi[1] - lo[1])
        changed_ratio = (rail - lo[1]) / (hi[1] - lo[1])
        variation = item["expected_frame"][1][1] - item["expected_frame"][0][1]
        target = rules.recast_target(item["glyph"])
        part_target = np.concatenate([fit.path_samples(path, 3.)[0] for path in item["outer_paths"]])
        whole_base = fit.symmetric_score(np.concatenate([p for part in paths for p in part]), target)["symmetric_mean"]
        whole_pred = fit.symmetric_score(np.concatenate(changed + [p for part in paths[1:] for p in part]), target)["symmetric_mean"]
        operation = item["glyph"]["structure"][0]
        candidates = fit.prepare(rules.legacy_from_result(item["glyph"]), rules.DESIGN_BOX)
        linears, initial, affine, _, _ = rules.predict_parts(candidates, operation, shared_folds[fold], set())
        shared_base = fit.transformed_paths(linears, initial)
        shared = fit.transformed_paths(linears, affine)
        total, used = apply_learned_bands(shared, operation, folds[fold], shared_base)
        shared_mean = fit.symmetric_score(np.concatenate([p for part in shared for p in part]), target)["symmetric_mean"]
        total_mean = fit.symmetric_score(np.concatenate([p for part in total for p in part]), target)["symmetric_mean"]
        a = align_frame_only(paths[0], item["source_frame"], item["expected_frame"])
        b = align_frame_only(changed, item["source_frame"], item["expected_frame"])
        row = {"character": character, "pattern": item["shape"], "reference": item["ref"],
               "target_ratio": item["desired"], "base_ratio": base_ratio, "adjusted_ratio": changed_ratio,
               "baseline_y_error": abs(item["desired"] - base_ratio) * variation,
               "adjusted_y_error": abs(item["desired"] - changed_ratio) * variation,
               "blind_whole_baseline_mean": whole_base, "blind_whole_adjusted_mean": whole_pred,
               "shared_affine_whole_mean": shared_mean, "shared_affine_plus_band_mean": total_mean,
               "band_applied_after_affine": bool(used),
               "aligned_outer_baseline_mean": fit.symmetric_score(np.concatenate(a), part_target)["symmetric_mean"],
               "aligned_outer_adjusted_mean": fit.symmetric_score(np.concatenate(b), part_target)["symmetric_mean"]}
        rows.append(row)
        specimens.append({**row, "target_paths": item["outer_paths"], "affine_paths": a, "warp_paths": b})
    csv_write(output / "landmark_validation.csv", rows)
    json_write(output / "landmark_examples.json", native(specimens))
    json_write(output / "landmark_rules.json", native({"format": "wadalab-band-rules-v1", "rules": regress(examples),
                                                        "features": ["constant", "inner_top", "inner_shoulder_top",
                                                                     "inner_width", "inner_overlap_share"]}))
    print(f"Tested band landmarks in {len(rows)} held-out glyphs of {len(examples)} eligible glyphs")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    study(parser.parse_args().output)
