"""Ownership checks for native, non-material component face partitions."""
import build123d as cad

from UI.model.boundary_fill_tool_options import tool_identity
from UI.model.component_datum_scope import read_datum_scope
from UI.model.component_extrude_scope import _members
from UI.model.component_graph import valid_component_identity
from UI.model.component_sketch_scope import read_sketch_scope
from UI.model.operation_geometry import resolve_operation_geometry
from UI.model.split_face import preserves_split_volume, split_face_selections, split_face_tools
from UI.model.split_face_groups import SPLIT_FACE_GROUPS
from UI.model.split_face_projected_edges import NATIVE_SPLIT_EDGE
from UI.model.transforms import body_index_for_face

COMPONENT_SPLIT_FACE = 'component_split_face_scope'
COMPONENT_SPLIT_FACE_ARCHIVE = 411
_MAX_REVIEWED_TARGETS = 64


def split_face_recipes(recipe):
    if SPLIT_FACE_GROUPS not in recipe:
        return (recipe,)
    groups = recipe[SPLIT_FACE_GROUPS]
    if set(recipe) != {SPLIT_FACE_GROUPS} or not isinstance(groups, list) or not groups:
        raise ValueError('Invalid reviewed component Split Face groups.')
    return tuple(groups)


def component_face_owner(record, feature, kind):
    if feature is None:
        return False
    expected = (record['component'], record['occurrence'])
    if kind == 'sketch':
        return feature.kind == 'planar_sketch' and read_sketch_scope(feature.parameters) == expected
    return (feature.kind == ('datum_axis' if kind == 'datum' else 'datum_plane')
            and read_datum_scope(feature.parameters) == expected)


def read_component_split_face(args):
    record = args.get(COMPONENT_SPLIT_FACE)
    if (not isinstance(record, dict) or set(record) != {'component', 'occurrence', 'targets'}
            or not isinstance(record['component'], str) or not 1 <= len(record['component']) <= 128
            or not valid_component_identity(record['occurrence'])):
        raise ValueError('Invalid component Split Face scope.')
    targets = record['targets']
    if (not isinstance(targets, list) or not 1 <= len(targets) <= _MAX_REVIEWED_TARGETS
            or any(not isinstance(value, str) or not 1 <= len(value) <= 4096 for value in targets)
            or targets != sorted(set(targets))):
        raise ValueError('Invalid component Split Face target identities.')
    recipe = {key: value for key, value in args.items() if key != COMPONENT_SPLIT_FACE}
    split_face_recipes(recipe)
    return record, recipe


def component_split_face_archive_used(manifest):
    from UI.model.snapshot import _feature_records

    found = False
    for args in _feature_records(manifest, 'split_face'):
        if COMPONENT_SPLIT_FACE in args:
            read_component_split_face(args)
            found = True
    return found


def _checked_selection(source, source_id, names, selection, kind, owned):
    if not isinstance(selection, dict) or not isinstance(selection.get('reference'), dict):
        raise ValueError('Component Split Face needs stable native face or edge references.')
    index, geometry = resolve_operation_geometry({**selection, 'kind': kind}, source, source_id, names)
    if kind == 'face':
        index = body_index_for_face(source, index)
    else:
        matches = [i for i, body in enumerate(source.solids()) if any(edge.is_same(geometry) for edge in body.edges())]
        index = matches[0] if len(matches) == 1 else None
    if index not in owned:
        raise ValueError('Every reviewed Split Face body must belong to the same component.')
    return index


def _checked_tool(prefix, record, source, source_id, names, tool, owned):
    kind = tool.get('kind')
    if kind == 'surface':
        raise ValueError('Component Split Face does not use a surface from outside its component.')
    if kind in ('face', NATIVE_SPLIT_EDGE, 'edge'):
        _checked_selection(source, source_id, names, tool, 'face' if kind == 'face' else 'edge', owned)
        return
    if kind in ('world', 'plane') and 'feature_id' not in tool:
        return
    identity = tool.get('feature_id')
    if (not isinstance(identity, str) or identity not in prefix.results
            or not component_face_owner(record, prefix.feature_step(identity), kind)):
        raise ValueError('Choose a sketch, axis or construction plane owned by the active component.')


def _review_scope(prefix, focus, recipe, source, source_id, names):
    owner, members = _members(prefix, focus['occurrence'], names, source)
    if owner != focus['component']:
        raise ValueError('The reviewed Split Face component owner changed.')
    owned = {index for index, _ in members}
    selected = set()
    for row in split_face_recipes(recipe):
        if not isinstance(row, dict):
            raise ValueError('Invalid reviewed component Split Face group.')
        for selection in split_face_selections(row):
            selected.add(_checked_selection(source, source_id, names, selection, 'face', owned))
        for tool in split_face_tools(row):
            _checked_tool(prefix, focus, source, source_id, names, tool_identity(tool), owned)
        if isinstance(axis := row.get('split_axis'), dict):
            _checked_tool(prefix, focus, source, source_id, names, axis, owned)
    if not selected:
        raise ValueError('Select at least one reviewed face owned by the active component.')
    return tuple(sorted(selected))


def pack_component_split_face(prefix, owner, occurrence, source, source_id, names, recipe):
    focus = {'component': owner, 'occurrence': occurrence}
    indices = _review_scope(prefix, focus, recipe, source, source_id, names)
    focus['targets'] = sorted(names[index] for index in indices)
    out = {**recipe, COMPONENT_SPLIT_FACE: focus}
    read_component_split_face(out)
    return out


def review_component_split_face(prefix, source, source_id, names, args):
    record, recipe = read_component_split_face(args)
    indices = _review_scope(prefix, record, recipe, source, source_id, names)
    if sorted(names[index] for index in indices) != record['targets']:
        raise ValueError('The saved Split Face target identities no longer match the reviewed faces.')
    return indices, recipe


def certify_component_split_face(source, result, names, indices):
    original, divided = tuple(source.solids()), tuple(result.solids())
    selected = set(indices)
    if (len(divided) != len(original) or not result.is_valid
            or any(not a.is_same(b) for i, (a, b) in enumerate(zip(original, divided, strict=True)) if i not in selected)):
        raise ValueError('Component Split Face could not preserve every unrelated native body.')
    for index in selected:
        old, new = original[index], divided[index]
        if (len(new.faces()) <= len(old.faces())
                or not preserves_split_volume(old, new,
                    adaptive=any(face.geom_type in (cad.GeomType.BEZIER, cad.GeomType.BSPLINE) for face in old.faces()),
                    abs_tol=1.e-7, rel_tol=2.e-7)):
            raise ValueError('Each reviewed component body must gain a face without changing volume.')
    return tuple(names[index] for index in indices)
