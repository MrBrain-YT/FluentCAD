"""Sample through-material chords on a verified watertight mesh shell."""
from dataclasses import dataclass
from math import isfinite

import numpy as np

from UI.model.document_mesh import TriangleGeometry
from UI.model.document_mesh_compare import TriangleSurface
from UI.model.document_mesh_faceted import MAX_FACETED_TRIANGLES, convert_faceted_mesh


_STATUS = ('thin', 'measured', 'uncertain', 'not_sampled')


@dataclass(frozen=True)
class WallSample:
    face: int
    center: tuple[float, float, float]
    other_face: int | None
    other_point: tuple[float, float, float] | None
    chord_mm: float | None
    status: str

    def __post_init__(self):
        if self.status not in _STATUS:
            raise ValueError('Invalid mesh thickness sample status.')


@dataclass(frozen=True)
class MeshThickness:
    identity: str
    minimum_mm: float
    group: int | None
    samples: tuple[WallSample, ...]

    @property
    def measured(self):
        return tuple(item for item in self.samples if item.chord_mm is not None)

    @property
    def thin(self):
        return tuple(item for item in self.samples if item.status == 'thin')


@dataclass(frozen=True)
class _Hit:
    distance: float
    face: int
    sign: int


def _ray_reaches_box(origin, direction, low, high, epsilon):
    near, far = epsilon, np.inf
    for axis in range(3):
        q, d = origin[axis], direction[axis]
        if abs(d) <= 1.e-15:
            if q < low[axis] - epsilon or q > high[axis] + epsilon:
                return False
            continue
        a, b = (low[axis] - epsilon - q) / d, (high[axis] + epsilon - q) / d
        near, far = max(near, min(a, b)), min(far, max(a, b))
        if far < near:
            return False
    return True


def _hits(index, origin, ray, face, epsilon):
    stack, candidates = [0], []
    while stack:
        node = index.nodes[stack.pop()]
        if not _ray_reaches_box(origin, ray, node.low, node.high, epsilon):
            continue
        if node.members is None:
            stack.extend(node.children)
        else:
            candidates.extend(int(member) for member in node.members if member != face)
    if not candidates:
        return ()
    triangles = index.triangles[candidates]
    a, b, c = triangles.transpose(1, 0, 2)
    edge1, edge2 = b - a, c - a
    normals = np.cross(edge1, edge2)
    scale = np.linalg.norm(normals, axis=1)
    if np.any(scale <= 0.):
        return None
    normals /= scale[:, None]
    projected = normals @ ray
    vertical = np.einsum('ij,ij->i', normals, a - origin)
    glancing = np.abs(projected) <= 1.e-10
    for i in np.flatnonzero(glancing & (np.abs(vertical) <= epsilon)):
        geometry = triangles[i]
        if _ray_reaches_box(origin, ray, geometry.min(axis=0), geometry.max(axis=0), epsilon):
            # A coplanar/tangent trajectory is not counted as either a
            # crossing or an exit. Report an unmeasurable sample instead.
            return None
    distance = np.divide(vertical, projected, out=np.zeros_like(vertical), where=~glancing)
    possible = np.flatnonzero((~glancing) & (distance > epsilon))
    if not len(possible):
        return ()
    along = origin + distance[possible, None] * ray - a[possible]
    normal = np.cross(edge1[possible], edge2[possible])
    det = np.einsum('ij,ij->i', normal, normal)
    u = np.einsum('ij,ij->i', np.cross(along, edge2[possible]), normal) / det
    v = np.einsum('ij,ij->i', np.cross(edge1[possible], along), normal) / det
    good = possible[(u >= -1.e-10) & (v >= -1.e-10) & (u + v <= 1. + 1.e-10)]
    raw = sorted((_Hit(float(distance[i]), candidates[i], 1 if projected[i] > 0. else -1) for i in good),
                 key=lambda item: (item.distance, item.face))
    unique = []
    for hit in raw:
        if unique and hit.distance - unique[-1].distance <= epsilon:
            if unique[-1].sign != hit.sign:
                return None
        else:
            unique.append(hit)
    return tuple(unique)


def _ray_sample(index, face, triangle, offset, threshold, epsilon):
    a, b, c = triangle
    center = a + ((b - a) + (c - a)) / 3.
    origin = tuple(map(float, center + offset))
    normal = np.cross(b - a, c - a)
    normal /= np.linalg.norm(normal)
    front = _hits(index, center, normal, face, epsilon)
    back = _hits(index, center, -normal, face, epsilon)
    if (front is None or back is None or (len(front) % 2) == (len(back) % 2)):
        return WallSample(face, origin, None, None, None, 'uncertain')

    # For a watertight non-self-intersecting solid, parity chooses the
    # interior side even if the entire imported winding is reversed.
    direction, path = (normal, front) if len(front) % 2 else (-normal, back)
    first, *_ = path
    if first.distance <= 4. * epsilon or abs(first.distance - threshold) <= epsilon:
        status = 'uncertain'
    else:
        status = 'thin' if first.distance < threshold else 'measured'
    if first.distance <= 4. * epsilon:
        return WallSample(face, origin, None, None, None, status)
    other = tuple(map(float, center + first.distance * direction + offset))
    return WallSample(face, origin, first.face, other, first.distance, status)


def inspect_mesh_thickness(source, minimum, *, group=None, cancelled=None):
    """Measure centroid-normal chords; the results are not a global thickness proof."""
    if type(minimum) not in (int, float) or not isfinite(minimum) or not 1.e-6 <= minimum <= 1.e6:
        raise ValueError('Choose a finite minimum thickness between 0.000001 and 1000000 mm.')
    if group is not None and (type(group) is not int or not 0 <= group < source.group_count):
        raise ValueError('Choose an available mesh face group for thickness sampling.')
    if source.attachment is not None:
        raise ValueError('Resolve the mesh to its current world position before thickness sampling.')
    geometry = source.geometry
    if not 4 <= geometry.triangle_count <= MAX_FACETED_TRIANGLES:
        raise ValueError('Mesh thickness sampling supports 4–1200 triangles.')
    stopped = cancelled or (lambda: False)
    if stopped():
        return None
    anchor = geometry.points[geometry.faces[0, 0]].copy()
    shifted = np.ascontiguousarray(geometry.points - anchor, dtype='<f8')
    local = TriangleGeometry(shifted.tobytes(), geometry.indices)
    # Check topology and a true native solid independently. This bounded tool
    # refuses self-intersections, nested disconnected shells and invalid seams.
    if convert_faceted_mesh(local, cancelled=stopped) is None:
        return None
    triangles = shifted[geometry.faces]
    scale = float(np.ptp(triangles, axis=(0, 1)).max())
    epsilon = max(1.e-9, scale * 1.e-10, 8. * np.spacing(max(scale, *(abs(x) for x in anchor))))
    surface = TriangleSurface(triangles, epsilon)
    source_groups = source.group_labels
    results = []
    for face, triangle in enumerate(triangles):
        if stopped():
            return None
        if group is not None and source_groups[face] != group:
            centroid = tuple(map(float, triangle.mean(axis=0) + anchor))
            results.append(WallSample(face, centroid, None, None, None, 'not_sampled'))
            continue
        results.append(_ray_sample(surface, face, triangle, anchor, float(minimum), epsilon))
    return None if stopped() else MeshThickness(source.identity, float(minimum), group, tuple(results))
