"""Verify visible glyph shapes by reading the exported fonts with FreeType."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from fontTools.ttLib import TTFont
import numpy as np
from PIL import ImageFont

from .kanji_inventory import ideographs
from .mincho_outline import WEIGHTS
from .run import csv_write, json_write


PPEM = 192
RASTER_FLOOR = .90
TEXT_PPEM = 36
TEXT_FLOOR = .72
FACES = {}


def open_faces(source, paths, ppem=PPEM):
    global FACES
    FACES = {name:ImageFont.truetype(str(path),ppem) for name,path in {"Takao":source,**paths}.items()}


def bitmap(face, character):
    result, origin = face.getmask2(character,"L",anchor="ls")
    width,height = result.size
    return (np.asarray(result,dtype=np.uint8).reshape(height,width) >= 128),origin


def compare(a, b):
    left,(x,y) = a
    right,(xx,yy) = b
    start_x,start_y = max(x,xx),max(y,yy)
    end_x,end_y = min(x+left.shape[1],xx+right.shape[1]),min(y+left.shape[0],yy+right.shape[0])
    first = int(left.sum())
    second = int(right.sum())
    intersection = 0
    if end_x>start_x and end_y>start_y:
        intersection = np.count_nonzero(left[start_y-y:end_y-y,start_x-x:end_x-x]
                                        & right[start_y-yy:end_y-yy,start_x-xx:end_x-xx])
    union = first+second-intersection
    return float(intersection/union) if union else 1.


def assess(item):
    design, character = item
    drawings = {name:bitmap(face,character) for name,face in FACES.items()}
    area = {name:int(mask.sum()) for name,(mask,_) in drawings.items()}
    measure = {"codepoint":f"U+{ord(character):04X}","character":character,"glyph":design,
               "raster_regular_iou":compare(drawings["Takao"],drawings["Regular"]),
               "takao_area":area["Takao"],"raster_light_area":area["Light"],
               "raster_regular_area":area["Regular"],"raster_semibold_area":area["SemiBold"]}
    return measure


def assess_regular(item):
    name, character = item
    return name,character,compare(bitmap(FACES["Takao"],character),bitmap(FACES["Regular"],character))


def probe_regular(source, candidate, work, jobs, *, ppem=PPEM):
    with ProcessPoolExecutor(max_workers=max(1,jobs),initializer=open_faces,
                             initargs=(source,{"Regular":candidate},ppem)) as executor:
        return list(executor.map(assess_regular,work,chunksize=24))


def run_raster_check(source, paths, jobs, *, ppem=PPEM):
    cmap = TTFont(source).getBestCmap()
    work = [(name,chr(cp)) for cp,name in sorted(cmap.items())]
    with ProcessPoolExecutor(max_workers=max(1,jobs),initializer=open_faces,initargs=(source,paths,ppem)) as executor:
        return list(executor.map(assess,work,chunksize=24))


def statistics(source, rows, *, ppem=PPEM):
    cmap = TTFont(source).getBestCmap()
    kanji = set(ideographs(cmap))
    han = [row for row in rows if row["character"] in kanji]
    nonhan = [row for row in rows if row["character"] not in kanji]
    if any(r["raster_regular_iou"]!=1 or r["raster_light_area"]!=r["takao_area"] or
           r["raster_semibold_area"]!=r["takao_area"] for r in nonhan):
        raise ValueError("FreeType detected a change to a borrowed non-Han glyph")
    samples = np.array([row["raster_regular_iou"] for row in han])
    floor = TEXT_FLOOR if ppem == TEXT_PPEM else RASTER_FLOOR
    offenders = [r for r in han if r["raster_regular_iou"]<floor]
    discrepancies = sum(r["raster_light_area"]>r["raster_regular_area"] or
                        r["raster_regular_area"]>r["raster_semibold_area"] for r in han)
    strict = sum(r["raster_light_area"]<r["raster_regular_area"]<r["raster_semibold_area"] for r in han)
    ratio = {style:float(np.median([r[f"raster_{style}_area"]/r["raster_regular_area"] for r in han
                                   if r["raster_regular_area"]]))
             for style in ("light","semibold")}
    return {"pixels_per_em":ppem,"codepoints":len(rows),"han":len(han),"borrowed_exact":len(nonhan),
            "regular_iou_floor":floor,"regular_iou_median":float(np.median(samples)),
            "regular_iou_p05":float(np.quantile(samples,.05)),"regular_iou_min":float(samples.min()),
            "below_floor":len(offenders),"strict_weight_order":strict,"reversed_weight_order":discrepancies,
            "weight_median_ink_area_ratios":ratio}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--font",type=Path,required=True)
    parser.add_argument("--fonts",type=Path,required=True)
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--jobs",type=int,default=16)
    parser.add_argument("--ppem",type=int,default=PPEM)
    args = parser.parse_args()
    faces = {style:args.fonts/f"KumitateMincho-{style}.ttf" for style in WEIGHTS}
    args.out.mkdir(parents=True,exist_ok=True)
    rows = run_raster_check(args.font,faces,args.jobs,ppem=args.ppem)
    summary = statistics(args.font,rows,ppem=args.ppem)
    csv_write(args.out/"freetype_all_glyphs.csv",rows)
    json_write(args.out/"freetype_summary.json",summary)
    print(summary,flush=True)
