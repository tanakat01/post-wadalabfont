"""Measure how far composition can go while retaining component proportions."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import csv
from itertools import islice
import json
from pathlib import Path

from fontTools.ttLib import TTFont

from .gothic_font import OUTLINE_GRID, quantiles, transform_axes
from .gothic_parts import load_parts
from .gothic_reference import paths_from_graph, read_references, work_frame
from .gothic_shapes import ComponentAxes, calibrated_radius, fit_axes, stroke_mask
from .kanji_inventory import ideographs
from .mincho_fit import GRID, iou, resized
from .mincho_outline import Curves, Outline, important_topology
from .run import csv_write, json_write


FONT = COMPONENTS = RULES = None


def init(source, library, rules):
    global FONT, COMPONENTS, RULES
    FONT, COMPONENTS, RULES = TTFont(source),library,rules


def compare_similarity(work):
    ref,plan,chars = work
    outline,frame = work_frame(Outline.from_font(FONT,ref['glyph']))
    target = Curves(outline).raster(outline.points,OUTLINE_GRID)
    paths = transform_axes(paths_from_graph(ref['graph']),frame)
    size = calibrated_radius(paths)
    fitted = fit_axes(plan['tree'],COMPONENTS,resized(target,GRID,GRID),size,RULES)
    uniform, topology = (None,None) if fitted is None else analyze(target,fitted[1])
    return [{'glyph':ref['glyph'],'character':ch,'codepoint':f'U+{ord(ch):04X}',
             'op':plan['tree'].get('op','single'),'similarity_iou':uniform,'similarity_topology':topology}
            for ch in chars]


def analyze(target, paths):
    mask = stroke_mask(paths,OUTLINE_GRID)
    return iou(target,mask), important_topology(mask)==important_topology(target)


def run(args):
    atlas = json.loads((args.atlas/'atlas.json').read_text())
    plans = {ch:item for item in atlas['plans'].values() for ch in (item['character'],*item.get('aliases',()))}
    rules = json.loads((args.out/'shared_layout_rules.json').read_text())
    library = ComponentAxes(load_parts(args.parts)['parts'],similarity=True)
    with TTFont(args.font) as font:
        han = set(ideographs(font.getBestCmap()))
    refs = ((ref,[ch for ch in ref['characters'] if ch in han]) for ref in read_references(args.reference))
    work = ((ref,plans[chars[0]],chars) for ref,chars in refs if chars and ref['graph'])
    rows = []
    with ProcessPoolExecutor(max_workers=max(1,args.jobs),initializer=init,initargs=(args.font,library,rules)) as pool:
        while batch := list(islice(work,240)):
            for group in pool.map(compare_similarity,batch,chunksize=5):
                rows.extend(group)
            if len(rows)%1200<8:
                print(f'Compared uniform-scale layout for {len(rows)} ideographs',flush=True)
    rows.sort(key=lambda row:ord(row['character']))
    with (args.out/'glyph_quality.csv').open(newline='',encoding='utf-8') as stream:
        quality = {r['codepoint']:r for r in csv.DictReader(stream)}
    for row in rows:
        original = quality[row['codepoint']]
        for method in ('affine','local'):
            score = original[f'{method}_iou']
            row[f'{method}_iou'] = float(score) if score else None
        row['source'] = original['source']
        row['pure_fit'] = original['fit_selected'] if original['source']=='converted-components' else ''
    csv_write(args.out/'placement_study.csv',rows)
    report = {}
    for group,subset in {'all_han':rows,'held_out':[r for r in rows if ord(r['character'])%13]}.items():
        paired = [r for r in subset if all(r[f'{method}_iou'] is not None for method in ('similarity','affine','local'))]
        report[group] = {'count':len(subset),'paired':len(paired),'similarity_topology':sum(bool(r['similarity_topology']) for r in paired),
                         'similarity_passing':sum(r['similarity_iou']>=.78 and r['similarity_topology'] for r in paired),
                         'affine_improvement_005':sum(r['affine_iou']-r['similarity_iou']>=.005 for r in paired),
                         'local_improvement_005':sum(r['local_iou']-r['affine_iou']>=.005 for r in paired),
                         **{method:quantiles(paired,f'{method}_iou') for method in ('similarity','affine','local')}}
    json_write(args.out/'placement_study.json',report)
    print(report,flush=True)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('font','atlas','parts','reference','out'):
        parser.add_argument(f'--{arg}',type=Path,required=True)
    parser.add_argument('--jobs',type=int,default=20)
    run(parser.parse_args())
