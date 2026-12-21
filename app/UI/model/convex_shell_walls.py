"""Sharp planar Shell with independently offset walls on convex native stock."""

from dataclasses import dataclass
from itertools import combinations
import math

import build123d as cad
import numpy as np
from OCP.BOPAlgo import BOPAlgo_BOP, BOPAlgo_Operation
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeSolid
from OCP.BRepLib import BRepLib
from OCP.Standard import Standard_Failure

SHELL_FACE_WALLS = 'face_walls'
SHELL_FACE_WALLS_VERSION = 292
MAX_CONVEX_WALLS = 20
_MAX_STOCK_SPAN = 1.e6
_REL = 8.e-8


@dataclass(frozen=True)
class WallPlane:
    normal: np.ndarray
    station: float

    def offset(self, distance):
        return WallPlane(self.normal, self.station + distance)


@dataclass(frozen=True)
class ConvexWalls:
    origin: np.ndarray
    planes: tuple[WallPlane, ...]
    faces: tuple[cad.Face, ...]
    scale: float
    tolerance: float


def _xyz(point):
    return np.array(tuple(point), dtype=float)


def _offset_pair(inside, outside):
    if (type(inside) not in (int, float) or type(outside) not in (int, float)
            or not math.isfinite(inside) or not math.isfinite(outside)
            or not 0. <= inside <= _MAX_STOCK_SPAN or not 0. <= outside <= _MAX_STOCK_SPAN
            or inside + outside <= 1.e-6):
        raise ValueError('Each retained wall needs a positive inside or outside thickness.')
    return inside, outside


def convex_walls(body):
    """Certify a convex, one-shell planar solid with no holes or repeated supports."""
    if not isinstance(body, cad.Solid) or not body.is_valid or len(body.shells()) != 1:
        raise ValueError('Independent Shell walls require one valid convex planar solid.')
    faces, vertices = tuple(body.faces()), tuple(body.vertices())
    if not 4 <= len(faces) <= MAX_CONVEX_WALLS or len(vertices) > 2 * MAX_CONVEX_WALLS:
        raise ValueError(f'Independent Shell walls require four to {MAX_CONVEX_WALLS} planar faces.')
    scale = body.bounding_box().size.length
    if not math.isfinite(scale) or not 1.e-4 < scale <= _MAX_STOCK_SPAN:
        raise ValueError('This body exceeds the supported independent Shell wall bounds.')
    origin = _xyz(body.center())
    tol = max(4.e-7, 2.e-9*scale)
    points = np.array([_xyz(point.center())-origin for point in vertices])
    planes = []
    for face in faces:
        if (face.geom_type != cad.GeomType.PLANE or face.inner_wires()
                or any(edge.geom_type != cad.GeomType.LINE for edge in face.edges())):
            raise ValueError('Independent Shell walls do not support curved faces, curved edges or holes.')
        direction = _xyz(face.normal_at().normalized())
        station = float(np.dot(_xyz(face.center())-origin, direction))
        if station <= tol or np.max(points @ direction-station) > tol:
            raise ValueError('Independent Shell walls require strictly convex planar stock.')
        if any(np.linalg.norm(direction-plane.normal) < 1.e-9 for plane in planes):
            raise ValueError('Independent Shell walls cannot distinguish repeated planar supports.')
        planes.append(WallPlane(direction, station))
    return ConvexWalls(origin, tuple(planes), faces, scale, tol)


def _volume(shape):
    return sum(solid.volume for solid in shape.solids())


def _boolean(first, second, operation):
    builder = BOPAlgo_BOP()
    builder.SetNonDestructive(True)
    builder.SetOperation(operation)
    builder.AddArgument(first.wrapped)
    builder.AddTool(second.wrapped)
    builder.Perform()
    if builder.HasErrors() or builder.Shape().IsNull():
        raise ValueError('Could not verify the exact material of the reviewed Shell.')
    return cad.Compound(builder.Shape())


def _same_volume(value, expected, tolerance):
    return math.isclose(value, expected, rel_tol=_REL, abs_tol=max(1.e-8, tolerance**3))


def _polyhedron(support, planes, *, require_all):
    normals = np.array([plane.normal for plane in planes])
    stations = np.array([plane.station for plane in planes])
    points = []
    for triple in combinations(range(len(planes)), 3):
        directions = normals[list(triple)]
        if abs(np.linalg.det(directions)) <= 1.e-10:
            continue
        point = np.linalg.solve(directions, stations[list(triple)])
        if not np.all(np.isfinite(point)) or np.max(np.abs(point)) > 4.*_MAX_STOCK_SPAN:
            continue
        if np.max(normals @ point - stations) > support.tolerance:
            continue
        if all(np.linalg.norm(point - other) > support.tolerance*2 for other in points):
            points.append(point)
    if len(points) < 4:
        raise ValueError('The selected thicknesses collapse the inner or outer volume.')
    faces = []
    for plane in planes:
        normal, station = plane.normal, plane.station
        wall = np.array([point for point in points
                         if abs(np.dot(point, normal) - station) <= support.tolerance*2])
        if len(wall) < 3:
            if require_all:
                raise ValueError('A reviewed wall disappeared at the requested thickness.')
            continue
        midpoint = np.mean(wall, axis=0)
        first = wall[0] - midpoint
        norm = np.linalg.norm(first)
        if norm <= support.tolerance:
            raise ValueError('A reviewed wall degenerates to a line or point.')
        u = first / norm
        v = np.cross(normal, u)
        order = np.argsort(np.arctan2((wall-midpoint) @ v, (wall-midpoint) @ u))
        polygon = cad.Wire.make_polygon([tuple(wall[i]+support.origin) for i in order], close=True)
        face = cad.Face(polygon)
        if not face.is_valid or face.area <= support.tolerance**2:
            raise ValueError('A reviewed wall degenerates to a line or point.')
        faces.append(face if np.dot(_xyz(face.normal_at()), normal) > 0 else -face)
    maker = BRepBuilderAPI_MakeSolid(cad.Shell(faces).wrapped)
    raw = maker.Solid()
    if not BRepLib.OrientClosedSolid_s(raw):
        raise ValueError('The offset planes do not form a closed solid.')
    solid = cad.Solid(raw)
    if not solid.is_valid or len(solid.shells()) != 1 or solid.volume <= support.tolerance**3:
        raise ValueError('The offset planes do not form one valid positive volume.')
    return solid


