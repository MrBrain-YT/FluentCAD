"""Recover a native planar sketch whose original datum cannot rebuild.

A missing support has no trustworthy old world frame. This transaction
replays the original authored local geometry on an explicitly selected earlier
live datum and proves the entire dependent chain without inventing a cache.
"""
from dataclasses import replace
from copy import deepcopy
import math

import build123d as cad

from UI.model.component_datum_scope import COMPONENT_LOCAL_DATUM,read_datum_scope
from UI.model.component_sketch_scope import read_sketch_scope
from UI.model.feature_graph import FeatureGraph, feature_dependencies

_NATIVE={'line','arc','circle','ellipse','spline','fit_spline','nurbs','periodic_nurbs'}
_BAD_REFS=('detached_links','inline_spatial_curves','inline_spatial_points')
_ERROR='The unavailable sketch support cannot be repaired without changing other model dependencies.'


def has_lost_sketch_support(graph, sketch_id):
    if graph is None:return False
    step=graph.feature_step(sketch_id)
    if (step is None or step.kind!='planar_sketch' or step.suppressed
            or sketch_id in graph.results or sketch_id not in graph.blocked):return False
    parent=graph.feature_step(step.input_id)
    return (parent is not None and parent.kind=='datum_plane' and parent.id in graph.blocked
            and parent.id not in graph.results and graph.feature_precedes(parent.id,step.id))


def _recovery_sketch(graph, sketch_id, component_occurrence=None):
    if not has_lost_sketch_support(graph,sketch_id):raise ValueError(_ERROR)
    step=graph.feature_step(sketch_id);params=step.parameters
    scope=read_sketch_scope(params)
    if scope is not None:
        from UI.model.component_graph import active_component_creation
        active=active_component_creation(graph,component_occurrence) if component_occurrence is not None else None
        original=graph.feature_step(step.input_id)
        if (active is None or scope!=(active[0],component_occurrence)
                or read_datum_scope(original.parameters)!=scope or original.parameters.get('method')!=COMPONENT_LOCAL_DATUM):
            raise ValueError('Activate the editable component occurrence that owns this sketch.')
    elif component_occurrence is not None:
        raise ValueError('Activate the editable component occurrence that owns this sketch.')
    from UI.model.sketch_links import validate_sketch_links
    from UI.model.project_to_surface import surface_projection_target_id
    links=validate_sketch_links(params.get('links',[]))
    if (any(params.get(key) for key in _BAD_REFS) or not (params.get('points') and params.get('entities') or links)):
        raise ValueError('Recovering an unavailable support requires a native local sketch with no unresolved external references.')
    if scope is not None and links:
        # Use the same reviewed, point-only occurrence-identity restriction
        # as ordinary component origin reprojection, but without an old pose.
        from UI.model.component_origin_redefine import _point_links
        _point_links(graph,step)
    for entity in params.get('entities',()):
        refs=[entity.get('center')] if entity.get('type') in ('circle','ellipse') else entity.get('points',[])
        if entity.get('type') not in _NATIVE or not refs or not all(isinstance(name,str) and name for name in refs):
            raise ValueError(_ERROR)
    dependencies=feature_dependencies(step)-{step.input_id}
    for link in links:
        if (link['operation'] not in ('project','project_surface','include') or (link['kind']=='component_origin')!=(scope is not None)
                or not isinstance(link.get('fallback'),dict)):
            raise ValueError(_ERROR)
        dependencies.add(link['source_id'])
        if link['operation']=='project_surface':dependencies.add(surface_projection_target_id(link))
    for key in dependencies:
        donor=graph.feature_step(key)
        if (donor is None or donor.suppressed or key not in graph.results or key in graph.blocked
                or graph.link_issues.get(key) or not graph.feature_precedes(key,step.id)
                or donor.kind=='planar_sketch' and read_sketch_scope(donor.parameters) is not None):
            raise ValueError('Restore the original live sketch reference before recovering the missing support.')

    return step


def _descendants(graph, sketch_id):
    affected={sketch_id}
    for step in graph.features:
        if step.id not in affected and feature_dependencies(step)&affected:affected.add(step.id)
    return affected


