"""Selected, exact root solids derived from reviewed local project revisions.

The live relationship owns only a saved revision and opaque source body
identities. No path or source project graph is stored in the receiving model.
"""

from copy import copy
from dataclasses import dataclass, replace
from hashlib import sha256
from io import BytesIO
import json
import math
import re

import build123d as cad

from UI.model.body_material import validate_body_material, validate_body_materials
from UI.model.component_graph import COMPONENT_KINDS, DETACHED_KIND, EXTERNAL_KIND, LINKED_KIND
from UI.model.external_component import read_source_bytes, validated_selection
from UI.model.derive_parameters import (
    PARAMETER_LINKS, PARAMETER_PIN_KIND, insert_parameter_links, parameter_rows, source_parameters, update_parameter_links,
    validate_revision_dependencies,
)

DERIVE_KIND = 'derive_solid'
DERIVED_LOCAL_KIND = 'derived_solid_local'
DERIVED_KINDS = (DERIVE_KIND, DERIVED_LOCAL_KIND)
_MAX_SELECTED = 16
_MAX_SOURCE_SOLIDS = 64
_MAX_CACHE = 4 * 1024 * 1024
_DIGEST = re.compile(r'[0-9a-f]{64}', re.ASCII)
_SLOT = re.compile(r'[0-9a-f]{24}', re.ASCII)


def _text(value, limit):
    return (isinstance(value, str) and 0 < len(value) <= limit and value.isprintable()
            and value == value.strip())


def _filename(value):
    return (_text(value, 180) and len(value) > 5 and value.lower().endswith('.fcad')
            and not any(char in value for char in '/\\:'))


def _valid_solid(body):
    return body.is_valid and math.isfinite(body.volume) and body.volume > 0


def _slot(identity):
    return sha256(identity.encode('utf-8')).hexdigest()[:24]


def _body_id(feature_id, slot):
    return f'body:{feature_id}:derived:{slot}'


@dataclass(frozen=True)
class DeriveBody:
    identity: str
    name: str
    shape: cad.Solid
    material: dict | None

    def parameters(self):
        from UI.model.legacy_conversion import encode_body

        return {'source_body': self.identity, 'slot': _slot(self.identity), 'name': self.name,
                'brep': encode_body(self.shape), 'material': self.material}


@dataclass(frozen=True)
class DeriveSource:
    basename: str
    revision: str
    bodies: tuple[DeriveBody, ...]
    graph_digest: str
    user_parameters: tuple = ()

    def select(self, identities):
        identities = tuple(identities)
        if not 1 <= len(identities) <= _MAX_SELECTED or len(set(identities)) != len(identities):
            raise ValueError('Select one to 16 unique bodies to derive.')
        lookup = {body.identity: body for body in self.bodies}
        if any(identity not in lookup for identity in identities):
            raise ValueError('The reviewed source is missing a selected body identity.')
        return tuple(lookup[identity] for identity in identities)


