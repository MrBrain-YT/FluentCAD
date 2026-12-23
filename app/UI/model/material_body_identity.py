"""Review distinct unnamed parametric solids without replacing their geometry."""
from copy import deepcopy
from dataclasses import dataclass, replace

import build123d as cad

from UI.model.body_visibility import describe_body, resolve_body_reference, validate_body_reference


MATERIAL_IDENTITY_KIND = 'material_body_identity'
MATERIAL_IDENTITY_ARCHIVE = 530
_MAX_TARGETS = 16
_MAX_WITNESS = 2_000_000
_MAX_RECIPE = 6_000_000
_ID_ERROR = 'The selected body has an ambiguous identity. Material was not assigned.'
_GONE = 'A reviewed material body changed or is no longer unique. Its material was not transferred.'


class MaterialBodyUnavailable(ValueError):
    """The recipe is valid but no longer identifies its reviewed native solid."""


@dataclass(frozen=True)
class MaterialTargetReview:
    graph: object
    indices: tuple
    new_id_count: int


def _bodies_and_names(shape,names):
    bodies=tuple(shape.solids()) if hasattr(shape,'solids') else ()
    if not bodies or len(bodies)!=len(names) or len(bodies)>1024:
        raise ValueError('Select one or more solid bodies with identifiable model geometry.')
    return bodies,tuple(names)


def review_material_indices(shape,names,indices):
    bodies,names=_bodies_and_names(shape,names)
    indices=tuple(indices)
    if not indices or any(type(i) is not int or not 0<=i<len(bodies) for i in indices) or len(set(indices))!=len(indices):
        raise ValueError('Select at least one valid solid body.')
    if any(not isinstance(name,str) or not name or names.count(name)!=1
           for i in indices if (name:=names[i]) is not None):
        raise ValueError(_ID_ERROR)
    unnamed=tuple(i for i in indices if names[i] is None)
    if len(unnamed)>_MAX_TARGETS:
        raise ValueError('Review at most 16 unnamed bodies in one material assignment.')
    if not unnamed:
        return bodies,indices,()
    descriptions=tuple(map(describe_body,bodies))
    try:
        # Match against every solid, including already named ones. A visually
        # coincident duplicate is not uniquely selectable by its geometry.
        if any(resolve_body_reference(descriptions[i],bodies,descriptions=descriptions)!=i for i in unnamed):
            raise ValueError(_ID_ERROR)
    except ValueError as exc:
        raise ValueError(_ID_ERROR) from exc
    return bodies,indices,tuple((i,descriptions[i]) for i in unnamed)


def material_identity_records(args):
    if not isinstance(args,dict) or set(args)!={'witnesses'}:
        raise ValueError('Invalid reviewed material body identity.')
    rows=args['witnesses']
    if (not isinstance(rows,list) or not 1<=len(rows)<=_MAX_TARGETS
            or any(not isinstance(row,dict) or set(row)!={'geometry','reference'}
                   or not isinstance(row['geometry'],str) or not 0<len(row['geometry'])<=_MAX_WITNESS
                   for row in rows) or sum(len(row['geometry']) for row in rows)>_MAX_RECIPE):
        raise ValueError('Invalid or oversized reviewed material body witnesses.')
    for row in rows:
        validate_body_reference(row['reference'])
    return rows


def _verify_same_native_body(source,witness):
    from UI.model.solid_sweep_translation import _same_volume_set

    if (not isinstance(source,cad.Solid) or not isinstance(witness,cad.Solid)
            or not source.is_valid or not witness.is_valid):
        raise MaterialBodyUnavailable(_GONE)
    try:
        _same_volume_set(source,witness,_GONE)
    except (ValueError,RuntimeError) as exc:
        raise MaterialBodyUnavailable(_GONE) from exc


def _witness_solid(row):
    from UI.model.legacy_conversion import decode_body

    backup=decode_body(row['geometry'])
    solids=tuple(backup.solids())
    if len(solids)!=1 or not backup.is_valid:
        raise ValueError('Invalid reviewed material body witness geometry.')
    return solids[0]


def _identity(feature_id,slot):
    return f'body:{feature_id}:material-review:{slot}'


