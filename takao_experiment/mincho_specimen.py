"""Render the exported TrueType files with FreeType and compare visible ink."""

import argparse
from pathlib import Path

from fontTools.ttLib import TTFont
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .kanji_inventory import ideographs
from .mincho_fit import iou
from .mincho_outline import WEIGHTS
from .run import csv_write, json_write


SAMPLE = ("一三永口明朝漢字東京言風鬱森林體国國愛葛辻道濃淡亜鬱武學覚門聞間問"
          "囲回品晶器龜滝瀧俱倂𠮟剝﨑乎疌粛㐆鷗榊辿蔭憂轟醫龍鳥颯臥"
          "あいうえおアカナ。、！？「」ＱＡｇ日Ａ123Abc")


def ink(font, char):
    image = Image.new("L",(260,260))
    ImageDraw.Draw(image).text((24,208),char,anchor="ls",font=font,fill=255)
    return np.asarray(image) >= 128


def rendered_checks(original_path, output, fonts):
    used = TTFont(original_path).getBestCmap()
    han = set(ideographs(used))
    reference = ImageFont.truetype(str(original_path),192)
    tested = {label:ImageFont.truetype(str(path),192) for label,path in fonts.items()}
    rows = []
    for char in dict.fromkeys(SAMPLE):
        if ord(char) not in used:
            continue
        standard = ink(reference,char)
        if not standard.any():
            continue
        drawings = {name:ink(face,char) for name,face in tested.items()}
        if char not in han and any(not np.array_equal(standard,drawing) for drawing in drawings.values()):
            raise ValueError(f"Visible non-Han glyph changed at U+{ord(char):04X}")
        actual = {name:int(mask.sum()) for name,mask in drawings.items()}
        rows.append({"character":char,"codepoint":f"U+{ord(char):04X}","script":"han" if char in han else "borrowed",
                     "regular_iou":iou(standard,drawings["Regular"]),"light_area":actual["Light"],
                     "regular_area":actual["Regular"],"semibold_area":actual["SemiBold"],
                     "strict_area_order":actual["Light"]<actual["Regular"]<actual["SemiBold"]})
    csv_write(output/"rendered_checks.csv",rows)
    kanji = [row for row in rows if row["script"]=="han"]
    borrowed = [row for row in rows if row["script"]=="borrowed"]
    summary = {"rendered_han":len(kanji),"borrowed_bitmap_matches":len(borrowed),"pixels_per_em":192,
               "regular_iou_median":float(np.median([g["regular_iou"] for g in kanji])),
               "regular_iou_min":float(min(g["regular_iou"] for g in kanji)),
               "strict_weight_order":sum(g["strict_area_order"] for g in kanji),
               "reversed_weight_order":sum(g["light_area"]>g["regular_area"] or g["regular_area"]>g["semibold_area"] for g in kanji)}
    json_write(output/"rendered_checks.json", summary)
    return summary


def specimen(reference, output, fonts):
    canvas = Image.new("RGB",(1580,1100),"#f9f7f1")
    draw = ImageDraw.Draw(canvas)
    style_rows = [("Takao 明朝", "参照書体", reference),*[
        (f"Kumitate Mincho {style}",f"Weight {WEIGHTS[style][0]}",path) for style,path in fonts.items()]]
    ink_color = "#201d1a"
    labels = ImageFont.truetype(str(fonts["Regular"]),26)
    byline = ImageFont.truetype(str(fonts["Regular"]),22)
    for index,(title,subtitle,path) in enumerate(style_rows):
        y = 45 + index*258
        face = ImageFont.truetype(str(path),60)
        small = ImageFont.truetype(str(path),34)
        draw.line((54,y,1525,y),fill="#b1a69a",width=1)
        draw.text((62,y+43),title,anchor="ls",font=labels,fill="#4a3931")
        draw.text((1507,y+43),subtitle,anchor="rs",font=byline,fill="#66584d")
        draw.text((62,y+121),"風を聴き、言葉を綴る。山川草木、森羅万象。",anchor="ls",font=face,fill=ink_color)
        draw.text((62,y+184),"國體・鬱・龜・﨑・𠮟・剝・㐆　あいうえお　アイウエオ　ABC 123",anchor="ls",
                  font=small,fill=ink_color)
    canvas.save(output/"weight_specimen.png")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--font",type=Path,required=True)
    parser.add_argument("--out",type=Path,required=True)
    args = parser.parse_args()
    faces = {style:args.out/f"KumitateMincho-{style}.ttf" for style in WEIGHTS}
    print(rendered_checks(args.font,args.out,faces))
    specimen(args.font,args.out,faces)
