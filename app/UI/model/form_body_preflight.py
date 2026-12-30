"""Read-only review of editable Forms and their exact saved geometry."""
from dataclasses import dataclass

import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.Standard import Standard_Failure

from UI.model.form_box import FORM_BOX_KIND
from UI.model.form_box_preflight import inspect_finished_form_box, inspect_form_box
from UI.model.form_box_solid_output import FORM_BOX_SOLID_KIND
from UI.model.form_bridge import FORM_BRIDGE_KIND, bridge_options, build_form_bridge
from UI.model.form_bridge_output import FORM_BRIDGE_OUTPUT_KIND
from UI.model.form_bridge_chain import (
    FORM_BRIDGE_CHAIN_KIND, authored_form_chain_members, bridge_chain_ids,
    review_saved_form_bridge_chain, reserved_form_chain_owners,
)
from UI.model.form_bridge_quilt import (
    FORM_BRIDGE_QUILT_KIND, FormQuiltBoundary, FormQuiltIssue, FormQuiltRejected, _review_shell_topology, quilt_tolerance_issue,
    _face_sides, _reviewed_faces, _build_shell, _SEAM_TOL,
)
from UI.model.form_chain_surface import FORM_CHAIN_SHELL_KIND
from UI.model.form_plane import FORM_PLANE_KIND, FormPlaneProjectionError, build_form_plane
from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND, _copy_matches
from UI.model.form_plane_mosaic import FORM_MOSAIC_KIND, mosaic_tiles, review_saved_mosaic
from UI.model.form_t_junction import FORM_T_JUNCTION_KIND,t_junction_ids,review_saved_t_junction,t_finding_path
from UI.model.form_tolerance_findings import (FormToleranceFinding, measured_face_tolerance, ordered_tolerance_findings)
from UI.model.form_warped_bridge import BridgeProjectionRisk
from UI.model.surface_body import SewnSurfaceBody, SurfaceBody


