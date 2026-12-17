"""Layout Gothic centerlines and expand them with square or round terminals."""

from dataclasses import dataclass
from functools import lru_cache
from itertools import combinations

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage
from scipy.spatial import cKDTree
import shapely

from .geometry import VIEW_MIN, VIEW_SIDE, sample_path, simplify
from .gothic_parts import NOMINAL_RADIUS
from .mincho_fit import (AXES, FRAME_SIDES, GRID, align, bounds, dimensions, freeze,
                         guessed_boxes, join_layers, place, proportions, slices)
from .mincho_outline import important_topology


def endpoint_caps(lines, xy, radii):
    """Find shared ends and T-junctions before deciding which ends get a cap."""
    junctions = {}
    open_ends = np.ones((len(lines),2),dtype=bool)
    for index, points in enumerate(xy):
        if len(points)==1 or np.array_equal(points[0],points[-1]):
            continue
        for side,point in enumerate((points[0],points[-1])):
            next_point = points[1 if side==0 else -2]
            junctions.setdefault(tuple(point.round(4)),[]).append((index,side,next_point-point))
    joins = []
    single = []
    for point, ends in junctions.items():
        if len(ends)==1:
            single.append((point,ends[0]))
            continue
        for index,side,_ in ends:
            open_ends[index,side] = False
        joins.append((np.array(point),ends))

    if len(lines)>1 and single:
        points = shapely.points([point for point,_ in single])
        widths = np.array([radii[index] for _,(index,_,_) in single])
        tree = shapely.STRtree(lines)
        endpoints, targets = tree.query(points,predicate='dwithin',distance=np.minimum(widths*.32,3.5))
        for endpoint,target in zip(endpoints,targets,strict=True):
            _,(own,side,_) = single[endpoint]
            if target==own or len(xy[target])==1:
                continue
            projected = lines[target].project(points[endpoint])
            margin = min(radii[target]*.48,4.)
            if margin < projected < lines[target].length-margin:
                open_ends[own,side] = False
    return open_ends,joins


def expanded_paths(paths, rounded):
    lines, xy, radii = [], [], []
    for path in paths:
        points = path[:, :2]
        points = points[np.r_[True,np.any(points[1:]!=points[:-1],axis=1)]]
        radius = float(np.median(path[:, 2]))
        if len(points)==1 or np.ptp(points,axis=0).max()<.01:
            points = points[:1]
            x, y = points[0]
            if not rounded:
                yield shapely.box(x-radius, y-radius, x+radius, y+radius)
                continue
            lines.append(shapely.Point(x, y))
        else:
            lines.append(shapely.LineString(points))
        xy.append(points)
        radii.append(radius)
    if not lines:
        return
    active, joins = endpoint_caps(lines,xy,radii)
    cap = 'round' if rounded else 'square'
    join = 'round' if rounded else 'mitre'
    full = active.all(axis=1)
    for capped,cap_style in ((full,cap),(~full,'flat')):
        indices = np.nonzero(capped)[0]
        if len(indices):
            yield from shapely.buffer([lines[i] for i in indices],[radii[i] for i in indices],
                                      quad_segs=6,cap_style=cap_style,join_style=join,mitre_limit=1.5)
    # A connected end is only a join. Add cap geometry solely at free ends of
    # paths with one meeting endpoint, even when both incident strokes begin there.
    for index in np.nonzero(active.any(axis=1) & ~full)[0]:
        radius = radii[index]
        ordered = xy[index] if active[index,0] else xy[index][::-1]
        point = ordered[0]
        if rounded:
            yield shapely.Point(point).buffer(radius,quad_segs=6)
        else:
            inward = ordered[1]-point
            inward /= np.linalg.norm(inward)
            yield shapely.LineString((point-radius*inward,point+.05*inward)).buffer(radius,cap_style='flat')
    for point, ends in joins:
        for (first,_,a),(second,_,b) in combinations(ends,2):
            radius = min(radii[first],radii[second])
            a = a*min(1.,radius/np.linalg.norm(a))
            b = b*min(1.,radius/np.linalg.norm(b))
            if not np.allclose(a,b):
                turn = shapely.LineString((point+a,point,point+b))
                yield turn.buffer(radius,quad_segs=6,cap_style='flat',join_style=join,mitre_limit=1.5)


