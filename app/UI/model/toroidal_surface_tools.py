"""Exact offsets, walls and regular-edge extensions of a native ring torus.

Geometry is constructed from the analytic torus and a meridian section. These
operations never use displayed triangles or infer a replacement trim from a
nearby face. Bounds are deliberately limited to native UV rectangles.
"""

from dataclasses import dataclass
from itertools import permutations
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.Standard import Standard_Failure
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Torus

from UI.model.round_surface_thicken import _native_face_reference, _resolve_face
from UI.model.surface_body import SurfaceBody, TORUS_EXTEND_KIND, TORUS_OFFSET_KIND, TORUS_SECTOR_KIND, TORUS_THICKEN_KIND


TORUS_SURFACE_ARCHIVE_VERSION = 265
TOROIDAL_SPLIT_TOOL = 'toroidal_tool'
_MIN_MM = 1.e-6
_MAX_MM = 1.e7
_UV_TOL = 1.e-9
_PROBES = (0., .2, .5, .8, 1.)
_TRIM_ERROR = 'Choose a regular ring torus bounded by native parallels and meridians, without holes.'


def _angle_full(span):
    return math.isclose(span, math.tau, rel_tol=0., abs_tol=_UV_TOL)


def _distance(value, *, positive=False, zero=False):
    if (type(value) not in (float, int) or not math.isfinite(value) or abs(value) > _MAX_MM
            or positive and value <= _MIN_MM or not zero and abs(value) <= _MIN_MM
            or zero and 0. < abs(value) <= _MIN_MM):
        raise ValueError('Enter a finite toroidal distance greater than 0.000001 mm in magnitude, or zero for Offset.')
    return float(value)


@dataclass(frozen=True)
class ToroidalTrim:
    adaptor: BRepAdaptor_Surface
    model: object
    bounds: tuple[float, float, float, float]
    sense: float
    major: float
    minor: float
    edge_sides: tuple

    @property
    def u_span(self):
        return self.bounds[1] - self.bounds[0]

    @property
    def v_span(self):
        return self.bounds[3] - self.bounds[2]

    @property
    def full_u(self):
        return _angle_full(self.u_span)

    @property
    def full_v(self):
        return _angle_full(self.v_span)

    @property
    def center(self):
        return cad.Vector(self.model.Location().Coord())

    @property
    def axis(self):
        return cad.Vector(self.model.Position().Direction().Coord())

    @property
    def sweep_axis(self):
        orientation = self.model.Position()
        return cad.Vector(orientation.XDirection().Coord()).cross(cad.Vector(orientation.YDirection().Coord())).normalized()

    @property
    def accuracy(self):
        return max(4.e-7, 3.e-9 * (self.major + self.minor))

    def radial(self, u):
        frame = self.model.Position()
        return cad.Vector(frame.XDirection().Coord()) * math.cos(u) + cad.Vector(frame.YDirection().Coord()) * math.sin(u)

    def normal(self, u, v):
        return self.radial(u) * math.cos(v) + self.axis * math.sin(v)

    def point(self, u, v, radius=None):
        radius = self.minor if radius is None else radius
        return self.center + self.radial(u) * self.major + self.normal(u, v) * radius

    def edge(self, side):
        edges = dict(self.edge_sides)
        return edges.get(side)

    def area(self, radius, bounds=None):
        u0, u1, v0, v1 = self.bounds if bounds is None else bounds
        return radius * (u1 - u0) * (self.major * (v1 - v0) + radius * (math.sin(v1) - math.sin(v0)))

    def wall_volume(self, low, high):
        u0, u1, v0, v1 = self.bounds
        delta = high - low
        return (u1 - u0) * delta * (self.major * (v1 - v0) * (low + high) / 2.
                                    + (math.sin(v1) - math.sin(v0)) * (low * low + low * high + high * high) / 3.)


def _sample_edge(edge):
    if edge.geom_type != cad.GeomType.CIRCLE or BRep_Tool.Degenerated_s(edge.wrapped):
        return None
    return tuple(edge.position_at(t) for t in _PROBES)


