"""Bidirectional bounded surface comparison on actual indexed mesh triangles."""
from dataclasses import dataclass
import heapq
from itertools import count
from math import isfinite

import numpy as np


MAX_COMPARE_TRIANGLES = 8_000
MAX_REFINEMENTS = 18_000
_MAX_DEPTH = 10
_LEAF_SIZE = 12


@dataclass(frozen=True)
class SurfaceWitness:
    source_face: int
    target_face: int
    source_position: tuple[float, float, float]
    target_position: tuple[float, float, float]
    measured_mm: float


@dataclass(frozen=True)
class DirectedMeshComparison:
    lower_mm: float
    upper_mm: float
    samples: int
    subdivisions: int
    face_samples: tuple[float, ...]
    witness: SurfaceWitness


@dataclass(frozen=True)
class MeshComparison:
    left_id: str
    right_id: str
    tolerance_mm: float
    forward: DirectedMeshComparison
    reverse: DirectedMeshComparison
    status: str

    @property
    def bounds(self):
        return max(self.forward.lower_mm, self.reverse.lower_mm), max(self.forward.upper_mm, self.reverse.upper_mm)


@dataclass(frozen=True)
class _Node:
    low: np.ndarray
    high: np.ndarray
    children: tuple
    members: np.ndarray | None = None


def _closest_on_triangles(p, triangles):
    """Return an actual closest point on each closed triangle."""
    a, b, c = triangles.transpose(1, 0, 2)
    edge1, edge2 = b - a, c - a
    normal = np.cross(edge1, edge2)
    square = np.einsum('ij,ij->i', normal, normal)
    offset = p - a
    elevation = np.einsum('ij,ij->i', offset, normal) / square
    foot = p - elevation[:, None] * normal
    local = foot - a
    v = np.einsum('ij,ij->i', np.cross(edge1, local), normal) / square
    u = np.einsum('ij,ij->i', np.cross(local, edge2), normal) / square

    # Ambiguous projections extremely close to an edge fall back to the
    # actual edge. The comparison's rounding budget covers that choice.
    interior = (u >= 1.e-12) & (v >= 1.e-12) & (u + v <= 1. - 1.e-12)
    options = [foot]
    for start, end in ((a, b), (b, c), (c, a)):
        edge = end - start
        t = np.einsum('ij,ij->i', p - start, edge) / np.einsum('ij,ij->i', edge, edge)
        options.append(start + np.clip(t, 0., 1.)[:, None] * edge)
    candidates = np.stack(options, axis=1)
    delta = candidates - p
    squared = np.einsum('ijk,ijk->ij', delta, delta)
    squared[~interior, 0] = np.inf
    chosen = np.argmin(squared, axis=1)
    rows = np.arange(len(triangles))
    return squared[rows, chosen], candidates[rows, chosen]


def _signature(triangle):
    return tuple(sorted(map(tuple, triangle)))