def _same_unaffected(original, rebuilt):
    # Prefix results are normally retained by identity. If the graph must
    # replay a later unrelated primitive, prove its native result exactly.
    if original is rebuilt:return True
    if isinstance(original,cad.Plane) and isinstance(rebuilt,cad.Plane):
        return all((getattr(original,item)-getattr(rebuilt,item)).length<=2.e-7 for item in ('origin','x_dir','y_dir','z_dir'))
    if isinstance(original,cad.Shape) and isinstance(rebuilt,cad.Shape):
        # Native exact BRep comparison includes all physical faces/edges;
        # avoid declaring the same shape merely from its bounding box.
        from OCP.BRepTools import BRepTools
        import io
        one,two=io.BytesIO(),io.BytesIO()
        BRepTools.Write_s(original.wrapped,one);BRepTools.Write_s(rebuilt.wrapped,two)
        return one.getvalue()==two.getvalue()
    return False


def _authored_without_link_cache(step):
    # Only the last verified fallback geometry may legitimately change as
    # the receiver is rebuilt. Authored source, target, identities, modes,
    # physical boundary witnesses, constraints and profile keys never do.
    if step.kind!='planar_sketch' or not step.parameters.get('links'):return step
    params=deepcopy(step.parameters)
    for link in params['links']:link.pop('fallback',None)
    return replace(step,parameters=params)


def _verify_recovery_links(candidate,sketch_id):
    from UI.model.sketch_links import restore_sketch_geometry,validate_sketch_links,LinkedSketchGeometry
    from UI.model.sketch_curve_identity import same_native_planar_curve
    from UI.model.project_to_surface import rebuild_surface_projection,surface_projection_target_id
    from UI.model.sketch_generic_trimmed_closest import (GENERIC_APPROXIMATE_CURVE_CLOSEST,
        GENERIC_APPROXIMATE_TOLERANCE,verify_generic_approximate_cache)
    from UI.model.sketch_redefine_plane import _reference_only_approximate
    step=candidate.feature_step(sketch_id);sketch=candidate.results[sketch_id]
    links=validate_sketch_links(step.parameters.get('links',[]))
    names=[];offset=0
    for link in links:
        cached=restore_sketch_geometry(link['fallback'],sketch.plane,link['id'])
        actual=tuple((name,edge) for name,edge in sketch.linked_edges if name.startswith(link['id']+':'))
        if (tuple(name for name,_ in actual)!=tuple(name for name,_ in cached.edges)
                or any(not same_native_planar_curve(a,b,cad.Plane.XY) for (_,a),(_,b) in zip(actual,cached.edges,strict=True))):
            raise ValueError(_ERROR)
        actual_points=tuple(sketch.linked_points[offset:offset+len(cached.points)])
        if len(actual_points)!=len(cached.points) or any((a-b).length>2.e-7 for a,b in zip(actual_points,cached.points,strict=True)):
            raise ValueError(_ERROR)
        offset+=len(cached.points);names.extend(name for name,_ in actual)
        if link.get('direction_mode')==GENERIC_APPROXIMATE_CURVE_CLOSEST:
            verify_generic_approximate_cache(link,cached)
            verify_generic_approximate_cache(link,LinkedSketchGeometry(actual,(),spatial=True))
            parent=link['source_id'];target=surface_projection_target_id(link)
            fresh=rebuild_surface_projection(link,candidate.results[parent],candidate.results[target],candidate.body_names.get(target),
                    source_names=candidate.body_names.get(parent),direction_results=candidate.results,direction_body_names=candidate.body_names)
            verify_generic_approximate_cache(link,fresh)
            review=fresh.approximation_review
            if (review is None or review[0]!=link[GENERIC_APPROXIMATE_TOLERANCE] or not math.isfinite(review[1]) or not 0.<=review[1]<=review[0]
                    or tuple(name for name,_ in actual)!=tuple(name for name,_ in fresh.edges)
                    or any(not _reference_only_approximate(sketch,name) or not same_native_planar_curve(a,b,cad.Plane.XY)
                           for (name,a),(_,b) in zip(actual,fresh.edges,strict=True))):raise ValueError(_ERROR)
    if offset!=len(sketch.linked_points) or tuple(names)!=tuple(name for name,_ in sketch.linked_edges):raise ValueError(_ERROR)
    if any(link['kind']=='component_origin' for link in links):
        from UI.model.component_origin_redefine import confirm_live_component_points
        confirm_live_component_points(candidate,step)


