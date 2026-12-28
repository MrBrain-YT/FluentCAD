"""Unique nearest feet on small, complete, positive-weight native knot grids."""
from dataclasses import dataclass
from itertools import combinations
import math

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve2d
from OCP.BRepTools import BRepTools
from OCP.Geom import Geom_BSplineSurface
from OCP.GeomAbs import GeomAbs_Line
from OCP.Standard import Standard_Failure

from UI.model.sketch_bezier_point_projection import (
    BezierPointFoot, _FACE_TOLERANCE, _LIMIT_MM, _UNIT_BOX, _UV_EDGE,
    _check_boundaries, _native_poles, _native_uv, _value,
)
from UI.model.sketch_planar_point_projection import native_datum_source_point
from UI.model.sketch_rational_bezier_point_projection import (
    _DEGREE_LIMIT, _certified_local_foot, _control_weights,
)
from UI.model.spline_polynomial_projection import _knot_intervals
from UI.model.weighted_spline_chart import _patches, basis_surface, is_weighted_spline


RATIONAL_BSPLINE_NAMED_POINT_CLOSEST = 'closest_rational_bspline_named_point'
RATIONAL_BSPLINE_DATUM_POINT_CLOSEST = 'closest_rational_bspline_datum_point'
RATIONAL_BSPLINE_POINT_MODES = (RATIONAL_BSPLINE_NAMED_POINT_CLOSEST, RATIONAL_BSPLINE_DATUM_POINT_CLOSEST)
RATIONAL_BSPLINE_POINT_ARCHIVE = 784
RECTANGULAR_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST = 'closest_rectangular_rational_bspline_named_point'
RECTANGULAR_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST = 'closest_rectangular_rational_bspline_datum_point'
RECTANGULAR_RATIONAL_BSPLINE_POINT_MODES = (
    RECTANGULAR_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST, RECTANGULAR_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST,
)
RECTANGULAR_RATIONAL_BSPLINE_POINT_ARCHIVE = 785
OPENED_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST = 'closest_opened_rational_bspline_named_point'
OPENED_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST = 'closest_opened_rational_bspline_datum_point'
OPENED_RATIONAL_BSPLINE_POINT_MODES = (
    OPENED_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST, OPENED_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST,
)
OPENED_RATIONAL_BSPLINE_POINT_ARCHIVE = 787
DOUBLE_OPENED_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST = 'closest_double_opened_rational_bspline_named_point'
DOUBLE_OPENED_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST = 'closest_double_opened_rational_bspline_datum_point'
DOUBLE_OPENED_RATIONAL_BSPLINE_POINT_MODES = (
    DOUBLE_OPENED_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST, DOUBLE_OPENED_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST,
)
DOUBLE_OPENED_RATIONAL_BSPLINE_POINT_ARCHIVE = 788
MULTI_OPENED_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST = 'closest_multi_opened_rational_bspline_named_point'
MULTI_OPENED_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST = 'closest_multi_opened_rational_bspline_datum_point'
MULTI_OPENED_RATIONAL_BSPLINE_POINT_MODES = (
    MULTI_OPENED_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST, MULTI_OPENED_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST,
)
MULTI_OPENED_RATIONAL_BSPLINE_POINT_ARCHIVE = 800
OPENED_RECTANGULAR_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST = 'closest_opened_rectangular_rational_bspline_named_point'
OPENED_RECTANGULAR_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST = 'closest_opened_rectangular_rational_bspline_datum_point'
OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_MODES = (
    OPENED_RECTANGULAR_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST, OPENED_RECTANGULAR_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST,
)
OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_ARCHIVE = 802

MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST = (
    'closest_multi_opened_rectangular_rational_bspline_named_point'
)
MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST = (
    'closest_multi_opened_rectangular_rational_bspline_datum_point'
)
MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_MODES = (
    MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST,
    MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST,
)
MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_ARCHIVE = 834
MULTI_RECTANGULAR_BSPLINE_OPENINGS = 'closest_trimmed_bspline_openings'


