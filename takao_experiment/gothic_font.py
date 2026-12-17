"""Build Kumitate Gothic and Kumitate Maru Gothic from a shared skeleton archive."""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
import gzip
from itertools import islice
import json
from pathlib import Path

from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont
import numpy as np
from scipy import ndimage
from skimage.measure import find_contours

from .geometry import VIEW_MIN, VIEW_SIDE, simplify
from .gothic_parts import load_parts, medial_strokes
from .gothic_reference import disk_mask, paths_from_graph, read_references, work_frame
from .gothic_shapes import (AxisIndex, ComponentAxes, calibrated_radius, corner_rounding, expanded_paths,
                            fit_axes, stroke_mask)
from .kanji_complete import sha_file
from .kanji_inventory import ideographs
from .mincho_fit import GRID, calibration_sample, iou, make_rules, resized
from .mincho_outline import Curves, Outline, important_topology
from .run import csv_write, json_write


OUTLINE_GRID = 256
FAMILIES = {'Square': ('Kumitate Gothic', 'KumitateGothic-Regular'),
            'Round': ('Kumitate Maru Gothic', 'KumitateMaruGothic-Regular')}
FONT = PARTS = RULES = None


def init_workers(source, library, rules):
    global FONT, PARTS, RULES
    FONT = TTFont(source,recalcTimestamp=False)
    PARTS, RULES = library, rules


def transform_axes(paths, transform, inverse=False):
    if transform is None:
        return paths
    factor, translation = transform
    if inverse:
        factor, translation = 1/factor, -translation/factor
    return [np.column_stack((path[:, :2]*factor+translation,path[:, 2]*factor)) for path in paths]


def spans_from_sample(font, plans, library):
    observations = defaultdict(list)
    glyphs = font.getBestCmap()
    for character, plan in plans.items():
        codepoint = ord(character)
        if codepoint % 13 != 0 or codepoint not in glyphs:
            continue
        operation, assets = library.layers(plan['tree'])
        if not assets or any(asset is None for asset in assets):
            continue
        outline, _ = work_frame(Outline.from_font(font, glyphs[codepoint]))
        target = Curves(outline).raster(outline.points,GRID)
        seen = calibration_sample([a.mask for a in assets], operation, target)
        if seen is not None:
            observations[f'{operation}/{len(assets)}'].append(seen)
    return make_rules(observations)


def mask_rings(mask, smooth=True):
    padded = np.pad(mask,1).astype(float)
    field = ndimage.gaussian_filter(padded,.66) if smooth else padded
    return [simplify((trace[:, ::-1]-.5)*(VIEW_SIDE/mask.shape[0])+VIEW_MIN,.94)
            for trace in find_contours(field,.5,fully_connected='high')]


def part_rings(paths, rounded):
    # An exact vector union preserves the straight sides around hand-typed axes.
    import shapely

    shape = shapely.union_all(list(expanded_paths(paths,rounded)))
    polygons = shape.geoms if shape.geom_type == 'MultiPolygon' else (shape,)
    contours = []
    for polygon in polygons:
        if polygon.is_empty:
            continue
        polygon = shapely.geometry.polygon.orient(polygon,sign=1.)
        for ring in (polygon.exterior,*polygon.interiors):
            contours.append(simplify(np.array(ring.coords,dtype=float),.32))
    return contours


def quantize(contours, outline, frame):
    rings = []
    for points in contours:
        if frame is not None:
            factor, offset = frame
            points = (points-offset)/factor
        points = points/outline.scale
        points[:, 1] = outline.ascent-points[:, 1]
        points = np.rint(points).astype(int)
        points = points[np.any(points != np.roll(points,1,axis=0),axis=1)]
        if len(points)>=3:
            rings.append(points.tolist())
    return rings


def signed_area(ring):
    points = np.asarray(ring)
    x,y = points.T
    return float(np.dot(x,np.roll(y,-1))-np.dot(y,np.roll(x,-1)))/2


