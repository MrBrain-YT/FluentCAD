"""Reviewed local .fcad source revisions; graph replay never reads a source file."""

from dataclasses import dataclass, replace
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import os
import re
from uuid import uuid4

import build123d as cad

from UI.model.component_graph import (
    EXTERNAL_KIND, LINKED_KIND, valid_component_identity,
)
from UI.model.linked_occurrence import member_name
from UI.model.body_material import validate_body_material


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
    """Only a file chosen by the user is read, never a path carried by a project."""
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
    """Read exactly one explicitly picked file; ignore history/attachments."""
    from UI.model.feature_graph import FeatureGraph
    from UI.model.legacy_conversion import encode_body
    from UI.model.snapshot import _snapshot_archive

    source = validated_selection(path, parent_path)
    with source.open('rb') as file:
        data = file.read(_MAX_SOURCE_BYTES + 1)
    if not data or len(data) > _MAX_SOURCE_BYTES:
        raise ValueError('The selected source file exceeds the 16 MiB external reference limit.')
    with _snapshot_archive(BytesIO(data)) as (manifest, _read, archive):
        graph_data = manifest.get('feature_graph')
        if (not graph_data or manifest.get('has_current', True) is not True
                or 'current.brep' not in archive.namelist() or manifest.get('meshes')
                or manifest.get('sketch_draft')):
            raise ValueError('Save and finish a parametric solid source project before inserting it.')
        graph = FeatureGraph.from_data(graph_data)
    if any(step.kind in (EXTERNAL_KIND, LINKED_KIND, 'component_create', 'component_assign') for step in graph.features):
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
    return ExternalRevision(source.name, _digest_member_ids(ids), sha256(data).hexdigest(), tuple(members),
                            sum(body.volume for body in solids))


def _finite_vector(values, limit):
    return (isinstance(values, list) and len(values) == 3 and
            all(type(value) in (int, float) and -limit <= value <= limit for value in values))


def external_arguments(feature):
    args = feature.parameters
    keys = {'basename', 'source', 'revision', 'members', 'definition', 'occurrence', 'offset', 'angles'}
    if set(args) != keys:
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
    return args


def external_pose(args):
    location = cad.Pos(*args['offset']) * cad.Rotation(*args['angles'])
    matrix = location.wrapped.Transformation()
    return tuple(matrix.Value(row, column) for row in range(1, 4) for column in range(1, 5))


def external_member_ids(feature):
    return tuple(member_name(feature.id, member['id']) for member in feature.parameters['members'])


def build_external_component(feature, prefix, results, body_names):
    """Evaluate only the pinned exact BReps. Source paths never enter the graph."""
    from UI.model.feature_graph import FeatureGraph
    from UI.model.legacy_conversion import decode_body

    args = external_arguments(feature)
    parent = feature.input_id
    if parent != FeatureGraph._solid_id(prefix, results, len(prefix)):
        return None, (), 'The external component no longer follows the active solid result.'
    before = tuple(results[parent].solids()) if parent is not None else ()
    names = body_names.get(parent, ())
    if len(names) != len(before):
        raise ValueError('Could not identify the existing solid result.')
    pose = cad.Pos(*args['offset']) * cad.Rotation(*args['angles'])
    placed = []
    for member in args['members']:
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
            for member in step.parameters['members']:
                if member_name(step.id, member['id']) == body_id:
                    return True, member['material']
    return False, None
