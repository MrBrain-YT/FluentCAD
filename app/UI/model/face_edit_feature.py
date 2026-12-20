"""Resolve reviewed Delete Face (Heal) and Replace Face source entities."""
import build123d as cad

from UI.model.coordinated_face_replacement import (
    COORDINATED_REPLACEMENT, HEAL_THROUGH_OPENINGS, heal_round_opening, replace_coordinated_stock,
)
from UI.model.delete_face_heal import DELETE_FACE_HEAL_KIND, MAX_HEAL_FACES, delete_face_heal
from UI.model.geometry_references import resolve_reference
from UI.model.heal_face_partitions import HEAL_PARTITIONS, heal_face_partitions
from UI.model.heal_prismatic_openings import heal_prismatic_openings
from UI.model.move_planar_faces import MOVE_PLANAR_FACES_KIND, move_planar_faces
from UI.model.move_prismatic_openings import MOVE_THROUGH_OPENINGS, move_prismatic_openings
from UI.model.replace_face import MAX_REPLACE_FACES, REPLACE_FACE_KIND, replace_planar_support_sets
from UI.model.prismatic_face_offset import PRISMATIC_REPLACEMENT, replace_prismatic_cap
from UI.model.round_surface_support import ANALYTIC_REPLACEMENT, ROUND_SUPPORT_TYPES
from UI.model.surface_body import SurfaceBody
from UI.model.transforms import body_index_for_face

FACE_EDIT_KINDS = frozenset((DELETE_FACE_HEAL_KIND, REPLACE_FACE_KIND, MOVE_PLANAR_FACES_KIND))
ORIGIN_REPLACEMENTS = {'XY': cad.Plane.XY, 'XZ': cad.Plane.XZ, 'YZ': cad.Plane.YZ}


def _pinned_face(ref, source_id):
    return (isinstance(ref, dict) and ref.get('kind') == 'face' and ref.get('feature_id') == source_id
            and ref.get('version') == 3 and ref.get('body_frame') is True
            and ref.get('track_survivors') is False)


def resolve_face_targets(record, source, source_id, names, *, pinned=False):
    if (source is None or not hasattr(source, 'solids') or not isinstance(record, list) or not record
            or any(not isinstance(ref, dict) or ref.get('kind') != 'face' for ref in record)):
        raise ValueError('Select one or more exact solid face references.')
    if pinned and any(not _pinned_face(ref, source_id) for ref in record):
        raise ValueError('This operation requires pinned body-local face references.')
    indices = [resolve_reference(ref, source, source_id, body_names=names) for ref in record]
    if len(set(indices)) != len(indices):
        raise ValueError('The same target face was selected more than once.')
    return indices


def replacement_geometry(selection, source, source_id, names, results, *, pinned=False):
    if not isinstance(selection, dict):
        raise ValueError('Choose an eligible planar or analytic round face, surface or construction plane as the replacement.')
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
            raise ValueError('Select a referenced planar or analytic round solid face as the replacement.')
        if pinned and not _pinned_face(selection['reference'], source_id):
            raise ValueError('This operation requires a pinned body-local replacement face.')
        index = resolve_reference(selection['reference'], source, source_id, body_names=names)
        return source.faces()[index], body_index_for_face(source, index)
    raise ValueError('The selected replacement plane or surface is unavailable.')


def replacement_sets(parameters):
    coordinated = COORDINATED_REPLACEMENT in parameters
    if 'replacement_sets' in parameters:
        records = parameters['replacement_sets']
        if coordinated:
            if (set(parameters) != {'replacement_sets', COORDINATED_REPLACEMENT}
                    or parameters[COORDINATED_REPLACEMENT] is not True
                    or not isinstance(records, list) or not 1 <= len(records) <= 16):
                raise ValueError('Choose one to sixteen reviewed coordinated replacement sets.')
        elif set(parameters) != {'replacement_sets'} or not isinstance(records, list) or not 2 <= len(records) <= 16:
            raise ValueError('Choose between two and sixteen complete replacement sets.')
    else:
        records = [parameters]
    for record in records:
        required = {'target_faces', 'replacement', 'extend_replacement'}
        modes = set() if coordinated else {ANALYTIC_REPLACEMENT, PRISMATIC_REPLACEMENT}
        if (not isinstance(record, dict) or set(record) - modes != required
                or any(record.get(flag, True) is not True for flag in modes)
                or len(modes.intersection(record)) > 1):
            raise ValueError('Invalid Replace Face options.')
    return records


