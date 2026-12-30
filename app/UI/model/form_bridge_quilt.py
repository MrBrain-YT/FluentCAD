"""Sew certified adjoining Form Plane / Bridge charts into one exact open quilt."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve2d
from OCP.BRepBuilderAPI import BRepBuilderAPI_Sewing
from OCP.GeomAbs import GeomAbs_Line
from OCP.Standard import Standard_Failure
from OCP.TopAbs import TopAbs_SHELL
from OCP.TopoDS import TopoDS

from UI.model.form_bridge import FORM_BRIDGE_KIND, bridge_options, derive_form_bridge_face
from UI.model.form_bridge_seams import reviewed_form_bridge_seams
from UI.model.form_plane import FORM_PLANE_KIND, build_form_plane
from UI.model.form_plane_output import _copy_matches, copy_exact_form_face
from UI.model.form_warped_bridge import BridgeProjectionRisk


FORM_BRIDGE_QUILT_KIND = 'form_bridge_quilt_result'
FORM_BRIDGE_QUILT_ARCHIVE = 822
_SEAM_TOL = 2.e-7
_UV_TOL = 1.e-9
_SIDES = frozenset(('u-','u+','v-','v+'))



@dataclass(frozen=True, slots=True)
class FormQuiltBoundary:
    feature_id: str
    side: str


@dataclass(frozen=True, slots=True)
class FormQuiltIssue:
    code: str
    message: str
    features: tuple[str, ...] = ()
    boundaries: tuple[FormQuiltBoundary, ...] = ()


class FormQuiltRejected(ValueError):
    def __init__(self, code, message, *, features=(), boundaries=(), findings=()):
        super().__init__(message)
        self.issue = FormQuiltIssue(code, message, tuple(features), tuple(boundaries))
        self.findings = tuple(findings)


@dataclass(frozen=True, slots=True)
class FormQuiltReview:
    quilt: object | None = None
    issue: FormQuiltIssue | None = None
    projection_risk: BridgeProjectionRisk | None = None


def _face_sides(face, source_id, *, code):
    try:
        return _chart_boundary_edges(face)
    except (ValueError, Standard_Failure) as error:
        # A malformed UV chart cannot certify any native side identity.
        raise FormQuiltRejected(code, str(error), features=(source_id,)) from error


def _chart_boundary_edges(face):
    """Prove all four native edges still have their complete original UV intervals."""
    if not face.outer_wire().is_closed or face.inner_wires() or len(face.edges()) != 4:
        raise ValueError('The Form quilt must retain four complete native sides on each face.')
    result = {}
    for edge in face.edges():
        curve = BRepAdaptor_Curve2d(edge.wrapped, face.wrapped)
        if curve.GetType() != GeomAbs_Line or edge.is_closed:
            raise ValueError('The Form quilt must retain straight full-width native parameter boundaries.')
        endpoints = [curve.Value(param).Coord() for param in (curve.FirstParameter(), curve.LastParameter())]
        if not all(math.isfinite(value) for point in endpoints for value in point):
            raise ValueError('The Form quilt has a nonfinite parameter boundary.')
        candidates = []
        for axis in range(2):
            fixed = [point[axis] for point in endpoints]
            transverse = sorted(point[1-axis] for point in endpoints)
            if all(abs(at-want) <= _UV_TOL for at, want in zip(transverse, (0.,1.), strict=True)):
                for i, end in enumerate(('-', '+')):
                    if all(abs(at-i) <= _UV_TOL for at in fixed):
                        candidates.append('uv'[axis]+end)
        if len(candidates) != 1 or candidates[0] in result:
            raise ValueError('The Form quilt could not identify a unique full native side.')
        result[candidates[0]] = edge
    if result.keys() != _SIDES:
        raise ValueError('The Form quilt lost one of the four native sides.')
    return result


def _reviewed_faces(bridge_step, bodies, sources, support):
    from UI.model.surface_body import SurfaceBody

    if len(bodies) != 3 or len(sources) != 2:
        raise FormQuiltRejected('invalid-operands', 'Choose one Form Bridge and its two original Form Planes.')
    start, bridge, finish = bodies
    first, last = sources
    end, axis, *_ = bridge_options(bridge_step.parameters)
    ids = (first.id, bridge_step.id, last.id)
    if (bridge_step.kind != FORM_BRIDGE_KIND or bridge_step.suppressed or len(set(ids)) != 3
            or (bridge_step.input_id, end) != (first.id, last.id)
            or first.input_id != last.input_id
            or first.input_id is None and support is not None
            or first.input_id is not None and not isinstance(support, cad.Plane)
            or any(step.kind != FORM_PLANE_KIND or step.suppressed for step in sources)
            or any(type(body) is not SurfaceBody or body.operation != step.kind
                   for body, step in zip(bodies, (first,bridge_step,last), strict=True))):
        raise FormQuiltRejected('invalid-operands', 'Choose the active ordered Form Bridge and its original Form Planes on one support.')
    # Rebuild native geometry from the pinned construction, then check all
    # three authored faces rather than trusting coincident seam samples.
    expected = (build_form_plane(first.parameters, support).face,
                derive_form_bridge_face(bridge_step, first, last, support),
                build_form_plane(last.parameters, support).face)
    actual = tuple(body.face for body in bodies)
    changed = []
    for before, after, identity in zip(expected, actual, ids, strict=True):
        try:
            matches = _copy_matches(before, after)
        except (ValueError, Standard_Failure):
            matches = False
        if not matches:
            changed.append(identity)
    if changed:
        raise FormQuiltRejected('input-chart', 'A selected Form face no longer matches its authored native chart.',
                                features=changed)
    from UI.model.form_tolerance_findings import measured_face_tolerance, ordered_tolerance_findings

    findings = []
    for face, identity in zip(actual, ids, strict=True):
        _face_sides(face, identity, code='input-boundaries')
        finding = measured_face_tolerance(face, identity, _SEAM_TOL)
        if finding is not None:
            findings.append(finding)
    if findings:
        raise FormQuiltRejected('input-face-tolerance', 'An original Form face exceeds the reviewed tolerance.',
                                features=tuple(item.features[0] for item in findings),
                                findings=ordered_tolerance_findings(findings))
    try:
        reviewed_form_bridge_seams(bridge, (first.id,last.id), (start,finish), axis)
    except (ValueError, Standard_Failure) as error:
        # This seam validator does not emit an owner for a failure.
        raise FormQuiltRejected('input-seam', str(error)) from error
    return axis, ids, actual


def _build_shell(faces, axis, source_ids, *, operation=FORM_BRIDGE_QUILT_KIND):
    copies = []
    for face, identity in zip(faces, source_ids, strict=True):
        try:
            copied = copy_exact_form_face(face, copy_error='Could not copy the native Form quilt face.',
                                          match_error='A native Form quilt face changed during exact copy.')
        except ValueError as error:
            raise FormQuiltRejected('copy', str(error), features=(identity,)) from error
        copies.append(copied)
    sewing = BRepBuilderAPI_Sewing(_SEAM_TOL, True, True, False, False)
    sewing.SetLocalTolerancesMode(False)
    for face in copies:
        sewing.Add(face.wrapped)
    sewing.Perform()
    result = sewing.SewedShape()
    count = len(faces)
    if (result.IsNull() or result.ShapeType() != TopAbs_SHELL or result.Closed()
            or sewing.NbContigousEdges() != count - 1 or sewing.NbFreeEdges() != 2 * count + 2
            or sewing.NbMultipleEdges() or sewing.NbDeletedFaces()):
        raise FormQuiltRejected('sewing', 'Could not sew only the two reviewed Form seams into one open shell.'
                                if count == 3 else 'Could not sew only the reviewed neighboring Form seams.')
    return _checked_shell(cad.Shell(TopoDS.Shell_s(result)), faces, axis, source_ids, operation=operation)


def _checked_shell(shell, faces, axis, source_ids, *, operation=FORM_BRIDGE_QUILT_KIND):
    reviewed, findings = _review_shell_topology(shell, faces, axis, source_ids, operation=operation)
    if findings:
        issue = quilt_tolerance_issue(findings)
        raise FormQuiltRejected(issue.code, issue.message, features=issue.features,
                                boundaries=issue.boundaries, findings=findings)
    return reviewed


def quilt_tolerance_issue(findings):
    faces = tuple(dict.fromkeys(owner for finding in findings if finding.kind == 'face'
                                for owner in finding.features))
    boundaries = tuple(dict.fromkeys(item for finding in findings for item in finding.boundaries))
    if faces:
        return FormQuiltIssue('shell-face-tolerance',
                              'The completed Form shell exceeds the reviewed face or edge tolerance.',
                              features=faces, boundaries=boundaries)
    return FormQuiltIssue('edge-tolerance', 'The completed quilt has an unreviewed shared edge or excessive tolerance.',
                          boundaries=boundaries)


def _review_shell_topology(shell, faces, axis, source_ids, *, operation):
    """Prove and return the actual native face map separately from tolerance findings."""
    from UI.model.surface_body import SewnSurfaceBody
    from UI.model.form_tolerance_findings import (FormToleranceFinding, measured_face_tolerance, ordered_tolerance_findings)

    output = tuple(shell.faces())
    count = len(faces)
    if not shell.is_valid or shell.wrapped.Closed() or shell.solids() or len(output) != count:
        raise FormQuiltRejected('invalid-shell', 'The completed Form quilt is not a valid open three-face shell.'
                                if count == 3 else 'The completed Form chain is not a valid open shell of the reviewed faces.')

    def matches(source, candidate):
        try:
            return _copy_matches(source, candidate)
        except (ValueError, Standard_Failure):
            return False

    candidates = [tuple(i for i, match in enumerate(output) if matches(source, match)) for source in faces]
    problem_faces = tuple(source_id for source_id, indices in zip(source_ids, candidates, strict=True)
                          if len(indices) != 1)
    if problem_faces or len({indices[0] for indices in candidates}) != count:
        # If a candidate is shared among otherwise singleton matches, ownership
        # cannot safely be assigned to just one of those source faces.
        raise FormQuiltRejected('output-chart', 'The completed quilt changed a native Form spline basis, frame or trim.',
                                features=problem_faces)
    ordered = tuple(output[indices[0]] for indices in candidates)
    sides = tuple(_face_sides(face, owner, code='output-boundaries')
                  for face, owner in zip(ordered, source_ids, strict=True))
    seams = tuple(chart[axis+'+'] for chart in sides[:-1])
    expected = tuple((index,axis+'+',index+1,axis+'-') for index in range(count-1))
    mismatched = tuple(
        FormQuiltBoundary(source_ids[index], side)
        for a, first, b, last in expected if not sides[a][first].is_same(sides[b][last])
        for index, side in ((a, first), (b, last))
    )
    if mismatched:
        raise FormQuiltRejected('seam-ownership', 'The completed quilt changed which Form faces own its two seams.'
                                if count == 3 else 'The completed Form chain changed the owners of its shared seams.',
                                boundaries=mismatched)
    if any(seam.is_same(prior) for index,seam in enumerate(seams) for prior in seams[:index]):
        raise FormQuiltRejected('merged-seams', 'The completed Form quilt merged distinct seams.')
    free, findings = [], []
    for edge in shell.edges():
        owners = tuple(FormQuiltBoundary(owner, side)
                       for owner, chart in zip(source_ids, sides, strict=True)
                       for side, candidate in chart.items() if candidate.is_same(edge))
        seam = any(candidate.is_same(edge) for candidate in seams)
        if len(owners) != (2 if seam else 1):
            eligible = tuple(item for item in owners
                             if sum(1 for other in owners if other.feature_id == item.feature_id) == 1)
            raise FormQuiltRejected('edge-ownership', 'The completed quilt has an unreviewed shared edge or excessive tolerance.',
                                    boundaries=eligible)
        tolerance = BRep_Tool.Tolerance_s(edge.wrapped)
        if not math.isfinite(tolerance) or tolerance < 0.:
            raise FormQuiltRejected('edge-measurement', 'A saved Form quilt edge has an invalid native tolerance.', boundaries=owners)
        if tolerance > _SEAM_TOL:
            findings.append(FormToleranceFinding('seam' if seam else 'boundary',tolerance,_SEAM_TOL,boundaries=owners))
        if not seam:
            free.append(edge)
    if len(free) != 2 * count + 2:
        raise FormQuiltRejected('perimeter', 'The completed quilt changed its open perimeter.')
    for face, owner in zip(ordered, source_ids, strict=True):
        finding = measured_face_tolerance(face, owner, _SEAM_TOL)
        if finding is not None:
            findings.append(finding)
    reviewed = SewnSurfaceBody(shell, tuple(free), ordered, source_ids, operation=operation)
    return reviewed, ordered_tolerance_findings(findings)


def sew_form_bridge_quilt(bridge_step, sources, bodies, support=None):
    """Build the three-face standard open shell without altering editable source faces."""
    try:
        axis, ids, faces = _reviewed_faces(bridge_step,bodies,sources,support)
        return _build_shell(faces,axis,ids)
    except Standard_Failure as error:
        raise FormQuiltRejected('kernel', 'The exact Form quilt model could not be certified.') from error


def review_form_bridge_quilt(bridge_step, sources, bodies, support=None):
    """Return the same certified shell or a read-only finding without fallback sewing."""
    try:
        return FormQuiltReview(quilt=sew_form_bridge_quilt(bridge_step, sources, bodies, support))
    except FormQuiltRejected as error:
        return FormQuiltReview(issue=error.issue)
    except BridgeProjectionRisk as error:
        # Retain the existing native cage witness for the separate projection
        # viewer. Do not invent a seam owner or replace curvature with tangent.
        return FormQuiltReview(issue=FormQuiltIssue('projection', str(error)), projection_risk=error)
    except ValueError as error:
        return FormQuiltReview(issue=FormQuiltIssue('recipe', str(error)))


def build_form_bridge_quilt(bridge_step, features, results):
    """Replay a quilt from one stable earlier Bridge and its declared source identities."""
    if bridge_step is None or bridge_step.kind != FORM_BRIDGE_KIND:
        raise ValueError('Choose an earlier editable Form Bridge for the open quilt.')
    end = bridge_options(bridge_step.parameters)[0]
    identities = (bridge_step.input_id, end)
    records = {step.id: step for step in features}
    if (len(set(identities)) != 2 or any(key not in records or key not in results for key in identities)
            or bridge_step.id not in results):
        raise ValueError('Both Form Plane sources and their bridge must remain active in the Timeline.')
    first, last = (records[key] for key in identities)
    return sew_form_bridge_quilt(bridge_step,(first,last),
                                 (results[first.id],results[bridge_step.id],results[last.id]),
                                 results.get(first.input_id))