class TriangleSurface:
    """AABB index on full triangles, never a nearest-centroid shortcut."""
    def __init__(self, triangles, padding):
        self.triangles = np.asarray(triangles, dtype=np.float64)
        self.padding = padding
        self.nodes = []
        self.signatures = {_signature(face): i for i, face in reversed(list(enumerate(triangles)))}
        self._split(np.arange(len(triangles), dtype=np.int64), self.triangles.mean(axis=1))

    def _split(self, members, centers):
        cloud = self.triangles[members]
        low, high = cloud.min(axis=(0, 1)), cloud.max(axis=(0, 1))
        identity = len(self.nodes)
        self.nodes.append(None)
        if len(members) <= _LEAF_SIZE:
            node = _Node(low, high, (), members)
        else:
            local = centers[members]
            axis = int(np.argmax(np.ptp(local, axis=0)))
            order = np.argsort(local[:, axis], kind='stable')
            split = len(order) // 2
            node = _Node(low, high, (self._split(members[order[:split]], centers),
                                     self._split(members[order[split:]], centers)))
        self.nodes[identity] = node
        return identity

    def _min_distance(self, point, node):
        delta = np.maximum(0., np.maximum(node.low - point, point - node.high))
        return float(np.linalg.norm(delta))

    def nearest(self, point):
        """Return distance, original target face index, and closest position."""
        pending = [(self._min_distance(point, self.nodes[0]), 0)]
        best = (np.inf, len(self.triangles), None)
        while pending:
            lower, identity = heapq.heappop(pending)
            if lower > best[0] + self.padding:
                break
            node = self.nodes[identity]
            if node.members is None:
                for child in node.children:
                    distance = self._min_distance(point, self.nodes[child])
                    if distance <= best[0] + self.padding:
                        heapq.heappush(pending, (distance, child))
                continue
            squared, feet = _closest_on_triangles(point, self.triangles[node.members])
            # Stable tie-breaking makes the witness reproducible at a seam.
            index = int(np.lexsort((node.members, squared))[0])
            metric = float(np.sqrt(squared[index]))
            facet = int(node.members[index])
            if (metric, facet) < best[:2]:
                best = (metric, facet, feet[index])
        return best

    def cell_bound(self, vertices, target_ids):
        candidates = self.triangles[np.asarray(sorted(set(target_ids)))]
        maxima = np.zeros(len(candidates))
        for vertex in vertices:
            distances, _ = _closest_on_triangles(vertex, candidates)
            maxima = np.maximum(maxima, distances)
        # Distance to a convex target triangle is convex. The largest
        # vertex distance bounds the entire source cell to this triangle.
        # Taking the best among witnessed candidates stays conservative.
        return float(np.sqrt(maxima).min()) + self.padding


def _validated_triangles(geometry, offset):
    triangles = geometry.points[geometry.faces] - offset
    first = triangles[:, 1] - triangles[:, 0]
    second = triangles[:, 2] - triangles[:, 0]
    length = np.maximum.reduce((np.linalg.norm(first, axis=1), np.linalg.norm(second, axis=1),
                                np.linalg.norm(second - first, axis=1)))
    area = np.linalg.norm(np.cross(first, second), axis=1)
    quality = np.divide(area, length ** 2, out=np.zeros_like(area), where=length > 0.)
    if np.min(quality) <= 1.e-8 or not np.isfinite(quality).all():
        raise ValueError('Remove degenerate or numerically thin mesh triangles before comparison.')
    return triangles, float(np.min(quality))


def _lower_pad(triangles, quality, offset):
    span = max(1., float(np.max(np.abs(triangles))))
    world = max(span, float(np.max(np.abs(offset))))
    # Bound subtraction and numerical ambiguity near ill-conditioned facets
    # instead of promoting a floating-point sample to an exact result.
    return max(1.e-12, 16. * float(np.spacing(world)),
               span * np.finfo(float).eps * 32. / quality)