def all_face_targets(kind, parameters, source, source_id, names):
    if kind != REPLACE_FACE_KIND:
        return resolve_face_targets(parameters.get('target_faces'), source, source_id, names,
                                    pinned=bool({HEAL_THROUGH_OPENINGS, MOVE_THROUGH_OPENINGS}.intersection(parameters)))
    selected = [index for record in replacement_sets(parameters)
                for index in resolve_face_targets(record['target_faces'], source, source_id, names,
                                                  pinned=COORDINATED_REPLACEMENT in parameters)]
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
        analytic = record.get(ANALYTIC_REPLACEMENT, False)
        review_curved = isinstance(replacement, cad.Face) and replacement.geom_type in ROUND_SUPPORT_TYPES
        curved_source = any(source.faces()[pick].geom_type in (cad.GeomType.CONE, cad.GeomType.SPHERE) for pick in picks)
        if analytic != (review_curved and (replacement.geom_type != cad.GeomType.CYLINDER or curved_source)):
            raise ValueError('The analytic replacement no longer matches the reviewed round wall and tool.')
        prism = record.get(PRISMATIC_REPLACEMENT, False)
        if prism and not (isinstance(replacement, cad.Plane)
                          or isinstance(replacement, cad.Face) and replacement.geom_type == cad.GeomType.PLANE):
            raise ValueError('Preserving prismatic walls requires a parallel planar replacement.')
        paired.append((picks, replacement, record['extend_replacement'], analytic, prism))
    if all(not analytic and not prism and
           (not isinstance(replacement, cad.Face) or replacement.geom_type not in ROUND_SUPPORT_TYPES)
           for _, replacement, _, analytic, prism in paired):
        return replace_planar_support_sets(source, [task[:3] for task in paired])

    from UI.model.replace_cylindrical_face import replace_cylindrical_faces
    from UI.model.replace_round_support import replace_round_band

    output = []
    faces = list(source.faces())
    for original in source.solids():
        local = list(original.faces())
        jobs = []
        for picks, replacement, extend, analytic, prism in paired:
            selected = [i for i, face in enumerate(local) if any(face.is_same(faces[k]) for k in picks)]
            if selected:
                jobs.append((selected, replacement, extend, analytic, prism))
        if not jobs:
            output.append(original)
        elif any(prism for _, _, _, _, prism in jobs):
            if len(jobs) != 1 or len(jobs[0][0]) != 1:
                raise ValueError('Choose one prismatic cap per solid with no other replacement on that solid.')
            selected, replacement, extend, _, _ = jobs[0]
            if local[selected[0]].geom_type != cad.GeomType.PLANE:
                raise ValueError('Select a planar cap to preserve prismatic walls.')
            output.append(replace_prismatic_cap(original, local[selected[0]], replacement, extend=extend))
        elif any(isinstance(replacement, cad.Face) and replacement.geom_type in ROUND_SUPPORT_TYPES
                 for _, replacement, _, _, _ in jobs):
            if len(jobs) != 1:
                raise ValueError('Replace the round support in a separate operation on this solid.')
            selected, replacement, extend, analytic, _ = jobs[0]
            if analytic:
                if len(selected) != 1:
                    raise ValueError('Select one complete round wall on each reviewed body.')
                output.append(replace_round_band(original, local[selected[0]], replacement, extend=extend))
            else:
                replacement_body = replace_cylindrical_faces(original, selected, replacement, extend=extend)
                output.extend(replacement_body.solids())
        else:
            output.extend(replace_planar_support_sets(original, [task[:3] for task in jobs]).solids())
    result = cad.Part(output)
    if not result.is_valid or len(result.solids()) != len(source.solids()):
        raise ValueError('The replacement sets did not preserve the original solids.')
    return result


