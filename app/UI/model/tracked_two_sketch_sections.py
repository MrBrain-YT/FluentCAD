"""Finite cross-sketch section branches identified by authored endpoint ownership."""
from dataclasses import dataclass

import build123d as cad

from UI.model.sketch_intersection_groups import MAX_SECTION_EDGES, _ordered_chains
from UI.model.sketch_surface_intersections import _source_frame, intersect_two_sketch_curves


# The kernel's fitted freeform intersection gets a bounded independent
# witness, not a claim that its fitted edge is an exact analytic section.
TRACKED_TWO_SKETCH_SECTION = 'curtain_sketch_tracked_boundaries'
TRACKED_TWO_SKETCH_SECTION_ARCHIVE = 794
_WITNESS_TOL = 1.e-5
_ROLES = ('first-start', 'first-end', 'second-start', 'second-end')
_ORDER = {role: index for index, role in enumerate(_ROLES)}


@dataclass(frozen=True)
class TrackedSketchSectionBranch:
    endpoints: tuple[str, str]
    edges: tuple[cad.Edge, ...]

    @property
    def role(self):
        return '>'.join(self.endpoints)


def _project(point, frame):
    return point-frame.z_dir*((point-frame.origin).dot(frame.z_dir))


def _witness(point, supports, frames):
    feet = tuple(_project(point, frame) for frame in frames)
    if any(cad.Vertex(*foot).distance_to(edge) > _WITNESS_TOL
           for foot, edge in zip(feet, supports, strict=True)):
        raise ValueError('A section edge does not stay on both finite source sketches.')
    return feet


def _owner(point, supports, frames):
    feet = _witness(point, supports, frames)
    owners = []
    for i,(foot,edge) in enumerate(zip(feet,supports,strict=True)):
        if edge.is_closed:
            continue
        for j,t in enumerate((0.,1.)):
            if (foot-edge.position_at(t)).length <= _WITNESS_TOL:
                owners.append(_ROLES[2*i+j])
    if len(owners) != 1:
        raise ValueError('A section endpoint does not have one unique authored sketch boundary.')
    return owners[0]


def ordered_two_sketch_sections(first, first_normal, second, second_normal, *, sections=None):
    """Order only verified open chains by their source boundary pair, not the receiver plane."""
    supports=(first,second)
    frames=(_source_frame(first,first_normal),_source_frame(second,second_normal))
    if frames[0].z_dir.cross(frames[1].z_dir).length <= .01:
        raise ValueError('The source sketch planes must be nonparallel for tracked sections.')
    if sections is None:
        sections = intersect_two_sketch_curves(first,first_normal,second,second_normal,all_pieces=True)
    pieces=tuple(sections)
    if not 1 <= len(pieces) <= MAX_SECTION_EDGES:
        raise ValueError('Tracked sketch sections need a small finite set of native edges.')
    raw,_,_=_ordered_chains(pieces,frames[0],allow_nested_loops=False,canonical_plane_order=False)
    branches={}
    for closed,items in raw:
        if closed:
            raise ValueError('Only finite open section branches have tracked sketch boundaries.')
        start=_owner(items[0].position_at(0.),supports,frames)
        end=_owner(items[-1].position_at(1.),supports,frames)
        if start == end:
            raise ValueError('The section returns to the same authored boundary and lacks a directed pair.')
        if _ORDER[start] > _ORDER[end]:
            start,end=end,start
            items=tuple(edge.reversed() for edge in reversed(items))
        endpoints=(start,end)
        if endpoints in branches:
            raise ValueError('Two section branches have the same authored boundary pair.')
        for edge in items:
            for t in (.13,.35,.57,.83):
                _witness(edge.position_at(t),supports,frames)
        branches[endpoints]=TrackedSketchSectionBranch(endpoints,items)
    return tuple(branches[k] for k in sorted(branches,key=lambda k: tuple(_ORDER[v] for v in k)))


def valid_tracked_two_sketch_roles(roles, topology):
    if not isinstance(roles, list) or not 1 <= len(roles) == len(topology) <= MAX_SECTION_EDGES:
        return False
    keys = []
    for role, branch in zip(roles, topology, strict=True):
        if not isinstance(role, str) or branch['closed']:
            return False
        pair = role.split('>')
        if len(pair) != 2 or any(value not in _ORDER for value in pair):
            return False
        a,b = (_ORDER[value] for value in pair)
        if a >= b:
            return False
        keys.append((a,b))
    return keys == sorted(set(keys))
