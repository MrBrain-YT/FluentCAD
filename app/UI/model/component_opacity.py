"""Appearance-only opacity overrides for stable component occurrences."""

from collections import Counter
from fractions import Fraction

from UI.model.body_appearance import DEFAULT_BODY_OPACITY, validate_body_opacity
from UI.model.component_graph import component_occurrence_projection, valid_component_identity


COMPONENT_OPACITY_ARCHIVE_VERSION = 310


def validate_component_opacities(value):
    if not isinstance(value, dict) or len(value) > 256:
        raise ValueError('Invalid component opacity settings.')
    checked = {}
    for identity, percent in value.items():
        if not valid_component_identity(identity):
            raise ValueError('Invalid component opacity occurrence.')
        if validate_body_opacity(percent) != DEFAULT_BODY_OPACITY:
            checked[identity] = percent
    return dict(sorted(checked.items()))


def edit_component_opacities(graph, saved, occurrences, percent):
    validate_body_opacity(percent)
    known = {record.occurrence.identity for record in component_occurrence_projection(graph)[0].values()}
    targets = frozenset(occurrences)
    if not targets or not targets <= known:
        raise ValueError('The selected component is no longer available.')
    result = validate_component_opacities(saved)
    for identity in targets:
        if percent == DEFAULT_BODY_OPACITY:
            result.pop(identity, None)
        else:
            result[identity] = percent
    return validate_component_opacities(result)


def effective_body_opacities(graph, names, body_opacities, component_opacities):
    """Compose the saved body percentage with its owning occurrence and parents.

    Occurrences of one shared definition can have different percentages.
    Inheritance stops at an ambiguous parent rather than borrowing opacity
    from another instance. It never writes effective values back to the body.
    """
    if not component_opacities or graph is None:
        return body_opacities
    records, _, owners = component_occurrence_projection(graph)
    by_occurrence = {record.occurrence.identity: record for record in records.values()}
    by_definition = {record.definition.identity: record for record in records.values()}
    memberships = Counter(record.definition.identity for record in records.values())
    counts = Counter(names)
    scales = {}
    effective = dict(body_opacities)
    for index, name in enumerate(names):
        occurrence = owners.get(name) if counts[name] == 1 else None
        if occurrence not in by_occurrence:
            continue
        if occurrence not in scales:
            scale = Fraction(1)
            node = by_occurrence[occurrence]
            seen = set()
            while node is not None and node.occurrence.identity not in seen:
                identity = node.occurrence.identity
                seen.add(identity)
                scale *= Fraction(component_opacities.get(identity, DEFAULT_BODY_OPACITY), DEFAULT_BODY_OPACITY)
                parent = node.occurrence.owner_definition_id
                node = by_definition.get(parent) if memberships[parent] == 1 else None
            scales[occurrence] = scale
        scale = scales[occurrence]
        if scale != 1:
            raw = body_opacities.get(index, DEFAULT_BODY_OPACITY)
            effective[index] = max(1, round(raw * scale))
    return effective
