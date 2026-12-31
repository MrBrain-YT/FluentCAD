"""Resolve reviewed Delete Face (Heal) and Replace Face source entities."""
from contextlib import contextmanager
from contextvars import ContextVar

import build123d as cad

from UI.model.coordinated_face_replacement import (
    COORDINATED_REPLACEMENT, HEAL_THROUGH_OPENINGS, heal_round_opening, replace_coordinated_stock,
)
from UI.model.delete_face_heal import DELETE_FACE_HEAL_KIND, MAX_HEAL_FACES, delete_face_heal
from UI.model.dual_prismatic_caps import DUAL_CAP_REPLACEMENT, replace_both_prismatic_caps
from UI.model.geometry_references import GeometryReferenceBatch, resolve_reference
from UI.model.heal_blind_pockets import HEAL_BLIND_POCKETS, HEAL_CURVED_MOUTHS, heal_blind_pockets
from UI.model.heal_native_through import HEAL_NATIVE_THROUGH, HEAL_CURVED_THROUGH, heal_native_through_passages
from UI.model.heal_partitioned_mouth import HEAL_PARTITIONED_MOUTHS,heal_partitioned_blind_mouths
from UI.model.heal_face_partitions import HEAL_PARTITIONS, heal_face_partitions
from UI.model.advanced_seam_domains import HEAL_ADVANCED_PARTITIONS
from UI.model.heal_prismatic_openings import heal_prismatic_openings
from UI.model.move_axial_caps import (
    AxialCapMotion, CAP_NORMAL_DISTANCE, MOVE_AXIAL_CAPS, normal_cap_motion, review_axial_cap_motions,
)
from UI.model.move_planar_faces import MOVE_PLANAR_FACES_KIND, move_planar_faces
from UI.model.move_prismatic_ends import MOVE_PRISMATIC_ENDS, PrismaticEndMotion, review_prismatic_end_motions
from UI.model.move_round_ends import MOVE_ROUND_ENDS, review_round_end_motions
from UI.model.move_mixed_ends import END_PLANE_MOVE_MODES, MOVE_MIXED_ENDS, review_mixed_end_motions
from UI.model.move_face_groups import (
    FaceMotion, MOTION_VECTORS, MOVE_FACE_GROUPS, MOVE_OPENING_GROUPS, move_group_records,
    review_move_face_groups, review_move_opening_groups, valid_motion_record,
)
from UI.model.move_curved_blind_pockets import MOVE_CURVED_BLIND_POCKETS,MOVE_CURVED_BLIND_GROUPS,move_curved_blind_pockets
from UI.model.move_blind_pockets import MOVE_BLIND_POCKETS,MOVE_BLIND_POCKET_GROUPS,move_complete_blind_pockets
from UI.model.move_prismatic_openings import MOVE_THROUGH_OPENINGS, move_prismatic_openings
from UI.model.move_native_through import (
    MOVE_NATIVE_THROUGH, MOVE_NATIVE_THROUGH_GROUPS, NATIVE_THROUGH_CURVED_MOVE, NATIVE_THROUGH_ROTATION, move_native_through,
)
from UI.model.replace_face import MAX_REPLACE_FACES, REPLACE_FACE_KIND, replace_planar_support_sets
from UI.model.prismatic_face_offset import PRISMATIC_REPLACEMENT, replace_prismatic_cap
from UI.model.prismatic_side_walls import (
    PRISMATIC_SIDE_WALLS, WallTarget, apply_prismatic_wall_targets, moved_wall_target,
)
from UI.model.replace_round_prism_cap import ROUND_PRISMATIC_CAP,replace_prismatic_cap_with_round,replace_mixed_prismatic_caps,round_prism_cap_pair
from UI.model.replace_spline_cap import SPLINE_CAP_REPLACEMENT,replace_prismatic_cap_with_spline,replace_both_prismatic_caps_with_splines,spline_iso_target
from UI.model.replace_round_support import SPHERICAL_BAND_TRANSITION,spherical_band_transition
from UI.model.round_surface_support import ANALYTIC_REPLACEMENT, ROUND_SUPPORT_TYPES
from UI.model.surface_body import SurfaceBody
from UI.model.tilted_prismatic_cap import TILTED_CAP_REPLACEMENT, replace_tilted_prismatic_cap
from UI.model.transforms import bodies_for_faces, body_index_for_face
from UI.model.offset_tapered_passages import (
    TAPERED_PASSAGE_REPLACEMENT, TAPERED_PASSAGE_STOCK_MOVE, TAPERED_PASSAGE_WALL_REPLACEMENT,
    replace_caps_with_tapered_passages,
)
from UI.model.stepped_round_offsets import STEPPED_ROUND_REPLACEMENT,replace_stepped_round_stock

