"""Associative mirrored definitions of independent, exact local components."""

from dataclasses import replace
from math import isfinite
from types import SimpleNamespace
from uuid import uuid4

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.Bnd import Bnd_Box

from UI.model.component_graph import (COMPONENT_MIRROR_KIND, ComponentCreation, ComponentDefinition,
                                      ComponentOccurrence, component_occurrence_projection, valid_component_identity)
from UI.model.entity_mirror import (VOLUME_TOLERANCE, mirrored_body_name, reflect_region, resolve_mirror_plane,
                                    support_dependencies)
from UI.model.linked_occurrence import _source_members
from UI.model.native_face_pattern import _boolean, _volume


LIMIT = 16


def mirror_arguments(feature):
    args = feature.parameters
    if (feature.input_id is None or set(args) != {'component', 'original', 'source_definition',
                                                   'definition', 'occurrence', 'name', 'members', 'support', 'offset'}
            or not isinstance(args['component'], str) or not 1 <= len(args['component']) <= 128
            or not all(valid_component_identity(args[key]) for key in
                       ('original', 'source_definition', 'definition', 'occurrence'))
            or len({args[key] for key in ('original', 'source_definition', 'definition', 'occurrence')}) != 4
            or not isinstance(args['name'], str) or not 1 <= len(args['name'].strip()) <= 80
            or not args['name'].strip().isprintable()
            or not isinstance(members := args['members'], list) or not 1 <= len(members) <= LIMIT
            or any(not isinstance(member, str) or not 1 <= len(member) <= 4096 for member in members)
            or len(set(members)) != len(members)
            or not isinstance(args['support'], dict) or args['support'].get('kind') not in ('world', 'plane', 'face')):
        raise ValueError('Invalid associative component mirror data.')
    support_ids = support_dependencies(args['support'])
    if args['support']['kind'] == 'face' and support_ids != {feature.input_id}:
        raise ValueError('The mirror face must belong to the component mirror input model.')
    return args


def mirrored_occurrence(feature):
    args = feature.parameters
    definition = ComponentDefinition(args['definition'], args['name'].strip())
    return ComponentCreation(definition, ComponentOccurrence(args['occurrence'], definition.identity))


def component_mirror_members(feature):
    return tuple(mirrored_body_name(feature.id, identity) for identity in feature.parameters['members'])


def _independent_record(key, records, prefix):
    record = records.get(key)
    if (record is None or record.occurrence.owner_definition_id is not None
            or not any(step.id == key and step.kind == 'component_create' for step in prefix)
            or any(r.occurrence.owner_definition_id == record.definition.identity for r in records.values())
            or sum(r.definition.identity == record.definition.identity for r in records.values()) != 1):
        raise ValueError('Select one original independent local root component with no linked or nested copies.')
    return record


def _bounds(body):
    bounds = Bnd_Box()
    BRepBndLib.AddOptimal_s(body.wrapped, bounds, False, False)
    return bounds.Get()


def _copy(body):
    copier = BRepBuilderAPI_Copy(body.wrapped, True, False)
    if not copier.IsDone():
        raise ValueError('Could not copy the source topology without changing its visual cache.')
    return cad.Solid(copier.Shape())


def _overlap(first, bounds_a, second, bounds_b):
    if any(max(bounds_a[i], bounds_b[i]) > min(bounds_a[i + 3], bounds_b[i + 3]) + 1.e-7 for i in range(3)):
        return False
    return _volume(_boolean(BRepAlgoAPI_Common, _copy(first), _copy(second))) > VOLUME_TOLERANCE