_BRIDGE_PREFLIGHT_KINDS = frozenset((FORM_BRIDGE_KIND, FORM_BRIDGE_QUILT_KIND, FORM_BRIDGE_OUTPUT_KIND))
_PLANE_PREFLIGHT_KINDS = frozenset((FORM_PLANE_KIND, FORM_PLANE_OUTPUT_KIND))
FORM_BODY_PREFLIGHT_KINDS = _BRIDGE_PREFLIGHT_KINDS | _PLANE_PREFLIGHT_KINDS | {
    FORM_BOX_KIND, FORM_BRIDGE_CHAIN_KIND, FORM_BOX_SOLID_KIND, FORM_CHAIN_SHELL_KIND, FORM_MOSAIC_KIND, FORM_T_JUNCTION_KIND,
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
    saved_geometry: bool = False  # operands are the proven actual saved shell faces

    @property
    def passed(self):
        return self.issue is None


def _check_finished_bridge_face(actual, bridge, originals, output):
    if (output.parameters or type(actual) is not SurfaceBody or actual.operation != FORM_BRIDGE_OUTPUT_KIND):
        raise FormQuiltRejected('bridge-output-result', 'The saved Form Bridge surface is unavailable.',
                                features=(output.id,))
    face = actual.face
    try:
        matches = _copy_matches(bridge, face)
    except (ValueError, Standard_Failure):
        matches = False
    if not matches:
        raise FormQuiltRejected('bridge-output-chart',
                                'The saved Form Bridge surface no longer matches the original exact chart.',
                                features=(output.id,))
    sides = _face_sides(face, output.id, code='bridge-output-boundaries')
    native_surface = BRep_Tool.Surface_s(face.wrapped)
    written_borders, written_vertices = tuple(face.edges()), tuple(face.vertices())
    if any(native_surface == BRep_Tool.Surface_s(reference.wrapped)
           or face.wrapped.IsPartner(reference.wrapped)
           or any(part.wrapped.IsPartner(other.wrapped) for part in written_borders for other in reference.edges())
           or any(part.wrapped.IsPartner(other.wrapped) for part in written_vertices for other in reference.vertices())
           for reference in originals):
        raise FormQuiltRejected('bridge-output-alias', 'The saved Form Bridge surface shares its original topology.',
                                features=(output.id,))
    measured_face = measured_face_tolerance(face, output.id, _SEAM_TOL)
    findings = [measured_face] if measured_face is not None else []

    def measure(shape, message):
        value = BRep_Tool.Tolerance_s(shape.wrapped)
        if not math.isfinite(value) or value < 0.:
            raise FormQuiltRejected('bridge-output-measurement', message, features=(output.id,))
        return value

    for side, edge in sides.items():
        tolerance = measure(edge, 'A saved Form Bridge boundary has an invalid native tolerance.')
        if tolerance > _SEAM_TOL:
            findings.append(FormToleranceFinding('boundary', tolerance, _SEAM_TOL,
                                                 boundaries=(FormQuiltBoundary(output.id, side),)))
    corner_points = {}
    for vertex in face.vertices():
        corner = tuple(sorted(side for side, edge in sides.items()
                              if any(endpoint.is_same(vertex) for endpoint in edge.vertices())))
        if len(corner) != 2 or corner[0][0] == corner[1][0] or corner in corner_points:
            raise FormQuiltRejected('bridge-output-corner', 'The saved Form Bridge lost a verified corner.',
                                    features=(output.id,))
        point = tuple(vertex.center())
        if not all(map(math.isfinite, point)):
            raise FormQuiltRejected('bridge-output-corner', 'The saved Form Bridge lost a verified corner.',
                                    features=(output.id,))
        corner_points[corner] = point
        tolerance = measure(vertex, 'A saved Form Bridge corner has an invalid native tolerance.')
        if tolerance > _SEAM_TOL:
            findings.append(FormToleranceFinding('corner', tolerance, _SEAM_TOL,
                                                 boundaries=tuple(FormQuiltBoundary(output.id, side) for side in corner),
                                                 features=(output.id,), point=point))
    if len(corner_points) != 4:
        raise FormQuiltRejected('bridge-output-corner', 'The saved Form Bridge lost a verified corner.',
                                features=(output.id,))
    return ordered_tolerance_findings(findings)


def inspect_form_bridge_body(graph, feature_id):
    """Diagnose the exact saved body, not a resown substitute for a broken quilt.

    Editable bridges use existing checked source bodies and disposable
    preconversion sewing. Finished quilts and faces check actual saved
    topology against the same proven charts, without rebuilding the result.
    A missing timeline result is a blocker.
    """
    step = graph.feature_step(feature_id)
    if step is None or step.suppressed or step.kind not in _BRIDGE_PREFLIGHT_KINDS:
        raise ValueError('Choose an active Form Bridge or linked Form quilt to inspect.')
    quilt = step if step.kind == FORM_BRIDGE_QUILT_KIND else None
    finished = step if step.kind == FORM_BRIDGE_OUTPUT_KIND else None
    bridge = graph.feature_step(step.input_id) if quilt is not None or finished is not None else step
    if bridge is None or bridge.suppressed or bridge.kind != FORM_BRIDGE_KIND:
        message = ('The saved Form Bridge surface has no active original bridge.' if finished is not None
                   else 'The open Form quilt has no active original bridge.')
        return FormBodyPreflight(feature_id, issue=FormQuiltIssue('missing-bridge', message),
                                 inspected_kind=step.kind)
    ids = ()
    support = None
    operands = ()

    def problem(code, message, *, owners=(), risk=None):
        return FormBodyPreflight(feature_id,ids,operands,issue=FormQuiltIssue(code,message,owners),
                                 projection_risk=risk,support=support,inspected_kind=step.kind)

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
        if finished is not None:
            actual = graph.results.get(finished.id)
            if type(actual) is SurfaceBody and actual.operation == FORM_BRIDGE_OUTPUT_KIND:
                operands = (*operands, (finished.id, finished.name, actual.face))
            findings = _check_finished_bridge_face(actual, live.face, faces, finished)
            if findings:
                issue = FormQuiltIssue('bridge-output-tolerance',
                                      ('The saved Form Bridge exceeds the reviewed face, boundary or corner tolerance.'
                                       if any(item.kind == 'face' for item in findings) else
                                       'The saved Form Bridge exceeds the reviewed boundary or corner tolerance.'),
                                      features=tuple(dict.fromkeys(owner for item in findings for owner in item.features)),
                                      boundaries=tuple(dict.fromkeys(side for item in findings for side in item.boundaries)))
                return FormBodyPreflight(feature_id, ids, operands, issue=issue, support=support,
                                         inspected_kind=step.kind,
                                         points=tuple(item.point for item in findings if item.point is not None),
                                         findings=findings)
        elif quilt is None:
            _build_shell(faces,axis,ids)
        else:
            actual = graph.results.get(quilt.id)
            if (type(actual) is not SewnSurfaceBody or actual.operation != FORM_BRIDGE_QUILT_KIND
                    or actual.source_ids != ids or not isinstance(actual.shell,cad.Shell)):
                return problem('quilt-result','The saved open Form result no longer identifies its three original faces.',
                               owners=(quilt.id,))
            checked, findings = _review_shell_topology(actual.shell, faces, axis, ids,
                                                      operation=FORM_BRIDGE_QUILT_KIND)
            if (len(actual.source_faces) != 3 or any(
                    not a.is_same(b) for a,b in zip(actual.source_faces,checked.source_faces,strict=True))
                    or len(actual.free_edges) != len(checked.free_edges)
                    or any(sum(a.is_same(b) for b in actual.free_edges) != 1 for a in checked.free_edges)):
                return problem('quilt-record','The saved quilt record no longer matches the verified shell perimeter.',
                               owners=(quilt.id,))
            operands = tuple((key, name, face) for (key, name, _), face in
                             zip(operands, checked.source_faces, strict=True))
            if findings:
                return FormBodyPreflight(feature_id, ids, operands, issue=quilt_tolerance_issue(findings),
                                         support=support, inspected_kind=step.kind, findings=findings,
                                         saved_geometry=True)
    except FormQuiltRejected as error:
        return FormBodyPreflight(feature_id,ids,operands,issue=error.issue,support=support,
                                 inspected_kind=step.kind,findings=error.findings)
    except BridgeProjectionRisk as error:
        return problem('projection',str(error),risk=error)
    except (ValueError,RuntimeError,Standard_Failure) as error:
        return problem('recipe',str(error))
    return FormBodyPreflight(feature_id,ids,operands,shell_checked=quilt is not None,support=support,
                             inspected_kind=step.kind,saved_geometry=quilt is not None)


def _form_plane_chart_issue(original, candidate, owner):
    if original.inner_wires():
        from UI.model.form_t_cutouts import matching_trims

        if (not _copy_matches(original, candidate, trimmed=True)
                or not matching_trims(original, candidate)):
            return FormQuiltIssue('plane-trim', 'A Form cutout no longer matches its saved contour.', (owner,)), ()
        return None, ()
    if not _copy_matches(original,candidate):
        return FormQuiltIssue('plane-chart','The Form Plane result no longer matches its authored native chart.',(owner,)),()
    sides = _face_sides(candidate, owner, code='plane-boundaries')
    measurements = tuple((direction, BRep_Tool.Tolerance_s(edge.wrapped)) for direction, edge in sides.items())
    if any(not math.isfinite(value) or value < 0. for _, value in measurements):
        return FormQuiltIssue('plane-edge-measurement','A native Form Plane boundary has an invalid tolerance.',(owner,)),()
    rows = [FormToleranceFinding('boundary', value, _SEAM_TOL, boundaries=(FormQuiltBoundary(owner,direction),))
            for direction,value in measurements if value > _SEAM_TOL]
    measured_face = measured_face_tolerance(candidate, owner, _SEAM_TOL)
    if measured_face is not None:
        rows.append(measured_face)
    # The actual saved face must witness four distinct topological corners.
    # A vertex is assigned only by incidence with its two certified native
    # sides, never by explorer order, proximity or a reconstructed chart.
    corners = set()
    for vertex in candidate.vertices():
        corner = tuple(sorted(direction for direction, edge in sides.items()
                              if any(endpoint.is_same(vertex) for endpoint in edge.vertices())))
        point = tuple(vertex.center())
        if len(corner) != 2 or corner[0][0] == corner[1][0] or corner in corners or not all(map(math.isfinite, point)):
            return FormQuiltIssue('plane-corner-identity', 'The Form Plane lost a verified native corner.', (owner,)), ()
        corners.add(corner)
        tolerance = BRep_Tool.Tolerance_s(vertex.wrapped)
        if not math.isfinite(tolerance) or tolerance < 0.:
            return FormQuiltIssue('plane-corner-measurement',
                                  'A native Form Plane corner has an invalid tolerance.', (owner,)), ()
        if tolerance > _SEAM_TOL:
            rows.append(FormToleranceFinding('corner', tolerance, _SEAM_TOL,
                        boundaries=tuple(FormQuiltBoundary(owner, side) for side in corner),
                        features=(owner,), point=point))
    if len(corners) != 4:
        return FormQuiltIssue('plane-corner-identity', 'The Form Plane lost a verified native corner.', (owner,)), ()
    findings = ordered_tolerance_findings(rows)
    if any(item.kind in ('corner', 'face') for item in findings):
        return FormQuiltIssue('plane-chart-tolerance',
                              ('A native Form Plane face, boundary or corner exceeds the reviewed tolerance.'
                               if measured_face is not None else
                               'A native Form Plane boundary or corner exceeds the reviewed tolerance.'),
                              features=tuple(dict.fromkeys(feature for item in findings for feature in item.features)),
                              boundaries=tuple(dict.fromkeys(side for item in findings for side in item.boundaries))), findings
    if findings:
        return FormQuiltIssue('plane-edge-tolerance','A native Form Plane boundary exceeds the reviewed tolerance.',
                              boundaries=tuple(item.boundaries[0] for item in findings)), findings
    return None, ()


def _independent_plane_copy(original, result):
    if (original.wrapped.IsPartner(result.wrapped)
            or BRep_Tool.Surface_s(original.wrapped) == BRep_Tool.Surface_s(result.wrapped)):
        return False
    for originals, written in ((original.edges(), result.edges()), (original.vertices(), result.vertices())):
        if any(a.wrapped.IsPartner(b.wrapped) for a in originals for b in written):
            return False
    return True


def inspect_form_plane_body(graph, step):
    """Review one authored native chart and, optionally, its actual linked face."""
    saved = step.kind == FORM_PLANE_OUTPUT_KIND
    source = graph.feature_step(step.input_id) if saved else step
    ids, operands, support = (), (), None

    def result(issue=None, *, risk=None, findings=()):
        return FormBodyPreflight(step.id,ids,operands,issue=issue,projection_risk=risk,support=support,
                                 inspected_kind=step.kind,findings=findings,
                                 points=tuple(item.point for item in findings if item.point is not None))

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
                    or not _independent_plane_copy(live.face, actual.face)):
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

    def result(issue=None, findings=(), unavailable_names=(), *, saved_geometry=False):
        return FormBodyPreflight(step.id, ids, operands, shell_checked=issue is None,
                                 issue=issue, support=support, inspected_kind=step.kind, findings=findings,
                                 unavailable_names=unavailable_names, saved_geometry=saved_geometry)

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
        checked, findings = review_saved_form_bridge_chain(step, graph.features, graph.results, source_ids=ids)
        operands = tuple((member.id, member.name, face) for member, face in
                         zip(members, checked.source_faces, strict=True))
        return result(quilt_tolerance_issue(findings) if findings else None, findings, saved_geometry=True)
    except FormQuiltRejected as error:
        return result(error.issue, error.findings)
    except (ValueError, RuntimeError, Standard_Failure) as error:
        return rejected('chain-recipe', str(error), (step.id,))
    return result()