FACE_EDIT_KINDS = frozenset((DELETE_FACE_HEAL_KIND, REPLACE_FACE_KIND, MOVE_PLANAR_FACES_KIND))
ORIGIN_REPLACEMENTS = {'XY': cad.Plane.XY, 'XZ': cad.Plane.XZ, 'YZ': cad.Plane.YZ}


def _pinned_face(ref, source_id):
    return (isinstance(ref, dict) and ref.get('kind') == 'face' and ref.get('feature_id') == source_id
            and ref.get('version') == 3 and ref.get('body_frame') is True
            and ref.get('track_survivors') is False)


_active_lookup = ContextVar('face_edit_lookup', default=None)


@contextmanager
def face_target_scope(lookup):
    """Creation, rebuild and body lineage resolve against one immutable input."""
    token = _active_lookup.set(lookup)
    try:
        yield
    finally:
        _active_lookup.reset(token)


def resolve_face_targets(record, source, source_id, names, *, pinned=False):
    if (source is None or not hasattr(source, 'solids') or not isinstance(record, list) or not record
            or any(not isinstance(ref, dict) or ref.get('kind') != 'face' for ref in record)):
        raise ValueError('Select one or more exact solid face references.')
    if pinned and any(not _pinned_face(ref, source_id) for ref in record):
        raise ValueError('This operation requires pinned body-local face references.')
    lookup = _active_lookup.get()
    if lookup is None or lookup.shape is not source:
        lookup = GeometryReferenceBatch(source)
    indices = [resolve_reference(ref, source, source_id, body_names=names, _lookup=lookup) for ref in record]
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
        elif (set(parameters) not in ({'replacement_sets'}, {'replacement_sets', DUAL_CAP_REPLACEMENT},
                                       {'replacement_sets', PRISMATIC_SIDE_WALLS}, {'replacement_sets',STEPPED_ROUND_REPLACEMENT}, {'replacement_sets', TAPERED_PASSAGE_REPLACEMENT}, {'replacement_sets', TAPERED_PASSAGE_WALL_REPLACEMENT})
              or any(parameters.get(flag,True) is not True for flag in (DUAL_CAP_REPLACEMENT,PRISMATIC_SIDE_WALLS,STEPPED_ROUND_REPLACEMENT,TAPERED_PASSAGE_REPLACEMENT,TAPERED_PASSAGE_WALL_REPLACEMENT))
              or not isinstance(records,list) or not (1 if PRISMATIC_SIDE_WALLS in parameters or STEPPED_ROUND_REPLACEMENT in parameters or TAPERED_PASSAGE_REPLACEMENT in parameters or TAPERED_PASSAGE_WALL_REPLACEMENT in parameters else 2) <= len(records) <= 16):
            raise ValueError('Choose between two and sixteen complete replacement sets.')
    else:
        records = [parameters]
    for record in records:
        required = {'target_faces', 'replacement', 'extend_replacement'}
        modes = set() if coordinated or PRISMATIC_SIDE_WALLS in parameters or STEPPED_ROUND_REPLACEMENT in parameters or TAPERED_PASSAGE_REPLACEMENT in parameters or TAPERED_PASSAGE_WALL_REPLACEMENT in parameters else {ANALYTIC_REPLACEMENT, PRISMATIC_REPLACEMENT, TILTED_CAP_REPLACEMENT,SPHERICAL_BAND_TRANSITION,SPLINE_CAP_REPLACEMENT,ROUND_PRISMATIC_CAP}
        if (not isinstance(record, dict) or set(record) - modes != required
                or any(record.get(flag, True) is not True for flag in modes)
                or len(modes.intersection(record)) > 1):
            raise ValueError('Invalid Replace Face options.')
    return records


