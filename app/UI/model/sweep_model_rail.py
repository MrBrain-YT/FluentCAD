"""Body-local Sweep guide rails and exact synchronized circular guide motion."""

from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.plane_along_path import path_plane_references, solid_chain_references


MODEL_GUIDE_RAIL = 'sweep_model_guide'
CIRCULAR_RAIL = 'sweep_circular_guide'
CIRCULAR_CHAIN_ARCHIVE = 452
CLOSED_CIRCULAR_RAIL = 'sweep_closed_circular_rail'
CLOSED_CIRCULAR_RAIL_ARCHIVE = 455
MODEL_GUIDE_ARCHIVE = 268
MAX_RAIL_EDGES = 16


def validate_model_guide(refs):
    if not isinstance(refs, list) or not 2 <= len(refs) <= MAX_RAIL_EDGES + 1:
        raise ValueError('Choose one to sixteen native guide edges and their start vertex.')
    keys = set()
    for index, reference in enumerate(refs):
        kind = 'vertex' if index == len(refs)-1 else 'edge'
        if (not isinstance(reference, dict) or reference.get('version') != 3 or reference.get('kind') != kind
                or not isinstance(reference.get('feature_id'), str) or not reference['feature_id']
                or not isinstance(reference.get('body_id'), str) or not reference['body_id']
                or reference.get('body_frame') is not True or reference.get('track_survivors') is not False
                or not isinstance(reference.get('local'), dict)):
            raise ValueError('Sweep needs an exact body-local guide rail and start vertex.')
        keys.add((reference['feature_id'], reference['body_id']))
    if len(keys) != 1:
        raise ValueError('A native guide rail must stay on one body in one model step.')
    return refs


def native_guide_references(shape, identity, names, picked):
    from copy import deepcopy

    requested = tuple(picked)
    if any(type(index) is not int for index in requested) or len(set(requested)) != len(requested):
        raise ValueError('Choose different native guide edges.')
    ids = tuple(sorted(requested))
    if not 1 <= len(ids) <= MAX_RAIL_EDGES:
        raise ValueError('Choose one to sixteen native guide edges and their start vertex.')
    if len(ids) == 1:
        refs = path_plane_references(shape, identity, names, ids[0], extended=True)
    else:
        refs = solid_chain_references(shape, identity, names, ids)
    refs = deepcopy(refs)
    for reference in refs:
        reference['track_survivors'] = False
    return validate_model_guide(refs)


def rebuild_model_guide(refs, results, body_names):
    from UI.model.sketch_sweep import sweep_model_path

    validate_model_guide(refs)
    edges = sweep_model_path(refs, len(refs) > 2, results, body_names, tolerance=1.e-6)
    if any(edge.is_closed for edge in edges):
        raise ValueError('Choose one open native guide rail.')
    return tuple(edges)


@dataclass(frozen=True, slots=True)
class CircularTransport:
    station: cad.Vector
    center: cad.Vector
    axis: cad.Vector
    radial: cad.Vector
    angle: float
    tolerance: float
    closed: bool = False

    def result(self, section, fraction):
        # OCC must not revolve a profile that crosses to the opposite
        # radial half-plane, even when a very short fraction might appear
        # to produce a valid-looking cap.
        radial_frame = cad.Plane(self.center, x_dir=self.radial, z_dir=self.axis)
        local = radial_frame.to_local_coords(section)
        bounds = local.bounding_box(optimal=True)
        if bounds.min.X <= self.tolerance:
            raise ValueError('The circular guide section crosses or touches the rotation axis.')
        if max(abs(bounds.min.Y), abs(bounds.max.Y)) > self.tolerance:
            raise ValueError('The circular guide needs a section on the start meridian plane.')
        sweep = self.angle * fraction
        if not (self.closed and fraction == 1.) and not 1.e-7 < sweep < math.tau - 1.e-8:
            raise ValueError('Choose a finite nonzero circular guide sweep below a full turn.')
        result = cad.Solid.revolve(section, math.degrees(sweep), cad.Axis(self.center, self.axis))
        centroid_distance = (section.center(cad.CenterOf.MASS) - self.center).dot(self.radial)
        expected = section.area * centroid_distance * sweep
        if (not result.is_valid or expected <= 1.e-9
                or not math.isclose(result.volume, expected, rel_tol=2.e-7, abs_tol=1.e-7)):
            raise ValueError('Could not verify the exact circular sweep volume.')
        return result


