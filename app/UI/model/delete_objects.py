"""Proof-bounded history Delete for isolated root objects.

Remove is a separate, suppressible operation. Here the plan deletes original
Timeline entries and refuses any case that could disturb an unrelated result.
"""

from collections import Counter
from dataclasses import dataclass

from UI.model.component_graph import (
    ComponentAssignment, ComponentCreation, component_projection, root_body_sources,
)


_NON_GEOMETRY_TAIL = {'component_create', 'component_assign'}
_BIRTH_WITH_BASE = {'extrude', 'revolve', 'sweep', 'loft', 'pipe', 'coil'}
_LIMIT = 128
_UNSUPPORTED_BIRTH = (
    'Delete requires independently created bodies at the end of the solid history. Use Remove to keep history.'
)


@dataclass(frozen=True)
class ObjectDeletionPlan:
    source: object
    steps: tuple
    surviving_solid_id: str | None

    def build(self):
        """Check the whole candidate before asking the owner to apply the plan."""
        graph = self.source
        result = graph.without_features(self.steps)
        erased = {step.id for step in self.steps}
        if (result.latest_solid_id != self.surviving_solid_id or
                result.latest_solid is not graph.results.get(self.surviving_solid_id)):
            raise ValueError('Delete would change the unaffected solid result.')
        # Nothing outside the plan may change replay state, stable IDs, or
        # native geometry. Metadata-only steps that are rebuilt must agree.
        for step in result.features:
            key = step.id
            if (graph.blocked.get(key) != result.blocked.get(key)
                    or graph.body_names.get(key) != result.body_names.get(key)
                    or (key in graph.results) != (key in result.results)):
                raise ValueError('Delete would change an unrelated Timeline step.')
            old, new = graph.results.get(key), result.results.get(key)
            if old is not new and not (
                isinstance(old, (ComponentCreation, ComponentAssignment)) and old == new
            ):
                raise ValueError('Delete would rebuild an unrelated result.')
        before, _ = component_projection(graph)
        after, _ = component_projection(result)
        if after != {key: value for key, value in before.items() if key not in erased}:
            raise ValueError('Delete would change an unrelated component.')
        return result


def _solid_rows(graph, source):
    if source is None:
        return ()
    result = graph.results.get(source)
    solids = tuple(result.solids()) if hasattr(result, 'solids') else ()
    names = graph.body_names.get(source, ())
    if not solids or len(names) != len(solids):
        raise ValueError('Could not verify the original solid identities.')
    return tuple(zip(names, solids, strict=True))


def _append_parent(step):
    args = step.parameters
    if step.kind in _BIRTH_WITH_BASE and args.get('operation', 'new_body') in ('new_body', 'new_component'):
        return args.get('base_id')
    if step.kind == 'primitive' and args.get('operation', 'new_body') == 'new_body':
        return step.input_id
    if step.kind == 'move' and args.get('copy') is True:
        return step.input_id
    if step.kind == 'frozen_body' and args.get('imported_project') is True:
        return step.input_id
    raise ValueError(_UNSUPPORTED_BIRTH)


def _terminal_birth_steps(graph, entries, target_ids):
    """Walk upstream along exact native append steps, never an arbitrary dependency closure."""
    by_id = {step.id: (index, step) for index, step in enumerate(entries)}
    source = graph.latest_solid_id
    remaining = set(target_ids)
    deleted = set()
    while remaining:
        if source is None or source not in by_id:
            raise ValueError(_UNSUPPORTED_BIRTH)
        index, step = by_id[source]
        parent = _append_parent(step)
        if parent != graph.solid_id_at(index):
            raise ValueError(_UNSUPPORTED_BIRTH)
        current, previous = _solid_rows(graph, source), _solid_rows(graph, parent)
        # Native OCC equality is stronger than a matching name, volume or
        # bounding box. The only allowed difference is an added suffix.
        if len(current) <= len(previous) or any(
            new_name != old_name or not new.is_same(old)
            for (new_name, new), (old_name, old) in zip(current, previous)
        ):
            raise ValueError(_UNSUPPORTED_BIRTH)
        fresh = tuple(identity for identity, _ in current[len(previous):])
        counts = Counter(identity for identity, _ in current)
        if any(not name or counts[name] != 1 or name not in remaining for name in fresh):
            raise ValueError('Delete would remove another body from the same or a later operation. Use Remove instead.')
        remaining.difference_update(fresh)
        deleted.add(step.id)
        source = parent
    return deleted, source


def review_object_deletion(graph, *, indices=(), occurrence=None):
    """Review an explicit selection and produce exactly the steps shown for confirmation."""
    from UI.model.feature_graph import feature_dependencies

    if graph is None:
        raise ValueError('Open a parametric model before deleting its history.')
    entries = graph.features
    indices = tuple(indices)
    records, owners = component_projection(graph)
    erased, assignments = set(), set()
    if occurrence is None:
        targets = {identity for _, identity in root_body_sources(graph, indices, action='Delete')}
    else:
        if indices:
            raise ValueError('Choose either root bodies or one root component.')
        component = next((key for key, item in records.items() if item.occurrence.identity == occurrence), None)
        record = records.get(component)
        if record is None or record.occurrence.owner_definition_id is not None:
            raise ValueError('Choose an active independent root component.')
        if sum(item.definition.identity == record.definition.identity for item in records.values()) != 1:
            raise ValueError('Delete does not support shared component definitions.')
        targets = {identity for identity, owner in owners.items() if owner == record.definition.identity}
        if len(targets) > _LIMIT:
            raise ValueError('Too many component bodies to review for Delete.')
        erased.add(component)
        for step in entries:
            if step.kind != 'component_assign':
                continue
            destination = step.parameters['destination']
            assigned = set(step.parameters['body_ids'])
            if destination == component or targets.intersection(assigned):
                evaluated = graph.results.get(step.id)
                if (destination != component or not assigned.issubset(targets)
                        or not isinstance(evaluated, ComponentAssignment)):
                    raise ValueError('A transfer or suppressed assignment uses this component. Use Remove instead.')
                erased.add(step.id)
                assignments.update(assigned)
        if assignments != targets:
            raise ValueError('Could not verify the complete component ownership history.')

    births, base = _terminal_birth_steps(graph, entries, targets)
    erased.update(births)
    first = next(index for index, step in enumerate(entries) if step.id in erased)
    for index, step in enumerate(entries):
        if step.id in erased:
            continue
        if feature_dependencies(step).intersection(erased):
            raise ValueError(f'“{step.name}” still depends on this selection. Use Remove instead.')
        if index > first and step.kind not in _NON_GEOMETRY_TAIL:
            # An unreviewed (including suppressed) suffix could observe the
            # aggregate or target without directly naming its birth step.
            raise ValueError(f'“{step.name}” is outside the supported Delete history scope. Use Remove instead.')

    if not targets:
        base = graph.latest_solid_id
    # The remaining solid result must already exist earlier in this graph.
    if base is not None and base in erased:
        raise ValueError('Could not preserve the unaffected solid result.')
    return ObjectDeletionPlan(graph, tuple(step for step in entries if step.id in erased), base)
