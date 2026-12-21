"""Certified native cone development and periodic sphere/torus charts.

Coordinates are in model millimeters. A cone is developed isometrically to
a flat annular sector. A sphere preserves meridional length and equatorial
scale; a torus preserves tube arc length and outer-ring scale. No chart
is derived from an image, camera, or display triangulation.
"""

from dataclasses import dataclass
from itertools import permutations
import math

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface


CONE_MAPPING = 'cone'
SPHERE_MAPPING = 'sphere'
TORUS_MAPPING = 'torus'
ROUND_PATTERN_ARCHIVE_VERSION = 264
NEW_ROUND_MAPPINGS = (CONE_MAPPING, SPHERE_MAPPING, TORUS_MAPPING)
_PARAM_TOL = 1.e-9
_ANGLE_TOL = 4.e-6
_DIM_MIN = 1.e-5
_DIM_MAX = 100_000.
_TRIM_FRACTIONS = (0., .25, .5, .75, 1.)


def _trim_edges(face, adaptor, bounds, kinds, singular, *, full, full_meridian=False):
    """Prove all four ordered UV boundaries including native singular edges."""
    u0, u1, v0, v1 = bounds
    wire = face.outer_wire()
    edges = tuple(wire.edges())
    if len(edges) != 4 or not wire.is_closed or face.inner_wires():
        return False
    scale = max(1., math.sqrt(face.area))
    tol = min(1.e-4, max(1.e-7, scale * 2.e-9))
    degenerate = [BRep_Tool.Degenerated_s(edge.wrapped) for edge in edges]
    seam = [BRep_Tool.IsClosed_s(edge.wrapped, face.wrapped) for edge in edges]
    expected = (
        ((u0 + (u1 - u0) * t, v0) for t in _TRIM_FRACTIONS),
        ((u0 + (u1 - u0) * t, v1) for t in _TRIM_FRACTIONS),
        ((u0, v0 + (v1 - v0) * t) for t in _TRIM_FRACTIONS),
        ((u1, v0 + (v1 - v0) * t) for t in _TRIM_FRACTIONS),
    )
    matches = []
    for side, params in enumerate(expected):
        samples = tuple(cad.Vector(adaptor.Value(u, v).Coord()) for u, v in params)
        candidates = set()
        for number, edge in enumerate(edges):
            if side < 2 and singular[side]:
                if (degenerate[number] and edge.vertices()
                        and all((vertex.center() - samples[0]).length <= tol for vertex in edge.vertices())):
                    candidates.add(number)
                continue
            closed = full if side < 2 else full_meridian
            is_seam = full_meridian if side < 2 else full
            if (degenerate[number] or edge.geom_type != kinds[side] or seam[number] != is_seam
                    or edge.is_closed != closed):
                continue
            points = tuple(edge.position_at(t) for t in _TRIM_FRACTIONS)
            if any(all((a - b).length <= tol for a, b in zip(samples, traversal, strict=True))
                   for traversal in (points, points[::-1])):
                candidates.add(number)
        matches.append(candidates)
    for ordering in permutations(range(4)):
        if all(index in options for index, options in zip(ordering, matches, strict=True)):
            repeated_u = edges[ordering[2]].is_same(edges[ordering[3]])
            repeated_v = edges[ordering[0]].is_same(edges[ordering[1]])
            if repeated_u == full and repeated_v == full_meridian:
                return True
    return False


@dataclass(frozen=True)
class _RoundSupport:
    adaptor: object
    primitive: object
    bounds: tuple
    radii: tuple
    mapping: str
    full: bool
    singular: tuple
    full_meridian: bool = False