def _circle(edge, *, closed=False):
    if not isinstance(edge, cad.Edge) or edge.geom_type != cad.GeomType.CIRCLE or edge.is_closed != closed:
        raise ValueError('Choose two exact full circles for Closed Circular Rail.' if closed else
                         'Synchronized circular guides require open circular arcs.')
    data = BRepAdaptor_Curve(edge.wrapped).Circle()
    center = cad.Vector(data.Location().Coord())
    start = edge.position_at(0.)
    stop = edge.position_at(1.)
    radius = data.Radius()
    sign = (start - center).cross(edge.tangent_at(0.)).normalized()
    toll = max(1.e-7, radius * 2.e-9)
    angle = edge.length / radius
    valid_angle = abs(angle-math.tau) <= 1.e-8 if closed else 1.e-7 < angle < math.tau - 1.e-8
    if not math.isfinite(angle) or not radius > toll or not valid_angle:
        raise ValueError('Choose finite circular arcs with nonzero radii and span.')
    return center, radius, start, stop, sign, angle


@dataclass(frozen=True, slots=True)
class _ArcRun:
    center: cad.Vector
    radius: float
    first: cad.Vector
    last: cad.Vector
    axis: cad.Vector
    angle: float

    @property
    def tangent(self):
        return self.axis.cross(self.first - self.center).normalized()


def _circular_run(edges):
    """Certify one open, forward traversal of one native circle."""
    edges = tuple(edges)
    if not 1 <= len(edges) <= MAX_RAIL_EDGES:
        raise ValueError('Choose one to sixteen consecutive circular arcs for each guide chain.')
    center, radius, first, last, axis, first_angle = _circle(edges[0])
    tolerance = max(2.e-7, 2.e-9 * radius)
    angles = [first_angle]
    for edge in edges[1:]:
        origin, size, entry, exit, direction, span = _circle(edge)
        if ((origin - center).length > tolerance or abs(size - radius) > tolerance
                or direction.cross(axis).length > 1.e-9):
            raise ValueError('Each chain must stay on one circular support.')
        if direction.dot(axis) <= 0.:
            raise ValueError('A circular guide chain cannot reverse or overlap.')
        if (last - entry).length > tolerance:
            raise ValueError('Connect consecutive circular arcs without any gap.')
        last = exit
        angles.append(span)
    angle = math.fsum(angles)
    if not 1.e-7 < angle < math.tau - 1.e-8:
        raise ValueError('A circular guide chain must cover less than one full turn.')
    radial = (first - center).normalized()
    tangent = axis.cross(radial)
    expected = center + radius * (radial * math.cos(angle) + tangent * math.sin(angle))
    if (last - expected).length > tolerance:
        raise ValueError('The circular guide chain has inconsistent angular stations.')
    return _ArcRun(center, radius, first, last, axis, angle)


def circular_chain_archive_used(args):
    """Old readers only accepted one arc on each side of this mode."""
    return args.get(CIRCULAR_RAIL) is True and any(
        isinstance(args.get(name), list) and len(args[name]) > single
        for name, single in (('path', 1), ('solid_path', 2), ('guide', 1), (MODEL_GUIDE_RAIL, 2))
    )


def validate_closed_circular_rail(args):
    if CLOSED_CIRCULAR_RAIL not in args:
        return False
    from UI.model.sketch_sweep import RAIL_PREFIX
    from UI.model.sweep_curved_rail import CURVED_RAIL_SCALE, SPATIAL_RAIL_ROTATION
    from UI.model.sweep_planar_normal_rail import PLANAR_NORMAL_RAIL

    if (args[CLOSED_CIRCULAR_RAIL] is not True or args.get(CIRCULAR_RAIL) is not True
            or any(not isinstance(args.get(field), list) or len(args[field]) != 1 for field in ('path', 'guide'))
            or any(field in args for field in ('solid_path', MODEL_GUIDE_RAIL, RAIL_PREFIX,
                                               CURVED_RAIL_SCALE, SPATIAL_RAIL_ROTATION, PLANAR_NORMAL_RAIL))):
        raise ValueError('Closed Circular Rail needs one full sketch circle in each selection field.')
    return True


def matched_closed_circular_transport(section, path_edges, guide_edges):
    """Use the profile's positive meridian, not either circle's stored seam."""
    if len(path_edges) != 1 or len(guide_edges) != 1:
        raise ValueError('Choose two exact full circles for Closed Circular Rail.')
    pc, pr, _, _, axis, _ = _circle(path_edges[0], closed=True)
    gc, gr, _, _, ga, _ = _circle(guide_edges[0], closed=True)
    shift = gc-pc
    tolerance = max(2.e-7, 2.e-9*max(pr, gr, shift.length))
    if (shift-axis*shift.dot(axis)).length > tolerance or ga.cross(axis).length > 1.e-9:
        raise ValueError('Closed Circular Rail requires both circles on the same rotation axis.')
    if abs(pr-gr) <= tolerance and shift.length <= tolerance:
        raise ValueError('The circular guide must be separate from the path.')
    normal = section.normal_at()
    location = section.center(cad.CenterOf.MASS)-pc
    radial = location-axis*location.dot(axis)
    if (radial.length <= tolerance or abs(normal.dot(axis)) > 1.e-8
            or abs(location.dot(normal)) > tolerance):
        raise ValueError('Closed Circular Rail needs a profile in a meridian plane through the circle axis.')
    radial = radial.normalized()
    if abs(normal.dot(axis.cross(radial))) < 1.-1.e-8:
        raise ValueError('Closed Circular Rail needs a profile perpendicular to its starting station.')
    return CircularTransport(pc+radial*pr, pc, axis, radial, math.tau, tolerance, closed=True)


