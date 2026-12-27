"""Witness stable names for two generic LINE branches on parallel cylinders."""
from dataclasses import dataclass

import build123d as cad

from UI.model.exact_cylinder_rail_section import exact_cylinder_rails
from UI.model.sketch_links import LinkedSketchGeometry


TRACKED_GENERIC_CYLINDER_RAILS = 'section_face_pair_tracked_cylinder_rails'
TRACKED_GENERIC_CYLINDER_RAILS_ARCHIVE = 763
TOPOLOGY = [{'closed': False, 'types': ['LINE']}, {'closed': False, 'types': ['LINE']}]
_TOLERANCE = 2.e-6
_SIDES = {'negative', 'positive'}
_ALLOWED = {f'{side}:{orientation}' for side in _SIDES for orientation in ('forward', 'reverse')}
_MISMATCH = 'The crossing no longer matches both identified cylindrical rails.'


@dataclass(frozen=True)
class _Match:
    edge: cad.Edge
    side: str
    forward: bool

    @property
    def role(self):
        return f"{self.side}:{'forward' if self.forward else 'reverse'}"

    def oriented(self, role):
        return self.edge if self.role == role else self.edge.reversed()


def valid_tracked_rail_order(roles):
    return (isinstance(roles, list) and len(roles) == 2
            and all(isinstance(role, str) and role in _ALLOWED for role in roles)
            and {role.partition(':')[0] for role in roles} == _SIDES)


def _ends(edge):
    return tuple(edge.position_at(t) for t in (0., 1.))


def _coincident(first, second):
    return all((a - b).length <= _TOLERANCE for a, b in zip(first, second, strict=True))


def _matching_rails(generic, first, second):
    if (len(generic.edges) != 2 or generic.points or not generic.spatial
            or any(edge.geom_type != cad.GeomType.LINE or not edge.is_valid or edge.is_closed
                   for _, edge in generic.edges)):
        raise ValueError(_MISMATCH)
    witness = exact_cylinder_rails(first, second)
    if len(witness) != 2 or {rail.side for rail in witness} != _SIDES:
        raise ValueError(_MISMATCH)
    matches = []
    for _, edge in generic.edges:
        ends = _ends(edge)
        hits = []
        for rail in witness:
            truth = _ends(rail.edge)
            if _coincident(ends, truth):
                hits.append(_Match(edge, rail.side, True))
            if _coincident(ends, truth[::-1]):
                hits.append(_Match(edge, rail.side, False))
        if len(hits) != 1:
            raise ValueError(_MISMATCH)
        matches.append(hits[0])
    if {match.side for match in matches} != _SIDES:
        raise ValueError(_MISMATCH)
    return matches


def tracked_generic_rail_geometry(generic, first, second, *, roles=None):
    """Match native identities and orient each unchanged numbered generic edge."""
    matches = _matching_rails(generic, first, second)
    if roles is None:
        return [match.role for match in matches], generic
    if not valid_tracked_rail_order(roles):
        raise ValueError('The tracked cylinder intersection needs two distinct directed rail identities.')
    by_side = {match.side: match for match in matches}
    edges = tuple((name, by_side[role.partition(':')[0]].oriented(role))
                  for (name, _), role in zip(generic.edges, roles, strict=True))
    return list(roles), LinkedSketchGeometry(edges, (), spatial=True)
