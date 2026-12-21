"""Orthographic occupied-area outlines from actual projected mesh facets."""
from dataclasses import dataclass
from math import isclose, isfinite
from pathlib import Path
from tempfile import TemporaryDirectory

import build123d as cad
import ezdxf
import numpy as np
from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
from OCP.TopTools import TopTools_ListOfShape

from UI.model.document_mesh_cut import DatumCutFrame
from UI.model.document_mesh_section import _section_paths, _section_workplane


MAX_FOOTPRINT_TRIANGLES = 400
MAX_FOOTPRINT_EDGES = 512
_WORLD = ('XY', 'XZ', 'YZ')


@dataclass(frozen=True)
class FootprintLoop:
    region: int
    inner: bool
    vertices: tuple


@dataclass(frozen=True)
class FootprintRegion:
    area: float
    hole_count: int
    minimum: tuple[float, float]
    maximum: tuple[float, float]


@dataclass(frozen=True)
class MeshFootprint:
    identities: tuple
    origin: tuple
    x_axis: tuple
    normal: tuple
    loops: tuple[FootprintLoop, ...]
    regions: int
    region_geometry: tuple[FootprintRegion, ...]
    projected_facets: int
    edge_on_facets: int
    area: float
    perimeter: float


def _plane_chart(plane, offset):
    if (not isinstance(plane, DatumCutFrame) and plane not in _WORLD
            or type(offset) not in (int, float) or not isfinite(offset) or abs(offset) > 1.e9):
        raise ValueError('Choose a supported projection plane and offset.')
    origin, x, normal, _ = _section_workplane(plane, offset)
    origin, x, normal = np.asarray(origin), np.asarray(x), np.asarray(normal)
    return origin, x, normal, np.column_stack((x, np.cross(normal, x)))


def _projected_triangles(assets, basis, origin, stopped):
    chunks = []
    skipped = 0
    for asset in assets:
        if stopped():
            return None
        if asset.attachment is not None:
            raise ValueError('Resolve the selected meshes to world coordinates before projecting them.')
        triangles = asset.geometry.points[asset.geometry.faces]
        if np.any(np.linalg.norm(np.cross(triangles[:, 1] - triangles[:, 0],
                                         triangles[:, 2] - triangles[:, 0]), axis=1) == 0.):
            raise ValueError('Remove degenerate mesh triangles before generating an outline.')
        chunks.append((triangles - origin) @ basis)
    merged = np.concatenate(chunks)
    anchor = merged[0, 0].copy()
    shifted = merged - anchor
    size = max(1., float(np.max(np.abs(shifted))))
    seen, facets = set(), []
    for row in shifted:
        if stopped():
            return None
        a, b, c = row
        cross = float((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]))
        longest = max(np.linalg.norm(b - a), np.linalg.norm(c - a), np.linalg.norm(c - b))
        if longest == 0. or abs(cross) <= size * longest * 8. * np.finfo(float).eps:
            skipped += 1
            continue
        if abs(cross) <= longest * 2.e-8:
            raise ValueError('A projected triangle is smaller than the outline tolerance.')
        path = row if cross > 0 else row[[0, 2, 1]]
        signature = tuple(sorted(map(tuple, path)))
        if signature not in seen:
            seen.add(signature)
            facets.append(cad.Face(cad.Wire.make_polygon([(float(x), float(y), 0.) for x, y in path], close=True)))
    if not facets:
        raise ValueError('The selected meshes do not have a filled projection on this plane.')
    return facets, anchor, skipped


