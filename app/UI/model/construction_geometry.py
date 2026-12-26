"""Rebuild construction geometry from scene selections."""
import math

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface

from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.operation_geometry import extrusion_target, resolve_operation_geometry, revolution_axis
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.surface_construction_axis import (
    SURFACE_CENTER_AXIS, SURFACE_CURVED_FACE, SURFACE_CURVED_NORMAL_AXIS, SURFACE_NORMAL_AXIS,
    SURFACE_PLANE, SURFACE_SKETCH_PLANE, SURFACE_TWO_PLANES_AXIS, curved_surface_selection, planar_surface_selection,
    resolve_curved_surface, resolve_planar_surface, SURFACE_OFFSET_METHODS, SURFACE_OFFSET_TO_OBJECT,
    SURFACE_ANGLE_PLANE, SURFACE_EDGE_PLANE_POINT, SURFACE_MIDPLANE, SURFACE_PERPENDICULAR_PLANE,
    SURFACE_TANGENT_PLANE, SURFACE_THREE_PLANES_POINT,
)
from UI.model.spline_construction_normal import AXIS_NORMAL_SPLINE, SPLINE_NORMAL_FACES, axis_normal_on_native_spline
from UI.model.spline_edge_plane_point import POINT_SPLINE_PLANE, SPLINE_POINT_EDGES, point_at_native_spline_and_plane
from UI.model.spline_line_point import POINT_LINE_SPLINE, point_through_line_and_native_spline
from UI.model.conic_spline_point import POINT_CONIC_SPLINE, point_through_conic_and_native_spline
from UI.model.spline_pair_point import POINT_TWO_NATIVE_SPLINES, point_through_two_native_splines
from UI.model.reviewed_circle_point import POINT_REVIEWED_CIRCLE_PAIR, build_reviewed_circle_point
from UI.model.reviewed_line_conic import POINT_REVIEWED_LINE_CONIC, build_reviewed_line_conic
from UI.model.reviewed_nonparallel_conics import POINT_REVIEWED_NONPARALLEL_CONICS, build_reviewed_nonparallel_conics


def _spatial_points(sketch):
    return {name: position for entity, tool in zip(sketch.entities, sketch.tools)
            for name, position in zip(entity['points'], tool.points)}


def point_from_selection(ref, results, names):
    source_id = ref.get('feature_id')
    source = results.get(source_id)
    if ref['kind'] == 'coordinates':
        return cad.Vector(ref['point'])
    if ref['kind'] == 'datum_point' and isinstance(source, cad.Vector):
        return source
    if ref['kind'] == 'sketch_point':
        state = getattr(source, 'constraint_status', None)
        if state is not None and ref['name'] in state.points:
            return source.plane.from_local_coords((*state.points[ref['name']], 0))
        raise ValueError('A construction point no longer exists in its sketch.')
    if ref['kind'] == 'spatial_point' and hasattr(source, 'spatial_points'):
        position = _spatial_points(source).get(ref['name'])
        if position is not None:
            return cad.Vector(tuple(position))
        raise ValueError('A referenced 3D sketch point is missing.')
    if ref['kind'] == 'vertex' and source is not None:
        index = resolve_reference(ref, source, source_id, body_names=names.get(source_id))
        return list(source.vertices())[index].center()
    raise ValueError('Select a sketch point or a solid vertex.')


def plane_from_selection(ref, results, names):
    source_id = ref.get('reference', {}).get('feature_id')
    source = results.get(source_id)
    geom = extrusion_target(ref, source, source_id, names.get(source_id), results)
    if isinstance(geom, cad.Face):
        return cad.Plane(origin=geom.center(), z_dir=geom.normal_at())
    if isinstance(geom, cad.Plane):
        return geom
    raise ValueError('Select a planar face or construction plane.')


ANALYTIC_AXIS_FACES = frozenset((cad.GeomType.CYLINDER, cad.GeomType.CONE, cad.GeomType.TORUS))


def analytic_surface_axis(face):
    """Return the native OCC axis of a cylinder, cone or torus, never a fitted axis."""
    if not isinstance(face, cad.Face) or face.geom_type not in ANALYTIC_AXIS_FACES:
        raise ValueError('Choose a native cylindrical, conical or toroidal face.')
    surface = BRepAdaptor_Surface(face.wrapped, True)
    analytic = {cad.GeomType.CYLINDER: surface.Cylinder,
                cad.GeomType.CONE: surface.Cone,
                cad.GeomType.TORUS: surface.Torus}[face.geom_type]()
    axis = analytic.Axis()
    origin = axis.Location().Coord()
    direction = axis.Direction().Coord()
    if not all(math.isfinite(value) for value in (*origin, *direction)):
        raise ValueError('The analytic surface axis is unavailable.')
    return cad.Axis(origin, direction)


def axis_from_selection(ref, results, names):
    source_id = ref.get('reference', {}).get('feature_id')
    if ref['kind'] == 'datum_axis' and isinstance(results.get(ref.get('feature_id')), cad.Axis):
        return results[ref['feature_id']]
    if ref['kind'] == 'face':
        _, face = resolve_operation_geometry(ref, results.get(source_id), source_id, names.get(source_id))
        axis = analytic_surface_axis(face)
        if ref.get('forward') is not None and axis.direction.dot(cad.Vector(ref['forward'])) < 0:
            return cad.Axis(axis.position, -axis.direction)
        return axis
    origin, direction = revolution_axis(ref, None, results.get(source_id), source_id, names.get(source_id), results)
    return cad.Axis(origin, direction)


def tangent_plane(face, angle):
    """Exact cylinder tangency, with zero degrees at the middle of the trimmed face."""
    if not isinstance(face, cad.Face) or face.geom_type != cad.GeomType.CYLINDER:
        raise ValueError('Select one cylindrical face for the tangent plane.')
    if not math.isfinite(angle) or abs(angle) > 360.:
        raise ValueError('The tangent plane angle must be between −360° and 360°.')
    surface = BRepAdaptor_Surface(face.wrapped, True)
    cylinder = surface.Cylinder()
    position = cylinder.Position()
    direction = cad.Vector(position.Direction().Coord())
    center = cad.Vector(position.Location().Coord())
    radial_x = cad.Vector(position.XDirection().Coord())
    radial_y = cad.Vector(position.YDirection().Coord())
    u0, u1 = surface.FirstUParameter(), surface.LastUParameter()
    v0, v1 = surface.FirstVParameter(), surface.LastVParameter()
    radius = cylinder.Radius()
    if (not all(math.isfinite(x) for x in (u0, u1, v0, v1, radius))
            or radius <= 1e-8 or v1 - v0 <= 1e-8 or u1 - u0 <= 1e-8):
        raise ValueError('The selected cylindrical face is degenerate.')
    phase = (u0 + u1) / 2 + math.radians(angle)
    normal = (radial_x * math.cos(phase) + radial_y * math.sin(phase)).normalized()
    origin = center + direction * ((v0 + v1) / 2) + normal * radius
    if face.distance_to(cad.Vertex(*origin)) > max(1e-7, radius * 1e-9):
        raise ValueError('This angle touches outside the selected cylindrical face.')
    return cad.Plane(origin, x_dir=direction, z_dir=normal)


def plane_through_edges(first, second, frames=(None, None)):
    """Construct from coplanar linear B-rep edges, including separated parallels."""
    directions, centers, lengths = [], [], []
    for edge, frame in zip((first, second), frames):
        if not isinstance(edge, cad.Edge) or edge.geom_type != cad.GeomType.LINE:
            raise ValueError('Select two straight model edges.')
        start, end = edge.position_at(0), edge.position_at(1)
        delta = end - start
        if delta.length <= 1e-8:
            raise ValueError('A selected edge is too short to define a plane.')
        # Use the edge midpoint as datum origin, and orient axes in body-local
        # coordinates so an OCC reordering/reversal of the same edge is harmless.
        order = delta
        if frame is not None:
            inverse = frame.inverse()
            order = cad.Vertex(*end).moved(inverse).center() - cad.Vertex(*start).moved(inverse).center()
        components = tuple(order)
        dominant = max(range(3), key=lambda index: abs(components[index]))
        directions.append(delta.normalized() * (1 if components[dominant] > 0 else -1))
        centers.append((start + end) * .5)
        lengths.append(delta.length)
    direction, other_direction = directions
    center, other_center = centers
    connector = other_center - center
    tolerance = max(1e-8, 1e-10 * max(*lengths, connector.length))
    normal = direction.cross(other_direction)
    if normal.length <= 1e-10:
        normal = direction.cross(connector)
        if normal.length <= tolerance:
            raise ValueError('Collinear edges do not define a unique plane.')
    normal = normal.normalized()
    # Check both endpoints, including almost-parallel lines whose tiny angular
    # mismatch may still make the actual finite edges non-coplanar.
    if any(abs((second.position_at(end) - center).dot(normal)) > tolerance for end in (0, 1)):
        raise ValueError('The selected edges are skew and do not lie in one plane.')
    return cad.Plane(center, x_dir=direction, z_dir=normal)