def stroke_mask(paths, size, rounded=False, sample=2):
    """Rasterize a union of constant-width strokes in design coordinates."""
    width = size*sample
    pitch = VIEW_SIDE/width
    canvas = Image.new("1", (width, width))
    # Draw each stroke independently so that holes only clear that stroke.
    destination = ImageDraw.Draw(canvas)
    for shape in expanded_paths(paths, rounded):
        polygons = shape.geoms if shape.geom_type == "MultiPolygon" else (shape,)
        for polygon in polygons:
            if polygon.is_empty:
                continue
            shell = np.rint((np.asarray(polygon.exterior.coords)-VIEW_MIN)/pitch-.5).astype(int)
            if not polygon.interiors:
                destination.polygon(list(map(tuple, shell)), fill=1)
                continue
            xy = shell.min(axis=0)
            tile = Image.new("1", tuple((shell.max(axis=0)-xy+1).tolist()))
            drawing = ImageDraw.Draw(tile)
            drawing.polygon(list(map(tuple, shell-xy)), fill=1)
            for ring in polygon.interiors:
                hole = np.rint((np.asarray(ring.coords)-VIEW_MIN)/pitch-.5).astype(int)-xy
                drawing.polygon(list(map(tuple, hole)), fill=0)
            canvas.paste(1, tuple(xy.tolist()), mask=tile)
    data = np.asarray(canvas).reshape(size,sample,size,sample)
    return data.sum(axis=(1,3)) > (sample**2 / 2) if sample > 1 else data[:,0,:,0]


@dataclass
class Asset:
    mask: np.ndarray
    paths: tuple


def local_asset(mask, paths):
    rect = bounds(mask)
    if rect is None:
        return None
    origin = np.array(rect[:2], dtype=float)-.5
    span = np.array(dimensions(rect), dtype=float)
    normalized = []
    for path in paths:
        result = path.copy()
        result[:, :2] = (result[:, :2]-origin)/span
        normalized.append(result)
    return Asset(mask[slices(rect)], tuple(normalized))


def component_asset(strokes):
    if not strokes:
        return None
    original = [np.asarray(s['samples'], dtype=float) for s in strokes]
    points = np.concatenate(original)[:, :2]
    lo, hi = points.min(axis=0), points.max(axis=0)
    scale = min(1.20, 320/max(hi-lo+20))
    paths = [np.column_stack(((path[:, :2]-(lo+hi)/2)*scale+200, path[:, 2]*scale)) for path in original]
    mask = stroke_mask(paths, GRID, sample=1)
    pixel_paths = [np.column_stack(((path[:, :2]-VIEW_MIN)*GRID/VIEW_SIDE-.5, source[:, 2]))
                   for path, source in zip(paths, original, strict=True)]
    return local_asset(mask, pixel_paths)


def inner_boxes(assets, op):
    """The nested layout prior uses only component shape and composition type."""
    lo, hi = 7, GRID-7
    size = hi-lo
    rect = (lo, lo, hi, hi)
    masks = [asset.mask for asset in assets]
    if op in AXES:
        horizontal = AXES[op] == 1
        cuts = lo + np.rint(np.r_[0., np.cumsum(proportions(masks, AXES[op]))]*size).astype(int)
        rects = []
        for a, b in zip(cuts[:-1], cuts[1:], strict=True):
            gap = int(len(assets)>1 and b-a>=6)
            rects.append((a+gap,lo,b-gap,hi) if horizontal else (lo,a+gap,hi,b-gap))
        return rects
    if op in FRAME_SIDES:
        top, bottom, left, right = FRAME_SIDES[op]
        inside = (lo+round(size*(.25 if left else .065)), lo+round(size*(.24 if top else .065)),
                  hi-round(size*(.24 if right else .065)), hi-round(size*(.21 if bottom else .065)))
        return [rect, *([inside]*(len(assets)-1))]
    if op == 'overlay-upper' and len(assets) == 2:
        return [rect, (lo+11,lo+14,hi-11,lo+54)]
    return [rect]*len(assets)


def place_axes(assets, rectangles):
    return [np.column_stack((path[:, :2]*np.array(dimensions(rect)) + np.array(rect[:2])-.5, path[:, 2]))
            for asset, rect in zip(assets, rectangles, strict=True) for path in asset.paths]


