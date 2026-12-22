"""Reviewed native Revolve in an owned sketch/component context."""
from types import SimpleNamespace

from UI.model.component_extrude_scope import (
    active_extrude_targets,component_target_index,verify_owned_profiles,
)
from UI.model.component_graph import active_component_creation,valid_component_identity
from UI.model.feature_graph import Feature

COMPONENT_REVOLVE_SCOPE='component_revolve_scope'
COMPONENT_REVOLVE_ARCHIVE=383


def validate_revolve_scope(args):
    record=args.get(COMPONENT_REVOLVE_SCOPE)
    op=args.get('operation','new_body')
    if (not isinstance(record,dict) or set(record)!={'component','occurrence','body'}
            or not isinstance(record['component'],str) or not record['component']
            or not valid_component_identity(record['occurrence'])
            or op not in ('new_body','join','cut','intersect')
            or op=='new_body' and record['body'] is not None
            or op!='new_body' and (not isinstance(record['body'],str) or not record['body'])
            or args.get('target') is not None or args.get('affected') is not None
            or args.get('profile_faces') or args.get('curves') or args.get('project_axis') or args.get('reverse')):
        raise ValueError('Component Revolve needs an owned closed sketch, a finite angle and one reviewed target for booleans.')
    if args.get('sketch_axis') not in ('horizontal','vertical'):
        axis=args.get('axis_selection')
        if not isinstance(axis,dict) or axis.get('kind')!='sketch_curve' or not isinstance(axis.get('feature_id'),str):
            raise ValueError('Use a principal axis or a straight line in the owned sketch.')
    return record


def component_revolve_archive_used(manifest):
    from UI.model.snapshot import _feature_records
    found=False
    for args in _feature_records(manifest,'revolve'):
        if COMPONENT_REVOLVE_SCOPE in args:
            validate_revolve_scope(args)
            found=True
    return found


def reviewed_revolve_index(graph,args,base,names,profile_ids):
    record=validate_revolve_scope(args)
    active=active_component_creation(graph,record['occurrence'])
    if active is None or active[0]!=record['component']:
        raise ValueError('The reviewed Revolve component owner changed.')
    if not profile_ids or len(set(profile_ids))!=1:
        raise ValueError('Use profiles from one owned planar sketch.')
    verify_owned_profiles(graph,profile_ids,record)
    if args.get('sketch_axis') not in ('horizontal','vertical'):
        if args['axis_selection']['feature_id']!=profile_ids[0]:
            raise ValueError('The component Revolve axis must belong to its own profile sketch.')
    if record['body'] is None:
        return None
    return component_target_index(graph,record,names,base,profile_ids)


def prefix_revolve_index(features,results,args,base,names,profile_ids):
    prefix=SimpleNamespace(features=features,results=results,
                           feature_step=lambda key:next((step for step in features if step.id==key),None))
    return reviewed_revolve_index(prefix,args,base,names,profile_ids)


def revolve_into_active_component(graph,feature,occurrence):
    if feature.kind!='revolve' or feature.parameters.get('base_id')!=graph.latest_solid_id:
        raise ValueError('The active solid set changed. Open Revolve again.')
    record=validate_revolve_scope(feature.parameters)
    if record['occurrence']!=occurrence:
        raise ValueError('The active component Revolve context changed.')
    reviewed_revolve_index(graph,feature.parameters,graph.latest_solid,
                           graph.body_names.get(graph.latest_solid_id),[feature.input_id])
    candidate=graph.inserting(len(graph.features),[feature])
    result=candidate.results.get(feature.id)
    if result is None:
        raise ValueError('The reviewed Revolve operation did not rebuild.')
    if record['body'] is not None:
        return candidate
    old_ids=tuple(graph.body_names.get(graph.latest_solid_id,()))
    new_ids=tuple(candidate.body_names[feature.id])
    if (len(new_ids)!=len(result.solids()) or len(set(new_ids))!=len(new_ids)
            or not set(old_ids)<=set(new_ids)):
        raise ValueError('Could not identify the new component Revolve bodies.')
    added=[name for name in new_ids if name not in old_ids]
    if not added:
        raise ValueError('Revolve did not produce new independent bodies.')
    if graph.latest_solid is not None:
        old=dict(zip(old_ids,graph.latest_solid.solids(),strict=True))
        new=dict(zip(new_ids,result.solids(),strict=True))
        if any(not body.is_same(new[name]) for name,body in old.items()):
            raise ValueError('Revolve changed unrelated stock.')
    assignment=Feature.create('Assign revolved bodies','component_assign',
                              {'body_ids':added,'destination':record['component']},feature.id)
    final=candidate.inserting(len(candidate.features),[assignment])
    if assignment.id not in final.results:
        raise ValueError('Could not assign revolved bodies to their reviewed component.')
    return final
