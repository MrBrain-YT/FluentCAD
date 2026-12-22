"""Transactional direct modeling for reviewed native-solid workspaces.

The first frozen body is the persistent direct modeling base. Solid commands
still use their ordinary native preview and validation, then the accepted
geometry is baked into the base (not appended to the modeling Timeline).
Independent construction and sketch objects remain editable. A reference
that depends on vanished geometry, an unsupported semantic object, or an
unverified body conversion is rejected rather than silently discarded.
"""
from dataclasses import dataclass, replace
from copy import deepcopy
import math

from UI.model.body_visibility import describe_body
from UI.model.direct_model_cut import _confirmed_result
from UI.model.derive_parameters import PARAMETER_LINKS
from UI.model.feature_graph import Feature,FeatureGraph,feature_dependencies
from UI.model.legacy_conversion import encode_body

DIRECT_DOCUMENT_MODE = 'direct_document_mode'
DIRECT_DOCUMENT_ARCHIVE = 375

AUXILIARY_KINDS = frozenset({
    'datum_plane','datum_axis','datum_point','planar_sketch','rectangle_sketch',
})
NATIVE_SOLID_KINDS = frozenset({
    'primitive','placed_primitive','frozen_body','base_feature',
    'extrude','revolve','sweep','loft','pipe','coil','fillet','chamfer','combine',
    'shell','draft','hole','thread','move','scale','mirror','material_mirror',
    'press_pull','replace_face','delete_face_heal','move_planar_faces',
    'split_body','split_face','face_pattern','feature_pattern','rectangular_pattern',
    'circular_pattern','path_pattern','delete_body','boundary_fill','rib','web',
    'emboss','linear_solid_sweep',
})


@dataclass(frozen=True)
class DirectDocumentPlan:
    root_id: str
    removed: tuple
    retained: tuple


def direct_document_root(graph):
    if graph is None:
        return None
    features=graph.features
    if features and features[0].parameters.get(DIRECT_DOCUMENT_MODE) is True:
        return features[0].id
    return None


def validate_direct_document_marker(features):
    for index,step in enumerate(features):
        if DIRECT_DOCUMENT_MODE not in step.parameters:
            continue
        if (index!=0 or step.kind!='frozen_body' or step.input_id is not None or step.suppressed
                or step.parameters[DIRECT_DOCUMENT_MODE] is not True
                or set(step.parameters)!={'brep','body_lineage',DIRECT_DOCUMENT_MODE}):
            raise ValueError('Invalid direct modeling document base.')


def validate_direct_document_archive(manifest):
    from UI.model.snapshot import _snapshot_graph_records

    found=False
    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph,dict) or not isinstance(graph.get('features'),list):
            continue
        rows=graph['features']
        for index,row in enumerate(rows):
            args=row.get('parameters') if isinstance(row,dict) else None
            if not isinstance(args,dict) or DIRECT_DOCUMENT_MODE not in args:
                continue
            if (index!=0 or row.get('kind')!='frozen_body' or row.get('input_id') is not None
                    or row.get('suppressed') is not False or args[DIRECT_DOCUMENT_MODE] is not True
                    or set(args)!={'brep','body_lineage',DIRECT_DOCUMENT_MODE}
                    or any(not isinstance(aux,dict) or aux.get('kind') not in AUXILIARY_KINDS
                           for aux in rows[1:])):
                raise ValueError('Invalid direct modeling document archive.')
            found=True
    return found


def plan_direct_document(graph,*,root_id=None):
    if graph is None or graph.latest_solid_id is None or graph.latest_solid is None or not graph.latest_solid.solids():
        raise ValueError('Direct Modeling Mode needs at least one active native solid.')
    from UI.model.design_intent import ASSEMBLY_DESIGN

    if graph.design_intent==ASSEMBLY_DESIGN:
        raise ValueError('Direct Modeling Mode currently supports Part and Hybrid solid designs, not Assembly.')
    root_id=root_id or direct_document_root(graph) or graph.latest_solid_id
    features=graph.features
    if root_id not in {step.id for step in features}:
        raise ValueError('The direct modeling base is missing.')
    if graph.drilled_threads:
        raise ValueError('Direct Modeling Mode cannot discard cosmetic hole threads. Model or remove them first.')
    removed,retained=[],[]
    for step in features:
        if step.kind in AUXILIARY_KINDS:
            retained.append(step)
            continue
        if (step.kind not in NATIVE_SOLID_KINDS or PARAMETER_LINKS in step.parameters
                or 'legacy_backup' in step.parameters or step.kind=='thread' and step.parameters.get('modeled') is False):
            raise ValueError(f'Direct Modeling Mode cannot safely flatten {step.name}.')
        if step.id not in graph.results and not step.suppressed:
            raise ValueError(f'Direct Modeling Mode cannot flatten unresolved operation {step.name}.')
        if step.id!=root_id:
            removed.append(step)
    retained_ids={step.id for step in retained}
    allowed=retained_ids|{root_id}
    for step in retained:
        refs=feature_dependencies(step)
        if refs-allowed:
            raise ValueError(f'{step.name}: a sketch or construction object refers to a removed modeling step.')
        if step.id in graph.blocked and not step.suppressed:
            raise ValueError(f'{step.name}: repair the unresolved object before changing modeling mode.')
    return DirectDocumentPlan(root_id,tuple(removed),tuple(retained))