def axis_through_planes(first, second):
    """Intersection of two analytic planes, anchored near the first origin."""
    if not isinstance(first, cad.Plane) or not isinstance(second, cad.Plane):
        raise ValueError('Select two reference planes or planar model faces.')
    n1, n2 = first.z_dir.normalized(), second.z_dir.normalized()
    direction = n1.cross(n2)
    offset = (second.origin - first.origin).dot(n2)
    if direction.length <= 1e-9:
        if abs(offset) <= 1e-8:
            raise ValueError('Coincident planes do not define a unique axis.')
        raise ValueError('Parallel planes do not meet on a unique axis.')
    # Move from the first origin in its plane toward the second plane.
    # Relative coordinates avoid cancelling two nearly full world offsets.
    transverse = direction.cross(n1)
    position = first.origin + transverse * (offset / transverse.dot(n2))
    return cad.Axis(position, direction.normalized())


POINT_CONIC_PLANE = 'point_conic_plane'
POINT_LINE_CONIC = 'point_line_conic'
POINT_TWO_CIRCLES = 'point_two_circles'
POINT_TWO_CONICS = 'point_two_conics'
CONIC_POINT_EDGES = frozenset((cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE))


def _conic_curve_and_frame(edge):
    curve = BRepAdaptor_Curve(edge.wrapped)
    if edge.geom_type == cad.GeomType.CIRCLE:
        conic = curve.Circle()
        major = minor = conic.Radius()
    else:
        conic = curve.Ellipse()
        major, minor = conic.MajorRadius(), conic.MinorRadius()
    return curve, conic.Position(), major, minor


def _conic_plane_intersections(curve, frame, major, minor, plane):
    center = cad.Vector(frame.Location().Coord())
    normal = plane.z_dir.normalized()
    lo, hi = curve.FirstParameter(), curve.LastParameter()
    a = major * cad.Vector(frame.XDirection().Coord()).dot(normal)
    b = minor * cad.Vector(frame.YDirection().Coord()).dot(normal)
    offset = (plane.origin - center).dot(normal)
    if (not all(math.isfinite(value) for value in (lo, hi, a, b, offset, major, minor))
            or minor <= 1e-8 or not 0. < hi - lo <= math.tau + 1e-8):
        raise ValueError('The selected conic edge has no stable parameter range.')

    amplitude = math.hypot(a, b)
    roundoff = 64. * math.ulp(max(major, abs(offset)))
    if amplitude <= roundoff:
        if abs(offset) <= roundoff:
            raise ValueError('The edge lies in the plane and has no unique intersection point.')
        raise ValueError('The edge is parallel to the plane.')
    if abs(offset) > amplitude + roundoff:
        return ()
    phase = math.atan2(b, a)
    if abs(abs(offset) - amplitude) <= roundoff:
        phases = (phase if offset >= 0. else phase + math.pi,)
    else:
        delta = math.acos(offset / amplitude)
        phases = phase - delta, phase + delta

    points = []
    param_tol = max(1e-12, 32. * math.ulp(max(abs(lo), abs(hi))))
    for root in phases:
        # Keep the actual trimmed interval, including reversed-edge and
        # seam-crossing arcs. Only equivalent copies shifted by 2π can enter.
        first = math.ceil((lo - root - param_tol) / math.tau)
        last = math.floor((hi - root + param_tol) / math.tau)
        for turn in range(first, last + 1):
            t = min(hi, max(lo, root + turn * math.tau))
            point = cad.Vector(curve.Value(t).Coord())
            error = abs((point - plane.origin).dot(normal))
            if error <= max(1e-7, 8. * roundoff) and all(
                    (point - prior).length > max(1e-9, 8. * roundoff) for prior in points):
                points.append(point)
    return tuple(points)


def point_through_line_and_conic(first, second):
    """Cut the conic by a plane containing the line, then clip to both edges."""
    message = 'Select one straight edge and one circular or elliptical edge.'
    if not all(isinstance(edge, cad.Edge) for edge in (first, second)):
        raise ValueError(message)
    if second.geom_type == cad.GeomType.LINE:
        first, second = second, first
    if first.geom_type != cad.GeomType.LINE or second.geom_type not in CONIC_POINT_EDGES:
        raise ValueError(message)
    start, end = first.position_at(0.), first.position_at(1.)
    length = (end - start).length
    tolerance = 1e-7
    if not math.isfinite(length) or length <= tolerance:
        raise ValueError('Choose two nondegenerate finite edges.')
    direction = (end - start).normalized()
    curve, frame, major, minor = _conic_curve_and_frame(second)
    # Choose a well-conditioned normal to a plane through the line.
    # Near the conic axis use the frame X axis rather than an unstable cross product.
    normal = direction.cross(cad.Vector(frame.Direction().Coord()))
    if normal.length < .5:
        normal = direction.cross(cad.Vector(frame.XDirection().Coord()))
    cut = cad.Plane(start, z_dir=normal.normalized())
    matches = []
    for point in _conic_plane_intersections(curve, frame, major, minor, cut):
        offset = point - start
        t = offset.dot(direction)
        if (-tolerance <= t <= length + tolerance
                and (offset - direction * min(length, max(0., t))).length <= tolerance):
            matches.append(point)
    if not matches:
        raise ValueError('The selected straight and conic edges do not meet on their finite lengths.')
    if len(matches) != 1:
        raise ValueError('The selected edges meet at two points; choose edges with one intersection.')
    return matches[0]


def point_through_circular_edges(first, second):
    """Intersect two native circles, then require exactly one point on both trims."""
    if not all(isinstance(edge, cad.Edge) and edge.geom_type == cad.GeomType.CIRCLE
               for edge in (first, second)):
        raise ValueError('Select two circular edges.')
    curve, frame, radius, _ = _conic_curve_and_frame(first)
    _, other_frame, other_radius, _ = _conic_curve_and_frame(second)
    a, b = (cad.Vector(item.Location().Coord()) for item in (frame, other_frame))
    normal, other_normal = (cad.Vector(item.Direction().Coord()) for item in (frame, other_frame))
    relative = b - a
    tolerance = 1.e-7
    miss = 'The selected circular edges do not meet on their finite lengths.'
    if not all(math.isfinite(value) for value in (*a, *b, radius, other_radius)):
        raise ValueError(miss)
    if normal.cross(other_normal).length > 1.e-12:
        cut = cad.Plane(b, z_dir=other_normal)
    else:
        height = relative.dot(normal)
        if abs(height) > tolerance:
            raise ValueError(miss)
        lateral = relative - normal * height
        distance = lateral.length
        roundoff = 64. * math.ulp(max(radius, other_radius))
        if distance <= roundoff:
            if abs(radius - other_radius) <= roundoff:
                raise ValueError('Coincident circular supports do not define a unique construction point.')
            raise ValueError(miss)
        direction = lateral * (1. / distance)
        # Subtract the squared-radius equations in local coordinates.
        station = .5 * (distance + (radius - other_radius) * (radius + other_radius) / distance)
        if not math.isfinite(station) or abs(station) > radius + roundoff:
            raise ValueError(miss)
        cut = cad.Plane(a + direction * station, z_dir=direction)
    matches = tuple(point for point in _conic_plane_intersections(curve, frame, radius, radius, cut)
                    if second.distance_to(cad.Vertex(*point)) <= tolerance)
    if not matches:
        raise ValueError(miss)
    if len(matches) != 1:
        raise ValueError('The selected edges meet at two points; choose edges with one intersection.')
    return matches[0]


