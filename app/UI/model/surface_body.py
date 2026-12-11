"""Associative exact planar surface bodies, separate from B-rep solids."""

from dataclasses import dataclass
import math

import build123d as cad

from UI.model.geometry_references import make_reference, resolve_reference


SURFACE_KIND = 'offset_surface'
_MAX_OFFSET_MM = 1.e8


@dataclass(frozen=True)
class SurfaceBody:
    """A trimmed OCC face, intentionally not a solid result."""
    face: cad.Face


def planar_offset(face, distance):
    if (not isinstance(face, cad.Face) or face.geom_type != cad.GeomType.PLANE
            or not face.is_valid or face.area <= 0.):
        raise ValueError('Choose an unambiguous planar face.')
    if type(distance) not in (float, int) or not math.isfinite(distance) or abs(distance) > _MAX_OFFSET_MM:
        raise ValueError('The surface offset must be a finite distance within 100,000,000 mm.')
    # A planar offset is an exact translation of the complete face, including
    # all outer and inner wires. Never rebuild its boundary from triangulation.
    delta = face.normal_at() * distance
    return SurfaceBody(face.moved(cad.Pos(*tuple(delta))))


def planar_face_reference(graph, face_index):
    source_id = graph.latest_solid_id
    solid = graph.latest_solid
    if (solid is None or type(face_index) is not int or not 0 <= face_index < len(faces := solid.faces())
            or faces[face_index].geom_type != cad.GeomType.PLANE):
        raise ValueError('Choose a planar face of a parametric solid.')
    reference = make_reference(source_id, solid, 'face', face_index, graph.body_names.get(source_id),
                               body_frame=True)
    if reference.get('version') != 3:
        raise ValueError('The selected face does not have a unique body identity.')
    return source_id, reference


def rebuild_surface_body(source, source_id, parameters, names, number):
    if isinstance(source, SurfaceBody):
        if set(parameters) != {'distance'}:
            raise ValueError('Invalid source surface for the offset.')
        face = source.face
    else:
        reference = parameters.get('face')
        if (not hasattr(source, 'solids') or not source.solids() or set(parameters) != {'distance', 'face'}
                or not isinstance(reference, dict) or reference.get('kind') != 'face'
                or reference.get('version') != 3):
            raise ValueError('The offset needs a referenced planar face or surface body.')
        index = resolve_reference(reference, source, source_id, body_names=names)
        face = source.faces()[index]
    return planar_offset(face, number(parameters['distance']))


def same_solid_after_surface_edit(before, after):
    existing, candidate = before['features'], after['features']
    return (existing != candidate
            and all(before.get(field) == after.get(field) for field in
                    ('parameters', 'parameter_annotations', 'body_materials'))
            and [entry for entry in existing if entry['kind'] != SURFACE_KIND]
            == [entry for entry in candidate if entry['kind'] != SURFACE_KIND])


def has_surface_manifest(manifest):
    def has_surface(graph):
        return (isinstance(graph, dict) and isinstance(graph.get('features'), list)
                and any(isinstance(item, dict) and item.get('kind') == SURFACE_KIND
                        for item in graph['features']))

    draft, history, view = (manifest.get(key) for key in ('sketch_draft', 'graph_history', 'view'))
    return (has_surface(manifest.get('feature_graph'))
            or isinstance(draft, dict) and has_surface(draft.get('graph'))
            or isinstance(history, dict) and any(isinstance(history.get(key), list)
                  and any(has_surface(graph) for graph in history[key]) for key in ('undo', 'redo'))
            or isinstance(view, dict) and 'hidden_surface_bodies' in view)


def validate_hidden_surface_bodies(value):
    if not isinstance(value, list) or len(value) > 1024 or any(
            not isinstance(item, str) or not item.strip() or len(item) > 128 or not item.isprintable()
            for item in value):
        raise ValueError('Invalid surface body visibility list.')
    return sorted(set(value))