def _coordinated_sets(source, parameters, source_id, names, results):
    bodies, faces = tuple(source.solids()), tuple(source.faces())
    jobs = [[] for _ in bodies]
    for record in replacement_sets(parameters):
        picks = resolve_face_targets(record['target_faces'], source, source_id, names, pinned=True)
        tool, tool_owner = replacement_geometry(record['replacement'], source, source_id, names, results, pinned=True)
        for pick in picks:
            owner = body_index_for_face(source, pick)
            if owner is None or owner == tool_owner:
                raise ValueError('Pick a replacement face on a different solid, or use a plane or surface.')
            jobs[owner].append((faces[pick], tool, record['extend_replacement']))
    pieces = [replace_coordinated_stock(body, group) if group else body
              for body, group in zip(bodies, jobs, strict=True)]
    return _preserved_body_list(bodies, pieces)


def _preserved_body_list(originals, pieces):
    result = cad.Part(pieces)
    solids = tuple(result.solids())
    if (not result.is_valid or len(solids) != len(originals) or len(pieces) != len(originals)
            or any(not piece.is_same(solid) for piece, solid in zip(pieces, solids, strict=True))):
        raise ValueError('The face edit did not preserve the reviewed solid list and its order.')
    return result


def _edit_openings(source, indices, edit):
    if not 1 <= len(indices) <= MAX_HEAL_FACES:
        raise ValueError('Select one to ninety-six walls of complete through openings.')
    bodies, faces = tuple(source.solids()), tuple(source.faces())
    jobs = [[] for _ in bodies]
    for i in indices:
        owner = body_index_for_face(source, i)
        if owner is None:
            raise ValueError('Each opening wall must have one stable solid owner.')
        jobs[owner].append(faces[i])
    return _preserved_body_list(bodies, [edit(body, selected) if selected else body
                                        for body, selected in zip(bodies, jobs, strict=True)])


def _heal_openings(source, indices):
    def heal(body, selected):
        try:
            return heal_round_opening(body, selected)
        except ValueError:
            return heal_prismatic_openings(body, selected)

    return _edit_openings(source, indices, heal)


def rebuild_face_edit(kind, parameters, source, source_id, names, results, number=float):
    indices = all_face_targets(kind, parameters, source, source_id, names)
    owners = {body_index_for_face(source, i) for i in indices}
    if not owners or None in owners:
        raise ValueError('Each selected face must belong to one unambiguous solid.')
    owners = tuple(sorted(owners))
    if kind == DELETE_FACE_HEAL_KIND:
        if set(parameters) == {'target_faces', HEAL_THROUGH_OPENINGS} and parameters[HEAL_THROUGH_OPENINGS] is True:
            return _heal_openings(source, indices), owners
        if set(parameters) == {'target_faces', HEAL_PARTITIONS} and parameters[HEAL_PARTITIONS] is True:
            return heal_face_partitions(source, indices), owners
        if set(parameters) != {'target_faces'}:
            raise ValueError('Invalid Delete Face options.')
        return delete_face_heal(source, indices), owners
    if kind == MOVE_PLANAR_FACES_KIND:
        keys = ('translation', 'rotation', 'pivot')
        opening_mode = MOVE_THROUGH_OPENINGS in parameters
        allowed = {MOVE_THROUGH_OPENINGS} if opening_mode else set()
        if (set(parameters) != {'target_faces', *keys, *allowed}
                or opening_mode and parameters[MOVE_THROUGH_OPENINGS] is not True
                or any(not isinstance(parameters[key], list) or len(parameters[key]) != 3 for key in keys)):
            raise ValueError('Invalid Move Faces settings.')
        vectors = [tuple(number(value) for value in parameters[key]) for key in keys]
        if opening_mode:
            return _edit_openings(source, indices, lambda body, faces: move_prismatic_openings(body, faces, *vectors)), owners
        return move_planar_faces(source, indices, *vectors), owners
    if kind == REPLACE_FACE_KIND:
        if COORDINATED_REPLACEMENT in parameters:
            return _coordinated_sets(source, parameters, source_id, names, results), owners
        return _replace_sets(source, parameters, source_id, names, results), owners
    raise ValueError('Unknown face edit.')