class _DirectedReview:
    def __init__(self, faces, target, offset, tolerance, budget, stopped):
        self.target, self.offset = target, offset
        self.tolerance, self.budget, self.stopped = tolerance, budget, stopped
        self.samples, self.subdivisions = 0, 0
        self.sample_maximum = np.zeros(len(faces))
        self.witness = None
        self.lower, self.frozen_upper = 0., 0.
        self._heap = []
        self._serial = count()
        self._faces = faces
        self._point_cache = {}
        self._cache_limit = 100_000

    def _note_sample(self, identity, point, hit):
        distance, facet, foot = hit
        self.sample_maximum[identity] = max(distance, self.sample_maximum[identity])
        conservative = max(0., distance - self.target.padding)
        if self.witness is None or conservative > self.lower:
            self.lower = conservative
            self.witness = SurfaceWitness(identity, facet, tuple(map(float, point + self.offset)),
                                          tuple(map(float, foot + self.offset)), distance)

    def _sample(self, identity, vertices, depth):
        exact = self.target.signatures.get(_signature(vertices))
        if exact is not None:
            if self.witness is None:
                p = vertices[0]
                self._note_sample(identity, p, (0., exact, p))
            return
        targets = []
        for point in (*vertices, vertices[0] + np.mean(vertices - vertices[0], axis=0)):
            key = tuple(point)
            hit = self._point_cache.get(key)
            if hit is None:
                hit = self.target.nearest(point)
                self.samples += 1
                if len(self._point_cache) < self._cache_limit:
                    self._point_cache[key] = hit
            self._note_sample(identity, point, hit)
            targets.append(hit[1])
        upper = self.target.cell_bound(vertices, targets)
        if depth >= _MAX_DEPTH:
            self.frozen_upper = max(self.frozen_upper, upper)
        else:
            heapq.heappush(self._heap, (-upper, next(self._serial), identity, depth, vertices))

    def run(self):
        for identity, face in enumerate(self._faces):
            if self.stopped():
                return None
            self._sample(identity, face, 0)
        while (self._heap and self.subdivisions < self.budget and self.lower <= self.tolerance
               and max(self.frozen_upper, -self._heap[0][0]) > self.tolerance):
            if self.stopped():
                return None
            if self.frozen_upper >= -self._heap[0][0]:
                # A cell exceeded maximum recursion before resolving the
                # requested comparison; further refinement cannot lower it.
                break
            _, _, identity, depth, triangle = heapq.heappop(self._heap)
            a, b, c = triangle
            ab, bc, ca = a + (b - a) * .5, b + (c - b) * .5, c + (a - c) * .5
            for vertices in ((a, ab, ca), (ab, b, bc), (ca, bc, c), (ab, bc, ca)):
                self._sample(identity, np.stack(vertices), depth + 1)
            self.subdivisions += 1
        if self.stopped():
            return None
        upper = max(self.frozen_upper, -self._heap[0][0] if self._heap else 0., self.lower)
        return DirectedMeshComparison(self.lower, upper, self.samples, self.subdivisions,
                                      tuple(map(float, self.sample_maximum)), self.witness)


def compare_mesh_surfaces(left, right, tolerance, *, cancelled=None, budget=MAX_REFINEMENTS):
    """Return a tolerance decision with a conservative interval in both directions."""
    if left.identity == right.identity:
        raise ValueError('Select two different mesh bodies.')
    if any(mesh.attachment is not None for mesh in (left, right)):
        raise ValueError('Resolve both mesh bodies to world coordinates before comparison.')
    if (type(tolerance) not in (int, float) or not isfinite(tolerance) or not 1.e-6 <= tolerance <= 1.e6
            or type(budget) is not int or not 0 <= budget <= MAX_REFINEMENTS):
        raise ValueError('Choose a finite mesh comparison tolerance between 0.000001 and 1000000 mm.')
    if any(mesh.geometry.triangle_count > MAX_COMPARE_TRIANGLES for mesh in (left, right)):
        raise ValueError('Mesh comparison supports up to 8,000 triangles per body.')
    stopped = cancelled or (lambda: False)
    if stopped():
        return None
    origin = left.geometry.points[left.geometry.faces[0, 0]].copy()
    a, a_quality = _validated_triangles(left.geometry, origin)
    b, b_quality = _validated_triangles(right.geometry, origin)
    padding = max(_lower_pad(a, a_quality, origin), _lower_pad(b, b_quality, origin))
    forward = _DirectedReview(a, TriangleSurface(b, padding), origin, tolerance, budget, stopped).run()
    if forward is None:
        return None
    reverse = _DirectedReview(b, TriangleSurface(a, padding), origin, tolerance, budget, stopped).run()
    if reverse is None:
        return None
    lower = max(forward.lower_mm, reverse.lower_mm)
    upper = max(forward.upper_mm, reverse.upper_mm)
    status = 'within' if upper <= tolerance else 'outside' if lower > tolerance else 'unresolved'
    return MeshComparison(left.identity, right.identity, float(tolerance), forward, reverse, status)