def _support(face):
    geom = face.geom_type
    if geom not in (cad.GeomType.CONE, cad.GeomType.SPHERE, cad.GeomType.TORUS) or not face.is_valid or face.inner_wires():
        raise ValueError('Choose a regular cone, sphere or torus without irregular trims or holes.')
    adaptor = BRepAdaptor_Surface(face.wrapped, True)
    bounds = (u0, u1, v0, v1) = (adaptor.FirstUParameter(), adaptor.LastUParameter(),
                               adaptor.FirstVParameter(), adaptor.LastVParameter())
    span = u1 - u0
    if not all(map(math.isfinite, bounds)) or not 1.e-5 <= span <= math.tau + _PARAM_TOL or v1 <= v0:
        raise ValueError('Choose finite angular and meridian texture bounds.')
    full = math.isclose(span, math.tau, rel_tol=0., abs_tol=_PARAM_TOL)
    full_meridian = False
    if geom == cad.GeomType.CONE:
        primitive = adaptor.Cone()
        sine = math.sin(primitive.SemiAngle())
        if abs(sine) < 1.e-6:
            raise ValueError('The conical development is too close to a cylinder.')
        radii = tuple(primitive.RefRadius() + v * sine for v in (v0, v1))
        if min(radii) < -1.e-7 or max(radii) <= _DIM_MIN:
            raise ValueError('Choose a conical trim that does not cross the apex.')
        radii = tuple(max(0., r) for r in radii)
        area = span * (v1 - v0) * sum(radii) * .5
        kinds = (cad.GeomType.CIRCLE,) * 2 + (cad.GeomType.LINE,) * 2
        singular = tuple(value <= 1.e-7 for value in radii)
        mapping = CONE_MAPPING
    elif geom == cad.GeomType.SPHERE:
        primitive = adaptor.Sphere()
        radius = primitive.Radius()
        if not _DIM_MIN < radius <= _DIM_MAX or v0 < -math.pi / 2 - _PARAM_TOL or v1 > math.pi / 2 + _PARAM_TOL:
            raise ValueError('Choose a finite spherical latitude band.')
        radii = (radius * math.cos(v0), radius * math.cos(v1))
        area = radius ** 2 * span * (math.sin(v1) - math.sin(v0))
        singular = (abs(v0 + math.pi / 2) <= _PARAM_TOL, abs(v1 - math.pi / 2) <= _PARAM_TOL)
        kinds = (cad.GeomType.CIRCLE,) * 4
        mapping = SPHERE_MAPPING
    else:
        primitive = adaptor.Torus()
        radii = major, minor = primitive.MajorRadius(), primitive.MinorRadius()
        v_span = v1 - v0
        if not _DIM_MIN < minor < major - _DIM_MIN or not 1.e-5 <= v_span <= math.tau + _PARAM_TOL:
            raise ValueError('Choose a regular ring torus, not a pinched or self-intersecting torus.')
        full_meridian = math.isclose(v_span, math.tau, rel_tol=0., abs_tol=_PARAM_TOL)
        area = minor * span * (major * v_span + minor * (math.sin(v1) - math.sin(v0)))
        kinds = (cad.GeomType.CIRCLE,) * 4
        singular = (False, False)
        mapping = TORUS_MAPPING
    if (not math.isfinite(area) or area <= 1.e-9 or not math.isclose(face.area, area, rel_tol=1.e-8, abs_tol=1.e-8)
            or not _trim_edges(face, adaptor, bounds, kinds, singular, full=full, full_meridian=full_meridian)):
        raise ValueError('The round texture requires native circular rims and straight generators or meridians.')
    return _RoundSupport(adaptor, primitive, bounds, radii, mapping, full, singular, full_meridian)


def round_face_witness(local, quantize, quantize_xyz):
    """Identify a regular trim including exact native seam and normal side."""
    shape = _support(local)
    u0, u1, v0, v1 = shape.bounds
    mid_u, mid_v = (u0 + u1) / 2, (v0 + v1) / 2
    point = cad.Vector(shape.adaptor.Value(mid_u, mid_v).Coord())
    normal = local.normal_at(point)
    # A directed trim is part of the appearance recipe; replacing an
    # otherwise coincident surface with a moved seam must not shift a decal.
    grid = tuple(quantize_xyz(shape.adaptor.Value(u0 + t * (u1 - u0), v0 + w * (v1 - v0)).Coord())
                 for t in (0., .23, .51, .79, 1.) for w in (0., .37, 1.))
    return (shape.mapping, quantize(local.area), grid, quantize_xyz(normal),
            quantize(u1 - u0), shape.full, shape.singular, shape.full_meridian)


def _coordinates(points, origin, east, tangent, axis):
    points = np.asarray(points, dtype=np.float64)
    if points.ndim < 2 or points.shape[-1] != 3 or not points.size or not np.isfinite(points).all():
        raise ValueError('The round texture requires finite three-dimensional coordinates.')
    d = points - origin
    return d @ east, d @ tangent, d @ axis, points


def _angle(x, y):
    value = np.remainder(np.arctan2(y, x), math.tau)
    return np.where((value <= _ANGLE_TOL) | (value >= math.tau - _ANGLE_TOL), 0., value)


def _mesh_accuracy(points, origin, dimensions):
    scale = max(1., float(np.max(np.abs(points))), *map(abs, origin))
    return min(.001 * min(dimensions), max(1.e-6, scale * 4.e-7))


def _trim_angles(angles, special, span):
    if np.any((angles > span + _ANGLE_TOL) & ~special):
        raise ValueError('Texture vertices fall outside the certified angular trim.')
    return np.minimum(angles, span)


