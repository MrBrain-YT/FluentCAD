"""Stable support faces of solids, independent surfaces and witnessed open shells."""
import build123d as cad

from UI.model.surface_body import SewnSurfaceBody, SurfaceBody


SURFACE_SUPPORT_REFERENCE = 'projection_surface_face'
SURFACE_SUPPORT_PROJECTION_ARCHIVE = 321


def _shell_members(body):
    faces = tuple(body.shell.faces())
    sources, keys = body.source_faces, body.source_ids
    if (not faces or len(faces) != len(sources) or len(sources) != len(keys)
            or len(keys) > 256 or any(not isinstance(key, str) or not key or len(key) > 1024 for key in keys)
            or len(set(keys)) != len(keys)):
        return None
    mapped = []
    for face in faces:
        matches = [key for key, source in zip(keys, sources, strict=True) if source.is_same(face)]
        if len(matches) != 1:
            return None
        mapped.append(matches[0])
    return tuple(mapped) if len(set(mapped)) == len(keys) else None


def projection_support_shape(result):
    """The rendering/picking shape, while authorship stays on the result wrapper."""
    if isinstance(result, SurfaceBody):
        return result.face if result.face.is_valid else None
    if isinstance(result, SewnSurfaceBody):
        return result.shell if result.shell.is_valid and _shell_members(result) is not None else None
    return result if callable(getattr(result, 'solids', None)) and result.solids() else None


def projection_support_faces(result):
    shape = projection_support_shape(result)
    return tuple(shape.faces()) if shape is not None else ()


def is_independent_surface_support(result):
    return isinstance(result, (SurfaceBody, SewnSurfaceBody))


def surface_support_reference(feature_id, result, index):
    if not isinstance(feature_id, str) or not feature_id or len(feature_id) > 128:
        raise ValueError('A source feature ID is required.')
    faces = projection_support_faces(result)
    if type(index) is not int or not 0 <= index < len(faces) or not is_independent_surface_support(result):
        raise ValueError('Choose an identifiable source face of the surface body.')
    reference = {'kind': SURFACE_SUPPORT_REFERENCE, 'feature_id': feature_id,
                 'geometry': faces[index].geom_type.name}
    if isinstance(result, SewnSurfaceBody):
        reference['member'] = _shell_members(result)[index]
    return reference


def valid_surface_support_reference(reference):
    return (isinstance(reference, dict) and reference.get('kind') == SURFACE_SUPPORT_REFERENCE
            and isinstance(reference.get('feature_id'), str) and 1 <= len(reference['feature_id']) <= 128
            and isinstance(reference.get('geometry'), str)
            and reference['geometry'] in cad.GeomType.__members__
            and set(reference) in ({'kind', 'feature_id', 'geometry'}, {'kind', 'feature_id', 'geometry', 'member'})
            and ('member' not in reference or isinstance(reference['member'], str) and 1 <= len(reference['member']) <= 1024))


def resolve_surface_support_reference(reference, result):
    if not valid_surface_support_reference(reference):
        raise ValueError('Invalid independent surface reference.')
    if isinstance(result, SurfaceBody) and 'member' not in reference:
        face = result.face
    elif isinstance(result, SewnSurfaceBody) and 'member' in reference:
        members = _shell_members(result)
        if members is None or members.count(reference['member']) != 1:
            raise ValueError('The selected sewn surface member is missing or ambiguous.')
        face = list(result.shell.faces())[members.index(reference['member'])]
    else:
        raise ValueError('The selected surface body is no longer available.')
    if not face.is_valid or face.geom_type.name != reference['geometry']:
        raise ValueError('The selected surface support changed native geometry type.')
    shape = result.face if isinstance(result, SurfaceBody) else result.shell
    return face, shape


def reference_support_identity(reference):
    if valid_surface_support_reference(reference):
        # Distinguish wrapper feature IDs from solid lineage identifiers.
        return 'surface', reference['feature_id']
    return 'solid', reference.get('body_id')