def matched_circular_transport(section, path_edges, guide_edges):
    """Resolve constant-spacing concentric arc chains even with different breaks."""
    path, guide = _circular_run(path_edges), _circular_run(guide_edges)
    pc, pr, start, end, axis, angle = path.center, path.radius, path.first, path.last, path.axis, path.angle
    gc, gr, a, b, ga, sweep = guide.center, guide.radius, guide.first, guide.last, guide.axis, guide.angle
    radial = (start-pc).normalized()
    tolerance = max(2.e-7, 2.e-9 * max(pr, gr, (gc - pc).length))
    shift = gc - pc
    if (shift - axis * shift.dot(axis)).length > tolerance or ga.cross(axis).length > 1.e-9:
        raise ValueError('The circular path and rail must share the same rotation axis.')
    if abs(pr-gr) <= tolerance and shift.length <= tolerance:
        raise ValueError('The circular guide must be separate from the path.')
    if abs(angle - sweep) > 1.e-8:
        raise ValueError('The circular path and rail must cover the same angle.')
    expected_end = (end-pc).normalized()
    start_options = ((a, b, ga), (b, a, -ga))
    if not any(direction.dot(axis) > 1.-1.e-9 and ((first-gc).normalized()-radial).length <= 1.e-8
               and ((last-gc).normalized()-expected_end).length <= 1.e-8
               for first, last, direction in start_options):
        raise ValueError('The guide arc must start and end at the same angular stations as the path.')
    if (abs(section.normal_at().dot(path.tangent)) < 1.-1.e-8
            or abs((start-section.center()).dot(section.normal_at())) > tolerance):
        raise ValueError('The circular guide needs a section perpendicular to the path at the first station.')
    return CircularTransport(start, pc, axis, radial, angle, tolerance)


def oriented_native_wire(section, segments, rail_edges):
    """Orient a saved open native rail by the two section stations of the path."""
    if not segments or not rail_edges:
        raise ValueError('Choose a path and guide rail.')
    p, q = segments[0].position_at(0.), segments[-1].position_at(1.)
    t0, t1 = segments[0].tangent_at(0.), segments[-1].tangent_at(1.)
    if (p-q).length <= 1.e-7:
        raise ValueError('A native model guide requires an open sweep path.')
    a, b = rail_edges[0].position_at(0.), rail_edges[-1].position_at(1.)
    tolerance = max(1.e-6, 5.e-9 * max(sum(edge.length for edge in segments),
                                       sum(edge.length for edge in rail_edges)))
    if abs(t0.dot(section.normal_at())) < 1.-1.e-8:
        raise ValueError('A native model guide requires the section perpendicular to the start of the path.')

    def pair(first, last):
        start_delta, end_delta = first-p, last-q
        if abs(t0.dot(start_delta)) <= tolerance and abs(t1.dot(end_delta)) <= tolerance:
            return start_delta.length**2 + end_delta.length**2
        return math.inf

    forward, reverse = pair(a,b), pair(b,a)
    if not math.isfinite(min(forward,reverse)):
        raise ValueError('The model guide must meet the start and end planes of the sweep.')
    if math.isclose(forward, reverse, abs_tol=tolerance**2, rel_tol=1.e-10):
        raise ValueError('The native guide direction is ambiguous at the two end stations.')
    if reverse < forward:
        rail_edges = tuple(edge.reversed() for edge in reversed(rail_edges))
    guide = cad.Wire(rail_edges)
    path = cad.Wire(segments)
    if not guide.is_valid or guide.is_closed or path.distance_to(guide) <= tolerance:
        raise ValueError('The model guide intersects the sweep path or is not a finite open chain.')
    return guide


def collinear_rail_chain(edges):
    """Merge only a consecutive, straight, nonbacktracking chain for section laws."""
    if len(edges) <= 1:
        return tuple(edges)
    if any(edge.geom_type != cad.GeomType.LINE for edge in edges):
        return tuple(edges)
    first, last = edges[0].position_at(0.), edges[-1].position_at(1.)
    delta = last-first
    if delta.length <= 1.e-7:
        return tuple(edges)
    forward = delta.normalized()
    tolerance = max(1.e-7, 1.e-9 * delta.length)
    before = first
    for edge in edges:
        a, b = edge.position_at(0.), edge.position_at(1.)
        if ((a-before).length > tolerance or (b-a).dot(forward) <= tolerance
                or forward.cross(b-first).length > tolerance):
            return tuple(edges)
        before = b
    return (cad.Edge.make_line(first,last),)