def _unwrap_triangles(angles, special, full):
    """Unwrap only genuine native seam corners, never a crossing triangle."""
    if angles.ndim != 2 or angles.shape[1] != 3:
        raise ValueError('Round textures require complete display triangles.')
    low = np.min(np.where(special, math.inf, angles), axis=1)
    high = np.max(np.where(special, -math.inf, angles), axis=1)
    if full:
        high_branch = (angles == 0.) & ~special & ((high - low) > math.pi)[:, None]
        unwrapped = np.where(high_branch, math.tau, angles)
    else:
        high_branch = np.zeros_like(special)
        unwrapped = angles
    low = np.min(np.where(special, math.inf, unwrapped), axis=1)
    high = np.max(np.where(special, -math.inf, unwrapped), axis=1)
    occupied = np.any(~special, axis=1)
    if np.any((high - low > math.pi + _ANGLE_TOL) & occupied):
        raise ValueError('A display triangle crosses the round texture seam without a supported boundary.')
    # OCC keeps zero-area triangles at some exact poles. Multiple
    # occurrences of the same singular point carry no texture direction.
    midpoint = (np.where(occupied, high, 0.) + np.where(occupied, low, 0.)) * .5
    return high_branch, midpoint


def _branches(angles, high, full, special):
    if high is None:
        return angles
    high = np.asarray(high, dtype=bool)
    if high.shape != angles.shape or np.any(high & ((angles != 0.) | special)) or (not full and np.any(high)):
        raise ValueError('Invalid round texture seam corner.')
    return np.where(high, math.tau, angles)


@dataclass(frozen=True)
class ConePatternFrame:
    origin: tuple
    radial_x: tuple
    radial_y: tuple
    axis: tuple
    center_radius: float
    sine: float
    cosine: float
    slant_length: float
    angular_span: float
    full: bool
    singular: tuple
    domain: tuple

    mapping = CONE_MAPPING
    can_repeat_seam = False

    @property
    def width(self):
        return self.domain[2] - self.domain[0]

    @property
    def height(self):
        return self.domain[3] - self.domain[1]

    @property
    def center_xy(self):
        return (self.domain[0] + self.domain[2]) / 2, (self.domain[1] + self.domain[3]) / 2

    @property
    def extent_samples(self):
        return _centered_rectangle(self.width, self.height)

    def coordinates(self, points):
        x, y, z, xyz = _coordinates(points, self.origin, self.radial_x, self.radial_y, self.axis)
        run = z / self.cosine
        radial = np.hypot(x, y)
        expected = np.maximum(0., self.center_radius + run * self.sine)
        accuracy = _mesh_accuracy(xyz, self.origin, (self.center_radius, self.slant_length))
        if (np.any(np.abs(radial - expected) > accuracy) or np.any(np.abs(run) > self.slant_length / 2 + accuracy)):
            raise ValueError('Texture vertices fall outside the verified conical trim.')
        special = np.zeros_like(radial, dtype=bool)
        for is_tip, end in zip(self.singular, (-self.slant_length / 2, self.slant_length / 2), strict=True):
            if is_tip:
                special |= (radial <= accuracy) & (np.abs(run - end) <= accuracy)
        u = _trim_angles(_angle(x, y), special, self.angular_span)
        return u, np.clip(run, -self.slant_length / 2, self.slant_length / 2), special

    def seam_branches(self, triangles):
        angles, _, special = self.coordinates(triangles)
        high, _mid = _unwrap_triangles(angles, special, self.full)
        return high

    def project(self, points, high=None):
        angles, run, special = self.coordinates(points)
        angular = _branches(angles, high, self.full, special)
        slope = abs(self.sine)
        center_radius = self.center_radius / slope
        change = np.where(special, -center_radius, run * math.copysign(1., self.sine))
        radius = np.maximum(0., center_radius + change)
        angle = slope * (angular - self.angular_span / 2)
        # cos(angle)-1 is evaluated without subtracting nearly equal
        # floating point values on very shallow cones.
        y = change - 2 * radius * np.sin(angle / 2) ** 2
        return np.stack((radius * np.sin(angle), y), axis=-1) - self.center_xy

    def contains_chart_points(self, x, y):
        cx, cy = self.center_xy
        slope = abs(self.sine)
        center = self.center_radius / slope
        a, b = x + cx, y + cy + center
        radius = np.hypot(a, b)
        angular = np.abs(np.arctan2(a, b))
        return ((np.abs(radius - center) <= self.slant_length / 2 + 1.e-8)
                & (angular <= slope * self.angular_span / 2 + 1.e-8))


