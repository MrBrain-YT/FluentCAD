"""Finite presentation footprint fitted to the actual construction inputs."""
import build123d as cad
import numpy as np
import pyvista as pv

from UI.model.construction_geometry import point_from_selection
from UI.model.geometry_references import resolve_reference
from UI.model.surface_construction_axis import (
    SURFACE_CURVED_FACE, SURFACE_OFFSET_METHODS, SURFACE_PLANE, SURFACE_TANGENT_PLANE,
    resolve_curved_surface, resolve_planar_surface_face,
)


def _reference_shape(graph, ref):
    record = ref.get('reference', ref)
    source = record.get('feature_id')
    shape = graph.results.get(source)
    kind = ref.get('kind')
    if kind == SURFACE_CURVED_FACE:
        from UI.model.native_tangent_plane import TANGENT_FACE_TYPES

        return resolve_curved_surface(ref, graph.results, TANGENT_FACE_TYPES)
    if kind == SURFACE_PLANE:
        return resolve_planar_surface_face(ref, graph.results)
    if kind in ('face', 'edge') and shape is not None and hasattr(shape, 'faces'):
        index = resolve_reference(record, shape, source, body_names=graph.body_names.get(source))
        return (shape.faces() if kind == 'face' else shape.edges())[index]
    if kind == 'sketch_curve' and shape is not None:
        from UI.model.sketch_projection_curves import projectable_sketch_curves

        edges = [edge for key, edge in projectable_sketch_curves(shape) if key == ref.get('curve')]
        return edges[0] if len(edges) == 1 else None
    if kind == 'sketch_fit_loop':
        from UI.model.closed_fit_path import resolve_closed_fit_path

        reviewed = resolve_closed_fit_path(ref, graph.results)
        return cad.Compound(reviewed.edges)
    if kind == 'sketch_closed_chain':
        from UI.model.closed_mixed_path import resolve_closed_mixed_path

        reviewed = resolve_closed_mixed_path(ref, graph.results)
        return cad.Compound(reviewed.edges)
    if kind == 'solid_closed_chain':
        from UI.model.closed_solid_path import resolve_closed_solid_path

        reviewed = resolve_closed_solid_path(ref, graph.results, graph.body_names)
        return cad.Compound(reviewed.edges)
    if kind in ('vertex', 'sketch_point', 'spatial_point', 'datum_point', 'coordinates'):
        return point_from_selection(ref, graph.results, graph.body_names)
    return None


def _footprint_inputs(graph, feature, visited=None):
    """Use bounded operands, never the temporary graphics of another datum."""
    visited = set() if visited is None else visited
    if feature.id in visited or len(visited) >= 24:
        return
    visited.add(feature.id)
    method = feature.parameters.get('method')
    refs = feature.parameters.get('references', ())
    if method in (*SURFACE_OFFSET_METHODS, 'offset', 'offset_to_object', 'tangent', 'native_tangent_plane', SURFACE_TANGENT_PLANE, 'plane_along_path', 'point_along_path'):
        refs = refs[:1]  # A witness sets distance/angle, not the physical support size.
    if 'face' in feature.parameters and not refs:
        refs = ({'kind': 'face', 'reference': feature.parameters['face']},)
    for ref in refs:
        if not isinstance(ref, dict):
            continue
        if ref.get('kind') == 'plane' and (source := ref.get('feature_id')):
            earlier = graph.feature_step(source)
            if earlier is not None:
                yield from _footprint_inputs(graph, earlier, visited)
        else:
            try:
                shape = _reference_shape(graph, ref)
            except (ValueError, KeyError, RuntimeError, IndexError):
                continue  # Derived geometry still has a finite fallback display.
            if shape is not None:
                yield shape


def _source_extents(plane, source):
    local_geometry = plane.to_local_coords(source)
    if isinstance(local_geometry, cad.Vector):
        return np.asarray([tuple(local_geometry)])
    bounds = local_geometry.bounding_box()
    return np.asarray([tuple(bounds.min), tuple(bounds.max)])


def _padded_limits(values, *, floor):
    low, high = float(np.min(values)), float(np.max(values))
    half = min(5e5, max(floor * .5, (high - low) * .55))
    center = (low + high) * .5
    return center - half, center + half


def fitted_plane_mesh(graph, feature, plane):
    positions = [_source_extents(plane, source) for source in _footprint_inputs(graph, feature)]
    if not positions:
        x0, x1, y0, y1 = -10., 10., -10., 10.
    else:
        points = np.concatenate(positions)
        x0, x1 = _padded_limits(points[:, 0], floor=4.)
        y0, y1 = _padded_limits(points[:, 1], floor=4.)
    vertices = [tuple(plane.from_local_coords((x, y, 0.))) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
    return pv.PolyData(np.asarray(vertices), [4, 0, 1, 2, 3])


def fitted_axis_mesh(graph, feature, axis, fallback):
    # The axis is the local X direction of a helper frame, so OCC shape
    # bounds give exact extrema even for curved support surfaces.
    guide = min((cad.Vector(1., 0., 0.), cad.Vector(0., 1., 0.), cad.Vector(0., 0., 1.)),
                key=lambda candidate: abs(axis.direction.dot(candidate)))
    normal = guide - axis.direction * axis.direction.dot(guide)
    frame = cad.Plane(origin=axis.position, x_dir=axis.direction, z_dir=normal)
    positions = [_source_extents(frame, source) for source in _footprint_inputs(graph, feature)]
    if positions:
        start, end = _padded_limits(np.concatenate(positions)[:, 0], floor=4.)
    else:
        start, end = -fallback, fallback
    return pv.Line(tuple(axis.position + axis.direction * start), tuple(axis.position + axis.direction * end))
