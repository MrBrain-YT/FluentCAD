"""One exact open shell through reviewed line or coaxial-arc sketch sections."""

from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepBuilderAPI import BRepBuilderAPI_Sewing
from OCP.BRepFill import BRepFill
from OCP.Standard import Standard_Failure
from OCP.TopAbs import TopAbs_SHELL
from OCP.TopoDS import TopoDS


from UI.model.shell_region_bookmark import loft_span_id


RULED_LOFT_KIND = 'ruled_surface_loft'
MAX_RULED_LOFT_SECTIONS = 8
_TOL = 1.e-7


@dataclass(frozen=True)
class Section:
    source: str
    token: str
    reverse: bool


def ruled_loft_sections(parameters):
    if (not isinstance(parameters, dict) or set(parameters) != {'ruled_sections'}
            or not isinstance(rows := parameters['ruled_sections'], list)
            or not 2 <= len(rows) <= MAX_RULED_LOFT_SECTIONS):
        raise ValueError('Select 2–8 saved open sections for a ruled surface loft.')
    valid = []
    for row in rows:
        if (not isinstance(row, dict) or set(row) != {'source', 'token', 'reverse'}
                or type(row['reverse']) is not bool
                or any(not isinstance(row[key], str) or not 0 < len(row[key]) <= 4096 for key in ('source', 'token'))):
            raise ValueError('Invalid native ruled loft section.')
        valid.append(Section(**row))
    if len({item.source for item in valid}) != len(valid) or valid[0].reverse:
        raise ValueError('Use distinct sketches and keep the first section direction.')
    return tuple(valid)


def ruled_loft_dependencies(parameters):
    return {entry.source for entry in ruled_loft_sections(parameters)}


def _inputs(sections, results):
    from UI.model.surface_body import resolve_surface_segment

    sketches, edges = [], []
    for row in sections:
        sketch = results.get(row.source)
        edge = resolve_surface_segment(sketch, row.token)
        if not edge.is_valid or edge.is_closed or edge.length <= _TOL:
            raise ValueError('A ruled loft section must be one finite open line or arc.')
        sketches.append(sketch)
        edges.append(edge)
    if len({edge.geom_type for edge in edges}) != 1:
        raise ValueError('Use all straight sections or all coaxial circular arcs.')
    axis = sketches[0].plane.z_dir.normalized()
    if any(sketch.plane.z_dir.cross(axis).length >= 1.e-8 for sketch in sketches):
        raise ValueError('Choose sections on distinct parallel sketch planes.')
    root = sketches[0].plane.origin
    stations = tuple((sketch.plane.origin - root).dot(axis) for sketch in sketches)
    direction = 1. if stations[-1] >= 0. else -1.
    if any(not _TOL <= direction * (b - a) <= 1.e6 for a, b in zip(stations, stations[1:])):
        raise ValueError('Order the sections by increasing or decreasing distance between their sketch planes.')
    return tuple(edges), axis


def _arc_angle(edge):
    value = edge.length / edge.radius
    if not 1.e-7 < value <= math.pi + 1.e-8:
        raise ValueError('Ruled loft arcs must have the same finite sweep up to 180°.')
    return value


def _radial(edge, fraction):
    return (edge.position_at(fraction) - edge.arc_center).normalized()


def _arc_pair(first, second, axis):
    if ((first.arc_center - second.arc_center).cross(axis).length > _TOL
            or not math.isclose(_arc_angle(first), _arc_angle(second), rel_tol=0., abs_tol=1.e-8)):
        raise ValueError('Circular loft sections must share one axis and the same angular span.')
    forwards = all((_radial(first, x) - _radial(second, x)).length <= 1.e-7 for x in (0., .5, 1.))
    backwards = all((_radial(first, x) - _radial(second, 1. - x)).length <= 1.e-7 for x in (0., .5, 1.))
    if forwards == backwards:
        raise ValueError('The endpoints of the coaxial arcs do not correspond.')
    return backwards


def _required_flip(first, second, axis):
    if first.geom_type == cad.GeomType.CIRCLE:
        return _arc_pair(first, second, axis)
    a = (first.end_point() - first.start_point()).normalized()
    b = (second.end_point() - second.start_point()).normalized()
    dot = a.dot(b)
    if abs(dot) <= .001:
        raise ValueError('The rulings are ambiguous between almost perpendicular sections.')
    return dot < 0.


def _orient(edges, axis):
    oriented = [edges[0]]
    flags = [False]
    for current in edges[1:]:
        reverse = _required_flip(oriented[-1], current, axis)
        oriented.append(current.reversed() if reverse else current)
        flags.append(reverse)
    return oriented, tuple(flags)


def prepare_ruled_loft(picks, results):
    provisional = {'ruled_sections': [{'source': source, 'token': token, 'reverse': False} for source, token in picks]}
    sections = ruled_loft_sections(provisional)
    edges, axis = _inputs(sections, results)
    _oriented, flags = _orient(edges, axis)
    return {'ruled_sections': [{'source': choice.source, 'token': choice.token, 'reverse': reverse}
                               for choice, reverse in zip(sections, flags, strict=True)]}


def _boundary_kind(edge):
    kind = edge.geom_type
    if kind in (cad.GeomType.BSPLINE, cad.GeomType.BEZIER):
        curve = BRepAdaptor_Curve(edge.wrapped)
        if curve.Degree() == 1 and curve.NbPoles() == 2 and not curve.IsRational():
            return cad.GeomType.LINE
    return kind