_DOMAIN = 'Choose a complete clamped nonperiodic weighted B-spline face with a small native knot grid.'
_RECTANGULAR_DOMAIN = 'Choose a proper weighted B-spline subtrim bounded by four native parameters.'
_UNIQUE = 'Could not certify one closest point across the weighted B-spline knot spans.'
_WITNESS = 'Could not verify the closest point on the original native B-spline face.'
_MAX_PATCHES = 9
_MAX_OPENED_CELLS = {1: 25, 2: 40, 3: 80, 4: 108}
_OPENING_DOMAIN = 'Choose a complete weighted B-spline face with one rectangular native-parameter opening.'
_TWO_OPENINGS_DOMAIN = 'Choose a complete weighted B-spline face with two disjoint rectangular native-parameter openings.'
_MULTI_OPENINGS_DOMAIN = 'Choose a complete weighted B-spline face with three or four disjoint rectangular native-parameter openings.'
_TRIMMED_OPENINGS_DOMAIN = 'Choose a rectangular weighted B-spline subtrim with one or two disjoint native-parameter openings.'
_MULTI_TRIMMED_OPENINGS_DOMAIN = (
    'Choose a rectangular weighted B-spline subtrim with three or four disjoint native-parameter openings.'
)
_OPENING_ERRORS = {1: _OPENING_DOMAIN, 2: _TWO_OPENINGS_DOMAIN, 3: _MULTI_OPENINGS_DOMAIN, 4: _MULTI_OPENINGS_DOMAIN}


@dataclass(frozen=True)
class _Candidate:
    point: cad.Vector
    uv: tuple
    span: tuple
    local: tuple
    distance: float

    def boundary_station(self, axis):
        coordinate = self.uv[axis]
        lo,hi = self.span[2*axis:2*axis+2]
        # A near-zero local coordinate can map to the exact same native
        # floating-point UV as the cell side. Test the UV used for physical
        # evaluation; no tolerance enlarges the boundary or merges feet.
        return coordinate if coordinate in (lo,hi) else None


def _opened_point_error(subtrim, openings):
    if subtrim and openings:
        return _MULTI_TRIMMED_OPENINGS_DOMAIN if openings in (3, 4) else _TRIMMED_OPENINGS_DOMAIN
    return _OPENING_ERRORS.get(openings, _RECTANGULAR_DOMAIN if subtrim else _DOMAIN)


def _point_chart(face, error):
    if (not isinstance(face, cad.Face) or face.geom_type != cad.GeomType.BSPLINE or not face.is_valid
            or not math.isfinite(face.area) or face.area <= _FACE_TOLERANCE**2):
        raise ValueError(error)
    chart = basis_surface(BRep_Tool.Surface_s(face.wrapped))
    if (not isinstance(chart, Geom_BSplineSurface) or not is_weighted_spline(chart)
            or chart.IsUClosed() or chart.IsVClosed() or chart.IsUPeriodic() or chart.IsVPeriodic()):
        raise ValueError(error)
    counts = []
    for axis in ('U', 'V'):
        degree = getattr(chart, axis+'Degree')()
        count = getattr(chart, 'Nb'+axis+'Knots')()
        mult = getattr(chart, axis+'Multiplicity')
        if (not 1 <= degree <= _DEGREE_LIMIT or not 2 <= count <= _MAX_PATCHES+1
                or mult(1) != degree+1 or mult(count) != degree+1
                or any(not 1 <= mult(i) <= degree for i in range(2, count))):
            raise ValueError(error)
        for low, high in _knot_intervals(chart, axis):
            if not all(map(math.isfinite, (low, high))) or high-low <= 32.*_UV_EDGE:
                raise ValueError(error)
        counts.append(count-1)
    if not 2 <= math.prod(counts) <= _MAX_PATCHES:
        raise ValueError(error)
    _native_poles(chart)
    _control_weights(chart, error)
    return chart