def fit_aspect(shape, rectangle):
    width,height = dimensions(rectangle)
    h,w = shape
    scale = min(width/w,height/h)
    actual_w,actual_h = max(2,round(w*scale)),max(2,round(h*scale))
    x,y = rectangle[0]+(width-actual_w)//2, rectangle[1]+(height-actual_h)//2
    return x,y,x+actual_w,y+actual_h


def similarity_changes(rect, step):
    x,y,r,b = rect
    w,h = dimensions(rect)
    for offset in (-step,step):
        yield x+offset,y,r+offset,b
        yield x,y+offset,r,b+offset
        change_w = round(offset*w/max(w,h))
        change_h = round(offset*h/max(w,h))
        yield x-change_w,y-change_h,r+change_w,b+change_h


class ComponentAxes:
    def __init__(self, components, *, similarity=False):
        self.leaves = {key: component_asset(value['strokes']) for key, value in components.items()}
        self.similarity = similarity

    @lru_cache(maxsize=2048)
    def coalesce(self, tree):
        if isinstance(tree, str):
            return self.leaves.get(tree)
        op, *children = tree
        assets = [self.coalesce(child) for child in children]
        if not assets or any(asset is None for asset in assets) or op == 'subtract':
            return None
        if op in ('mirror','rotate'):
            asset = assets[0]
            k = np.array((1, 0) if op == 'mirror' else (1, 1))
            mask = asset.mask[:, ::-1] if op == 'mirror' else asset.mask[::-1, ::-1]
            paths = tuple(np.column_stack((p[:, :2]*(1-2*k)+k,p[:, 2])) for p in asset.paths)
            return Asset(mask, paths)
        rects = inner_boxes(assets, op)
        if self.similarity:
            rects = [fit_aspect(asset.mask.shape,rect) for asset, rect in zip(assets,rects,strict=True)]
        if any(min(dimensions(rect))<1 for rect in rects):
            return None
        mask = np.logical_or.reduce([place(asset.mask,rect) for asset, rect in zip(assets,rects,strict=True)])
        return local_asset(mask, place_axes(assets, rects))

    def layers(self, tree):
        tree = freeze(tree)
        if isinstance(tree, str) or tree[0] in ('mirror','rotate','subtract'):
            return 'single', [self.coalesce(tree)]
        return tree[0], [self.coalesce(child) for child in tree[1:]]


def calibrated_radius(paths):
    values = np.concatenate([p[:, 2] for p in paths])
    return float(np.clip(np.quantile(values,.62),5.5,14.5))


def design_axes(assets, boxes, radius):
    pixel = place_axes(assets, boxes)
    pitch = VIEW_SIDE/GRID
    for path in pixel:
        path[:, :2] = (path[:, :2]+.5)*pitch + VIEW_MIN
        path[:, 2] = np.clip(radius*np.clip(path[:, 2]/NOMINAL_RADIUS,.74,1.18),3.5,15.)
    return pixel


def fit_axes(tree, library, target, radius, rules):
    op, assets = library.layers(tree)
    if any(asset is None for asset in assets):
        return None
    rect = bounds(target)
    shapes = [a.mask for a in assets]
    if rect is None:
        return None
    guessed = guessed_boxes(target, rect, shapes, op, rules)
    if any(min(dimensions(box))<2 for box in guessed):
        return None
    if library.similarity:
        guessed = [fit_aspect(shape.shape,box) for shape,box in zip(shapes,guessed,strict=True)]
        fitted, tiles = align(target, shapes, guessed,candidates=similarity_changes)
    else:
        fitted, tiles = align(target, shapes, guessed)
    return (design_axes(assets, guessed, radius), design_axes(assets, fitted, radius),
            join_layers(fitted, tiles, target.shape))