def _edge_bounds(face, adaptor, bounds, *, full_u, full_v, tolerance):
    """Certify four incidences, exposing only nonperiodic boundary edges.

    A full direction may have a shared OCC seam, or coincident duplicate
    exact curves if made from a noncanonical parameter range. No other
    duplicated or approximate boundary is accepted.
    """
    outer = face.outer_wire()
    edges = tuple(outer.edges())
    if face.inner_wires() or not outer.is_closed or len(edges) != 4:
        raise ValueError(_TRIM_ERROR)
    u0, u1, v0, v1 = bounds
    curves = tuple(_sample_edge(edge) for edge in edges)
    sides = {
        'u_start': (tuple((u0, v0 + t * (v1 - v0)) for t in _PROBES), full_v, full_u),
        'u_end': (tuple((u1, v0 + t * (v1 - v0)) for t in _PROBES), full_v, full_u),
        'v_start': (tuple((u0 + t * (u1 - u0), v0) for t in _PROBES), full_u, full_v),
        'v_end': (tuple((u0 + t * (u1 - u0), v1) for t in _PROBES), full_u, full_v),
    }
    matches = []
    for params, closed, periodic in sides.values():
        points = tuple(cad.Vector(adaptor.Value(u, v).Coord()) for u, v in params)
        options = set()
        for i, (edge, probes) in enumerate(zip(edges, curves, strict=True)):
            if probes is None or edge.is_closed != closed or (not periodic and BRep_Tool.IsClosed_s(edge.wrapped, face.wrapped)):
                continue
            if closed:
                # Native closed circles can use any edge start parameter.
                same = all(edge.distance_to(cad.Vertex(*point)) <= tolerance for point in points)
            else:
                same = any(all((p - q).length <= tolerance for p, q in zip(points, order, strict=True))
                           for order in (probes, probes[::-1]))
            if same:
                options.add(i)
        matches.append(options)
    assignments = []
    for order in permutations(range(4)):
        if not all(i in found for i, found in zip(order, matches, strict=True)):
            continue
        if any(edges[order[i]].is_same(edges[order[j]])
               for i in range(2) for j in range(2, 4)):
            continue
        paired = (edges[order[0]].is_same(edges[order[1]]), edges[order[2]].is_same(edges[order[3]]))
        if paired[0] and not full_u or paired[1] and not full_v:
            continue
        # A paired periodic incidence must be a real topological seam.
        if any(is_shared and not BRep_Tool.IsClosed_s(edges[order[2 * k]].wrapped, face.wrapped)
               for k, is_shared in enumerate(paired)):
            continue
        boundary = tuple((name, order[k]) for k, (name, (_, _, periodic)) in enumerate(sides.items()) if not periodic)
        assignments.append(boundary)
    if not assignments or len(set(assignments)) != 1:
        raise ValueError(_TRIM_ERROR)
    return tuple((name, edges[i]) for name, i in assignments[0])


def toroidal_trim(face):
    if (not isinstance(face, cad.Face) or face.geom_type != cad.GeomType.TORUS or not face.is_valid
            or not math.isfinite(face.area) or face.area <= _MIN_MM ** 2):
        raise ValueError(_TRIM_ERROR)
    adaptor = BRepAdaptor_Surface(face.wrapped, True)
    torus = adaptor.Torus()
    major, minor = torus.MajorRadius(), torus.MinorRadius()
    bounds = (u0, u1, v0, v1) = (adaptor.FirstUParameter(), adaptor.LastUParameter(),
                               adaptor.FirstVParameter(), adaptor.LastVParameter())
    u_span, v_span = u1 - u0, v1 - v0
    if (not all(math.isfinite(x) for x in (*bounds, major, minor, *torus.Location().Coord()))
            or not _MIN_MM < minor < major - _MIN_MM or major + minor > _MAX_MM
            or not 1.e-6 <= min(u_span, v_span) or max(u_span, v_span) > math.tau + _UV_TOL):
        raise ValueError('The toroidal patch is degenerate, pinched, or outside the supported size.')
    u, v = (u0 + u1) / 2., (v0 + v1) / 2.
    base = ToroidalTrim(adaptor, torus, bounds, 1., major, minor, ())
    probe = base.point(u, v)
    sense = face.normal_at(probe).dot(base.normal(u, v))
    if not math.isclose(abs(sense), 1., rel_tol=0., abs_tol=1.e-8):
        raise ValueError('Could not prove the toroidal face normal.')
    if not math.isclose(face.area, base.area(minor), rel_tol=1.e-8, abs_tol=1.e-9):
        raise ValueError(_TRIM_ERROR)
    edges = _edge_bounds(face, adaptor, bounds, full_u=base.full_u, full_v=base.full_v, tolerance=base.accuracy)
    return ToroidalTrim(adaptor, torus, bounds, math.copysign(1., sense), major, minor, edges)