def point_through_conic_edges(first, second):
    """Unique trimmed crossing with at least one ellipse; refuse near-overlap."""
    if not all(isinstance(edge, cad.Edge) and edge.geom_type in CONIC_POINT_EDGES for edge in (first, second)):
        raise ValueError('Select two circular or elliptical edges.')
    if first.geom_type == second.geom_type == cad.GeomType.CIRCLE:
        return point_through_circular_edges(first, second)
    frames = [_conic_curve_and_frame(edge) for edge in (first, second)]
    for curve, _, major, minor in frames:
        lo, hi = curve.FirstParameter(), curve.LastParameter()
        if (not all(math.isfinite(x) for x in (major, minor, lo, hi))
                or minor <= 1.e-8 or not 1.e-10 < hi - lo <= math.tau + 1.e-8):
            raise ValueError('The selected conic edge has no stable parameter range.')

    tolerance = 1.e-7
    miss = 'The selected conic edges do not meet on their finite lengths.'
    a, b = [cad.Vector(frame.Location().Coord()) for _, frame, _, _ in frames]
    normal, other_normal = [cad.Vector(frame.Direction().Coord()) for _, frame, _, _ in frames]
    tilting = normal.cross(other_normal).length
    if tilting > 1.e-10:
        # Nonparallel conic planes have only one meeting line. Intersect each
        # exact plane with the other curve rather than projecting the curves.
        cut = cad.Plane(b, z_dir=other_normal)
        candidates = _conic_plane_intersections(*frames[0], cut)
    else:
        if abs((b - a).dot(normal)) > tolerance:
            raise ValueError(miss)
        if tilting > 1.e-13:
            raise ValueError('The selected conic planes are too close to parallel to isolate a stable intersection.')

        from OCP.BRep import BRep_Tool
        from OCP.Geom2dAPI import Geom2dAPI_InterCurveCurve
        from OCP.GeomAPI import GeomAPI
        from OCP.gp import gp_Pln

        plane = gp_Pln(a.to_pnt(), frames[0][1].Direction())
        # gp_Pln chooses its own in-plane axes; use that same frame when
        # converting the exact 2D results back to the model.
        position = plane.Position()
        x, y = (cad.Vector(direction.Coord()) for direction in (position.XDirection(), position.YDirection()))
        native = [GeomAPI.To2d_s(BRep_Tool.Curve_s(edge.wrapped, 0., 0.), plane)
                  for edge in (first, second)]
        intersection = Geom2dAPI_InterCurveCurve(*native, 1.e-8)
        if intersection.NbSegments():
            raise ValueError('Overlapping or near-tangent conics do not define a stable construction point.')
        candidates = [a + x * uv.X() + y * uv.Y()
                      for uv in (intersection.Point(i) for i in range(1, intersection.NbPoints() + 1))]

    matches = []
    for point in candidates:
        vertex = cad.Vertex(*point)
        if (all(edge.distance_to(vertex) <= tolerance for edge in (first, second))
                and all((point - previous).length > tolerance for previous in matches)):
            matches.append(point)
    if not matches:
        raise ValueError(miss)
    if len(matches) != 1:
        raise ValueError('The selected conic edges have more than one intersection.')
    return matches[0]


def point_at_edge_and_plane(edge, plane):
    """Unique intersection of an analytic plane with a finite line or conic."""
    if not isinstance(edge, cad.Edge) or edge.geom_type not in (*CONIC_POINT_EDGES, cad.GeomType.LINE):
        raise ValueError('Select one straight, circular or elliptical model edge.')
    if not isinstance(plane, cad.Plane):
        raise ValueError('Select one reference plane or planar model face.')
    if edge.geom_type in CONIC_POINT_EDGES:
        points = _conic_plane_intersections(*_conic_curve_and_frame(edge), plane)
        if not points:
            raise ValueError('The plane does not intersect the selected conic edge.')
        if len(points) != 1:
            raise ValueError('The plane intersects the selected conic edge at two points.')
        return points[0]
    start, end = edge.position_at(0), edge.position_at(1)
    direction = end - start
    length = direction.length
    if length <= 1e-8:
        raise ValueError('The selected edge is too short to intersect.')
    normal = plane.z_dir.normalized()
    denominator = direction.dot(normal)
    offset = (plane.origin - start).dot(normal)
    tolerance = max(1e-8, length * 1e-10)
    if abs(denominator) <= length * 1e-10:
        if abs(offset) <= tolerance:
            raise ValueError('The edge lies in the plane and has no unique intersection point.')
        raise ValueError('The edge is parallel to the plane.')
    parameter = offset / denominator
    end_tolerance = tolerance / length
    if not -end_tolerance <= parameter <= 1. + end_tolerance:
        raise ValueError('The plane intersects the supporting line outside the selected edge.')
    return start + direction * min(1., max(0., parameter))


def analytic_center(geometry):
    """Exact center of a native full circular edge/disk or spherical/toroidal face."""
    if isinstance(geometry, cad.Face):
        if geometry.geom_type == cad.GeomType.PLANE:
            border = list(geometry.outer_wire().edges())
            if len(border) != 1 or geometry.inner_wires():
                raise ValueError('The planar face must be a disk with one full circular boundary.')
            return analytic_center(border[0])
        surface = BRepAdaptor_Surface(geometry.wrapped, True)
        if geometry.geom_type == cad.GeomType.SPHERE:
            point = surface.Sphere().Location()
        elif geometry.geom_type == cad.GeomType.TORUS:
            point = surface.Torus().Location()
        else:
            raise ValueError('Select one full circular edge, circular disk, spherical face or toroidal face.')
    elif isinstance(geometry, cad.Edge) and geometry.geom_type == cad.GeomType.CIRCLE:
        curve = BRepAdaptor_Curve(geometry.wrapped)
        if not geometry.is_closed or not math.isclose(
                abs(curve.LastParameter() - curve.FirstParameter()), math.tau, rel_tol=0., abs_tol=1e-8):
            raise ValueError('The selected edge must be a full circle, not a circular arc.')
        point = curve.Circle().Location()
    else:
        raise ValueError('Select one full circular edge, circular disk, spherical face or toroidal face.')
    coords = point.Coord()
    if not all(math.isfinite(value) for value in coords):
        raise ValueError('The center of the selected geometry is unavailable.')
    return cad.Vector(coords)


def axis_perpendicular_to_plane(plane, point):
    """Infinite normal axis through the point, even if it is off the plane."""
    if not isinstance(plane, cad.Plane):
        raise ValueError('Select one reference plane or planar model face.')
    if not isinstance(point, cad.Vector) or not all(math.isfinite(value) for value in point):
        raise ValueError('Select one model vertex or construction point.')
    return cad.Axis(point, plane.z_dir.normalized())


AXIS_NORMAL_CURVED = 'axis_normal_curved_through_point'
AXIS_NORMAL_CONE_TORUS = 'axis_normal_cone_torus_through_point'
LEGACY_CURVED_NORMAL_FACES = frozenset((cad.GeomType.CYLINDER, cad.GeomType.SPHERE))
CONE_TORUS_NORMAL_FACES = frozenset((cad.GeomType.CONE, cad.GeomType.TORUS))
CURVED_NORMAL_FACES = LEGACY_CURVED_NORMAL_FACES | CONE_TORUS_NORMAL_FACES


def axis_normal_on_curved_face(face, point):
    if not isinstance(face, cad.Face) or face.geom_type not in CURVED_NORMAL_FACES:
        raise ValueError('Select a cylindrical, spherical, conical or toroidal face for the normal axis.')
    message = 'The selected point must lie on the trimmed curved face.'
    if not isinstance(point, cad.Vector) or not all(math.isfinite(value) for value in point):
        raise ValueError(message)
    surface = BRepAdaptor_Surface(face.wrapped, True)
    kind = face.geom_type
    analytic = {cad.GeomType.CYLINDER: surface.Cylinder, cad.GeomType.SPHERE: surface.Sphere,
                cad.GeomType.CONE: surface.Cone, cad.GeomType.TORUS: surface.Torus}[kind]()
    offset = point - cad.Vector(analytic.Location().Coord())
    normal = offset
    if kind == cad.GeomType.SPHERE:
        expected = analytic.Radius()
        actual = offset.length
    else:
        axial = cad.Vector(analytic.Axis().Direction().Coord())
        height = offset.dot(axial)
        radial = offset - axial * height
        actual = radial.length
        normal = radial
        if kind == cad.GeomType.CYLINDER:
            expected = analytic.Radius()
        elif kind == cad.GeomType.CONE:
            angle = analytic.SemiAngle()
            expected = analytic.RefRadius() + height * math.tan(angle)
            if actual <= 1e-7:
                if abs(expected) <= 1e-7:
                    raise ValueError('The selected cone point is at or too near the apex; the normal is undefined.')
                raise ValueError(message)
            # The positive-radius chart has normal proportional to the
            # radial direction minus the axial radius slope.
            normal = radial.normalized() * math.cos(angle) - axial * math.sin(angle)
        else:
            major, expected = analytic.MajorRadius(), analytic.MinorRadius()
            if not math.isfinite(major) or major - expected <= 1e-7:
                raise ValueError('Choose a regular ring torus with a nondegenerate tube.')
            if actual <= 1e-7:
                raise ValueError(message)
            # The minor-circle center is on the major circle in the same
            # meridional plane; its radial vector is the exact normal.
            normal = radial.normalized() * (actual - major) + axial * height
            actual = normal.length
    if not math.isfinite(expected) or expected <= 1.e-7 or not math.isfinite(actual):
        raise ValueError(message)
    tol = max(1.e-7, 64. * math.ulp(expected))
    if abs(actual - expected) > tol or face.distance_to(cad.Vertex(*point)) > tol:
        raise ValueError(message)
    return cad.Axis(point, normal.normalized())