def medial_outline(target, baseline, topology):
    if important_topology(baseline)==topology and iou(target,baseline)>=.86:
        return baseline,'disk-sweep'
    cross = np.array([[0,1,0],[1,1,1],[0,1,0]], dtype=bool)
    candidates = [('disk-close',ndimage.binary_closing(baseline,structure=cross,iterations=1)),
                  ('disk-open',ndimage.binary_opening(baseline,structure=cross,iterations=1))]
    valid = [(iou(target,mask),method,mask) for method,mask in candidates if important_topology(mask)==topology]
    if valid:
        score, method, mask = max(valid,key=lambda item:item[0])
        if score>=.88:
            return mask,method
    # A medial disk sweep can miss a thin connection or close a narrow slit.
    # Use only source pixels adjacent to the reconstructed boundary in this repair.
    # Cap the number of restored pixels so a permissive tile cannot hide a bad graph.
    close = ndimage.binary_dilation(baseline,structure=cross,iterations=2)
    core = ndimage.binary_erosion(baseline,structure=cross,iterations=2)
    repaired = (target & close) | core
    if iou(target,repaired)>=.86 and iou(baseline,repaired)>=.84 and important_topology(repaired)==topology:
        return repaired,'source-boundary-repair'
    return target,'source-outline'


def score_axes(plan, target, source_ref, clean_reference, topology, library, rules):
    radius = calibrated_radius(source_ref)
    coarse = resized(target,GRID,GRID)
    fitted = fit_axes(plan['tree'],library,coarse,radius,rules)
    if fitted is None:
        return None
    placed, affine, _ = fitted
    baseline = stroke_mask(placed,OUTLINE_GRID)
    aligned = stroke_mask(affine,OUTLINE_GRID)
    index = AxisIndex(clean_reference or source_ref)
    shifted, supported = index.move(affine,limit=6.0,fraction=.83,reach=13,pin_ends=False)
    shifted_mask = stroke_mask(shifted,OUTLINE_GRID)
    scores = [iou(target,mask) for mask in (baseline,aligned,shifted_mask)]
    choices = [(kind, paths, mask, score) for kind,paths,mask,score in
               zip(('placement','affine','local'),(placed,affine,shifted),(baseline,aligned,shifted_mask),scores,strict=True)]
    best = max(choices,key=lambda item:item[3])
    good = [c for c in choices if c[3]>=.78 and important_topology(c[2])==topology]
    pure = max(good,key=lambda item:item[3]) if good else None
    return best,pure,scores,supported


def glyph_result(reference, plan, font, library, rules):
    name = reference['glyph']
    original = Outline.from_font(font,name)
    metrics = {'placement_iou':None,'affine_iou':None,'local_iou':None,'matched_part_samples':None,
               'hybrid_support':None,'square_iou':None,'round_iou':None,'square_topology':None,
               'round_topology':None,'cap_difference':None,'square_method':'source-outline',
               'round_method':'source-outline','fit_selected':None}
    skeleton = {'glyph':name,'codepoints':reference['codepoints'],'recipe':plan['tree'] if plan else None}
    source_ref = paths_from_graph(reference['graph'])
    if not source_ref:
        skeleton['source'] = 'blank' if not len(original.points) else 'source-outline'
        return skeleton,metrics,None,None
    outline, frame = work_frame(original)
    source_ref = transform_axes(source_ref,frame)
    curve = Curves(outline)
    target = curve.raster(outline.points,OUTLINE_GRID)
    topology = important_topology(target)
    radius = calibrated_radius(source_ref)
    pure_paths = None
    clean_reference = transform_axes(medial_strokes(reference['graph'])[0],frame) if plan else []
    fitted = score_axes(plan,target,source_ref,clean_reference,topology,library,rules) if plan else None
    if fitted:
        best,pure,scores,support = fitted
        metrics.update(zip(('placement_iou','affine_iou','local_iou'),scores,strict=True))
        metrics['matched_part_samples'] = support
    else:
        best = pure = None
    if pure:
        mode, pure_paths, square, _ = pure
        paths = pure_paths
        skeleton['source'] = 'converted-components'
        square_method = 'square-cap'
        metrics['fit_selected'] = mode
    else:
        paths = source_ref
        baseline = disk_mask(paths,OUTLINE_GRID)
        square,square_method = medial_outline(target,baseline,topology)
        skeleton['source'] = 'reference-skeleton' if square_method!='source-outline' else 'source-outline'
        if best and best[3]>=.39 and square_method!='source-outline':
            moved,support = AxisIndex(best[1]).move(source_ref,limit=3.4,fraction=.56,reach=11.0)
            metrics['hybrid_support'] = support
            if support>=.35:
                trial = disk_mask(moved,OUTLINE_GRID)
                candidate, method = medial_outline(target,trial,topology)
                if method!='source-outline' and iou(target,candidate)>=iou(target,square)-.040:
                    square,square_method = candidate,method
                    skeleton['source'] = 'components-and-reference'
                    metrics['fit_selected'] = best[0]
                    paths = moved

    round_radius = int(np.clip(round(radius*.79*OUTLINE_GRID/VIEW_SIDE),2,8))
    rounded = stroke_mask(pure_paths,OUTLINE_GRID,rounded=True) if pure_paths is not None else corner_rounding(square,round_radius)
    round_method = 'round-cap' if pure_paths is not None else 'boundary-rounding'
    if pure_paths is not None and (important_topology(rounded)!=topology or iou(target,rounded)<.75):
        rounded = corner_rounding(square,round_radius)
        round_method = 'boundary-rounding'
    if np.array_equal(rounded,square) and square_method=='source-outline':
        round_method = 'source-outline'
    raw_square = None if square_method=='source-outline' else (
        part_rings(paths,False) if pure_paths is not None else mask_rings(square))
    raw_round = None if round_method=='source-outline' else (
        part_rings(paths,True) if round_method=='round-cap' else mask_rings(rounded))
    square_rings = None if raw_square is None else quantize(raw_square,outline,frame)
    round_rings = None if raw_round is None else quantize(raw_round,outline,frame)
    metrics.update(square_iou=iou(target,square),round_iou=iou(target,rounded),
                   square_topology=important_topology(square)==topology,round_topology=important_topology(rounded)==topology,
                   cap_difference=1-iou(square,rounded),square_method=square_method,round_method=round_method)
    if skeleton['source'] in ('converted-components','components-and-reference'):
        skeleton['paths'] = [path.round(3).tolist() for path in transform_axes(paths,frame,inverse=True)]
    else:
        skeleton['reference'] = name
    skeleton.update(square=square_method,round=round_method,round_radius_px=round_radius,design_grid=OUTLINE_GRID)
    return skeleton,metrics,square_rings,round_rings