def _union(faces):
    if len(faces) == 1:
        return (faces[0],)
    args, tools = TopTools_ListOfShape(), TopTools_ListOfShape()
    args.Append(faces[0].wrapped)
    for face in faces[1:]:
        tools.Append(face.wrapped)
    builder = BRepAlgoAPI_Fuse()
    builder.SetArguments(args)
    builder.SetTools(tools)
    builder.SetNonDestructive(True)
    builder.SetRunParallel(False)
    builder.Build()
    if not builder.IsDone() or builder.Shape().IsNull():
        raise ValueError('Could not construct a valid union of the projected triangles.')
    fragmented = cad.Compound(builder.Shape())
    reducer = ShapeUpgrade_UnifySameDomain(builder.Shape(), True, True, False)
    reducer.AllowInternalEdges(False)
    reducer.Build()
    consolidated = cad.Compound(reducer.Shape())
    regions = tuple(sorted(consolidated.faces(), key=lambda face: tuple(face.bounding_box().min)))
    if (not regions or not consolidated.is_valid or any(face.geom_type != cad.GeomType.PLANE for face in regions)
            or not isclose(sum(face.area for face in regions), sum(face.area for face in fragmented.faces()),
                           rel_tol=1.e-8, abs_tol=1.e-11)):
        raise ValueError('Could not construct a valid union of the projected triangles.')
    return regions


def _outline(wire, anchor):
    if not wire.is_closed:
        raise ValueError('The projected outline contains an open contour.')
    segments = []
    for edge in wire.edges():
        if edge.geom_type != cad.GeomType.LINE:
            raise ValueError('Projected mesh contours must have straight segments.')
        vertices = tuple(edge.vertices())
        if len(vertices) != 2:
            raise ValueError('A projected contour edge has no distinct vertices.')
        segments.append([tuple(vertex.center())[:2] for vertex in vertices])
    contours = _section_paths(np.asarray(segments), 1.e-10)
    if len(contours) != 1 or not np.array_equal(contours[0][0], contours[0][-1]):
        raise ValueError('The projected outline contains an open contour.')
    return tuple(tuple(map(float, xy)) for xy in contours[0][:-1] + anchor)


def mesh_footprint(assets, plane, offset=0., *, cancelled=None):
    if not assets or len({asset.identity for asset in assets}) != len(assets):
        raise ValueError('Choose one or more distinct meshes for projection.')
    if sum(asset.geometry.triangle_count for asset in assets) > MAX_FOOTPRINT_TRIANGLES:
        raise ValueError('Project up to 400 mesh triangles at a time.')
    stopped = cancelled or (lambda: False)
    if stopped():
        return None
    origin, x, normal, basis = _plane_chart(plane, offset)
    prepared = _projected_triangles(assets, basis, origin, stopped)
    if prepared is None:
        return None
    facets, anchor, skipped = prepared
    try:
        regions = _union(facets)
    except RuntimeError as exc:
        raise ValueError('Could not construct a valid union of the projected triangles.') from exc
    if stopped():
        return None
    area = float(sum(face.area for face in regions))
    sample = [face.area for face in facets]
    if area < max(sample) * (1. - 1.e-8) or area > sum(sample) * (1. + 1.e-8):
        raise ValueError('The projected area is inconsistent with its source triangles.')
    loops, proofs, length = [], [], 0.
    for i, face in enumerate(regions, start=1):
        for inner, wire in ((False, face.outer_wire()), *((True, hole) for hole in face.inner_wires())):
            path = _outline(wire, anchor)
            loops.append(FootprintLoop(i, inner, path))
            if not inner:
                outer = np.asarray(path)
                proofs.append(FootprintRegion(face.area, len(face.inner_wires()),
                                              tuple(map(float, outer.min(axis=0))), tuple(map(float, outer.max(axis=0)))))
            length += wire.length
    if sum(len(loop.vertices) for loop in loops) > MAX_FOOTPRINT_EDGES:
        raise ValueError('The projected outline has more than 512 edges.')
    raw_bounds = [vertex.center() for facet in facets for vertex in facet.vertices()]
    input_points = np.asarray([tuple(vertex)[:2] for vertex in raw_bounds]) + anchor
    outline_points = np.concatenate([np.asarray(loop.vertices) for loop in loops if not loop.inner])
    scale = max(float(np.ptp(input_points, axis=0).max()), 1.)
    eps = max(1.e-7, 16. * float(np.spacing(max(scale, float(np.max(np.abs(input_points)))))))
    if any(not np.allclose(reduce(input_points, axis=0), reduce(outline_points, axis=0), atol=eps, rtol=0.)
           for reduce in (np.min, np.max)):
        raise ValueError('The projected outline did not preserve the extent of the source facets.')
    return MeshFootprint(tuple(asset.identity for asset in assets), tuple(map(float, origin)),
                         tuple(map(float, x)), tuple(map(float, normal)), tuple(loops), len(regions), tuple(proofs),
                         len(facets), skipped, area, length)


