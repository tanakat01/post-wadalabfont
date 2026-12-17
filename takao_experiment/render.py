"""Generate an offline glyph comparison viewer and a compact comparison plate."""

import argparse
import csv
from html import escape
import json
from pathlib import Path

import numpy as np

from .geometry import VIEW_MIN, VIEW_SIDE, simplify


RECOMMENDED_CASES = "明品回国問閣閂尼尾広近造辻逢祇榊噌葛鴎鷗鬱あ"
PALETTE = ["#087d75", "#a6435e", "#7054ae", "#a26327", "#315b9b"]


def path_data(paths, closed=False, tolerance=0.57):
    snippets = []
    for coords in paths:
        coords = np.asarray(coords)[:, :2]
        points = simplify(coords, tolerance)
        if len(points) == 1:
            points = np.repeat(points, 2, axis=0)
        fragment = "M" + "L".join(f"{x:.1f} {y:.1f}" for x, y in points)
        snippets.append(fragment + ("Z" if closed else ""))
    return "".join(snippets)


def specimen(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    artwork = data["artwork"]
    medial = [item["samples"] for item in artwork["skeleton"]["edges"]]
    medial += [[item["xyr"]] for item in artwork["skeleton"]["nodes"] if item["degree"] == 0]
    methods = {mode: {"paths": [path_data(part) for part in result["paths"]],
                      "mean": round(result["metrics"]["symmetric_mean"], 3)}
               for mode, result in data.get("fits", {}).items()}
    alternate = data.get("variant_analysis") or data.get("historical_candidate")
    if alternate:
        methods["historical"] = {"paths": [path_data(part) for part in alternate["alternative_affine_paths"]],
                                 "mean": round(alternate["alternative_affine_mean"], 3)}
    scored = data["validation_outline_metrics"]
    return {"character": data["character"], "codepoint": data["codepoint"], "family": data["family"],
            "original": path_data(artwork["reference_contours"], closed=True, tolerance=0.28),
            "restored": path_data(artwork["reconstructed_contours"], closed=True, tolerance=0.38),
            "medial": path_data(medial), "methods": methods, "structure": data.get("structure"),
            "history": data.get("jis_history"), "variant": {key: alternate[key] for key in
                ("alternative_structure", "target_dot_count", "legacy_dots", "choice_by_dot_count") if key in alternate} if alternate else None,
            "iou": round(scored["iou"], 5), "p95": round(scored["boundary_p95"], 3),
            "vector_iou": round(data.get("vector_outline_metrics", scored)["iou"], 5), "file": f"glyphs/{path.name}"}


def comparison_cases(output):
    case_path = output / "within_font_cases.json"
    if not case_path.exists():
        return []
    raw = json.loads(case_path.read_text(encoding="utf-8"))
    return [{"source": item["source"], "target": item["target"], "reference": item["reference"],
             "affine": path_data(item["affine_paths"]), "warp": path_data(item["warp_paths"]),
             "reference_path": path_data(item["target_paths"]),
             "affine_mean": round(item["affine_mean"], 3), "warp_mean": round(item["warp_mean"], 3),
             "affine_iou": item.get("affine_outline_iou"), "warp_iou": item.get("warp_outline_iou")}
            for item in raw]


def static_plate(output, glyphs, comparisons):
    cases = [glyph for character in "品国近閣辻噌" for glyph in glyphs if glyph["character"] == character]
    pair = next((row for row in comparisons if row["source"] == "問" and row["target"] == "閣"), None)
    second_pair = next((row for row in comparisons if row["source"] == "尼" and row["target"] == "尾"), None)
    plates = []
    cell_width = 215

    def panel(drawing, x, y, header, footer):
        return (f'<g transform="translate({x} {y})"><rect width="199" height="210" rx="9" fill="#fff" stroke="#ddded6"/>'
                f'<text x="12" y="23" class="head">{escape(header)}</text>'
                f'<svg x="20" y="30" width="159" height="151" viewBox="{VIEW_MIN} {VIEW_MIN} {VIEW_SIDE} {VIEW_SIDE}">{drawing}</svg>'
                f'<text x="12" y="195" class="caption">{escape(footer)}</text></g>')

    def line(d, color, width, opacity=1):
        return f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{width}" stroke-linejoin="round" stroke-linecap="round" opacity="{opacity}"/>'

    for i, glyph in enumerate(cases):
        alternate = glyph["variant"]
        use_alternate = alternate and (not alternate.get("choice_by_dot_count") or
                                       alternate["choice_by_dot_count"] == alternate["alternative_structure"][1])
        op = "historical" if use_alternate else "warp" if glyph["character"] in "近閣" else "affine"
        method = glyph["methods"].get(op)
        drawing = f'<path d="{glyph["original"]}" fill="#dce4df" fill-rule="nonzero"/>'
        if method:
            drawing += "".join(line(path, PALETTE[j % len(PALETTE)], 5) for j, path in enumerate(method["paths"]))
            suffix = {"historical": "字体候補", "affine": "アフィン", "warp": "内部変形"}[op]
            footer = f'{suffix} · 骨格距離 {method["mean"]:.2f}'
        else:
            drawing += line(glyph["medial"], PALETTE[0], 4)
            footer = f'復元 IoU {100 * glyph["iou"]:.1f}%'
        plates.append(panel(drawing, 24 + (i % 3) * cell_width, 91 + (i // 3) * 224, glyph["character"] + "  " + glyph["codepoint"], footer))
    pair_items = [item for item in (pair, second_pair) if item]
    y = 550
    for item in pair_items:
        y += 40
        title = f'{item["source"]} → {item["target"]} の「{item["reference"]}」'
        plates.append(f'<text x="26" y="{y - 11}" class="head">{escape(title)}</text>')
        base = line(item["reference_path"], "#9daaaa", 6)
        plates.extend([
            panel(base, 24, y, "対象の骨格", "同一書体から抽出した部分"),
            panel(base + line(item["affine"], PALETTE[1], 4), 24 + cell_width, y,
                  "アフィン変換", f'骨格距離 {item["affine_mean"]:.2f}'),
            panel(base + line(item["warp"], PALETTE[0], 4), 24 + 2 * cell_width, y,
                  "部品内部の変形", f'骨格距離 {item["warp_mean"]:.2f}'),
        ])
        y += 210
    height = max(y + 24, 558)
    markup = f'''<svg xmlns="http://www.w3.org/2000/svg" width="677" height="{height}" role="img" viewBox="0 0 677 {height}">
<title>Takao 骨格復元と和田研部品の重ね合わせ</title>
<style>text{{font-family:'Noto Sans CJK JP',sans-serif;fill:#1a2b2a}} .title{{font-size:25px;font-weight:700}} .head{{font-size:13px;font-weight:700}} .caption{{font-size:11px;fill:#44625f}}</style>
<rect width="677" height="{height}" fill="#f1f1eb"/><text x="24" y="43" class="title">Takao の輪郭と再利用した骨格</text>
<text x="25" y="66" class="caption">薄い塗りは Takao 原輪郭、色線は和田研の部品。座標系は 400 単位/em。</text>
{''.join(plates)}</svg>'''
    (output / "comparison.svg").write_text(markup, encoding="utf-8")


def main(output):
    meta = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    with (output / "glyph_metrics.csv").open(encoding="utf-8") as input_file:
        glyphs = [specimen(output / row["file"]) for row in csv.DictReader(input_file)]
    comparisons = comparison_cases(output)
    payload = {"font": meta["font_name"], "version": meta["font_version"], "glyphs": glyphs, "comparisons": comparisons,
               "featured": [character for character in RECOMMENDED_CASES if any(g["character"] == character for g in glyphs)],
               "resources": [filename for filename in ["glyph_metrics.csv", "variant_metrics.csv", "historical_candidates.csv",
                              "jis_literal_component_check.csv", "jis_separate_code_fits.csv", "jis_selected_structures.json", "within_font_metrics.csv",
                              "deformation_rules.json", "part_library.json", "compact_skeletons.json", "radius_refined_skeletons.json"]
                             if (output / filename).exists()]}
    template = Path(__file__).with_name("viewer.html").read_text(encoding="utf-8")
    injected = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    (output / "index.html").write_text(template.replace("__STUDY_DATA__", injected), encoding="utf-8")
    static_plate(output, glyphs, comparisons)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    main(parser.parse_args().output)
