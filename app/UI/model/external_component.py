"""Reviewed local .fcad source revisions; graph replay never reads a source file."""

from collections import defaultdict
from dataclasses import dataclass, replace
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import os
import re
from uuid import uuid4

import build123d as cad

from UI.model.component_graph import (
    COMPONENT_PROPERTIES, DETACHED_KIND, EXTERNAL_KIND, LINKED_KIND, component_property_values, valid_component_identity,
)
from UI.model.linked_occurrence import member_name
from UI.model.body_material import validate_body_material


PRESERVED_EXTERNAL_MEMBERS='preserved_external_members'
PRESERVED_EXTERNAL_ARCHIVE=406

_MAX_SOURCE_BYTES = 16 * 1024 * 1024
_MAX_CACHE_CHARS = 4 * 1024 * 1024
_MAX_BODIES = 32
_SHA = re.compile(r'[0-9a-f]{64}', re.ASCII)
_REMOTE_NAMES = ('//', '\\\\')


def _digest_member_ids(identities):
    ordered = sorted(identities)
    return sha256('\0'.join(ordered).encode('utf-8')).hexdigest()


def _is_name(value):
    return (isinstance(value, str) and 6 <= len(value) <= 180 and value.lower().endswith('.fcad')
            and value.isprintable() and not any(char in value for char in '/\\:') and value == value.strip())


@dataclass(frozen=True)
class ExternalRevision:
    basename: str
    source: str
    revision: str
    members: tuple
    volume: float

    def parameters(self):
        return {
            'basename': self.basename, 'source': self.source, 'revision': self.revision,
            'members': [dict(item) for item in self.members],
        }


def validated_selection(path, parent_path=None):
    """Validate an explicit or explicitly remembered local source, never a model-carried path."""
    raw = os.fspath(path)
    path = Path(raw)
    if (not path.is_absolute() or raw.startswith(_REMOTE_NAMES) or not _is_name(path.name)):
        raise ValueError('Choose a local .fcad source file.')
    if os.name == 'nt':
        from ctypes import windll
        if windll.kernel32.GetDriveTypeW(path.anchor) not in (2, 3, 5, 6):
            raise ValueError('Choose a source on a local drive.')
    if path.is_symlink():
        raise ValueError('Choose the source file itself, not a symbolic link.')
    source = path.resolve(strict=True)
    if str(source).startswith(_REMOTE_NAMES) or not source.is_file():
        raise ValueError('Choose a local .fcad source file.')
    if parent_path is not None:
        parent = Path(parent_path)
        if source == parent.resolve() or parent.exists() and source.samefile(parent):
            raise ValueError('A project cannot reference itself.')
    return source


def read_external_revision(path, parent_path=None):
    """Read one caller-reviewed local source; ignore history and attachments."""
    source = validated_selection(path, parent_path)
    return revision_from_bytes(source.name, read_source_bytes(source))


def read_source_bytes(source):
    with source.open('rb') as file:
        data = file.read(_MAX_SOURCE_BYTES + 1)
    if not data or len(data) > _MAX_SOURCE_BYTES:
        raise ValueError('The selected source file exceeds the 16 MiB external reference limit.')
    return data


def revision_from_bytes(basename, data):
    """Validate an already read snapshot; never opens a stored path."""
    from UI.model.feature_graph import FeatureGraph
    from UI.model.snapshot import _snapshot_archive

    if not _is_name(basename) or not 0 < len(data) <= _MAX_SOURCE_BYTES:
        raise ValueError('Invalid external source name or snapshot size.')
    with _snapshot_archive(BytesIO(data)) as (manifest, _read, archive):
        graph_data = manifest.get('feature_graph')
        if (not graph_data or manifest.get('has_current', True) is not True
                or 'current.brep' not in archive.namelist() or manifest.get('meshes')
                or manifest.get('sketch_draft')):
            raise ValueError('Save and finish a parametric solid source project before inserting it.')
        graph = FeatureGraph.from_data(graph_data)
    return revision_from_graph(basename, data, graph)


