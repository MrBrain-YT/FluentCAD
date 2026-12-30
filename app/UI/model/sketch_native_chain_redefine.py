"""Review an isolated native solid history in the new sketch frame.

A successful graph replay alone is insufficient: normalized topology references
can silently resolve to a different edge after a frame rotation. Rebind only an
original native entity with an independently unique rigid-geometry witness.
"""
from dataclasses import replace
from copy import deepcopy

import build123d as cad

from UI.model.feature_graph import FeatureGraph, feature_dependencies, sketch_profile_index
from UI.model.geometry_references import make_reference, resolve_reference, _entities

_ERROR = 'The dependent solid history cannot be rebuilt with its original physical references.'
_MAX_STAGES = 16
_TOL = 2.e-7


def _chain(graph, sketch_id):
    from UI.model.component_sketch_scope import read_sketch_scope
    from UI.model.component_graph import component_projection
    from UI.model.sketch_redefine_plane import _dependent_bodies

    sketch = graph.feature_step(sketch_id)
    if (sketch is None or sketch.kind != 'planar_sketch' or sketch_id not in graph.results
            or read_sketch_scope(sketch.parameters) is not None
            or any(sketch.parameters.get(key) for key in
                   ('links', 'detached_links', 'inline_spatial_curves', 'inline_spatial_points'))
            or feature_dependencies(sketch) != {sketch.input_id}):
        raise ValueError(_ERROR)
    affected = {sketch_id}
    chain = []
    for step in graph.features:
        deps = feature_dependencies(step)
        if not deps & affected:
            continue
        predecessor = chain[-1].id if chain else sketch_id
        if (step.suppressed or step.id not in graph.results or graph.link_issues.get(step.id)
                or step.input_id != predecessor or deps != {predecessor}
                or not isinstance(graph.results[step.id], cad.Shape)):
            raise ValueError(_ERROR)
        chain.append(step)
        affected.add(step.id)
    if not 2 <= len(chain) <= _MAX_STAGES:
        raise ValueError(_ERROR)
    # Reuse the ordinary New Body qualification, including fixed distance,
    # named profile, and no stock target. Never reinterpret external stock.
    extrusions, rigid, booleans, pipes = _dependent_bodies(
        (chain[0],), graph, sketch_id)
    if len(extrusions) != 1 or rigid or booleans or pipes:
        raise ValueError(_ERROR)
    names = graph.body_names.get(chain[0].id, ())
    if len(names) != 1 or not names[0]:
        raise ValueError(_ERROR)
    for step in chain:
        shape = graph.results[step.id]
        if (graph.body_names.get(step.id) != names or len(shape.solids()) != 1
                or not shape.is_valid or shape.volume <= 0):
            raise ValueError(_ERROR)
        # World-space placements keep their separately reviewed semantics.
        if step.kind in ('move', 'scale', 'mirror', 'component_assign', 'component_create'):
            raise ValueError(_ERROR)
        _, owners = component_projection(graph, end=graph.features.index(step)+1)
        if names[0] in owners:
            raise ValueError(_ERROR)
    return tuple(chain)


def can_review_native_chain(graph, sketch_id):
    try:
        _chain(graph, sketch_id)
        return True
    except (ValueError, RuntimeError):
        return False


def _close(a, b):
    return (a-b).length <= _TOL


def _same_edge(a, b):
    if (a.geom_type != b.geom_type or a.is_closed != b.is_closed
            or abs(a.length-b.length) > _TOL):
        return False
    if a.geom_type == cad.GeomType.LINE:
        # The endpoints uniquely define a finite straight native edge.
        p,q = a.position_at(0.),a.position_at(1.)
        r,s = b.position_at(0.),b.position_at(1.)
        return (_close(p,r) and _close(q,s)) or (_close(p,s) and _close(q,r))
    from UI.model.sketch_curve_identity import same_native_planar_curve
    return (same_native_planar_curve(a,b,cad.Plane.XY,tolerance=_TOL)
            or same_native_planar_curve(a,b.reversed(),cad.Plane.XY,tolerance=_TOL))


