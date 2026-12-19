"""Prepare a reviewed, lossless legacy base with stable material identities."""

from UI.model.body_visibility import describe_body, resolve_body_reference
from UI.model.legacy_conversion import convert_snapshot


def prepare_legacy_material(part, undo, redo, timeline, indices):
    """Map requested solids across the BREP round trip, never by list order."""
    if part is None:
        raise ValueError('Select at least one solid body.')
    bodies = tuple(part.solids())
    indices = tuple(indices)
    if not indices or any(type(i) is not int or not 0 <= i < len(bodies) for i in indices):
        raise ValueError('Select at least one solid body.')
    graph = convert_snapshot(part, undo, redo, timeline)
    if graph.latest_solid is None or graph.blocked:
        raise ValueError('Could not prepare a stable solid base for this model.')
    frozen = tuple(graph.latest_solid.solids())
    if len(frozen) != len(bodies):
        raise ValueError('Could not prepare a stable solid base for this model.')
    original_records = tuple(map(describe_body, bodies))
    frozen_records = tuple(map(describe_body, frozen))
    try:
        remapped = []
        for index in indices:
            descriptor = original_records[index]
            if resolve_body_reference(descriptor, bodies, descriptions=original_records) != index:
                raise ValueError('Unexpected legacy body identity.')
            remapped.append(resolve_body_reference(descriptor, frozen, descriptions=frozen_records))
        # Check the reverse mapping too. In borderline tolerance cases,
        # two original descriptors must never designate the same frozen body.
        if len(set(remapped)) != len(remapped) or any(
                resolve_body_reference(frozen_records[target], bodies, descriptions=original_records) != source
                for source, target in zip(indices, remapped, strict=True)):
            raise ValueError('The selected bodies cannot be identified uniquely.')
    except ValueError as exc:
        raise ValueError('The selected legacy bodies cannot be matched uniquely. Material was not assigned.') from exc
    graph.edit_body_material(remapped, None)
    return graph, tuple(remapped)
