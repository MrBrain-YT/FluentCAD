"""Conservative appearance witnesses for old parametric demo/project files.

The inferred lineage stays transient. .fcad stores the established geometric
witnesses, so existing v1 readers can still load the edited legacy project.
"""
from UI.model.body_appearance import MAX_BODY_OVERRIDES, _resolved_entries, validate_body_appearances
from UI.model.body_lineage import body_names_for_feature
from UI.model.body_visibility import describe_body, resolve_body_reference


_SUPPORTED_STOCK = {'primitive', 'extrude', 'fillet', 'chamfer'}
_APPEARANCE_FIELDS = ('color', 'opacity')
_MAX_LEGACY_BODIES = 64
_MAX_LEGACY_STEPS = 100


def _cut_containment_names(before, after, names):
    """Prove a one-to-one cut result without relying on child enumeration."""
    if len(before) > _MAX_LEGACY_BODIES or len(before) != len(after) or len(before) != len(names):
        return None
    old_bounds = [body.bounding_box() for body in before]
    for i, first in enumerate(old_bounds):
        for other in old_bounds[:i]:
            if all(min(b, d) - max(a, c) > 1e-7
                   for a, b, c, d in zip(first.min, first.max, other.min, other.max)):
                return None  # Overlapping stock is not a proven one-to-one case.
    order = []
    for body in after:
        new = body.bounding_box()
        matches = [i for i, old in enumerate(old_bounds)
                   if all(a >= b - 1e-7 for a, b in zip(new.min, old.min))
                   and all(a <= b + 1e-7 for a, b in zip(new.max, old.max))]
        if len(matches) != 1 or matches[0] in order:
            return None
        order.append(matches[0])
    # A subtractive primitive cannot add material or fuse disconnected sources.
    # Since each result is contained in exactly one input bound, and every
    # input has a result, this is a safe identity witness for this cut only.
    return tuple(names[i] for i in order)


def _legacy_appearance_lineage(graph):
    """Walk only supported old solid-producing steps; no positional guesses."""
    names = {}
    for feature in graph.features:
        result = graph.results.get(feature.id)
        if result is None or not hasattr(result, 'solids') or not (output := list(result.solids())):
            continue
        if feature.kind not in _SUPPORTED_STOCK or feature.suppressed:
            return ()
        if feature.kind == 'primitive' and feature.parameters.get('operation') == 'cut':
            parent = graph.results.get(feature.input_id)
            before = list(parent.solids()) if parent is not None and hasattr(parent, 'solids') else ()
            inferred = _cut_containment_names(before, output, names.get(feature.input_id, ()))
            if inferred is not None:
                names[feature.id] = inferred
                continue
        if feature.kind == 'extrude' and ('extrude_cut_targets' in feature.parameters
                                           or 'extrude_intersect_targets' in feature.parameters):
            names[feature.id] = graph.body_names[feature.id]
        else:
            names[feature.id] = body_names_for_feature(feature, result, graph.results, names, graph.values_for(feature.id))
    return names.get(graph.latest_solid_id, ())


def preserve_legacy_appearance_on_parameter_edit(entries, original, candidate):
    """Add exact new witnesses only for proven, unambiguously matched bodies.

    Old witnesses are retained for Undo. Unsupported or ambiguous lineages
    remain unchanged instead of assigning a color to a different body.
    """
    legacy = [entry for entry in entries if isinstance(entry['body'], dict)]
    if (not legacy or len(original.features) > _MAX_LEGACY_STEPS
            or original.features != candidate.features or original.latest_solid_id != candidate.latest_solid_id):
        return entries
    previous_body, next_body = original.latest_solid, candidate.latest_solid
    if previous_body is None or next_body is None:
        return entries
    before, after = tuple(previous_body.solids()), tuple(next_body.solids())
    if max(len(before), len(after)) > _MAX_LEGACY_BODIES:
        return entries
    before_names, after_names = _legacy_appearance_lineage(original), _legacy_appearance_lineage(candidate)
    if len(before_names) != len(before) or len(after_names) != len(after):
        return entries
    old_desc = tuple(map(describe_body, before))
    new_desc = tuple(map(describe_body, after))
    additions = {}
    for index, entry in _resolved_entries(legacy, before, before_names, descriptions=old_desc):
        name = before_names[index]
        if not name or before_names.count(name) != 1 or after_names.count(name) != 1:
            continue
        j = after_names.index(name)
        try:
            if resolve_body_reference(entry['body'], after, descriptions=new_desc) == j:
                continue  # The old witness already resolves to the same body.
        except ValueError:
            pass
        reference = new_desc[j]
        try:
            if resolve_body_reference(reference, after, descriptions=new_desc) != j:
                continue
        except ValueError:
            continue
        if any(other['body'] == reference for other in entries):
            continue  # An explicitly saved witness wins, including from Undo.
        additions.setdefault(j, {'body': reference}).update((key, entry[key]) for key in _APPEARANCE_FIELDS if key in entry)
    if not additions or len(entries) + len(additions) > MAX_BODY_OVERRIDES:
        return entries
    return validate_body_appearances([*entries, *additions.values()])
