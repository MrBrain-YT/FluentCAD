"""Finite analytic parabola and hyperbola sections of a cone and plane."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.ElCLib import ElCLib
from OCP.Geom import Geom_Hyperbola, Geom_Parabola
from OCP.IntAna import IntAna_Hyperbola, IntAna_Parabola, IntAna_QuadQuadGeo

from UI.model.curve_spans import make_curve_edge
from UI.model.exact_coaxial_round_section import _interior_on_both, valid_ordered_circle_roles
from UI.model.round_surface_support import support_of


OPEN_CONE_SECTION = 'intersection_exact_open_cone'
OPEN_CONE_ARCHIVE = 615
OPEN_CONE_ROLES = ('parabola', 'hyperbola')
_TOL = 2.e-6
_LIMIT = 16
_MAX = 100_000.
_BAD_SUPPORT = 'Choose a finite regular cone and a planar face for an exact open conic.'


@dataclass(frozen=True)
class OpenConicArc:
    kind: str
    order: int
    edge: cad.Edge

    @property
    def role(self):
        return f'{self.kind}:{self.order}'


def valid_open_cone_roles(roles):
    return any(valid_ordered_circle_roles(roles, (kind,)) for kind in OPEN_CONE_ROLES)


def _analytic_roots(plane, cone):
    section = IntAna_QuadQuadGeo(plane, cone, 1.e-10, 1.e-8)
    if not section.IsDone():
        raise ValueError('Could not certify the analytic cone-plane section.')
    if section.TypeInter() == IntAna_Parabola:
        if section.NbSolutions() != 1:
            raise ValueError('The open conic must have distinct finite branches.')
        return 'parabola', (section.Parabola(1),), Geom_Parabola
    if section.TypeInter() == IntAna_Hyperbola and 1 <= section.NbSolutions() <= 2:
        return 'hyperbola', tuple(section.Hyperbola(i) for i in range(1, section.NbSolutions()+1)), Geom_Hyperbola
    raise ValueError('The two supports must meet in an open parabola or hyperbola, away from the cone apex.')


def _same_native_conic(actual, exact, kind):
    a, b = actual.Position(), exact.Position()
    if ((cad.Vector(a.Location().Coord()) - cad.Vector(b.Location().Coord())).length > _TOL
            or a.XDirection().Dot(b.XDirection()) < 1. - 1.e-9
            or abs(a.Direction().Dot(b.Direction())) < 1. - 1.e-9):
        return False
    if kind == 'parabola':
        size = (actual.Focal(), exact.Focal())
        return min(size) > _TOL and max(size) <= _MAX and abs(size[0] - size[1]) <= _TOL
    dimensions = ((actual.MajorRadius(), exact.MajorRadius()), (actual.MinorRadius(), exact.MinorRadius()))
    return all(min(size) > _TOL and max(size) <= _MAX and abs(size[0] - size[1]) <= _TOL for size in dimensions)


def _trimmed_parts(plane_face, cone_face):
    copies = tuple(BRepBuilderAPI_Copy(f.wrapped, True, False) for f in (plane_face, cone_face))
    if not all(copy.IsDone() for copy in copies):
        raise ValueError('Could not isolate the two trimmed open-conic supports.')
    operation = BRepAlgoAPI_Section(*(copy.Shape() for copy in copies), False)
    operation.SetNonDestructive(True)
    operation.Approximation(False)
    operation.Build()
    if not operation.IsDone() or operation.Shape().IsNull():
        raise ValueError('Could not construct the exact trimmed open-conic section.')
    result = cad.Compound(operation.Shape())
    edges = tuple(result.edges())
    if not 1 <= len(edges) <= _LIMIT:
        raise ValueError('The selected trims have no supported finite open conic.')
    if any(all(vertex.distance_to(edge) > _TOL for edge in edges) for vertex in result.vertices()):
        raise ValueError('The selected trims include an isolated open-conic contact.')
    return edges


def _certified_part(edge, kind, roots, construct, faces, apex):
    expected_kind = cad.GeomType[kind.upper()]
    if (edge.geom_type != expected_kind or edge.is_closed or not edge.is_valid or not _TOL < edge.length <= _MAX
            or BRep_Tool.Tolerance_s(edge.wrapped) > _TOL):
        raise ValueError('The section did not retain a finite exact native open conic.')
    adaptor = BRepAdaptor_Curve(edge.wrapped)
    actual = adaptor.Parabola() if kind == 'parabola' else adaptor.Hyperbola()
    matches = [index for index, exact in enumerate(roots) if _same_native_conic(actual, exact, kind)]
    if len(matches) != 1:
        raise ValueError('The clipped edge does not match one certified analytic open conic.')
    root, = matches
    exact = roots[root]
    ends = [edge.position_at(t) for t in (0., 1.)]
    stations = [ElCLib.Parameter_s(exact, point.to_pnt()) for point in ends]
    lo, hi = sorted(stations)
    if not all(math.isfinite(value) and abs(value) <= _MAX for value in (lo, hi)) or hi-lo <= 1.e-10:
        raise ValueError('The native open conic has an invalid trimmed interval.')
    candidate = make_curve_edge(construct(exact), lo, hi)
    if (not candidate.is_valid or not math.isclose(candidate.length, edge.length, abs_tol=_TOL, rel_tol=1.e-8)
            or any((candidate.position_at(i)-point).length > _TOL
                   for i, point in enumerate(ends if stations[0] < stations[1] else reversed(ends)))
            or candidate.distance_to(cad.Vertex(*apex)) <= _TOL
            or not _interior_on_both(faces, candidate, _TOL)):
        raise ValueError('The certified open conic leaves its finite trims or reaches a tangency.')
    for fraction in (.23, .53, .79):
        point = candidate.position_at(fraction)
        if faces[0].normal_at(point).cross(faces[1].normal_at(point)).length <= 1.e-6:
            raise ValueError('The certified open conic leaves its finite trims or reaches a tangency.')
    return root, lo, hi, candidate


def exact_open_cone_sections(first, second):
    if (any(not isinstance(face, cad.Face) or not face.is_valid or len(face.edges()) > 96
            for face in (first, second)) or {first.geom_type, second.geom_type} != {cad.GeomType.CONE, cad.GeomType.PLANE}):
        raise ValueError(_BAD_SUPPORT)
    plane_face, cone_face = (first, second) if first.geom_type == cad.GeomType.PLANE else (second, first)
    support = support_of(cone_face)
    if min(support.radius(support.start), support.radius(support.end)) <= 10.*_TOL:
        raise ValueError(_BAD_SUPPORT)
    for face in (plane_face, cone_face):
        bounds = face.bounding_box(optimal=True)
        if not all(math.isfinite(x) and abs(x) <= _MAX for x in (*bounds.min, *bounds.max)):
            raise ValueError(_BAD_SUPPORT)
    plane = BRepAdaptor_Surface(plane_face.wrapped).Plane()
    cone = BRepAdaptor_Surface(cone_face.wrapped).Cone()
    apex = cad.Vector(cone.Apex().Coord())
    kind, roots, construct = _analytic_roots(plane, cone)
    parts = sorted((_certified_part(edge, kind, roots, construct, (plane_face, cone_face), apex)
                    for edge in _trimmed_parts(plane_face, cone_face)), key=lambda row: row[:3])
    if len({root for root, _, _, _ in parts}) != 1:
        raise ValueError('The finite cone section must stay on one open conic branch.')
    if any(a[2] > b[1] + 1.e-9 for a, b in zip(parts, parts[1:])):
        raise ValueError('The finite open conic has overlapping trim intervals.')
    return tuple(OpenConicArc(kind, i, edge) for i, (_, _, _, edge) in enumerate(parts, 1))
