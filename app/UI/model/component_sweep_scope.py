"""Reviewed native sketch Sweep inside one editable component occurrence."""
from types import SimpleNamespace

from UI.model.component_extrude_scope import component_extrude_boolean,component_target_index,verify_owned_profiles
from UI.model.component_graph import active_component_creation,valid_component_identity

COMPONENT_SWEEP_SCOPE='component_sweep_scope'
COMPONENT_SWEEP_ARCHIVE=391


def validate_component_sweep(args):
    record=args.get(COMPONENT_SWEEP_SCOPE)
    op=args.get('operation','new_body')
    if (not isinstance(record,dict) or set(record)!={'component','occurrence','body'}
            or not isinstance(record['component'],str) or not record['component']
            or not valid_component_identity(record['occurrence'])
            or op not in ('new_body','join','cut','intersect')
            or op=='new_body' and record['body'] is not None
            or op!='new_body' and (not isinstance(record['body'],str) or not record['body'])
            or not isinstance(args.get('path'),list) or not args['path']
            or any(key in args for key in ('face_profile','solid_path','sweep_model_chain','sweep_body_scope',
                                            'sweep_model_guide','guide_surface','sweep_surface_iso_path'))):
        raise ValueError('Component Sweep needs an owned closed sketch profile and owned sketch path.')
    return record


def component_sweep_archive_used(manifest):
    from UI.model.snapshot import _feature_records
    found=False
    for args in _feature_records(manifest,'sweep'):
        if COMPONENT_SWEEP_SCOPE in args:
            validate_component_sweep(args)
            found=True
    return found


def reviewed_sweep_index(features,results,args,base,names,profile_id):
    record=validate_component_sweep(args)
    prefix=SimpleNamespace(features=features,results=results,
                           feature_step=lambda key:next((step for step in features if step.id==key),None))
    active=active_component_creation(prefix,record['occurrence'])
    if active is None or active[0]!=record['component']:
        raise ValueError('The reviewed Sweep component owner changed.')
    verify_owned_profiles(prefix,[profile_id,*(row[0] for row in args['path']),
                                  *(row[0] for row in args.get('guide',[]))],record)
    if record['body'] is not None:
        try:
            return component_target_index(prefix,record,names,base,[profile_id])
        except ValueError as error:
            raise ValueError('The reviewed Sweep body no longer belongs to the original component.') from error
    return None


def apply_owned_sweep(base,tool,index,operation):
    return component_extrude_boolean(base,tool,index,operation,label='Sweep')
