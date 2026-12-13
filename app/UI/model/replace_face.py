"""Conservative exact planar face replacement on convex solid stock."""
from dataclasses import dataclass
from itertools import combinations
from math import isclose

import build123d as cad
import numpy as np
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeSolid, BRepBuilderAPI_Sewing
from OCP.BRepLib import BRepLib
from OCP.TopAbs import TopAbs_SHELL
from OCP.TopoDS import TopoDS
from scipy.spatial import ConvexHull, QhullError

REPLACE_FACE_KIND = 'replace_face'
MAX_PLANE_SUPPORTS = 36
MAX_REPLACE_FACES = 48


@dataclass
class _Support:
    normal: np.ndarray
    distance: float


def _vector(value):
    return np.asarray(tuple(value), dtype=float)


def _plane(face, origin):
    normal = _vector(face.normal_at().normalized())
    return _Support(normal, float(normal @ (_vector(face.center()) - origin)))


def _same_plane(first, second, tolerance):
    return (np.linalg.norm(first.normal - second.normal) <= 1e-8
            and abs(first.distance - second.distance) <= tolerance)


def _planes(body, origin, tolerance):
    if len(body.shells()) != 1 or any(face.geom_type != cad.GeomType.PLANE or face.inner_wires()
                                      for face in body.faces()):
        raise ValueError('Replace Face currently needs a convex solid bounded by planar faces.')
    plane_sets = []
    for face in body.faces():
        support = _plane(face, origin)
        found = next((faces for current, faces in plane_sets if _same_plane(support, current, tolerance)), None)
        if found is not None:
            found.append(face)
        else:
            plane_sets.append((support, [face]))
    if not 4 <= len(plane_sets) <= MAX_PLANE_SUPPORTS:
        raise ValueError(f'Use a convex solid with at most {MAX_PLANE_SUPPORTS} planar supports.')
    for vertex in body.vertices():
        point = _vector(vertex.center()) - origin
        if any(support.normal @ point - support.distance > tolerance for support, _ in plane_sets):
            raise ValueError('Replace Face currently needs a convex solid bounded by planar faces.')
    return plane_sets


def _vertices(supports, tolerance):
    normals = np.array([support.normal for support in supports])
    offsets = np.array([support.distance for support in supports])
    vertices = []
    for triple in combinations(range(len(supports)), 3):
        choice = list(triple)
        matrix = normals[choice]
        if abs(np.linalg.det(matrix)) <= 1e-9:
            continue
        point = np.linalg.solve(matrix, offsets[choice])
        if (not np.all(np.isfinite(point)) or np.linalg.norm(point) > 1e8
                or np.any(normals @ point - offsets > tolerance)):
            continue
        if not any(np.linalg.norm(point - earlier) <= tolerance for earlier in vertices):
            vertices.append(point)
    if len(vertices) < 4:
        raise ValueError('The replacement planes do not enclose a solid volume.')
    return vertices


def _on_support(vertices, support, origin, tolerance):
    boundary = [point for point in vertices if abs(support.normal @ point - support.distance) <= tolerance]
    if len(boundary) < 3:
        raise ValueError('A support plane would no longer bound the solid.')
    vector = np.eye(3)[np.argmin(np.abs(support.normal))]
    x = np.cross(vector, support.normal)
    x /= np.linalg.norm(x)
    y = np.cross(support.normal, x)
    coordinates = np.asarray([(point @ x, point @ y) for point in boundary])
    try:
        hull = ConvexHull(coordinates)
    except QhullError as exc:
        raise ValueError('A replacement face has collapsed to a line or point.') from exc
    if hull.volume <= tolerance ** 2:
        raise ValueError('A replacement face has collapsed to a zero-area patch.')
    wire = cad.Wire.make_polygon([cad.Vector(*(boundary[index] + origin)) for index in hull.vertices], close=True)
    return cad.Face(wire)


def _closed_polyhedron(supports, origin, tolerance):
    vertices = _vertices(supports, tolerance)
    faces = [_on_support(vertices, support, origin, tolerance) for support in supports]
    sew = BRepBuilderAPI_Sewing(tolerance)
    for face in faces:
        sew.Add(face.wrapped)
    sew.Perform()
    shell = sew.SewedShape()
    if (shell.IsNull() or shell.ShapeType() != TopAbs_SHELL or sew.NbFreeEdges()
            or sew.NbMultipleEdges() or sew.NbDeletedFaces()):
        raise ValueError('The replacement faces could not enclose one closed shell.')
    solid = BRepBuilderAPI_MakeSolid(TopoDS.Shell_s(shell)).Solid()
    if solid.IsNull() or not BRepLib.OrientClosedSolid_s(solid):
        raise ValueError('The replacement boundary could not be oriented as a closed solid.')
    result = cad.Solid(solid)
    if not result.is_valid or result.volume <= 1e-8 or len(result.faces()) != len(supports):
        raise ValueError('Replace Face did not produce one valid solid with the expected boundaries.')
    return result, faces