def inspect_form_mosaic_body(graph, step):
    ids,operands,support=(),(),None
    def result(issue=None,findings=(),*,saved=False):
        return FormBodyPreflight(step.id,ids,operands,shell_checked=issue is None,issue=issue,
                                 support=support,inspected_kind=step.kind,findings=findings,saved_geometry=saved,
                                 points=tuple(item.point for item in findings if item.point is not None))
    try:
        ids=tuple(tile.owner for tile in mosaic_tiles(step.parameters))
        sources=tuple(graph.feature_step(key) for key in ids)
        if any(source is None or source.suppressed or source.id not in graph.results for source in sources):
            return result(FormQuiltIssue('mosaic-source','Restore all original Form mosaic charts before reviewing its shell.',ids))
        support=graph.results.get(sources[0].input_id)
        # Prove original charts separately; damage in the originals must not
        # be reported as a finding in the independent finished shell.
        for source in sources:
            review=inspect_form_plane_body(graph,source)
            if review.issue is not None:
                operands=review.operands
                return result(review.issue,review.findings)
        actual,findings=review_saved_mosaic(step,graph.features,graph.results)
        operands=tuple((source.id,source.name,face) for source,face in zip(sources,actual.source_faces,strict=True))
        issue=(FormQuiltIssue('mosaic-tolerance','A saved Form mosaic face, edge or junction exceeds the reviewed tolerance.',
                             tuple(dict.fromkeys(owner for f in findings for owner in f.features)),
                             tuple(dict.fromkeys(boundary for f in findings for boundary in f.boundaries))) if findings else None)
        return result(issue,findings,saved=True)
    except FormQuiltRejected as error:
        return result(error.issue,error.findings)
    except (ValueError,RuntimeError,Standard_Failure) as error:
        return result(FormQuiltIssue('mosaic-recipe',str(error),(step.id,)))


