"""Move quadratic TrueType points without replacing the original contour topology."""

from array import array
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageDraw
from fontTools.ttLib.tables._g_l_y_f import Glyph, GlyphCoordinates
from fontTools.ttLib.tables.ttProgram import Program
from scipy import ndimage

from .geometry import VIEW_MIN, VIEW_SIDE
from .mincho_fit import GRID, iou


CHECK_GRID = 144
FINE_WEIGHT_GRID = 224
REGULAR_LIMIT = (1.8, 1.15)
ASSEMBLY_FLOOR = .32
REGULAR_FLOOR = .935
WEIGHTS = {"Light": (300, -2.2, -.78), "Regular": (400, 0., 0.), "SemiBold": (600, 3.8, 1.48)}


@dataclass
class Outline:
    points: np.ndarray
    ends: list
    flags: np.ndarray
    ascent: int
    scale: float

    @classmethod
    def from_font(cls, font, name):
        glyph = font["glyf"][name]
        coords, ends, flags = glyph.getCoordinates(font["glyf"])
        return cls(np.array(coords, dtype=float).reshape(-1, 2), list(ends), np.array(flags),
                   font["OS/2"].usWinAscent, 400/font["head"].unitsPerEm)

    def glyph(self, points):
        glyph = Glyph()
        glyph.coordinates = GlyphCoordinates(np.rint(points).astype(int).tolist())
        glyph.flags = array("B", [int(flag) & 0x41 for flag in self.flags])
        glyph.endPtsOfContours = self.ends
        glyph.numberOfContours = len(self.ends)
        glyph.program = Program()
        glyph.program.fromBytecode([])
        return glyph

    def pixel_space(self, points, size):
        coords = points.copy()
        coords[:, 1] = self.ascent - coords[:, 1]
        return (coords*self.scale - VIEW_MIN) * (size/VIEW_SIDE) - .5


class Curves:
    """Reusable sparse quadratic sampling for the source and all its variants."""

    def __init__(self, outline):
        self.outline = outline
        self.midpoints = []
        self.maps = []
        start = 0
        for stop in outline.ends:
            indices = list(range(start,stop+1))
            first, last = indices[0], indices[-1]
            is_on = outline.flags & 1
            if is_on[first]:
                cursor = first
                indices = indices[1:]
            elif is_on[last]:
                cursor = last
                indices = indices[:-1]
            else:
                cursor = self.midpoint(first,last)
            origin = cursor
            controls = [(cursor,cursor,cursor)]
            params = [0.]
            ring = [*indices, origin]
            pos = 0
            while pos < len(ring):
                point = ring[pos]
                if point >= len(is_on) or is_on[point]:
                    controls.append((point,point,point))
                    params.append(0.)
                    cursor = point
                    pos += 1
                else:
                    nxt = ring[pos+1]
                    is_next_on = nxt >= len(is_on) or is_on[nxt]
                    dest = nxt if is_next_on else self.midpoint(point,nxt)
                    controls.extend([(cursor,point,dest)]*5)
                    params.extend([.2,.4,.6,.8,1.])
                    cursor = dest
                    pos += 2 if is_next_on else 1
            curve = self.resolve_controls(controls, params)
            self.maps.append(curve)
            start = stop+1

    def midpoint(self,a,b):
        result = len(self.outline.points)+len(self.midpoints)
        self.midpoints.append((a,b))
        return result

    @staticmethod
    def resolve_controls(controls, params):
        t = np.array(params)
        return np.array(controls), np.column_stack(((1-t)**2, 2*t*(1-t), t*t))

    def raster(self, points, size=GRID):
        if self.midpoints:
            points = np.vstack((points,points[np.array(self.midpoints)].mean(axis=1)))
        coords = self.outline.pixel_space(points,size)
        accum = np.zeros((size,size), dtype=np.int16)
        for indices,coefficients in self.maps:
            positions = np.sum(coords[indices] * coefficients[:,:,None], axis=1)
            x,y = positions.T
            twice_area = np.dot(x,np.roll(y,-1))-np.dot(y,np.roll(x,-1))
            if abs(twice_area) < 1e-8:
                continue
            bitmap = Image.new("1",(size,size))
            ImageDraw.Draw(bitmap).polygon(list(map(tuple,positions)), fill=1)
            mask = np.asarray(bitmap)
            if twice_area > 0:
                accum += mask
            else:
                accum -= mask
        return accum != 0