def all_face_targets(kind, parameters, source, source_id, names):
    if kind == MOVE_PLANAR_FACES_KIND and MOVE_FACE_GROUPS in parameters:
        indices = [index for row in move_group_records(parameters) for index in
                   resolve_face_targets(row['target_faces'], source, source_id, names, pinned=True)]
        if len(indices) > MAX_REPLACE_FACES or len(set(indices)) != len(indices):
            raise ValueError('A face cannot belong to two move groups or exceed the face limit.')
        return indices
    if kind != REPLACE_FACE_KIND:
        return resolve_face_targets(parameters.get('target_faces'), source, source_id, names,
                                    pinned=bool({HEAL_THROUGH_OPENINGS, MOVE_THROUGH_OPENINGS,MOVE_BLIND_POCKETS,MOVE_CURVED_BLIND_POCKETS,
                                                 HEAL_BLIND_POCKETS, HEAL_NATIVE_THROUGH, MOVE_NATIVE_THROUGH, TAPERED_PASSAGE_STOCK_MOVE, PRISMATIC_SIDE_WALLS,
                                                 HEAL_ADVANCED_PARTITIONS, MOVE_AXIAL_CAPS, *END_PLANE_MOVE_MODES}.intersection(parameters)))
    selected = [index for record in replacement_sets(parameters)
                for index in resolve_face_targets(record['target_faces'], source, source_id, names,
                                                  pinned=bool({COORDINATED_REPLACEMENT,DUAL_CAP_REPLACEMENT,PRISMATIC_SIDE_WALLS,STEPPED_ROUND_REPLACEMENT,TAPERED_PASSAGE_REPLACEMENT,TAPERED_PASSAGE_WALL_REPLACEMENT}.intersection(parameters))
                                                  or {TILTED_CAP_REPLACEMENT,SPHERICAL_BAND_TRANSITION,SPLINE_CAP_REPLACEMENT,ROUND_PRISMATIC_CAP}.intersection(record))]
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
    dual = DUAL_CAP_REPLACEMENT in parameters
    for record in replacement_sets(parameters):
        tilted = record.get(TILTED_CAP_REPLACEMENT, False)
        transition=record.get(SPHERICAL_BAND_TRANSITION,False)
        spline=record.get(SPLINE_CAP_REPLACEMENT,False)
        round_cap=record.get(ROUND_PRISMATIC_CAP,False)
        picks = resolve_face_targets(record['target_faces'], source, source_id, names, pinned=tilted or dual or transition or spline or round_cap)
        replacement, replacement_owner = replacement_geometry(record['replacement'], source, source_id, names, results,
                                                               pinned=tilted or dual or transition or spline or round_cap)
        owners = {body_index_for_face(source, index) for index in picks}
        if replacement_owner in owners:
            raise ValueError('Pick a replacement face on a different solid, or use a plane or surface.')
        analytic = record.get(ANALYTIC_REPLACEMENT, False)
        review_curved = isinstance(replacement, cad.Face) and replacement.geom_type in ROUND_SUPPORT_TYPES
        curved_source = any(source.faces()[pick].geom_type in (cad.GeomType.CONE, cad.GeomType.SPHERE) for pick in picks)
        if spline and (not spline_iso_target(replacement) or len(picks)!=1 or source.faces()[picks[0]].geom_type!=cad.GeomType.PLANE):
            raise ValueError('Select one planar source cap and one finite native spline replacement.')
        if transition and (not picks or not all(spherical_band_transition(source.faces()[pick],replacement) for pick in picks)):
            raise ValueError('The reviewed spherical band and replacement types changed.')
        if round_cap and (len(picks)!=1 or not round_prism_cap_pair(source.faces()[picks[0]],replacement)):
            raise ValueError('Select one planar source cap and one native round replacement.')
        if not round_cap and bool(analytic or transition) != (review_curved and (replacement.geom_type != cad.GeomType.CYLINDER or curved_source)):
            raise ValueError('The analytic replacement no longer matches the reviewed round wall and tool.')
        prism = 'tilted' if tilted else record.get(PRISMATIC_REPLACEMENT, False)
        if prism and not (isinstance(replacement, cad.Plane)
                          or isinstance(replacement, cad.Face) and replacement.geom_type == cad.GeomType.PLANE):
            raise ValueError('Preserving prismatic walls requires a parallel planar replacement.')
        paired.append((picks,replacement,record['extend_replacement'],ROUND_PRISMATIC_CAP if round_cap else SPLINE_CAP_REPLACEMENT if spline else SPHERICAL_BAND_TRANSITION if transition else analytic,prism))
    if not dual and all(not analytic and not prism and
           (not isinstance(replacement, cad.Face) or replacement.geom_type not in ROUND_SUPPORT_TYPES)
           for _, replacement, _, analytic, prism in paired):
        return replace_planar_support_sets(source, [task[:3] for task in paired])

    from UI.model.replace_cylindrical_face import replace_cylindrical_faces
    from UI.model.replace_round_support import replace_round_band

    output = []
    dual_used = False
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
            if dual and len(jobs) == 2 and all(len(indices) == 1 and prism and not analytic
                                                for indices, _, _, analytic, prism in jobs):
                tasks = [(local[indices[0]], replacement, extend)
                         for indices, replacement, extend, _, _ in jobs]
                output.append(replace_both_prismatic_caps(original, tasks))
                dual_used = True
                continue
            if len(jobs) != 1 or len(jobs[0][0]) != 1:
                raise ValueError('Choose one prismatic cap per solid with no other replacement on that solid.')
            selected, replacement, extend, _, prism = jobs[0]
            if local[selected[0]].geom_type != cad.GeomType.PLANE:
                raise ValueError('Select a planar cap to preserve prismatic walls.')
            operation = replace_tilted_prismatic_cap if prism == 'tilted' else replace_prismatic_cap
            output.append(operation(original, local[selected[0]], replacement, extend=extend))
        elif any(mode==ROUND_PRISMATIC_CAP for _,_,_,mode,_ in jobs):
            if len(jobs)==2 and all(len(indices)==1 and mode in (ROUND_PRISMATIC_CAP,SPLINE_CAP_REPLACEMENT)
                                    for indices,_,_,mode,_ in jobs):
                output.append(replace_mixed_prismatic_caps(original,[
                    (local[indices[0]],replacement,extend,'round' if mode==ROUND_PRISMATIC_CAP else 'spline')
                    for indices,replacement,extend,mode,_ in jobs]))
            else:
                if len(jobs)!=1 or len(jobs[0][0])!=1:
                    raise ValueError('Use one reviewed cap or two opposite compatible caps on the solid.')
                selected,replacement,extend,_,_=jobs[0]
                output.append(replace_prismatic_cap_with_round(original,local[selected[0]],replacement,extend=extend))
        elif any(mode==SPLINE_CAP_REPLACEMENT for _,_,_,mode,_ in jobs):
            if len(jobs)==2 and all(len(indices)==1 and mode==SPLINE_CAP_REPLACEMENT
                                    for indices,_,_,mode,_ in jobs):
                output.append(replace_both_prismatic_caps_with_splines(original,[
                    (local[indices[0]],replacement,extend) for indices,replacement,extend,_,_ in jobs]))
            else:
                if len(jobs)!=1 or len(jobs[0][0])!=1:
                    raise ValueError('Replace one spline cap or both opposite spline caps on the reviewed solid.')
                selected,replacement,extend,_,_=jobs[0]
                output.append(replace_prismatic_cap_with_spline(original,local[selected[0]],replacement,extend=extend))
        elif any(isinstance(replacement, cad.Face) and replacement.geom_type in ROUND_SUPPORT_TYPES
                 for _, replacement, _, _, _ in jobs):
            if len(jobs) != 1:
                raise ValueError('Replace the round support in a separate operation on this solid.')
            selected, replacement, extend, analytic, _ = jobs[0]
            if analytic:
                if len(selected) != 1:
                    raise ValueError('Select one complete round wall on each reviewed body.')
                output.append(replace_round_band(original,local[selected[0]],replacement,extend=extend,transition=analytic==SPHERICAL_BAND_TRANSITION))
            else:
                replacement_body = replace_cylindrical_faces(original, selected, replacement, extend=extend)
                output.extend(replacement_body.solids())
        else:
            output.extend(replace_planar_support_sets(original, [task[:3] for task in jobs]).solids())
    if dual and not dual_used:
        raise ValueError('Both reviewed prismatic caps must remain on the same body.')
    result = cad.Part(output)
    if not result.is_valid or len(result.solids()) != len(source.solids()):
        raise ValueError('The replacement sets did not preserve the original solids.')
    return result


