"""Build three complete TrueType fonts from registered parts and the Takao reference."""

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from fontTools.ttLib import TTFont
import numpy as np

from .kanji_complete import sha_file
from .kanji_inventory import ideographs
from .kanji_library import read_json
from .mincho_fit import PartMasks, fit_components, learn_rules
from .mincho_outline import CHECK_GRID, WEIGHTS, Curves, Outline, contour_regular, contour_weight, important_topology
from .mincho_verify import RASTER_FLOOR, TEXT_FLOOR, TEXT_PPEM, probe_regular, run_raster_check, statistics
from .run import csv_write, json_write


FAMILY = "Kumitate Mincho"
FONT = None
PARTS = None
RULES = None


def load_assets(cache, path, library):
    atlas = read_json(cache / "atlas.json")
    hashes = {"font_sha256": sha_file(path), "recipes_sha256": sha_file(library / "recipes.json"),
              "new_parts_sha256": sha_file(library / "takao_components.json")}
    if any(atlas[key] != value for key,value in hashes.items()):
        raise ValueError("The part atlas was built from different inputs")
    with np.load(cache / "alpha.npz") as stored:
        assets = {key: stored[f"arr_{index}"] for index,key in enumerate(atlas["keys"])}
    return atlas,assets


def init_font(path):
    global FONT
    FONT = TTFont(path, recalcTimestamp=False)


def worker(item):
    name, plan, borrowed_alias = item
    outline = Outline.from_font(FONT,name)
    if not len(outline.points) or borrowed_alias:
        return {"name": name, "outlines": {}, "source": "reference-shared-nonkanji" if borrowed_alias else "source-empty",
                "parts": 0,"warped": 0,"baseline": None,"affine": None,"fitted": None,"regular": 1.,
                "no_prior": None,
                "displacement": 0., "light_strength": 0., "light_area": 1.,
                "semibold_strength": 0., "semibold_area": 1.}
    curves = Curves(outline)
    target = curves.raster(outline.points)
    target_check = curves.raster(outline.points,CHECK_GRID)
    if not target_check.any() or not target.any():
        return {"name": name, "outlines": {}, "source": "source-small",
                "parts": 0,"warped": 0,"baseline": None,"affine": None,"fitted": None,"regular": 1.,
                "no_prior": None,
                "displacement": 0., "light_strength": 0., "light_area": 1.,
                "semibold_strength": 0., "semibold_area": 1.}
    result = fit_components(plan["tree"],PARTS,target,RULES)
    code = ord(plan["character"])
    no_prior = (fit_components(plan["tree"],PARTS,target,{}).shaped_iou
                if code % 31 == 3 and code % 13 != 0 and result.parts >= 2 else None)
    geometry = important_topology(target_check)
    base, source, regular_iou, displacement = contour_regular(outline,curves,result,target,target_check,geometry)
    base_check = target_check if np.array_equal(base,outline.points) else curves.raster(base,CHECK_GRID)
    regular_topology = important_topology(base_check)
    weights = {"Regular": base}
    values = {}
    for label in ("Light","SemiBold"):
        moved,strength,ratio = contour_weight(outline,curves,base,base_check,regular_topology,label)
        weights[label] = moved
        values[f"{label.lower()}_strength"] = strength
        values[f"{label.lower()}_area"] = ratio
    changed = {label: np.rint(points).astype(np.int16) for label,points in weights.items()
               if not np.array_equal(points,outline.points)}
    return {"name": name, "outlines": changed, "source": source,
            "parts": result.parts, "warped": result.warped_parts, "baseline": result.baseline_iou,
            "affine": result.affine_iou, "fitted": result.shaped_iou, "regular": regular_iou,
            "no_prior": no_prior, "displacement": displacement, **values}


def choose_calibration(plans, font, parts):
    sample = [(name, p) for name,p in plans.items() if ord(p["character"]) % 13 == 0]
    targets = []
    for name, _ in sample:
        outline = Outline.from_font(font,name)
        targets.append(Curves(outline).raster(outline.points))
    return learn_rules([plan for _,plan in sample],parts,targets),len(sample)


def derivative_names(font, style):
    names = font["name"]
    for ident in (1,2,3,4,5,6,16,17,18,20,21,22):
        names.removeNames(nameID=ident)
    legacy_family = FAMILY if style == "Regular" else f"{FAMILY} {style}"
    postscript_name = f"KumitateMincho-{style}"
    full_name = f"{FAMILY} {style}"
    for ident,value in ((1,legacy_family),(2,"Regular"),(3,f"1.000;KUMA;{postscript_name}"),
                        (4,full_name),(5,"Version 1.000"),(6,postscript_name),
                        (16,FAMILY),(17,style)):
        for platform,encoding,language in ((3,1,0x409),(3,1,0x411),(1,0,0)):
            names.setName(value,ident,platform,encoding,language)
    font["OS/2"].usWeightClass = WEIGHTS[style][0]
    font["OS/2"].fsSelection &= ~(1|32|64)
    if style == "Regular":
        font["OS/2"].fsSelection |= 64
    font["head"].macStyle &= ~3
    font["head"].fontRevision = 1.000
    return postscript_name


