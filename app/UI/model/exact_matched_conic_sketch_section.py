"""Exact sections of finite open conic curtains sharing a projected sinusoid."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.Geom import Geom_Circle
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

from UI.model.curve_spans import make_curve_edge
from UI.model.exact_open_conic_sketch_section import _open_trim
from UI.model.sketch_surface_intersections import (
    _MAX_TOLERANCE, _affine_ellipse, _require_valid_edge, _source_frame,
)


EXACT_MATCHED_CONIC_SKETCH_SECTION = 'curtain_sketch_exact_matched_open_conics'
EXACT_MATCHED_CONIC_SKETCH_ARCHIVE = 791
EXACT_MATCHED_CLOSED_CONIC_SKETCH_SECTION = 'curtain_sketch_exact_matched_closed_conics'
EXACT_MATCHED_CLOSED_CONIC_SKETCH_ARCHIVE = 792
EXACT_MATCHED_MIXED_CONIC_SKETCH_SECTION = 'curtain_sketch_exact_matched_mixed_conics'
EXACT_MATCHED_MIXED_CONIC_SKETCH_ARCHIVE = 793
_ENDPOINT_OWNERS = ('first-low', 'first-high', 'second-low', 'second-high')
_CONICS = (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE)
_ANGLE_TOL = 2.e-8
_MAX_ARCS = 4


@dataclass(frozen=True)
class _StationConic:
    center: cad.Vector
    cosine: cad.Vector
    sine: cad.Vector
    phase: float
    low: float
    high: float

    def point(self, angle):
        return self.center+self.cosine*math.cos(angle)+self.sine*math.sin(angle)


@dataclass(frozen=True)
class MatchedConicBranch:
    edge: cad.Edge
    role: str
    source_interval: tuple[float, float]


def _station_conic(edge, axis, *, full=False):
    if full:
        adaptor = BRepAdaptor_Curve(edge.wrapped)
        start, end = adaptor.FirstParameter(), adaptor.LastParameter()
        if (not edge.is_closed or not all(map(math.isfinite, (start, end)))
                or abs(end-start-math.tau) > _ANGLE_TOL):
            raise ValueError('A complete matched conic needs one exact native period.')
    else:
        adaptor, start, end = _open_trim(edge)
    shape = adaptor.Circle() if edge.geom_type == cad.GeomType.CIRCLE else adaptor.Ellipse()
    rx, ry = ((shape.Radius(),)*2 if edge.geom_type == cad.GeomType.CIRCLE
              else (shape.MajorRadius(), shape.MinorRadius()))
    axes = shape.Position()
    a = cad.Vector(axes.XDirection().Coord())*rx
    b = cad.Vector(axes.YDirection().Coord())*ry
    A, B = a.dot(axis), b.dot(axis)
    phase = math.atan2(B,A)
    cs, sn = math.cos(phase), math.sin(phase)
    return _StationConic(cad.Vector(shape.Location().Coord()), a*cs+b*sn, b*cs-a*sn,
                         phase, start-phase, end-phase)


def _finite_intervals(first, second, sign):
    q0, q1 = sorted((sign*second.low, sign*second.high))
    first_turn = math.ceil((first.low-q1-_ANGLE_TOL)/math.tau)
    last_turn = math.floor((first.high-q0+_ANGLE_TOL)/math.tau)
    for turn in range(first_turn,last_turn+1):
        start, end = q0+turn*math.tau, q1+turn*math.tau
        low, high = max(first.low,start), min(first.high,end)
        if high-low <= _ANGLE_TOL:
            raise ValueError('The matched conics touch at a trim endpoint without a stable branch.')
        if math.ceil((low-_ANGLE_TOL)/math.pi) <= math.floor((high+_ANGLE_TOL)/math.pi):
            raise ValueError('The matched conic section reaches a shared station turning point.')
        yield low, high, start, end


def _endpoint_owner(angle, source, target, sense):
    owners = []
    for name,bound in source:
        if abs(angle-bound) <= _ANGLE_TOL:
            owners.append(name)
    for index,bound in enumerate(target):
        if abs(angle-bound) <= _ANGLE_TOL:
            owners.append(('second-low','second-high')[index if sense > 0 else 1-index])
    if not owners:
        raise ValueError('Could not locate the native matched conic trim boundary.')
    return '+'.join(owners)


def _matched_point(p, q, n, m):
    c = n.dot(m)
    normal = n-m*c
    result = p+n*((q-p).dot(normal)/(1.-c*c))
    if (result-q-m*((result-q).dot(m))).length > _MAX_TOLERANCE*.1:
        raise ValueError('The two native conics do not share a verified station law.')
    return result


def _section_frame(sign, p, q, n, m):
    c = _matched_point(p.center,q.center,n,m)
    u = _matched_point(p.center+p.cosine,q.center+q.cosine,n,m)-c
    v = _matched_point(p.center+p.sine,q.center+q.sine*sign,n,m)-c
    return c, u, v


def _construct_branch(low, high, sign, p, q, n, m, *, forward, full=False):
    c, u, v = _section_frame(sign, p, q, n, m)
    if u.cross(v).length <= 1.e-10*max(1.,u.length*v.length):
        raise ValueError('The matched conic branch collapses rather than defining an analytic section.')

    def mapped(point):
        return c+u*point.X+v*point.Y

    unit = Geom_Circle(gp_Ax2(gp_Pnt(0.,0.,0.), gp_Dir(0.,0.,1.), gp_Dir(1.,0.,0.)), 1.)
    arc = make_curve_edge(unit,low,high)
    if not forward:
        arc = arc.reversed()
    result = _affine_ellipse(arc,mapped,analytic_conic=True)
    _require_valid_edge(result)
    if result.is_closed != full:
        raise ValueError('The matched conic branch did not retain its reviewed closure.')
    tolerance = _MAX_TOLERANCE*.1
    for fraction in (0., .19, .53, .83, 1.):
        angle = low+(high-low)*fraction
        exact = mapped(cad.Vector(math.cos(angle),math.sin(angle),0.))
        a, b = p.point(angle), q.point(sign*angle)
        if ((exact-a-n*((exact-a).dot(n))).length > tolerance
                or (exact-b-m*((exact-b).dot(m))).length > tolerance
                or cad.Vertex(*exact).distance_to(result) > tolerance):
            raise ValueError('Could not witness the analytic matched conic branch on both sources.')
    return result


def is_open_conic_pair(first, second):
    return all(isinstance(edge, cad.Edge) and edge.geom_type in _CONICS and not edge.is_closed
               for edge in (first, second))


def valid_matched_conic_roles(roles, topology):
    if not isinstance(roles, list) or not 1 <= len(roles) <= _MAX_ARCS or len(roles) != len(topology):
        return False
    for role, branch in zip(roles, topology, strict=True):
        if not isinstance(role, str) or branch['closed'] or branch['types'] not in (['CIRCLE'], ['ELLIPSE']):
            return False
        sense, separator, boundaries = role.partition(':')
        if separator != ':' or sense not in ('same', 'reflected'):
            return False
        ends = boundaries.split('>')
        if len(ends) != 2 or ends[0] == ends[1]:
            return False
        for end in ends:
            owners = end.split('+')
            if (not 1 <= len(owners) <= 2 or any(owner not in _ENDPOINT_OWNERS for owner in owners)
                    or len({owner.split('-')[0] for owner in owners}) != len(owners)):
                return False
    return len(set(roles)) == len(roles)


def _matched_station(first, first_normal, second, second_normal, *, full=False, mixed=False):
    n = _source_frame(first,first_normal).z_dir
    m = _source_frame(second,second_normal).z_dir
    axis = n.cross(m)
    if axis.length <= .01:
        raise ValueError('Choose two conics in nonparallel sketch planes.')
    axis = axis.normalized()
    p = _station_conic(first, axis, full=full)
    q = _station_conic(second, axis, full=full or mixed)
    tolerance = _MAX_TOLERANCE*.05
    if (abs((p.center-q.center).dot(axis)) > tolerance
            or abs((p.cosine-q.cosine).dot(axis)) > tolerance
            or abs(p.sine.dot(axis)) > tolerance or abs(q.sine.dot(axis)) > tolerance
            or min(p.cosine.dot(axis), q.cosine.dot(axis)) <= tolerance):
        raise ValueError('The two arc supports do not share one native conic station center and amplitude.')
    return p, q, n, m


def exact_matched_conic_sketch_sections(first, first_normal, second, second_normal):
    """Build analytic branches only for a common station amplitude and center."""
    if not is_open_conic_pair(first, second):
        raise ValueError('Choose two finite open circular or elliptical sketch arcs.')
    p, q, n, m = _matched_station(first, first_normal, second, second_normal, full=False)
    branches = []
    for sign in (1,-1):
        for low,high,q0,q1 in _finite_intervals(p,q,sign):
            source = (('first-low',p.low),('first-high',p.high))
            ends = (_endpoint_owner(low,source,(q0,q1),sign),_endpoint_owner(high,source,(q0,q1),sign))
            if not first.is_forward:
                ends = ends[::-1]
            role = ('same' if sign > 0 else 'reflected')+':'+ends[0]+'>'+ends[1]
            section = _construct_branch(low,high,sign,p,q,n,m,forward=first.is_forward)
            branches.append(MatchedConicBranch(section,role,(low+p.phase,high+p.phase)))
    if not 1 <= len(branches) <= _MAX_ARCS or len({b.role for b in branches}) != len(branches):
        raise ValueError('The matched conics need distinguishable finite analytic branches.')
    return tuple(sorted(branches,key=lambda b:b.source_interval, reverse=not first.is_forward))


def is_closed_conic_pair(first, second):
    return all(isinstance(edge, cad.Edge) and edge.geom_type in _CONICS and edge.is_closed
               for edge in (first, second))


def valid_matched_closed_conic_roles(roles, topology):
    return (roles == ['same-period', 'reflected-period'] and len(topology) == 2
            and all(row['closed'] and row['types'] in (['CIRCLE'], ['ELLIPSE']) for row in topology))


def exact_matched_closed_conic_sketch_sections(first, first_normal, second, second_normal):
    """Two complete analytic sections, distinct even at shared station extrema."""
    if not is_closed_conic_pair(first, second):
        raise ValueError('Choose two complete native circular or elliptical curves.')
    p, q, n, m = _matched_station(first, first_normal, second, second_normal, full=True)
    positive, negative = (_section_frame(sign, p, q, n, m)[2] for sign in (1, -1))
    magnitude = positive.length*negative.length
    if not math.isfinite(magnitude) or magnitude <= 1.e-12 or positive.cross(negative).length <= 1.e-8*magnitude:
        raise ValueError('The complete matched conics do not have two transverse branch identities.')
    branches = []
    for sign, role in ((1, 'same-period'), (-1, 'reflected-period')):
        edge = _construct_branch(0., math.tau, sign, p, q, n, m, forward=first.is_forward, full=True)
        # The shared seam is the positive station extremum. It is not
        # an arbitrary knot generated by a Boolean or a display mesh.
        if (edge.position_at(0.)-_matched_point(p.point(0.), q.point(0.), n, m)).length > _MAX_TOLERANCE:
            raise ValueError('The complete matched conic lost its positive station seam.')
        branches.append(MatchedConicBranch(edge, role, (p.phase, p.phase+math.tau)))
    return tuple(branches)


def is_mixed_periodic_conic_pair(first, second):
    return (all(isinstance(edge, cad.Edge) and edge.geom_type in _CONICS for edge in (first, second))
            and first.is_closed != second.is_closed)


def valid_matched_mixed_conic_roles(roles, topology):
    return (roles in (['same:open-low>open-high', 'reflected:open-low>open-high'],
                      ['same:open-high>open-low', 'reflected:open-high>open-low'])
            and len(topology) == 2
            and all(not row['closed'] and row['types'] in (['CIRCLE'], ['ELLIPSE']) for row in topology))


def exact_matched_mixed_conic_sketch_sections(first, first_normal, second, second_normal):
    """Keep the two periodic counterparts within the actual directed open trim."""
    if not is_mixed_periodic_conic_pair(first, second):
        raise ValueError('Choose one open arc and one complete circular or elliptical sketch curve.')
    if first.is_closed:
        first, second, first_normal, second_normal = second, first, second_normal, first_normal
    p, q, n, m = _matched_station(first, first_normal, second, second_normal, mixed=True)
    if math.ceil((p.low-_ANGLE_TOL)/math.pi) <= math.floor((p.high+_ANGLE_TOL)/math.pi):
        raise ValueError('The open trim reaches a turning point of the shared conic station law.')
    low, high = p.low, p.high
    order = 'open-low>open-high' if first.is_forward else 'open-high>open-low'
    result = []
    for sign, sense in ((1, 'same'), (-1, 'reflected')):
        edge = _construct_branch(low, high, sign, p, q, n, m, forward=first.is_forward)
        result.append(MatchedConicBranch(edge, sense+':'+order, (low+p.phase, high+p.phase)))
    if result[0].edge.distance_to(result[1].edge) <= _MAX_TOLERANCE:
        raise ValueError('The finite mixed conic branches are not distinguishable.')
    return tuple(result)