def inspect_form_t_junction_body(graph,step):
    owners,operands,support,paths=(),(),None,()
    def result(issue=None,findings=(),*,saved=False):
        return FormBodyPreflight(step.id,owners,operands,shell_checked=issue is None,issue=issue,
                                 support=support,inspected_kind=step.kind,findings=findings,saved_geometry=saved,
                                 points=tuple(item.point for item in findings if item.point is not None),paths=paths)
    try:
        owners=t_junction_ids(step.parameters);sources=tuple(graph.feature_step(key) for key in owners)
        if any(source is None or source.suppressed or source.id not in graph.results for source in sources):
            return result(FormQuiltIssue('t-junction-source','Restore all three original editable Form T junction charts.',owners))
        support=graph.results.get(sources[0].input_id)
        for source in sources:
            review=inspect_form_plane_body(graph,source)
            if review.issue is not None:
                operands=review.operands;return result(review.issue,review.findings)
        actual,findings=review_saved_t_junction(step,graph.features,graph.results)
        operands=tuple((source.id,source.name,face) for source,face in zip(sources,actual.source_faces,strict=True))
        issue=(FormQuiltIssue('t-junction-tolerance','A saved Form T junction exceeds the reviewed native tolerance.',
                  tuple(dict.fromkeys(owner for f in findings for owner in f.features)),
                  tuple(dict.fromkeys(boundary for f in findings for boundary in f.boundaries))) if findings else None)
        paths=tuple(path for finding in findings if (path:=t_finding_path(actual,finding)))
        return result(issue,findings,saved=True)
    except FormQuiltRejected as error:return result(error.issue,error.findings)
    except (ValueError,RuntimeError,Standard_Failure) as error:return result(FormQuiltIssue('t-junction-recipe',str(error),(step.id,)))