def write_font(source, destination, style, glyphs, keep_hints=()):
    font = TTFont(source, recalcTimestamp=False)
    postscript_name = derivative_names(font,style)
    horiz,vert = font["hmtx"].metrics,font["vmtx"].metrics
    glyf = font["glyf"]
    # Read all original outlines before changing shared glyph components.
    source_outlines = {name: Outline.from_font(font,name) for name in glyphs}
    for name,points in glyphs.items():
        outline = source_outlines[name]
        old = outline.points
        new = outline.glyph(points)
        if name in keep_hints and hasattr(glyf[name],"program"):
            new.program = glyf[name].program
        # Keep the original typographic origins while allowing the ink bearings
        # to follow the new outline. Both advance widths remain unchanged.
        horizontal, lsb = horiz[name]
        vertical, tsb = vert[name]
        horiz[name] = horizontal, lsb+int(points[:,0].min()-old[:,0].min())
        vert[name] = vertical, tsb+int(old[:,1].max()-points[:,1].max())
        glyf[name] = new
    filename = destination/f"{postscript_name}.ttf"
    pending = filename.with_suffix(".ttf.tmp")
    font.save(pending)
    pending.replace(filename)
    return filename


def protect_regular(source, draft, plans, by_weight, by_name, jobs):
    work = [(name,plans[name]["character"]) for name in by_weight["Regular"]]
    large = {name:score for name,_,score in probe_regular(source,draft,work,jobs)}
    small = {name:score for name,_,score in probe_regular(source,draft,work,jobs,ppem=TEXT_PPEM)}
    rejected = {name for name,score in large.items() if score<RASTER_FLOOR or small[name]<TEXT_FLOOR}
    candidates = [(name,character) for name,character in work if name in rejected or small[name]<.94]
    note = {"initial_outliers":sum(score<RASTER_FLOOR for score in large.values()),
            "initial_text_outliers":sum(score<TEXT_FLOOR for score in small.values()),
            "hinted":0,"original_outline":0}
    if not candidates:
        return set(),note
    # Point counts and ordering are unchanged, so the original hint program
    # can be tested at the same grid before retaining the entire source glyph.
    attempted = {name for name,_ in candidates}
    with TemporaryDirectory(prefix="mincho-hint-trial-") as directory:
        hinted_file = write_font(source,Path(directory),"Regular",by_weight["Regular"],attempted)
        retry_large = {name:score for name,_,score in probe_regular(source,hinted_file,candidates,jobs)}
        retry_small = {name:score for name,_,score in probe_regular(source,hinted_file,candidates,jobs,ppem=TEXT_PPEM)}
    hinted = {name for name in attempted if retry_large[name]>=RASTER_FLOOR and retry_small[name]>=TEXT_FLOOR
              and (name in rejected or (retry_small[name]>small[name]+.015 and retry_large[name]>=large[name]-.015))}
    for name in hinted:
        by_name[name]["source"] = "component-fit-hinted"
    font = TTFont(source)
    for name in rejected-hinted:
        by_weight["Regular"].pop(name)
        original = Outline.from_font(font,name)
        curves = Curves(original)
        mask = curves.raster(original.points,CHECK_GRID)
        topology = important_topology(mask)
        for label in ("Light","SemiBold"):
            coords,strength,ratio = contour_weight(original,curves,original.points,mask,topology,label)
            by_weight[label].pop(name,None)
            if not np.array_equal(coords,original.points):
                by_weight[label][name] = np.rint(coords).astype(np.int16)
            by_name[name][f"{label.lower()}_strength"] = strength
            by_name[name][f"{label.lower()}_area"] = ratio
        by_name[name].update(source="reference-raster-guard", regular=1., displacement=0.)
    note["hinted"] = len(hinted)
    note["original_outline"] = len(rejected-hinted)
    return hinted,note


def correct_weight_order(rows, by_weight, by_name, hinted):
    restored = {label:set() for label in ("Light","SemiBold")}
    for row in rows:
        name = row["glyph"]
        if name not in by_name:
            continue
        for label, backwards in (("Light",row["raster_light_area"]>row["raster_regular_area"]),
                                 ("SemiBold",row["raster_semibold_area"]<row["raster_regular_area"])):
            if not backwards:
                continue
            restored[label].add(name)
            if name in by_weight["Regular"]:
                by_weight[label][name] = by_weight["Regular"][name]
            else:
                by_weight[label].pop(name,None)
            by_name[name][f"{label.lower()}_strength"] = 0.
            by_name[name][f"{label.lower()}_area"] = 1.
    return restored,{label:values & hinted for label,values in restored.items()}


