"""Resolve a native Loft section, retaining its original source identity."""
from collections import Counter
import hashlib
import json
import math
import re

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.parametric_sketch import ParametricSketch


NATIVE_LOFT_BORE_ARCHIVE = 536
NATIVE_OPEN_LOFT_BORE_ARCHIVE = 537
NATIVE_BORE_PREFIX = 'native-face-linear-v1:'
NATIVE_CONIC_BORE_PREFIX = 'native-face-conic-v1:'
_NATIVE_PREFIXES = (NATIVE_BORE_PREFIX, NATIVE_CONIC_BORE_PREFIX)
_NATIVE_BORE_KEY = re.compile(r'native-face-(?:linear|conic)-v1:[0-9a-f]{64}')
_RIM_QUANTUM = 1.e-7
_RIM_MAX_MM = 1.e6


def _native_key(value):
    return isinstance(value, str) and value.startswith(_NATIVE_PREFIXES)


def native_loft_bores_used(args):
    refs = args.get('hole_matches')
    matched = [key for row in refs if isinstance(row, list) for key in row[1:] if _native_key(key)] \
        if isinstance(refs, list) else []
    ends = args.get('rim_ends')
    supported = [key for row in ends.values() if isinstance(row, dict) for key in row if _native_key(key)] \
        if isinstance(ends, dict) else []
    keys = [*matched, *supported]
    if not keys:
        return False
    if any(_NATIVE_BORE_KEY.fullmatch(key) is None for key in keys):
        raise ValueError('Invalid native Loft bore identity.')
    sections = args.get('sections', ())
    if (not isinstance(sections, list)
            or not any(isinstance(row, dict) and 'face_reference' in row for row in sections)):
        raise ValueError('A native bore identity requires a named planar source face.')
    closed = args.get('closed', False)
    if closed is False:
        return True
    from UI.model.closed_elliptical_polygon_loft import elliptical_polygon_options

    mode = elliptical_polygon_options(args)
    if (closed is not True or mode is None or not mode.get('moving_bores') or supported
            or any(key.startswith(NATIVE_CONIC_BORE_PREFIX) for key in matched)):
        raise ValueError('Closed native bore matching requires elliptical moving polygon bores.')
    return True


def loft_section_source(selection):
    if not isinstance(selection, dict):
        raise ValueError('Choose a sketch profile or a planar solid face for Loft.')
    sketch_id = selection.get('sketch_id')
    if 'face_reference' not in selection and isinstance(sketch_id, str) and sketch_id:
        return sketch_id
    ref = selection.get('face_reference')
    identity = ref.get('feature_id') if isinstance(ref, dict) else None
    if (set(selection) != {'face_reference'} or not isinstance(identity, str) or not identity
            or ref.get('kind') != 'face'):
        raise ValueError('Choose a stable planar solid face for the Loft section.')
    return identity


def loft_face_selection(shape, feature_id, names, index):
    faces = list(shape.faces())
    if type(index) is not int or not 0 <= index < len(faces) or faces[index].geom_type != cad.GeomType.PLANE:
        raise ValueError('Choose a planar solid face for the Loft section.')
    return {'face_reference': make_reference(feature_id, shape, 'face', index, names, body_frame=True)}


def resolve_loft_section(selection, source, body_names=()):
    identity = loft_section_source(selection)
    if 'face_reference' in selection:
        if not hasattr(source, 'solids') or not source.solids():
            raise ValueError('The selected Loft face has no existing solid.')
        index = resolve_reference(selection['face_reference'], source, identity, body_names=body_names)
        face = source.faces()[index]
        if face.geom_type != cad.GeomType.PLANE:
            raise ValueError('The selected Loft face is no longer planar.')
        return index, face, None
    if not isinstance(source, ParametricSketch):
        raise ValueError('The selected Loft profile has no planar sketch.')
    from UI.model.feature_graph import sketch_profile_index

    index = sketch_profile_index(source, selection)
    return index, source.profiles[index], source


def _located_face_body(face, selection, shape, names):
    if not isinstance(selection, dict):
        return None
    ref = selection.get('face_reference')
    if (not isinstance(ref, dict) or ref.get('version') != 3 or ref.get('body_frame') is not True
            or not isinstance(names, (list, tuple)) or not isinstance(ref.get('body_id'), str)
            or names.count(ref['body_id']) != 1):
        return None
    owners = [(index, body) for index, body in enumerate(shape.solids())
              if any(candidate.is_same(face) for candidate in body.faces())]
    if len(owners) != 1 or owners[0][0] != names.index(ref['body_id']):
        return None
    return owners[0][1]


def _grid_vertex(point):
    values = tuple(point)
    if not all(math.isfinite(value) and abs(value) <= _RIM_MAX_MM for value in values):
        raise ValueError('A native Loft bore is outside the supported body-local range.')
    return tuple(round(value / _RIM_QUANTUM) for value in values)


def _rim_key(prefix, payload):
    record = json.dumps(payload, separators=(',', ':')).encode('ascii')
    return prefix + hashlib.sha256(record).hexdigest()


def _unoriented_axis(point):
    vector = _grid_vertex(point)
    sign = next((1 if value > 0 else -1 for value in vector if value), 0)
    if sign == 0:
        raise ValueError('A native conic bore has no stable direction.')
    return tuple(value * sign for value in vector)


