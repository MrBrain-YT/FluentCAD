"""Authored Component datum folders and verified local-frame construction."""
from types import SimpleNamespace
import math

import build123d as cad

from UI.model.component_graph import active_component_creation,valid_component_identity
from UI.model.component_origin_frame import ComponentOriginFrames
from UI.model.component_sketch_scope import read_sketch_scope
from UI.model.sketch_component_origin import validate_origin_parent_chain

COMPONENT_DATUM_SCOPE='component_datum_scope'
COMPONENT_LOCAL_DATUM='component_local_datum'
COMPONENT_DATUM_ARCHIVE=377
NESTED_COMPONENT_DATUM_ARCHIVE=564
FRAME_PARENT_PATH='frame_parent_path'
DATUM_KINDS=('datum_plane','datum_axis','datum_point')
DIRECTIONS={'X':(1,0,0),'Y':(0,1,0),'Z':(0,0,1)}
PLANES={'XY':('X','Z'),'XZ':('X','Y'),'YZ':('Y','X')}


def read_datum_scope(args):
    if COMPONENT_DATUM_SCOPE not in args:
        return None
    data=args[COMPONENT_DATUM_SCOPE]
    if (not isinstance(data,dict) or set(data)!={'component','occurrence'}
            or not isinstance(data['component'],str) or not data['component']
            or not valid_component_identity(data['occurrence'])):
        raise ValueError('Invalid component construction ownership.')
    return data['component'],data['occurrence']


def datum_scope_for(graph,occurrence):
    if occurrence is None:
        return {}
    destination=active_component_creation(graph,occurrence) if graph is not None else None
    if destination is None:
        raise ValueError('Activate an editable component before creating its construction.')
    return {COMPONENT_DATUM_SCOPE:{'component':destination[0],'occurrence':occurrence}}


def datum_scope_on_prefix(args,features,results):
    scope=read_datum_scope(args)
    if scope is None:
        return None
    graph=SimpleNamespace(features=features,results=results,
                          feature_step=lambda key:next((step for step in features if step.id==key),None))
    record=active_component_creation(graph,scope[1])
    if record is None or record[0]!=scope[0]:
        raise ValueError('The construction no longer belongs to its original editable component.')
    return scope


def local_datum_fields(kind,args):
    scope=read_datum_scope(args)
    if kind not in DATUM_KINDS or args.get('method')!=COMPONENT_LOCAL_DATUM or scope is None:
        raise ValueError('Invalid local component construction definition.')
    allowed={'method',COMPONENT_DATUM_SCOPE,'frame_witness','coordinates'}
    if kind!='datum_point':
        allowed.add('direction')
    if FRAME_PARENT_PATH in args:
        validate_origin_parent_chain(args[FRAME_PARENT_PATH], *scope)
        allowed.add(FRAME_PARENT_PATH)
    if set(args)!=allowed or not isinstance(args['frame_witness'],str) or not args['frame_witness']:
        raise ValueError('The component construction has no exact frame witness.')
    coords=args['coordinates']
    if (not isinstance(coords,list) or len(coords)!=3
            or any(type(value) not in (int,float,str) or isinstance(value,str) and not value.strip()
                   or type(value) in (int,float) and not math.isfinite(value) for value in coords)):
        raise ValueError('Enter three finite local coordinates.')
    if kind=='datum_plane' and args.get('direction') not in PLANES or kind=='datum_axis' and args.get('direction') not in DIRECTIONS:
        raise ValueError('Choose a local principal construction direction.')


def component_datum_archive_used(manifest):
    from UI.model.snapshot import _feature_records

    found=False
    for kind in DATUM_KINDS:
        for args in _feature_records(manifest,kind):
            if read_datum_scope(args) is not None:
                found=True
                if args.get('method')==COMPONENT_LOCAL_DATUM:
                    local_datum_fields(kind,{k:v for k,v in args.items() if k!='display_extent'})
    return found


def nested_component_datum_archive_used(manifest):
    from UI.model.snapshot import _feature_records

    return any(args.get('method')==COMPONENT_LOCAL_DATUM and FRAME_PARENT_PATH in args
               for kind in DATUM_KINDS for args in _feature_records(manifest,kind))


def frame_for(graph,occurrence):
    frame=_frame_info(graph,occurrence)
    return frame[:2] if frame is not None else None