def revision_from_graph(basename, data, graph):
    from UI.model.derive_solid import DERIVED_KINDS
    from UI.model.derive_sketch import DERIVE_SKETCH_KIND
    from UI.model.derive_parameters import PARAMETER_PIN_KIND
    from UI.model.legacy_conversion import encode_body

    if any(step.kind in (EXTERNAL_KIND, DETACHED_KIND, LINKED_KIND, *DERIVED_KINDS, DERIVE_SKETCH_KIND, PARAMETER_PIN_KIND,
                          'component_create', 'component_assign') for step in graph.features):
        raise ValueError('The first external component workflow accepts only simple source designs with root solids.')
    if any(step.id in graph.blocked and not step.suppressed for step in graph.features):
        raise ValueError('Resolve blocked operations in the source design, then save it.')
    shape = graph.latest_solid
    solids = tuple(shape.solids()) if shape is not None else ()
    ids = graph.body_names.get(graph.latest_solid_id, ())
    if (not 1 <= len(solids) <= _MAX_BODIES or len(solids) != len(ids) or
            any(not item for item in ids) or len(set(ids)) != len(ids)):
        raise ValueError('The source must have one to 32 root solids with unique persistent identities.')
    members = []
    cached_chars = 0
    for index, (identity, body) in enumerate(zip(ids, solids, strict=True)):
        if not body.is_valid or body.volume <= 0:
            raise ValueError('The source contains an invalid solid.')
        encoded = encode_body(body)
        cached_chars += len(encoded)
        if cached_chars > _MAX_CACHE_CHARS:
            raise ValueError('The exact linked geometry exceeds the 4 MiB cache limit.')
        material = graph.body_material(index)
        members.append({'id': identity, 'brep': encoded, 'material': material})
    members.sort(key=lambda item: item['id'])
    return ExternalRevision(basename, _digest_member_ids(ids), sha256(data).hexdigest(), tuple(members),
                            sum(body.volume for body in solids))


def _finite_vector(values, limit):
    return (isinstance(values, list) and len(values) == 3 and
            all(type(value) in (int, float) and -limit <= value <= limit for value in values))


def external_arguments(feature):
    args = feature.parameters
    keys = {'basename', 'source', 'revision', 'members', 'definition', 'occurrence', 'offset', 'angles'}
    if set(args)-{PRESERVED_EXTERNAL_MEMBERS} != keys:
        raise ValueError('Invalid external component data.')
    definition, occurrence = args['definition'], args['occurrence']
    if (not _is_name(args['basename']) or
            any(not isinstance(args[key], str) or _SHA.fullmatch(args[key]) is None for key in ('source', 'revision')) or
            not valid_component_identity(definition) or not valid_component_identity(occurrence)
            or definition == occurrence or not _finite_vector(args['offset'], 1.e6)
            or not _finite_vector(args['angles'], 360.)):
        raise ValueError('Invalid external component identity, revision or position.')
    members = args['members']
    if not isinstance(members, list) or not 1 <= len(members) <= _MAX_BODIES:
        raise ValueError('Invalid external component member list.')
    ids, chars = [], 0
    for member in members:
        if not isinstance(member, dict) or set(member) != {'id', 'brep', 'material'}:
            raise ValueError('Invalid external member.')
        identity, brep = member['id'], member['brep']
        if (not isinstance(identity, str) or not 1 <= len(identity) <= 4096
                or not identity.isprintable() or not isinstance(brep, str) or not brep):
            raise ValueError('Invalid external member identity or geometry.')
        ids.append(identity)
        chars += len(brep)
        if member['material'] is not None:
            validate_body_material(member['material'])
    if ids != sorted(set(ids)) or chars > _MAX_CACHE_CHARS or _digest_member_ids(ids) != args['source']:
        raise ValueError('External component membership does not match its saved source.')
    if PRESERVED_EXTERNAL_MEMBERS in args:
        aliases=args[PRESERVED_EXTERNAL_MEMBERS]
        if (not isinstance(aliases,list) or len(aliases)!=len(ids)
                or any(not isinstance(row,dict) or set(row)!={'source','placement'}
                       or any(not isinstance(row[key],str) or not 1<=len(row[key])<=4096 or not row[key].isprintable()
                              for key in ('source','placement')) for row in aliases)
                or {row['source'] for row in aliases}!=set(ids)
                or len({row['placement'] for row in aliases})!=len(ids)):
            raise ValueError('Invalid preserved external member correspondence.')
    return args


