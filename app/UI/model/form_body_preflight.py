"""Read-only Repair Body review for an already authored Form Bridge or open quilt."""
from dataclasses import dataclass

import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.Standard import Standard_Failure

from UI.model.form_box import FORM_BOX_KIND
from UI.model.form_box_preflight import inspect_form_box
from UI.model.form_bridge import FORM_BRIDGE_KIND, bridge_options, build_form_bridge
from UI.model.form_bridge_chain import (
    FORM_BRIDGE_CHAIN_KIND, authored_form_chain_members, bridge_chain_ids,
    check_saved_form_bridge_chain, reserved_form_chain_owners,
)
from UI.model.form_bridge_quilt import (
    FORM_BRIDGE_QUILT_KIND, FormQuiltBoundary, FormQuiltIssue, FormQuiltRejected, _checked_shell,
    _face_sides, _reviewed_faces, _build_shell, _SEAM_TOL,
)
from UI.model.form_plane import FORM_PLANE_KIND, FormPlaneProjectionError, build_form_plane
from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND, _copy_matches
from UI.model.form_tolerance_findings import FormToleranceFinding, ordered_tolerance_findings
from UI.model.form_warped_bridge import BridgeProjectionRisk
from UI.model.surface_body import SewnSurfaceBody, SurfaceBody


_BRIDGE_PREFLIGHT_KINDS = frozenset((FORM_BRIDGE_KIND, FORM_BRIDGE_QUILT_KIND))
_PLANE_PREFLIGHT_KINDS = frozenset((FORM_PLANE_KIND, FORM_PLANE_OUTPUT_KIND))
FORM_BODY_PREFLIGHT_KINDS = _BRIDGE_PREFLIGHT_KINDS | _PLANE_PREFLIGHT_KINDS | {
    FORM_BOX_KIND, FORM_BRIDGE_CHAIN_KIND,
}


@dataclass(frozen=True, slots=True)
class FormBodyPreflight:
    feature_id: str
    source_ids: tuple = ()
    operands: tuple = ()
    shell_checked: bool = False
    issue: FormQuiltIssue | None = None
    projection_risk: BridgeProjectionRisk | FormPlaneProjectionError | None = None
    support: cad.Plane | None = None
    inspected_kind: str | None = None
    points: tuple = ()
    paths: tuple = ()
    cage_bounds: tuple = ()
    findings: tuple = ()
    unavailable_names: tuple = ()

    @property
    def passed(self):
        return self.issue is None