def _replace_wall_sets(source, parameters, source_id, names, results):
    if set(parameters) != {'replacement_sets',PRISMATIC_SIDE_WALLS} or parameters[PRISMATIC_SIDE_WALLS] is not True:
        raise ValueError('Invalid reviewed prismatic side wall replacements.')
    faces = tuple(source.faces())
    tasks = []
    for row in replacement_sets(parameters):
        picks = resolve_face_targets(row['target_faces'],source,source_id,names,pinned=True)
        target,owner = replacement_geometry(row['replacement'],source,source_id,names,results,pinned=True)
        if type(row['extend_replacement']) is not bool:
            raise ValueError('Choose whether to use the whole replacement plane.')
        if isinstance(target,cad.Face) and target.geom_type == cad.GeomType.PLANE and target.is_valid:
            support,finite = cad.Plane(target),None if row['extend_replacement'] else target
        elif isinstance(target,cad.Plane):
            support,finite = target,None
        else:
            raise ValueError('Choose an exact planar replacement for a prismatic side wall.')
        for index in picks:
            if owner == body_index_for_face(source,index):
                raise ValueError('Pick a replacement face on a different solid, or use a plane or surface.')
            tasks.append(WallTarget(faces[index],support,finite))
    return apply_prismatic_wall_targets(source,tasks)