def worker(item):
    reference,plan = item
    return glyph_result(reference,plan,FONT,PARTS,RULES)


def rename(font, style):
    family,ps = FAMILIES[style]
    names = font['name']
    for ident in (1,2,3,4,5,6,16,17,18,20,21,22):
        names.removeNames(nameID=ident)
    for ident,value in ((1,family),(2,'Regular'),(3,f'1.000;KUMA;{ps}'),(4,f'{family} Regular'),
                        (5,'Version 1.000'),(6,ps),(16,family),(17,'Regular')):
        for platform,encoding,language in ((3,1,0x409),(3,1,0x411),(1,0,0)):
            names.setName(value,ident,platform,encoding,language)
    font['OS/2'].usWeightClass = 400
    font['OS/2'].fsSelection = (font['OS/2'].fsSelection & ~(1|32)) | 64
    font['head'].macStyle &= ~3
    font['head'].fontRevision = 1.000


def apply_rings(font,name,rings):
    if not rings:
        return
    glyf = font['glyf']
    pen = TTGlyphPen(None)
    for ring in rings:
        if signed_area(ring)==0:
            continue
        pen.moveTo(tuple(ring[0]))
        for point in ring[1:]:
            pen.lineTo(tuple(point))
        pen.closePath()
    new = pen.glyph()
    if not new.numberOfContours:
        return
    old = glyf[name]
    new.recalcBounds(glyf)
    advances,bearings = font['hmtx'].metrics,font['vmtx'].metrics
    aw,lsb = advances[name]
    ah,tsb = bearings[name]
    advances[name] = aw,lsb+new.xMin-old.xMin
    bearings[name] = ah,tsb+old.yMax-new.yMax
    glyf[name] = new


def quantiles(rows, column):
    values = [row[column] for row in rows if row[column] is not None]
    if not values:
        return None
    return {'count':len(values),'p05':float(np.quantile(values,.05)),
            'median':float(np.median(values)),'min':float(min(values))}


def build_report(rows):
    groups = {'all':rows,'han':[row for row in rows if row['han']],
              'other':[row for row in rows if not row['han']],
              'han_held_out':[row for row in rows if row['han'] and ord(row['character'])%13!=0]}
    result = {}
    for group, subset in groups.items():
        result[group] = {'count':len(subset),'sources':dict(Counter(row['source'] for row in subset)),
                         'square_methods':dict(Counter(row['square_method'] for row in subset)),
                         'round_methods':dict(Counter(row['round_method'] for row in subset)),
                         'different_caps':sum(bool(row['cap_difference']) for row in subset),
                         'square_topology_matches':sum(bool(row['square_topology']) for row in subset),
                         'round_topology_matches':sum(bool(row['round_topology']) for row in subset),
                         'local_improvement_over_affine_005':sum(row['local_iou'] is not None and
                             row['local_iou']-row['affine_iou']>=.005 for row in subset)}
        for key in ('placement_iou','affine_iou','local_iou','square_iou','round_iou','cap_difference',
                    'matched_part_samples','hybrid_support'):
            result[group][key] = quantiles(subset,key)
    return result


