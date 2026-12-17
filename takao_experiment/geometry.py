"""Read unhinted font outlines and reconstruct them with a medial graph."""

from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

import numpy as np
from fontTools.pens.basePen import BasePen
from fontTools.ttLib import TTFont
from scipy import ndimage
from scipy.spatial import cKDTree
from skimage.draw import polygon
from skimage.measure import find_contours
from skimage.morphology import medial_axis


VIEW_MIN = -24.0
VIEW_SIDE = 448.0


def flatten_bezier(points, tolerance=0.12):
    """Return interior samples and the end, bounding the flatness at each subdivision."""
    chord = np.linalg.norm(points[-1] - points[0])
    control_length = np.linalg.norm(np.diff(points, axis=0), axis=1).sum()
    t = np.linspace(0, 1, len(points))[:, None]
    linear = points[0] + t * (points[-1] - points[0])
    if control_length - chord <= tolerance and np.linalg.norm(points - linear, axis=1).max() <= tolerance:
        return [points[-1]]
    levels = [points]
    for _ in range(len(points) - 1):
        levels.append((levels[-1][:-1] + levels[-1][1:]) / 2)
    left = np.array([level[0] for level in levels])
    right = np.array([level[-1] for level in reversed(levels)])
    return flatten_bezier(left, tolerance) + flatten_bezier(right, tolerance)


class OutlinePen(BasePen):
    def __init__(self, glyph_set, scale, ascent):
        super().__init__(glyph_set)
        self.scale = scale
        self.ascent = ascent
        self.contours = []
        self.current = []

    def design_point(self, point):
        x, y = point
        return np.array([x, self.ascent - y]) * self.scale

    def _moveTo(self, point):
        self.current = [self.design_point(point)]

    def _lineTo(self, point):
        self.current.append(self.design_point(point))

    def _qCurveToOne(self, control, end):
        coords = [self.current[-1], self.design_point(control), self.design_point(end)]
        self.current.extend(flatten_bezier(np.array(coords)))

    def _curveToOne(self, control1, control2, end):
        coords = [self.current[-1], *map(self.design_point, (control1, control2, end))]
        self.current.extend(flatten_bezier(np.array(coords)))

    def _closePath(self):
        if len(self.current) >= 3:
            self.contours.append(np.array(self.current))
        self.current = []

    def _endPath(self):
        if self.current:
            raise ValueError("Unexpected open font outline")


class Typeface:
    def __init__(self, path: Path):
        self.font = TTFont(path)
        self.cmap = self.font.getBestCmap()
        self.glyph_set = self.font.getGlyphSet()
        self.upm = self.font["head"].unitsPerEm
        # The Windows ascender places the top of the Japanese em near y=0.
        self.ascent = self.font["OS/2"].usWinAscent if "OS/2" in self.font else self.font["hhea"].ascent

    def contours(self, character):
        name = self.cmap[ord(character)]
        pen = OutlinePen(self.glyph_set, 400.0 / self.upm, self.ascent)
        self.glyph_set[name].draw(pen)
        return name, pen.contours


def rasterize(contours, size):
    pitch = VIEW_SIDE / size
    winding = np.zeros((size, size), dtype=np.int16)
    for contour in contours:
        xs, ys = ((contour - VIEW_MIN) / pitch - 0.5).T
        signed_area = np.dot(xs, np.roll(ys, -1)) - np.dot(ys, np.roll(xs, -1))
        if signed_area:
            rr, cc = polygon(ys, xs, winding.shape)
            winding[rr, cc] += 1 if signed_area > 0 else -1
    return winding != 0


def simplify(path, tolerance):
    """Simplify coordinates, including the radius coordinate if present."""
    keep = {0, len(path) - 1}
    todo = [(0, len(path) - 1)]
    while todo:
        start, end = todo.pop()
        if end - start < 2:
            continue
        line = path[end] - path[start]
        offsets = path[start + 1:end] - path[start]
        norm_squared = line @ line
        if norm_squared:
            t = np.clip(offsets @ line / norm_squared, 0, 1)
            offsets = offsets - t[:, None] * line
        distances = np.linalg.norm(offsets, axis=1)
        pivot = int(np.argmax(distances))
        if distances[pivot] > tolerance:
            split = start + 1 + pivot
            keep.add(split)
            todo.extend(((start, split), (split, end)))
    return path[sorted(keep)]


NEIGHBORS = ((0, 1), (0, -1), (1, 0), (-1, 0), (1, 1), (1, -1), (-1, 1), (-1, -1))


def pixel_graph(axis):
    pixels = {tuple(pixel) for pixel in np.argwhere(axis)}
    adjacent = {}
    for row, col in sorted(pixels):
        neighbors = []
        for dy, dx in NEIGHBORS:
            other = row + dy, col + dx
            # A diagonal at a right-angle elbow would add a spurious triangle.
            redundant = dy and dx and ((row + dy, col) in pixels or (row, col + dx) in pixels)
            if other in pixels and not redundant:
                neighbors.append(other)
        adjacent[(row, col)] = neighbors
    nodes = {pixel for pixel, neighbors in adjacent.items() if len(neighbors) != 2}
    visited = set()
    paths = []

    def trace(start, next_pixel):
        path = [start, next_pixel]
        visited.add(tuple(sorted((start, next_pixel))))
        while path[-1] not in nodes and path[-1] != start:
            successor = next(p for p in adjacent[path[-1]] if p != path[-2])
            visited.add(tuple(sorted((path[-1], successor))))
            path.append(successor)
        return path

    for pixel in sorted(nodes):
        for neighbor in adjacent[pixel]:
            if tuple(sorted((pixel, neighbor))) not in visited:
                paths.append(trace(pixel, neighbor))
    for pixel in adjacent:
        # A component made exclusively of degree-two pixels is a loop.
        for neighbor in adjacent[pixel]:
            if tuple(sorted((pixel, neighbor))) not in visited:
                nodes.add(pixel)
                paths.append(trace(pixel, neighbor))
    return sorted(nodes), paths, adjacent