def _frame_info(graph,occurrence):
    if graph is None:
        return None
    frames=ComponentOriginFrames(graph)
    if (source:=frames.nested.get(occurrence)) is not None:
        nested=frames.nested_frame_with_witness(source)
        return (nested.witness,nested.location,nested.parents) if nested is not None else None
    resolved=frames.frame_with_witness(occurrence)
    return (*resolved,()) if resolved is not None else None


def authored_local_datum(graph,occurrence,kind,coords,direction=None):
    scope=datum_scope_for(graph,occurrence)
    witness=_frame_info(graph,occurrence)
    if witness is None:
        raise ValueError('This component does not have a verified local construction frame.')
    settings={'method':COMPONENT_LOCAL_DATUM,**scope,'frame_witness':witness[0],'coordinates':list(coords)}
    if witness[2]:
        settings[FRAME_PARENT_PATH]=[list(parent) for parent in witness[2]]
    if kind!='datum_point':
        settings['direction']=direction
    local_datum_fields(kind,settings)
    return settings


def rebuild_local_datum(kind,args,features,results,body_names,number):
    from UI.model.feature_graph import FeatureGraph

    local_datum_fields(kind,args)
    scope=datum_scope_on_prefix(args,features,results)
    prefix=SimpleNamespace(features=features,results=results,body_names=body_names,
                           solid_id_at=lambda step:FeatureGraph._solid_id(features,results,step))
    frame=_frame_info(prefix,scope[1])
    stored=validate_origin_parent_chain(args[FRAME_PARENT_PATH], *scope) if FRAME_PARENT_PATH in args else ()
    if frame is None or frame[0]!=args['frame_witness'] or frame[2]!=stored:
        raise ValueError('The reviewed component construction frame has changed.')
    placement=cad.Plane(frame[1])
    world=placement.from_local_coords(tuple(number(value,'length') for value in args['coordinates']))
    def vector(name):
        return placement.from_local_coords(DIRECTIONS[name])-placement.origin
    if kind=='datum_point':
        return cad.Vector(world)
    if kind=='datum_axis':
        return cad.Axis(world,vector(args['direction']))
    x,z=PLANES[args['direction']]
    return cad.Plane(world,x_dir=vector(x),z_dir=vector(z))


def check_component_datum_commit(before,after,identity,occurrence):
    if before is None:
        return False
    old,new={step.id:step for step in before.features},{step.id:step for step in after.features}
    feature=new.get(identity)
    if (feature is None or feature.kind not in DATUM_KINDS or identity not in after.results
            or feature.parameters.get('method')!=COMPONENT_LOCAL_DATUM
            or read_datum_scope(feature.parameters)!=read_datum_scope(datum_scope_for(before,occurrence))
            or set(old)-set(new)):
        return False
    if identity in old:
        original=old[identity]
        if (feature.kind!=original.kind or original.input_id!=feature.input_id
                or read_datum_scope(original.parameters)!=read_datum_scope(feature.parameters)
                or set(new)!=set(old)):
            return False
    elif set(new)-set(old)!={identity}:
        return False
    return all(key==identity or step==new[key] for key,step in old.items())


def datum_occurrence_index(graph):
    """Explicit owners plus unambiguous older sketch-support ownership.

    Older projects may have a standalone datum used only by one component's
    owned sketches. A shared datum or one consumed by any root operation
    stays in the root construction folder rather than guessing ownership.
    """
    from UI.model.feature_graph import feature_dependencies
    if graph is None:
        return {}
    features=graph.features
    consumers={}
    for step in features:
        for key in feature_dependencies(step):
            consumers.setdefault(key,[]).append(step)
    owners={}
    for step in features:
        if step.kind not in DATUM_KINDS:
            continue
        if scope:=read_datum_scope(step.parameters):
            owners[step.id]=scope[1]
            continue
        if step.kind!='datum_plane':
            continue
        users=consumers.get(step.id,())
        if not users or any(user.kind!='planar_sketch' or user.input_id!=step.id for user in users):
            continue
        scopes={read_sketch_scope(user.parameters) for user in users}
        if len(scopes)==1 and None not in scopes:
            owners[step.id]=next(iter(scopes))[1]
    return owners
