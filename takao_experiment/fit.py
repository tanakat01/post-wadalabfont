"""Fit ordered legacy components to medial-axis samples with nested shape models."""

from dataclasses import dataclass

import numpy as np
from scipy.linalg import lstsq
from scipy.spatial import cKDTree

from .geometry import sample_path


MODELS = ("move", "uniform", "scale", "affine", "warp")
DIRECTION_WEIGHT = 5.0
MATCH_STEP = 5.5


def path_samples(path, step=MATCH_STEP):
    """Return spatial samples and doubled-angle tangents, insensitive to path direction."""
    points = sample_path(path, step)[:, :2]
    if len(points) == 1:
        return points, np.zeros((1, 2))
    ahead = np.r_[np.arange(1, len(points)), len(points) - 1]
    behind = np.r_[0, np.arange(len(points) - 1)]
    dx, dy = (points[ahead] - points[behind]).T
    squared = np.maximum(dx ** 2 + dy ** 2, 1e-9)
    return points, np.column_stack(((dx ** 2 - dy ** 2) / squared, 2 * dx * dy / squared))


def target_samples(graph, dense=False):
    samples = []
    for (start, end), path in zip(graph.edges, graph.paths, strict=True):
        length = np.linalg.norm(np.diff(path[:, :2], axis=0), axis=1).sum()
        terminal = graph.degrees[start] == 1 or graph.degrees[end] == 1
        # Keep serif and spur samples in the reconstruction, but reduce them during fitting.
        if terminal and length < max(8, float(path[:, 2].max()) * 1.35) and not dense:
            continue
        samples.append(path_samples(path, 3.0 if dense else MATCH_STEP))
    for i, degree in enumerate(graph.degrees):
        if degree == 0:
            samples.append(path_samples(graph.nodes[i:i + 1]))
    if not samples:
        samples = [path_samples(path) for path in graph.drawing_paths]
    points = np.concatenate([entry[0] for entry in samples])
    tangents = np.concatenate([entry[1] for entry in samples])
    # A vertex shared by several edges is counted once.
    _, unique = np.unique(points.round(3), axis=0, return_index=True)
    return points[unique], tangents[unique]


def axes(path):
    du, dv = path.T
    u, v = np.clip(du + 0.5, 0, 1), np.clip(dv + 0.5, 0, 1)
    # The first two fields move interior x/y bands while keeping their outer faces fixed.
    # The last two allow top/bottom or left/right bands to change their spans independently.
    return du, dv, 4 * u * (1 - u), 4 * v * (1 - v), du * (v ** 2 - 0.25), dv * (u ** 2 - 0.25)


@dataclass
class FitPart:
    reference: str
    paths: list
    points: np.ndarray
    tangents: np.ndarray
    midpoint: np.ndarray
    extent: np.ndarray
    anchor: np.ndarray
    seed_spans: np.ndarray

    def normalized(self, points):
        return (points - self.midpoint) / self.extent


def prepare(glyph, target, normalize_seed=True):
    legacy_paths = [part.centerlines() for part in glyph.parts]
    transformed_paths = []
    for paths, affine in zip(legacy_paths, glyph.placements, strict=True):
        matrix = affine[:4].reshape(2, 2)
        transformed_paths.append([path @ matrix + affine[4:] for _, path in paths])
    source_bounds = np.percentile(np.concatenate([p for paths in transformed_paths for p in paths]),
                                  [0, 100], axis=0)
    target_bounds = np.percentile(target, [1, 99], axis=0)
    # Use a common diagnostics coordinate frame. This rescales the legacy *initial placement*.
    frame_gain = np.clip(np.diff(target_bounds, axis=0)[0] / np.maximum(np.diff(source_bounds, axis=0)[0], 1),
                         0.75, 1.30) if normalize_seed else np.ones(2)
    frame_shift = target_bounds.mean(axis=0) - source_bounds.mean(axis=0) * frame_gain if normalize_seed else np.zeros(2)
    parts = []
    for legacy, paths, placed in zip(glyph.parts, legacy_paths, transformed_paths, strict=True):
        src = np.concatenate([path for _, path in paths])
        transformed = np.concatenate(placed) * frame_gain + frame_shift
        samples = [path_samples(path) for _, path in paths]
        minimum, maximum = src.min(axis=0), src.max(axis=0)
        lo, hi = transformed.min(axis=0), transformed.max(axis=0)
        parts.append(FitPart(legacy.expression, paths, np.concatenate([s[0] for s in samples]),
                             np.concatenate([s[1] for s in samples]), (minimum + maximum) / 2,
                             np.maximum(maximum - minimum, 1), (lo + hi) / 2, np.maximum(hi - lo, 1)))
    return parts