def detached_arguments(feature):
    args = feature.parameters
    required = {'name', 'definition', 'occurrence', 'members', 'offset', 'angles'}
    if not required <= args.keys() <= required | COMPONENT_PROPERTIES:
        raise ValueError('Invalid detached component data.')
    if (not isinstance(args['name'], str) or not 1 <= len(args['name']) <= 80 or not args['name'].isprintable()
            or any(not valid_component_identity(args[key]) for key in ('definition', 'occurrence'))
            or args['definition'] == args['occurrence'] or not _finite_vector(args['offset'], 1.e6)
            or not _finite_vector(args['angles'], 360.)):
        raise ValueError('Invalid detached component name, identity or position.')
    component_property_values(args.get('part_number', ''), args.get('description', ''))
    members = args['members']
    if not isinstance(members, list) or not 1 <= len(members) <= _MAX_BODIES:
        raise ValueError('Invalid detached member list.')
    ids, size = set(), 0
    prefix = f'body:{feature.id}:linked:'
    for item in members:
        if not isinstance(item, dict) or set(item) != {'id', 'brep'}:
            raise ValueError('Invalid detached component member.')
        identity, brep = item['id'], item['brep']
        if (not isinstance(identity, str) or not identity.startswith(prefix)
                or re.fullmatch(r'[0-9a-f]{24}', identity[len(prefix):]) is None or identity in ids
                or not isinstance(brep, str) or not brep):
            raise ValueError('Invalid detached component member identity or geometry.')
        ids.add(identity)
        size += len(brep)
    if size > _MAX_CACHE_CHARS:
        raise ValueError('The detached geometry exceeds the component cache limit.')
    return args


def external_pose(args):
    location = cad.Pos(*args['offset']) * cad.Rotation(*args['angles'])
    matrix = location.wrapped.Transformation()
    return tuple(matrix.Value(row, column) for row in range(1, 4) for column in range(1, 5))


def _placement_members(feature):
    args=feature.parameters
    if feature.kind==DETACHED_KIND or PRESERVED_EXTERNAL_MEMBERS not in args:
        return tuple((member['id'],member) for member in args['members'])
    lookup={member['id']:member for member in args['members']}
    return tuple((entry['placement'],lookup[entry['source']]) for entry in args[PRESERVED_EXTERNAL_MEMBERS])


def external_member_ids(feature):
    if feature.kind == DETACHED_KIND:
        return tuple(member['id'] for member in feature.parameters['members'])
    return tuple(member_name(feature.id,identity) for identity,_ in _placement_members(feature))


def preserved_external_archive_used(manifest):
    from UI.model.snapshot import _feature_records
    return any(PRESERVED_EXTERNAL_MEMBERS in args for args in _feature_records(manifest,EXTERNAL_KIND))


def same_component_placement_geometry(new, old):
    # Dropping the live protection or changing detached metadata cannot
    # invalidate an already valid cached suffix. The reverse (reattachment)
    # deliberately replays all dependent steps.
    if (new.kind != DETACHED_KIND or old.kind not in (EXTERNAL_KIND, DETACHED_KIND)
            or (new.id, new.input_id, new.suppressed) != (old.id, old.input_id, old.suppressed)):
        return False
    if any(new.parameters[key] != old.parameters[key] for key in ('offset', 'angles')):
        return False
    return (external_member_ids(new) == external_member_ids(old) and
            [member['brep'] for _,member in _placement_members(new)] == [member['brep'] for _,member in _placement_members(old)])


def build_external_component(feature, prefix, results, body_names):
    """Evaluate only the pinned exact BReps. Source paths never enter the graph."""
    from UI.model.feature_graph import FeatureGraph
    from UI.model.legacy_conversion import decode_body

    args = external_arguments(feature) if feature.kind == EXTERNAL_KIND else detached_arguments(feature)
    parent = feature.input_id
    if parent != FeatureGraph._solid_id(prefix, results, len(prefix)):
        return None, (), 'The external component no longer follows the active solid result.'
    before = tuple(results[parent].solids()) if parent is not None else ()
    names = body_names.get(parent, ())
    if len(names) != len(before):
        raise ValueError('Could not identify the existing solid result.')
    pose = cad.Pos(*args['offset']) * cad.Rotation(*args['angles'])
    placed = []
    for _,member in _placement_members(feature):
        solids = tuple(decode_body(member['brep']).solids())
        if len(solids) != 1 or not solids[0].is_valid or solids[0].volume <= 0:
            raise ValueError('An external member must be one valid exact solid.')
        placed.append(solids[0].moved(pose))
    part = cad.Part([*before, *placed])
    expected = (*before, *placed)
    actual = tuple(part.solids())
    added = external_member_ids(feature)
    if (len(set(added)) != len(added) or set(added).intersection(names) or len(actual) != len(expected)
            or any(not a.is_same(b) for a, b in zip(actual, expected, strict=True))):
        raise ValueError('External insertion could not preserve the existing solid identities.')
    return part, (*names, *added), None


