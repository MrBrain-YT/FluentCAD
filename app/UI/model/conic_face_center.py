"""Prove a plane face is bounded by one or two complete coaxial conics."""

from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.conic_center_point import native_conic_center
from UI.model.geometry_references import make_reference, resolve_reference

CONIC_FACE_CENTER_ARCHIVE = 606
POINT_CONIC_FACE_CENTER = 'point_finite_conic_face_center'
UNSUPPORTED_CONIC_FACE = 'Choose a complete circular or elliptical face, optionally with one concentric opening.'
_TAU = math.tau
_ANGLE_TOL = 1.e-8


@dataclass(frozen=True)
class _Support:
    center: cad.Vector
    x_axis: cad.Vector
    y_axis: cad.Vector
    major: float
    minor: float
    name: str

    @property
    def normal(self):
        return self.x_axis.cross(self.y_axis)

    @property
    def area(self):
        return math.pi * self.major * self.minor

    def phase(self, point):
        relative = point - self.center
        return math.atan2(relative.dot(self.y_axis) / self.minor,
                          relative.dot(self.x_axis) / self.major) % _TAU

    def at(self, phase):
        return self.center + self.major * math.cos(phase) * self.x_axis + self.minor * math.sin(phase) * self.y_axis


def _analytic_support(edge):
    witness = native_conic_center(edge)
    curve = BRepAdaptor_Curve(edge.wrapped)
    if witness.kind == 'circle':
        conic = curve.Circle()
        major = minor = conic.Radius()
    else:
        conic = curve.Ellipse()
        major, minor = conic.MajorRadius(), conic.MinorRadius()
    axes = conic.Position()
    x, y = (cad.Vector(direction.Coord()) for direction in (axes.XDirection(), axes.YDirection()))
    return _Support(witness.point, x, y, major, minor, witness.kind), curve


def _linear_tolerance(first, second):
    magnitude = max(abs(value) for center in (first.center, second.center) for value in center)
    return max(1.e-7, 64. * math.ulp(magnitude), 2.e-10 * max(first.major, second.major))


def _same_support(first, second, tol):
    return (first.name == second.name and (first.center - second.center).length <= tol
            and abs(first.major - second.major) <= tol and abs(first.minor - second.minor) <= tol
            and first.normal.cross(second.normal).length <= _ANGLE_TOL
            and (first.name == 'circle' or first.x_axis.cross(second.x_axis).length <= _ANGLE_TOL))


def _native_window(support, local, curve, tol):
    low, high = curve.FirstParameter(), curve.LastParameter()
    width = high - low
    # The signed native direction is independent of the wire's traversal.
    sign = 1. if support.normal.dot(local.normal) > 0 else -1.
    start = support.phase(cad.Vector(curve.Value(low).Coord()))
    for fraction in (0., .5, 1.):
        native = cad.Vector(curve.Value(low + fraction * width).Coord())
        if (native - support.at(start + sign * fraction * width)).length > tol * 4.:
            raise ValueError(UNSUPPORTED_CONIC_FACE)
    if abs(width - _TAU) <= _ANGLE_TOL:
        return [(0., _TAU)]
    begin = start if sign > 0. else (start - width) % _TAU
    end = begin + width
    if end <= _TAU + _ANGLE_TOL:
        return [(begin, min(end, _TAU))]
    return [(begin, _TAU), (0., end - _TAU)]


def _certified_loop(wire):
    edges = tuple(wire.edges())
    if not wire.is_closed or not 1 <= len(edges) <= 24:
        raise ValueError(UNSUPPORTED_CONIC_FACE)
    support, _ = _analytic_support(edges[0])
    windows = []
    for edge in edges:
        local, curve = _analytic_support(edge)
        tol = _linear_tolerance(support, local)
        if not _same_support(support, local, tol):
            raise ValueError(UNSUPPORTED_CONIC_FACE)
        windows.extend(_native_window(support, local, curve, tol))
    covered = 0.
    for low, high in sorted(windows):
        if abs(low - covered) > _ANGLE_TOL or high <= low:
            raise ValueError(UNSUPPORTED_CONIC_FACE)
        covered = high
    if abs(covered - _TAU) > _ANGLE_TOL:
        raise ValueError(UNSUPPORTED_CONIC_FACE)
    return support


