"""Learn and test shared placement and deformation rules with glyph-level holdouts."""

import argparse
from collections import defaultdict
import csv
from dataclasses import dataclass
from hashlib import blake2b
import json
from pathlib import Path

import numpy as np
from scipy.linalg import lstsq

from . import fit, jis, wada
from .geometry import MedialGraph
from .run import csv_write, json_write, native


DESIGN_BOX = np.array([[19., 20.], [19., 380.], [381., 20.], [381., 380.]])
FOLDS = 5
POSITION_TERMS = ("center_x", "center_y", "log_span_x", "log_span_y", "shear_x", "shear_y")
WARP_TERMS = ("internal_x", "internal_y", "horizontal_span_by_height", "vertical_span_by_width")
FEATURES = ("constant", "relative_axis_compression", "width_fraction", "height_fraction", "ink_centerline_length")


def role(op, index, count):
    if op in {"yoko", "tate"}:
        if index == 0:
            return f"{op}/first"
        if index == count - 1:
            return f"{op}/last"
        return f"{op}/middle"
    return f"{op}/outer" if index == 0 else f"{op}/inner"


def features(part):
    width, height = part.seed_spans
    sx, sy = part.seed_spans / part.extent
    ratio = np.clip(np.log(sx / sy), -1.8, 1.8) / 1.8
    length = sum(np.linalg.norm(np.diff(points, axis=0), axis=1).sum() for _, points in part.paths)
    return np.array([1., ratio, width / 400 - 0.5, height / 400 - 0.5, np.clip(length / 1400 - 0.5, -0.5, 0.9)])


def fold_of(character):
    return blake2b(character.encode(), digest_size=1).digest()[0] % FOLDS


@dataclass
class Observation:
    character: str
    role: str
    reference: str
    features: np.ndarray
    desired: np.ndarray
    weight: float


def legacy_from_result(data):
    return wada.LegacyGlyph(data["character"], data["structure"],
                            [wada.LegacyPart(item["reference"], np.array(item["control_points"]), item["elements"])
                             for item in data["legacy_parts"]],
                            [np.array(item["legacy_initial_affine"]) for item in data["legacy_parts"]])


def recast_target(data):
    points = data["artwork"]["skeleton"]
    graph = MedialGraph(np.array([item["xyr"] for item in points["nodes"]]),
                        [item["degree"] for item in points["nodes"]], [item["nodes"] for item in points["edges"]],
                        [np.array(item["samples"]) for item in points["edges"]])
    return fit.target_samples(graph, dense=True)[0]


def structural_disagreement(data):
    variant = data.get("variant_analysis")
    return (data.get("jis_history", {}).get("class") in jis.EXCLUDED_CLASSES or
            bool(variant and variant["choice_by_dot_count"] == variant["alternative_structure"][1]))