def validate_deck(source, fonts, forbidden):
    original = TTFont(source)
    before = original.getBestCmap()
    original_order = original.getGlyphOrder()
    horizontal,vertical = original["hmtx"].metrics,original["vmtx"].metrics
    borrowed = set(forbidden)
    data = {}
    for label,path in fonts.items():
        f = TTFont(path)
        if f.getBestCmap() != before or f.getGlyphOrder() != original_order:
            raise ValueError(f"Cmap or glyph order changed in {label}")
        for key in ("hmtx","vmtx"):
            metrics = horizontal if key == "hmtx" else vertical
            if any(v[0]!=metrics[k][0] for k,v in f[key].metrics.items()):
                raise ValueError(f"Advance changed in {label} {key}")
        source_maps = [(t.platformID,t.platEncID,t.language,t.format,t.cmap) for t in original["cmap"].tables]
        maps = [(t.platformID,t.platEncID,t.language,t.format,t.cmap) for t in f["cmap"].tables]
        if source_maps != maps:
            raise ValueError(f"A platform-specific character mapping changed in {label}")
        for key in ("GSUB","GDEF","fpgm","prep","cvt "):
            if f.reader[key] != original.reader[key]:
                raise ValueError(f"Unexpected change to {key} in {label}")
        if f["OS/2"].usWeightClass != WEIGHTS[label][0]:
            raise ValueError(f"Incorrect weight class in {label}")
        for name in borrowed:
            saved, before_glyph = f["glyf"][name], original["glyf"][name]
            saved_points, saved_ends, saved_flags = saved.getCoordinates(f["glyf"])
            old_points, old_ends, old_flags = before_glyph.getCoordinates(original["glyf"])
            saved_program = saved.program.getBytecode() if hasattr(saved,"program") else b""
            old_program = before_glyph.program.getBytecode() if hasattr(before_glyph,"program") else b""
            if (saved_points != old_points or saved_ends != old_ends or saved_flags != old_flags
                    or saved_program != old_program or f["hmtx"].metrics[name]!=horizontal[name]
                    or f["vmtx"].metrics[name]!=vertical[name]):
                raise ValueError(f"Borrowed outline or bearing changed: {name}")
        data[label] = {"weight_class": f["OS/2"].usWeightClass, "codepoints": len(f.getBestCmap()),
                       "glyphs": len(f.getGlyphOrder()), "borrowed_glyphs_verified": len(borrowed),
                       "filename": path.name, "sha256": sha_file(path)}
    return data


def metric_row(character, name, result=None):
    if result is None:
        return {"character":character,"codepoint":f"U+{ord(character):04X}","glyph":name,"source":"reference-nonkanji",
                "parts":0,"warped":0,"baseline":None,"affine":None,"fitted":None,"regular":1.,
                "no_prior":None,
                "displacement":0.,"light_strength":0.,"light_area":1.,"semibold_strength":0.,"semibold_area":1.}
    return {"character":character,"codepoint":f"U+{ord(character):04X}","glyph":name,
            **{key: value for key,value in result.items() if key not in ("name","outlines")}}


def summarize(rows):
    def distribution(values):
        values = [v for v in values if v is not None]
        if not values:
            return None
        return {"n": len(values), "median": float(np.median(values)),
                "p05": float(np.quantile(values,.05)), "minimum": float(min(values))}
    relevant = [row for row in rows if row["source"] != "reference-nonkanji"]
    changed = [row for row in relevant if row["source"].startswith("component-fit")]
    comparable = [row for row in relevant if row["fitted"] is not None and row["parts"] >= 2]
    ablation = [row for row in comparable if row["no_prior"] is not None]
    return {"sources": dict(Counter(row["source"] for row in rows)),
            "comparisons": {key: distribution(row[key] for row in comparable)
                            for key in ("baseline","affine","fitted")},
            "unseen_comparisons": {key: distribution(row[key] for row in comparable if ord(row["character"])%13 != 0)
                                   for key in ("baseline","affine","fitted")},
            "shared_prior_comparisons": {key: distribution(row[key] for row in ablation)
                                         for key in ("no_prior","fitted")},
            "regular_iou": distribution(row["regular"] for row in relevant),
            "adjusted_iou": distribution(row["regular"] for row in changed),
            "new_warped_parts": sum(row["warped"] for row in relevant),
            "weights": {label: {"area_ratio": distribution(row[f"{label}_area"] for row in relevant),
                                "full_strength": sum(row[f"{label}_strength"]==1 for row in relevant),
                                "reduced_strength": sum(0<row[f"{label}_strength"]<1 for row in relevant),
                                "retained_regular": sum(row[f"{label}_strength"]==0 for row in relevant)}
                        for label in ("light","semibold")}}