def _knot_domain(face, *, subtrim, openings=0):
    error = _opened_point_error(subtrim,openings)
    chart = _point_chart(face, error)
    native = chart.Bounds()
    bounds = tuple(BRepTools.UVBounds_s(face.wrapped))
    if not all(math.isfinite(x) for x in bounds):
        raise ValueError(error)
    whole = all(abs(x-y) <= _UV_EDGE for x, y in zip(bounds, native, strict=True))
    if subtrim == whole:
        raise ValueError(error)
    if subtrim:
        for low, high, a, b in zip(bounds[::2], bounds[1::2], native[::2], native[1::2], strict=True):
            if low < a or high > b or high-low <= 32.*_UV_EDGE:
                raise ValueError(error)
    else:
        bounds = native
    if openings:
        if len(face.inner_wires()) != openings:
            raise ValueError(error)
        _check_boundaries(face, bounds, error, wire=face.outer_wire())
    else:
        _check_boundaries(face, bounds, error)
    return chart, bounds


def rational_bspline_point_domain(face):
    chart, _ = _knot_domain(face, subtrim=False)
    return chart


def rectangular_rational_bspline_point_domain(face):
    return _knot_domain(face, subtrim=True)


def _covered_patches(patches, domain):
    """Clip each native knot rectangle in parameter space without fitting."""
    for patch, bounds in patches:
        intersection = (max(bounds[0], domain[0]), min(bounds[1], domain[1]),
                        max(bounds[2], domain[2]), min(bounds[3], domain[3]))
        if intersection[0] >= intersection[1] or intersection[2] >= intersection[3]:
            continue
        if intersection != bounds:
            a, b, c, d = intersection
            u0, u1, v0, v1 = bounds
            local = ((a-u0)/(u1-u0), (b-u0)/(u1-u0), (c-v0)/(v1-v0), (d-v0)/(v1-v0))
            if min(local[1]-local[0], local[3]-local[2]) <= 32.*_UV_EDGE:
                raise ValueError(_RECTANGULAR_DOMAIN)
            patch = patch.Copy()
            patch.Segment(*local)
        yield patch, intersection


def _opening_bounds(face, wire, domain, error):
    edges = tuple(wire.edges())
    if not wire.is_closed or len(edges) != 4:
        raise ValueError(error)
    limits = tuple(BRepTools.UVBounds_s(face.wrapped, wire.wrapped))
    if not all(math.isfinite(value) for value in limits):
        raise ValueError(error)
    for outer_lo, cut_lo, cut_hi, outer_hi in zip(domain[::2], limits[::2], limits[1::2], domain[1::2], strict=True):
        if min(cut_lo-outer_lo, cut_hi-cut_lo, outer_hi-cut_hi) <= 32.*_UV_EDGE:
            raise ValueError(error)
    sides = set()
    for edge in edges:
        pcurve = BRepAdaptor_Curve2d(edge.wrapped, face.wrapped)
        if pcurve.GetType() != GeomAbs_Line:
            raise ValueError(error)
        a, b = (pcurve.Value(t) for t in (pcurve.FirstParameter(), pcurve.LastParameter()))
        coordinates = (tuple(sorted((a.X(), b.X()))), tuple(sorted((a.Y(), b.Y()))))
        matches = []
        for axis in (0, 1):
            constant, span = coordinates[axis], coordinates[1-axis]
            if max(abs(x-y) for x, y in zip(span, limits[2*(1-axis):2*(1-axis)+2], strict=True)) > _UV_EDGE:
                continue
            for side in (0, 1):
                if all(abs(x-limits[2*axis+side]) <= _UV_EDGE for x in constant):
                    matches.append((axis, side))
        if len(matches) != 1 or matches[0] in sides:
            raise ValueError(error)
        sides.add(matches[0])
    return limits


def _opened_domain(face, count, *, subtrim=False):
    error = _opened_point_error(subtrim,count)
    try:
        chart, bounds = _knot_domain(face, subtrim=subtrim, openings=count)
        holes = tuple(sorted(_opening_bounds(face, wire, bounds, error) for wire in face.inner_wires()))
        for first, second in combinations(holes, 2):
            separations = tuple(max(first[i]-second[i+1], second[i]-first[i+1]) for i in (0, 2))
            if max(separations) <= 32.*_UV_EDGE:
                raise ValueError(error)
        return chart, bounds, holes
    except Standard_Failure as exc:
        raise ValueError(error) from exc


def opened_rational_bspline_point_domain(face):
    chart, bounds, (hole,) = _opened_domain(face, 1)
    return chart, bounds, hole


def double_opened_rational_bspline_point_domain(face):
    return _opened_domain(face, 2)