def _same_face(original, target, transform):
    from UI.model.sketch_redefine_plane import _same_moved_geometry
    if original.geom_type != target.geom_type or not _same_moved_geometry(original,target,transform,'area'):
        return False
    # Match the entire original trimmed boundary without depending on order.
    remaining = list(target.edges())
    for edge in original.edges():
        matches = [i for i,new in enumerate(remaining) if _same_edge(transform.shape(edge),new)]
        if len(matches) != 1:
            return False
        remaining.pop(matches[0])
    if remaining:
        return False
    point = original.position_at(.37,.43)
    normal = original.normal_at(point)
    mapped = transform.point(point)
    expected = transform.point(point+normal)-mapped
    return _close(expected,target.normal_at(mapped))


def _same_entity(kind, original, target, transform):
    if kind == 'vertex':
        return _close(transform.point(original.center()),target.center())
    if kind == 'edge':
        return _same_edge(transform.shape(original),target)
    if kind == 'face':
        return _same_face(original,target,transform)
    return False


def _rebind(ref, old, prefix, source, transform):
    if (ref.get('version') != 3 or ref.get('feature_id') != source
            or ref.get('kind') not in ('face','edge','vertex')
            or set(ref)-{'version','feature_id','kind','body_id','local','track_survivors','body_frame'}
            or type(ref.get('body_frame',False)) is not bool
            or type(ref.get('track_survivors',False)) is not bool):
        # Do not silently reinterpret legacy unowned references.
        raise ValueError(_ERROR)
    kind = ref['kind']
    names = old.body_names[source]
    if names != prefix.body_names[source] or tuple(names) != (ref.get('body_id'),):
        raise ValueError(_ERROR)
    a,b = old.results[source],prefix.results[source]
    old_index = resolve_reference(ref,a,source,body_names=names)
    original = _entities(a,kind)[old_index]
    matches = [i for i,item in enumerate(_entities(b,kind)) if _same_entity(kind,original,item,transform)]
    if len(matches) != 1:
        raise ValueError(_ERROR)
    index = matches[0]
    body_frame = ref.get('body_frame',False)
    anchor = None
    preserve_anchor = True
    if kind == 'face' and not body_frame and ref['local'].get('witnesses'):
        # The ordinary UI may pin a clicked planar-face point. Preserve
        # that physical point, not just the face that contains it.
        from UI.model.geometry_references import _frame, _vector
        witnesses = ref['local']['witnesses']
        if len(witnesses) != 1 or set(witnesses[0]) != {'point'}:
            raise ValueError(_ERROR)
        coordinates = _vector(witnesses[0]['point'],'witness point')
        minimum,span = _frame(a.solids()[0])
        old_point = cad.Vector(*(minimum+span*coordinates))
        if original.distance_to(cad.Vertex(*old_point)) > _TOL:
            raise ValueError(_ERROR)
        anchor = transform.point(old_point)
        minimum,span = _frame(b.solids()[0])
        preserve_anchor = _close(anchor,cad.Vector(*(minimum+span*coordinates)))
    try:
        if resolve_reference(ref,b,source,body_names=names) == index and preserve_anchor:
            return deepcopy(ref),False
    except ValueError:
        pass
    rebuilt = make_reference(source,b,kind,index,names,body_frame=body_frame,anchor=anchor)
    if 'body_frame' in ref:
        rebuilt['body_frame'] = body_frame
    if rebuilt.get('version') != 3 or rebuilt.get('body_id') != ref['body_id']:
        raise ValueError(_ERROR)
    if 'track_survivors' in ref:
        rebuilt['track_survivors'] = ref['track_survivors']
    else:
        rebuilt.pop('track_survivors',None)
    if resolve_reference(rebuilt,b,source,body_names=names) != index:
        raise ValueError(_ERROR)
    return rebuilt,True


def _parameters(params, old, prefix, source, transform):
    count = 0

    def visit(value):
        nonlocal count
        if isinstance(value,dict):
            if 'feature_id' in value and value.get('kind') in ('face','edge','vertex'):
                changed,rebound = _rebind(value,old,prefix,source,transform)
                count += int(rebound)
                return changed
            return {key:visit(item) for key,item in value.items()}
        if isinstance(value,list):
            return [visit(item) for item in value]
        return deepcopy(value)
    return visit(params),count