def build(args):
    global PARTS,RULES
    args.out.mkdir(parents=True,exist_ok=True)
    atlas,assets = load_assets(args.atlas,args.font,args.library)
    PARTS = PartMasks(assets)
    font = TTFont(args.font,recalcTimestamp=False)
    cmap = font.getBestCmap()
    kanji = set(ideographs(cmap))
    nonkanji = {name for code,name in cmap.items() if chr(code) not in kanji}
    plans = atlas["plans"]
    if args.characters:
        requested = {cmap[ord(c)] for c in args.characters}
        plans = {name:plan for name,plan in plans.items() if name in requested}
    elif set(plans) != {cmap[ord(c)] for c in kanji}:
        raise ValueError("Atlas does not contain all of the font's kanji glyphs")
    RULES,n = choose_calibration(plans,font,PARTS)
    font.close()
    json_write(args.out/"shared_layout_rules.json", {"training_glyphs":n,"training_split":"unicode_mod_13_eq_0",
                                                     "layout":RULES,"weights":WEIGHTS})
    print(f"Fitting {len(plans)} kanji glyphs with {len(RULES)} shared layout groups",flush=True)
    items = [(name,plan,name in nonkanji) for name,plan in plans.items()]
    by_name,by_weight = {},{weight:{} for weight in WEIGHTS}
    with ProcessPoolExecutor(max(1,args.jobs),initializer=init_font,initargs=(args.font,)) as executor:
        for index,result in enumerate(executor.map(worker,items,chunksize=3),1):
            outlines = result.pop("outlines")
            by_name[result["name"]] = result
            for weight,points in outlines.items():
                by_weight[weight][result["name"]] = points
            if index % 500 == 0:
                print(f"Fitted {index}/{len(plans)}",flush=True)
    checks = {}
    if not args.metrics_only:
        files = {}
        prototype = write_font(args.font,args.out,"Regular",by_weight["Regular"])
        hinted,protection = protect_regular(args.font,prototype,plans,by_weight,by_name,args.jobs)
        print(f"FreeType Regular guard: {protection}",flush=True)
        for style in WEIGHTS:
            files[style] = write_font(args.font,args.out,style,by_weight[style],hinted if style=="Regular" else ())
            print(f"Wrote {style}: {len(by_weight[style])} modified point sets",flush=True)
        physical = run_raster_check(args.font,files,args.jobs)
        text_physical = run_raster_check(args.font,files,args.jobs,ppem=TEXT_PPEM)
        restored,hints_for_weight = correct_weight_order(physical+text_physical,by_weight,by_name,hinted)
        if any(restored.values()):
            for style,names in restored.items():
                if names:
                    files[style] = write_font(args.font,args.out,style,by_weight[style],hints_for_weight[style])
            physical = run_raster_check(args.font,files,args.jobs)
            text_physical = run_raster_check(args.font,files,args.jobs,ppem=TEXT_PPEM)
        measured = statistics(args.font,physical)
        at_text_size = statistics(args.font,text_physical,ppem=TEXT_PPEM)
        if any(result["below_floor"] or result["reversed_weight_order"] for result in (measured,at_text_size)):
            raise ValueError(f"Final visible verification failed after the safeguards: {measured}, {at_text_size}")
        csv_write(args.out/"freetype_all_glyphs.csv",physical)
        json_write(args.out/"freetype_summary.json",measured)
        csv_write(args.out/"freetype_text_size.csv",text_physical)
        json_write(args.out/"freetype_text_size_summary.json",at_text_size)
        checks = {"files":validate_deck(args.font,files,nonkanji),"raster_protection":protection,
                  "weight_order_restored":{style:len(names) for style,names in restored.items()},
                  "rendered":measured,"rendered_text_size":at_text_size}
        license_file = Path(__file__).with_name("IPA_Font_License_Agreement_v1.0.txt")
        shutil.copyfile(license_file,args.out/license_file.name)
    rows = [metric_row(chr(code),name,by_name.get(name)) for code,name in sorted(cmap.items())
            if not args.characters or name in by_name]
    csv_write(args.out/"glyph_quality.csv",rows)
    json_write(args.out/"build_report.json", {"font_sha256":atlas["font_sha256"],"cmap_size":len(cmap),
               "kanji_codepoints":len(kanji),"evaluated_codepoints":len(rows),
               "part_atlas":dict(Counter(atlas["sources"].values())),**summarize(rows),**checks})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("font","library","atlas","out"):
        parser.add_argument(f"--{option}",type=Path,required=True)
    parser.add_argument("--jobs",type=int,default=16)
    parser.add_argument("--characters",help="Limit work to selected kanji for a diagnostic build")
    parser.add_argument("--metrics-only",action="store_true")
    build(parser.parse_args())
