"""Unique nearest foot on one finite chamfered weighted B-spline face."""
import math

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve2d
from OCP.BRepTools import BRepTools
from OCP.GeomAbs import GeomAbs_Line
from OCP.Standard import Standard_Failure
from scipy.optimize import brentq

from UI.model.sketch_bezier_point_projection import (
    BezierPointFoot, _FACE_TOLERANCE, _LIMIT_MM, _UV_EDGE, _minimum, _native_uv,
)
from UI.model.sketch_planar_point_projection import native_datum_source_point
from UI.model.sketch_rational_bezier_point_projection import _RationalMetric
from UI.model.sketch_rational_bspline_point_projection import (
    _Candidate, _covered_patches, _hole_side, _opening_bounds, _opening_regions,
    _point_chart, _same_knot_foot, _verified_patch_nets,
)
from UI.model.spline_section_outer_chamfer import (
    native_chamfer_record, reviewed_chamfer, validate_native_chamfer_record,
)
from UI.model.weighted_spline_chart import _patches


CHAMFERED_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST = 'closest_chamfered_rational_bspline_named_point'
CHAMFERED_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST = 'closest_chamfered_rational_bspline_datum_point'
CHAMFERED_RATIONAL_BSPLINE_POINT_MODES = (
    CHAMFERED_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST, CHAMFERED_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST,
)
CHAMFERED_RATIONAL_BSPLINE_POINT_ARCHIVE = 842
CHAMFERED_BSPLINE_POINT_TRIM = 'closest_bspline_outer_chamfer'
OPENED_CHAMFERED_BSPLINE_NAMED_POINT_CLOSEST = 'closest_opened_chamfered_bspline_named_point'
OPENED_CHAMFERED_BSPLINE_DATUM_POINT_CLOSEST = 'closest_opened_chamfered_bspline_datum_point'
OPENED_CHAMFERED_BSPLINE_POINT_MODES = (
    OPENED_CHAMFERED_BSPLINE_NAMED_POINT_CLOSEST, OPENED_CHAMFERED_BSPLINE_DATUM_POINT_CLOSEST,
)
OPENED_CHAMFERED_BSPLINE_POINT_ARCHIVE = 846
OPENED_CHAMFERED_BSPLINE_TRIM = 'opened_bspline_chamfer_trim'


_DOMAIN = 'Choose a weighted B-spline face with one native chamfer and no inner openings.'
_OPENED_DOMAIN = 'Choose one rectangular opening fully inside the original finite B-spline chamfer.'
_OPENED_LOST = 'Keep the original outer chamfer and rectangular opening of the weighted B-spline face.'
_OPENED_MAX_CELLS = 48
_TRIM_ARCHIVE_SCALE = 10**8
_UNIQUE = 'Could not certify one closest point on the chamfered weighted B-spline face.'
_WITNESS = 'Could not verify the closest point on the original chamfered B-spline face.'
_TRIM_TOLERANCE = 1.e-7


def _box_vertices(bounds):
    u0, u1, v0, v1 = bounds
    return ((u0, v0), (u1, v0), (u1, v1), (u0, v1))


def _trim_half_plane(face, chart):
    if face.inner_wires():
        raise ValueError(_DOMAIN)
    return _review_outer_chamfer(face, chart, _DOMAIN)


