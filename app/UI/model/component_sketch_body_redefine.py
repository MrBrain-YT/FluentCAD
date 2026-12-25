"""Evidence for moving the bodies of one isolated generator in its owning occurrence."""
from dataclasses import dataclass
from UI.model.component_graph import assignment_ids, component_occurrence_projection
from UI.model.feature_graph import Feature, feature_dependencies


@dataclass(frozen=True)
class OwnedBodyConsumer:
    step: Feature
    assignment: Feature
    moving_slots: tuple[int, ...]


_UNSUPPORTED = 'Component sketch downstream consumers must be one isolated New Body Extrude, Revolve, Sweep or circular Pipe.'


def _check_extrusion(sketch, step, scope, stock_id):
    from UI.model.component_multi_profile_extrude import OWNED_EXTRUDE_PROFILES, owned_extrude_record
    args = step.parameters
    disallowed = ('target', 'start', 'second_target', 'affected', 'curves', 'profile_faces', 'thickness',
                  'component_extrude_target', 'extrude_cut_targets', 'extrude_intersect_targets')
    dependencies = {sketch.id, stock_id} if stock_id else {sketch.id}
    if OWNED_EXTRUDE_PROFILES in args:
        record = owned_extrude_record(args)
        if (record['component'], record['occurrence']) != scope:
            raise ValueError(_UNSUPPORTED)
        dependencies.add(scope[0])
    if (args.get('extent', 'distance') != 'distance'
            or args.get('second_extent') not in (None, 'distance') or args.get('directional_all')
            or any(args.get(key) is not None for key in disallowed)
            or feature_dependencies(step) != dependencies):
        raise ValueError(_UNSUPPORTED)


def _check_revolution(sketch, step, scope, stock_id):
    from UI.model.component_revolve_scope import COMPONENT_REVOLVE_SCOPE, validate_revolve_scope

    args = step.parameters
    record = validate_revolve_scope(args)
    allowed = {COMPONENT_REVOLVE_SCOPE, 'base_id', 'angle', 'second_angle', 'full_revolution', 'operation',
               'sketch_axis', 'axis_selection', 'profile', 'profile_index', 'profile_key', 'profile_count',
               'profile_witness'}
    axis = args.get('axis_selection')
    local_axis = (axis is None and args.get('sketch_axis') in ('horizontal', 'vertical')
                  or args.get('sketch_axis') is None and isinstance(axis, dict)
                  and axis.get('kind') == 'sketch_curve' and axis.get('feature_id') == sketch.id)
    dependencies = {scope[0], sketch.id}
    if stock_id is not None:
        dependencies.add(stock_id)
    if ((record['component'], record['occurrence']) != scope or record['body'] is not None
            or args.keys() - allowed or not local_axis or feature_dependencies(step) != dependencies):
        raise ValueError(_UNSUPPORTED)


def _check_sweep(graph, sketch, step, scope, stock_id):
    from UI.model.component_sweep_scope import COMPONENT_SWEEP_SCOPE, validate_component_sweep
    from UI.model.sketch_redefine_plane import _local_sweep_recipe

    record = validate_component_sweep(step.parameters)
    dependencies = {scope[0]}
    if stock_id is not None:
        dependencies.add(stock_id)
    if ((record['component'], record['occurrence']) != scope or record['body'] is not None
            or not _local_sweep_recipe(graph, sketch.id, step,
                                       metadata=(COMPONENT_SWEEP_SCOPE, 'base_id'), dependencies=dependencies)):
        raise ValueError(_UNSUPPORTED)


def _check_pipe(graph, sketch, step, stock_id):
    from UI.model.sketch_pipe import EMBEDDED_PIPE_PATH
    from UI.model.sketch_redefine_plane import _local_pipe_recipe

    if (step.parameters.get(EMBEDDED_PIPE_PATH) is not True
            or not _local_pipe_recipe(graph, sketch.id, step, metadata=('base_id',),
                                      dependencies=(stock_id,) if stock_id is not None else ())):
        raise ValueError(_UNSUPPORTED)


def _same_pipe_path(before, after, step, transform):
    from UI.model.sketch_pipe import pipe_input_edges
    from UI.model.sketch_redefine_plane import _same_curves

    originals = pipe_input_edges(step.parameters, before.results, before.body_names)
    moved = pipe_input_edges(step.parameters, after.results, after.body_names)
    # Compare the effective direction too: a reversed partial pipe occupies
    # the far end, not the original start, even when path length is unchanged.
    return _same_curves(tuple(enumerate(originals)), tuple(enumerate(moved)), transform)


