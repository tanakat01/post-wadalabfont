"""Compare a replay with the original experiment's saved results."""

import argparse
import csv
import json
from pathlib import Path
import statistics


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_rows(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return {row["character"]: row for row in csv.DictReader(stream)}


def compare(reference, replay):
    old = read_rows(reference / "glyph_metrics.csv")
    new = read_rows(replay / "glyph_metrics.csv")
    if old.keys() != new.keys():
        raise ValueError(f"Different glyph sets: missing {sorted(old.keys() - new.keys())}, "
                         f"added {sorted(new.keys() - old.keys())}")
    old_meta = load_json(reference / "manifest.json")
    new_meta = load_json(replay / "manifest.json")
    for field in ("font_sha256", "wada_commit", "grid_size", "validation_grid_size"):
        if old_meta[field] != new_meta[field]:
            raise ValueError(f"Different experiment input: {field}")

    counts = {}
    sections = ("artwork", "legacy_parts", "placement_study_eligible", "fits",
                "variant_analysis", "historical_candidate")
    for character, before_row in old.items():
        before = load_json(reference / before_row["file"])
        after = load_json(replay / new[character]["file"])
        for field in sections:
            if field in before or field in after:
                record = counts.setdefault(field, {"compared": 0, "exact": 0})
                record["compared"] += 1
                record["exact"] += before.get(field) == after.get(field)

    metrics = {}
    for field in ("vector_iou", "move_mean", "uniform_mean", "scale_mean", "affine_mean", "warp_mean"):
        matched = [c for c in old if old[c][field] and new[c][field]]
        if not matched:
            continue
        deltas = {c: abs(float(new[c][field]) - float(old[c][field])) for c in matched}
        largest = max(deltas, key=deltas.get)
        metrics[field] = {"compared": len(matched),
                          "old_median": statistics.median(float(old[c][field]) for c in matched),
                          "new_median": statistics.median(float(new[c][field]) for c in matched),
                          "max_abs_delta": deltas[largest], "largest_delta_character": largest}
        eligible = [c for c in matched if old[c]["placement_study_eligible"] == new[c]["placement_study_eligible"] == "True"]
        if eligible:
            metrics[field]["old_eligible_median"] = statistics.median(float(old[c][field]) for c in eligible)
            metrics[field]["new_eligible_median"] = statistics.median(float(new[c][field]) for c in eligible)

    files = {}
    for candidate in sorted(reference.iterdir()):
        if candidate.suffix not in (".csv", ".json") or candidate.name == "manifest.json":
            continue
        counterpart = replay / candidate.name
        files[candidate.name] = {"replayed": counterpart.is_file(),
                                 "byte_exact": counterpart.is_file() and candidate.read_bytes() == counterpart.read_bytes()}
    return {"reference": str(reference), "replay": str(replay), "glyphs": len(old),
            "old_fitted_glyphs": old_meta["compound_fits"], "new_fitted_glyphs": new_meta["compound_fits"],
            "old_eligible_glyphs": old_meta["placement_study_eligible"],
            "new_eligible_glyphs": new_meta["placement_study_eligible"],
            "sections": counts, "metrics": metrics, "files": files}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("replay", type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(args.reference, args.replay), indent=2, ensure_ascii=False))