class AxisIndex:
    """The tangent test suppresses snapping a horizontal stroke to a vertical stroke."""

    def __init__(self, paths):
        traces = [self.sample(path) for path in paths]
        self.points = np.concatenate([xy for xy,_ in traces])
        self.tangents = np.concatenate([v for _,v in traces])
        self.tree = cKDTree(self.points)

    @staticmethod
    def sample(path):
        points = np.array(list(sample_path(path, 3.0)))[:, :2]
        tangent = np.zeros_like(points)
        if len(points)>1:
            tangent[1:] = points[1:]-points[:-1]
            tangent[0] = tangent[1]
        norm = np.linalg.norm(tangent,axis=1,keepdims=True)
        return points, np.divide(tangent,norm,out=np.zeros_like(tangent),where=norm>1e-8)

    def move(self, paths, limit, fraction, reach, *, pin_ends=True):
        moved = []
        straight = []
        shared = {}
        support = total = 0
        for path in paths:
            # Keep shared graph endpoints fixed. A tangent-dependent choice must
            # never tear apart two edges that reach the same junction.
            if len(path)>1:
                spans = np.linalg.norm(np.diff(path[:, :2], axis=0), axis=1)
                dense = np.vstack([np.linspace(a,b,max(1,int(np.ceil(span/3))),endpoint=False)
                                   for a,b,span in zip(path[:-1], path[1:], spans, strict=True)] + [path[-1:]])
            else:
                dense = path.copy()
            xy = dense[:, :2]
            tangent = np.gradient(xy, axis=0) if len(xy)>1 else np.zeros_like(xy)
            norm = np.linalg.norm(tangent,axis=1,keepdims=True)
            tangent = np.divide(tangent,norm,out=np.zeros_like(tangent),where=norm>1e-8)
            dist, candidates = self.tree.query(xy,k=min(7,len(self.points)))
            dist, candidates = dist.reshape(len(xy),-1), candidates.reshape(len(xy),-1)
            agreement = np.abs(np.einsum('ijk,ik->ij',self.tangents[candidates],tangent))
            dot = (norm[:,0]==0)[:,None] | (np.linalg.norm(self.tangents[candidates],axis=2)==0)
            compatible = (agreement>=.78) | dot
            best = np.argmin(np.where(compatible,dist,np.inf),axis=1)
            rows = np.arange(len(xy))
            nearest = dist[rows,best]
            valid = compatible[rows,best] & (nearest<=reach)
            support += np.count_nonzero(valid)
            total += len(xy)
            direction = self.points[candidates[rows,best]]-xy
            amount = np.minimum(fraction,limit/np.maximum(nearest,1e-8)) * valid
            delta = direction*amount[:,None]
            if len(xy)>2:
                delta = ndimage.gaussian_filter1d(delta,1.28,axis=0,mode='nearest')
            if len(path)==2 and len(xy)>=6 and not pin_ends:
                # A whole straight stroke can tilt or translate after fitting.
                # Quantized medial samples must not turn it into many short bends.
                edge_count = max(2,len(xy)//5)
                delta = np.linspace(np.median(delta[:edge_count],axis=0),
                                    np.median(delta[-edge_count:],axis=0),len(xy))
            if len(xy)>1 and pin_ends:
                delta[[0,-1]] = 0
            if len(xy)>1 and not pin_ends:
                for index in (0,len(xy)-1):
                    key = tuple(xy[index].round(4))
                    shared.setdefault(key,[]).append((dense,index,xy[index].copy()))
            dense[:, :2] += delta
            moved.append(dense)
            straight.append(len(path)==2 and not pin_ends)
        for endpoints in shared.values():
            if len(endpoints)>1:
                delta = np.mean([path[index,:2]-before for path,index,before in endpoints],axis=0)
                for path,index,before in endpoints:
                    path[index,:2] = before+delta
        return [path[[0,-1]] if linear else simplify(path,.35 if pin_ends else .52)
                for path,linear in zip(moved,straight,strict=True)], support/max(total,1)


def corner_rounding(mask, radius):
    """Round medial reconstructions, with a topology-preserving radius backoff."""
    target_topology = important_topology(mask)
    area = mask.sum()
    for size in range(radius,0,-1):
        index = np.arange(-size,size+1)
        disk = index[:,None]**2+index[None,:]**2 <= size**2
        opened = ndimage.binary_opening(mask,structure=disk)
        closed = ndimage.binary_closing(opened,structure=np.array([[0,1,0],[1,1,1],[0,1,0]]))
        for candidate in (closed, opened):
            if candidate.sum()>=.92*area and important_topology(candidate)==target_topology:
                return candidate
    return mask
