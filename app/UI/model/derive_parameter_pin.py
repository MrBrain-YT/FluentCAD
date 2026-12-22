"""Non-geometric Derive: explicitly selected user parameter constants only.

A source must have a persistent native feature witness; a newer revision must
retain that witness. The filename and parameter names alone do not identify
a design. No stored path is followed, and no source geometry is copied.
"""
from dataclasses import dataclass, replace
from hashlib import sha256
from io import BytesIO

from UI.model.derive_parameters import (
    PARAMETER_LINKS, PARAMETER_PIN_KIND, insert_parameter_links, parameter_rows,
    source_parameters, update_parameter_links, validate_revision_dependencies,
)
from UI.model.external_component import read_source_bytes, validated_selection


@dataclass(frozen=True)
class ParameterSource:
    basename: str
    revision: str
    witnesses: tuple
    user_parameters: tuple


@dataclass(frozen=True)
class ParameterPin:
    aliases: tuple


def _check_witness(witness):
    from UI.model.derive_solid import _text

    if (not isinstance(witness, (tuple, list)) or len(witness) != 2
            or not all(_text(value, 128) for value in witness)):
        raise ValueError('Invalid native source feature witness.')
    return tuple(witness)


def pin_arguments(feature):
    from UI.model.derive_solid import _DIGEST, _filename

    args = feature.parameters
    if (feature.kind != PARAMETER_PIN_KIND or feature.input_id is not None
            or set(args) != {'basename', 'revision', 'witness', PARAMETER_LINKS}
            or not _filename(args['basename']) or not isinstance(args['revision'], str)
            or not _DIGEST.fullmatch(args['revision'])):
        raise ValueError('Invalid derived parameter source or revision.')
    _check_witness(args['witness'])
    return parameter_rows(args)


def build_parameter_pin(feature):
    return ParameterPin(tuple(row['alias'] for row in pin_arguments(feature)))


def read_parameter_source(path, destination_path=None):
    """Review only an explicitly chosen completed native project."""
    from UI.model.component_graph import COMPONENT_KINDS, DETACHED_KIND, EXTERNAL_KIND, LINKED_KIND
    from UI.model.derive_solid import DERIVED_KINDS
    from UI.model.derive_sketch import DERIVE_SKETCH_KIND
    from UI.model.feature_graph import FeatureGraph
    from UI.model.snapshot import _snapshot_archive
    from UI.model.drawing_flat_pattern import FLAT_DRAWING_KIND

    source = validated_selection(path, destination_path)
    data = read_source_bytes(source)
    with _snapshot_archive(BytesIO(data)) as (manifest, _, _):
        record = manifest.get('feature_graph')
        if not isinstance(record, dict) or manifest.get('sketch_draft'):
            raise ValueError('Choose a saved parametric project without an unfinished sketch.')
        excluded = {*COMPONENT_KINDS, EXTERNAL_KIND, DETACHED_KIND, LINKED_KIND,
                    *DERIVED_KINDS, DERIVE_SKETCH_KIND, PARAMETER_PIN_KIND, FLAT_DRAWING_KIND}
        if any(isinstance(step, dict) and step.get('kind') in excluded
               for step in record.get('features', ())):
            raise ValueError('Choose an original source without components or other derived links.')
        graph = FeatureGraph.from_data(record)
    if any(step.id in graph.blocked and not step.suppressed for step in graph.features):
        raise ValueError('Resolve blocked source operations before deriving parameters.')
    witnesses = tuple(_check_witness((step.id, step.kind)) for step in graph.features
                      if step.id in graph.results)
    if not witnesses:
        raise ValueError('The source must have an active native feature to identify later revisions.')
    parameters = source_parameters(graph)
    if not parameters:
        raise ValueError('The source has no eligible user parameters.')
    return ParameterSource(source.name, sha256(data).hexdigest(), witnesses, parameters)


def prepare_parameter_pin(graph, source, selections):
    from UI.model.feature_graph import Feature

    metadata, parameters = insert_parameter_links(graph, source, selections)
    if not metadata:
        raise ValueError('Select at least one source user parameter.')
    if not source.witnesses:
        raise ValueError('The source must have an active native feature to identify later revisions.')
    witness = _check_witness(source.witnesses[0])
    step = Feature.create('Derive User Parameters', PARAMETER_PIN_KIND, {
        'basename': source.basename, 'revision': source.revision,
        'witness': list(witness), **metadata,
    })
    candidate = graph.inserting(len(graph.features), [step], parameters=parameters)
    if not isinstance(candidate.results.get(step.id), ParameterPin):
        raise ValueError('Could not link the reviewed source parameters.')
    validate_revision_dependencies(graph, candidate)
    return candidate, step.id


def active_parameter_pin(graph, identity):
    step = graph.feature_step(identity)
    if step is None or step.kind != PARAMETER_PIN_KIND or identity not in graph.results:
        raise ValueError('Choose an active derived parameter link.')
    pin_arguments(step)
    return step


def prepare_parameter_pin_revision(graph, identity, source):
    from UI.model.feature_graph import FeatureGraph

    step = active_parameter_pin(graph, identity)
    before = step.parameters
    if (before['basename'] != source.basename
            or _check_witness(before['witness']) not in source.witnesses):
        raise ValueError('Choose a saved revision retaining the original native source feature.')
    if source.revision == before['revision']:
        return graph
    metadata, parameters = update_parameter_links(graph, before, source)
    replacement = replace(step, parameters={**before, 'revision': source.revision, **metadata})
    candidate = FeatureGraph([replacement if feature.id == identity else feature for feature in graph.features],
                             parameters, previous=graph)
    if identity not in candidate.results:
        raise ValueError('Could not update the derived parameter link.')
    validate_revision_dependencies(graph, candidate)
    return candidate


def prepare_parameter_pin_break(graph, identity):
    """Remove only the non-geometric link; keep its values as ordinary local constants."""
    from UI.model.feature_graph import FeatureGraph, feature_dependencies

    active_parameter_pin(graph, identity)
    if any(identity in feature_dependencies(step) for step in graph.features):
        raise ValueError('A history step refers directly to this link. Remove that reference first.')
    candidate = FeatureGraph([step for step in graph.features if step.id != identity],
                             graph.parameters, previous=graph)
    validate_revision_dependencies(graph, candidate)
    if candidate.latest_solid is not graph.latest_solid:
        # All remaining geometric operations use precisely the same values.
        # Removing a non-geometric step in the middle may rebuild the tail;
        # compare native volumes and positions before allowing detachment.
        import math

        old = tuple(graph.latest_solid.solids()) if graph.latest_solid is not None else ()
        new = tuple(candidate.latest_solid.solids()) if candidate.latest_solid is not None else ()
        if len(old) != len(new) or any(
                not math.isclose(a.volume, b.volume, rel_tol=1.e-9, abs_tol=1.e-8)
                or (a.center() - b.center()).length > 1.e-7
                for a, b in zip(old, new, strict=True)):
            raise ValueError('Breaking the parameter link would change existing geometry.')
    return candidate
