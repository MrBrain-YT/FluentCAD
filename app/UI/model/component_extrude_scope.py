"""One reviewed owned body for Extrude booleans inside an active occurrence.

A target carries the exact creation, occurrence and body lineage. Ownership
is checked at the operation's timeline prefix on every rebuild. Native
booleans affect only the reviewed solid, keep its identity and position in
the compound, and reject splits, complete removal or ambiguous ownership.
"""
import math
from types import SimpleNamespace

import build123d as cad

from UI.model.component_graph import active_component_creation,component_occurrence_projection,valid_component_identity
from UI.model.component_sketch_scope import read_sketch_scope
from UI.model.extrude_cut_scope import ScopedBoolean
from UI.model.solid_operations import _solid_result

COMPONENT_EXTRUDE_TARGET='component_extrude_target'
COMPONENT_EXTRUDE_ARCHIVE=376


def validate_component_extrude_target(record):
    if (not isinstance(record,dict) or set(record)!={'component','occurrence','body'}
            or not isinstance(record['component'],str) or not record['component']
            or not valid_component_identity(record['occurrence'])
            or not isinstance(record['body'],str) or not record['body']):
        raise ValueError('Invalid reviewed component Extrude body.')
    return record


def component_extrude_archive_used(manifest):
    from UI.model.snapshot import _feature_records

    found=False
    for args in _feature_records(manifest,'extrude'):
        if COMPONENT_EXTRUDE_TARGET in args:
            validate_component_extrude_target(args[COMPONENT_EXTRUDE_TARGET])
            validate_component_extrude_options(args)
            found=True
    return found


def validate_component_extrude_options(args):
    # This first reviewed scope uses the ordinary distance tool. No external
    # target face/plane or automatic root-wide scope can silently limit it.
    if (args.get('operation') not in ('join','cut','intersect')
            or args.get('extent','distance')!='distance' or args.get('second_extent') not in (None,'distance')
            or args.get('target') is not None or args.get('second_target') is not None
            or args.get('start') is not None or args.get('profile_faces') or args.get('curves')
            or args.get('affected') is not None or args.get('directional_all')
            or 'extrude_cut_targets' in args or 'extrude_intersect_targets' in args):
        raise ValueError('Component Extrude booleans require owned closed profiles, Distance extents and one reviewed body.')


def _members(graph,occurrence,names,base):
    record=active_component_creation(graph,occurrence)
    if record is None:
        raise ValueError('The reviewed editable component is no longer available.')
    _,_,owners=component_occurrence_projection(graph)
    names=tuple(names or ())
    if base is None or len(names)!=len(base.solids()) or len(set(names))!=len(names) or any(not name for name in names):
        raise ValueError('Component Extrude needs unique stable body identities.')
    members=tuple((index,name) for index,name in enumerate(names) if owners.get(name)==occurrence)
    return record[0],members


def active_extrude_targets(graph,occurrence):
    if graph is None:
        return ()
    component,members=_members(graph,occurrence,graph.body_names.get(graph.latest_solid_id),graph.latest_solid)
    return tuple((i,{'component':component,'occurrence':occurrence,'body':name}) for i,name in members)


def verify_owned_profiles(graph,profile_ids,scope):
    if not profile_ids or any(not isinstance(ident,str) for ident in profile_ids):
        raise ValueError('Choose a closed sketch profile owned by the active component.')
    for ident in set(profile_ids):
        step=graph.feature_step(ident)
        if (step is None or step.kind!='planar_sketch'
                or read_sketch_scope(step.parameters)!=(scope['component'],scope['occurrence'])):
            raise ValueError('Choose a closed sketch profile owned by the active component.')


def reviewed_owned_body_index(graph,record,names,base,*,label='Extrude'):
    validate_component_extrude_target(record)
    component,members=_members(graph,record['occurrence'],names,base)
    if component!=record['component']:
        raise ValueError(f'The reviewed component {label} owner changed.')
    indices=[i for i,name in members if name==record['body']]
    if len(indices)!=1:
        raise ValueError(f'The reviewed {label} body no longer belongs to the original component.')
    return indices[0]


def component_target_index(graph,record,names,base,profile_ids):
    index=reviewed_owned_body_index(graph,record,names,base)
    verify_owned_profiles(graph,profile_ids,record)
    return index


def prefix_component_target(features,results,record,names,base,profile_ids):
    prefix=SimpleNamespace(features=features,results=results,
                           feature_step=lambda key:next((step for step in features if step.id==key),None))
    return component_target_index(prefix,record,names,base,profile_ids)


def component_extrude_boolean(base,tool,index,operation,*,label='Extrude'):
    noun='extrusion' if label=='Extrude' else label
    solids=tuple(base.solids()) if base is not None else ()
    if (type(index) is not int or not 0<=index<len(solids) or operation not in ('cut','join','intersect')
            or tool is None or not tool.is_valid or not tool.solids()):
        raise ValueError(f'Choose a valid reviewed component body and {noun} tool.')
    original=solids[index]
    before=original.volume
    overlap=_solid_result(original.intersect(tool))
    shared=0. if overlap is None else sum(body.volume for body in overlap.solids())
    tolerance=max(1.e-7,before*1.e-9,tool.volume*1.e-9)
    if not math.isfinite(shared) or shared<0. or shared>min(before,tool.volume)+tolerance:
        raise ValueError(f'Could not verify the component {label} tool intersection.')
    if operation=='join':
        # No unowned body is fused. Also refuse creating a joined extension
        # that overlaps another occurrence's material, even if it is hidden.
        for other_index,other in enumerate(solids):
            if other_index==index:
                continue
            common=_solid_result(other.intersect(tool))
            if common is not None and sum(body.volume for body in common.solids())>tolerance:
                raise ValueError(f'The joined {noun} would overlap another unreviewed body.')
        result=_solid_result(original.fuse(tool))
        expected=before+tool.volume-shared
        if expected<=before+tolerance:
            raise ValueError(f'The {noun} would not add material to the reviewed body.')
    elif operation=='cut':
        result=_solid_result(original.cut(tool))
        expected=before-shared
        if shared<=tolerance:
            raise ValueError(f'The {noun} does not remove material from the reviewed component body.')
    else:
        result=overlap
        expected=shared
        if shared<=tolerance or before-shared<=tolerance:
            raise ValueError(f'The {noun} must partially intersect the reviewed component body.')
    if (result is None or len(result.solids())!=1 or not result.is_valid or expected<=tolerance
            or not math.isclose(result.volume,expected,rel_tol=2.e-6,abs_tol=1.e-6)):
        raise ValueError(f'The component {label} must retain one valid solid with the same body identity.')
    output=list(solids)
    output[index]=result.solids()[0]
    part=cad.Part(output)
    if (not part.is_valid or len(part.solids())!=len(solids)
            or any(not old.is_same(new) for i,(old,new) in enumerate(zip(solids,part.solids(),strict=True)) if i!=index)):
        raise ValueError(f'The component {label} did not preserve all unrelated bodies.')
    return ScopedBoolean(part,(index,),tuple(range(len(solids))))