def _move_tapered_stock_groups(source, groups):
    faces, bodies = tuple(source.faces()), tuple(source.solids())
    jobs = [[] for _ in bodies]
    for group in groups:
        for index in group.indices:
            original = faces[index]
            owner = body_index_for_face(source, index)
            if owner is None or original.geom_type != cad.GeomType.PLANE:
                raise ValueError('Select complete planar exterior supports of the pierced stock.')
            tool = moved_wall_target(original, group.translation, group.rotation, group.pivot)
            jobs[owner].append((original, tool.support, True))
    pieces = [replace_caps_with_tapered_passages(body, picks,
               walls=any(not face.inner_wires() for face, _, _ in picks)) if picks else body
              for body, picks in zip(bodies, jobs, strict=True)]
    return _preserved_body_list(bodies, pieces)


def _stepped_round_sets(source,parameters,source_id,names,results, *, tapered=False):
    bodies,faces=tuple(source.solids()),tuple(source.faces())
    jobs=[[] for _ in bodies]
    for record in replacement_sets(parameters):
        picks=resolve_face_targets(record['target_faces'],source,source_id,names,pinned=True)
        if len(picks)!=1:
            raise ValueError('Each turned replacement set must contain one complete wall or shoulder.')
        tool,tool_owner=replacement_geometry(record['replacement'],source,source_id,names,results,pinned=True)
        pick=picks[0]
        owner=body_index_for_face(source,pick)
        if owner is None or owner==tool_owner:
            raise ValueError('Pick a replacement face on a different solid, or use a plane or surface.')
        jobs[owner].append((faces[pick],tool,record['extend_replacement']))
    walls = TAPERED_PASSAGE_WALL_REPLACEMENT in parameters
    pieces = [(replace_caps_with_tapered_passages(body, group, walls=walls) if tapered
               else replace_stepped_round_stock(body, group)) if group else body
              for body, group in zip(bodies, jobs, strict=True)]
    return _preserved_body_list(bodies,pieces)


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


