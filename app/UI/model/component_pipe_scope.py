"""Reviewed Pipe booleans with exact occurrence, body and path ownership."""
from types import SimpleNamespace

from UI.model.component_extrude_scope import (
    component_extrude_boolean,reviewed_owned_body_index,validate_component_extrude_target,verify_owned_profiles,
)
from UI.model.component_graph import component_occurrence_projection

COMPONENT_PIPE_TARGET='component_pipe_target'
COMPONENT_PIPE_ARCHIVE=393


def validate_component_pipe(args):
    record=args.get(COMPONENT_PIPE_TARGET)
    try:
        validate_component_extrude_target(record)
    except ValueError as error:
        raise ValueError('Invalid reviewed component Pipe body.') from error
    if (args.get('operation') not in ('join','cut','intersect') or not isinstance(args.get('base_id'),str)
            or 'body_ids' in args):
        raise ValueError('Component Pipe needs one reviewed owned body and a native owned path.')
    return record


def component_pipe_archive_used(manifest):
    from UI.model.snapshot import _feature_records
    found=False
    for args in _feature_records(manifest,'pipe'):
        if COMPONENT_PIPE_TARGET in args:
            validate_component_pipe(args)
            found=True
    return found


def reviewed_pipe_index(features,results,args,base,names,path_id):
    record=validate_component_pipe(args)
    prefix=SimpleNamespace(features=features,results=results,
                           feature_step=lambda key:next((step for step in features if step.id==key),None))
    if 'path' in args:
        verify_owned_profiles(prefix,[path_id],record)
    else:
        _,_,owners=component_occurrence_projection(prefix)
        refs=args['solid_path']
        body=refs[0].get('body_id')
        if (path_id!=args['base_id'] or not isinstance(body,str) or owners.get(body)!=record['occurrence']
                or any(ref.get('body_id')!=body or ref.get('version')!=3 or ref.get('body_frame') is not True
                       for ref in refs)):
            raise ValueError('The Pipe model edge and start vertex must belong to one current body of the active component.')
    return reviewed_owned_body_index(prefix,record,names,base,label='Pipe')


def apply_owned_pipe(base,tool,index,operation):
    return component_extrude_boolean(base,tool,index,operation,label='Pipe')