def _prove_radius(trim, radius):
    if not _MIN_MM < radius < trim.major - _MIN_MM:
        raise ValueError('The toroidal offset would shrink the tube to zero or pinch the ring hole.')


def _point_error(face, point):
    return face.distance_to(cad.Vertex(*point))


def _prove_patch(trim, candidate, bounds, radius, expected_sense):
    output = toroidal_trim(candidate)
    if (not math.isclose(output.major, trim.major, rel_tol=1.e-10, abs_tol=_MIN_MM)
            or not math.isclose(output.minor, radius, rel_tol=1.e-10, abs_tol=_MIN_MM)
            or (output.center - trim.center).length > trim.accuracy
            or abs(abs(output.axis.dot(trim.axis)) - 1.) > 1.e-9
            or not math.isclose(candidate.area, trim.area(radius, bounds), rel_tol=1.e-8, abs_tol=1.e-9)):
        raise ValueError('The result did not keep the exact toroidal support and trim.')
    u0, u1, v0, v1 = bounds
    probes = ((0., 0.), (1., 0.), (0., 1.), (1., 1.), (.17, .63), (.59, .26),
              (.78, .82), (.32, 0.), (.55, 1.), (0., .42), (1., .69))
    for f, g in probes:
        u, v = u0 + f * (u1 - u0), v0 + g * (v1 - v0)
        point = trim.point(u, v, radius)
        if _point_error(candidate, point) > 2. * trim.accuracy:
            raise ValueError('The result did not keep the exact toroidal support and trim.')
        if 0. < f < 1. and 0. < g < 1. and candidate.normal_at(point).dot(trim.normal(u, v)) * expected_sense < 1. - 1.e-8:
            raise ValueError('The toroidal face normal changed unexpectedly.')


def _make_patch(trim, radius, bounds):
    _prove_radius(trim, radius)
    if not all(math.isfinite(x) for x in bounds):
        raise ValueError(_TRIM_ERROR)
    u0, u1, v0, v1 = bounds
    # For a full direction, a canonical seam represents the same exact
    # shape and prevents duplicated topological edges in downstream sewing.
    native_bounds = (0., math.tau) if _angle_full(u1 - u0) else (u0, u1)
    native_bounds += (0., math.tau) if _angle_full(v1 - v0) else (v0, v1)
    torus = gp_Torus(trim.model.Position(), trim.major, radius)
    make = BRepBuilderAPI_MakeFace(torus, *native_bounds)
    if not make.IsDone():
        raise ValueError('Could not construct the exact toroidal surface.')
    candidate = cad.Face(make.Face())
    u, v = (u0 + u1) / 2., (v0 + v1) / 2.
    point = trim.point(u, v, radius)
    if candidate.normal_at(point).dot(trim.normal(u, v)) * trim.sense < 0.:
        candidate = cad.Face(TopoDS.Face_s(candidate.wrapped.Reversed()))
    _prove_patch(trim, candidate, bounds, radius, trim.sense)
    return candidate


def toroidal_offset(face, distance):
    """Change only the tube radius by a normal signed distance."""
    trim = toroidal_trim(face)
    distance = _distance(distance, zero=True)
    try:
        return _make_patch(trim, trim.minor + trim.sense * distance, trim.bounds)
    except Standard_Failure as exc:
        raise ValueError('The native toroidal offset could not be constructed.') from exc


def toroidal_extend_choices(surface):
    if not isinstance(surface, SurfaceBody):
        raise ValueError('Choose a regular toroidal surface body.')
    trim = toroidal_trim(surface.face)
    return trim.edge_sides


_SIDES = ('u_start', 'u_end', 'v_start', 'v_end')