def midplane_between(first, second, *, require_exact_parallel=False):
    if (abs(first.z_dir.dot(second.z_dir)) < 1 - 1e-8
            or (require_exact_parallel and first.z_dir.cross(second.z_dir).length > 1e-8)):
        raise ValueError('Select two parallel faces or planes.')
    distance = (second.origin - first.origin).dot(first.z_dir)
    if abs(distance) <= 1e-8:
        raise ValueError('The selected planes already coincide.')
    return cad.Plane(first.origin + first.z_dir * (distance / 2), x_dir=first.x_dir, z_dir=first.z_dir)


def mixed_planar_supports(refs, count, results, names):
    if (not isinstance(refs, (list, tuple)) or len(refs) != count
            or any(not isinstance(ref, dict) or ref.get('kind') not in ('plane', 'face', SURFACE_PLANE) for ref in refs)
            or not any(ref['kind'] == SURFACE_PLANE for ref in refs)):
        raise ValueError('Choose planar supports including an independent planar surface.')
    for ref in refs:
        if ref['kind'] == 'face':
            record = ref.get('reference')
            if not isinstance(record, dict) or record.get('version') != 3 or record.get('body_frame') is not True:
                raise ValueError('A solid face needs a stable body identity.')
    return tuple(resolve_planar_surface(ref, results) if ref['kind'] == SURFACE_PLANE
                 else plane_from_selection(ref, results, names) for ref in refs)


def point_through_three_planes(first, second, third):
    """The unique intersection of three analytic planes in a local solve frame."""
    planes = (first, second, third)
    if any(not isinstance(plane, cad.Plane) for plane in planes):
        raise ValueError('Select three reference planes or planar model faces.')
    normals = np.array([tuple(plane.z_dir.normalized()) for plane in planes])
    origins = np.array([tuple(plane.origin) for plane in planes])
    invalid = 'The three planes do not meet at one stable intersection point.'
    if not np.isfinite(normals).all() or not np.isfinite(origins).all():
        raise ValueError(invalid)
    try:
        singular = np.linalg.svd(normals, compute_uv=False)
        if singular[-1] <= 1e-9 * singular[0]:
            raise ValueError(invalid)
        # Offset around the first origin to retain local precision for a
        # model moved far from the global origin.
        rhs = np.sum(normals * (origins - origins[0]), axis=1)
        delta = np.linalg.solve(normals, rhs)
        point = origins[0] + delta
    except np.linalg.LinAlgError as exc:
        raise ValueError(invalid) from exc
    tolerance = max(1e-7, 64 * np.finfo(float).eps * max(np.max(abs(point)), np.max(abs(origins))))
    if not np.isfinite(point).all() or np.max(abs(np.sum(normals * (point - origins), axis=1))) > tolerance:
        raise ValueError(invalid)
    return cad.Vector(tuple(point))


def perpendicular_plane_through_edge(support, edge):
    """Perpendicular to the analytic support and passing through a contained line."""
    if not isinstance(support, cad.Plane):
        raise ValueError('Select a planar face or reference plane for support.')
    if not isinstance(edge, cad.Edge) or edge.geom_type != cad.GeomType.LINE:
        raise ValueError('Select one straight model edge lying in the support plane.')
    start, end = edge.position_at(0), edge.position_at(1)
    line = end - start
    if line.length <= 1e-8:
        raise ValueError('The selected edge is too short to define a plane.')
    n = support.z_dir.normalized()
    values = (*tuple(start), *tuple(end), *tuple(support.origin))
    if not all(math.isfinite(value) for value in values):
        raise ValueError('The support plane or selected edge is unavailable.')
    tolerance = max(1e-7, 16 * np.finfo(float).eps * max(map(abs, values)))
    if any(abs((point - support.origin).dot(n)) > tolerance for point in (start, end)):
        raise ValueError('Both endpoints of the selected edge must lie in the support plane.')
    direction = line.normalized()
    transverse = direction.cross(n)
    if transverse.length <= 1e-8:
        raise ValueError('The edge has no unique perpendicular plane on this support.')
    # Keep the sign tied to the support frame, not OCC edge endpoint order.
    dx, dy = direction.dot(support.x_dir), direction.dot(support.y_dir)
    if (dx if abs(dx) >= abs(dy) else dy) < 0:
        transverse = -transverse
    return cad.Plane(start + line * .5, x_dir=n, z_dir=transverse.normalized())


PERPENDICULAR_PLANE_AXIS = 'perpendicular_plane_axis'


def perpendicular_plane_through_axis(support, axis):
    """Use the full analytic axis only if it is contained in the support."""
    if not isinstance(support, cad.Plane) or not isinstance(axis, cad.Axis):
        raise ValueError('Select a planar support and a straight construction axis or sketch curve.')
    origin, direction, normal = axis.position, axis.direction, support.z_dir
    if not all(math.isfinite(value) for value in (*origin, *direction, *support.origin)):
        raise ValueError('The support plane or selected axis is unavailable.')
    relative = origin - support.origin
    threshold = max(1.e-7, 16 * np.finfo(float).eps * max(map(abs, (*origin, *support.origin))))
    if abs(direction.dot(normal)) > 1.e-10 or abs(relative.dot(normal)) > threshold:
        raise ValueError('The selected axis must lie entirely in the support plane.')
    # Use the foot of the support origin on the axis: the plane frame is
    # unchanged if the same infinite axis is authored in either direction.
    station = origin - direction * relative.dot(direction)
    dx, dy = direction.dot(support.x_dir), direction.dot(support.y_dir)
    transverse = direction.cross(normal)
    if (dx if abs(dx) >= abs(dy) else dy) < 0.:
        transverse = -transverse
    return cad.Plane(station, x_dir=normal, z_dir=transverse.normalized())


ANGLE_PLANE = 'native_angle_plane'
OFFSET_TO_OBJECT = 'offset_to_object'
OFFSET_OBJECT_KINDS = frozenset(('vertex', 'sketch_point', 'spatial_point', 'datum_point'))


def pinned_surface_construction_edge(ref, results, names):
    """Recover the exact named solid edge rather than fitting its displayed polyline."""
    if ref.get('kind') != 'edge' or ref.get('version') != 3 or ref.get('body_frame') is not True:
        raise ValueError('The selected edge needs a stable body identity.')
    source = ref.get('feature_id')
    shape = results.get(source)
    if shape is None or not hasattr(shape, 'edges'):
        raise ValueError('The selected edge is unavailable.')
    index = resolve_reference(ref, shape, source, body_names=names.get(source))
    return shape.edges()[index]


def offset_plane(plane, distance, target=None):
    """Translate only along the source normal; preserve its full sketch frame."""
    if not isinstance(plane, cad.Plane):
        raise ValueError('Select a planar face or construction plane.')
    if not math.isfinite(distance) or abs(distance) > 1e6:
        raise ValueError('Enter an offset between −1000000 and 1000000 mm.')
    normal = plane.z_dir
    if target is not None:
        station = (target - plane.origin).dot(normal)
        if not math.isfinite(station):
            raise ValueError('The target point is unavailable.')
        distance += station
    return cad.Plane(origin=plane.origin + normal * distance, x_dir=plane.x_dir, z_dir=normal)


def has_v43_construction_manifest(manifest):
    from UI.model.native_tangent_plane import TANGENT_CAD_FACE
    from UI.model.snapshot import _snapshot_graph_records
    from UI.model.user_coordinate_system import FRAME_AXIS, USER_FRAME

    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for feature in graph['features']:
            if not isinstance(feature, dict) or feature.get('kind') not in ('datum_plane', 'datum_axis', 'datum_point'):
                continue
            args = feature.get('parameters')
            if isinstance(args, dict) and (args.get('method') in (OFFSET_TO_OBJECT, USER_FRAME, FRAME_AXIS, TANGENT_CAD_FACE, ANGLE_PLANE)
                                          or 'display_extent' in args or 'path_v2' in args):
                return True
    return False


