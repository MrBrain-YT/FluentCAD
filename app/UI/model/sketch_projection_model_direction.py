"""Topology witnesses for Along Vector taken from a native model feature."""
import math

import build123d as cad

from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.sketch_projection_support import (
    projection_support_faces, resolve_surface_support_reference, valid_surface_support_reference,
)


MAX_DIRECTION_OPTIONS = 256


def model_direction_choices(shape):
    faces = projection_support_faces(shape)
    if not faces:
        return ()
    choices = [('model_face', i) for i, face in enumerate(faces) if face.geom_type == cad.GeomType.PLANE]
    if callable(getattr(shape, 'solids', None)) and shape.solids():
        choices.extend(('model_edge', i) for i, edge in enumerate(shape.edges())
                       if edge.geom_type == cad.GeomType.LINE and edge.length > 1.e-7)
    return tuple(choices) if len(choices) <= MAX_DIRECTION_OPTIONS else ()


def _validate_body_witness(ref, feature_id, kind, geometry):
    local = ref.get('local')
    if (ref.get('version') != 3 or ref.get('feature_id') != feature_id or ref.get('kind') != kind
            or ref.get('body_frame') is not True or ref.get('track_survivors') is not False
            or not isinstance(ref.get('body_id'), str) or not ref['body_id']
            or not isinstance(local, dict) or local.get('version') != 2 or local.get('kind') != kind
            or local.get('feature_id') != feature_id or local.get('geometry') != geometry):
        raise ValueError('The model direction requires a stable body-local reference.')


def _unit_values(values):
    if (not isinstance(values, list) or len(values) != 3
            or any(type(value) not in (float, int) or not math.isfinite(value) for value in values)):
        raise ValueError('Invalid direction orientation in the model feature.')
    length = math.hypot(*values)
    if abs(length - 1.) > 1.e-6:
        raise ValueError('Invalid direction orientation in the model feature.')
    return cad.Vector(*values)


def validate_model_direction(model, feature_id):
    if not isinstance(model, dict) or set(model) not in ({'reference'}, {'reference', 'orientation'}):
        raise ValueError('Invalid model direction reference.')
    ref = model['reference']
    if not isinstance(ref, dict):
        raise ValueError('Invalid model direction reference.')
    if valid_surface_support_reference(ref):
        if ref['feature_id'] != feature_id or ref['geometry'] != 'PLANE' or 'orientation' in model:
            raise ValueError('Only a native planar face can supply its surface normal.')
        return
    kind = ref.get('kind')
    if kind not in ('face', 'edge'):
        raise ValueError('Select a straight model edge or a planar model face.')
    if 'orientation' not in model:
        raise ValueError('The model reference has no saved direction orientation.')
    _validate_body_witness(ref, feature_id, kind, 'PLANE' if kind == 'face' else 'LINE')
    _unit_values(model['orientation'])


def _body_location(ref, shape, names):
    if not isinstance(names, (list, tuple)) or names.count(ref['body_id']) != 1:
        raise ValueError('The owning body of the projection direction is unavailable.')
    solids = tuple(shape.solids())
    index = names.index(ref['body_id'])
    if index >= len(solids):
        raise ValueError('The owning body of the projection direction is unavailable.')
    return solids[index].location


def _rotate_vector(vector, location):
    return (cad.Vertex(*vector).moved(location).center() - cad.Vertex(0., 0., 0.).moved(location).center()).normalized()


def _edge_vector(edge):
    if edge.geom_type != cad.GeomType.LINE or edge.length <= 1.e-7:
        raise ValueError('The original model direction edge must remain straight.')
    return (edge.position_at(1.) - edge.position_at(0.)).normalized()


def _face_vector(face):
    if face.geom_type != cad.GeomType.PLANE:
        raise ValueError('Only a native planar face can supply its surface normal.')
    return face.normal_at().normalized()


def make_model_direction(feature_id, shape, names, choice):
    from UI.model.project_to_surface import _pin_projection_face

    kind, index = choice
    if type(index) is not int or index < 0:
        raise ValueError('Choose a native face or edge on the earlier model feature.')
    if kind == 'model_face':
        faces = projection_support_faces(shape)
        if index >= len(faces):
            raise ValueError('Choose a native face or edge on the earlier model feature.')
        direction = _face_vector(faces[index])
        ref = _pin_projection_face(feature_id, shape, names, index)
        if valid_surface_support_reference(ref):
            result = {'reference': ref}
            validate_model_direction(result, feature_id)
            return result
    elif kind == 'model_edge' and callable(getattr(shape, 'solids', None)) and shape.solids():
        edges = tuple(shape.edges())
        if index >= len(edges):
            raise ValueError('Choose a native face or edge on the earlier model feature.')
        direction = _edge_vector(edges[index])
        ref = make_reference(feature_id, shape, 'edge', index, names, body_frame=True)
        ref['track_survivors'] = False
    else:
        raise ValueError('Select a straight model edge or a planar model face.')
    location = _body_location(ref, shape, names) if ref.get('version') == 3 else None
    if location is None:
        raise ValueError('The model direction requires a stable body-local reference.')
    model = {'reference': ref, 'orientation': list(_rotate_vector(direction, location.inverse()))}
    validate_model_direction(model, feature_id)
    return model


def resolve_model_direction(model, feature_id, shape, names):
    validate_model_direction(model, feature_id)
    ref = model['reference']
    if valid_surface_support_reference(ref):
        support, _ = resolve_surface_support_reference(ref, shape)
        return _face_vector(support), support
    if not callable(getattr(shape, 'solids', None)) or not shape.solids():
        raise ValueError('The owning body of the projection direction is unavailable.')
    index = resolve_reference(ref, shape, feature_id, tolerance=1.e-6, body_names=names)
    kind = ref['kind']
    geometry = (tuple(shape.faces()) if kind == 'face' else tuple(shape.edges()))[index]
    actual = _face_vector(geometry) if kind == 'face' else _edge_vector(geometry)
    expected = _rotate_vector(_unit_values(model['orientation']), _body_location(ref, shape, names))
    dot = actual.dot(expected)
    if abs(dot) < 1. - 1.e-5:
        raise ValueError('The model direction orientation became ambiguous.')
    return (actual if dot >= 0 else -actual), geometry
