"""Move a native sketch to an earlier datum while preserving local coordinates."""
from dataclasses import dataclass

import build123d as cad
import numpy as np

from UI.model.feature_graph import FeatureGraph, feature_dependencies, sketch_profile_index

_TOLERANCE = 2.e-7
_UNSUPPORTED_SKETCH_ENTRIES = ('links', 'detached_links', 'offsets', 'corners', 'mirrors', 'patterns',
                               'inline_spatial_curves')
_NATIVE_TYPES = {'line', 'arc', 'circle', 'ellipse', 'spline', 'fit_spline', 'nurbs', 'periodic_nurbs'}


@dataclass(frozen=True)
class PlaneChoice:
    identifier: str
    name: str
    position: int
    shift: tuple


@dataclass(frozen=True)
class SketchRedefinition:
    graph: FeatureGraph
    shift: tuple
    extrusions: tuple


def _named_sketch(graph, sketch_id):
    steps = graph.features
    index = next((i for i, step in enumerate(steps) if step.id == sketch_id), None)
    if index is None or steps[index].kind != 'planar_sketch' or sketch_id not in graph.results:
        raise ValueError('Choose an active native planar sketch.')
    step = steps[index]
    if any(step.parameters.get(key) for key in _UNSUPPORTED_SKETCH_ENTRIES):
        raise ValueError('This first Redefine tool does not change linked, detached, derived, or 3D sketch geometry.')
    def named(entity):
        refs = [entity.get('center')] if entity['type'] in ('circle', 'ellipse') else entity.get('points', [])
        return entity['type'] in _NATIVE_TYPES and bool(refs) and all(isinstance(ref, str) for ref in refs)

    if (not step.parameters.get('points') or not step.parameters.get('entities')
            or any(not named(entity) for entity in step.parameters['entities'])):
        raise ValueError('Choose a native line, arc, circle, ellipse, or spline sketch with named geometry.')
    plane = graph.results.get(step.input_id)
    if not isinstance(plane, cad.Plane):
        raise ValueError('The existing sketch plane is not available.')
    return steps, index, step, plane


def compatible_redefine_planes(graph, sketch_id):
    steps, position, sketch, old = _named_sketch(graph, sketch_id)
    choices = []
    for i, step in enumerate(steps[:position]):
        if step.kind != 'datum_plane' or step.id == sketch.input_id:
            continue
        new = graph.results.get(step.id)
        if not isinstance(new, cad.Plane) or any((getattr(old, axis) - getattr(new, axis)).length > 1.e-9
                                                  for axis in ('x_dir', 'y_dir', 'z_dir')):
            continue
        shift = new.origin - old.origin
        if abs(shift.dot(old.z_dir)) <= _TOLERANCE:
            continue
        choices.append(PlaneChoice(step.id, step.name, i + 1, tuple(shift)))
    return tuple(choices)


def _isolated_extrusions(steps, graph, sketch_id):
    affected = []
    for step in steps:
        if sketch_id not in feature_dependencies(step):
            continue
        p = step.parameters
        incompatible = ('base_id', 'target', 'start', 'second_target', 'affected', 'curves', 'profile_faces', 'thickness')
        if (step.kind != 'extrude' or step.input_id != sketch_id or step.id not in graph.results
                or p.get('operation', 'new_body') != 'new_body' or p.get('extent', 'distance') != 'distance'
                or p.get('second_extent') not in (None, 'distance') or any(p.get(key) is not None for key in incompatible)
                or feature_dependencies(step) != {sketch_id}):
            raise ValueError(f'“{step.name}” is not an isolated closed-profile, fixed-distance New Body extrusion.')
        if consumer := next((item for item in steps if step.id in feature_dependencies(item)), None):
            raise ValueError(f'“{consumer.name}” shares or references the extruded result of “{step.name}”.')
        affected.append(step)
    return tuple(affected)


