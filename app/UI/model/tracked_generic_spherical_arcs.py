"""Directed identities for independently witnessed generic sphere/plane arcs."""
from dataclasses import dataclass
import math
import re

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.exact_sphere_plane_section import exact_sphere_plane_arcs
from UI.model.exact_split_circle import SPLIT_ARC_LIMIT
from UI.model.sketch_links import LinkedSketchGeometry

TRACKED_GENERIC_SPHERICAL_ARCS = 'section_face_pair_tracked_spherical_arcs'
TRACKED_GENERIC_SPHERICAL_ARCS_ARCHIVE = 768
SPHERICAL_ARC_MISMATCH = 'The crossing no longer matches the original directed spherical arcs.'
_TOKEN = re.compile(r'(sphere-plane-sector-[1-8]:1)\|(forward|reverse)')
_TOLERANCE = 2.e-6
_SAMPLES = (0., .19, .5, .81, 1.)


def tracked_spherical_topology(count):
    return [{'closed': False, 'types': ['CIRCLE']} for _ in range(count)]


def valid_tracked_spherical_order(roles, topology=None):
    if not isinstance(roles, list) or not 2 <= len(roles) <= SPLIT_ARC_LIMIT:
        return False
    matches = [_TOKEN.fullmatch(value) if isinstance(value, str) else None for value in roles]
    return (all(matches) and len({match[1] for match in matches}) == len(matches)
            and (topology is None or topology == tracked_spherical_topology(len(roles))))


@dataclass(frozen=True)
class _Match:
    edge: cad.Edge
    sector: str
    direction: str

    @property
    def role(self):
        return f'{self.sector}|{self.direction}'


def same_native_arc_circle(first, second, *, tolerance=_TOLERANCE):
    a, b = (BRepAdaptor_Curve(edge.wrapped).Circle() for edge in (first, second))
    return (abs(a.Radius()-b.Radius()) <= tolerance
            and a.Location().Distance(b.Location()) <= tolerance
            and abs(abs(a.Axis().Direction().Dot(b.Axis().Direction()))-1.) <= 1.e-10)


def _support_matches(first, second):
    return (same_native_arc_circle(first, second)
            and math.isclose(first.length, second.length, rel_tol=1.e-10, abs_tol=_TOLERANCE))


def _match_arcs(pieces, first, second):
    if (not 2 <= len(pieces) <= SPLIT_ARC_LIMIT or any(
            edge.geom_type != cad.GeomType.CIRCLE or not edge.is_valid or edge.is_closed for edge in pieces)):
        raise ValueError(SPHERICAL_ARC_MISMATCH)
    witness = exact_sphere_plane_arcs(first, second)
    if len(witness) != len(pieces):
        raise ValueError(SPHERICAL_ARC_MISMATCH)
    matches = []
    for edge in pieces:
        positions = tuple(edge.position_at(t) for t in _SAMPLES)
        candidates = []
        for arc in witness:
            if not _support_matches(edge, arc.edge):
                continue
            for key, stations in (('forward', _SAMPLES), ('reverse', _SAMPLES[::-1])):
                if all((actual-arc.edge.position_at(t)).length <= _TOLERANCE
                       for actual, t in zip(positions, stations, strict=True)):
                    candidates.append(_Match(edge, arc.role, key))
        if len(candidates) != 1:
            raise ValueError(SPHERICAL_ARC_MISMATCH)
        matches.append(candidates[0])
    if len({match.sector for match in matches}) != len(witness):
        raise ValueError(SPHERICAL_ARC_MISMATCH)
    return matches


def tracked_spherical_arc_geometry(identifier, pieces, first, second, *, roles=None, canonical=False):
    """Use the original OCC edges; the analytic result supplies identity only."""
    matches = _match_arcs(tuple(pieces), first, second)
    if roles is None:
        if canonical:
            matches.sort(key=lambda match: match.sector)
        roles = [match.role for match in matches]
        edges = [match.edge for match in matches]
    else:
        if not valid_tracked_spherical_order(roles) or len(roles) != len(matches):
            raise ValueError(SPHERICAL_ARC_MISMATCH)
        by_sector = {match.sector: match for match in matches}
        if set(by_sector) != {role.partition('|')[0] for role in roles}:
            raise ValueError(SPHERICAL_ARC_MISMATCH)
        edges = []
        for role in roles:
            match = by_sector[role.partition('|')[0]]
            edges.append(match.edge if match.role == role else match.edge.reversed())
    named = tuple((f'{identifier}:section:{index}:1', edge) for index, edge in enumerate(edges, 1))
    return roles, LinkedSketchGeometry(named, (), spatial=True)