def build_lost_sketch_recovery(graph, sketch_id, plane_id, *, component_occurrence=None):
    """Return an independently rebuilt reviewed candidate or refuse."""
    step=_recovery_sketch(graph,sketch_id,component_occurrence);plane=graph.feature_step(plane_id)
    scope=read_sketch_scope(step.parameters)
    if (plane is None or plane.kind!='datum_plane' or read_datum_scope(plane.parameters)!=scope
            or scope is not None and plane.parameters.get('method')!=COMPONENT_LOCAL_DATUM
            or plane.suppressed or not graph.feature_precedes(plane_id,sketch_id)
            or not isinstance(graph.results.get(plane_id),cad.Plane)):
        if scope is not None:raise ValueError('Choose a different earlier local plane owned by this exact component occurrence.')
        raise ValueError('Choose an earlier, available native datum plane.')
    affected=_descendants(graph,sketch_id)
    # A missing plane cannot have an already-live non-recovered descendant
    # merely by a fallback link. Such cases require separate live review.
    if any(key in graph.results for key in affected):raise ValueError(_ERROR)
    candidate=FeatureGraph.from_data(graph.to_data(),previous=graph)
    candidate.edit(sketch_id,input_id=plane_id)
    expected=tuple(replace(item,input_id=plane_id) if item.id==sketch_id else item for item in graph.features)
    if (len(candidate.features)!=len(expected) or any(
            (_authored_without_link_cache(actual)!=_authored_without_link_cache(original) if original.id in affected else actual!=original)
            for actual,original in zip(candidate.features,expected,strict=True)) or candidate.parameters!=graph.parameters
            or candidate.link_issues!=graph.link_issues or set(candidate.blocked)-set(graph.blocked)):
        raise ValueError(_ERROR)
    # Some descendants may deliberately be suppressed, or depend on a
    # suppressed descendant. Keep that state; never unsuppress anything.
    dormant=set()
    for item in candidate.features:
        if item.id not in affected:continue
        if item.suppressed or feature_dependencies(item)&dormant:dormant.add(item.id)
    recovered=affected-dormant
    if (sketch_id not in recovered or not recovered<=candidate.results.keys()
            or any(key in candidate.results for key in dormant)
            or set(candidate.results)-set(graph.results)!=recovered):raise ValueError(_ERROR)
    rebuilt=candidate.results[sketch_id]
    if (not isinstance(rebuilt.plane,cad.Plane) or not (rebuilt.entities or rebuilt.linked_edges or rebuilt.linked_points)
            or rebuilt.entities and rebuilt.constraint_status is None
            or rebuilt.detached_edges or rebuilt.detached_points or rebuilt.inline_spatial_edges or rebuilt.inline_spatial_points):
        raise ValueError(_ERROR)
    for key in recovered:
        if candidate.feature_step(key).kind=='planar_sketch':_verify_recovery_links(candidate,key)
    # The independent candidate replayed the unchanged authored parameters.
    # Do not invent an old world position or compare against non-existent
    # cached geometry; prove previously live unrelated results instead.
    for key,old in graph.results.items():
        if key in affected or key not in candidate.results or not _same_unaffected(old,candidate.results[key]):
            raise ValueError(_ERROR)
        if graph.body_names.get(key)!=candidate.body_names.get(key) or graph.measurements.get(key)!=candidate.measurements.get(key):
            raise ValueError(_ERROR)
    restored=tuple(item.id for item in candidate.features if item.id in recovered)
    for key in restored:
        result=candidate.results[key]
        if isinstance(result,cad.Shape) and not result.is_valid:raise ValueError(_ERROR)
    if scope is not None:_verify_component_recovery(graph,candidate,step,scope,restored)
    return candidate,restored