@dataclass(frozen=True)
class SpherePatternFrame:
    origin: tuple
    radial_x: tuple
    radial_y: tuple
    axis: tuple
    radius: float
    angular_span: float
    latitude: tuple
    full: bool
    singular: tuple

    mapping = SPHERE_MAPPING
    can_repeat_seam = True

    @property
    def width(self):
        return self.radius * self.angular_span

    @property
    def height(self):
        return self.radius * (self.latitude[1] - self.latitude[0])

    @property
    def extent_samples(self):
        return _centered_rectangle(self.width, self.height)

    def coordinates(self, points):
        x, y, z, xyz = _coordinates(points, self.origin, self.radial_x, self.radial_y, self.axis)
        radial = np.hypot(x, y)
        accuracy = _mesh_accuracy(xyz, self.origin, (self.radius, self.height))
        lat = np.arctan2(z, radial)
        lat_tol = max(_ANGLE_TOL, accuracy / self.radius)
        if (np.any(np.abs(np.hypot(radial, z) - self.radius) > accuracy)
                or np.any(lat < self.latitude[0] - lat_tol) or np.any(lat > self.latitude[1] + lat_tol)):
            raise ValueError('Texture vertices fall outside the verified spherical trim.')
        pole = np.zeros_like(radial, dtype=bool)
        for enabled, side in zip(self.singular, (-1., 1.), strict=True):
            if enabled:
                pole |= (radial <= accuracy) & (z * side > 0.)
        u = _trim_angles(_angle(x, y), pole, self.angular_span)
        return u, np.clip(lat, *self.latitude), pole

    def branch_data(self, triangles):
        angles, latitude, pole = self.coordinates(triangles)
        if np.any(np.any(pole & (latitude < 0), axis=1) & np.any(pole & (latitude > 0), axis=1)):
            raise ValueError('A spherical display triangle contains both poles.')
        high, midpoint = _unwrap_triangles(angles, pole, self.full)
        return high, pole, np.where(pole, midpoint[:, None], 0.)

    def project(self, points, high=None, pole_angles=None):
        angles, latitude, pole = self.coordinates(points)
        angular = _branches(angles, high, self.full, pole)
        if pole_angles is not None:
            pole_angles = np.asarray(pole_angles, dtype=np.float64)
            if (pole_angles.shape != pole.shape or not np.isfinite(pole_angles).all()
                    or np.any(pole_angles < 0.) or np.any(pole_angles > self.angular_span + _ANGLE_TOL)
                    or np.any((pole_angles != 0.) & ~pole)):
                raise ValueError('Invalid spherical pole texture corner.')
            angular = np.where(pole, pole_angles, angular)
        y = self.radius * (latitude - sum(self.latitude) / 2)
        return np.stack((self.radius * angular - self.width / 2, y), axis=-1)



@dataclass(frozen=True)
class TorusPatternFrame:
    origin: tuple
    radial_x: tuple
    radial_y: tuple
    axis: tuple
    major: float
    minor: float
    angular_span: float
    meridian_start: float
    meridian_span: float
    full: bool
    full_meridian: bool

    mapping = TORUS_MAPPING
    can_repeat_seam = True

    @property
    def width(self):
        return (self.major + self.minor) * self.angular_span

    @property
    def height(self):
        return self.minor * self.meridian_span

    @property
    def extent_samples(self):
        return _centered_rectangle(self.width, self.height)

    def coordinates(self, points):
        x, y, z, xyz = _coordinates(points, self.origin, self.radial_x, self.radial_y, self.axis)
        radial = np.hypot(x, y) - self.major
        accuracy = _mesh_accuracy(xyz, self.origin, (self.minor, self.major - self.minor, self.height))
        if np.any(np.abs(np.hypot(radial, z) - self.minor) > accuracy):
            raise ValueError('Texture vertices fall outside the verified ring torus.')
        a = self.meridian_start
        meridian = _angle(radial * math.cos(a) + z * math.sin(a), -radial * math.sin(a) + z * math.cos(a))
        angular = _angle(x, y)
        allowed = np.zeros_like(angular, dtype=bool)
        return (_trim_angles(angular, allowed, self.angular_span), _trim_angles(meridian, allowed, self.meridian_span))

    def seam_branches(self, triangles):
        u, v = self.coordinates(triangles)
        ordinary = np.zeros_like(u, dtype=bool)
        hi_u, _ = _unwrap_triangles(u, ordinary, self.full)
        hi_v, _ = _unwrap_triangles(v, ordinary, self.full_meridian)
        return hi_u.astype(np.int64) + 2 * hi_v

    def project(self, points, branches=None):
        u, v = self.coordinates(points)
        if branches is not None:
            branches = np.asarray(branches)
            if branches.shape != u.shape or np.any(branches < 0) or np.any(branches > 3):
                raise ValueError('Invalid toroidal texture seam corner.')
            integer = branches.astype(np.int64)
            if np.any(branches != integer):
                raise ValueError('Invalid toroidal texture seam corner.')
            ordinary = np.zeros_like(u, dtype=bool)
            u = _branches(u, integer & 1, self.full, ordinary)
            v = _branches(v, integer & 2, self.full_meridian, ordinary)
        return np.stack(((self.major + self.minor) * u - self.width / 2,
                         self.minor * v - self.height / 2), axis=-1)