@dataclass(frozen=True)
class ConicFaceCenter:
    point: cad.Vector
    outer: str
    opening: str | None


def _strictly_nested(outer, inner):
    # Transform the inner analytic axes to the unit disk of the outer
    # ellipse. The largest eigenvalue of MᵀM is the squared maximum reach
    # of the transformed unit circle, independent of seam or orientation.
    outer_axes = (outer.x_axis, outer.y_axis)
    scales = (outer.major, outer.minor)

    def normalize(vector):
        return tuple(vector.dot(axis) / scale for axis, scale in zip(outer_axes, scales, strict=True))

    u = normalize(inner.x_axis * inner.major)
    v = normalize(inner.y_axis * inner.minor)
    p = sum(component**2 for component in u)
    q = sum(a * b for a, b in zip(u, v, strict=True))
    r = sum(component**2 for component in v)
    reach = math.sqrt((p + r + math.hypot(p - r, 2. * q)) / 2.)
    residual = math.hypot(*normalize(inner.center - outer.center))
    return reach + residual < 1. - _linear_tolerance(outer, inner) / outer.minor


def native_conic_face_center(face):
    if (not isinstance(face, cad.Face) or face.geom_type != cad.GeomType.PLANE or not face.is_valid):
        raise ValueError(UNSUPPORTED_CONIC_FACE)
    openings = face.inner_wires()
    if len(openings) > 1:
        raise ValueError(UNSUPPORTED_CONIC_FACE)
    try:
        outer = _certified_loop(face.outer_wire())
        inner = _certified_loop(openings[0]) if openings else None
    except ValueError as exc:
        raise ValueError(UNSUPPORTED_CONIC_FACE) from exc
    if face.normal_at().cross(outer.normal).length > _ANGLE_TOL:
        raise ValueError(UNSUPPORTED_CONIC_FACE)
    if inner is not None and (
            (outer.center - inner.center).length > _linear_tolerance(outer, inner)
            or outer.normal.cross(inner.normal).length > _ANGLE_TOL
            or not _strictly_nested(outer, inner)):
        raise ValueError(UNSUPPORTED_CONIC_FACE)
    expected = outer.area - (inner.area if inner is not None else 0.)
    area = face.area
    # For exact periodic and multi-edge B-Reps, this catches an unexpected
    # complement, duplicate rim or omission without trusting tessellation.
    if (not math.isfinite(area) or expected <= max(1.e-9, outer.area * 1.e-8)
            or abs(area - expected) > max(1.e-7, expected * 2.e-7)):
        raise ValueError(UNSUPPORTED_CONIC_FACE)
    return ConicFaceCenter(outer.center, outer.name, inner.name if inner is not None else None)


def conic_face_center_parameters(source, shape, index, body_names, witness):
    reference = make_reference(source, shape, 'face', index, body_names, body_frame=True)
    if reference.get('version') != 3 or reference.get('body_frame') is not True:
        raise ValueError('The conic face needs a unique stable body identity.')
    reference['track_survivors'] = False
    return {'method': POINT_CONIC_FACE_CENTER, 'references': [reference],
            'outer': witness.outer, 'opening': witness.opening}


def build_conic_face_center(kind, params, results, names):
    refs = params.get('references')
    if (kind != 'datum_point' or params.get('method') != POINT_CONIC_FACE_CENTER
            or set(params) != {'method', 'references', 'outer', 'opening'}
            or params['outer'] not in ('circle', 'ellipse') or params['opening'] not in (None, 'circle', 'ellipse')
            or not isinstance(refs, (list, tuple)) or len(refs) != 1
            or not isinstance(ref := refs[0], dict) or ref.get('kind') != 'face' or ref.get('version') != 3
            or ref.get('body_frame') is not True or ref.get('track_survivors') is not False):
        raise ValueError('Conic face centers require one pinned native face reference.')
    source = ref.get('feature_id')
    shape = results.get(source)
    if shape is None or not hasattr(shape, 'faces'):
        raise ValueError('The conic face used to find the center is unavailable.')
    index = resolve_reference(ref, shape, source, body_names=names.get(source))
    witness = native_conic_face_center(shape.faces()[index])
    if (witness.outer, witness.opening) != (params['outer'], params['opening']):
        raise ValueError('The conic face boundary or opening changed. Select the face again.')
    return witness.point
