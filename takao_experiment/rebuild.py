"""Generate an SVG outline from saved medial samples, without reading a font."""

import argparse
import json
from pathlib import Path

from .compact import graph_from_disk
from .geometry import VIEW_MIN, VIEW_SIDE, mask_contours, rebuild_mask


def closed_path(contours):
    return " ".join("M" + "L".join(f"{x:.3f} {y:.3f}" for x, y in contour) + "Z" for contour in contours)


def write_svg(source, output, size, character=None):
    data = json.loads(source.read_text(encoding="utf-8"))
    if "artwork" in data:
        encoded = data["artwork"]["skeleton"]
    elif "glyphs" in data and isinstance(data["glyphs"], list):
        match = next((entry for entry in data["glyphs"] if entry["character"] == character), None)
        if not match:
            raise ValueError("Choose an available character with --character for a multi-glyph skeleton file")
        encoded = match["skeleton"]
    else:
        raise ValueError("Unsupported skeleton document")
    graph = graph_from_disk(encoded)
    if not len(graph.nodes):
        raise ValueError("The saved skeleton contains no nodes")
    mask = rebuild_mask(graph.drawing_paths, size)
    contours = mask_contours(mask, tolerance=0.4)
    path = closed_path(contours)
    output.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" width="448" height="448" '
                      f'viewBox="{VIEW_MIN} {VIEW_MIN} {VIEW_SIDE} {VIEW_SIDE}">\n'
                      f'<path fill-rule="evenodd" d="{path}"/>\n</svg>\n', encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--size", type=int, default=896)
    parser.add_argument("--character", help="Choose one glyph from a precision-study skeleton file")
    args = parser.parse_args()
    if args.size < 224:
        parser.error("--size must be at least 224")
    write_svg(args.source, args.output, args.size, args.character)