def prepare_external_insert(graph, revision, offsets, angles):
    from UI.model.feature_graph import Feature

    feature = Feature.create('Insert External Component', EXTERNAL_KIND, {
        **revision.parameters(), 'definition': uuid4().hex, 'occurrence': uuid4().hex,
        'offset': list(offsets), 'angles': list(angles),
    }, graph.latest_solid_id)
    candidate = graph.inserting(len(graph.features), [feature])
    if feature.id not in candidate.results:
        raise ValueError(candidate.blocked.get(feature.id, 'Could not insert the external component.'))
    return candidate, feature.id


def require_same_source(step, revision):
    args = external_arguments(step)
    if revision.basename != args['basename'] or revision.source != args['source']:
        raise ValueError('The selected file does not match this external component and its reviewed solid identities.')


def _active_external(graph, key):
    saved = graph.feature_step(key)
    if saved is None or saved.kind != EXTERNAL_KIND or key not in graph.results:
        raise ValueError('Choose an active external component.')
    return saved


def _replace_active(graph, saved, args):
    if args == saved.parameters:
        return graph
    candidate = graph.replacing(replace(saved, parameters=args))
    if saved.id not in candidate.results or set(candidate.blocked) - set(graph.blocked):
        raise ValueError('The revised external component would block an existing Timeline step.')
    return candidate


def prepare_external_update(graph, key, revision):
    saved = _active_external(graph, key)
    require_same_source(saved, revision)
    if saved.parameters['revision'] == revision.revision:
        return graph
    return _replace_active(graph, saved, {**saved.parameters, **revision.parameters()})


def edit_external_position(graph, key, offsets, angles):
    saved = _active_external(graph, key)
    return _replace_active(graph, saved, {**saved.parameters, 'offset': list(offsets), 'angles': list(angles)})


def external_material(features, results, body_id):
    for step in features:
        if step.kind == EXTERNAL_KIND and step.id in results:
            for identity,member in _placement_members(step):
                if member_name(step.id,identity) == body_id:
                    return True, member['material']
    return False, None


def prepare_external_break_link(graph, key):
    """Replace the pinned link with a true local definition at the same step."""
    saved = _active_external(graph, key)
    args = external_arguments(saved)
    ids = external_member_ids(saved)
    detached = replace(saved, kind=DETACHED_KIND, name='Local Component from External', parameters={
        'name': args['basename'][:-5][:80],
        'definition': args['definition'], 'occurrence': args['occurrence'],
        'offset': list(args['offset']), 'angles': list(args['angles']),
        'members': [{'id': identity, 'brep': member['brep']}
                    for identity, member in zip(ids,(member for _,member in _placement_members(saved)),strict=True)],
    })
    candidate = graph.replacing(detached)
    if (candidate.latest_solid is not graph.latest_solid or candidate.results.get(key) is not graph.results.get(key)
            or set(candidate.blocked) != set(graph.blocked)):
        raise ValueError('Break Link could not preserve the exact current geometry and history.')
    names = candidate.body_names.get(candidate.latest_solid_id, ())
    for identity, member in zip(ids,(member for _,member in _placement_members(saved)),strict=True):
        if names.count(identity) != 1:
            raise ValueError('Break Link could not preserve a uniquely identified local body.')
        candidate = candidate.edit_body_material([names.index(identity)], member['material'])
    return candidate


def prepare_chosen_external_revision(graph, key, revision):
    """A user-picked saved copy may use a different filename, not a different source."""
    saved = _active_external(graph, key)
    if revision.source != saved.parameters['source']:
        raise ValueError('This saved revision does not match the reviewed source bodies.')
    return prepare_external_update(graph, key, replace(revision, basename=saved.parameters['basename']))


def _compatible_placement(saved,revision):
    """Match exact native solids bijectively and retain assembly body names."""
    old=_placement_members(saved)
    members=tuple(revision.members)
    if len(old)!=len(members):
        return None
    correspondence=[]
    used=set()
    for placement,previous in old:
        matches=[new for new in members if new['brep']==previous['brep']]
        if len(matches)!=1 or matches[0]['id'] in used:
            return None
        source=matches[0]['id']
        used.add(source)
        correspondence.append({'source':source,'placement':placement})
    return correspondence