def inspect_form_body(graph, feature_id):
    step=graph.feature_step(feature_id)
    if step is not None and not step.suppressed and step.kind==FORM_T_JUNCTION_KIND:
        return inspect_form_t_junction_body(graph,step)
    if step is None or step.suppressed or step.kind not in FORM_BODY_PREFLIGHT_KINDS:
        raise ValueError('Choose an active supported Form feature to inspect.')
    if step.kind in _PLANE_PREFLIGHT_KINDS:
        return inspect_form_plane_body(graph,step)
    if step.kind == FORM_BRIDGE_CHAIN_KIND:
        return inspect_form_chain_body(graph, step)
    if step.kind == FORM_MOSAIC_KIND:
        return inspect_form_mosaic_body(graph,step)
    if step.kind == FORM_CHAIN_SHELL_KIND:
        from UI.model.form_chain_shell_inspection import inspect_linked_form_shell

        checked = inspect_linked_form_shell(graph, step.id)
        return FormBodyPreflight(step.id, tuple(key for key, _, _ in checked.operands), checked.operands,
                                 shell_checked=checked.passed, issue=checked.issue, inspected_kind=step.kind,
                                 findings=checked.findings, saved_geometry=bool(checked.operands))
    if step.kind in (FORM_BOX_KIND, FORM_BOX_SOLID_KIND):
        checked=inspect_form_box(graph,step) if step.kind == FORM_BOX_KIND else inspect_finished_form_box(graph,step)
        origins=(step.input_id,) if step.kind == FORM_BOX_SOLID_KIND and step.input_id else ()
        return FormBodyPreflight(step.id,source_ids=origins,operands=checked.operands,issue=checked.issue,inspected_kind=step.kind,
                                 points=checked.points,paths=checked.paths,cage_bounds=checked.cage_bounds,
                                 findings=checked.findings,
                                 saved_geometry=step.kind == FORM_BOX_SOLID_KIND and checked.verified_native)
    return inspect_form_bridge_body(graph,feature_id)