def multi_opened_rational_bspline_point_domain(face):
    count = len(face.inner_wires()) if isinstance(face, cad.Face) else 0
    if count not in (3, 4):
        raise ValueError(_MULTI_OPENINGS_DOMAIN)
    return _opened_domain(face, count)


def opened_rectangular_rational_bspline_point_domain(face):
    count = len(face.inner_wires()) if isinstance(face, cad.Face) else 0
    if count not in (1, 2):
        raise ValueError(_TRIMMED_OPENINGS_DOMAIN)
    return _opened_domain(face, count, subtrim=True)


def multi_opened_rectangular_rational_bspline_point_domain(face):
    count = len(face.inner_wires()) if isinstance(face, cad.Face) else 0
    if count not in (3, 4):
        raise ValueError(_MULTI_TRIMMED_OPENINGS_DOMAIN)
    return _opened_domain(face, count, subtrim=True)


def _opening_regions(domain, holes):
    axes = []
    for i in (0, 2):
        stations = sorted({domain[i], domain[i+1], *(bound for hole in holes for bound in hole[i:i+2])})
        axes.append(tuple(zip(stations[:-1], stations[1:], strict=True)))
    # All hole sides are grid boundaries, so discard complete cells only.
    return tuple((a, b, c, d) for a,b in axes[0] for c,d in axes[1]
                 if not any(lo <= a <= b <= hi and bottom <= c <= d <= top
                            for lo, hi, bottom, top in holes))


def _hole_side(hole, uv, axis):
    low, high = hole[2*(1-axis):2*(1-axis)+2]
    value = uv[axis]
    if low <= uv[1-axis] <= high:
        if value == hole[2*axis]:
            return '-min'
        if value == hole[2*axis+1]:
            return '-max'
    return None


def _verified_patch_nets(chart, patch, bounds):
    if (patch.Bounds() != _UNIT_BOX or patch.UDegree() != chart.UDegree()
            or patch.VDegree() != chart.VDegree()):
        raise ValueError(_WITNESS)
    poles = _native_poles(patch)
    weight = _control_weights(patch, _DOMAIN)
    net = poles*weight
    # On each native knot rectangle, cross-multiplied coordinate
    # differences have at most twice the original degree on each axis.
    for u in np.linspace(0., 1., 2*patch.UDegree()+1):
        for v in np.linspace(0., 1., 2*patch.VDegree()+1):
            local = (u, v)
            native = chart.Value(*_native_uv(local, bounds))
            error = np.linalg.norm(_value(net, local)/_value(weight, local)[0]-native.Coord())
            if not math.isfinite(error) or error > _FACE_TOLERANCE*.1:
                raise ValueError(_WITNESS)
    return poles, weight


def _same_knot_foot(first, second):
    # This proves a duplicate spatial foot on a common cell boundary.
    # A boundary can be a real knot or only an extended opening side;
    # neither classification is implied by deduplication.
    if (first.point-second.point).length > _FACE_TOLERANCE*.1:
        return False
    shared_station = False
    for axis, (a, b) in enumerate(zip(first.uv, second.uv, strict=True)):
        first_span, second_span = first.span[2*axis:2*axis+2], second.span[2*axis:2*axis+2]
        if abs(a-b) > (first_span[1]-first_span[0])*1.e-8:
            return False
        if first_span != second_span:
            knot = first.boundary_station(axis)
            if knot is None or knot != second.boundary_station(axis):
                return False
            shared_station = True
    return shared_station


