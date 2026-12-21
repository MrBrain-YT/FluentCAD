"""Associative concentric enlargement of complete circular openings."""
import math

import build123d as cad

from UI.model.geometry_references import make_reference
from UI.model.hole_position_refs import is_circular_hole_edge, resolve_hole_reference


HOLE_RIMS = 'hole_rims'
HOLE_RIMS_ARCHIVE = 271
MAX_HOLE_RIMS = 32


def hole_rim_record_present(parameters):
    if HOLE_RIMS not in parameters:
        return False
    records = parameters[HOLE_RIMS]
    if (not isinstance(records, list) or not 1 <= len(records) <= MAX_HOLE_RIMS
            or any(not isinstance(ref, dict) or ref.get('kind') != 'edge' for ref in records)):
        raise ValueError('Save between one and 32 circular opening references.')
    return True


def inner_circular_rims(face):
    if face.geom_type != cad.GeomType.PLANE:
        return ()
    return tuple(edges[0] for wire in face.inner_wires()
                 if len(edges := wire.edges()) == 1 and is_circular_hole_edge(edges[0]) and edges[0].is_closed)


def hole_rim_anchors(face, edges):
    if not 1 <= len(edges) <= MAX_HOLE_RIMS:
        raise ValueError('Select between one and 32 circular openings.')
    rims = inner_circular_rims(face)
    anchors = []
    for edge in edges:
        if not any(edge.is_same(rim) for rim in rims):
            raise ValueError('Select a complete inner circular opening of the placement face.')
        radius, center = edge.radius, edge.arc_center
        if not math.isfinite(radius) or radius <= 1.e-5 or any(
                (center - previous).length <= 1.e-6 for previous, _ in anchors):
            raise ValueError('Select distinct circular openings with valid radii.')
        anchors.append((center, radius))
    return tuple(anchors)


def rim_edges_by_index(shape, indices):
    edges = shape.edges()
    if any(type(i) is not int or not 0 <= i < len(edges) for i in indices):
        raise ValueError('A selected circular opening is unavailable.')
    return tuple(edges[i] for i in indices)


def make_hole_rim_references(shape, source_id, names, indices, face):
    hole_rim_anchors(face, rim_edges_by_index(shape, indices))
    return [make_reference(source_id, shape, 'edge', i, names, body_frame=True) for i in indices]


def resolve_hole_rim_edges(parameters, shape, source_id, names):
    if not hole_rim_record_present(parameters):
        return None
    indices = [resolve_hole_reference(ref, shape, source_id, names) for ref in parameters[HOLE_RIMS]]
    return rim_edges_by_index(shape, indices)
