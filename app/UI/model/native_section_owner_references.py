"""Reusable exact body-local witnesses for section endpoint donor edges."""
from dataclasses import dataclass
from math import isfinite
from numbers import Real

import build123d as cad

from UI.model.geometry_references import make_reference, resolve_reference

_TOL = 1.e-6


def reference_kind(ref):
    if not isinstance(ref, dict):
        return None
    local = ref.get('local', ref)
    return local.get('geometry') if isinstance(local, dict) else None


def finite_point(value):
    return (isinstance(value, list) and len(value) == 3
            and all(isinstance(n, Real) and not isinstance(n, bool) and isfinite(n) and abs(n) <= 1.e6
                    for n in value))


def donor_index(reference, shape, names, *, lookup=None):
    return resolve_reference(reference, shape, reference['feature_id'], tolerance=_TOL, body_names=names, _lookup=lookup)


def pin_edge(edge, owner, shape, names, *, lookup=None):
    matches = [index for index, candidate in enumerate(shape.edges() if lookup is None else lookup.entities('edge')) if candidate.is_same(edge)]
    if len(matches) != 1:
        raise ValueError('An endpoint donor is not a unique edge on the named solid.')
    reference = make_reference(owner['feature_id'], shape, 'edge', matches[0], names,
                               body_frame=True, tolerance=_TOL, _lookup=lookup)
    reference['track_survivors'] = False
    if donor_index(reference, shape, names, lookup=lookup) != matches[0]:
        raise ValueError('An endpoint donor could not be pinned exactly.')
    return reference


@dataclass(frozen=True)
class SectionEndpointWitness:
    edge: cad.Edge
    endpoint: cad.Vector


def live_witness_face(graph, owner):
    feature = owner['feature_id']
    shape, names = graph.results.get(feature), graph.body_names.get(feature)
    if shape is None or names is None:
        raise ValueError('The original section body is no longer available.')
    index = resolve_reference({**owner, 'track_survivors': False}, shape, feature,
                              tolerance=_TOL, body_names=names)
    face = shape.faces()[index]
    if face.geom_type.name != reference_kind(owner):
        raise ValueError('The section witness requires the original native support face.')
    return shape, names, tuple(face.edges())


def prove_native_endpoint(edge, face_edges, endpoint):
    if (not all(isfinite(x) for x in endpoint)
            or len(edge.vertices()) != 2 or any((v.center()-endpoint).length <= 4.*_TOL for v in edge.vertices())):
        raise ValueError('The displayed endpoint is not in the interior of its original donor.')
    vertex = cad.Vertex(*endpoint)
    close = [item for item in face_edges if item.distance_to(vertex) <= 2.*_TOL]
    if len(close) != 1 or not close[0].is_same(edge):
        raise ValueError('The displayed endpoint does not match its verified native section edge.')
    return SectionEndpointWitness(edge, endpoint)