def inspect_form_bridge_body(graph, feature_id):
    """Diagnose the exact saved body, not a resown substitute for a broken quilt.

    Editable bridges use existing checked source bodies and a disposable
    preconversion sewing. A finished quilt instead checks the actual
    saved shell against those same proven charts. Any missing timeline
    result remains a blocker, even if a disposable rebuild would work.
    """
    step = graph.feature_step(feature_id)
    if step is None or step.suppressed or step.kind not in _BRIDGE_PREFLIGHT_KINDS:
        raise ValueError('Choose an active Form Bridge or linked Form quilt to inspect.')
    quilt = step if step.kind == FORM_BRIDGE_QUILT_KIND else None
    bridge = graph.feature_step(step.input_id) if quilt is not None else step
    if bridge is None or bridge.suppressed or bridge.kind != FORM_BRIDGE_KIND:
        return FormBodyPreflight(feature_id,issue=FormQuiltIssue(
            'missing-bridge','The open Form quilt has no active original bridge.'))
    ids = ()
    support = None
    operands = ()

    def problem(code, message, *, owners=(), risk=None):
        return FormBodyPreflight(feature_id,ids,operands,issue=FormQuiltIssue(code,message,owners),
                                 projection_risk=risk,support=support)

    try:
        last_id, *_ = bridge_options(bridge.parameters)
        ids = bridge.input_id,bridge.id,last_id
        sources = tuple(graph.feature_step(key) for key in ids[::2])
        if (len(set(ids)) != 3 or any(source is None or source.suppressed or source.kind != FORM_PLANE_KIND
                                      or type(graph.results.get(source.id)) is not SurfaceBody for source in sources)):
            return problem('missing-source','Both original Form Planes must remain active to inspect the bridge.')
        first,last = sources
        support = graph.results.get(first.input_id)
        if first.input_id != last.input_id or first.input_id is not None and not isinstance(support,cad.Plane):
            return problem('missing-support','The original Form Planes do not share an active support.')
        source_bodies = tuple(graph.results[source.id] for source in sources)
        operands = tuple((source.id,source.name,body.face)
                         for source,body in zip(sources,source_bodies,strict=True))
        live = graph.results.get(bridge.id)
        if live is None:
            build_form_bridge(bridge,graph.features,graph.results)
            return problem('missing-result','The Form bridge result must be rebuilt before conversion.',owners=(bridge.id,))
        if type(live) is not SurfaceBody:
            return problem('invalid-result','The active result is not the original editable Form bridge.',owners=(bridge.id,))
        operands = (operands[0],(bridge.id,bridge.name,live.face),operands[1])
        axis,_,faces = _reviewed_faces(bridge,(source_bodies[0],live,source_bodies[1]),sources,support)
        if quilt is None:
            _build_shell(faces,axis,ids)
        else:
            actual = graph.results.get(quilt.id)
            if (type(actual) is not SewnSurfaceBody or actual.operation != FORM_BRIDGE_QUILT_KIND
                    or actual.source_ids != ids or not isinstance(actual.shell,cad.Shell)):
                return problem('quilt-result','The saved open Form result no longer identifies its three original faces.',
                               owners=(quilt.id,))
            checked = _checked_shell(actual.shell,faces,axis,ids)
            if (len(actual.source_faces) != 3 or any(
                    not a.is_same(b) for a,b in zip(actual.source_faces,checked.source_faces,strict=True))
                    or len(actual.free_edges) != len(checked.free_edges)
                    or any(sum(a.is_same(b) for b in actual.free_edges) != 1 for a in checked.free_edges)):
                return problem('quilt-record','The saved quilt record no longer matches the verified shell perimeter.',
                               owners=(quilt.id,))
    except FormQuiltRejected as error:
        return FormBodyPreflight(feature_id,ids,operands,issue=error.issue,support=support,findings=error.findings)
    except BridgeProjectionRisk as error:
        return problem('projection',str(error),risk=error)
    except (ValueError,RuntimeError,Standard_Failure) as error:
        return problem('recipe',str(error))
    return FormBodyPreflight(feature_id,ids,operands,shell_checked=quilt is not None,support=support,inspected_kind=step.kind)


def _form_plane_chart_issue(original, candidate, owner):
    if not _copy_matches(original,candidate):
        return FormQuiltIssue('plane-chart','The Form Plane result no longer matches its authored native chart.',(owner,)),()
    sides=_face_sides(candidate,owner,code='plane-boundaries')
    measurements=tuple((direction,BRep_Tool.Tolerance_s(edge.wrapped)) for direction,edge in sides.items())
    if any(not math.isfinite(value) or value < 0. for _,value in measurements):
        return FormQuiltIssue('plane-edge-measurement','A native Form Plane boundary has an invalid tolerance.',(owner,)),()
    findings=ordered_tolerance_findings(
        FormToleranceFinding('boundary',value,_SEAM_TOL,boundaries=(FormQuiltBoundary(owner,direction),))
        for direction,value in measurements if value > _SEAM_TOL)
    if findings:
        return FormQuiltIssue('plane-edge-tolerance','A native Form Plane boundary exceeds the reviewed tolerance.',
                              boundaries=tuple(item.boundaries[0] for item in findings)),findings
    return None,()