def rebuild_material_body_identity(feature_id,args,source,names):

    rows=material_identity_records(args)
    bodies,names=_bodies_and_names(source,names)
    descriptions=tuple(map(describe_body,bodies))
    result=list(names)
    claimed=set()
    for slot,row in enumerate(rows,1):
        try:
            index=resolve_body_reference(row['reference'],bodies,descriptions=descriptions)
        except ValueError as exc:
            raise MaterialBodyUnavailable(_GONE) from exc
        identity=_identity(feature_id,slot)
        if index in claimed or names[index] is not None or identity in names:
            raise MaterialBodyUnavailable(_GONE)
        _verify_same_native_body(bodies[index],_witness_solid(row))
        claimed.add(index)
        result[index]=identity
    # Only names change. In particular no imported snapshot replaces
    # timeline geometry, no sibling names change, and no old material moves.
    return source,tuple(result)


def prepare_reviewed_material_targets(graph,indices,*,step_name='Review material bodies'):
    from UI.model.feature_graph import Feature
    from UI.model.legacy_conversion import encode_body

    source_id=graph.latest_solid_id
    source=graph.latest_solid
    names=graph.body_names.get(source_id,())
    bodies,indices,unnamed=review_material_indices(source,names,indices)
    if not unnamed:
        graph.edit_body_material(indices,None)
        return MaterialTargetReview(graph,indices,0)
    named=tuple(index for index in indices if names[index] is not None)
    if named:
        graph.edit_body_material(named,None)
    witnesses=[]
    size=0
    for index,reference in unnamed:
        data=encode_body(bodies[index])
        size+=len(data)
        if len(data)>_MAX_WITNESS or size>_MAX_RECIPE:
            raise ValueError('The selected bodies are too large for a safe material identity review.')
        witnesses.append({'reference':reference,'geometry':data})
    feature=Feature.create(step_name,MATERIAL_IDENTITY_KIND,{'witnesses':witnesses},source_id)
    candidate=graph.inserting(len(graph.features),[feature])
    if (feature.id in candidate.blocked or candidate.latest_solid_id!=feature.id
            or candidate.latest_solid is not source or candidate.blocked.keys()-graph.blocked.keys()):
        raise ValueError('Could not retain the existing solid geometry for material identity review.')
    candidate.edit_body_material(indices,None)
    return MaterialTargetReview(candidate,indices,len(unnamed))


@dataclass(frozen=True)
class MaterialRepairRow:
    slot: int
    original: dict
    material: str | None
    retained_index: int | None


@dataclass(frozen=True)
class MaterialRepairCandidate:
    index: int
    reference: dict


def material_repair_visible(graph,feature_id):
    step=graph.feature_step(feature_id) if graph is not None else None
    return (step is not None and step.kind==MATERIAL_IDENTITY_KIND and not step.suppressed
            and feature_id in graph.blocked and step.input_id==graph.latest_solid_id
            and graph.latest_solid is not None)


@dataclass(frozen=True)
class MaterialIdentityRepair:
    graph: object
    revision: dict
    step: object
    source: object
    rows: tuple
    candidates: tuple

    def validate_choices(self,choices):
        missing={row.slot for row in self.rows if row.retained_index is None}
        available={candidate.index for candidate in self.candidates}
        if (not isinstance(choices,dict) or any(type(slot) is not int for slot in choices)
                or set(choices)!=missing or any(type(index) is not int or index not in available
                                                 for index in choices.values())):
            raise ValueError('Choose an unnamed replacement for every changed material body.')
        if len(set(choices.values()))!=len(choices):
            raise ValueError('Choose a different body for each material assignment.')

    def candidate_graph(self,choices):
        from UI.model.legacy_conversion import encode_body

        if (self.graph.to_data()!=self.revision or self.graph.latest_solid is not self.source
                or not material_repair_visible(self.graph,self.step.id)):
            raise ValueError('The model changed while repairing material assignments.')
        self.validate_choices(choices)
        references={row.index:row.reference for row in self.candidates}
        bodies=tuple(self.source.solids())
        original=material_identity_records(self.step.parameters)
        revised=[]
        total=0
        for row,old in zip(self.rows,original,strict=True):
            if row.retained_index is not None:
                witness=deepcopy(old)
            else:
                index=choices[row.slot]
                witness={'reference':deepcopy(references[index]),'geometry':encode_body(bodies[index])}
            size=len(witness['geometry'])
            total+=size
            if size>_MAX_WITNESS or total>_MAX_RECIPE:
                raise ValueError('The selected bodies are too large for a safe material identity review.')
            revised.append(witness)
        graph=self.graph.replacing(replace(self.step,parameters={'witnesses':revised}))
        if (self.step.id not in graph.results or self.step.id in graph.blocked
                or graph.blocked.keys()-self.graph.blocked.keys()
                or any(issues.keys()-self.graph.link_issues.get(key,{}).keys() for key,issues in graph.link_issues.items())):
            raise ValueError('Repair would leave a dependent model operation unresolved.')
        rebuilt=graph.body_names[self.step.id]
        for row in self.rows:
            index=row.retained_index if row.retained_index is not None else choices[row.slot]
            if rebuilt[index]!=_identity(self.step.id,row.slot):
                raise ValueError('Could not retain the reviewed material assignment identities.')
        return graph