def build(args):
    atlas_file = args.atlas/'atlas.json'
    atlas = json.loads(atlas_file.read_text())
    plans = {item['character']:item for item in atlas['plans'].values()}
    plan_by_code = {char:item for item in plans.values() for char in (item['character'],*item.get('aliases',()))}
    parts = load_parts(args.parts)
    if parts['mincho_atlas_sha256'] != sha_file(atlas_file):
        raise ValueError('The Mincho atlas does not match the converted Gothic components')
    reference_manifest = json.loads((args.reference/'reference_manifest.json').read_text())
    if reference_manifest['font_sha256'] != sha_file(args.font):
        raise ValueError('The extracted reference does not match Takao Gothic')
    args.out.mkdir(parents=True,exist_ok=True)
    library = ComponentAxes(parts['parts'])
    fonts = {style:TTFont(args.font,recalcTimestamp=False) for style in FAMILIES}
    source = fonts['Square']
    cmap = source.getBestCmap()
    han = {ord(char) for char in ideographs(cmap)}
    missing = sorted(chr(cp) for cp in han if chr(cp) not in plan_by_code)
    if missing:
        raise ValueError(f'Missing Mincho plans for {len(missing)} encoded ideographs')
    rules = spans_from_sample(source,plans,library)
    json_write(args.out/'shared_layout_rules.json',rules)
    refs = read_references(args.reference)
    if args.sample:
        step = max(1,reference_manifest['unique_glyphs']//args.sample)
        refs = islice(refs,0,None,step)
    work = ((ref,next((plan_by_code[ch] for ch in ref['characters'] if ch in plan_by_code),None)) for ref in refs)
    final = args.out/'combined_skeletons.jsonl.gz'
    pending = final.with_name(final.name+'.tmp')
    rows = []
    processed = 0
    with pending.open('wb') as raw, gzip.GzipFile(fileobj=raw,mode='wb',compresslevel=5,mtime=0) as stream:
        with ProcessPoolExecutor(max_workers=max(1,args.jobs),initializer=init_workers,
                                 initargs=(args.font,library,rules)) as pool:
            while batch := list(islice(work,250)):
                for skeleton,metrics,square,rounded in pool.map(worker,batch,chunksize=4):
                    name = skeleton['glyph']
                    apply_rings(fonts['Square'],name,square)
                    apply_rings(fonts['Round'],name,rounded)
                    stream.write((json.dumps(skeleton,ensure_ascii=False,separators=(',',':'))+'\n').encode())
                    for cp in skeleton['codepoints']:
                        rows.append({'character':chr(cp),'codepoint':f'U+{cp:04X}','glyph':name,
                                     'han':cp in han,'source':skeleton['source'],**metrics})
                    processed += 1
                    if processed%500 == 0:
                        print(f'Composed {processed}/{reference_manifest["unique_glyphs"]} Gothic glyphs',flush=True)
    pending.replace(final)
    rows.sort(key=lambda row:ord(row['character']))
    if not args.sample and len(rows)!=len(cmap):
        raise ValueError('The processed reference archive did not cover the source cmap')
    csv_write(args.out/'glyph_quality.csv',rows)
    report = build_report(rows)
    report['inputs'] = {'reference_font_sha256':reference_manifest['font_sha256'],
                        'mincho_atlas_sha256':parts['mincho_atlas_sha256'],
                        'components_sha256':sha_file(args.parts),'components':{k:v for k,v in parts.items() if k!='parts'},
                        'reference_grid':reference_manifest['sampling_grid'],'outline_grid':OUTLINE_GRID,
                        'sample':args.sample}
    json_write(args.out/'build_report.json',report)
    for style,font in fonts.items():
        rename(font,style)
        destination = args.out/f'{FAMILIES[style][1]}.ttf'
        pending_font = destination.with_suffix('.ttf.tmp')
        font.save(pending_font)
        pending_font.replace(destination)
    print(json.dumps(report['han'],ensure_ascii=False),flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--font',type=Path,required=True)
    parser.add_argument('--atlas',type=Path,required=True)
    parser.add_argument('--parts',type=Path,required=True)
    parser.add_argument('--reference',type=Path,required=True)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--jobs',type=int,default=20)
    parser.add_argument('--sample',type=int,default=0,help='isolated pilot build in a separate output directory')
    build(parser.parse_args())
