"""Resolve the geometry selected for solid operation limits and axes."""
import build123d as cad

from UI.model.geometry_references import resolve_reference
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.transforms import body_index_for_face


def resolve_operation_geometry(selection, shape, feature_id, body_names):
    if shape is None:
        raise ValueError('The selected body is unavailable.')
    reference = selection.get('reference')
    kind = selection['kind']
    entity_kind = kind if kind in ('edge', 'vertex') else 'face'
    if feature_id is not None and (not isinstance(reference, dict) or reference.get('kind') != entity_kind):
        raise ValueError('The selected geometry needs a valid reference.')
    accessor = {'edge': 'edges', 'vertex': 'vertices', 'face': 'faces'}[entity_kind]
    entities = list(getattr(shape, accessor)())
    index = (resolve_reference(reference, shape, feature_id, body_names=body_names)
             if reference is not None else selection.get('index'))
    if type(index) is not int or not 0 <= index < len(entities):
        raise ValueError('The selected geometry is unavailable.')
    return index, entities[index]


def extrusion_target(selection, shape, feature_id=None, body_names=None, results=None, *, extend='to_target'):
    if not selection:
        raise ValueError('Select a target face, body or plane.')
    kind = selection['kind']
    if kind == 'plane':
        if 'feature_id' in selection:
            plane = (results or {}).get(selection['feature_id'])
            if not isinstance(plane, cad.Plane):
                raise ValueError('The target plane is unavailable.')
            return plane
        return cad.Plane(selection['origin'], z_dir=selection['normal'])
    if kind not in ('face', 'body'):
        raise ValueError('Select a target face, body or plane.')
    index, face = resolve_operation_geometry(selection, shape, feature_id, body_names)
    if kind == 'face' and face.geom_type == cad.GeomType.PLANE and extend != 'adjacent_faces':
        return face
    owner = body_index_for_face(shape, index)
    if owner is None:
        raise ValueError('Could not identify the target body.')
    body = list(shape.solids())[owner]
    return body if kind == 'body' else (body, face)


def revolution_limit(selection, shape, feature_id=None, body_names=None, results=None):
    if selection.get('kind') in ('surface','surface_shell'):
        from UI.model.revolve_surface_limit import surface_limit_id
        from UI.model.surface_body import SurfaceBody,SewnSurfaceBody

        surface=(results or {}).get(surface_limit_id(selection))
        expected=SewnSurfaceBody if selection.get('kind')=='surface_shell' else SurfaceBody
        if not isinstance(surface,expected):
            raise ValueError('The selected stopping surface is unavailable.')
        return surface
    if selection.get('kind') == 'vertex':
        return resolve_operation_geometry(selection, shape, feature_id, body_names)[1]
    return extrusion_target(selection, shape, feature_id, body_names, results)


def affected_bodies(refs, shape, feature_id=None, body_names=None):
    if refs is None:
        return None
    owners = [body_index_for_face(shape, resolve_operation_geometry(ref, shape, feature_id, body_names)[0])
              for ref in refs]
    if any(owner is None for owner in owners):
        raise ValueError('One of the affected bodies is missing or ambiguous.')
    return owners


MULTI_EXTRUDE_MAX_PROFILES = 128


def multi_sketch_extrusion_profiles(selections, primary_id, results):
    from UI.model.feature_graph import sketch_profile_index

    if (not isinstance(selections, list) or not 2 <= len(selections) <= MULTI_EXTRUDE_MAX_PROFILES
            or any(not isinstance(item, dict) or not isinstance(item.get('sketch_id'), str)
                   or not item['sketch_id'] for item in selections)
            or selections[0]['sketch_id'] != primary_id
            or len({item['sketch_id'] for item in selections}) < 2):
        raise ValueError('Choose distinct profiles from at least two coplanar sketches.')
    seen = set()
    resolved = []
    for selection in selections:
        sketch_id = selection['sketch_id']
        sketch = results.get(sketch_id)
        if sketch is None or not hasattr(sketch, 'profiles'):
            raise ValueError('A selected source sketch is unavailable.')
        index = sketch_profile_index(sketch, selection)
        if (sketch_id, index) in seen:
            raise ValueError('The same profile was selected more than once.')
        seen.add((sketch_id, index))
        resolved.append((sketch_id, index))
    return resolved


def thin_sketch_chains(refs, sketch_id, results, *, tangent_chain=None, wall=None):
    from UI.model.sketch_sweep import sweep_curves

    sketch = results.get(sketch_id)
    if not refs or any(not isinstance(ref, (list, tuple)) or len(ref) != 2 or ref[0] != sketch_id for ref in refs):
        raise ValueError('Select one or more curves from one planar sketch.')
    if tangent_chain is not None:
        from UI.model.thin_tangent_chain import reviewed_tangent_wires

        return reviewed_tangent_wires(tangent_chain, refs, sketch_id, results), tuple(sketch.plane.z_dir)
    from UI.model.thin_wall import EXACT_WALL_LOCATIONS

    if wall in EXACT_WALL_LOCATIONS:
        from UI.model.thin_tangent_chain import explicit_thin_wires

        return explicit_thin_wires(refs, sketch_id, results), tuple(sketch.plane.z_dir)
    candidates = dict(sweep_curves({sketch_id: sketch}))
    try:
        edges = [candidates[tuple(ref)] for ref in refs]
    except KeyError as exc:
        raise ValueError('A selected thin extrusion curve is missing or ambiguous.') from exc
    return cad.Wire.combine(edges), tuple(sketch.plane.z_dir)


def revolution_axis(selection, sketch=None, shape=None, feature_id=None, body_names=None, results=None):
    if not selection:
        raise ValueError('Select a straight sketch line, straight edge or cylindrical face.')
    kind = selection['kind']
    if kind == 'coordinates':
        return tuple(selection['origin']), tuple(selection['direction'])
    if kind == 'sketch_line':
        segments = [segment for reference, segment in sketch.axis_segments if reference == selection] if sketch else []
        if len(segments) != 1:
            raise ValueError('The sketch line selected as the axis is missing or ambiguous.')
        start, end = segments[0]
        return tuple(start), tuple(end - start)
    if kind == 'sketch_curve':
        source = (results or {}).get(selection['feature_id'])
        curves = [edge for name, edge in projectable_sketch_curves(source) if name == selection['curve']]
        if len(curves) != 1 or curves[0].geom_type != cad.GeomType.LINE:
            raise ValueError('The sketch line selected as the axis is missing, ambiguous or no longer straight.')
        start, end = curves[0].position_at(0), curves[0].position_at(1)
        return tuple(start), tuple(end - start)
    if kind not in ('edge', 'face'):
        raise ValueError('Select a straight edge or cylindrical face.')
    _, geometry = resolve_operation_geometry(selection, shape, feature_id, body_names)
    if kind == 'edge' and geometry.geom_type == cad.GeomType.LINE:
        start, end = geometry.position_at(0), geometry.position_at(1)
        direction = end - start
    elif kind == 'face' and geometry.geom_type == cad.GeomType.CYLINDER:
        axis = geometry.axis_of_rotation
        if axis is None:
            raise ValueError('Could not determine the cylindrical axis.')
        start, direction = axis.position, axis.direction
    else:
        raise ValueError('Select a straight edge or cylindrical face.')
    if selection.get('forward') is not None and direction.dot(cad.Vector(selection['forward'])) < 0:
        direction = -direction
    return tuple(start), tuple(direction)