def inspect_form_plane_body(graph, step):
    """Review one authored native chart and, optionally, its actual linked face."""
    saved = step.kind == FORM_PLANE_OUTPUT_KIND
    source = graph.feature_step(step.input_id) if saved else step
    ids, operands, support = (), (), None

    def result(issue=None, *, risk=None, findings=()):
        return FormBodyPreflight(step.id,ids,operands,issue=issue,projection_risk=risk,support=support,
                                 inspected_kind=step.kind,findings=findings)

    def rejected(code,message,owner):
        return result(FormQuiltIssue(code,message,(owner,)))

    if source is None or source.suppressed or source.kind != FORM_PLANE_KIND:
        return rejected('missing-plane','The linked surface has no active original Form Plane.',step.id)
    ids = (source.id,step.id) if saved else (source.id,)
    support=graph.results.get(source.input_id)
    if source.input_id is not None and not isinstance(support,cad.Plane):
        return rejected('missing-support','The original Form Plane support is unavailable.',source.id)
    try:
        expected=build_form_plane(source.parameters,support)
        live=graph.results.get(source.id)
        if type(live) is not SurfaceBody or live.operation != FORM_PLANE_KIND:
            return rejected('missing-plane-result','Rebuild the original Form Plane before conversion.',source.id)
        operands=((source.id,source.name,live.face),)
        issue,findings=_form_plane_chart_issue(expected.face,live.face,source.id)
        if issue is not None:
            return result(issue,findings=findings)
        if saved:
            actual=graph.results.get(step.id)
            if (step.parameters or type(actual) is not SurfaceBody or actual.operation != FORM_PLANE_OUTPUT_KIND
                    or actual.face.is_same(live.face)):
                return rejected('linked-plane-result','The saved Form surface is not an independent copy of the original chart.',step.id)
            operands=(*operands,(step.id,step.name,actual.face))
            issue,findings=_form_plane_chart_issue(live.face,actual.face,step.id)
            if issue is not None:
                return result(issue,findings=findings)
    except FormQuiltRejected as error:
        return result(error.issue)
    except FormPlaneProjectionError as error:
        return result(FormQuiltIssue('plane-projection',str(error),(source.id,)),risk=error)
    except (ValueError,RuntimeError,Standard_Failure) as error:
        return rejected('plane-recipe',str(error),source.id if not saved or len(operands)<2 else step.id)
    return result()


def inspect_form_chain_body(graph, step):
    """Match the actual saved multi-bridge shell to every authored source.

    A blocked source or absent saved result is reported before any shell
    check. Native tolerance evidence comes only from the stored topology.
    """
    ids, operands, support = (), (), None

    def result(issue=None, findings=(), unavailable_names=()):
        return FormBodyPreflight(step.id, ids, operands, shell_checked=issue is None,
                                 issue=issue, support=support, inspected_kind=step.kind, findings=findings,
                                 unavailable_names=unavailable_names)

    def rejected(code, message, owners):
        return result(FormQuiltIssue(code, message, owners))

    try:
        bridge_ids = bridge_chain_ids(step.parameters)
        reserved = reserved_form_chain_owners(bridge_ids, graph.features)
        records = {record.id: record for record in graph.features if record.id in reserved}
        missing = tuple(record.id for record in records.values()
                        if record.suppressed or type(graph.results.get(record.id)) is not SurfaceBody)
        absent = tuple(sorted(reserved - records.keys()))
        if missing or absent:
            ids = (*records, *absent)
            operands = tuple((record.id, record.name, body.face)
                             for record in records.values()
                             if not record.suppressed and type(body := graph.results.get(record.id)) is SurfaceBody)
            issue = FormQuiltIssue('missing-chain-members',
                                  'The saved Form chain cannot be checked until its original members are restored.',
                                  (*missing, *absent))
            return result(issue, unavailable_names=tuple(records[key].name for key in missing))
        _, members, support_id = authored_form_chain_members(bridge_ids, graph.features)
        ids = tuple(member.id for member in members)
        operands = tuple((member.id, member.name, graph.results[member.id].face) for member in members)
        support = graph.results.get(support_id)
        check_saved_form_bridge_chain(step, graph.features, graph.results, source_ids=ids)
    except FormQuiltRejected as error:
        return result(error.issue, error.findings)
    except (ValueError, RuntimeError, Standard_Failure) as error:
        return rejected('chain-recipe', str(error), (step.id,))
    return result()


def inspect_form_body(graph, feature_id):
    step=graph.feature_step(feature_id)
    if step is None or step.suppressed or step.kind not in FORM_BODY_PREFLIGHT_KINDS:
        raise ValueError('Choose an active supported Form feature to inspect.')
    if step.kind in _PLANE_PREFLIGHT_KINDS:
        return inspect_form_plane_body(graph,step)
    if step.kind == FORM_BRIDGE_CHAIN_KIND:
        return inspect_form_chain_body(graph, step)
    if step.kind == FORM_BOX_KIND:
        checked=inspect_form_box(graph,step)
        return FormBodyPreflight(step.id,operands=checked.operands,issue=checked.issue,inspected_kind=step.kind,
                                 points=checked.points,paths=checked.paths,cage_bounds=checked.cage_bounds,
                                 findings=checked.findings)
    return inspect_form_bridge_body(graph,feature_id)