def _wall_index(support, face):
    indices = [i for i, current in enumerate(support.faces)
               if isinstance(face, cad.Face) and current.is_same(face)]
    if len(indices) != 1:
        raise ValueError('Each reviewed wall or opening must belong to this body.')
    return indices[0]


def _cross_section_witness(wall, cutter, tolerance):
    # A finite area intersection, not just touching an edge or a corner.
    intersection = _boolean(wall, cutter, BOPAlgo_Operation.BOPAlgo_COMMON)
    return sum(face.area for face in intersection.faces()) > tolerance**2


def independent_wall_shell(body, openings, thickness, outside, walls):
    """Subtract a reviewed convex cavity; selected opening planes are not walls."""
    try:
        support = convex_walls(body)
        if (type(thickness) not in (int, float) or not math.isfinite(thickness) or not thickness
                or thickness > 0. and outside != 0.):
            raise ValueError('Enter valid default inside or outside Shell thicknesses.')
        defaults = _offset_pair(max(0., -thickness), thickness if thickness > 0 else outside)
        opening_indices = {_wall_index(support, face) for face in openings}
        if len(opening_indices) != len(openings) or len(opening_indices) >= len(support.planes):
            raise ValueError('Choose distinct openings and leave at least one wall.')
        if not 1 <= len(walls) <= len(support.planes):
            raise ValueError('Choose at least one retained wall to override.')
        pairs = {}
        for face, inside, outward in walls:
            index = _wall_index(support, face)
            if index in pairs or index in opening_indices:
                raise ValueError('A separate thickness must refer to one distinct retained wall, not an opening.')
            pairs[index] = _offset_pair(inside, outward)

        original = _polyhedron(support, support.planes, require_all=True)
        tolerance = support.tolerance
        if (not _same_volume(original.volume, body.volume, tolerance)
                or not _same_volume(_volume(_boolean(body, original, BOPAlgo_Operation.BOPAlgo_COMMON)),
                                    body.volume, tolerance)):
            raise ValueError('Independent Shell cannot certify the original convex stock.')
        offsets = [pairs.get(i, defaults) for i in range(len(support.planes))]
        outer_planes = tuple(plane.offset(outer if i not in opening_indices else 0.)
                             for i, (plane, (_, outer)) in enumerate(zip(support.planes, offsets, strict=True)))
        outer = (_polyhedron(support, outer_planes, require_all=True)
                 if any(pair[1] for i, pair in enumerate(offsets) if i not in opening_indices) else body)
        # Both signed offsets are measured from the original support.
        inner = tuple(plane.offset(-offsets[i][0] if i not in opening_indices else 0.)
                      for i, plane in enumerate(support.planes))
        cavity = _polyhedron(support, inner, require_all=True)
        for i in sorted(opening_indices):
            plane = outer_planes[i]
            faces = [face for face in outer.faces()
                     if abs(np.dot(_xyz(face.center())-support.origin, plane.normal)-plane.station) <= tolerance
                     and np.dot(_xyz(face.normal_at()), plane.normal) > 1.-1.e-9]
            if len(faces) != 1 or not _cross_section_witness(faces[0], cavity, tolerance):
                raise ValueError('A selected opening no longer reaches the cavity.')
        if opening_indices:
            margin = max(1.e-4, support.scale*.05, *[sum(pair)*.05 for pair in offsets])
            relief = tuple(plane.offset(margin) if i in opening_indices else plane for i, plane in enumerate(inner))
            cutter = _polyhedron(support, relief, require_all=False)
            clipped = _volume(_boolean(outer, cutter, BOPAlgo_Operation.BOPAlgo_COMMON))
            if not _same_volume(clipped, cavity.volume, tolerance):
                raise ValueError('The selected openings would cut protected material outside the reviewed cavity.')
        else:
            cutter = cavity
        result = _boolean(outer, cutter, BOPAlgo_Operation.BOPAlgo_CUT)
        solids = result.solids()
        if (len(solids) != 1 or not solids[0].is_valid or len(solids[0].shells()) != (1 if opening_indices else 2)
                or not _same_volume(solids[0].volume, outer.volume-cavity.volume, tolerance)):
            raise ValueError('The reviewed walls did not produce one valid shell with the requested openings.')
        return solids[0]
    except (RuntimeError, Standard_Failure, np.linalg.LinAlgError) as exc:
        raise ValueError('OpenCascade could not build independent sharp Shell walls.') from exc