@dataclass
class LinearPart:
    part: FitPart
    model: str
    prior: np.ndarray
    low: np.ndarray
    high: np.ndarray
    penalty: np.ndarray

    def basis(self, points):
        du, dv, mid_x, mid_y, tier_x, tier_y = axes(self.part.normalized(points))
        design = np.zeros((len(points), 2, len(self.prior)))
        design[:, 0, 0] = design[:, 1, 1] = 1
        fixed = np.zeros((len(points), 2))
        if self.model == "move":
            fixed[:] = points - self.part.midpoint
        elif self.model == "uniform":
            design[:, 0, 2], design[:, 1, 2] = (points - self.part.midpoint).T / self.part.extent.max()
        else:
            design[:, 0, 2], design[:, 1, 3] = du, dv
        if self.model in {"affine", "warp"}:
            design[:, 0, 4], design[:, 1, 5] = dv, du
        if self.model == "warp":
            design[:, 0, 6], design[:, 1, 7] = mid_x, mid_y
            design[:, 0, 8], design[:, 1, 9] = tier_x, tier_y
        return design, fixed

    def transform(self, points, values):
        basis, fixed = self.basis(points)
        return basis @ values + fixed

    def monotone(self, values):
        if self.model not in {"affine", "warp"}:
            return True
        if self.model == "affine":
            return values[2] * values[3] - values[4] * values[5] > 0
        u, v = np.meshgrid(np.linspace(0, 1, 9), np.linspace(0, 1, 9))
        dxx = values[2] + (4 - 8 * u) * values[6] + (v ** 2 - 0.25) * values[8]
        dxy = values[4] + (u - 0.5) * 2 * v * values[8]
        dyx = values[5] + (v - 0.5) * 2 * u * values[9]
        dyy = values[3] + (4 - 8 * v) * values[7] + (u ** 2 - 0.25) * values[9]
        jacobian = dxx * dyy - dxy * dyx
        return bool((dxx > values[2] * 0.30).all() and (dyy > values[3] * 0.30).all()
                    and (jacobian > values[2] * values[3] * 0.24).all())


def linear_model(part, model, previous=None):
    anchor, span = part.anchor, part.seed_spans
    start = list(anchor)
    low = list(anchor - 0.15 * 400)
    high = list(anchor + 0.15 * 400)
    penalty = [0.055, 0.055]
    if model == "uniform":
        direction = part.extent / part.extent.max()
        uniform_span = float((direction @ span) / (direction @ direction))
        start += [uniform_span]
        low += [max(12., uniform_span * 0.55)]
        high += [uniform_span * 1.6 + 25.]
        penalty += [0.075]
    elif model != "move":
        start += list(span)
        low += list(np.maximum(span * 0.52, 0.5))
        high += list(span * 1.65 + 18)
        penalty += [0.085, 0.085]
    if model in {"affine", "warp"}:
        start += [0., 0.]
        shear_bound = np.minimum(span * 0.29 + 7, 52)
        low += list(-shear_bound)
        high += list(shear_bound)
        penalty += [0.075, 0.075]
    if model == "warp":
        start += [0., 0., 0., 0.]
        mid_bound = np.minimum(span * 0.15, 23)
        tier_bound = np.minimum(span * 0.24, 62)
        low += list(-np.r_[mid_bound, tier_bound])
        high += list(np.r_[mid_bound, tier_bound])
        penalty += [0.14, 0.14, 0.11, 0.11]
    linear = LinearPart(part, model, np.array(start), np.array(low), np.array(high), np.array(penalty))
    initial = linear.prior.copy()
    if previous is not None:
        initial[:len(previous)] = previous
    return linear, np.clip(initial, linear.low, linear.high)


def direction_features(points, tangents):
    return np.column_stack((points, DIRECTION_WEIGHT * tangents))


def symmetric_score(source, target):
    fwd = cKDTree(target).query(source)[0]
    back = cKDTree(source).query(target)[0]
    return {"symmetric_mean": float((fwd.mean() + back.mean()) / 2),
            "symmetric_rms": float(np.sqrt(((fwd ** 2).mean() + (back ** 2).mean()) / 2)),
            "p95": float(np.percentile(np.r_[fwd, back], 95)),
            "recall_at_8": float((back <= 8).mean()), "precision_at_8": float((fwd <= 8).mean())}


def robust_weights(residual, scale):
    return 1.0 / np.sqrt(1.0 + (np.linalg.norm(residual, axis=1) / scale) ** 2)