def _conic_data(edge):
    if edge.geom_type not in (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE):
        return None
    curve = BRepAdaptor_Curve(edge.wrapped)
    circle = edge.geom_type == cad.GeomType.CIRCLE
    native = curve.Circle() if circle else curve.Ellipse()
    pose = native.Position()
    major = native.Radius() if circle else native.MajorRadius()
    minor = major if circle else native.MinorRadius()
    if (not all(math.isfinite(value) for value in (major, minor))
            or not 8. * _RIM_QUANTUM < minor <= major <= _RIM_MAX_MM
            or not circle and major - minor <= 8. * _RIM_QUANTUM):
        return None
    try:
        center = _grid_vertex(pose.Location().Coord())
        normal = _unoriented_axis(pose.Direction().Coord())
        major_axis = None if circle else _unoriented_axis(pose.XDirection().Coord())
    except ValueError:
        return None
    key_data = (edge.geom_type.name, center, normal, major_axis,
                round(major / _RIM_QUANTUM), round(minor / _RIM_QUANTUM))
    return curve, pose, major, minor, key_data


def _positive_period(parts, tolerance):
    # The intervals are exact angular spans in one conic's native chart.
    # A sum-of-lengths check alone misses a gap compensated by an overlap.
    pieces = []
    for initial, width in parts:
        if not tolerance < width <= math.tau + tolerance:
            return False
        start = initial % math.tau
        stop = start + width
        if stop > math.tau:
            pieces.extend(((start, math.tau), (0., stop - math.tau)))
        else:
            pieces.append((start, stop))
    cursor = 0.
    for low, high in sorted(pieces):
        if abs(low - cursor) > tolerance:
            return False
        cursor = high
    return abs(cursor - math.tau) <= tolerance


def _span_on_conic(curve, other, base):
    origin, ux, uy, axis, major, minor = base
    first, last = curve.FirstParameter(), curve.LastParameter()
    width = last - first
    if not math.isfinite(width) or not 1.e-11 < width <= math.tau + 1.e-9:
        return None
    start_point = cad.Vector(*curve.Value(first).Coord()) - origin
    signed = 1. if cad.Vector(*other.Direction().Coord()).dot(axis) > 0. else -1.
    angle = math.atan2(start_point.dot(uy) / minor, start_point.dot(ux) / major)
    # Certify the wrapped parameter correspondence, including an
    # independently placed seam or a reversed native support frame.
    for fraction in (0., .41, 1.):
        parameter = first + width * fraction
        observed = cad.Vector(*curve.Value(parameter).Coord()) - origin
        mapped = angle + signed * width * fraction
        wanted = major * math.cos(mapped) * ux + minor * math.sin(mapped) * uy
        if (observed - wanted).length > _RIM_QUANTUM * 2.:
            return None
    return (angle if signed > 0. else angle - width), width


def _conic_bore_identity(wire, frame):
    if not wire.is_closed or not wire.is_valid:
        return None
    edges = tuple(wire.moved(frame).edges())
    if not 1 <= len(edges) <= 32:
        return None
    data = [_conic_data(edge) for edge in edges]
    if any(row is None for row in data):
        return None
    _, anchor, major, minor, key_data = data[0]
    frame = tuple(cad.Vector(*value.Coord()) for value in
                  (anchor.Location(), anchor.XDirection(), anchor.YDirection(), anchor.Direction()))
    base = (*frame, major, minor)
    spans = []
    for curve, pose, _, _, other_key in data:
        if other_key != key_data:
            return None
        span = _span_on_conic(curve, pose, base)
        if span is None:
            return None
        spans.append(span)
    if not _positive_period(spans, 1.e-8):
        return None
    return _rim_key(NATIVE_CONIC_BORE_PREFIX, key_data)


def _line_bore_identity(wire, frame):
    # Every complete straight segment is represented by its two local
    # endpoints. Sort entire undirected segments so a seam/order change
    # cannot migrate a saved contour onto its neighbor.
    if not wire.is_closed or not wire.is_valid:
        return None
    local = wire.moved(frame)
    edges = tuple(local.edges())
    if not 3 <= len(edges) <= 32 or any(edge.geom_type != cad.GeomType.LINE for edge in edges):
        return None
    segments = []
    try:
        for edge in edges:
            if edge.length <= 8. * _RIM_QUANTUM:
                return None
            a, b = (_grid_vertex(edge.position_at(t)) for t in (0., 1.))
            if a == b:
                return None
            segments.append(tuple(sorted((a, b))))
    except ValueError:
        return None
    occurrences = Counter(point for segment in segments for point in segment)
    if len(set(segments)) != len(edges) or len(occurrences) != len(edges) or set(occurrences.values()) != {2}:
        return None
    return _rim_key(NATIVE_BORE_PREFIX, sorted(segments))


def loft_native_rims(face, *, selection=None, shape=None, names=None, allow_named_bores=False, allow_conics=False):
    # Old recipes without reviewed native references remain anonymous.
    original = [('native-face-outer', cad.Face(face.outer_wire()))]
    wires = face.inner_wires()
    if not wires:
        return original
    body = _located_face_body(face, selection, shape, names) if allow_named_bores and shape is not None else None
    frame = body.location.inverse() if body is not None else None
    def key_for(wire):
        if frame is None:
            return None
        if allow_conics and (conic := _conic_bore_identity(wire, frame)) is not None:
            return conic
        return _line_bore_identity(wire, frame)

    keys = [key_for(wire) for wire in wires]
    counts = Counter(keys)
    return [*original, *((key if counts[key] == 1 else None, cad.Face(wire))
                         for key, wire in zip(keys, wires, strict=True))]
