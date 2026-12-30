"""Rebuild an editable T-mesh and stage exact surface / New Body history."""
from dataclasses import replace
from math import isfinite

from UI.model.feature_graph import Feature
from UI.model.form_body_preflight import inspect_form_body
from UI.model.form_plane import FORM_PLANE_KIND, form_chart
from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND
from UI.model.freeform_surface_offset import certified_offset_source
from UI.model.surface_thicken_review import ThickenSource, build_thicken_review


class WallDistanceError(ValueError):
    def __init__(self, limit):
        super().__init__('The thickness exceeds the certified nonintersecting normal-segment distance.')
        self.limit = limit


def _outputs(graph, identity):
    return tuple(step for step in graph.steps_of_kind(FORM_PLANE_OUTPUT_KIND)
                 if step.input_id == identity and not step.suppressed)


def _check_links(previous, graph):
    lost = previous.results.keys() - graph.results.keys()
    blocked = graph.blocked.keys() - previous.blocked.keys()
    broken = {key for key, issues in graph.link_issues.items()
              if issues.keys() - previous.link_issues.get(key, {}).keys()}
    if lost or blocked or broken:
        key = min(lost | blocked | broken)
        raise ValueError(f'{graph.feature_name(key) or key}: a dependent feature failed to rebuild.')


def _check_surface(graph, identity):
    for key in (identity, *(item.id for item in _outputs(graph, identity))):
        review = inspect_form_body(graph, key)
        if not review.passed:
            raise ValueError(review.issue.message)
        if graph.link_issues.get(key) or key in graph.blocked:
            raise ValueError('Restore the original Form and its surface links first.')


def checked_t_mesh(graph, identity, proposal=None):
    """Keep the original step ID and support. Validate live B-reps, including cached copies."""
    step = graph.feature_step(identity)
    if (step is None or step.kind != FORM_PLANE_KIND or step.suppressed
            or identity not in graph.results):
        raise ValueError('Choose an active editable Form Plane.')
    args = step.parameters if proposal is None else proposal
    if form_chart(args).t_mesh is None:
        raise ValueError('Insert a partial T-mesh line first.')
    if proposal is None or args == step.parameters:
        candidate = graph
    else:
        candidate = graph.replacing(replace(step, parameters=args))
        _check_links(graph, candidate)
    _check_surface(candidate, identity)
    return candidate


def wall_distance(thickness, symmetric):
    if (type(symmetric) is not bool or type(thickness) not in (float, int)
            or not isfinite(thickness) or abs(thickness) <= .0004 or symmetric and thickness < 0.):
        # The native wall classifier requires 10% of the total width > 4e-5 mm.
        raise ValueError('Enter a signed thickness over 0.0004 mm in magnitude or a positive symmetric total.')
    return abs(thickness) / (2 if symmetric else 1)


def check_tube(face, thickness, symmetric):
    distance = wall_distance(thickness, symmetric)
    if face.inner_wires():
        from UI.model.form_t_trim_thicken import certified_trimmed_wall

        limit = certified_trimmed_wall(face).regular.tube_distance
    else:
        limit = certified_offset_source(face).tube_distance
    # Keep half the remaining distance above the classifier tolerance.
    if limit - distance <= .00008:
        raise WallDistanceError(limit)
    return limit


def finish_t_mesh(graph, identity, *, thickness=None, symmetric=False, tr=str):
    """Return one installable graph. No surface or wall is installed on failure."""
    source = checked_t_mesh(graph, identity)
    outputs = _outputs(source, identity)
    step = source.feature_step(identity)
    if thickness is None and symmetric is not False:
        raise ValueError('Choose a thickness before enabling symmetry.')
    if thickness is not None:
        check_tube(source.results[identity].face, thickness, symmetric)
    if outputs:
        surface = outputs[0]
    else:
        if any(item.input_id == identity for item in source.steps_of_kind(FORM_PLANE_OUTPUT_KIND)):
            raise ValueError('Restore the suppressed linked surface first.')
        name = tr('Surface from {name}').format(name=step.name)[:128]
        surface = Feature.create(name, FORM_PLANE_OUTPUT_KIND, {}, identity)
        source = source.inserting(len(source.features), [surface])
        _check_links(graph, source)
        _check_surface(source, identity)
    if thickness is None:
        return source

    plan = ThickenSource(surface.id, surface.name, 'Spline', source.results[surface.id].face)
    name = tr('Body from {name}').format(name=step.name)[:128]
    built = build_thicken_review(source, [plan], [thickness], [name], symmetric)
    _check_links(graph, built.graph)
    _check_surface(built.graph, identity)
    wall = built.outputs[0][1]
    expected_faces = 2 + len(source.results[surface.id].face.edges())
    if (not wall.is_valid or len(wall.shells()) != 1 or len(wall.faces()) != expected_faces
            or not isfinite(wall.volume) or wall.volume <= 1.e-9):
        raise ValueError('The spline wall does not enclose a valid solid.')
    return built.graph
