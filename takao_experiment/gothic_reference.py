"""Extract and verify a medial graph for each encoded Takao Gothic glyph."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import gzip
import json
from pathlib import Path

from fontTools.ttLib import TTFont
import numpy as np
from PIL import Image, ImageDraw

from .geometry import VIEW_MIN, VIEW_SIDE, extract_medial, sample_path
from .kanji_complete import sha_file
from .mincho_fit import iou
from .mincho_outline import Curves, Outline, important_topology
from .run import csv_write, json_write


REFERENCE_GRID = 224
VERIFY_GRID = 256
REFERENCE_FONT = None


def disk_mask(paths, size, supersample=2):
    resolution = size * supersample
    pitch = VIEW_SIDE / resolution
    mask = Image.new("1", (resolution, resolution))
    draw = ImageDraw.Draw(mask)
    for path in paths:
        for x, y, radius in sample_path(path, VIEW_SIDE / size * .62):
            cx, cy = (x-VIEW_MIN)/pitch-.5, (y-VIEW_MIN)/pitch-.5
            radius = max(.5, radius/pitch)
            draw.ellipse((round(cx-radius), round(cy-radius), round(cx+radius), round(cy+radius)), fill=1)
    data = np.asarray(mask).reshape(size,supersample,size,supersample)
    return data.sum(axis=(1,3)) >= (supersample**2 / 2)


def paths_from_graph(graph):
    if graph is None:
        return []
    return [np.array(edge["samples"],dtype=float) for edge in graph["edges"]] + [
        np.array([node["xyr"]],dtype=float) for node in graph["nodes"] if node["degree"] == 0]


def work_frame(original, grid=REFERENCE_GRID):
    outline = original
    corners = original.pixel_space(original.points, grid)
    low, high = corners.min(axis=0), corners.max(axis=0)
    transform = None
    if min(low)<2 or max(high)>grid-3:
        gain = min(1., (grid-12) / max(high-low))
        # Use a uniform work-frame transform and restore the source origin.
        coords = original.points.copy()
        shift = np.array([200.,200.]) - gain * (
            np.array([(coords[:,0].min()+coords[:,0].max())/2,
                      original.ascent-(coords[:,1].min()+coords[:,1].max())/2]) * original.scale)
        coords[:,0] = coords[:,0]*gain+shift[0]/original.scale
        coords[:,1] = original.ascent-(original.ascent-coords[:,1])*gain-shift[1]/original.scale
        outline = Outline(coords,original.ends,original.flags,original.ascent,original.scale)
        transform = (gain, shift)
    return outline, transform


def glyph_reference(font, name, grid=REFERENCE_GRID):
    original = Outline.from_font(font,name)
    if len(original.points) == 0:
        return None, None, [], None
    outline, transform = work_frame(original, grid)
    curves = Curves(outline)
    target = curves.raster(outline.points,grid)
    if not target.any():
        return None, None, [], None
    graph = extract_medial(target)
    paths = graph.drawing_paths
    check = curves.raster(outline.points,VERIFY_GRID)
    rendered = disk_mask(paths,VERIFY_GRID)
    score = {"iou":iou(check,rendered),"topology_match":important_topology(check)==important_topology(rendered)}
    if transform is not None:
        gain, shift = transform
        graph.nodes[:,:2] = (graph.nodes[:,:2]-shift)/gain
        graph.nodes[:,2] /= gain
        for path in graph.paths:
            path[:,:2] = (path[:,:2]-shift)/gain
            path[:,2] /= gain
    return graph.to_json(), score, paths, transform


def init_reference(font):
    global REFERENCE_FONT
    REFERENCE_FONT = TTFont(font,recalcTimestamp=False)


def extract_one(item):
    name, codes = item
    graph, score, _, transform = glyph_reference(REFERENCE_FONT,name)
    return {"glyph":name,"characters":[chr(code) for code in codes],"codepoints":codes,
            "graph":graph,"verification":score,"dynamic_frame":transform is not None}


def generate_reference(font_path, output, jobs):
    font = TTFont(font_path)
    grouped = {}
    for cp,name in sorted(font.getBestCmap().items()):
        grouped.setdefault(name,[]).append(cp)
    font.close()
    output.mkdir(parents=True,exist_ok=True)
    rows = []
    final = output/"reference_skeletons.jsonl.gz"
    pending = final.with_name(final.name+".tmp")
    with pending.open("wb") as raw, gzip.GzipFile(fileobj=raw,mode="wb",mtime=0) as stream:
        with ProcessPoolExecutor(max(1,jobs),initializer=init_reference,initargs=(font_path,)) as executor:
            for index, result in enumerate(executor.map(extract_one,grouped.items(),chunksize=5),1):
                stream.write((json.dumps(result,ensure_ascii=False,separators=(",",":"))+"\n").encode())
                graph, score = result["graph"],result["verification"]
                for cp in result["codepoints"]:
                    rows.append({"character":chr(cp),"codepoint":f"U+{cp:04X}","glyph":result["glyph"],
                                 "nodes":len(graph["nodes"]) if graph else 0,"edges":len(graph["edges"]) if graph else 0,
                                 "dynamic_frame":result["dynamic_frame"],"iou":score["iou"] if score else None,
                                 "topology_match":score["topology_match"] if score else None})
                if index % 1000 == 0:
                    print(f"Extracted {index}/{len(grouped)} Takao Gothic glyphs",flush=True)
    pending.replace(final)
    rows.sort(key=lambda row:ord(row["character"]))
    csv_write(output/"reference_metrics.csv",rows)
    match = [row["iou"] for row in rows if row["iou"] is not None]
    summary = {"font_sha256":sha_file(font_path),"cmap_size":len(rows),"unique_glyphs":len(grouped),
               "with_ink":len(match),"empty":len(rows)-len(match),"sampling_grid":REFERENCE_GRID,
               "verification_grid":VERIFY_GRID,"coordinate_system":"400 units/em, x right and y down",
               "raster_iou_median":float(np.median(match)),"raster_iou_p05":float(np.quantile(match,.05)),
               "topology_match":sum(bool(row["topology_match"]) for row in rows)}
    json_write(output/"reference_manifest.json",summary)
    print(summary,flush=True)


def read_references(directory):
    with gzip.open(directory/"reference_skeletons.jsonl.gz","rt",encoding="utf-8") as stream:
        yield from map(json.loads,stream)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--font",type=Path,required=True)
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--jobs",type=int,default=20)
    args = parser.parse_args()
    generate_reference(args.font,args.out,args.jobs)