def _same_edge(first, second):
    if (_boundary_kind(first) != _boundary_kind(second)
            or not math.isclose(first.length, second.length, rel_tol=1.e-9, abs_tol=_TOL)):
        return False
    if first.geom_type == cad.GeomType.CIRCLE:
        if ((first.arc_center - second.arc_center).length > _TOL
                or not math.isclose(first.radius, second.radius, rel_tol=1.e-9, abs_tol=_TOL)):
            return False
    return any(all((first.position_at(t) - second.position_at(1. - t if flip else t)).length <= _TOL
                   for t in (0., .5, 1.)) for flip in (False, True))


def _verified_boundaries(face, first, second):
    if not face.is_valid or face.inner_wires() or face.area <= _TOL ** 2 or not math.isfinite(face.area):
        raise ValueError('A ruled loft span is degenerate or invalid.')
    expected = (first, second, cad.Edge.make_line(first.start_point(), second.start_point()),
                cad.Edge.make_line(first.end_point(), second.end_point()))
    actual = list(face.edges())
    if len(actual) != 4:
        raise ValueError('A ruled loft span did not retain both sections and two rails.')
    for edge in expected:
        hits = [i for i, candidate in enumerate(actual) if _same_edge(candidate, edge)]
        if len(hits) != 1:
            raise ValueError('The kernel changed a reviewed section or its endpoint correspondence.')
        actual.pop(hits[0])


def _loft_span(first, second, axis):
    if first.geom_type == cad.GeomType.LINE:
        a, b = first.start_point(), first.end_point()
        c, d = second.start_point(), second.end_point()
        if (b-a).normalized().cross((d-c).normalized()).length < 1.e-11:
            face = cad.Face(cad.Wire.make_polygon((a, b, d, c), close=True))
        else:
            # Build straight edges explicitly in the reviewed direction:
            # the kernel's ruled constructor uses the curve parameter order,
            # which is not necessarily the orientation of a TopoDS edge.
            lo = cad.Edge.make_line(a, b)
            hi = cad.Edge.make_line(c, d)
            face = cad.Face(BRepFill.Face_s(lo.wrapped, hi.wrapped))
    else:
        radial = _radial(first, 0.)
        tangent = first.tangent_at(0.).normalized()
        facing = axis if radial.cross(tangent).dot(axis) > 0 else -axis
        meridian = cad.Edge.make_line(first.start_point(), second.start_point())
        face = cad.Face.revolve(meridian, math.degrees(_arc_angle(first)), cad.Axis(first.arc_center, facing))
        if face.geom_type not in (cad.GeomType.CYLINDER, cad.GeomType.CONE):
            raise ValueError('Coaxial loft sections must form a native cylindrical or conical span.')
    _verified_boundaries(face, first, second)
    return face


def _mapped_region_faces(faces, ordered):
    """Return sewn occurrences in reviewed span order, or no region identities."""
    boundaries = [(face, tuple(face.edges())) for face in faces]
    matched = []
    for lower, upper in zip(ordered, ordered[1:]):
        candidates = [face for face, edges in boundaries
                      if all(sum(_same_edge(edge, boundary) for edge in edges) == 1
                             for boundary in (lower, upper))]
        if len(candidates) != 1 or any(candidates[0].is_same(previous) for previous in matched):
            return ()
        matched.append(candidates[0])
    return tuple(matched)


def build_ruled_surface_loft(parameters, results):
    from UI.model.surface_body import SewnSurfaceBody, SurfaceBody

    sections = ruled_loft_sections(parameters)
    edges, axis = _inputs(sections, results)
    ordered, flags = _orient(edges, axis)
    if tuple(item.reverse for item in sections) != flags:
        raise ValueError('An edited section reverses the reviewed loft correspondence. Reselect it.')
    try:
        pieces = tuple(_loft_span(first, second, axis) for first, second in zip(ordered, ordered[1:]))
        if len(pieces) == 1:
            return SurfaceBody(pieces[0], RULED_LOFT_KIND)
        stitch = BRepBuilderAPI_Sewing(_TOL, True, True, False, False)
        stitch.SetLocalTolerancesMode(False)
        for face in pieces:
            stitch.Add(face.wrapped)
        stitch.Perform()
        native = stitch.SewedShape()
        if (native.IsNull() or native.ShapeType() != TopAbs_SHELL or native.Closed()
                or stitch.NbContigousEdges() != len(pieces) - 1
                or stitch.NbMultipleEdges() or stitch.NbDeletedFaces()):
            raise ValueError('The ruled spans did not stitch into one exact open shell.')
        shell = cad.Shell(TopoDS.Shell_s(native))
        result = tuple(shell.faces())
        if len(result) != len(pieces) or not shell.is_valid or shell.solids():
            raise ValueError('The ruled loft shell lost one or more valid spans.')
        free, shared = [], []
        for edge in shell.edges():
            usage = sum(any(edge.is_same(candidate) for candidate in face.edges()) for face in result)
            if usage not in (1, 2):
                raise ValueError('The ruled loft shell has a non-manifold edge.')
            (free if usage == 1 else shared).append(edge)
        if (len(free) != 2 * len(pieces) + 2 or len(shared) != len(pieces) - 1
                or any(sum(_same_edge(edge, expected) for edge in shared) != 1 for expected in ordered[1:-1])):
            raise ValueError('The loft did not preserve each intermediate section as one exact seam.')
        matched = _mapped_region_faces(result, ordered)
        ids = tuple(loft_span_id(first, second) for first, second in zip(sections, sections[1:])) if matched else ()
        return SewnSurfaceBody(shell, tuple(free), matched or result, operation=RULED_LOFT_KIND, region_face_ids=ids)
    except Standard_Failure as error:
        raise ValueError('The exact ruled loft could not be completed.') from error