def _review_outer_chamfer(face, chart, error):
    bounds = tuple(BRepTools.UVBounds_s(face.wrapped))
    if (not all(map(math.isfinite, bounds))
            or any(not a <= lo < hi <= b or hi-lo <= 32.*_UV_EDGE
                   for lo, hi, a, b in zip(bounds[::2], bounds[1::2],
                                          chart.Bounds()[::2], chart.Bounds()[1::2], strict=True))):
        raise ValueError(error)
    edges = tuple(face.outer_wire().edges())
    if (not face.outer_wire().is_closed or len(edges) != 5
            or any(not edge.is_valid or BRep_Tool.CurveOnSurface_s(
                edge.wrapped, face.wrapped, 0., 0.) is None for edge in edges)):
        raise ValueError(error)
    adaptors = tuple(BRepAdaptor_Curve2d(edge.wrapped, face.wrapped) for edge in edges)
    if any(row.GetType() != GeomAbs_Line for row in adaptors):
        raise ValueError(error)
    try:
        # Keep the actual closing line, not a chamfer reconstructed from
        # normalized/archive coordinates or from the control points.
        witness = reviewed_chamfer(adaptors, bounds, _TRIM_TOLERANCE)
    except ValueError as exc:
        raise ValueError(error) from exc
    segments = (tuple(sorted((row.Value(row.FirstParameter()).Coord(),
                             row.Value(row.LastParameter()).Coord()))) for row in adaptors)
    matches = tuple(segment for segment in segments if all(
        math.dist(x, y) <= _TRIM_TOLERANCE for x, y in zip(segment, witness, strict=True)))
    if len(matches) != 1:
        raise ValueError(error)
    a, b = matches[0]
    norm = math.dist(a, b)
    normal = ((a[1]-b[1])/norm, (b[0]-a[0])/norm)

    def signed(uv):
        return math.fsum((uv[i]-a[i])*normal[i] for i in range(2))

    distances = [signed(uv) for uv in _box_vertices(bounds)]
    positive = sum(value > _TRIM_TOLERANCE for value in distances)
    negative = sum(value < -_TRIM_TOLERANCE for value in distances)
    if (positive, negative) not in ((3, 1), (1, 3)):
        raise ValueError(error)
    sign = 1. if positive == 3 else -1.
    return bounds, (a, b), lambda uv: sign*signed(uv)


def _opened_chamfer_geometry(face, chart):
    outer, diagonal, material = _review_outer_chamfer(face, chart, _OPENED_DOMAIN)
    wires = tuple(face.inner_wires())
    if len(wires) != 1 or any(not edge.is_valid for edge in wires[0].edges()):
        raise ValueError(_OPENED_DOMAIN)
    hole = _opening_bounds(face, wires[0], outer, _OPENED_DOMAIN)
    # A rectangle's linear signed distance to the chamfer has its
    # extrema at its vertices. Do not silently interpret an opened or
    # tangent loop as a separate hole.
    if min(map(material, _box_vertices(hole))) <= 16.*_TRIM_TOLERANCE:
        raise ValueError(_OPENED_DOMAIN)
    return outer, diagonal, material, hole