def _freeze(graph,plan):
    solid=graph.latest_solid
    names=graph.body_names[graph.latest_solid_id]
    bodies=tuple(solid.solids())
    root=Feature(plan.root_id,'Direct Modeling Base','frozen_body',{
        'brep':encode_body(solid),
        'body_lineage':[{'name':name,'reference':describe_body(body)}
                        for name,body in zip(names,bodies,strict=True)],
        DIRECT_DOCUMENT_MODE:True,
    },None)
    candidate=FeatureGraph([root,*plan.retained],graph.parameters,design_intent=graph.design_intent)
    candidate.inherit_body_materials(graph)
    if not _confirmed_result(solid,candidate.latest_solid,names,candidate.body_names[plan.root_id]):
        raise ValueError('The direct modeling base could not retain the exact reviewed body geometry and identities.')
    # BREP serialization is native. Also verify mass separately, rather
    # than trusting sampled edges or bounding boxes as sufficient evidence.
    if not math.isclose(solid.volume,candidate.latest_solid.volume,rel_tol=2.e-8,abs_tol=1.e-7):
        raise ValueError('The direct modeling base changed the solid volume.')
    _verify_retained_objects(graph,candidate,plan.retained)
    return candidate


def _verify_retained_objects(graph,candidate,retained):
    for step in retained:
        key=step.id
        if (candidate.blocked.get(key)!=graph.blocked.get(key)
                or candidate.link_issues.get(key)!=graph.link_issues.get(key)
                or not _confirmed_result(graph.results.get(key),candidate.results.get(key),
                                         graph.body_names.get(key,()),candidate.body_names.get(key,()))):
            raise ValueError(f'{step.name}: direct modeling would change a retained sketch or construction object.')
        old,new=graph.measurements.get(key,{}),candidate.measurements.get(key,{})
        if old.keys()!=new.keys() or any(not math.isclose(value,new[name],rel_tol=1.e-7,abs_tol=1.e-8)
                                        for name,value in old.items()):
            raise ValueError(f'{step.name}: direct modeling would change a published sketch measurement.')


def enter_direct_document(graph):
    if direct_document_root(graph) is not None:
        raise ValueError('The document is already in Direct Modeling Mode.')
    return _freeze(graph,plan_direct_document(graph))


def leave_direct_document(graph):
    root_id=direct_document_root(graph)
    if root_id is None:
        raise ValueError('The document is already in Parametric Modeling Mode.')
    root=graph.feature_step(root_id)
    args=deepcopy(root.parameters)
    args.pop(DIRECT_DOCUMENT_MODE)
    # No reconstruction from old operations: start a new parametric history
    # using the currently reviewed direct solid and existing auxiliary objects.
    result=FeatureGraph([replace(root,parameters=args,name='Direct Modeling Base'),*graph.features[1:]],
                        graph.parameters,design_intent=graph.design_intent)
    result.inherit_body_materials(graph)
    if not _confirmed_result(graph.latest_solid,result.latest_solid,graph.body_names[root_id],result.body_names[root_id]):
        raise ValueError('The current direct solid could not become a new parametric base.')
    _verify_retained_objects(graph,result,graph.features[1:])
    return result


def finalize_direct_document_edit(previous,candidate):
    """Called only at an accepted UI command boundary, before scene mutation."""
    root_id=direct_document_root(previous)
    if root_id is None or direct_document_root(candidate)!=root_id:
        raise ValueError('The direct modeling context changed. Reopen this command.')
    candidate.inherit_body_materials(previous)
    plan=plan_direct_document(candidate,root_id=root_id)
    if not plan.removed:
        # Ordinary changes to independent sketches, construction or
        # material/parameter metadata are not solid timeline steps.
        return candidate
    return _freeze(candidate,plan)