def build_construction(kind, args, results, names, number):
    refs = args.get('references', ())
    method = args.get('method')
    from UI.model.native_tangent_plane import TANGENT_CAD_FACE, build_native_tangent_plane
    from UI.model.user_coordinate_system import FRAME_AXIS, USER_FRAME, build_frame_axis, build_user_frame

    if method in (TANGENT_CAD_FACE, SURFACE_TANGENT_PLANE):
        return build_native_tangent_plane(kind, args, results, names, number)
    if method == USER_FRAME:
        return build_user_frame(kind, args, results, names, number)
    if method == FRAME_AXIS:
        return build_frame_axis(kind, args, results)
    if method == SURFACE_PERPENDICULAR_PLANE:
        if (kind != 'datum_plane' or set(args) - {'method', 'references'}
                or not isinstance(refs, (list, tuple)) or len(refs) != 2
                or any(not isinstance(ref, dict) for ref in refs)
                or refs[1].get('kind') not in ('datum_axis', 'sketch_curve', 'edge')):
            raise ValueError('Select a planar surface and a contained straight axis, curve or edge.')
        support = resolve_planar_surface(refs[0], results)
        axis = refs[1]
        if axis['kind'] == 'edge':
            return perpendicular_plane_through_edge(support, pinned_surface_construction_edge(axis, results, names))
        return perpendicular_plane_through_axis(support, axis_from_selection(axis, results, names))
    if method == PERPENDICULAR_PLANE_AXIS:
        if (kind != 'datum_plane' or set(args) - {'method', 'references', 'display_extent'}
                or not isinstance(refs, (list, tuple)) or len(refs) != 2
                or any(not isinstance(ref, dict) for ref in refs)
                or refs[0].get('kind') not in ('plane', 'face')
                or refs[1].get('kind') not in ('datum_axis', 'sketch_curve')):
            raise ValueError('Select a planar support and a straight construction axis or sketch curve.')
        support_ref, axis_ref = refs
        return perpendicular_plane_through_axis(plane_from_selection(support_ref, results, names),
                                               axis_from_selection(axis_ref, results, names))
    if method == 'perpendicular_plane':
        if (kind != 'datum_plane' or not isinstance(refs, (list, tuple)) or len(refs) != 2
                or any(not isinstance(ref, dict) for ref in refs)
                or refs[0].get('kind') not in ('plane', 'face') or refs[1].get('kind') != 'edge'):
            raise ValueError('Select a planar face or reference plane and one straight edge lying in it.')
        support_ref, edge_ref = refs
        source = edge_ref.get('feature_id')
        shape = results.get(source)
        if shape is None or not hasattr(shape, 'edges'):
            raise ValueError('The selected edge is unavailable.')
        index = resolve_reference(edge_ref, shape, source, body_names=names.get(source))
        return perpendicular_plane_through_edge(plane_from_selection(support_ref, results, names),
                                                list(shape.edges())[index])
    if method in ('point_two_edges', POINT_LINE_CONIC, POINT_TWO_CIRCLES, POINT_TWO_CONICS, POINT_LINE_SPLINE,
                  POINT_CONIC_SPLINE, POINT_TWO_NATIVE_SPLINES):
        from UI.model.joint_edge_intersection import finite_edge_intersection

        if (kind != 'datum_point' or not isinstance(refs, (list, tuple)) or len(refs) != 2
                or any(not isinstance(ref, dict) or ref.get('kind') != 'edge' for ref in refs)):
            raise ValueError('Select two model edges with one intersection.')
        if method in (POINT_TWO_CONICS, POINT_LINE_SPLINE, POINT_CONIC_SPLINE, POINT_TWO_NATIVE_SPLINES) and any(ref.get('version') != 3 or ref.get('body_frame') is not True
                                               for ref in refs):
            raise ValueError('Each edge needs a unique stable body identity.')
        if method == POINT_CONIC_SPLINE and any(ref.get('track_survivors') is not False for ref in refs):
            raise ValueError('A conic and spline intersection needs two pinned finite edges.')
        if method == POINT_TWO_NATIVE_SPLINES and any(ref.get('track_survivors') is not False for ref in refs):
            raise ValueError('A two-spline intersection needs two pinned finite edges.')
        edges = []
        for ref in refs:
            source = ref.get('feature_id')
            shape = results.get(source)
            if shape is None or not hasattr(shape, 'edges'):
                raise ValueError('A selected edge is unavailable.')
            index = resolve_reference(ref, shape, source, body_names=names.get(source))
            edges.append(list(shape.edges())[index])
        intersect = {POINT_LINE_CONIC: point_through_line_and_conic, POINT_TWO_CIRCLES: point_through_circular_edges,
                     POINT_TWO_CONICS: point_through_conic_edges, POINT_LINE_SPLINE: point_through_line_and_native_spline,
                     POINT_CONIC_SPLINE: point_through_conic_and_native_spline,
                     POINT_TWO_NATIVE_SPLINES: point_through_two_native_splines}
        return intersect.get(method, finite_edge_intersection)(*edges)
    if method == POINT_REVIEWED_NONPARALLEL_CONICS:
        return build_reviewed_nonparallel_conics(kind,args,results,names)
    if method == POINT_REVIEWED_LINE_CONIC:
        return build_reviewed_line_conic(kind,args,results,names)
    if method == POINT_REVIEWED_CIRCLE_PAIR:
        return build_reviewed_circle_point(kind,args,results,names)
    if method == 'point_extended_straight_edges':
        from UI.model.extended_line_point import build_extended_line_point

        return build_extended_line_point(kind, args, results, names)
    if method == 'point_extended_arc_finite_line':
        from UI.model.extended_arc_line_point import build_extended_arc_line_point

        return build_extended_arc_line_point(kind, args, results, names)
    if method == 'point_extended_line_finite_conic':
        from UI.model.extended_line_conic_point import build_extended_line_conic_point

        return build_extended_line_conic_point(kind, args, results, names)
    if method in (SURFACE_MIDPLANE, SURFACE_THREE_PLANES_POINT):
        is_midplane = method == SURFACE_MIDPLANE
        if kind != ('datum_plane' if is_midplane else 'datum_point') or set(args) - {'method', 'references'}:
            raise ValueError('This construction requires only the selected planar supports.')
        planes = mixed_planar_supports(refs, 2 if is_midplane else 3, results, names)
        return midplane_between(*planes, require_exact_parallel=True) if is_midplane else point_through_three_planes(*planes)
    if method == 'point_three_planes':
        if (kind != 'datum_point' or not isinstance(refs, (list, tuple)) or len(refs) != 3
                or any(not isinstance(ref, dict) or ref.get('kind') not in ('plane', 'face') for ref in refs)):
            raise ValueError('Select three reference planes or planar model faces.')
        return point_through_three_planes(*(plane_from_selection(ref, results, names) for ref in refs))
    from UI.model.conic_center_point import POINT_CONIC_CENTER, build_conic_center

    if method == POINT_CONIC_CENTER:
        return build_conic_center(kind, args, results, names)
    from UI.model.conic_face_center import POINT_CONIC_FACE_CENTER, build_conic_face_center

    if method == POINT_CONIC_FACE_CENTER:
        return build_conic_face_center(kind, args, results, names)
    from UI.model.surface_center_point import SURFACE_CENTER_POINT, build_surface_center

    if method == SURFACE_CENTER_POINT:
        return build_surface_center(kind, args, results)
    if method == 'point_center':
        if (kind != 'datum_point' or not isinstance(refs, (list, tuple)) or len(refs) != 1
                or not isinstance(refs[0], dict) or refs[0].get('kind') not in ('edge', 'face')):
            raise ValueError('Select one full circular edge, circular disk, spherical face or toroidal face.')
        reference = refs[0]
        source = reference.get('feature_id')
        shape = results.get(source)
        if shape is None or not hasattr(shape, 'faces') or not hasattr(shape, 'edges'):
            raise ValueError('The geometry used to find the center is unavailable.')
        index = resolve_reference(reference, shape, source, body_names=names.get(source))
        geometry = list(shape.edges() if reference['kind'] == 'edge' else shape.faces())[index]
        return analytic_center(geometry)
    if method == SURFACE_EDGE_PLANE_POINT:
        if (kind != 'datum_point' or set(args) - {'method', 'references', 'edge_type'}
                or not isinstance(refs, (list, tuple)) or len(refs) != 2
                or any(not isinstance(ref, dict) for ref in refs)):
            raise ValueError('Select one finite model edge and one independent planar surface.')
        edge = pinned_surface_construction_edge(refs[0], results, names)
        geometry = edge.geom_type
        if (geometry not in (cad.GeomType.LINE, *CONIC_POINT_EDGES, *SPLINE_POINT_EDGES)
                or args.get('edge_type') != geometry.name):
            raise ValueError('The selected edge no longer has the original intersection type.')
        support = resolve_planar_surface(refs[1], results)
        solver = point_at_native_spline_and_plane if geometry in SPLINE_POINT_EDGES else point_at_edge_and_plane
        return solver(edge, support)
    if method in ('point_edge_plane', POINT_CONIC_PLANE, POINT_SPLINE_PLANE):
        if (kind != 'datum_point' or not isinstance(refs, (list, tuple)) or len(refs) != 2
                or any(not isinstance(ref, dict) for ref in refs)):
            raise ValueError('Select one edge and one planar face or reference plane.')
        edge_ref, plane_ref = refs
        if edge_ref.get('kind') != 'edge' or plane_ref.get('kind') not in ('plane', 'face'):
            raise ValueError('Select one edge and one planar face or reference plane.')
        ref_id = edge_ref.get('feature_id')
        shape = results.get(ref_id)
        if shape is None or not hasattr(shape, 'edges'):
            raise ValueError('The selected edge is unavailable.')
        index = resolve_reference(edge_ref, shape, ref_id, body_names=names.get(ref_id))
        edge = list(shape.edges())[index]
        allowed = {'point_edge_plane': (cad.GeomType.LINE,), POINT_CONIC_PLANE: CONIC_POINT_EDGES,
                   POINT_SPLINE_PLANE: SPLINE_POINT_EDGES}[method]
        if edge.geom_type not in allowed:
            raise ValueError('The selected edge no longer has the original intersection type.')
        solver = point_at_native_spline_and_plane if method == POINT_SPLINE_PLANE else point_at_edge_and_plane
        return solver(edge,plane_from_selection(plane_ref,results,names))
    from UI.model.closed_conic_path import PLANE_CLOSED_PATH,POINT_CLOSED_PATH
    from UI.model.closed_spline_path import PLANE_CLOSED_SPLINE, POINT_CLOSED_SPLINE
    from UI.model.closed_fit_path import PLANE_CLOSED_FIT, POINT_CLOSED_FIT
    from UI.model.closed_mixed_path import PLANE_CLOSED_MIXED, POINT_CLOSED_MIXED
    from UI.model.closed_solid_path import PLANE_CLOSED_SOLID, POINT_CLOSED_SOLID
    if method in (POINT_CLOSED_PATH,PLANE_CLOSED_PATH,POINT_CLOSED_SPLINE,PLANE_CLOSED_SPLINE,
                  POINT_CLOSED_FIT,PLANE_CLOSED_FIT,POINT_CLOSED_MIXED,PLANE_CLOSED_MIXED,
                  POINT_CLOSED_SOLID,PLANE_CLOSED_SOLID):
        from UI.model.closed_conic_path import (
            CLOSED_PATH_START_KINDS,plane_along_closed_conic,point_along_closed_conic,resolve_closed_path,
        )

        modes = set(args) & {'relative','distance'}
        is_plane = method in (PLANE_CLOSED_PATH, PLANE_CLOSED_SPLINE, PLANE_CLOSED_FIT, PLANE_CLOSED_MIXED, PLANE_CLOSED_SOLID)
        spline = method in (POINT_CLOSED_SPLINE, PLANE_CLOSED_SPLINE)
        if spline:
            from UI.model.closed_spline_path import plane_along_closed_spline, point_along_closed_spline

        expected = 'datum_plane' if is_plane else 'datum_point'
        allowed = {'method','references','reverse',*modes}
        if is_plane:
            allowed.add('roll')
        if (kind!=expected or len(modes)!=1 or set(args)-allowed
                or not isinstance(refs,(list,tuple)) or len(refs)!=2 or not isinstance(refs[1],dict)
                or refs[1].get('kind') not in CLOSED_PATH_START_KINDS
                or not isinstance(refs[1].get('feature_id'),str)
                or refs[1].get('kind')=='vertex'
                and (refs[1].get('version')!=3 or refs[1].get('body_frame') is not True)):
            raise ValueError('Choose a closed path and a stable start point on the edge.')
        mode, = modes
        if method in (POINT_CLOSED_FIT, PLANE_CLOSED_FIT, POINT_CLOSED_MIXED, PLANE_CLOSED_MIXED,
                      POINT_CLOSED_SOLID, PLANE_CLOSED_SOLID):
            from UI.model.closed_fit_path import plane_along_closed_fit, point_along_closed_fit, resolve_closed_fit_path

            if method in (POINT_CLOSED_MIXED, PLANE_CLOSED_MIXED):
                from UI.model.closed_mixed_path import resolve_closed_mixed_path

                edge = resolve_closed_mixed_path(refs[0],results)
            elif method in (POINT_CLOSED_SOLID, PLANE_CLOSED_SOLID):
                from UI.model.closed_solid_path import resolve_closed_solid_path

                edge = resolve_closed_solid_path(refs[0],results,names,plane=is_plane)
            else:
                edge = resolve_closed_fit_path(refs[0],results)
            plane_solver, point_solver = plane_along_closed_fit, point_along_closed_fit
        else:
            edge = resolve_closed_path(refs[0],results,names,spline=spline)
            if spline:
                plane_solver, point_solver = plane_along_closed_spline, point_along_closed_spline
            else:
                plane_solver, point_solver = plane_along_closed_conic, point_along_closed_conic
        start = point_from_selection(refs[1],results,names)
        value = number(args[mode],'length' if mode=='distance' else 'scalar')
        reverse = args.get('reverse',False)
        if is_plane:
            return plane_solver(edge,start,mode,value,reverse=reverse,roll=number(args.get('roll',0.),'angle'))
        return point_solver(edge,start,mode,value,reverse=reverse)
    if method in ('plane_along_path', 'point_along_path'):
        from UI.model.plane_along_path import (
            PATH_CHAIN, chain_object_station, object_station, path_chain_station, plane_along_edge, point_along_edge,
            resolve_path_frame, resolve_path_chain,
        )

        expected_kind = 'datum_plane' if method == 'plane_along_path' else 'datum_point'
        version2 = args.get('path_v2') is True
        modes = set(args) & {'relative', 'distance', 'object_offset'}
        chain = args.get(PATH_CHAIN) is True
        if (kind != expected_kind or len(modes) != 1 or ('path_v2' in args and not version2)
                or (PATH_CHAIN in args and not chain) or chain and version2
                or set(args) - {'method', 'references', 'path_v2', PATH_CHAIN, *modes}
                or not isinstance(refs, (list, tuple))):
            raise ValueError('Choose exactly one extent along the path.')
        mode, = modes
        if chain:
            if mode == 'object_offset':
                if len(refs) < 4 or not isinstance(refs[-1], dict) or refs[-1].get('kind') not in OFFSET_OBJECT_KINDS:
                    raise ValueError('Select an associative point on the path.')
                edges, frame = resolve_path_chain(refs[:-1], results, names, allow_inline=True)
                target = point_from_selection(refs[-1], results, names)
                value = chain_object_station(edges, target) + number(args[mode])
                mode = 'distance'
                if abs(value) <= 1.e-8:
                    value = 0.
            else:
                edges, frame = resolve_path_chain(refs, results, names, allow_inline=True)
                value = number(args[mode])
            return path_chain_station(edges, frame, mode, value, plane=expected_kind == 'datum_plane')
        if mode == 'object_offset':
            if (not version2 or len(refs) != 3 or not isinstance(refs[-1], dict)
                    or refs[-1].get('kind') not in OFFSET_OBJECT_KINDS):
                raise ValueError('Select an associative point on the path.')
            edge, start, frame = resolve_path_frame(refs[:2], results, names,
                                                    extended=True, allow_inline_reverse=True)
            target = point_from_selection(refs[-1], results, names)
            distance = object_station(edge, start, target)
            value = distance + number(args[mode])
            if abs(value) <= 1e-8 * max(edge.length, 1.):
                value = 0.
            mode = 'distance'
        else:
            edge, start, frame = resolve_path_frame(refs, results, names,
                                                    extended=version2, allow_inline_reverse=True)
            value = number(args[mode])
        if expected_kind == 'datum_point':
            return point_along_edge(edge, start, mode, value, extended=version2)
        return plane_along_edge(edge, start, mode, value, body_frame=frame, extended=version2)
    if kind == 'datum_point':
        return point_from_selection(refs[0], results, names)
    if method in (AXIS_NORMAL_CURVED, AXIS_NORMAL_CONE_TORUS, AXIS_NORMAL_SPLINE):
        if (kind != 'datum_axis' or not isinstance(refs, (list, tuple)) or len(refs) != 2
                or any(not isinstance(ref, dict) for ref in refs)
                or refs[0].get('kind') != 'face' or refs[1].get('kind') not in ('vertex', 'datum_point')):
            raise ValueError('Select one supported curved face and a point on it.')
        ref = refs[0]
        source_id = ref.get('reference', {}).get('feature_id')
        _, face = resolve_operation_geometry(ref, results.get(source_id), source_id, names.get(source_id))
        allowed = {
            AXIS_NORMAL_CURVED: LEGACY_CURVED_NORMAL_FACES,
            AXIS_NORMAL_CONE_TORUS: CONE_TORUS_NORMAL_FACES,
            AXIS_NORMAL_SPLINE: SPLINE_NORMAL_FACES,
        }[method]
        if face.geom_type not in allowed:
            raise ValueError('The selected face no longer has the original curved normal support.')
        solver = axis_normal_on_native_spline if method == AXIS_NORMAL_SPLINE else axis_normal_on_curved_face
        return solver(face, point_from_selection(refs[1], results, names))
    if method == SURFACE_SKETCH_PLANE:
        if (kind != 'datum_plane' or set(args) - {'method', 'references', 'display_extent'}
                or not isinstance(refs, (list, tuple)) or len(refs) != 1):
            raise ValueError('The sketch plane needs one linked planar surface.')
        return resolve_planar_surface(refs[0], results)
    if method == SURFACE_CENTER_AXIS:
        if kind != 'datum_axis' or not isinstance(refs, (list, tuple)) or len(refs) != 1:
            raise ValueError('Choose one cylindrical, conical or toroidal surface for its center axis.')
        return analytic_surface_axis(resolve_curved_surface(refs[0], results, ANALYTIC_AXIS_FACES))
    if method == SURFACE_CURVED_NORMAL_AXIS:
        if (kind != 'datum_axis' or not isinstance(refs, (list, tuple)) or len(refs) != 2
                or any(not isinstance(ref, dict) for ref in refs)
                or refs[0].get('kind') != SURFACE_CURVED_FACE or refs[1].get('kind') not in ('vertex', 'datum_point')):
            raise ValueError('Choose an analytic curved surface and one point on its finite face.')
        return axis_normal_on_curved_face(resolve_curved_surface(refs[0], results, CURVED_NORMAL_FACES),
                                          point_from_selection(refs[1], results, names))
    if method == SURFACE_NORMAL_AXIS:
        if (kind != 'datum_axis' or not isinstance(refs, (list, tuple)) or len(refs) != 2
                or any(not isinstance(ref, dict) for ref in refs)
                or refs[0].get('kind') != SURFACE_PLANE or refs[1].get('kind') not in ('vertex', 'datum_point')):
            raise ValueError('Choose a planar surface and one model vertex or construction point.')
        return axis_perpendicular_to_plane(resolve_planar_surface(refs[0], results), point_from_selection(refs[1], results, names))
    if method == SURFACE_TWO_PLANES_AXIS:
        if (kind != 'datum_axis' or not isinstance(refs, (list, tuple)) or len(refs) != 2
                or any(not isinstance(ref, dict) or ref.get('kind') not in ('plane', 'face', SURFACE_PLANE) for ref in refs)
                or not any(ref['kind'] == SURFACE_PLANE for ref in refs)):
            raise ValueError('Choose two planar supports including an independent planar surface.')
        planes = tuple(resolve_planar_surface(ref, results) if ref['kind'] == SURFACE_PLANE
                       else plane_from_selection(ref, results, names) for ref in refs)
        return axis_through_planes(*planes)
    if method == 'axis_normal_through_point':
        if (kind != 'datum_axis' or not isinstance(refs, (list, tuple)) or len(refs) != 2
                or any(not isinstance(ref, dict) for ref in refs)
                or refs[0].get('kind') not in ('plane', 'face') or refs[1].get('kind') not in ('vertex', 'datum_point')):
            raise ValueError('Select one planar face or reference plane and one model vertex or construction point.')
        plane = plane_from_selection(refs[0], results, names)
        point = point_from_selection(refs[1], results, names)
        return axis_perpendicular_to_plane(plane, point)
    if method == 'axis_two_planes':
        if kind != 'datum_axis' or len(refs) != 2 or any(not isinstance(ref, dict)
                                                        or ref.get('kind') not in ('plane', 'face') for ref in refs):
            raise ValueError('Select two reference planes or planar model faces.')
        return axis_through_planes(*(plane_from_selection(ref, results, names) for ref in refs))
    if method == 'axis_from_geometry':
        if kind != 'datum_axis' or not isinstance(refs, (list, tuple)) or len(refs) != 1 or not isinstance(refs[0], dict):
            raise ValueError('Select one straight edge or one cylindrical, conical or toroidal face.')
        return axis_from_selection(refs[0], results, names)
    if method in ('two_points', 'three_points'):
        start, second, *others = (point_from_selection(ref, results, names) for ref in refs)
        line = second - start
        if line.length <= 1e-8:
            raise ValueError('Select distinct construction points.')
        if method == 'two_points':
            return cad.Axis(start, line)
        normal = line.cross(others[0] - start)
        if normal.length <= 1e-8:
            raise ValueError('Choose three points that are not on the same line.')
        return cad.Plane(start + normal.normalized() * number(args.get('offset', 0)), x_dir=line, z_dir=normal)
    if method == 'midplane':
        return midplane_between(*(plane_from_selection(ref, results, names) for ref in refs))
    if method in SURFACE_OFFSET_METHODS:
        to_object = method == SURFACE_OFFSET_TO_OBJECT
        if (kind != 'datum_plane' or set(args) - {'method', 'references', 'offset'}
                or not isinstance(refs, (list, tuple)) or len(refs) != 1 + to_object
                or any(not isinstance(ref, dict) for ref in refs)
                or (to_object and refs[1].get('kind') not in OFFSET_OBJECT_KINDS)):
            raise ValueError('Select one linked planar surface and, for To Object, one associative point.')
        plane = resolve_planar_surface(refs[0], results)
        target = point_from_selection(refs[1], results, names) if to_object else None
        return offset_plane(plane, number(args.get('offset', 0)), target)
    if method == OFFSET_TO_OBJECT:
        if (kind != 'datum_plane' or set(args) - {'method', 'references', 'offset'}
                or not isinstance(refs, (list, tuple)) or len(refs) != 2
                or any(not isinstance(ref, dict) for ref in refs)
                or refs[0].get('kind') not in ('plane', 'face')
                or refs[1].get('kind') not in OFFSET_OBJECT_KINDS):
            raise ValueError('Select one planar source and an associative point for Offset Plane.')
        plane = plane_from_selection(refs[0], results, names)
        target = point_from_selection(refs[1], results, names)
        return offset_plane(plane, number(args.get('offset', 0)), target)
    if method == 'offset':
        plane = plane_from_selection(refs[0], results, names)
        displacement = number(args.get('offset', 0))
        # Historical offsets are not restricted by the new panel's range.
        return cad.Plane(plane.origin + plane.z_dir * displacement, x_dir=plane.x_dir, z_dir=plane.z_dir)
    if method == 'two_edges':
        if kind != 'datum_plane' or len(refs) != 2:
            raise ValueError('Select two straight model edges.')
        edges, frames = [], []
        for ref in refs:
            if not isinstance(ref, dict) or ref.get('kind') != 'edge':
                raise ValueError('The plane requires two associative straight-edge references.')
            source_id = ref.get('feature_id')
            shape, body_names = results.get(source_id), names.get(source_id, ())
            if shape is None or not hasattr(shape, 'edges'):
                raise ValueError('A selected edge is unavailable.')
            index = resolve_reference(ref, shape, source_id, body_names=body_names)
            edges.append(list(shape.edges())[index])
            body_id = ref.get('body_id')
            frames.append(shape.solids()[body_names.index(body_id)].location
                          if body_id is not None and body_names.count(body_id) == 1 else None)
        return plane_through_edges(*edges, frames=frames)
    if method == 'tangent':
        if kind != 'datum_plane' or len(refs) != 1 or not isinstance(refs[0], dict) or refs[0].get('kind') != 'face':
            raise ValueError('Select one cylindrical face for the tangent plane.')
        ref = refs[0].get('reference')
        if not isinstance(ref, dict) or ref.get('kind') != 'face':
            raise ValueError('The tangent plane requires an associative face reference.')
        source_id = ref.get('feature_id')
        shape = results.get(source_id)
        if shape is None or not hasattr(shape, 'faces'):
            raise ValueError('The selected cylindrical face is unavailable.')
        index = resolve_reference(ref, shape, source_id, body_names=names.get(source_id))
        return tangent_plane(list(shape.faces())[index], number(args.get('angle', 0)))
    if method in ('angle', ANGLE_PLANE, SURFACE_ANGLE_PLANE):
        native = method != 'angle'
        on_surface = method == SURFACE_ANGLE_PLANE
        if native and (
                kind != 'datum_plane' or set(args) - {'method', 'references', 'angle', 'offset'}
                or not isinstance(refs, (list, tuple)) or not 1 <= len(refs) <= 2
                or any(not isinstance(ref, dict) for ref in refs)
                or refs[0].get('kind') not in ('coordinates', 'datum_axis', 'edge', 'sketch_curve')
                or (on_surface and (len(refs) != 2 or refs[1].get('kind') != SURFACE_PLANE))
                or (not on_surface and len(refs) == 2 and refs[1].get('kind') not in ('plane', 'face'))):
            raise ValueError('Choose a straight axis and an optional plane containing that axis.')
        if on_surface and refs[0]['kind'] == 'edge':
            if (not isinstance(edge := refs[0].get('reference'), dict)
                    or edge.get('version') != 3 or edge.get('body_frame') is not True):
                raise ValueError('The rotation edge needs a stable body identity.')
        axis = axis_from_selection(refs[0], results, names)
        if len(refs) == 2:
            reference = (resolve_planar_surface(refs[1], results) if on_surface
                         else plane_from_selection(refs[1], results, names))
            if (abs(reference.z_dir.dot(axis.direction)) > 1e-8 or
                    abs((axis.position - reference.origin).dot(reference.z_dir)) > 1e-6):
                raise ValueError('The reference plane must contain the selected axis.')
            normal = reference.z_dir
        else:
            world = cad.Vector(0, 0, 1) if abs(axis.direction.Z) < .99 else cad.Vector(1, 0, 0)
            normal = world - axis.direction * axis.direction.dot(world)
        angle = number(args.get('angle', 0))
        if native and (not math.isfinite(angle) or abs(angle) > 360.):
            raise ValueError('The plane angle must be between −360° and 360°.')
        end = cad.Vertex(axis.position + normal.normalized()).rotate(axis, angle).center()
        result = cad.Plane(axis.position, x_dir=axis.direction, z_dir=end - axis.position)
        return offset_plane(result, number(args.get('offset', 0))) if native else result
    raise ValueError('Unsupported construction method.')


