"""Directed, strictly body-local endpoint witnesses for projected B-rep trim blends."""
from dataclasses import replace

import numpy as np

from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.sketch_exact_orthographic import EXACT_ORTHOGRAPHIC_CONIC
from UI.model.sketch_spline_orthographic import EXACT_ORTHOGRAPHIC_PERIODIC_SPAN, EXACT_ORTHOGRAPHIC_SPLINE
from UI.model.sketch_projected_endpoints import oriented_edge_endpoints


BREP_BLEND_ENDS = 'brep_blend_ends'
BREP_BLEND_ENDS_ARCHIVE = 680
STALE = 'The projected edge no longer has the two original identifiable model vertices.'


def permits_brep_blend_ends(link):
    return (link.get('operation') == 'project' and link.get('kind') == 'edge'
            and sum(link.get(mode) is True for mode in (
                EXACT_ORTHOGRAPHIC_CONIC, EXACT_ORTHOGRAPHIC_SPLINE, EXACT_ORTHOGRAPHIC_PERIODIC_SPAN)) == 1)


def validate_brep_blend_ends(link):
    ends = link.get(BREP_BLEND_ENDS)
    edge_reference = link.get('reference')
    if (not permits_brep_blend_ends(link)
            or not isinstance(edge_reference, dict) or edge_reference.get('version') != 3
            or not isinstance(edge_reference.get('body_id'), str)
            or edge_reference.get('body_frame') is not True or edge_reference.get('track_survivors') is not False
            or not isinstance(ends, list) or len(ends) != 2 or ends[0] == ends[1]):
        raise ValueError('Invalid projected B-rep Blend endpoint recipe.')
    for reference in ends:
        if (not isinstance(reference, dict) or reference.get('version') != 3
                or reference.get('feature_id') != link['source_id'] or reference.get('kind') != 'vertex'
                or reference.get('body_id') != edge_reference['body_id']
                or reference.get('body_frame') is not True or reference.get('track_survivors') is not False
                or not isinstance(reference.get('local'), dict)
                or reference['local'].get('feature_id') != link['source_id']
                or reference['local'].get('kind') != 'vertex' or reference['local'].get('version') != 2):
            raise ValueError('Invalid projected B-rep Blend endpoint recipe.')


def _exact_shared_indices(shape, edge):
    vertices = shape.vertices()
    native = edge.vertices()
    if edge.is_closed or len(native) != 2 or native[0].is_same(native[1]):
        raise ValueError(STALE)
    indices = []
    for endpoint in native:
        matches = [i for i, vertex in enumerate(vertices) if vertex.is_same(endpoint)]
        if len(matches) != 1:
            raise ValueError(STALE)
        indices.append(matches[0])
    return vertices, tuple(indices)


def make_brep_blend_ends(link, shape, index, body_names):
    edge = shape.edges()[index]
    vertices, indices = _exact_shared_indices(shape, edge)
    # Locate the authored directed order while holding exact native topology.
    # After construction, only the saved vertex IDs, not this geometric order,
    # are used to find each end.
    endpoints = [np.asarray(tuple(edge.position_at(t))) for t in (0., 1.)]
    ordered = []
    for endpoint in endpoints:
        matches = [i for i in indices if np.linalg.norm(np.asarray(tuple(vertices[i].center()))-endpoint) <= 1.e-7]
        if len(matches) != 1 or matches[0] in ordered:
            raise ValueError(STALE)
        ordered.append(matches[0])
    ends = []
    for i in ordered:
        reference = make_reference(link['source_id'], shape, 'vertex', i, body_names, body_frame=True)
        reference['track_survivors'] = False
        if resolve_reference(reference, shape, link['source_id'], tolerance=1.e-6, body_names=body_names) != i:
            raise ValueError(STALE)
        ends.append(reference)
    validate_brep_blend_ends({**link, BREP_BLEND_ENDS: ends})
    return ends


def with_brep_blend_ends(geometry, link, shape, body_names, plane, edge_index=None):
    if BREP_BLEND_ENDS not in link:
        return geometry
    validate_brep_blend_ends(link)
    if geometry.spatial or geometry.points or len(geometry.edges) != 1:
        raise ValueError(STALE)
    try:
        index = (resolve_reference(link['reference'], shape, link['source_id'], body_names=body_names)
                 if edge_index is None else edge_index)
        vertices, eligible = _exact_shared_indices(shape, shape.edges()[index])
        ordered = tuple(resolve_reference(reference, shape, link['source_id'], tolerance=1.e-6,
                                          body_names=body_names) for reference in link[BREP_BLEND_ENDS])
        if set(eligible) != set(ordered):
            raise ValueError(STALE)
        anchors = []
        for i in ordered:
            local = plane.to_local_coords(vertices[i].center())
            anchors.append(tuple(plane.from_local_coords((local.X, local.Y, 0.))))
        name, result = geometry.edges[0]
        oriented_edge_endpoints(result, anchors)
    except ValueError as exc:
        raise ValueError(STALE) from exc
    return replace(geometry, endpoint_anchors=((name, tuple(anchors)),))