def _move_axial_records(source, source_id, names, records, owners, number):
    motions = []
    for row in records:
        indices = resolve_face_targets(row['target_faces'], source, source_id, names, pinned=True)
        if CAP_NORMAL_DISTANCE in row:
            distance = number(row[CAP_NORMAL_DISTANCE], 'length')
            motions.extend(normal_cap_motion(source, index, distance) for index in indices)
        else:
            vectors = tuple(tuple(number(value, 'angle' if key == 'rotation' else 'length') for value in row[key])
                            for key in MOTION_VECTORS)
            motions.extend(AxialCapMotion(index, *vectors) for index in indices)
    result, touched = review_axial_cap_motions(source, motions)
    if touched != owners:
        raise ValueError('Axial Cap Move did not preserve the reviewed owner set.')
    return result, owners


def _move_end_plane_records(source, source_id, names, records, owners, number, *, mode):
    motions = []
    for row in records:
        indices = resolve_face_targets(row['target_faces'], source, source_id, names, pinned=True)
        vectors = tuple(tuple(number(value, 'angle' if key == 'rotation' else 'length') for value in row[key])
                        for key in MOTION_VECTORS)
        motions.extend(PrismaticEndMotion(index, *vectors) for index in indices)
    reviewer = {
        MOVE_PRISMATIC_ENDS: review_prismatic_end_motions,
        MOVE_ROUND_ENDS: review_round_end_motions,
        MOVE_MIXED_ENDS: review_mixed_end_motions,
    }[mode]
    result, touched = reviewer(source, motions)
    if touched != owners:
        raise ValueError('Prismatic End Move did not preserve the reviewed owner set.')
    return result, owners