def _extended_bounds(trim, extensions):
    if not isinstance(extensions, dict) or not 1 <= len(extensions) <= 4:
        raise ValueError('Choose one to four actual toroidal boundary edges to extend.')
    bounds = list(trim.bounds)
    u_pitch = trim.major + trim.minor * math.cos((bounds[2] + bounds[3]) / 2.)
    for side, distance in extensions.items():
        if side not in _SIDES or trim.edge(side) is None:
            raise ValueError('Choose one actual open edge of the toroidal patch, not a closed seam.')
        index = _SIDES.index(side)
        pitch = u_pitch if index < 2 else trim.minor
        delta = _distance(distance, positive=True) / pitch
        if delta <= 1.e-6:
            raise ValueError('The extension is too short to verify a distinct toroidal trim.')
        bounds[index] += delta * (1. if index % 2 else -1.)
    for a, b in ((0, 1), (2, 3)):
        span = bounds[b] - bounds[a]
        if span > math.tau + _UV_TOL:
            raise ValueError('This extension would pass the opposite edge and overlap the surface.')
        if _angle_full(span):
            if _SIDES[b] in extensions:
                bounds[b] = bounds[a] + math.tau
            else:
                bounds[a] = bounds[b] - math.tau
    return tuple(bounds)


def toroidal_extend_many(surface, extensions):
    if not isinstance(surface, SurfaceBody):
        raise ValueError('Choose a regular toroidal surface body.')
    trim = toroidal_trim(surface.face)
    bounds = _extended_bounds(trim, extensions)
    try:
        return SurfaceBody(_make_patch(trim, trim.minor, bounds), TORUS_EXTEND_KIND)
    except Standard_Failure as exc:
        raise ValueError('The native toroidal extension could not be constructed.') from exc


def toroidal_extend(surface, side, distance):
    return toroidal_extend_many(surface, {side: distance})


def toroidal_extension_bands(surface, extensions):
    """Provide only the exact additional patches for the live review."""
    trim = toroidal_trim(surface.face)
    u0, u1, v0, v1 = trim.bounds
    a, b, c, d = _extended_bounds(trim, extensions)
    regions = ((a, u0, c, d), (u1, b, c, d), (u0, u1, c, v0), (u0, u1, v1, d))
    try:
        return tuple(_make_patch(trim, trim.minor, band) for band in regions
                     if band[1] - band[0] > 1.e-6 and band[3] - band[2] > 1.e-6)
    except Standard_Failure as exc:
        raise ValueError('The toroidal extension preview could not be built.') from exc


def _relative_bounds(start, sweep, low, high, full):
    if (type(start) not in (int, float) or type(sweep) not in (int, float)
            or not math.isfinite(start) or not math.isfinite(sweep)
            or not 0. <= start < 360. or not 1.e-4 <= sweep <= 360.):
        raise ValueError('Use a start from 0° to less than 360° and a positive sweep up to 360°.')
    length = math.radians(sweep)
    first = low + math.radians(start)
    last = first + length
    if not full and (first >= high - _UV_TOL or last > high + _UV_TOL):
        raise ValueError('The selected angles must stay within the original open toroidal patch.')
    return first, last if full else min(last, high)


def toroidal_sector(surface, *, u_start, u_sweep, v_start, v_sweep):
    """Extract an exact bounded patch using angles relative to source bounds."""
    if not isinstance(surface, SurfaceBody):
        raise ValueError('Choose a regular toroidal surface body.')
    trim = toroidal_trim(surface.face)
    u0, u1, v0, v1 = trim.bounds
    bounds = (*_relative_bounds(u_start, u_sweep, u0, u1, trim.full_u),
              *_relative_bounds(v_start, v_sweep, v0, v1, trim.full_v))
    try:
        return SurfaceBody(_make_patch(trim, trim.minor, bounds), TORUS_SECTOR_KIND)
    except Standard_Failure as exc:
        raise ValueError('The exact toroidal sector could not be extracted.') from exc


def rebuild_toroidal_sector(source, source_id, settings, names, number):
    angular_keys = {'u_start', 'u_sweep', 'v_start', 'v_sweep'}
    if set(settings) == angular_keys:
        surface = source
    elif set(settings) == angular_keys | {'face'}:
        surface = SurfaceBody(_resolve_face(source, source_id, names, settings['face']))
    else:
        raise ValueError('Invalid toroidal sector settings.')
    return toroidal_sector(surface, **{key: number(settings[key], 'angle') for key in angular_keys})


def rebuild_toroidal_extension(source, settings, number):
    if set(settings) != {'extensions'} or not isinstance(values := settings['extensions'], dict) or not set(values) <= set(_SIDES):
        raise ValueError('Invalid toroidal extension settings.')
    return toroidal_extend_many(source, {side: number(value, 'length') for side, value in values.items()})


