"""Check fits using axes of historical ink outlines instead of legacy control polylines."""

import argparse
from dataclasses import dataclass
import json
from pathlib import Path

import numpy as np

from . import fit, rules, wada
from .geometry import extract_medial, flatten_bezier, rasterize
from .run import csv_write, json_write, native


@dataclass
class InkPart(wada.LegacyPart):
    centerline_paths: list | None = None

    def centerlines(self):
        return self.centerline_paths


def flatten_ink(contours):
    flattened = []
    for commands in contours:
        if not commands or commands[0][0] != "angle":
            continue
        coords = [np.array([wada.number(v) for v in point[1:3]]) for point in commands]
        points = [coords[0]]
        controls = []
        for command, coordinate in zip(commands[1:], coords[1:], strict=True):
            if command[0] == "bezier":
                controls.append(coordinate)
            elif command[0] == "angle":
                if len(controls) == 2:
                    points.extend(flatten_bezier(np.array([points[-1], *controls, coordinate])))
                elif controls:
                    raise ValueError("Unexpected number of cubic controls in historical outline")
                else:
                    points.append(coordinate)
                controls = []
        if len(controls) == 2:
            points.extend(flatten_bezier(np.array([points[-1], *controls, points[0]])))
        elif controls:
            raise ValueError("Unpaired Bézier controls at the end of a historical outline")
        if len(points) >= 3:
            flattened.append(np.array(points))
    return flattened


def derive_ink_axis(part):
    ink = flatten_ink(part.ink or [])
    if not ink:
        return []
    all_points = np.concatenate(ink)
    lo, hi = all_points.min(axis=0), all_points.max(axis=0)
    gain = min(1., 410. / max(float(np.max(hi - lo)), 1))
    shift = 200. - gain * (lo + hi) / 2
    mask = rasterize([path * gain + shift for path in ink], 448)
    if not mask.any():
        return []
    graph = extract_medial(mask)
    axes = []
    for edge, path in zip(graph.edges, graph.paths, strict=True):
        coords = (path[:, :2] - shift) / gain
        length = np.linalg.norm(np.diff(coords, axis=0), axis=1).sum()
        terminal = any(graph.degrees[node] == 1 for node in edge)
        if length >= max(8., path[:, 2].max() * 1.25) or not terminal:
            axes.append(("ink-medial-edge", coords))
    return axes


def study(output, repo, characters):
    glyphs, _ = wada.extract(repo, characters, with_ink=True)
    rows = []
    cases = []
    for character, glyph in glyphs.items():
        if not all(part.ink for part in glyph.parts):
            continue
        path = output / "glyphs" / f"u{ord(character):04x}.json"
        if not path.exists():
            continue
        specimen = json.loads(path.read_text(encoding="utf-8"))
        if "fits" not in specimen:
            continue
        try:
            ink_paths = [derive_ink_axis(part) for part in glyph.parts]
        except ValueError:
            continue
        if not all(ink_paths):
            continue
        alternates = [InkPart(part.expression, part.points, part.elements, part.ink, axis)
                      for part, axis in zip(glyph.parts, ink_paths, strict=True)]
        ink_glyph = wada.LegacyGlyph(glyph.character, glyph.structure, alternates, glyph.placements)
        target = rules.recast_target(specimen)
        parts = fit.prepare(ink_glyph, target)
        orientations = np.zeros_like(target)
        affine = fit.fit_model(parts, target, orientations, "affine")
        internal = fit.fit_model(parts, target, orientations, "warp", affine[1])
        row = {"character": character, "eligible_geometry": specimen.get("placement_study_eligible"),
               "original_points_affine": specimen["fits"]["affine"]["metrics"]["symmetric_mean"],
               "original_points_warp": specimen["fits"]["warp"]["metrics"]["symmetric_mean"],
               "legacy_ink_axis_affine": fit.score_fit(*affine, target)["symmetric_mean"],
               "legacy_ink_axis_warp": fit.score_fit(*internal, target)["symmetric_mean"]}
        rows.append(row)
        cases.append({**row, "affine_paths": fit.transformed_paths(*affine), "warp_paths": fit.transformed_paths(*internal)})
    csv_write(output / "legacy_ink_sensitivity.csv", rows)
    json_write(output / "legacy_ink_sensitivity.json", native(cases))
    print(f"Compared {len(rows)} glyphs from the Python port of the Wada Mincho ink outlines")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--wada", type=Path, required=True)
    parser.add_argument("--characters", default="明仁休林相品晶森器回国困問閣闕尼尾広庇近道造迎")
    args = parser.parse_args()
    study(args.output, args.wada, args.characters)