def _verify_component_recovery(before,after,sketch,scope,restored):
    from UI.model.component_graph import component_occurrence_projection
    from UI.model.component_sketch_body_redefine import owned_body_consumer
    old_records,old_owners,old_occurrences=component_occurrence_projection(before)
    new_records,new_owners,new_occurrences=component_occurrence_projection(after)
    if old_records!=new_records:raise ValueError(_ERROR)
    # Every old occurrence and stored body assignment must be unchanged.
    if (any(new_owners.get(key)!=value for key,value in old_owners.items())
            or any(new_occurrences.get(key)!=value for key,value in old_occurrences.items())):raise ValueError(_ERROR)
    witness=None if set(restored)=={sketch.id} else owned_body_consumer(after,after.feature_step(sketch.id),scope)
    created=set()
    if witness is None:
        if (set(restored)!={sketch.id} or before.latest_solid_id!=after.latest_solid_id
                or after.body_names.get(sketch.id,())
                or {key:names for key,names in after.body_names.items() if key!=sketch.id}!=before.body_names):raise ValueError(_ERROR)
    else:
        step=witness.step;stock_id=step.parameters['base_id']
        if set(restored)!={sketch.id,step.id,witness.assignment.id}:raise ValueError(_ERROR)
        stock=before.results.get(stock_id);new=after.results[step.id]
        if not isinstance(stock,cad.Shape) or not isinstance(new,cad.Shape):raise ValueError(_ERROR)
        old_names=tuple(before.body_names.get(stock_id,()));new_names=tuple(after.body_names.get(step.id,()))
        old_shapes=tuple(stock.solids());new_shapes=tuple(new.solids());moving=set(witness.moving_slots)
        if (len(old_names)!=len(old_shapes) or len(new_names)!=len(new_shapes)
                or tuple(name for i,name in enumerate(new_names) if i not in moving)!=old_names):raise ValueError(_ERROR)
        for (name,shape),(other,replayed) in zip(zip(old_names,old_shapes,strict=True),
                ((name,new_shapes[i]) for i,name in enumerate(new_names) if i not in moving),strict=True):
            if name!=other or not (shape.is_same(replayed) or _same_unaffected(shape,replayed)):raise ValueError(_ERROR)
        for i in moving:
            if not new_shapes[i].is_valid or new_shapes[i].volume<=1.e-9:raise ValueError(_ERROR)
            created.add(new_names[i])
    if (set(new_owners)-set(old_owners)!=created or set(new_occurrences)-set(old_occurrences)!=created
            or any(new_owners.get(name)!=new_records[scope[0]].definition.identity or new_occurrences.get(name)!=scope[1] for name in created)):
        raise ValueError(_ERROR)


def compatible_lost_sketch_planes(graph, sketch_id, component_occurrence=None):
    from UI.model.sketch_redefine_plane import PlaneChoice
    _recovery_sketch(graph,sketch_id,component_occurrence)
    choices=[]
    for index,step in enumerate(graph.features):
        if step.id==sketch_id:break
        if step.kind!='datum_plane' or not isinstance(graph.results.get(step.id),cad.Plane):continue
        try:build_lost_sketch_recovery(graph,sketch_id,step.id,component_occurrence=component_occurrence)
        except (ValueError,RuntimeError):continue
        choices.append(PlaneChoice(step.id,step.name,index+1,(0.,0.,0.)))
    return tuple(choices)


def recover_lost_sketch_plane(graph,sketch_id,plane_id,component_occurrence=None):
    from UI.model.sketch_redefine_plane import SketchRedefinition
    candidate,recovered=build_lost_sketch_recovery(graph,sketch_id,plane_id,component_occurrence=component_occurrence)
    ids=tuple(link['id'] for key in recovered if candidate.feature_step(key).kind=='planar_sketch'
              for link in candidate.feature_step(key).parameters.get('links',()))
    owned=()
    if component_occurrence is not None and len(recovered)>1:
        from UI.model.component_sketch_body_redefine import owned_body_consumer
        step=candidate.feature_step(sketch_id);witness=owned_body_consumer(candidate,step,read_sketch_scope(step.parameters))
        owned=tuple((witness.step.id,index) for index in witness.moving_slots)
    return SketchRedefinition(candidate,(0.,0.,0.),(),restored_lost_support=True,recovered_ids=recovered,
                              recovered_link_ids=ids,owned_consumer_bodies=owned)


def _position(graph,sketch_id):
    _recovery_sketch(graph,sketch_id)
    return next(i for i,step in enumerate(graph.features) if step.id==sketch_id)