def plan_material_identity_repair(graph,feature_id):
    """Keep exact matches, offer unique unnamed solids only for lost slots."""
    if not material_repair_visible(graph,feature_id):
        raise ValueError('Review the blocked material step on its original solid state.')
    step=graph.feature_step(feature_id)
    source=graph.latest_solid
    bodies,names=_bodies_and_names(source,graph.body_names.get(step.input_id,()))
    revision=graph.to_data()
    materials=revision.get('body_materials',{})
    descriptions=tuple(map(describe_body,bodies))
    claimed=set()
    rows=[]
    for slot,store in enumerate(material_identity_records(step.parameters),1):
        previous=_witness_solid(store)
        try:
            index=resolve_body_reference(store['reference'],bodies,descriptions=descriptions)
            if names[index] is not None or index in claimed:
                raise MaterialBodyUnavailable(_GONE)
            _verify_same_native_body(bodies[index],previous)
        except ValueError:
            index=None
        if index is not None:
            claimed.add(index)
        material=materials.get(_identity(step.id,slot),{}).get('name')
        rows.append(MaterialRepairRow(slot,deepcopy(store['reference']),material,index))
    candidates=[]
    for index,name in enumerate(names):
        if name is not None or index in claimed or not bodies[index].is_valid:
            continue
        try:
            matched=resolve_body_reference(descriptions[index],bodies,descriptions=descriptions)
        except ValueError:
            continue
        if matched==index:
            candidates.append(MaterialRepairCandidate(index,descriptions[index]))
    missing=sum(row.retained_index is None for row in rows)
    if not missing or len(candidates)<missing:
        raise ValueError('There are not enough uniquely identifiable unnamed bodies to repair these assignments.')
    return MaterialIdentityRepair(graph,revision,step,source,tuple(rows),tuple(candidates))


def is_material_identity_alias(previous,current,before,after):
    if (after['parameters']!=before['parameters']
            or after.get('parameter_annotations')!=before.get('parameter_annotations')
            or current.latest_solid is not previous.latest_solid):
        return False
    old,new=before['features'],after['features']
    if len(new)==len(old)+1 and new[:-1]==old:
        record=new[-1]
    elif len(new)==len(old) and before.get('body_materials')==after.get('body_materials'):
        changed=[(a,b) for a,b in zip(old,new,strict=True) if a!=b]
        if len(changed)!=1:
            return False
        prior,record=changed[0]
        if (prior.get('id') not in previous.blocked or
                {k:v for k,v in prior.items() if k!='parameters'} !=
                {k:v for k,v in record.items() if k!='parameters'}):
            return False
    else:
        return False
    return (record.get('kind')==MATERIAL_IDENTITY_KIND and record.get('input_id')==previous.latest_solid_id
            and current.latest_solid_id==record.get('id'))


def material_identity_archive_used(manifest):
    from UI.model.snapshot import _feature_records

    found=False
    for args in _feature_records(manifest,MATERIAL_IDENTITY_KIND):
        material_identity_records(args)
        found=True
    return found