def derive_graph_digest(graph):
    data = json.dumps(graph.to_data(), sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    return sha256(data.encode('utf-8')).hexdigest()


def read_derive_source(path, destination_path=None):
    """Read an explicit local file once, never a graph-supplied path."""
    from UI.model.feature_graph import FeatureGraph
    from UI.model.derive_sketch import DERIVE_SKETCH_KIND
    from UI.model.snapshot import _snapshot_archive, validate_visibility

    source = validated_selection(path, destination_path)
    data = read_source_bytes(source)
    with _snapshot_archive(BytesIO(data)) as (manifest, _, archive):
        graph_data = manifest.get('feature_graph')
        if (not isinstance(graph_data, dict) or not isinstance(graph_data.get('features'), list)
                or manifest.get('has_current', True) is not True or 'current.brep' not in archive.namelist()
                or manifest.get('sketch_draft') or manifest.get('meshes')):
            raise ValueError('Derive needs a saved parametric source with complete root solids.')
        # Reject nested cross-document graphs regardless of suppression to
        # prevent implicit cycles and cached two-way dependency chains.
        if any(isinstance(step, dict) and step.get('kind') in
               (*COMPONENT_KINDS, EXTERNAL_KIND, DETACHED_KIND, LINKED_KIND, *DERIVED_KINDS, DERIVE_SKETCH_KIND, PARAMETER_PIN_KIND)
               for step in graph_data.get('features', ())):
            raise ValueError('Derive currently accepts a source without components or other derived links.')
        graph = FeatureGraph.from_data(graph_data)
        visibility = validate_visibility(manifest.get('visibility'))
    if any(step.id in graph.blocked and not step.suppressed for step in graph.features):
        raise ValueError('Resolve blocked source operations before deriving bodies.')
    solid = graph.latest_solid
    bodies = tuple(solid.solids()) if solid is not None else ()
    ids = tuple(graph.body_names.get(graph.latest_solid_id, ()))
    if (not 1 <= len(bodies) <= _MAX_SOURCE_SOLIDS or len(bodies) != len(ids)
            or any(not _text(identity, 4096) for identity in ids) or len(set(ids)) != len(ids)):
        raise ValueError('The source must have one to 64 root bodies with unique persistent identities.')
    names = {row['id']: row['name'] for row in visibility.get('body_labels', ()) if 'id' in row}
    if any(not _valid_solid(body) for body in bodies):
        raise ValueError('The source contains an invalid solid.')
    entries = tuple(DeriveBody(identity, names.get(identity, f'Body {i + 1}'), body, graph.body_material(i))
                    for i, (identity, body) in enumerate(zip(ids, bodies, strict=True)))
    return DeriveSource(source.name, sha256(data).hexdigest(), entries, derive_graph_digest(graph), source_parameters(graph))


def derive_arguments(feature):
    args = feature.parameters
    linked = feature.kind == DERIVE_KIND
    if (set(args) - ({PARAMETER_LINKS} if linked else set())
            != ({'basename', 'revision', 'members'} if linked else {'members'})):
        raise ValueError('Invalid derived solid data.')
    if linked and (not _filename(args['basename']) or not isinstance(args['revision'], str)
                   or not _DIGEST.fullmatch(args['revision'])):
        raise ValueError('Invalid derived source name or revision.')
    parameter_rows(args)
    members = args['members']
    if not isinstance(members, list) or not 1 <= len(members) <= _MAX_SELECTED:
        raise ValueError('Invalid derived body selection.')
    expected = {'slot', 'name', 'brep', 'source_body', 'material'} if linked else {'slot', 'name', 'brep'}
    slots, count = set(), 0
    for body in members:
        if not isinstance(body, dict) or set(body) != expected:
            raise ValueError('Invalid derived body entry.')
        slot, name, brep = body['slot'], body['name'], body['brep']
        if (not isinstance(slot, str) or not _SLOT.fullmatch(slot) or slot in slots
                or not _text(name, 128) or not isinstance(brep, str) or not brep):
            raise ValueError('Invalid derived body identity, label or geometry.')
        if linked:
            identity = body['source_body']
            if not _text(identity, 4096) or _slot(identity) != slot:
                raise ValueError('Derived body identity does not match its saved source.')
            if body['material'] is not None:
                validate_body_material(body['material'])
        slots.add(slot)
        count += len(brep)
    if count > _MAX_CACHE:
        raise ValueError('The selected derived solids exceed the 4 MiB exact cache limit.')
    return args


def build_derived_solid(feature, prefix, results, body_names):
    """Offline replay; merge no bodies and preserve destination world coordinates."""
    from UI.model.feature_graph import FeatureGraph
    from UI.model.legacy_conversion import decode_body

    args = derive_arguments(feature)
    upstream = FeatureGraph._solid_id(prefix, results, len(prefix))
    if feature.input_id != upstream:
        return None, (), 'The derived bodies no longer follow the active solid result.'
    originals = tuple(results[upstream].solids()) if upstream is not None else ()
    ids = tuple(body_names.get(upstream, ()))
    members = []
    added_ids = tuple(_body_id(feature.id, record['slot']) for record in args['members'])
    for record in args['members']:
        decoded = tuple(decode_body(record['brep']).solids())
        if len(decoded) != 1 or not _valid_solid(decoded[0]):
            raise ValueError('A derived body must be one valid exact solid.')
        members.append(decoded[0])
    expected = (*originals, *members)
    result = cad.Part(expected)
    actual = tuple(result.solids())
    if (len(ids) != len(originals) or set(ids).intersection(added_ids) or len(actual) != len(expected)
            or any(not a.is_same(b) for a, b in zip(actual, expected, strict=True))):
        raise ValueError('Derive could not preserve destination solid identities.')
    return result, (*ids, *added_ids), None


def _geometry_snapshot(feature):
    return tuple((row['slot'], row['brep']) for row in derive_arguments(feature)['members'])


def same_derived_geometry(new, old):
    if (new.kind not in DERIVED_KINDS or old.kind not in DERIVED_KINDS
            or (new.id, new.input_id, new.suppressed) != (old.id, old.input_id, old.suppressed)):
        return False
    return _geometry_snapshot(new) == _geometry_snapshot(old)


def derived_label(graph, identity):
    if not isinstance(identity, str) or ':derived:' not in identity:
        return None
    for step in graph._features:
        if step.kind in DERIVED_KINDS and step.id in graph.results:
            for member in step.parameters['members']:
                if _body_id(step.id, member['slot']) == identity:
                    return member['name'], step.id, step.kind == DERIVE_KIND
    return None


def derived_material(features, results, identity):
    if not isinstance(identity, str) or ':derived:' not in identity:
        return False, None
    for step in features:
        if step.kind == DERIVE_KIND and step.id in results:
            for member in step.parameters['members']:
                if _body_id(step.id, member['slot']) == identity:
                    return True, member['material']
    return False, None


def prepare_derive_insert(graph, source, selected, parameter_selections=()):
    from UI.model.feature_graph import Feature

    metadata, parameters = insert_parameter_links(graph, source, parameter_selections)
    feature = Feature.create('Insert Derive', DERIVE_KIND, {
        **metadata,
        'basename': source.basename, 'revision': source.revision,
        'members': [body.parameters() for body in source.select(selected)],
    }, graph.latest_solid_id)
    candidate = graph.inserting(len(graph.features), [feature], parameters=parameters)
    if feature.id not in candidate.results:
        raise ValueError(candidate.blocked.get(feature.id, 'Could not insert the selected derived bodies.'))
    return candidate, feature.id


def active_derive(graph, feature_id):
    feature = graph.feature_step(feature_id)
    if feature is None or feature.kind != DERIVE_KIND or feature.id not in graph.results:
        raise ValueError('Choose an active linked Derive step.')
    return feature


def review_derive_update(graph, feature_id, source):
    feature = active_derive(graph, feature_id)
    args = derive_arguments(feature)
    if args['basename'] != source.basename:
        raise ValueError('Choose a saved revision of the original Derive source.')
    original = args['members']
    selected = source.select(row['source_body'] for row in original)
    return feature, selected


def prepare_derive_update(graph, feature_id, source):
    feature, selected = review_derive_update(graph, feature_id, source)
    if feature.parameters['revision'] == source.revision:
        return graph
    from UI.model.feature_graph import FeatureGraph

    metadata, parameters = update_parameter_links(graph, feature.parameters, source)
    replacement = replace(feature, parameters={
        **metadata, 'basename': source.basename, 'revision': source.revision,
        'members': [body.parameters() for body in selected],
    })
    candidate = FeatureGraph([replacement if step.id == feature_id else step for step in graph.features],
                             parameters, previous=graph)
    if (feature_id not in candidate.results or set(candidate.blocked) - set(graph.blocked)
            or candidate.body_names[feature_id] != graph.body_names[feature_id]
            or candidate.body_names.get(candidate.latest_solid_id) != graph.body_names.get(graph.latest_solid_id)):
        raise ValueError('The new source revision would invalidate a derived body or downstream Timeline step.')
    validate_revision_dependencies(graph, candidate)
    return candidate


def prepare_derive_break(graph, feature_id):
    """Keep identical exact solids and replace source metadata with local data."""
    step = active_derive(graph, feature_id)
    args = derive_arguments(step)
    detached = replace(step, name='Local Derived Bodies', kind=DERIVED_LOCAL_KIND, parameters={
        'members': [{key: row[key] for key in ('slot', 'name', 'brep')} for row in args['members']],
    })
    candidate = graph.replacing(detached)
    if (candidate.results.get(feature_id) is not graph.results.get(feature_id)
            or candidate.latest_solid is not graph.latest_solid or candidate.blocked != graph.blocked):
        raise ValueError('Breaking the Derive link could not preserve current geometry and Timeline.')
    materials = dict(candidate._body_materials or {})
    for row in args['members']:
        name = _body_id(feature_id, row['slot'])
        if row['material'] is None:
            materials.pop(name, None)
        else:
            materials[name] = row['material']
    result = copy(candidate)
    result._body_materials = validate_body_materials(materials)
    return result