def important_topology(mask):
    def count(ink, connectivity, min_area):
        labels, n = ndimage.label(ink, structure=ndimage.generate_binary_structure(2, connectivity))
        areas = np.bincount(labels.ravel(), minlength=n+1)
        return int(np.count_nonzero(areas[1:] >= min_area))
    # Isolated one-pixel raster artifacts are below the verification scale.
    return count(mask, 2, 3), count(~np.pad(mask,1), 1, 4)-1


def outward(points, ends, axes=(1.,1.)):
    """Anisotropic left normals with a limited bisector at corners."""
    normals = np.zeros_like(points)
    start = 0
    ratios = np.asarray(axes)
    for end in ends:
        xy = points[start:end+1]/ratios
        after = np.roll(xy,-1,axis=0)-xy
        before = xy-np.roll(xy,1,axis=0)
        directions = []
        for direction in (before,after):
            length = np.linalg.norm(direction,axis=1)
            unit = np.divide(direction,length[:,None],out=np.zeros_like(direction),where=length[:,None]>1e-9)
            directions.append(np.column_stack((-unit[:,1],unit[:,0])))
        n1,n2 = directions
        both = (n1*n2).sum(axis=1)
        denom = np.maximum(1+both,.72)
        normals[start:end+1] = (n1+n2)/denom[:,None] * ratios
        start = end+1
    return normals


def sdf(mask):
    return ndimage.distance_transform_edt(mask)-ndimage.distance_transform_edt(~mask)


def contour_regular(outline, curves, fit, source_fit, source_check, topology):
    original = outline.points
    if fit.fitted is None:
        return original, "reference-missing-part", 1., 0.
    if fit.shaped_iou < ASSEMBLY_FLOOR:
        return original, "reference-low-fit", 1., 0.
    sample = outline.pixel_space(original, GRID)
    delta = ndimage.map_coordinates(sdf(fit.fitted)-sdf(source_fit), sample[:,::-1].T,
                                    order=1, mode="constant", cval=0.)
    normals = outward(original,outline.ends,np.array(REGULAR_LIMIT)/outline.scale)
    confidence = np.clip(.52+(fit.shaped_iou-ASSEMBLY_FLOOR)*1.2,.52,1.)
    mag = np.tanh(delta*.54)*confidence
    proposed = normals*mag[:,None]
    for amount in (1.,.55,.28):
        moved = np.rint(original + amount*proposed)
        if np.array_equal(moved,original):
            return original, "reference-subunit", 1., 0.
        raster = curves.raster(moved,CHECK_GRID)
        match = iou(raster,source_check)
        if match >= REGULAR_FLOOR and important_topology(raster) == topology:
            return moved, "component-fit", match, float(np.max(np.linalg.norm(moved-original,axis=1))*outline.scale)
    return original, "reference-topology-guard", 1., 0.


def contour_weight(outline, curves, base, mask, topology, name):
    _, dx, dy = WEIGHTS[name]
    if name == "Regular":
        return base, 1., 1.
    width = np.abs([dx,dy])/outline.scale
    offset = np.sign(dx)*outward(base,outline.ends,width)
    pixels = int(mask.sum())
    for amount in (1., .72, .48, .28, .16):
        moved = np.rint(base + amount*offset)
        if np.array_equal(moved,base):
            return base, 0., 1.
        raster = curves.raster(moved,CHECK_GRID)
        ratio = int(raster.sum())/pixels
        if ((dx < 0 and .72 <= ratio <= 1.002) or (dx > 0 and .998 <= ratio <= 1.37)):
            if important_topology(raster) == topology:
                return moved, amount, ratio
    # Very small gaps may appear connected on the coarse grid even when the
    # underlying curves keep an open channel. Try again at a finer grid.
    fine_base = curves.raster(base,FINE_WEIGHT_GRID)
    fine_area = int(fine_base.sum())
    fine_topology = important_topology(fine_base)
    for amount in (.72, .48, .28, .16):
        moved = np.rint(base + amount*offset)
        if np.array_equal(moved,base):
            break
        raster = curves.raster(moved,FINE_WEIGHT_GRID)
        ratio = int(raster.sum())/fine_area
        if ((dx < 0 and .72 <= ratio < 1.) or (dx > 0 and 1. < ratio <= 1.37)):
            if important_topology(raster) == fine_topology:
                return moved, amount, ratio
    return base, 0., 1.