def _closest_rational_bspline_point(source, face, *, subtrim, openings=0, expected_openings=None):
    """Return a native foot only if each cell and the global winner are verified."""
    if native_datum_source_point(source) is None or max(map(abs, source)) > _LIMIT_MM:
        raise ValueError('Choose a finite standalone point for the B-spline projection.')
    source = cad.Vector(source)
    try:
        if openings == 'trimmed':
            chart, domain, holes = opened_rectangular_rational_bspline_point_domain(face)
            openings = len(holes)
        elif openings == 'trimmed-multi':
            chart, domain, holes = multi_opened_rectangular_rational_bspline_point_domain(face)
            openings = len(holes)
            if expected_openings is not None and openings != expected_openings:
                raise ValueError('Keep the original opening count of the trimmed weighted B-spline face.')
        elif openings == 'multi':
            chart, domain, holes = multi_opened_rational_bspline_point_domain(face)
            openings = len(holes)
        elif openings:
            chart, domain, holes = _opened_domain(face, openings)
        else:
            chart, domain = _knot_domain(face, subtrim=subtrim)
            holes = ()
        regions = _opening_regions(domain, holes) if holes else (domain,)
        native_patches = tuple(_patches(chart))
        cells = tuple(cell for region in regions for cell in _covered_patches(native_patches, region))
        if not cells or len(cells) > _MAX_OPENED_CELLS.get(openings, _MAX_PATCHES):
            raise ValueError(_opened_point_error(subtrim,openings) if openings else _WITNESS)
        choices = []
        for patch, bounds in cells:
            poles, weights = _verified_patch_nets(chart, patch, bounds)
            try:
                local, evaluated = _certified_local_foot(source, poles, weights)
            except (ValueError, RuntimeError, np.linalg.LinAlgError) as exc:
                raise ValueError(_UNIQUE) from exc
            uv = _native_uv(local, bounds)
            point = cad.Vector(chart.Value(*uv).Coord())
            distance = (point-source).length
            if not math.isfinite(distance) or (point-evaluated).length > _FACE_TOLERANCE*.1:
                raise ValueError(_WITNESS)
            choices.append(_Candidate(point, uv, bounds, local, distance))
        winner = min(choices, key=lambda row: (row.distance, row.uv, row.span))
        tied = tuple(candidate for candidate in choices if candidate is not winner
                     and candidate.distance-winner.distance <= _FACE_TOLERANCE)
        if any(not _same_knot_foot(winner, candidate) for candidate in tied):
            raise ValueError(_UNIQUE)
        on_face = face.distance_to(cad.Vertex(*winner.point))
        measured = face.distance_to(cad.Vertex(*source))
        if (not all(math.isfinite(x) for x in (on_face, measured)) or on_face > _FACE_TOLERANCE
                or abs(measured-winner.distance) > _FACE_TOLERANCE):
            raise ValueError(_WITNESS)
        roles = []
        for axis, name in enumerate(('u', 'v')):
            u = winner.uv[axis]
            low, high = domain[2*axis:2*axis+2]
            if u == low or u == high:
                roles.append(name+('-min' if u == low else '-max'))
            elif (side := next((edge for hole in holes if (edge := _hole_side(hole, winner.uv, axis))), None)):
                roles.append('opening-'+name+side)
            elif winner.boundary_station(axis) is not None and any(
                    u == b for _, b in _knot_intervals(chart, name.upper())[:-1]):
                roles.append(name+'-knot')
        role = 'trimmed-rational-bspline-interior' if subtrim else 'rational-bspline-interior'
        return BezierPointFoot(winner.point, winner.uv, '/'.join(roles) or role)
    except Standard_Failure as exc:
        raise ValueError(_WITNESS) from exc


def closest_rational_bspline_point(source, face):
    return _closest_rational_bspline_point(source, face, subtrim=False)


def closest_rectangular_rational_bspline_point(source, face):
    return _closest_rational_bspline_point(source, face, subtrim=True)


def closest_opened_rational_bspline_point(source, face):
    return _closest_rational_bspline_point(source, face, subtrim=False, openings=1)


def closest_double_opened_rational_bspline_point(source, face):
    return _closest_rational_bspline_point(source, face, subtrim=False, openings=2)



def closest_multi_opened_rational_bspline_point(source, face):
    return _closest_rational_bspline_point(source, face, subtrim=False, openings='multi')


def closest_opened_rectangular_rational_bspline_point(source, face):
    return _closest_rational_bspline_point(source, face, subtrim=True, openings='trimmed')


def closest_multi_opened_rectangular_rational_bspline_point(source, face, *, expected_openings=None):
    """Project onto a proper positive-weight B-spline trim with 3 or 4 native holes."""
    if expected_openings is not None and (type(expected_openings) is not int or expected_openings not in (3, 4)):
        raise ValueError('Choose a reviewed count of three or four B-spline openings.')
    return _closest_rational_bspline_point(source,face,subtrim=True,openings='trimmed-multi',
                                           expected_openings=expected_openings)