def load_data(output):
    samples = []
    all_observations = []
    with (output / "glyph_metrics.csv").open(encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            if not row["parts"]:
                continue
            data = json.loads((output / row["file"]).read_text(encoding="utf-8"))
            parts = fit.prepare(legacy_from_result(data), DESIGN_BOX)
            samples.append((data, parts))
            if structural_disagreement(data) or data["fits"]["warp"]["metrics"]["symmetric_mean"] > 12:
                continue
            pos = data["fits"]["affine"]["parameters"]
            morph = data["fits"]["warp"]["parameters"]
            reliable = data["fits"]["warp"]["metrics"]["parts_source_mean"]
            for index, (part, placement, changed, error) in enumerate(zip(parts, pos, morph, reliable, strict=True)):
                if error > 12:
                    continue
                placement = np.asarray(placement)
                changed = np.asarray(changed)
                strain = np.log(np.maximum(placement[2:4], 1.) / part.seed_spans)
                desired = np.r_[(placement[:2] - part.anchor) / 400, strain,
                                placement[4:6] / np.maximum(placement[2:4], 1),
                                changed[6:] / np.tile(np.maximum(changed[2:4], 1), 2)]
                weight = 1 / ((1 + error / 8) * len(parts))
                all_observations.append(Observation(data["character"], role(data["structure"][0], index, len(parts)),
                                                    part.reference, features(part), desired, weight))
    return samples, all_observations


def weighted_rule(observations):
    values = np.array([obs.desired for obs in observations])
    inputs = np.array([obs.features for obs in observations])
    weights = np.array([obs.weight for obs in observations])
    weights /= np.mean(weights)
    # Shrink weakly supported geometric effects towards a role-wide default.
    ridge = np.diag([1., 6., 7., 7., 8.])
    model = np.zeros((inputs.shape[1], values.shape[1]))
    residual_scales = np.array([0.035, 0.035, 0.20, 0.20, 0.15, 0.15, 0.05, 0.05, 0.15, 0.15])
    for _ in range(4):
        error = np.mean(((values - inputs @ model) / residual_scales) ** 2, axis=1)
        robust = np.sqrt(weights / np.sqrt(1 + error))[:, None]
        model = lstsq(np.vstack((inputs * robust, ridge)),
                      np.vstack((values * robust, np.zeros((len(ridge), values.shape[1])))), lapack_driver="gelsy")[0]
    return {"coefficients": model, "glyphs": len({obs.character for obs in observations}),
            "parts": len(observations), "different_components": len({obs.reference for obs in observations})}


def learn(observations):
    buckets = defaultdict(list)
    for observation in observations:
        buckets[observation.role].append(observation)
    return {key: weighted_rule(samples) for key, samples in buckets.items()
            if len({sample.character for sample in samples}) >= 8}


def safe_field(values):
    """Sufficient derivative bounds across the whole [0,1]² part domain."""
    sx, sy, xy, yx, ax, ay, tx, ty = values[2:]
    dx_min = sx - 4 * abs(ax) - 0.75 * abs(tx)
    dy_min = sy - 4 * abs(ay) - 0.75 * abs(ty)
    cross_max = (abs(xy) + abs(tx)) * (abs(yx) + abs(ty))
    return dx_min > 0.30 * sx and dy_min > 0.30 * sy and dx_min * dy_min - cross_max > 0.24 * sx * sy


def predict_parts(parts, op, rules, enabled_warp=None):
    linears = []
    baseline = []
    placed = []
    changed = []
    used = []
    for index, part in enumerate(parts):
        rule_key = role(op, index, len(parts))
        model, seed = fit.linear_model(part, "warp")
        learned = rules.get(rule_key)
        delta = features(part) @ np.asarray(learned["coefficients"]) if learned else np.zeros(10)
        position = seed.copy()
        position[:2] += 400 * delta[:2]
        position[2:4] *= np.exp(delta[2:4])
        position[4:6] = delta[4:6] * position[2:4]
        position = np.clip(position, model.low, model.high)
        while not safe_field(position):
            position[4:6] *= 0.5
        warp = position.copy()
        if enabled_warp is None or rule_key in enabled_warp:
            warp[6:] = delta[6:] * np.tile(position[2:4], 2)
            warp = np.clip(warp, model.low, model.high)
            while not safe_field(warp):
                warp[6:] *= 0.5
        linears.append(model)
        baseline.append(seed)
        placed.append(position)
        changed.append(warp)
        used.append(rule_key if learned else None)
    return linears, baseline, placed, changed, used


def supported_warp_roles(component_rows):
    groups = defaultdict(list)
    for row in component_rows:
        groups[row["role"]].append(row["shared_affine"] - row["shared_warp"])
    return sorted(key for key, deltas in groups.items() if len(deltas) >= 12
                  and np.median(deltas) >= 0.15 and np.mean(np.asarray(deltas) > 0) >= 0.60)


def validate(samples, observations, training_filter=None, nested_selection=False):
    predictions = []
    component_rows = []
    folds = {}
    enabled = {}
    for i in range(FOLDS):
        training = [obs for obs in observations if fold_of(obs.character) != i]
        folds[i] = training if training_filter else learn(training)
        if nested_selection:
            inner_samples = [entry for entry in samples if fold_of(entry[0]["character"]) != i]
            _, held_out_parts = validate(inner_samples, training)
            enabled[i] = set(supported_warp_roles(held_out_parts))
    for data, parts in samples:
        fold = fold_of(data["character"])
        calibrators = folds[fold]
        if training_filter:
            calibrators = learn(training_filter(calibrators, parts))
        models, base, placed, warped, used = predict_parts(parts, data["structure"][0], calibrators)
        target = recast_target(data)
        diagnostics = {name: fit.score_fit(models, vector, target)
                       for name, vector in (("design_box", base), ("shared_affine", placed), ("shared_warp", warped))}
        if nested_selection:
            selective = [warp if key in enabled[fold] else affine for key, warp, affine in zip(used, warped, placed, strict=True)]
            diagnostics["shared_selective"] = fit.score_fit(models, selective, target)
        predictions.append({"character": data["character"], "codepoint": data["codepoint"], "family": data["family"],
                            "fold": fold, "variant_mismatch": structural_disagreement(data),
                            "learned_parts": sum(rule is not None for rule in used),
                            **{key: values["symmetric_mean"] for key, values in diagnostics.items()},
                            "oracle_affine": data["fits"]["affine"]["metrics"]["symmetric_mean"],
                            "oracle_warp": data["fits"]["warp"]["metrics"]["symmetric_mean"]})
        for j, key in enumerate(used):
            if key is not None and not structural_disagreement(data):
                component_rows.append({"character": data["character"], "fold": fold, "role": key, "reference": parts[j].reference,
                                       **{mode: values["parts_source_mean"][j] for mode, values in diagnostics.items()}})
    return predictions, component_rows


def train(output, unseen_components):
    samples, observations = load_data(output)
    if not observations:
        raise ValueError("No sufficiently supported compound observations")
    predictions, component_rows = validate(samples, observations, nested_selection=True)
    csv_write(output / "rule_validation.csv", predictions)
    csv_write(output / "rule_part_validation.csv", component_rows)
    if unseen_components:
        def exclude_known_templates(training, parts):
            references = {part.reference for part in parts}
            return [obs for obs in training if obs.reference not in references]

        unseen, _ = validate(samples, observations, exclude_known_templates)
        csv_write(output / "rule_unseen_parts.csv", unseen)

    candidates = supported_warp_roles(component_rows)
    eligible = [row for row in predictions if not row["variant_mismatch"]]
    end_to_end_gain = float(np.median([row["shared_affine"] for row in eligible]) -
                           np.median([row["shared_selective"] for row in eligible]))
    enabled = candidates if end_to_end_gain >= 0.15 else []
    pack = {"format": "wadalab-shared-deformation-v1", "design_box": DESIGN_BOX,
            "features": FEATURES, "outputs": POSITION_TERMS + WARP_TERMS, "folds": FOLDS,
            "warp_roles_enabled": enabled, "warp_roles_candidate": candidates,
            "nested_end_to_end_gain": end_to_end_gain, "rules": learn(observations),
            "training_observations": len(observations)}
    for record in pack["rules"].values():
        record["coefficients"] = record["coefficients"].round(8).tolist()
    json_write(output / "deformation_rules.json", native(pack))
    print(f"Validated {len(predictions)} held-out glyphs, {len(pack['rules'])} role rules, "
          f"candidate warp roles: {candidates}, default warp roles: {enabled}")


def predict(args):
    pack = json.loads(args.rules.read_text(encoding="utf-8"))
    overrides = json.loads(args.structures.read_text(encoding="utf-8")) if args.structures else None
    band_pack = json.loads(args.landmark_rules.read_text(encoding="utf-8"))["rules"] if args.landmark_rules else {}
    glyphs, excluded = wada.extract(args.wada, args.characters, overrides)
    records = {}
    for character, glyph in glyphs.items():
        parts = fit.prepare(glyph, np.array(pack["design_box"]))
        key = "warp_roles_candidate" if args.candidate_warps else "warp_roles_enabled"
        enabled = None if args.enable_all_warps else set(pack[key])
        models, base, placed, warped, roles = predict_parts(parts, glyph.structure[0], pack["rules"], enabled)
        paths = fit.transformed_paths(models, warped)
        initial_paths = fit.transformed_paths(models, base)
        landmark = None
        if band_pack:
            from .landmarks import apply_learned_bands
            paths, landmark = apply_learned_bands(paths, glyph.structure[0], band_pack, initial_paths)
        records[character] = {"structure": glyph.structure, "applied_roles": roles, "applied_landmark": landmark,
                              "paths": paths,
                              "initial_paths": initial_paths,
                              "shared_affine_paths": fit.transformed_paths(models, placed)}
    json_write(args.out, {"format": "wadalab-composed-centrelines-v1", "glyphs": native(records), "excluded": excluded})
    print(f"Composed {len(records)} glyphs using shared rules; {len(excluded)} excluded")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="mode", required=True)
    training = subparsers.add_parser("train")
    training.add_argument("output", type=Path)
    training.add_argument("--unseen-components", action="store_true")
    prediction = subparsers.add_parser("predict")
    prediction.add_argument("--rules", type=Path, required=True)
    prediction.add_argument("--wada", type=Path, required=True)
    prediction.add_argument("--characters", required=True)
    prediction.add_argument("--structures", type=Path, help="Optional character-to-structure choices, no placement parameters")
    prediction.add_argument("--landmark-rules", type=Path, help="Opt in to the separately evaluated horizontal-band rules")
    prediction.add_argument("--out", type=Path, required=True)
    warps = prediction.add_mutually_exclusive_group()
    warps.add_argument("--candidate-warps", action="store_true", help="Try only roles supported by held-out component geometry")
    warps.add_argument("--enable-all-warps", action="store_true")
    args = parser.parse_args()
    if args.mode == "train":
        train(args.output, args.unseen_components)
    else:
        predict(args)


if __name__ == "__main__":
    main()