def _stage_new_support(graph,position,datum,frame):
    from UI.model.sketch_redefine_plane import _stage_support
    staging=_stage_support(graph,position,datum,frame)
    if (set(staging.results)!=set(graph.results)|{datum.id}
            or any(not _same_unaffected(result,staging.results[key]) for key,result in graph.results.items())
            or any(graph.body_names.get(key)!=staging.body_names.get(key) for key in graph.results)):
        raise ValueError(_ERROR)
    return staging


def compatible_lost_origin_planes(graph,sketch_id):
    from UI.model.sketch_origin_support import ORIGIN_NORMALS
    from UI.model.sketch_redefine_plane import PlaneOriginChoice
    _recovery_sketch(graph,sketch_id)
    # The selected candidate is replayed and reviewed before Apply. No
    # old pose exists from which to filter rotation or translation.
    return tuple(PlaneOriginChoice(name,0.,False) for name in ORIGIN_NORMALS)


def recover_lost_sketch_origin(graph,sketch_id,name,support_name=None):
    from UI.model.sketch_origin_support import origin_support_parameters
    from UI.model.sketch_redefine_plane import _created_support
    position=_position(graph,sketch_id);params=origin_support_parameters(name)
    frame=cad.Plane(origin=(0.,0.,0.),z_dir=params['normal'])
    datum=next((step for step in graph.features[:position] if step.kind=='datum_plane'
                and step.input_id is None and step.parameters==params
                and isinstance(graph.results.get(step.id),cad.Plane)),None)
    if datum is None:
        datum=_created_support(support_name or name,params)
        staging=_stage_new_support(graph,position,datum,frame)
    else:staging=graph
    return replace(recover_lost_sketch_plane(staging,sketch_id,datum.id),origin_plane=name)


def _earlier_face_data(graph,sketch_id):
    position=_position(graph,sketch_id);source_id=graph.solid_id_at(position)
    if source_id is None:return position,None,None,()
    body=graph.results[source_id];faces=tuple(body.faces())
    if len(faces)>96:return position,None,None,()
    return position,graph.feature_step(source_id),body,faces


def compatible_lost_face_planes(graph,sketch_id):
    from UI.model.sketch_redefine_plane import PlaneFaceChoice,_planar_face_frame
    from UI.model.geometry_references import make_reference,resolve_reference
    _,source,body,faces=_earlier_face_data(graph,sketch_id);choices=[]
    if source is None:return ()
    names=graph.body_names.get(source.id)
    # Only topology eligibility is enumerated. Perform the actual full
    # graph replay for the selected face, not dozens of speculative pads.
    for index,face in enumerate(faces):
        if _planar_face_frame(face) is None:continue
        try:
            ref=make_reference(source.id,body,'face',index,body_names=names,body_frame=True)
            if ref.get('version')!=3 or ref.get('body_frame') is not True:continue
            ref['track_survivors']=False
            if resolve_reference(ref,body,source.id,body_names=names)!=index:continue
        except (ValueError,RuntimeError):continue
        choices.append(PlaneFaceChoice(source.id,source.name,index,0.,False))
    return tuple(choices)


def recover_lost_sketch_face(graph,sketch_id,body_id,face_index,support_name='Sketch face support'):
    from UI.model.geometry_references import make_reference,resolve_reference
    from UI.model.sketch_redefine_plane import _created_support,_planar_face_frame,PlaneFaceChoice
    position,source,body,faces=_earlier_face_data(graph,sketch_id)
    if source is None or body_id!=source.id or type(face_index) is not int or not 0<=face_index<len(faces):
        raise ValueError('Choose a face on the solid evaluated before this sketch.')
    if (frame:=_planar_face_frame(faces[face_index])) is None:raise ValueError(_ERROR)
    names=graph.body_names.get(body_id)
    reference=make_reference(body_id,body,'face',face_index,body_names=names,body_frame=True)
    if reference.get('version')!=3 or reference.get('body_frame') is not True:raise ValueError(_ERROR)
    reference['track_survivors']=False
    if resolve_reference(reference,body,body_id,body_names=names)!=face_index:raise ValueError(_ERROR)
    datum=_created_support(support_name,{'face':reference},body_id)
    staging=_stage_new_support(graph,position,datum,frame)
    return replace(recover_lost_sketch_plane(staging,sketch_id,datum.id),support_face=PlaneFaceChoice(source.id,source.name,face_index,0.,False))
