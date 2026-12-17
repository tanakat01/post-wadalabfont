"""Convert Mincho component axes to a reusable Gothic component library."""

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
import gzip
import json
from pathlib import Path

import numpy as np
from PIL import Image

from .compact import graph_from_disk
from .geometry import extract_medial, simplify
from .kanji_complete import sha_file
from .kanji_library import Library, LegacyPainter, is_legacy
from .mincho_composition import component_references
from .wada_data import items
from .wada_kit import internal_recipe, numeric, serial_list
from .wada_runtime import head, tail


NOMINAL_RADIUS = 11.5
KINKS = {"kagi", "tatehane", "tsukurihane", "kozato"}
PAINTER = None


@dataclass
class Stroke:
    kind: str
    samples: np.ndarray


def length(points):
    return float(np.linalg.norm(np.diff(points[:,:2],axis=0),axis=1).sum())


def unit(delta):
    norm = np.linalg.norm(delta)
    return delta / norm if norm > 1e-8 else np.zeros_like(delta)


def quadratic(p0,p1,p2):
    t = np.linspace(0.,1.,11)[:,None]
    return (1-t)**2*p0+2*t*(1-t)*p1+t*t*p2


def cubic(p0,p1,p2,p3):
    t = np.linspace(0.,1.,13)[:,None]
    return ((1-t)**3*p0+3*t*(1-t)**2*p1+3*t*t*(1-t)*p2+t**3*p3)


def curve_through(points, tension=.72):
    if len(points)<3:
        return points
    extension = np.vstack((points[0],points,points[-1]))
    edges = []
    for p0,p1,p2,p3 in zip(extension,extension[1:],extension[2:],extension[3:]):
        limit = np.linalg.norm(p2-p1)*.48
        d1=(p2-p0)*(tension/6)
        d2=(p3-p1)*(tension/6)
        a = p1 + unit(d1)*min(limit,np.linalg.norm(d1))
        b = p2 - unit(d2)*min(limit,np.linalg.norm(d2))
        edges.append(cubic(p1,a,b,p2))
    return np.vstack([edges[0],*(segment[1:] for segment in edges[1:])])


def transverse_bend(p0,p1, factor):
    d = p1-p0
    return (p0+p1)/2 + factor*np.array([-d[1],d[0]])


def gothic_path(kind, points, pins, radius):
    points = points.copy()
    if len(points)<2:
        return points
    if kind in ("yoko","tate"):
        cross = 1 if kind=="yoko" else 0
        delta = points[-1]-points[0]
        if abs(delta[cross]) < min(3.5,abs(delta[1-cross])*.065):
            if not any(pins):
                points[:,cross] = (points[0,cross]+points[-1,cross])/2
            elif not (pins[0] and pins[-1]):
                points[:,cross] = points[0 if pins[0] else -1,cross]
        return points[[0,-1]]
    if kind in ("ten","sanzui"):
        a,b = points[0],points[-1]
        start = a+.10*(b-a) if not pins[0] else a
        stop = b-.08*(b-a) if not pins[-1] else b
        return quadratic(start,transverse_bend(start,stop,.08 if kind=="ten" else .11),stop)
    if kind == "shin-nyuu" and len(points)==3:
        a,m,b = points
        return cubic(a,a+.70*(m-a),b+.70*(m-b),b)
    if kind in ("hidari","migi","migiue","magaritate") and len(points)==3:
        a,m,b = points
        if kind=="magaritate" and np.linalg.norm(b-m)<radius*2.8:
            return points[[0,-1]]
        return cubic(a,a+(m-a)*.61,b+(m-b)*.61,b)
    if kind=="tatehidari" and len(points)>=4:
        return np.vstack((points[:1],curve_through(points[1:])))
    if kind in KINKS:
        if kind in ("tatehane","tsukurihane","kozato") and len(points)>2 and not pins[-1]:
            last = points[-1]-points[-2]
            size = np.linalg.norm(last)
            if .1<size<radius*1.17:
                points[-1] += unit(last)*min(radius*.50,radius*1.17-size)
        if len(points)==3:
            return points
        return np.vstack((curve_through(points[:-2]),points[-2:]))
    return curve_through(points,.70)