def build_component_mirror(feature, prefix, results, names, number):
    from UI.model.feature_graph import FeatureGraph

    args = mirror_arguments(feature)
    source_id = feature.input_id
    if source_id != FeatureGraph._solid_id(prefix, results, len(prefix)):
        return None, (), 'The component mirror no longer follows the active solid state.'
    records, _, ownership = component_occurrence_projection(SimpleNamespace(features=prefix, results=results))
    originals = tuple(results[source_id].solids())
    source_names = names[source_id]
    try:
        record = _independent_record(args['component'], records, prefix)
        if (record.occurrence.identity, record.definition.identity) != (args['original'], args['source_definition']):
            raise ValueError('The original component identity changed.')
        owned = _source_members(record, ownership, source_names, originals, records=records)
        if set(owned) != set(args['members']):
            raise ValueError('The original component membership changed. Create the mirror again.')
    except ValueError as exc:
        return None, (), str(exc)
    if support_dependencies(args['support']) - results.keys():
        return None, (), 'The selected mirror plane is suppressed or blocked.'
    offset = number(args['offset'])
    if not isfinite(offset) or abs(offset) > 1.e6:
        raise ValueError('Enter a finite component mirror plane offset.')
    plane = resolve_mirror_plane(args['support'], offset, results, names, lambda value: value)
    geometry, bounds = [], []
    original_bounds = tuple(_bounds(body) for body in originals)
    for identity in args['members']:
        mirrored = reflect_region(_copy(owned[identity]), plane)
        if mirrored.wrapped.IsPartner(owned[identity].wrapped):
            raise ValueError('The reflected shape must have independent exact topology.')
        extent = _bounds(mirrored)
        if any(_overlap(mirrored, extent, body, box)
               for body, box in zip((*originals, *geometry), (*original_bounds, *bounds), strict=True)):
            raise ValueError('A reflected component body overlaps another body; choose a different mirror plane.')
        geometry.append(mirrored)
        bounds.append(extent)
    ordered = (*originals, *geometry)
    model = cad.Part(ordered)
    combined = tuple(model.solids())
    new = (*source_names, *component_mirror_members(feature))
    if (len(combined) != len(ordered) or any(not a.is_same(b) for a, b in zip(combined, ordered, strict=True))
            or len(set(new)) != len(combined)):
        raise ValueError('The reflected component did not preserve the exact body identities.')
    return model, new, None


def component_mirror_face_support(graph, index):
    from UI.model.geometry_references import make_reference

    shape, identity = graph.latest_solid, graph.latest_solid_id
    if (shape is None or type(index) is not int or not 0 <= index < len(faces := shape.faces())
            or faces[index].geom_type != cad.GeomType.PLANE):
        raise ValueError('Choose a planar solid face for the component mirror.')
    ref = make_reference(identity, shape, 'face', index, graph.body_names.get(identity), body_frame=True)
    if ref.get('version') != 3 or ref.get('body_frame') is not True:
        raise ValueError('The mirror face needs a unique stable body identity.')
    ref['track_survivors'] = False
    return {'kind': 'face', 'reference': ref}


def prepare_component_mirror(graph, occurrence, name, support, offset):
    from UI.model.feature_graph import Feature

    if graph is None or graph.latest_solid is None:
        raise ValueError('Open a design with an independent component to mirror.')
    records, _, ownership = component_occurrence_projection(graph)
    key = next((identity for identity, record in records.items() if record.occurrence.identity == occurrence), None)
    record = _independent_record(key, records, graph.features)
    source_id = graph.latest_solid_id
    members = _source_members(record, ownership, graph.body_names[source_id], graph.latest_solid.solids(), records=records)
    if len(members) > LIMIT:
        raise ValueError('A component mirror supports up to 16 owned solid bodies.')
    feature = Feature.create('Mirror Component', COMPONENT_MIRROR_KIND,
                             {'component': key, 'original': occurrence, 'source_definition': record.definition.identity,
                              'definition': uuid4().hex, 'occurrence': uuid4().hex, 'name': name, 'members': list(members),
                              'support': support, 'offset': offset}, source_id)
    candidate = graph.inserting(len(graph.features), [feature])
    if feature.id not in candidate.results:
        raise ValueError(candidate.blocked.get(feature.id, 'The mirrored component could not be rebuilt.'))
    return candidate, feature.id



def edit_component_mirror(graph, identity, name, support, offset):
    """Update only editable placement fields; preserve source and copy ownership IDs."""
    prior = graph.feature_step(identity)
    if prior is None or prior.kind != COMPONENT_MIRROR_KIND or prior.suppressed:
        raise ValueError('The mirrored component is unavailable.')
    step = replace(prior, parameters={**prior.parameters, 'name': name, 'support': support, 'offset': offset})
    candidate = graph.replacing(step)
    if identity not in candidate.results:
        raise ValueError(candidate.blocked.get(identity, 'The mirrored component could not be rebuilt.'))
    if set(candidate.blocked) - set(graph.blocked):
        raise ValueError('A dependent feature would be unavailable.')
    return candidate, identity
