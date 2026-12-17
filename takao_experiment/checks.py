"""Compare sampling resolutions and test cross-typeface transfer without fitting target outlines."""

import argparse
import csv
import json
from pathlib import Path

from . import fit, rules
from .run import csv_write


def digitized_metrics(output):
    with (output / "glyph_metrics.csv").open(encoding="utf-8") as source:
        return {row["character"]: row for row in csv.DictReader(source)}


def resolution(primary, finer):
    source = digitized_metrics(primary)
    fine = digitized_metrics(finer)
    combined = []
    for char, test in fine.items():
        if char not in source:
            continue
        base = source[char]
        row = {"character": char, "codepoint": base["codepoint"], "placement_study_eligible": base["placement_study_eligible"],
               **{f"{label}_{metric}": entry[metric] for label, entry in (("main", base), ("fine", test))
                  for metric in ("vector_iou", "validation_boundary_p95", "scale_mean", "affine_mean", "warp_mean")}}
        combined.append(row)
    csv_write(primary / "resolution_check.csv", combined)
    print(f"Compared extraction grids for {len(combined)} glyphs")


def transfer(training_rules, target, output):
    coefficients = json.loads(training_rules.read_text(encoding="utf-8"))
    records = digitized_metrics(target)
    rows = []
    for character, row in records.items():
        if row["placement_study_eligible"] != "True":
            continue
        stored = json.loads((target / row["file"]).read_text(encoding="utf-8"))
        parts = fit.prepare(rules.legacy_from_result(stored), rules.DESIGN_BOX)
        op = stored["structure"][0]
        models, base, affine, warped, roles = rules.predict_parts(
            parts, op, coefficients["rules"], set(coefficients["warp_roles_candidate"]))
        target_points = rules.recast_target(stored)
        rows.append({"character": character, "codepoint": row["codepoint"], "family": row["family"],
                     "known_roles": sum(role is not None for role in roles),
                     **{label: fit.score_fit(models, placement, target_points)["symmetric_mean"]
                        for label, placement in (("design_box", base), ("mincho_affine", affine), ("mincho_selective", warped))},
                     "target_specific_affine": float(row["affine_mean"]), "target_specific_warp": float(row["warp_mean"])})
    csv_write(output, rows)
    print(f"Applied the source typeface's placement rules to {len(rows)} structurally eligible target glyphs")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="mode", required=True)
    sampling = commands.add_parser("resolution")
    sampling.add_argument("primary", type=Path)
    sampling.add_argument("finer", type=Path)
    style = commands.add_parser("transfer")
    style.add_argument("training_rules", type=Path)
    style.add_argument("target", type=Path)
    style.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.mode == "resolution":
        resolution(args.primary, args.finer)
    else:
        transfer(args.training_rules, args.target, args.output)
