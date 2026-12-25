"""Stable independent body identities for one owned multiprofile Extrude."""
from hashlib import sha256
from types import SimpleNamespace

import build123d as cad

from UI.model.component_graph import active_component_creation, valid_component_identity
from UI.model.component_sketch_scope import check_sketch_owner

OWNED_EXTRUDE_PROFILES = 'owned_extrude_profiles'
OWNED_EXTRUDE_PROFILES_ARCHIVE = 632
_ERROR = 'Component Extrude needs two to eight distinct closed profiles at a fixed distance in the same sketch.'


def owned_extrude_profile_keys(args):
    selections = args.get('profiles')
    if (not isinstance(selections, list) or not 2 <= len(selections) <= 8
            or any(not isinstance(row, dict) or 'sketch_id' in row
                   or not isinstance(row.get('profile_key'), str) or not row['profile_key'] for row in selections)):
        raise ValueError(_ERROR)
    keys = [row['profile_key'] for row in selections]
    if (len(set(keys)) != len(keys) or args.get('operation') != 'new_body'
            or args.get('extent', 'distance') != 'distance' or args.get('second_extent') not in (None, 'distance')
            or args.get('directional_all') or any(args.get(field) is not None for field in
                   ('thickness', 'curves', 'profile_faces', 'affected', 'target', 'start', 'second_target',
                    'component_extrude_target', 'extrude_cut_targets', 'extrude_intersect_targets'))):
        raise ValueError(_ERROR)
    return keys


def owned_extrude_record(args):
    record = args.get(OWNED_EXTRUDE_PROFILES)
    if (not isinstance(record, dict) or set(record) != {'component', 'occurrence', 'keys'}
            or not isinstance(record['component'], str) or not record['component']
            or not valid_component_identity(record['occurrence'])
            or record['keys'] != owned_extrude_profile_keys(args)):
        raise ValueError(_ERROR)
    return record


def checked_owned_extrude_names(feature, features, results, stock_names, base, actual_keys):
    record = owned_extrude_record(feature.parameters)
    prefix = SimpleNamespace(features=features, results=results,
                            feature_step=lambda identity: next((step for step in features if step.id == identity), None))
    source = prefix.feature_step(feature.input_id)
    owner = active_component_creation(prefix, record['occurrence'])
    if (source is None or source.kind != 'planar_sketch' or owner is None or owner[0] != record['component']
            or check_sketch_owner(source.parameters, features, results) != (record['component'], record['occurrence'])
            or list(actual_keys) != record['keys']):
        raise ValueError(_ERROR)
    stock = tuple(stock_names or ())
    if (len(stock) != (0 if base is None else len(base.solids()))
            or len(set(stock)) != len(stock) or not all(stock)):
        raise ValueError('Existing Extrude bodies need stable identities before creating independent profiles.')
    fresh = tuple(f'body:{feature.id}:profile:{sha256(key.encode("utf-8")).hexdigest()}' for key in actual_keys)
    if len(set((*stock, *fresh))) != len(stock) + len(fresh):
        raise ValueError(_ERROR)
    return (*stock, *fresh)


def separate_extrusion_tools(base, tools):
    """Keep one exact solid per source profile, in input order."""
    old = tuple(base.solids()) if base is not None else ()
    if any(len(tool.solids()) != 1 for tool in tools):
        raise ValueError('Each selected Extrude profile must produce one solid.')
    additions = tuple(tool.solids()[0] for tool in tools)
    for i, first in enumerate(additions):
        if any(first.distance_to(second) <= 1.e-7 for second in additions[i+1:]):
            raise ValueError('Selected profiles would produce touching or overlapping extrusion bodies.')
    ordered = (*old, *additions)
    part = cad.Part(ordered)
    actual = tuple(part.solids())
    if (not part.is_valid or len(actual) != len(ordered)
            or any(not a.wrapped.IsSame(b.wrapped) for a, b in zip(actual, ordered, strict=True))):
        raise ValueError('The independent Extrude bodies could not keep their original identities.')
    return part


def owned_extrude_profiles_archive_used(manifest):
    from UI.model.snapshot import _feature_records

    used = False
    for args in _feature_records(manifest, 'extrude'):
        if OWNED_EXTRUDE_PROFILES in args:
            owned_extrude_record(args)
            used = True
    return used


EDITABLE_OWNED_EXTRUDE_FIELDS = frozenset({
    'distance', 'offset', 'taper', 'symmetric', 'second_distance', 'second_extent', 'second_taper',
    'distance_measurement', 'reverse', 'start_offset_mode',
})
_OWNED_EDIT_ERROR = 'Keep the original component profiles when editing this independent extrusion.'


def owned_extrude_edit_recipe(original, proposed):
    """Replace only dimensional controls; do not replace the source or body lineage."""
    from dataclasses import replace

    record = owned_extrude_record(original.parameters)
    if (proposed.kind != 'extrude' or proposed.input_id != original.input_id
            or proposed.parameters.get('base_id') != original.parameters.get('base_id')
            or owned_extrude_profile_keys(proposed.parameters) != record['keys']):
        raise ValueError(_OWNED_EDIT_ERROR)
    args = {key: value for key, value in original.parameters.items() if key not in EDITABLE_OWNED_EXTRUDE_FIELDS}
    args.update({key: value for key, value in proposed.parameters.items() if key in EDITABLE_OWNED_EXTRUDE_FIELDS})
    owned_extrude_record(args)
    return replace(original, parameters=args)


def check_owned_extrude_history_edit(before, after, feature_id, occurrence):
    """Gate a dimensional edit at Root or in the original editable occurrence."""
    from UI.model.component_graph import component_occurrence_projection
    from UI.model.component_sketch_body_redefine import owned_body_consumer

    if before is None:
        return False
    original, edited = before.feature_step(feature_id), after.feature_step(feature_id)
    if original is None or edited is None or original.kind != 'extrude':
        return False
    try:
        record = owned_extrude_record(original.parameters)
        scope = record['component'], record['occurrence']
        if occurrence is not None and occurrence != scope[1]:
            return False
        owner = active_component_creation(before, scope[1])
        if owner is None or owner[0] != scope[0] or owned_extrude_edit_recipe(original, edited) != edited:
            return False
        sketch = before.feature_step(original.input_id)
        witness = owned_body_consumer(before, sketch, scope) if sketch is not None else None
        if witness is None or witness.step != original:
            return False
        baseline, revised = before.to_data(), after.to_data()
        edits = [i for i, row in enumerate(revised['features']) if row['id'] == feature_id]
        if len(edits) != 1 or len(baseline['features']) != len(revised['features']):
            return False
        index, = edits
        if baseline['features'][index]['id'] != feature_id:
            return False
        baseline['features'][index] = revised['features'][index]
        if (baseline != revised or before.results.keys() != after.results.keys()
                or before.blocked != after.blocked or before.link_issues != after.link_issues
                or before.body_names != after.body_names or before.latest_solid_id != after.latest_solid_id
                or component_occurrence_projection(before) != component_occurrence_projection(after)):
            return False
        old, new = before.results[feature_id].solids(), after.results[feature_id].solids()
        return (len(old) == len(new) and all(
            current.is_valid if i in witness.moving_slots else previous.wrapped.IsSame(current.wrapped)
            for i, (previous, current) in enumerate(zip(old, new, strict=True))))
    except (ValueError, RuntimeError, KeyError):
        return False