def _terminal_replacement_placement(saved, revision):
    """Reuse only bijectively identical members, even when other bodies are replaced."""
    old = _placement_members(saved)
    prior_shapes, new_shapes = defaultdict(list), defaultdict(list)
    for placement, member in old:
        prior_shapes[member['brep']].append(placement)
    for member in revision.members:
        new_shapes[member['brep']].append(member['id'])
    reserved = {member_name(saved.id, placement) for placement, _ in old}
    assigned, used, retained = [], set(), set()
    for placement, member in old:
        prior_matches = prior_shapes[member['brep']]
        next_matches = new_shapes[member['brep']]
        if len(prior_matches) == len(next_matches) == 1:
            source, = next_matches
            assigned.append({'source': source, 'placement': placement})
            used.add(source)
            retained.add(member_name(saved.id, placement))
    for index, member in enumerate(revision.members):
        source = member['id']
        if source in used:
            continue
        placement = source
        for counter in range(2 * _MAX_BODIES + 1):
            identity = member_name(saved.id, placement)
            if identity not in reserved:
                break
            placement = f"replacement-{revision.revision}-{index}-{counter}"
        else:
            raise ValueError('The replacement could not allocate a distinct body identity.')
        reserved.add(identity)
        assigned.append({'source': source, 'placement': placement})
    if all(row['source'] == row['placement'] for row in assigned) and [
            row['source'] for row in assigned] == [member['id'] for member in revision.members]:
        return None, retained
    return assigned, retained


def prepare_external_replacement(graph,key,revision):
    """Replace a pinned file, preserving exact assembly slots if needed."""
    saved=_active_external(graph,key)
    if saved.parameters['source']==revision.source:
        raise ValueError('This is another revision of the same source. Choose a saved revision instead.')
    terminal=graph.features[-1].id==key and graph.latest_solid_id==key
    args={**saved.parameters,**revision.parameters()}
    args.pop(PRESERVED_EXTERNAL_MEMBERS,None)
    reviewed_suffix = None
    if terminal:
        aliases, retained = _terminal_replacement_placement(saved, revision)
    else:
        aliases = _compatible_placement(saved, revision)
        if aliases is None:
            from UI.model.external_replacement_stock_suffix import independent_suffix, verify_suffix

            aliases, retained = _terminal_replacement_placement(saved, revision)
            reviewed_suffix = independent_suffix(graph, saved, retained) if retained else None
            if reviewed_suffix is None:
                raise ValueError('A changed replacement requires a terminal external component with no dependents; '
                                 'keep the exact native solid members to preserve later steps.')
    if aliases is not None:
        args[PRESERVED_EXTERNAL_MEMBERS] = aliases
    candidate=_replace_active(graph,saved,args)
    if saved.input_id is not None and candidate.results.get(saved.input_id) is not graph.results.get(saved.input_id):
        raise ValueError('Replace could not preserve the unrelated solid result.')
    if terminal:
        if candidate.latest_solid_id!=key:
            raise ValueError('Replace could not preserve the unrelated solid result.')
        repaired = candidate.feature_step(key)
        new_slots = external_member_ids(repaired)
        old_slots = external_member_ids(saved)
        if (len(set(new_slots)) != len(new_slots) or set(new_slots).intersection(old_slots) != retained
                or tuple(name for name in new_slots if name in retained) !=
                tuple(name for name in old_slots if name in retained)):
            raise ValueError('The replacement changed a reviewed body identity or dependent link.')
    elif reviewed_suffix is not None:
        if not verify_suffix(graph, candidate, saved, reviewed_suffix, retained):
            raise ValueError('The replacement changed a reviewed body identity or dependent link.')
    else:
        suffix=[step.id for step in graph.features[next(i for i,s in enumerate(graph.features) if s.id==key):]]
        if (candidate.latest_solid_id!=graph.latest_solid_id or candidate.blocked!=graph.blocked
                or any(candidate.body_names.get(identity)!=graph.body_names.get(identity)
                       or candidate.link_issues.get(identity)!=graph.link_issues.get(identity)
                       or candidate.reviewed_touched.get(identity)!=graph.reviewed_touched.get(identity)
                       for identity in suffix)):
            raise ValueError('The replacement changed a reviewed body identity or dependent link.')
    return candidate