def review_native_chain(graph, sketch_id, plane_id, choice):
    from UI.model.sketch_redefine_plane import (
        SketchFrameChange, SketchRedefinition, _same_local_sketch, _same_moved_geometry,
    )
    from UI.model.lost_sketch_support import _same_unaffected
    from UI.model.component_graph import component_occurrence_projection

    chain = _chain(graph,sketch_id)
    original = graph.results[sketch_id]
    replacements = {sketch_id: replace(graph.feature_step(sketch_id),input_id=plane_id)}
    changed = {}
    count = 0
    prefix = graph.before(chain[0].id).replacing(replacements[sketch_id])
    if sketch_id not in prefix.results:
        raise ValueError(_ERROR)
    transform = SketchFrameChange(original.plane,prefix.results[sketch_id].plane)
    if not _same_local_sketch(original,prefix.results[sketch_id],transform,{}):
        raise ValueError(_ERROR)
    for i,step in enumerate(chain):
        if i:
            params,rebound = _parameters(step.parameters,graph,prefix,chain[i-1].id,transform)
            if params != step.parameters:
                replacements[step.id] = replace(step,parameters=params)
            count += rebound
        # Construct only through the reviewed stage, not a naive complete
        # graph that may choose the wrong downstream face before rebinding.
        next_index = next(j for j,item in enumerate(graph.features) if item.id == step.id)+1
        new_steps = [replacements.get(item.id,item) for item in graph.features[:next_index]]
        prefix = FeatureGraph(new_steps,graph.parameters,previous=prefix)
        before,after = graph.results[step.id],prefix.results.get(step.id)
        if (after is None or not isinstance(after,cad.Shape) or len(after.solids()) != 1
                or not after.is_valid or graph.body_names[step.id] != prefix.body_names.get(step.id)
                or not _same_moved_geometry(before.solids()[0],after.solids()[0],transform,'volume')):
            raise ValueError(_ERROR)
        changed[step.id] = after
    # Rebuild the complete graph, independently of the prefix witnesses.
    candidate = graph.replacing_many(replacements)
    affected = {sketch_id,*changed}
    if (candidate.results.keys() != graph.results.keys() or candidate.blocked != graph.blocked
            or candidate.link_issues != graph.link_issues or candidate.body_names != graph.body_names
            or candidate.latest_solid_id != graph.latest_solid_id
            or candidate.measurements != graph.measurements
            or candidate.model_dimension_values != graph.model_dimension_values
            or component_occurrence_projection(candidate) != component_occurrence_projection(graph)
            or not _same_local_sketch(original,candidate.results[sketch_id],transform,{})):
        raise ValueError(_ERROR)
    root = chain[0]
    for selector in root.parameters.get('profiles',[root.parameters]):
        a = sketch_profile_index(original,selector)
        b = sketch_profile_index(candidate.results[sketch_id],selector)
        key = original.profile_keys[a]
        if key is None or candidate.results[sketch_id].profile_keys[b] != key or selector.get('profile_key',key) != key:
            raise ValueError(_ERROR)
    for key,before in graph.results.items():
        after = candidate.results[key]
        if key in changed:
            if (not after.is_valid or len(after.solids()) != 1
                    or not _same_moved_geometry(before.solids()[0],after.solids()[0],transform,'volume')):
                raise ValueError(_ERROR)
        elif key not in affected and not _same_unaffected(before,after):
            raise ValueError(_ERROR)
    for i,step in enumerate(chain[1:],1):
        params,_ = _parameters(step.parameters,graph,candidate.before(step.id),chain[i-1].id,transform)
        if params != candidate.feature_step(step.id).parameters:
            raise ValueError(_ERROR)
    return SketchRedefinition(candidate,choice.shift,(root.name,),transform.rotation,transform.tilt,
                              in_plane_shift=transform.in_plane_shift, native_chain_ids=tuple(changed),
                              rebound_native_references=count)