def owned_body_consumer(graph, sketch, scope):
    """Recognize one native body generator with its exact assignment lineage."""
    dependents = [item for item in graph.features if sketch.id in feature_dependencies(item)]
    if not dependents:
        return None
    if len(dependents) != 1:
        raise ValueError(_UNSUPPORTED)
    step = dependents[0]
    args = step.parameters
    stock_id = args.get('base_id')
    if (step.input_id != sketch.id or step.id != graph.latest_solid_id
            or args.get('operation') != 'new_body'
            or any(sketch.parameters.get(key) for key in ('links', 'detached_links'))
            or graph.solid_id_before(step.id) != stock_id):
        raise ValueError(_UNSUPPORTED)
    if step.kind == 'extrude':
        _check_extrusion(sketch, step, scope, stock_id)
    elif step.kind == 'revolve':
        _check_revolution(sketch, step, scope, stock_id)
    elif step.kind == 'sweep':
        _check_sweep(graph, sketch, step, scope, stock_id)
    elif step.kind == 'pipe':
        _check_pipe(graph, sketch, step, stock_id)
    else:
        raise ValueError(_UNSUPPORTED)
    names = tuple(graph.body_names.get(step.id, ()))
    stock_names = tuple(graph.body_names.get(stock_id, ()))
    if (len(set(names)) != len(names) or len(set(stock_names)) != len(stock_names)
            or not set(stock_names).issubset(names) or not all(names)):
        raise ValueError(_UNSUPPORTED)
    stock = set(stock_names)
    created = tuple(name for name in names if name not in stock)
    if not created or tuple(name for name in names if name in stock) != stock_names:
        raise ValueError(_UNSUPPORTED)
    if len(created) > 1:
        selections = args.get('profiles')
        # Currently only an authored multiprofile New Body extrusion has
        # verified distinct native profile/slot identity for several solids.
        if (step.kind != 'extrude' or not isinstance(selections, list)
                or not 2 <= len(created) == len(selections) <= 8
                or any(not isinstance(item, dict) or not isinstance(item.get('profile_key'), str)
                       or not item['profile_key'] or 'sketch_id' in item for item in selections)
                or len({item['profile_key'] for item in selections}) != len(created)):
            raise ValueError(_UNSUPPORTED)
    assignment = owned_body_assignment(graph, step)
    assigned, destination = assignment_ids(assignment)
    _, _, owners = component_occurrence_projection(graph)
    if assigned != created or destination != scope[0] or any(owners.get(name) != scope[1] for name in created):
        raise ValueError(_UNSUPPORTED)
    return OwnedBodyConsumer(step, assignment, tuple(names.index(name) for name in created))


def owned_body_assignment(graph, step):
    """Find the sole terminal native assignment for a reviewed generator."""
    uses = [item for item in graph.features if step.id in feature_dependencies(item)]
    if len(uses) != 1:
        raise ValueError(_UNSUPPORTED)
    assignment = uses[0]
    if (assignment.kind != 'component_assign' or assignment.input_id != step.id
            or assignment.id not in graph.results
            or any(assignment.id in feature_dependencies(item) for item in graph.features)):
        raise ValueError(_UNSUPPORTED)
    return assignment


def check_owned_body_consumer(before, after, witness, transform):
    """Prove each moving solid and preserve exact topology of every stock solid."""
    from UI.model.feature_graph import sketch_profile_index
    from UI.model.sketch_redefine_plane import _review_revolved_axis, _same_moved_geometry

    step, slots = witness.step, witness.moving_slots
    if step.kind == 'pipe':
        if not _same_pipe_path(before, after, step, transform):
            return False
    else:
        old_sketch = before.results[step.input_id]
        new_sketch = after.results[step.input_id]
        for selection in step.parameters.get('profiles', [step.parameters]):
            previous = old_sketch.profile_keys[sketch_profile_index(old_sketch, selection)]
            current = new_sketch.profile_keys[sketch_profile_index(new_sketch, selection)]
            if previous is None or previous != current or selection.get('profile_key', previous) != previous:
                return False
    if step.kind == 'revolve':
        _review_revolved_axis(before, after, step, transform)
    original = before.results[step.id]
    revised = after.results.get(step.id)
    if (after.latest_solid_id != step.id or revised is None or not revised.is_valid
            or before.body_names != after.body_names):
        return False
    old = tuple(original.solids())
    new = tuple(revised.solids())
    if (len(old) != len(new) or len(old) != len(before.body_names[step.id])
            or not slots or any(not 0 <= index < len(old) for index in slots)):
        return False
    moving = set(slots)
    for i, (previous, current) in enumerate(zip(old, new, strict=True)):
        if i in moving:
            if not _same_moved_geometry(previous, current, transform, 'volume'):
                return False
        elif not previous.wrapped.IsSame(current.wrapped):
            return False
    return True
