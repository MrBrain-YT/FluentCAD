"""Resolve reviewed Delete Face (Heal) and Replace Face source entities."""
import build123d as cad

from UI.model.delete_face_heal import DELETE_FACE_HEAL_KIND, delete_face_heal
from UI.model.geometry_references import resolve_reference
from UI.model.move_planar_faces import MOVE_PLANAR_FACES_KIND, move_planar_faces
from UI.model.replace_face import MAX_REPLACE_FACES, REPLACE_FACE_KIND, replace_planar_support_sets
from UI.model.surface_body import SurfaceBody
from UI.model.transforms import body_index_for_face

FACE_EDIT_KINDS = frozenset((DELETE_FACE_HEAL_KIND, REPLACE_FACE_KIND, MOVE_PLANAR_FACES_KIND))
ORIGIN_REPLACEMENTS = {'XY': cad.Plane.XY, 'XZ': cad.Plane.XZ, 'YZ': cad.Plane.YZ}


def resolve_face_targets(record, source, source_id, names):
    if (source is None or not hasattr(source, 'solids') or not isinstance(record, list) or not record
            or any(not isinstance(ref, dict) or ref.get('kind') != 'face' for ref in record)):
        raise ValueError('Select one or more exact solid face references.')
    indices = [resolve_reference(ref, source, source_id, body_names=names) for ref in record]
    if len(set(indices)) != len(indices):
        raise ValueError('The same target face was selected more than once.')
    return indices


def replacement_geometry(selection, source, source_id, names, results):
    if not isinstance(selection, dict):
        raise ValueError('Choose a planar or cylindrical face, surface or construction plane as the replacement.')
    kind, keys = selection.get('kind'), set(selection)
    if kind == 'plane' and keys == {'kind', 'origin'} and isinstance(selection['origin'], str):
        plane = ORIGIN_REPLACEMENTS.get(selection['origin'])
        if plane is not None:
            return plane, None
    if kind in ('plane', 'surface') and keys == {'kind', 'feature_id'} and isinstance(selection['feature_id'], str):
        item = results.get(selection['feature_id'])
        if kind == 'plane' and isinstance(item, cad.Plane):
            return item, None
        if kind == 'surface' and isinstance(item, SurfaceBody):
            return item.face, None
    if kind == 'face' and keys == {'kind', 'reference'} and isinstance(selection['reference'], dict):
        if selection['reference'].get('kind') != 'face':
            raise ValueError('Select a referenced planar or cylindrical solid face as the replacement.')
        index = resolve_reference(selection['reference'], source, source_id, body_names=names)
        return source.faces()[index], body_index_for_face(source, index)
    raise ValueError('The selected replacement plane or surface is unavailable.')


def replacement_sets(parameters):
    if 'replacement_sets' in parameters:
        records = parameters['replacement_sets']
        if set(parameters) != {'replacement_sets'} or not isinstance(records, list) or not 2 <= len(records) <= 16:
            raise ValueError('Choose between two and sixteen complete replacement sets.')
    else:
        records = [parameters]
    for record in records:
        if not isinstance(record, dict) or set(record) != {'target_faces', 'replacement', 'extend_replacement'}:
            raise ValueError('Invalid Replace Face options.')
    return records


def all_face_targets(kind, parameters, source, source_id, names):
    if kind != REPLACE_FACE_KIND:
        return resolve_face_targets(parameters.get('target_faces'), source, source_id, names)
    selected = [index for record in replacement_sets(parameters)
                for index in resolve_face_targets(record['target_faces'], source, source_id, names)]
    if len(selected) > MAX_REPLACE_FACES:
        raise ValueError(f'Select at most {MAX_REPLACE_FACES} target faces.')
    if len(set(selected)) != len(selected):
        raise ValueError('A face cannot belong to two replacement sets.')
    return selected


def replacement_dependencies(parameters):
    if 'replacement_sets' in parameters:
        records = parameters['replacement_sets']
        if not isinstance(records, list):
            return ()
    else:
        records = [parameters]
    result = []
    for record in records:
        if not isinstance(record, dict):
            continue
        replacement = record.get('replacement')
        if isinstance(replacement, dict) and replacement.get('kind') in ('plane', 'surface'):
            ident = replacement.get('feature_id')
            if isinstance(ident, str) and ident:
                result.append(ident)
    return tuple(dict.fromkeys(result))


def _replace_sets(source, parameters, source_id, names, results):
    # Combine planar half-space edits on a body in one operation. A single
    # coaxial cylinder edit is also supported on a separate body.
    paired = []
    for record in replacement_sets(parameters):
        picks = resolve_face_targets(record['target_faces'], source, source_id, names)
        replacement, replacement_owner = replacement_geometry(record['replacement'], source, source_id, names, results)
        owners = {body_index_for_face(source, index) for index in picks}
        if replacement_owner in owners:
            raise ValueError('Pick a replacement face on a different solid, or use a plane or surface.')
        paired.append((picks, replacement, record['extend_replacement']))
    if all(not isinstance(replacement, cad.Face) or replacement.geom_type != cad.GeomType.CYLINDER
           for _, replacement, _ in paired):
        return replace_planar_support_sets(source, paired)

    from UI.model.replace_cylindrical_face import replace_cylindrical_faces

    output = []
    faces = list(source.faces())
    for original in source.solids():
        local = list(original.faces())
        jobs = []
        for picks, replacement, extend in paired:
            selected = [i for i, face in enumerate(local) if any(face.is_same(faces[k]) for k in picks)]
            if selected:
                jobs.append((selected, replacement, extend))
        if not jobs:
            output.append(original)
        elif any(isinstance(replacement, cad.Face) and replacement.geom_type == cad.GeomType.CYLINDER
                 for _, replacement, _ in jobs):
            if len(jobs) != 1:
                raise ValueError('Replace the cylindrical support in a separate operation on this solid.')
            selected, replacement, extend = jobs[0]
            replacement_body = replace_cylindrical_faces(original, selected, replacement, extend=extend)
            output.extend(replacement_body.solids())
        else:
            output.extend(replace_planar_support_sets(original, jobs).solids())
    result = cad.Part(output)
    if not result.is_valid or len(result.solids()) != len(source.solids()):
        raise ValueError('The replacement sets did not preserve the original solids.')
    return result


def rebuild_face_edit(kind, parameters, source, source_id, names, results, number=float):
    indices = all_face_targets(kind, parameters, source, source_id, names)
    owners = {body_index_for_face(source, i) for i in indices}
    if not owners or None in owners:
        raise ValueError('Each selected face must belong to one unambiguous solid.')
    owners = tuple(sorted(owners))
    if kind == DELETE_FACE_HEAL_KIND:
        if set(parameters) != {'target_faces'}:
            raise ValueError('Invalid Delete Face options.')
        return delete_face_heal(source, indices), owners
    if kind == MOVE_PLANAR_FACES_KIND:
        keys = ('translation', 'rotation', 'pivot')
        if set(parameters) != {'target_faces', *keys} or any(not isinstance(parameters[key], list)
                                                          or len(parameters[key]) != 3 for key in keys):
            raise ValueError('Invalid Move Faces settings.')
        vectors = [tuple(number(value) for value in parameters[key]) for key in keys]
        return move_planar_faces(source, indices, *vectors), owners
    if kind == REPLACE_FACE_KIND:
        return _replace_sets(source, parameters, source_id, names, results), owners
    raise ValueError('Unknown face edit.')
