"""One reviewed owned target for native Loft booleans."""
from types import SimpleNamespace

from UI.model.component_extrude_scope import (
    component_extrude_boolean,component_target_index,validate_component_extrude_target,verify_owned_profiles,
)

COMPONENT_LOFT_TARGET='component_loft_target'
COMPONENT_LOFT_ARCHIVE=390


def validate_component_loft(args):
    record=args.get(COMPONENT_LOFT_TARGET)
    try:
        validate_component_extrude_target(record)
    except ValueError as error:
        raise ValueError('Invalid reviewed component Loft body.') from error
    sections=args.get('sections')
    if (args.get('operation') not in ('join','cut','intersect')
            or not isinstance(args.get('base_id'),str)
            or not isinstance(sections,list) or not 2<=len(sections)<=100
            or any(not isinstance(row,dict) or not isinstance(row.get('sketch_id'),str) for row in sections)
            or any(args.get(key) for key in ('loft_body_scope','loft_point_tips','loft_model_guides','ends','rim_ends','closed'))):
        raise ValueError('Component Loft needs owned closed sketch sections and one reviewed owned body.')
    return record


def component_loft_archive_used(manifest):
    from UI.model.snapshot import _feature_records
    found=False
    for args in _feature_records(manifest,'loft'):
        if COMPONENT_LOFT_TARGET in args:
            validate_component_loft(args)
            found=True
    return found


def reviewed_loft_index(features,results,args,base,names,guide_ids):
    record=validate_component_loft(args)
    prefix=SimpleNamespace(features=features,results=results,
                           feature_step=lambda key:next((step for step in features if step.id==key),None))
    section_ids=[row['sketch_id'] for row in args['sections']]
    verify_owned_profiles(prefix,[*section_ids,*guide_ids],record)
    try:
        return component_target_index(prefix,record,names,base,section_ids)
    except ValueError as error:
        raise ValueError('The reviewed Loft body no longer belongs to the original component.') from error


def apply_owned_loft(base,tool,index,operation):
    return component_extrude_boolean(base,tool,index,operation,label='Loft')