def selected_construction_references(manager, *, body_local_planes=False, body_local_vertices=False,
                                     body_local_axes=False, curved_normal_faces=False, independent_planar_surfaces=False, independent_center_axes=False):
    graph = manager.parametric_graph
    source_id = graph.latest_solid_id
    vertices = list(manager.current_part.vertices()) if manager.current_part is not None else []
    points = []
    for coordinates in manager.selected_vertices:
        position = cad.Vector(coordinates)
        matches = [index for index, vertex in enumerate(vertices) if (position - vertex.center()).length <= 1e-7]
        if len(matches) == 1:
            points.append(make_reference(source_id, manager.current_part, 'vertex', matches[0], graph.body_names.get(source_id),
                                         body_frame=body_local_vertices))
    planes, axes = [], []
    for i in sorted(manager.selected_edge_indices):
        if body_local_axes:
            ref = make_reference(source_id, manager.current_part, 'edge', i, graph.body_names.get(source_id),
                                 body_frame=True)
            axes.append({'kind': 'edge', 'reference': ref})
        else:
            axes.append(manager.operation_geometry_selection('edge', i))
    _, sketch_curves = manager.selected_sketch_operation_inputs()
    for sketch_id, name in sketch_curves:
        edges = [edge for key, edge in projectable_sketch_curves(graph.results.get(sketch_id)) if key == name]
        if len(edges) == 1 and edges[0].geom_type == cad.GeomType.LINE:
            axes.append({'kind': 'sketch_curve', 'feature_id': sketch_id, 'curve': name})
    face_indices = set(manager.selected_face_ids)
    if (body_local_planes or body_local_axes) and manager.selected_face_id >= 0:
        face_indices.add(manager.selected_face_id)
    for i in sorted(face_indices):
        face = list(manager.current_part.faces())[i]
        if face.geom_type == cad.GeomType.PLANE:
            if body_local_planes:
                reference = make_reference(source_id, manager.current_part, 'face', i, graph.body_names.get(source_id),
                                           body_frame=True)
                planes.append({'kind': 'face', 'reference': reference})
            else:
                planes.append(manager.operation_geometry_selection('face', i))
        elif curved_normal_faces and face.geom_type in (CURVED_NORMAL_FACES | SPLINE_NORMAL_FACES):
            ref = make_reference(source_id, manager.current_part, 'face', i, graph.body_names.get(source_id),
                                 body_frame=True)
            planes.append({'kind': 'face', 'reference': ref})
        elif body_local_axes and face.geom_type in ANALYTIC_AXIS_FACES:
            ref = make_reference(source_id, manager.current_part, 'face', i, graph.body_names.get(source_id),
                                 body_frame=True)
            axes.append({'kind': 'face', 'reference': ref})
        elif face.geom_type == cad.GeomType.CYLINDER:
            axes.append(manager.operation_geometry_selection('face', i))
    for (kind, identity), name in manager.project_plane_names().items():
        if manager.plotter.actors.get(name) not in manager.selected_scene_actors:
            continue
        if kind == 'datum':
            geometry = graph.results.get(identity)
            if isinstance(geometry, cad.Axis):
                axes.append({'kind': 'datum_axis', 'feature_id': identity})
            elif isinstance(geometry, cad.Vector):
                points.append({'kind': 'datum_point', 'feature_id': identity})
            elif isinstance(geometry, cad.Plane):
                planes.append({'kind': 'plane', 'feature_id': identity})
        elif kind == 'origin':
            normal = {'XY': [0, 0, 1], 'XZ': [0, 1, 0], 'YZ': [1, 0, 0]}[identity]
            planes.append({'kind': 'plane', 'origin': [0, 0, 0], 'normal': normal})
    for feature_id, actors in manager.sketch_spatial_by_feature.items():
        sketch = graph.results.get(feature_id)
        state = getattr(sketch, 'constraint_status', None)
        selected = [actor.mapper.dataset.points[0] for actor in actors
                    if actor in manager.selected_scene_actors and actor in manager.sketch_point_actors]
        if state is None:
            if selected and hasattr(sketch, 'spatial_points'):
                positions = _spatial_points(sketch)
                for coordinate in selected:
                    names = [name for name, position in positions.items()
                             if (cad.Vector(tuple(position)) - cad.Vector(tuple(coordinate))).length <= 1e-7]
                    if names:
                        points.append({'kind': 'spatial_point', 'feature_id': feature_id, 'name': names[0]})
            continue
        for coordinate in selected:
            local = sketch.plane.to_local_coords(tuple(coordinate))
            names = [name for name, point in state.points.items()
                     if (local - cad.Vector(*point)).length <= 1e-7]
            if names:
                points.append({'kind': 'sketch_point', 'feature_id': feature_id, 'name': names[0]})
    if independent_planar_surfaces or independent_center_axes:
        selection = getattr(manager, 'project_selection', None)
        if selection is not None:
            for display in selection.selected_native_surfaces():
                if independent_center_axes:
                    axes.append(curved_surface_selection(display, ANALYTIC_AXIS_FACES))
                elif (curved_normal_faces and hasattr(display.native, 'face')
                        and display.native.face.geom_type != cad.GeomType.PLANE):
                    planes.append(curved_surface_selection(display, CURVED_NORMAL_FACES))
                else:
                    planes.append(planar_surface_selection(display))
    return points, planes, axes
