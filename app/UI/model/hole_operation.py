"""Reviewed multi-body Hole scope and associative placement-plane references."""
import build123d as cad

from UI.model.operation_geometry import extrusion_target


HOLE_BODY_SCOPE = 'hole_body_scope'
HOLE_PLACEMENT = 'hole_placement'


def hole_target_indices(identity_list, body_names, shape, *, label='Hole'):
    if (not isinstance(identity_list, (tuple, list)) or not identity_list
            or len(identity_list) > 1024
            or any(not isinstance(identity, str) or not identity for identity in identity_list)
            or len(set(identity_list)) != len(identity_list)):
        raise ValueError(f'Select distinct bodies for this {label}.')
    names = tuple(body_names or ())
    if len(names) != len(shape.solids()):
        raise ValueError(f'The {label} bodies cannot be identified.')
    if any(names.count(identity) != 1 for identity in identity_list):
        raise ValueError(f'A reviewed {label} body is missing or ambiguous. Review the affected objects.')
    return tuple(names.index(identity) for identity in identity_list)


def hole_placement_plane(selection, results):
    if not isinstance(selection, dict):
        raise ValueError('Select a plane or sketch for Hole placement.')
    kind = selection.get('kind')
    if kind == 'sketch_plane' and set(selection) == {'kind', 'feature_id'}:
        sketch = results.get(selection['feature_id'])
        plane = getattr(sketch, 'plane', None)
        if isinstance(plane, cad.Plane):
            return plane
    if kind == 'plane' and set(selection) == {'kind', 'feature_id'}:
        return extrusion_target(selection, None, results=results)
    if kind == 'plane' and set(selection) == {'kind', 'origin', 'normal'}:
        return extrusion_target(selection, None)
    raise ValueError('The selected placement plane is missing or invalid.')