def fit_model(parts, target, tangents, model, initialization=None, fixed_warps=None, iterations=33):
    """Use deterministic bidirectional ICP with robust weights and per-part bound constraints."""
    previous = initialization if initialization is not None else [None] * len(parts)
    linears, values = map(list, zip(*(linear_model(part, model, initial)
                                     for part, initial in zip(parts, previous, strict=True))))
    mapping = [linear.basis(part.points) for linear, part in zip(linears, parts, strict=True)]
    split_at = np.cumsum([len(part.points) for part in parts])
    target_tree = cKDTree(direction_features(target, tangents))
    source_tangents = np.concatenate([part.tangents for part in parts])
    fixed_masks = [np.ones(len(value), dtype=bool) for value in values]
    if fixed_warps is not None:
        for i, fixed in enumerate(fixed_warps):
            fixed_masks[i][6:] = False
            values[i][6:] = np.clip(fixed, linears[i].low[6:], linears[i].high[6:])
    best = None
    best_energy = np.inf
    for iteration in range(iterations + 1):
        transformed = np.concatenate([b @ v + fixed for (b, fixed), v in zip(mapping, values, strict=True)])
        source_features = direction_features(transformed, source_tangents)
        fwd = target_tree.query(source_features)[1]
        rev = cKDTree(source_features).query(direction_features(target, tangents))[1]
        d1 = np.linalg.norm(transformed - target[fwd], axis=1)
        d2 = np.linalg.norm(transformed[rev] - target, axis=1)
        scale = 13.
        energy = np.sqrt(1 + (d1 / scale) ** 2).mean() + np.sqrt(1 + (d2 / scale) ** 2).mean()
        energy += 0.001 * sum(np.mean((linear.penalty * (v - linear.prior)) ** 2)
                              for linear, v in zip(linears, values, strict=True))
        if energy < best_energy and all(linear.monotone(v) for linear, v in zip(linears, values, strict=True)):
            best_energy = energy
            best = [value.copy() for value in values]
        if iteration == iterations:
            break
        for i, ((design, offset), linear, value, free) in enumerate(zip(mapping, linears, values, fixed_masks, strict=True)):
            a = int(split_at[i - 1]) if i else 0
            b = int(split_at[i])
            target_in_part = np.nonzero((rev >= a) & (rev < b))[0]
            si = np.r_[np.arange(b - a), rev[target_in_part] - a]
            ti = np.r_[fwd[a:b], target_in_part]
            residual = transformed[si + a] - target[ti]
            confidence = robust_weights(residual, scale)
            confidence[b - a:] *= 0.85 * len(transformed) / len(target)
            indexed = design[si]
            observations = target[ti] - offset[si] - indexed[:, :, ~free] @ value[~free]
            weights = np.sqrt(confidence)[:, None]
            strength = np.sqrt(b - a) * linear.penalty[free]
            system = np.vstack(((indexed[:, :, free] * weights[:, :, None]).reshape(-1, free.sum()), np.diag(strength)))
            rhs = np.r_[(observations * weights).ravel(), strength * linear.prior[free]]
            update = value.copy()
            update[free] = lstsq(system, rhs, lapack_driver="gelsy")[0]
            update = np.clip(update, linear.low, linear.high)
            for _ in range(7):
                if linear.monotone(update):
                    values[i] = update
                    break
                update = (update + value) / 2
    if best is None:
        # A fixed field may be infeasible in a narrow slot. Reduce it continuously.
        if fixed_warps is not None:
            return fit_model(parts, target, tangents, model, initialization,
                             [field * 0.5 if np.max(np.abs(field)) > 0.1 else np.zeros_like(field)
                              for field in fixed_warps], iterations)
        raise RuntimeError(f"No valid {model} fit")
    return linears, best


def transformed_paths(linears, values, step=3.):
    return [[linear.transform(sample_path(path, step), value) for _, path in linear.part.paths]
            for linear, value in zip(linears, values, strict=True)]


def score_fit(linears, values, target):
    paths = transformed_paths(linears, values)
    source = np.concatenate([p for part in paths for p in part])
    score = symmetric_score(source, target)
    score["parts_source_mean"] = [float(cKDTree(target).query(np.concatenate(part))[0].mean()) for part in paths]
    return score


def fit_glyph(glyph, graph):
    target, tangents = target_samples(graph)
    dense_target, _ = target_samples(graph, dense=True)
    parts = prepare(glyph, target)
    fits = {}
    for model in MODELS:
        initial = fits["scale"][1] if model == "affine" else fits["affine"][1] if model == "warp" else None
        linear, values = fit_model(parts, target, tangents, model, initial)
        entry = (linear, values, score_fit(linear, values, dense_target))
        fits[model] = entry
    return parts, fits