def _opened_trim_record(chart, outer, diagonal, hole):
    chart_bounds = tuple(chart.Bounds())
    def coordinate(x, i):
        lo, hi = chart_bounds[i//2*2:i//2*2+2]
        return round(_TRIM_ARCHIVE_SCALE*(x-lo)/(hi-lo))

    record = {'outer': _trim_record(chart, outer, diagonal),
              'opening': [coordinate(value,i) for i,value in enumerate(hole)]}
    validate_opened_chamfered_bspline_trim(record)
    return record


def validate_opened_chamfered_bspline_trim(record):
    if type(record) is not dict or set(record) != {'outer','opening'}:
        raise ValueError(_OPENED_DOMAIN)
    validate_native_chamfer_record(record['outer'],error=_OPENED_DOMAIN)
    hole, outer = record['opening'], record['outer']['bounds']
    if (type(hole) is not list or len(hole) != 4 or any(type(value) is not int for value in hole)
            or not all(a < lo < hi < b
                       for a,lo,hi,b in zip(outer[::2],hole[::2],hole[1::2],outer[1::2],strict=True))):
        raise ValueError(_OPENED_DOMAIN)
    a, b = record['outer']['diagonal']
    dx,dy = b[0]-a[0],b[1]-a[1]

    def side(uv):
        return dx*(uv[1]-a[1])-dy*(uv[0]-a[0])

    corners = tuple(map(side,_box_vertices(outer)))
    positive = sum(value > 0 for value in corners)
    negative = sum(value < 0 for value in corners)
    if (positive,negative) not in ((3,1),(1,3)):
        raise ValueError(_OPENED_DOMAIN)
    sign = 1 if positive == 3 else -1
    if any(sign*side(uv) <= 0 for uv in _box_vertices(hole)):
        raise ValueError(_OPENED_DOMAIN)


def opened_chamfered_bspline_trim(face):
    """Review the finite rectangle and diagonal in native coordinates."""
    try:
        chart = _point_chart(face, _OPENED_DOMAIN)
        outer, diagonal, _, hole = _opened_chamfer_geometry(face, chart)
        return _opened_trim_record(chart, outer, diagonal, hole)
    except Standard_Failure as exc:
        raise ValueError(_WITNESS) from exc


def _clipped_rectangle(bounds, side):
    # Clip in native parameter space, then map to the cell's unit box.
    # Shared sides have identical ordered endpoints and clipped station
    # calculations, regardless of polygon traversal around either cell.
    corners = _box_vertices(bounds)
    output = []
    for first, last in zip(corners, corners[1:]+corners[:1], strict=True):
        a, b = side(first), side(last)
        if a >= 0.:
            output.append(first)
        if a*b < 0.:
            lo, hi, d0, d1 = (first, last, a, b) if first < last else (last, first, b, a)
            t = d0/(d0-d1)
            output.append(tuple(x+(y-x)*t for x, y in zip(lo, hi, strict=True)))
    u0, u1, v0, v1 = bounds
    return tuple(((u-u0)/(u1-u0), (v-v0)/(v1-v0)) for u, v in output)


def _segment_minimum(metric, margin, scale, start, end):
    axis = np.asarray(end)-start
    length = float(np.linalg.norm(axis))
    if length <= 0.:
        return start
    direction = axis/length

    def uv(t):
        # Keep exact cell boundary values at endpoints and on isosides.
        if t == 0.:
            return start
        if t == 1.:
            return end
        return tuple(start+t*axis)

    def derivative(t):
        value = float(metric.objective(uv(t))[1] @ direction)
        if not math.isfinite(value):
            raise ValueError(_UNIQUE)
        return value

    if derivative(0.) >= 0.:
        return start
    if derivative(1.) <= 0.:
        return end
    t = brentq(derivative, 0., 1., xtol=2.e-15, rtol=2.e-14)
    # Strict convexity bounds error along the unit direction, including
    # diagonals. The certificate is in world units, not only UV.
    if abs(derivative(t))*metric.speed_bound()*scale > .2*_FACE_TOLERANCE*margin:
        raise ValueError(_UNIQUE)
    return uv(t)


def _cell_candidate(source, chart, patch, bounds, polygon, material):
    poles, weights = _verified_patch_nets(chart, patch, bounds)
    residual = poles - np.asarray(tuple(source), dtype=float)
    scale = max(1., float(np.max(np.abs(residual))))
    metric = _RationalMetric.from_nets(residual/scale, weights)
    # Do not use the isolated-box fallback: it would not certify the
    # constrained diagonal when the rectangle foot lies outside material.
    try:
        margin = metric.positivity_margin()
        uv = _minimum(metric, margin, scale)
        if material(_native_uv(uv, bounds)) < 0.:
            candidates = [_segment_minimum(metric, margin, scale, first, last)
                          for first, last in zip(polygon, polygon[1:]+polygon[:1], strict=True)]
            uv = min(candidates, key=lambda local: metric.objective(local)[0])
    except (ValueError, RuntimeError, np.linalg.LinAlgError) as exc:
        raise ValueError(_UNIQUE) from exc
    native = _native_uv(uv, bounds)
    point = cad.Vector(chart.Value(*native).Coord())
    evaluated = source + cad.Vector(metric._value_and_first(uv)[0]*scale)
    distance = (point-source).length
    if not math.isfinite(distance) or (point-evaluated).length > .1*_FACE_TOLERANCE:
        raise ValueError(_WITNESS)
    return _Candidate(point, native, bounds, uv, distance)


def _trim_record(chart, outer, diagonal):
    record = native_chamfer_record(outer, diagonal, tuple(chart.Bounds()))
    validate_native_chamfer_record(record, error=_DOMAIN)
    return record


def chamfered_rational_bspline_point_trim(face):
    """Return a fully reviewed trim identity for authored nearest-point links."""
    try:
        chart = _point_chart(face, _DOMAIN)
        outer, diagonal, _ = _trim_half_plane(face, chart)
        return _trim_record(chart, outer, diagonal)
    except Standard_Failure as exc:
        raise ValueError(_WITNESS) from exc


def validate_chamfered_bspline_point_trim(record):
    validate_native_chamfer_record(record, error='Choose a verified outer chamfer for the B-spline point projection.')


def _retained_chamfer_cells(chart, outer, material, holes):
    patches=tuple(_patches(chart))
    regions=_opening_regions(outer,holes) if holes else (outer,)
    count=0
    for region in regions:
        for patch,bounds in _covered_patches(patches,region):
            # A support-only contact at a knot corner has no area and
            # belongs to an adjacent retained cell. Never extend the trim.
            if max(map(material,_box_vertices(bounds))) <= 0.:
                continue
            polygon=_clipped_rectangle(bounds,material)
            count+=1
            if len(polygon)<3 or count>_OPENED_MAX_CELLS:
                raise ValueError(_WITNESS)
            yield patch,bounds,polygon


def _closest_on_chamfer(source, face, *, opened, expected):
    if native_datum_source_point(source) is None or max(map(abs, source)) > _LIMIT_MM:
        raise ValueError('Choose a finite standalone point for the B-spline projection.')
    source = cad.Vector(source)
    try:
        chart = _point_chart(face, _OPENED_DOMAIN if opened else _DOMAIN)
        if opened:
            outer, diagonal, material, hole = _opened_chamfer_geometry(face, chart)
            if expected is not None and _opened_trim_record(chart,outer,diagonal,hole) != expected:
                raise ValueError(_OPENED_LOST)
            holes = (hole,)
        else:
            outer, diagonal, material = _trim_half_plane(face, chart)
            if expected is not None and _trim_record(chart,outer,diagonal) != expected:
                raise ValueError('Keep the original outer chamfer of the weighted B-spline face.')
            holes = ()
        candidates = [_cell_candidate(source,chart,patch,bounds,polygon,material)
                      for patch,bounds,polygon in _retained_chamfer_cells(chart,outer,material,holes)]
        if not candidates:
            raise ValueError(_WITNESS)
        winner = min(candidates, key=lambda row: (row.distance, row.uv, row.span))
        if any(not _same_knot_foot(winner, other) for other in candidates
               if other is not winner and other.distance-winner.distance <= _FACE_TOLERANCE):
            raise ValueError(_UNIQUE)
        on_face = face.distance_to(cad.Vertex(*winner.point))
        measured = face.distance_to(cad.Vertex(*source))
        if (not all(map(math.isfinite, (on_face, measured))) or on_face > _FACE_TOLERANCE
                or abs(measured-winner.distance) > _FACE_TOLERANCE):
            raise ValueError(_WITNESS)
        roles = []
        for axis,name in enumerate(('u','v')):
            coord = winner.uv[axis]
            low,high = outer[2*axis:2*axis+2]
            if coord in (low,high):
                roles.append(name+('-min' if coord==low else '-max'))
            if holes and (side := _hole_side(holes[0],winner.uv,axis)):
                roles.append('opening-'+name+side)
        if abs(material(winner.uv)) <= 64.*np.finfo(float).eps*max(1., *map(abs, outer)):
            roles.append('outer-chamfer')
        return BezierPointFoot(winner.point, winner.uv, '/'.join(roles) or 'chamfered-rational-bspline-interior')
    except Standard_Failure as exc:
        raise ValueError(_WITNESS) from exc


def closest_chamfered_rational_bspline_point(source, face, *, expected=None):
    """Review a finite five-sided native trim, including its diagonal."""
    return _closest_on_chamfer(source,face,opened=False,expected=expected)


def closest_opened_chamfered_bspline_point(source, face, *, expected=None):
    """Review both the finite five-sided trim and the original inner rectangle."""
    return _closest_on_chamfer(source,face,opened=True,expected=expected)
