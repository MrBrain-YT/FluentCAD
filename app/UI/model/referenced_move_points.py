"""Reviewed point anchors for Move: exact native centers, endpoints, and datums."""

import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.user_coordinate_system import USER_FRAME

MODEL_ANCHOR_KINDS = ('vertex', 'midpoint', 'rim_center')
FIXED_ANCHOR_KINDS = ('origin', 'datum_point', 'frame_origin')
_MODEL_TYPES = {'vertex': 'vertex', 'midpoint': 'edge', 'rim_center': 'edge'}


def anchor_dependency(anchor, *, fixed):
    """Validate the record and expose only a genuine earlier datum dependency."""
    if not isinstance(anchor, dict):
        raise ValueError('Select an exact Move point.')
    kind = anchor.get('kind')
    if kind in MODEL_ANCHOR_KINDS and set(anchor) == {'kind', 'reference'}:
        reference = anchor['reference']
        if (isinstance(reference, dict) and reference.get('kind') == _MODEL_TYPES[kind]
                and reference.get('body_frame') is True and reference.get('version') == 3
                and isinstance(reference.get('body_id'), str) and reference['body_id']):
            return set()
    if fixed and kind == 'origin' and set(anchor) == {'kind'}:
        return set()
    if fixed and kind in ('datum_point', 'frame_origin') and set(anchor) == {'kind', 'source'}:
        source = anchor['source']
        if isinstance(source, str) and 0 < len(source) <= 256:
            return {source}
    raise ValueError('Select a named body point or an earlier construction point.' if fixed else
                     'Select an exact point on a named moving body.')


def _points_for(shape, kind):
    return shape.vertices() if kind == 'vertex' else shape.edges()


def local_move_point(shape, kind, index):
    items = _points_for(shape, kind)
    if type(index) is not int or not 0 <= index < len(items):
        raise ValueError('Select an exact Move point.')
    item = items[index]
    owners = tuple(i for i, body in enumerate(shape.solids())
                   if any(candidate.is_same(item) for candidate in _points_for(body, kind)))
    if len(owners) != 1:
        raise ValueError('The selected Move point has ambiguous body ownership.')
    if kind == 'vertex':
        center = item.center()
    elif kind == 'midpoint':
        if item.geom_type != cad.GeomType.LINE or not math.isfinite(item.length) or item.length <= 1.e-8:
            raise ValueError('Select a finite straight edge for its midpoint.')
        center = (item.position_at(0.) + item.position_at(1.)) * .5
    elif kind == 'rim_center':
        if item.geom_type != cad.GeomType.CIRCLE or not item.is_closed:
            raise ValueError('Select a complete circular rim for its center.')
        circle = BRepAdaptor_Curve(item.wrapped).Circle()
        if not math.isfinite(circle.Radius()) or circle.Radius() <= 1.e-8:
            raise ValueError('Select a complete circular rim for its center.')
        center = cad.Vector(*circle.Location().Coord())
    else:
        raise ValueError('Select an exact Move point.')
    if not all(math.isfinite(value) for value in center):
        raise ValueError('The selected Move point has nonfinite coordinates.')
    return center, owners[0]


def serialize_move_point(shape, source, names, kind, index):
    local_move_point(shape, kind, index)
    geometry_type = _MODEL_TYPES[kind]
    reference = make_reference(source, shape, geometry_type, index, names, body_frame=True)
    reference['track_survivors'] = False
    anchor = {'kind': kind, 'reference': reference}
    anchor_dependency(anchor, fixed=False)
    return anchor


def resolve_move_point(anchor, shape, source, names, results, steps, *, fixed=False):
    anchor_dependency(anchor, fixed=fixed)
    kind = anchor['kind']
    if kind in MODEL_ANCHOR_KINDS:
        ref = anchor['reference']
        if ref.get('feature_id') != source:
            raise ValueError('Select Move points from the current input model.')
        index = resolve_reference(ref, shape, source, body_names=names)
        return local_move_point(shape, kind, index)
    if kind == 'origin':
        return cad.Vector(0, 0, 0), None
    source = anchor['source']
    result = results.get(source)
    if kind == 'datum_point' and isinstance(result, cad.Vector) and any(
            step.id == source and step.kind == 'datum_point' for step in steps):
        return result, None
    if kind == 'frame_origin' and isinstance(result, cad.Plane) and any(
            step.id == source and step.kind == 'datum_plane' and step.parameters.get('method') == USER_FRAME
            for step in steps):
        return result.origin, None
    raise ValueError('The destination construction point is unavailable.')


def point_pair_translation(origin, destination, shape, source, names, indices, results, steps, *, copying):
    point, source_body = resolve_move_point(origin, shape, source, names, results, steps)
    target, target_body = resolve_move_point(destination, shape, source, names, results, steps, fixed=True)
    if source_body not in indices:
        raise ValueError('Pick a source point on a selected body.')
    if target_body in indices and not copying:
        raise ValueError('Pick a destination on a stationary body, or choose Create Copy.')
    delta = target - point
    return tuple(value if abs(value) > 1.e-8 else 0. for value in delta)