def footprint_features(result, name, *, construction=False):
    from UI.model.feature_graph import Feature
    plane = Feature.create((name + ' · Plane')[:128], 'datum_plane',
                           {'origin': list(result.origin), 'normal': list(result.normal), 'x_dir': list(result.x_axis)})
    points, entities = {}, []
    for i, loop in enumerate(result.loops):
        identities = [f'outline_{i}_{j}' for j in range(len(loop.vertices))]
        points.update((identity, list(point)) for identity, point in zip(identities, loop.vertices, strict=True))
        for a, b in zip(identities, (*identities[1:], identities[0]), strict=True):
            entities.append({'type': 'line', 'points': [a, b], 'construction': construction})
    sketch = Feature.create(name[:128], 'planar_sketch', {'points': points, 'entities': entities}, plane.id)
    return plane, sketch


def verify_footprint_profiles(result, solved, plane):
    """Match every occupied region to one editable native profile.

    CAD sketch solvers can also expose hole interiors as independent
    selectable profiles. Do not equate total selectable area with occupied
    area: every true material outline must match its own holes and limits.
    """
    profiles = list(solved.profiles)
    available = []
    for face in profiles:
        local = plane.to_local_coords(face)
        box = local.bounding_box()
        available.append(FootprintRegion(float(local.area), len(local.inner_wires()),
                                        tuple(box.min)[:2], tuple(box.max)[:2]))
    matched = set()
    for expected in result.region_geometry:
        choices = []
        for i, profile in enumerate(available):
            tol = max(3.e-7, 8. * np.spacing(max(1., *(abs(x) for x in (*expected.minimum, *expected.maximum)))))
            if (i not in matched and expected.hole_count == profile.hole_count
                    and isclose(profile.area, expected.area, rel_tol=1.e-8, abs_tol=tol ** 2)
                    and np.allclose(profile.minimum, expected.minimum, atol=tol, rtol=0.)
                    and np.allclose(profile.maximum, expected.maximum, atol=tol, rtol=0.)):
                choices.append(i)
        if len(choices) != 1:
            raise ValueError('The editable sketch did not preserve all projected regions and holes.')
        matched.add(choices[0])
    return tuple(profiles[i] for i in sorted(matched))


def footprint_world_loop(result, loop):
    basis = np.asarray((result.x_axis, np.cross(result.normal, result.x_axis)))
    return np.asarray(result.origin) + np.asarray((*loop.vertices, loop.vertices[0])) @ basis


def save_footprint_dxf(path, result, *, before_replace=None):
    destination = Path(path).absolute()
    if destination.suffix.casefold() != '.dxf':
        destination = destination.with_suffix('.dxf')
    doc = ezdxf.new('R2010')
    doc.header['$INSUNITS'] = 4
    space = doc.modelspace()
    layers = set()
    for loop in result.loops:
        role = 'HOLES' if loop.inner else 'OUTER'
        layer = f'PROJECTION_{loop.region:03d}_{role}'
        if layer not in layers:
            doc.layers.new(layer, dxfattribs={'color': 1 if loop.inner else 4})
            layers.add(layer)
        space.add_lwpolyline(loop.vertices, close=True, dxfattribs={'layer': layer})
    if doc.audit().has_errors:
        raise ValueError('The projected DXF failed its contour checks.')
    with TemporaryDirectory(prefix='.fluentcad-footprint-', dir=destination.parent) as temp:
        target = Path(temp) / 'projection.dxf'
        doc.saveas(target)
        if before_replace is not None:
            before_replace()
        target.replace(destination)
    return destination