def _covered(patch, target):
    common = BRepAlgoAPI_Common(patch.wrapped, target.wrapped)
    return (common.IsDone() and not common.Shape().IsNull()
            and isclose(sum(f.area for f in cad.Compound(common.Shape()).faces()), patch.area,
                        rel_tol=5e-8, abs_tol=1e-7))


def _replacement_plane(replacement, reference, origin, tolerance):
    plane = cad.Plane(replacement) if isinstance(replacement, cad.Face) else replacement
    normal = _vector(plane.z_dir.normalized())
    orientation = float(normal @ reference.normal)
    if abs(orientation) <= .15:
        raise ValueError('The replacement must face broadly toward the selected support.')
    if orientation < 0:
        normal *= -1
    support = _Support(normal, float(normal @ (_vector(plane.origin) - origin)))
    if _same_plane(reference, support, tolerance):
        raise ValueError('The replacement plane is already the selected face support.')
    return support


def _replace_one(body, jobs):
    origin = _vector(body.center())
    tolerance = max(1e-7, min(1e-4, 2e-8 * body.bounding_box().size.length))
    originals = _planes(body, origin, tolerance)
    supports = [plane for plane, _ in originals]
    baseline, _ = _closed_polyhedron(supports, origin, tolerance)
    if not isclose(baseline.volume, body.volume, rel_tol=5e-8, abs_tol=1e-7):
        raise ValueError('Replace Face cannot extend a non-convex or hollow body.')
    coverage = []
    for selected, replacement, extend in jobs:
        hits = [(i, sum(any(old.is_same(face) for old in selected) for face in faces), len(faces))
                for i, (_, faces) in enumerate(originals)]
        changed = [(i, count, total) for i, count, total in hits if count]
        if len(changed) != 1 or changed[0][1] != changed[0][2]:
            raise ValueError('Select every coplanar patch of one support in each replacement set.')
        index = changed[0][0]
        supports[index] = _replacement_plane(replacement, originals[index][0], origin, tolerance)
        if isinstance(replacement, cad.Face) and not extend:
            coverage.append((index, replacement))
    result, faces = _closed_polyhedron(supports, origin, tolerance)
    if any(not _covered(faces[index], replacement) for index, replacement in coverage):
        raise ValueError('The trimmed replacement does not cover the new face; extend it or choose a larger surface.')
    return result


def _valid_replacement(replacement, extend):
    return type(extend) is bool and (isinstance(replacement, cad.Plane) or
            isinstance(replacement, cad.Face) and replacement.geom_type == cad.GeomType.PLANE and replacement.is_valid)


def replace_planar_support_sets(shape, pairs):
    """Replace independent reviewed supports simultaneously on convex bodies."""
    if shape is None or not hasattr(shape, 'solids') or not shape.is_valid:
        raise ValueError('Replace Face needs valid solid bodies.')
    faces, bodies = list(shape.faces()), list(shape.solids())
    jobs = [[] for _ in bodies]
    used = set()
    for indices, replacement, extend in pairs:
        if not _valid_replacement(replacement, extend):
            raise ValueError('Choose a valid planar replacement face or work plane.')
        indices = tuple(indices)
        if (not indices or any(type(i) is not int or not 0 <= i < len(faces) for i in indices)
                or len(set(indices)) != len(indices) or used.intersection(indices)):
            raise ValueError('Select distinct solid faces for each replacement set.')
        used.update(indices)
        if len(used) > MAX_REPLACE_FACES:
            raise ValueError(f'Select at most {MAX_REPLACE_FACES} faces for replacement.')
        selected = [faces[i] for i in indices]
        if any(face.geom_type != cad.GeomType.PLANE for face in selected):
            raise ValueError('Selected faces must be planar.')
        mapped = []
        for i, body in enumerate(bodies):
            local = [face for face in body.faces() if any(face.is_same(old) for old in selected)]
            if local:
                jobs[i].append((local, replacement, extend))
                mapped.extend(local)
        if any(sum(old.is_same(candidate) for candidate in mapped) != 1 for old in selected):
            raise ValueError('Each selected face must have one unambiguous solid owner.')
    if not used:
        raise ValueError('Choose at least one set of faces to replace.')
    output = [_replace_one(body, job) if job else body for body, job in zip(bodies, jobs, strict=True)]
    result = cad.Part(output)
    if not result.is_valid or len(result.solids()) != len(bodies):
        raise ValueError('Replace Face did not preserve the reviewed bodies.')
    return result


def replace_planar_faces(shape, indices, replacement, *, extend=False):
    """Replace one planar support per selected convex body."""
    return replace_planar_support_sets(shape, [(indices, replacement, extend)])