def _meridian_section(trim, low, high):
    u0, _, v0, v1 = trim.bounds
    direction = trim.radial(u0)
    plane = cad.Plane(trim.center + direction * trim.major, x_dir=direction, z_dir=direction.cross(trim.axis))
    if trim.full_v:
        result = cad.Face(cad.Wire.make_circle(high, plane), [cad.Wire.make_circle(low, plane)])
    else:
        def arc(radius):
            return cad.Edge.make_circle(radius, plane, math.degrees(v0), math.degrees(v1))
        edges = [arc(high), cad.Edge.make_line(trim.point(u0, v1, high), trim.point(u0, v1, low)),
                 arc(low), cad.Edge.make_line(trim.point(u0, v0, low), trim.point(u0, v0, high))]
        result = cad.Face(cad.Wire(edges))
    area = .5 * (high - low) * (high + low) * trim.v_span
    if not result.is_valid or result.geom_type != cad.GeomType.PLANE or not math.isclose(result.area, area, rel_tol=1.e-9, abs_tol=1.e-9):
        raise ValueError('The toroidal meridian section did not close as an exact wall.')
    return result


def toroidal_thicken(surface, thickness, *, symmetric=False):
    if not isinstance(surface, SurfaceBody):
        raise ValueError('Choose a regular toroidal surface body.')
    trim = toroidal_trim(surface.face)
    distance = _distance(thickness)
    if type(symmetric) is not bool or symmetric and distance <= 2 * _MIN_MM:
        raise ValueError('Symmetric Thicken needs a positive total thickness.')
    low, high = (-distance / 2, distance / 2) if symmetric else sorted((0., trim.sense * distance))
    low, high = trim.minor + low, trim.minor + high
    _prove_radius(trim, low)
    _prove_radius(trim, high)
    try:
        section = _meridian_section(trim, low, high)
        solid = cad.Solid.revolve(section, 360. if trim.full_u else math.degrees(trim.u_span),
                                  cad.Axis(trim.center, trim.sweep_axis))
        volume = trim.wall_volume(low, high)
        expected_shells = 2 if trim.full_u and trim.full_v else 1
        expected_faces = 2 + (0 if trim.full_u else 2) + (0 if trim.full_v else 2)
        faces = tuple(solid.faces())
        if (not solid.is_valid or len(solid.solids()) != 1 or len(solid.shells()) != expected_shells
                or not all(shell.wrapped.Closed() for shell in solid.shells()) or len(faces) != expected_faces
                or not math.isfinite(volume) or volume <= 0. or not math.isclose(solid.volume, volume, rel_tol=2.e-8, abs_tol=1.e-8)):
            raise ValueError('The exact toroidal walls did not enclose the expected volume.')
        round_faces = []
        for face in faces:
            if face.geom_type == cad.GeomType.TORUS:
                radius = BRepAdaptor_Surface(face.wrapped).Torus().MinorRadius()
                round_faces.append((radius, face))
        if len(round_faces) != 2:
            raise ValueError('The solid did not retain both exact toroidal skins.')
        for (_, face), radius, sense in zip(sorted(round_faces, key=lambda record: record[0]),
                                             (low, high), (-1., 1.), strict=True):
            _prove_patch(trim, face, trim.bounds, radius, sense)
        return solid
    except Standard_Failure as exc:
        raise ValueError('The native toroidal wall could not be constructed.') from exc


def extend_toroidal_split_tool(face):
    """Close both periodic directions without changing the two radii."""
    trim = toroidal_trim(face)
    u0, _, v0, _ = trim.bounds
    try:
        return _make_patch(trim, trim.minor, (u0, u0 + math.tau, v0, v0 + math.tau))
    except Standard_Failure as exc:
        raise ValueError('The native toroidal splitting tool could not be closed.') from exc


def toroidal_solid_reference(graph, face_index):
    return _native_face_reference(graph, face_index, toroidal_trim, 'Select one regular toroidal face of the solid.')


def rebuild_toroidal_offset(source, source_id, settings, names, number):
    if isinstance(source, SurfaceBody) and set(settings) == {'distance'}:
        face = source.face
    elif set(settings) == {'face', 'distance'}:
        face = _resolve_face(source, source_id, names, settings['face'])
    else:
        raise ValueError('Toroidal Offset needs one exact toroidal surface or solid side.')
    return SurfaceBody(toroidal_offset(face, number(settings['distance'])), TORUS_OFFSET_KIND)