@dataclass
class MedialGraph:
    nodes: np.ndarray
    degrees: list
    edges: list
    paths: list

    def to_json(self):
        return {
            "nodes": [{"xyr": coords.round(3).tolist(), "degree": degree}
                      for coords, degree in zip(self.nodes, self.degrees, strict=True)],
            "edges": [{"nodes": list(edge), "samples": path.round(3).tolist()}
                      for edge, path in zip(self.edges, self.paths, strict=True)],
        }

    @cached_property
    def drawing_paths(self):
        return self.paths + [self.nodes[i:i + 1] for i, degree in enumerate(self.degrees) if degree == 0]


def extract_medial(mask):
    # Background padding keeps the axis at a clipped edge well defined.
    axis, distance = medial_axis(np.pad(mask, 1), return_distance=True, rng=0)
    axis = axis[1:-1, 1:-1]
    distance = distance[1:-1, 1:-1]
    pitch = VIEW_SIDE / mask.shape[0]
    nodes, pixel_paths, adjacent = pixel_graph(axis)
    node_index = {node: index for index, node in enumerate(nodes)}

    def coordinates(sequence):
        rr, cc = np.asarray(sequence, dtype=np.int64).reshape(-1, 2).T
        return np.column_stack(((cc + 0.5) * pitch + VIEW_MIN, (rr + 0.5) * pitch + VIEW_MIN,
                                np.maximum(distance[rr, cc] - 0.45, 0.5) * pitch))

    return MedialGraph(coordinates(nodes), [len(adjacent[node]) for node in nodes],
                       [(node_index[path[0]], node_index[path[-1]]) for path in pixel_paths],
                       [simplify(coordinates(path), pitch * 0.40) for path in pixel_paths])


def sample_path(points, step):
    """Linearly interpolate samples by arclength in the first two coordinates."""
    if len(points) <= 1:
        return points.copy()
    lengths = np.r_[0, np.cumsum(np.linalg.norm(np.diff(points[:, :2], axis=0), axis=1))]
    count = int(np.ceil(lengths[-1] / step))
    if not count:
        return points[:1].copy()
    at = np.linspace(0, lengths[-1], count + 1)
    return np.column_stack([np.interp(at, lengths, axis) for axis in points.T])


def rebuild_mask(paths, size):
    mask = np.zeros((size, size), dtype=bool)
    pitch = VIEW_SIDE / size
    for path in paths:
        samples = sample_path(path, 0.50 * pitch)
        for x, y, radius in samples:
            col, row = (x - VIEW_MIN) / pitch - 0.5, (y - VIEW_MIN) / pitch - 0.5
            radius = max(radius / pitch, 0.5)
            lo_x, hi_x = max(int(np.ceil(col - radius)), 0), min(int(np.floor(col + radius)) + 1, size)
            lo_y, hi_y = max(int(np.ceil(row - radius)), 0), min(int(np.floor(row + radius)) + 1, size)
            if lo_x < hi_x and lo_y < hi_y:
                rr, cc = np.ogrid[lo_y:hi_y, lo_x:hi_x]
                mask[lo_y:hi_y, lo_x:hi_x] |= (cc - col) ** 2 + (rr - row) ** 2 <= radius ** 2
    return mask


def mask_contours(mask, tolerance=0.55):
    pitch = VIEW_SIDE / mask.shape[0]
    return [simplify((path[:, ::-1] - 0.5) * pitch + VIEW_MIN, tolerance)
            for path in find_contours(np.pad(mask, 1), 0.5)]


def topology(mask):
    cross = ndimage.generate_binary_structure(2, 1)
    holes = ndimage.label(~np.pad(mask, 1), structure=cross)[1] - 1
    return [int(ndimage.label(mask, structure=np.ones((3, 3)))[1]), int(holes)]


def compare_masks(expected, generated):
    intersection = np.count_nonzero(expected & generated)
    target_count = np.count_nonzero(expected)
    generated_count = np.count_nonzero(generated)
    border_left = np.argwhere(expected & ~ndimage.binary_erosion(expected))
    border_right = np.argwhere(generated & ~ndimage.binary_erosion(generated))
    border_distances = np.r_[cKDTree(border_left).query(border_right)[0],
                             cKDTree(border_right).query(border_left)[0]] * (VIEW_SIDE / expected.shape[0])
    return {"iou": intersection / (target_count + generated_count - intersection),
            "miss": 1 - intersection / target_count, "excess": 1 - intersection / generated_count,
            "boundary_p95": float(np.percentile(border_distances, 95)),
            "target_topology": topology(expected), "generated_topology": topology(generated)}