def rebuild_face_edit(kind, parameters, source, source_id, names, results, number=float):
    indices = all_face_targets(kind, parameters, source, source_id, names)
    owners = bodies_for_faces(source, indices)
    if not owners or None in owners:
        raise ValueError('Each selected face must belong to one unambiguous solid.')
    owners = tuple(sorted(owners))
    if kind == DELETE_FACE_HEAL_KIND:
        if HEAL_NATIVE_THROUGH in parameters or HEAL_CURVED_THROUGH in parameters:
            curved = HEAL_CURVED_THROUGH in parameters
            modes = {HEAL_THROUGH_OPENINGS, HEAL_NATIVE_THROUGH} | ({HEAL_CURVED_THROUGH} if curved else set())
            if set(parameters) != {'target_faces', *modes} or any(parameters[key] is not True for key in modes):
                raise ValueError('Invalid native through-passage healing settings.')
            return _edit_openings(source, indices,
                                  lambda body, faces: heal_native_through_passages(body, faces, curved=curved)), owners
        if HEAL_PARTITIONED_MOUTHS in parameters:
            allowed={'target_faces',HEAL_BLIND_POCKETS,HEAL_PARTITIONED_MOUTHS}
            curved=HEAL_CURVED_MOUTHS in parameters
            if curved:
                allowed.add(HEAL_CURVED_MOUTHS)
            if set(parameters)!=allowed or any(parameters[mode] is not True for mode in allowed-{'target_faces'}):
                raise ValueError('Invalid partitioned blind pocket healing settings.')
            return _edit_openings(source,indices,lambda b,f:heal_partitioned_blind_mouths(b,f,curved=curved)),owners
        if HEAL_CURVED_MOUTHS in parameters:
            if (set(parameters)!={'target_faces',HEAL_BLIND_POCKETS,HEAL_CURVED_MOUTHS}
                    or any(parameters[mode] is not True for mode in (HEAL_BLIND_POCKETS,HEAL_CURVED_MOUTHS))):
                raise ValueError('Invalid curved blind pocket healing settings.')
            return _edit_openings(source,indices,lambda body,faces:heal_blind_pockets(body,faces,curved=True)),owners
        if set(parameters) == {'target_faces', HEAL_BLIND_POCKETS} and parameters[HEAL_BLIND_POCKETS] is True:
            return _edit_openings(source, indices, heal_blind_pockets), owners
        if set(parameters) == {'target_faces', HEAL_THROUGH_OPENINGS} and parameters[HEAL_THROUGH_OPENINGS] is True:
            return _heal_openings(source, indices), owners
        if HEAL_ADVANCED_PARTITIONS in parameters:
            if (set(parameters)!={'target_faces',HEAL_PARTITIONS,HEAL_ADVANCED_PARTITIONS}
                    or any(parameters[mode] is not True for mode in (HEAL_PARTITIONS,HEAL_ADVANCED_PARTITIONS))):
                raise ValueError('Invalid advanced seam healing settings.')
            return heal_face_partitions(source,indices,advanced=True),owners
        if set(parameters) == {'target_faces', HEAL_PARTITIONS} and parameters[HEAL_PARTITIONS] is True:
            return heal_face_partitions(source, indices), owners
        if set(parameters) != {'target_faces'}:
            raise ValueError('Invalid Delete Face options.')
        return delete_face_heal(source, indices), owners
    if kind == MOVE_PLANAR_FACES_KIND:
        if end_modes := set(END_PLANE_MOVE_MODES).intersection(parameters):
            if len(end_modes) != 1:
                raise ValueError('Choose a single mode for moving end planes.')
            mode, = end_modes
            if MOVE_FACE_GROUPS in parameters:
                records = move_group_records(parameters)
            else:
                record = {key: value for key, value in parameters.items() if key != mode}
                if parameters[mode] is not True or not valid_motion_record(record):
                    raise ValueError('Invalid end plane move settings.')
                records = (record,)
            return _move_end_plane_records(source, source_id, names, records, owners, number, mode=mode)
        if MOVE_AXIAL_CAPS in parameters:
            if MOVE_FACE_GROUPS in parameters:
                records = move_group_records(parameters)
            else:
                record = {key: value for key, value in parameters.items() if key != MOVE_AXIAL_CAPS}
                if parameters[MOVE_AXIAL_CAPS] is not True or not valid_motion_record(record, axial=True):
                    raise ValueError('Invalid native axial cap move settings.')
                records = (record,)
            return _move_axial_records(source, source_id, names, records, owners, number)
        if MOVE_FACE_GROUPS in parameters:
            groups = []
            for row in move_group_records(parameters):
                selected = tuple(resolve_face_targets(row['target_faces'], source, source_id, names, pinned=True))
                vectors = tuple(tuple(number(value, 'angle' if key == 'rotation' else 'length') for value in row[key])
                                for key in MOTION_VECTORS)
                groups.append(FaceMotion(selected, *vectors))
            if TAPERED_PASSAGE_STOCK_MOVE in parameters:
                return _move_tapered_stock_groups(source, groups), owners
            if PRISMATIC_SIDE_WALLS in parameters:
                faces = source.faces()
                tasks = [moved_wall_target(faces[i],group.translation,group.rotation,group.pivot)
                         for group in groups for i in group.indices]
                return apply_prismatic_wall_targets(source,tasks), owners
            if MOVE_NATIVE_THROUGH_GROUPS in parameters:
                result, touched = review_move_opening_groups(source, groups, native_through=True,
                                                             native_rotation=parameters.get(NATIVE_THROUGH_ROTATION, False),
                                                             curved_through=parameters.get(NATIVE_THROUGH_CURVED_MOVE, False))
            elif MOVE_CURVED_BLIND_GROUPS in parameters:
                result,touched=review_move_opening_groups(source,groups,curved=True)
            elif MOVE_BLIND_POCKET_GROUPS in parameters:
                result,touched=review_move_opening_groups(source,groups,blind=True)
            else:
                review=review_move_opening_groups if MOVE_OPENING_GROUPS in parameters else review_move_face_groups
                result,touched=review(source,groups)
            if touched != owners:
                raise ValueError('Grouped Move Faces did not preserve the reviewed owner set.')
            return result, owners
        keys = ('translation', 'rotation', 'pivot')
        if TAPERED_PASSAGE_STOCK_MOVE in parameters:
            if (set(parameters) != {'target_faces', *keys, TAPERED_PASSAGE_STOCK_MOVE}
                    or parameters[TAPERED_PASSAGE_STOCK_MOVE] is not True
                    or any(not isinstance(parameters[key], list) or len(parameters[key]) != 3 for key in keys)):
                raise ValueError('Invalid tapered passage stock move settings.')
            vectors = tuple(tuple(number(value, 'angle' if key == 'rotation' else 'length') for value in parameters[key])
                            for key in keys)
            return _move_tapered_stock_groups(source, (FaceMotion(tuple(indices), *vectors),)), owners
        if MOVE_NATIVE_THROUGH in parameters:
            native_modes = {NATIVE_THROUGH_CURVED_MOVE, NATIVE_THROUGH_ROTATION}.intersection(parameters)
            if (set(parameters) != {'target_faces', *keys, MOVE_NATIVE_THROUGH, *native_modes}
                    or parameters[MOVE_NATIVE_THROUGH] is not True
                    or any(parameters[key] is not True for key in native_modes)
                    or any(not isinstance(parameters[key], list) or len(parameters[key]) != 3 for key in keys)):
                raise ValueError('Invalid native through-passage Move Faces settings.')
            vectors = [tuple(number(value, 'angle' if key == 'rotation' else 'length') for value in parameters[key])
                       for key in keys]
            return _edit_openings(source, indices, lambda body, faces: move_native_through(
                body, faces, *vectors, allow_rotation=NATIVE_THROUGH_ROTATION in native_modes,
                curved=NATIVE_THROUGH_CURVED_MOVE in native_modes)), owners
        opening_mode = MOVE_THROUGH_OPENINGS in parameters
        allowed = {MOVE_THROUGH_OPENINGS,MOVE_BLIND_POCKETS,MOVE_CURVED_BLIND_POCKETS,PRISMATIC_SIDE_WALLS}.intersection(parameters)
        if (set(parameters) != {'target_faces', *keys, *allowed} or len(allowed) > 1
                or any(parameters[mode] is not True for mode in allowed)
                or any(not isinstance(parameters[key], list) or len(parameters[key]) != 3 for key in keys)):
            raise ValueError('Invalid Move Faces settings.')
        if PRISMATIC_SIDE_WALLS in allowed:
            faces = source.faces()
            vectors = [tuple(number(value,'angle' if key == 'rotation' else 'length') for value in parameters[key]) for key in keys]
            return apply_prismatic_wall_targets(source,[moved_wall_target(faces[i],*vectors) for i in indices]), owners
        if {MOVE_BLIND_POCKETS,MOVE_CURVED_BLIND_POCKETS}&allowed:
            perform=move_curved_blind_pockets if MOVE_CURVED_BLIND_POCKETS in allowed else move_complete_blind_pockets
            vectors=[tuple(number(value,'angle' if key=='rotation' else 'length') for value in parameters[key]) for key in keys]
            return _edit_openings(source,indices,lambda b,f:perform(b,f,*vectors)),owners
        vectors = [tuple(number(value) for value in parameters[key]) for key in keys]
        if opening_mode:
            return _edit_openings(source, indices, lambda body, faces: move_prismatic_openings(body, faces, *vectors)), owners
        return move_planar_faces(source, indices, *vectors), owners
    if kind == REPLACE_FACE_KIND:
        if TAPERED_PASSAGE_REPLACEMENT in parameters or TAPERED_PASSAGE_WALL_REPLACEMENT in parameters:
            return _stepped_round_sets(source, parameters, source_id, names, results, tapered=True), owners
        if STEPPED_ROUND_REPLACEMENT in parameters:
            return _stepped_round_sets(source,parameters,source_id,names,results),owners
        if PRISMATIC_SIDE_WALLS in parameters:
            return _replace_wall_sets(source,parameters,source_id,names,results), owners
        if COORDINATED_REPLACEMENT in parameters:
            return _coordinated_sets(source, parameters, source_id, names, results), owners
        return _replace_sets(source, parameters, source_id, names, results), owners
    raise ValueError('Unknown face edit.')