def _overlap(shape, other, measure):
    overlap = shape.intersect(other)
    if isinstance(overlap, list):
        parts = overlap
    elif overlap:
        parts = overlap.faces() if measure == 'area' else overlap.solids()
    else:
        parts = ()
    kind = cad.Face if measure == 'area' else cad.Solid
    return sum(getattr(part, measure) for part in parts if isinstance(part, kind))


def _same_moved_geometry(before, after, shift, measure):
    expected = getattr(before, measure)
    tolerance = max(1.e-8, expected * 1.e-8)
    return (abs(expected - getattr(after, measure)) <= tolerance
            and (before.center() + shift - after.center()).length <= _TOLERANCE
            and abs(expected - _overlap(before.translate(shift), after, measure)) <= tolerance)


def _same_local_sketch(old, new, shift):
    a, b = old.constraint_status, new.constraint_status
    if ((a is None) != (b is None) or old.profile_keys != new.profile_keys
            or len(old.profiles) != len(new.profiles)):
        return False
    if a is not None:
        if (a.points.keys() != b.points.keys() or a.radii != b.radii
                or a.degrees_of_freedom != b.degrees_of_freedom or a.status != b.status
                or a.movable_points != b.movable_points or a.movable_radii != b.movable_radii
                or any(not np.allclose(point, b.points[name], rtol=0., atol=1.e-9) for name, point in a.points.items())):
            return False
    if len(old.projectable_curves) != len(new.projectable_curves):
        return False
    for (name, start), (other_name, end) in zip(old.projectable_curves, new.projectable_curves):
        if (name != other_name or start.geom_type != end.geom_type or abs(start.length - end.length) > _TOLERANCE
                or any((start.position_at(t) + shift - end.position_at(t)).length > _TOLERANCE for t in (0., .25, .5, .75, 1.))):
            return False
    return all(_same_moved_geometry(face, moved, shift, 'area') for face, moved in zip(old.profiles, new.profiles))


def redefine_sketch_plane(graph, sketch_id, plane_id):
    steps, _, _, _ = _named_sketch(graph, sketch_id)
    choice = next((item for item in compatible_redefine_planes(graph, sketch_id) if item.identifier == plane_id), None)
    if choice is None:
        raise ValueError('Choose an earlier, different parallel datum plane with the same local axes.')
    extrusions = _isolated_extrusions(steps, graph, sketch_id)
    candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
    candidate.edit(sketch_id, input_id=plane_id)
    if (graph.latest_solid_id != candidate.latest_solid_id or candidate.blocked.keys() - graph.blocked.keys()
            or candidate.link_issues != graph.link_issues):
        raise ValueError('Changing the sketch plane would break another model dependency.')
    original, changed = graph.results[sketch_id], candidate.results[sketch_id]
    shift = cad.Vector(*choice.shift)
    if not _same_local_sketch(original, changed, shift) or graph.measurements.get(sketch_id) != candidate.measurements.get(sketch_id):
        raise ValueError('Cannot preserve local coordinates, constraints, or exact profile identities on this plane.')
    for step in extrusions:
        selectors = step.parameters.get('profiles', [step.parameters])
        for selector in selectors:
            a = sketch_profile_index(original, selector)
            b = sketch_profile_index(changed, selector)
            key = original.profile_keys[a]
            if key is None or key != changed.profile_keys[b] or (selector.get('profile_key') not in (None, key)):
                raise ValueError(f'Cannot preserve the selected profile identity for “{step.name}”.')
        old, new = graph.results[step.id].solids(), candidate.results[step.id].solids()
        if (not old or len(old) != len(new) or graph.body_names[step.id] != candidate.body_names[step.id]
                or any(not _same_moved_geometry(a, b, shift, 'volume') for a, b in zip(old, new))):
            raise ValueError(f'“{step.name}” did not rebuild as the same exact body on the new plane.')
    return SketchRedefinition(candidate, choice.shift, tuple(step.name for step in extrusions))
