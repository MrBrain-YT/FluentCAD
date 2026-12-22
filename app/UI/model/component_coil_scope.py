"""Reviewed Coil boolean constrained to one exact active occurrence body."""
from types import SimpleNamespace

from UI.model.coil_reference import MODEL_COIL_AXIS
from UI.model.component_datum_scope import read_datum_scope
from UI.model.component_extrude_scope import (
    component_extrude_boolean,reviewed_owned_body_index,validate_component_extrude_target,
)
from UI.model.component_graph import component_occurrence_projection

COMPONENT_COIL_TARGET='component_coil_target'
COMPONENT_COIL_ARCHIVE=394


def validate_component_coil(args):
    record=args.get(COMPONENT_COIL_TARGET)
    try:
        validate_component_extrude_target(record)
    except ValueError as error:
        raise ValueError('Invalid reviewed component Coil body.') from error
    axis=args.get('coil_axis')
    if (args.get('operation') not in ('join','cut','intersect') or not isinstance(args.get('base_id'),str)
            or 'coil_targets' in args or not isinstance(axis,dict) or axis.get('kind') not in ('datum',MODEL_COIL_AXIS)
            or not isinstance(axis.get('feature_id'),str)):
        raise ValueError('Component Coil needs one reviewed owned body and an owned construction or model axis.')
    return record


def component_coil_archive_used(manifest):
    from UI.model.snapshot import _feature_records
    found=False
    for args in _feature_records(manifest,'coil'):
        if COMPONENT_COIL_TARGET in args:
            validate_component_coil(args)
            found=True
    return found


def reviewed_coil_index(features,results,args,base,names):
    record=validate_component_coil(args)
    prefix=SimpleNamespace(features=features,results=results,
                           feature_step=lambda key:next((step for step in features if step.id==key),None))
    axis=args['coil_axis']
    if axis['kind']=='datum':
        step=prefix.feature_step(axis['feature_id'])
        if (step is None or step.kind not in ('datum_plane','datum_axis')
                or read_datum_scope(step.parameters)!=(record['component'],record['occurrence'])):
            raise ValueError('Choose a construction plane or axis owned by the active component.')
    else:
        geometry=axis.get('geometry')
        _,_,owners=component_occurrence_projection(prefix)
        if (axis['feature_id']!=args['base_id'] or not isinstance(geometry,dict)
                or owners.get(geometry.get('body_id'))!=record['occurrence']):
            raise ValueError('Choose a round face or rim of a current body owned by the active component.')
    return reviewed_owned_body_index(prefix,record,names,base,label='Coil')


def apply_owned_coil(base,tool,index,operation):
    return component_extrude_boolean(base,tool,index,operation,label='Coil')