def medial_strokes(graph):
    """Remove short, narrowing corner spurs without deleting detached strokes."""
    if not graph:
        return [],0
    nodes = graph["nodes"]
    all_paths = []
    pruned = 0
    parent = list(range(len(nodes)))
    kept_nodes = set()

    def root(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    for edge in graph["edges"]:
        a,b = edge["nodes"]
        parent[root(a)] = root(b)
        trace = np.array(edge["samples"],dtype=float)
        for junction, endpoint in ((a,b),(b,a)):
            if nodes[junction]["degree"]<3 or nodes[endpoint]["degree"]!=1:
                continue
            stem_width = nodes[junction]["xyr"][2]
            if length(trace)<1.65*stem_width and nodes[endpoint]["xyr"][2]<.51*stem_width:
                pruned += 1
                break
        else:
            all_paths.append(trace)
            kept_nodes.update((a,b))
    # A star-shaped dot can consist of corner spurs alone. Keep its center.
    represented = {root(i) for i in kept_nodes}
    widest = {}
    for index,node in enumerate(nodes):
        component = root(index)
        if component not in represented and (component not in widest or node["xyr"][2]>widest[component][2]):
            widest[component] = node["xyr"]
    all_paths.extend(np.array([point],dtype=float) for point in widest.values())
    return all_paths,pruned


def paths_for_mincho_graph(graph):
    cleaned, removed = medial_strokes(graph)
    if not cleaned:
        return [],removed
    values = np.concatenate([path[:,2] for path in cleaned])
    middle = float(np.quantile(values,.65))
    shape_width = np.clip(.72*NOMINAL_RADIUS+.28*middle,7.,13.0)
    converted = []
    for path in cleaned:
        result = path.copy()
        width = shape_width
        if length(path)<2.5*shape_width:
            width = np.clip(.60*shape_width+.40*np.max(path[:,2]),3.5,shape_width)
        result[:,2] = width
        converted.append(Stroke("medial-stroke",result))
    return converted,removed


def geometric_width(kit, raw):
    try:
        units = kit.frame.call("units", raw)
        return float(np.clip(.16*min(head(units),tail(units)),6.3,NOMINAL_RADIUS))
    except (ArithmeticError,ValueError,TypeError,IndexError,RuntimeError):
        return NOMINAL_RADIUS


def extract_wada_part(key, painter):
    kind,name = key.split(":",1)
    style = "mincho-patch" if kind=="wada-patch" else "mincho"
    kit = painter.inventory.kit
    raw = kit.frame.call("applykanji",internal_recipe(name),style)
    if raw is None:
        raise ValueError(f"Empty legacy part {name}")
    before = [serial_list(e) for e in items(head(tail(raw)))]
    try:
        adjusted = kit.frame.call("rm-geta",raw,30.0)
    except (ArithmeticError,ValueError,TypeError,IndexError,RuntimeError):
        adjusted = raw
    after = [serial_list(e) for e in items(head(tail(adjusted)))]
    points = np.array([[numeric(head(p)),numeric(head(tail(p)))] for p in items(head(adjusted))])
    width = geometric_width(kit,adjusted)
    if any(e[0]=="outline" for e in after):
        # An outline-only element is not a centerline; obtain its medial graph
        # from the separately rendered Mincho part.
        raise ValueError("Legacy part contains outline-only geometry")
    all_ids = Counter(int(p) for element in after if element[0] not in ("xlimit","ylimit") for p in element[1])
    converted = []
    for kind, indices, *attrs in after:
        if kind in ("xlimit","ylimit"):
            continue
        ids = [int(p) for p in indices]
        if not ids:
            continue
        links = {int(p) for a in attrs if isinstance(a,list) and a[0]=="link" for p in a[1:] if p!="."}
        pins = [all_ids[i]>1 or i in links for i in ids]
        xy = gothic_path(kind,points[ids],pins,width)
        r = width *.86 if kind in ("ten","sanzui") else width
        converted.append(Stroke(kind,simplify(np.column_stack((xy,np.full(len(xy),r))),.32)))
    if not converted:
        raise ValueError("No typed strokes")
    return converted, sum(a!=b for a,b in zip(before,after))


SOURCE_PAINTER = None


def init_parts(repository):
    global SOURCE_PAINTER
    SOURCE_PAINTER = LegacyPainter(repository)


def mincho_mask_graph(mask):
    size=192
    factor=(size*.76)/max(mask.shape)
    shape=tuple(max(1,round(n*factor)) for n in mask.shape)
    tile=np.asarray(Image.fromarray(mask.astype(np.uint8)*255).resize(shape[::-1],Image.Resampling.BILINEAR))>=128
    canvas=np.zeros((size,size),dtype=bool)
    y,x=((size-n)//2 for n in shape)
    canvas[y:y+shape[0],x:x+shape[1]]=tile
    return extract_medial(canvas).to_json()


def stroke_json(strokes):
    return [{"kind":s.kind,"samples":s.samples.round(3).tolist()} for s in strokes]


def convert_task(item):
    key, graph, mask = item
    if is_legacy(key):
        try:
            strokes, changes = extract_wada_part(key,SOURCE_PAINTER)
            return key,{"source":"wada-mincho-typed","relinks":changes,"pruned_spurs":0,"strokes":stroke_json(strokes)}
        except (ValueError,TypeError,ArithmeticError,IndexError,KeyError,RuntimeError):
            if mask is None or not mask.any():
                raise ValueError(f"No Mincho geometry for {key}")
            graph = mincho_mask_graph(mask)
            source = "wada-mincho-ink-medial"
    else:
        source = "new-mincho-medial"
    strokes, n = paths_for_mincho_graph(graph)
    if not strokes:
        raise ValueError(f"No Gothic skeleton generated for {key}")
    return key,{"source":source,"relinks":0,"pruned_spurs":n,"strokes":stroke_json(strokes)}


def generate_parts(repository,library,atlas_path,out,jobs):
    atlas = json.loads((atlas_path/"atlas.json").read_text(encoding="utf-8"))
    if (sha_file(library/"recipes.json")!=atlas["recipes_sha256"] or
            sha_file(library/"takao_components.json")!=atlas["new_parts_sha256"]):
        raise ValueError("The Mincho atlas was built from different recipes or component data")
    definitions = json.loads((library/"takao_components.json").read_text(encoding="utf-8"))["parts"]
    needed = sorted({ref for plan in atlas["plans"].values() for ref in component_references(plan["tree"])})
    indices = {name:i for i,name in enumerate(atlas["keys"])}
    with np.load(atlas_path/"alpha.npz") as images:
        jobs_data = [(ref,definitions[ref]["skeleton"] if ref in definitions else None,
                      images[f"arr_{indices[ref]}"] if is_legacy(ref) and ref in indices else None) for ref in needed]
    result = {}
    with ProcessPoolExecutor(max(1,jobs),initializer=init_parts,initargs=(repository,)) as executor:
        for index,(name,part) in enumerate(executor.map(convert_task,jobs_data,chunksize=3),1):
            result[name]=part
            if index%300==0:
                print(f"Converted {index}/{len(needed)} Mincho components",flush=True)
    sources = dict(Counter(p["source"] for p in result.values()))
    data = {"format":"kumitate-gothic-components-v1","coordinate_system":"400 units/em; y down",
            "sample":"[x, y, radius]","sources":sources,"relinked_strokes":sum(p["relinks"] for p in result.values()),
            "pruned_spurs":sum(p["pruned_spurs"] for p in result.values()),
            "mincho_atlas_sha256":sha_file(atlas_path/"atlas.json"),"parts":result}
    out.parent.mkdir(parents=True,exist_ok=True)
    temporary=out.with_suffix(".gz.tmp")
    with temporary.open("wb") as raw,gzip.GzipFile(fileobj=raw,mode="wb",mtime=0) as stream:
        stream.write((json.dumps(data,ensure_ascii=False,separators=(",",":"))+"\n").encode())
    temporary.replace(out)
    print({key:value for key,value in data.items() if key!="parts"},flush=True)


def load_parts(path):
    with gzip.open(path,"rt",encoding="utf-8") as stream:
        return json.load(stream)


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("wada","library","atlas","out"):
        parser.add_argument(f"--{name}",type=Path,required=True)
    parser.add_argument("--jobs",type=int,default=20)
    args=parser.parse_args()
    generate_parts(args.wada,args.library,args.atlas,args.out,args.jobs)