def _centered_rectangle(width, height):
    return np.asarray([[-width / 2, -height / 2], [width / 2, -height / 2], [width / 2, height / 2]])


def _cone_domain(center, sine, slant, span):
    half = abs(sine) * span / 2
    directions = sorted({-half, half, 0., *(x for x in (-math.pi / 2, math.pi / 2) if abs(x) < half)})
    mid = center / abs(sine)
    points = [(max(0., mid + d) * math.sin(a), d - 2 * max(0., mid + d) * math.sin(a / 2) ** 2)
              for d in (-slant / 2, slant / 2) for a in directions]
    x, y = zip(*points, strict=True)
    return min(x), min(y), max(x), max(y)


def round_pattern_frame(face, body):
    """Build a chart in the canonical body's frame, then transport it live."""
    from UI.model.face_appearance import _body_frame

    neutral, _ = _body_frame(body)
    local = face.moved(neutral)
    support = _support(local)
    u0, u1, v0, v1 = support.bounds
    span = math.tau if support.full else u1 - u0
    midpoint = (v0 + v1) / 2
    primitive = support.primitive
    axis = cad.Vector(primitive.Position().Direction().Coord())
    origin = cad.Vector(primitive.Location().Coord())
    if support.mapping == CONE_MAPPING:
        semi = primitive.SemiAngle()
        origin += axis * (midpoint * math.cos(semi))
    def radial(angle):
        ray = cad.Vector(support.adaptor.Value(angle, midpoint).Coord()) - origin
        return (ray - axis * ray.dot(axis)).normalized()
    x = radial(u0)
    y = radial(u0 + math.pi / 2)
    if max(abs(x.dot(y)), abs(x.dot(axis)), abs(y.dot(axis))) > 1.e-8:
        raise ValueError('Could not prove orthogonal round texture coordinates.')
    world = cad.Matrix(neutral.inverse().wrapped.Transformation())
    args = (tuple(origin.transform(world)), tuple(x.transform(world, is_direction=True)),
            tuple(y.transform(world, is_direction=True)), tuple(axis.transform(world, is_direction=True)))
    if support.mapping == CONE_MAPPING:
        center_radius = sum(support.radii) / 2
        sine, cosine = math.sin(semi), math.cos(semi)
        slant = v1 - v0
        if cosine <= 1.e-6:
            raise ValueError('The conical side is too close to a flat face.')
        frame = ConePatternFrame(*args, center_radius, sine, cosine, slant, span, support.full,
                                 support.singular, _cone_domain(center_radius, sine, slant, span))
    elif support.mapping == SPHERE_MAPPING:
        frame = SpherePatternFrame(*args, primitive.Radius(), span, (v0, v1), support.full, support.singular)
    else:
        major, minor = support.radii
        frame = TorusPatternFrame(*args, major, minor, span, v0,
                                  math.tau if support.full_meridian else v1 - v0, support.full, support.full_meridian)
    if not all(_DIM_MIN < x <= _DIM_MAX for x in (frame.width, frame.height)):
        raise ValueError('The round texture chart exceeds the supported model size.')
    return frame


def has_new_round_pattern_manifest(manifest):
    view = manifest.get('view')
    entries = view.get('face_appearances') if isinstance(view, dict) else None
    if not isinstance(entries, list):
        return False
    return any(isinstance(style, dict) and (style.get('support') in NEW_ROUND_MAPPINGS
               or isinstance(style.get('pattern'), dict) and (
                   style['pattern'].get('mapping') in NEW_ROUND_MAPPINGS
                   or style['pattern'].get('kind') in ('stripes', 'grid')
                   and any(style['pattern'].get(key) for key in ('offset_x_mm', 'offset_y_mm'))))
               for style in entries)
