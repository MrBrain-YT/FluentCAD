"""Audit the pinned Form Box constituent instead of rebuilding over a stored failure."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.Standard import Standard_Failure
from OCP.TopoDS import TopoDS

from UI.model.form_box import FORM_BOX_KIND, FACE_LABELS, FormBoxPatchError, box_patches, native_form_box_volume
from UI.model.form_box_solid_output import FORM_BOX_SOLID_KIND, _native_record, _unique_shapes
from UI.model.form_bridge_quilt import FormQuiltBoundary, FormQuiltIssue, FormQuiltRejected, _face_sides
from UI.model.form_plane import build_form_plane
from UI.model.form_plane_output import _copy_matches
from UI.model.form_tolerance_findings import (FormToleranceFinding, measured_face_tolerance, ordered_tolerance_findings)
from UI.model.form_shared_box import (
    SHARED_VOLUME_CAGE, SharedCageFoldError, native_shared_box_face, shared_box_chart, shared_box_volume,
)


_BOX_TOLERANCE = 5.e-6


@dataclass(frozen=True, slots=True)
class FormBoxPreflight:
    issue: FormQuiltIssue | None = None
    operands: tuple = ()
    points: tuple = ()
    paths: tuple = ()
    cage_bounds: tuple = ()
    findings: tuple = ()
    verified_native: bool = False


def _owner(feature_id, side):
    return f'{feature_id}:form-face:{side}'


def _original_faces(args):
    if SHARED_VOLUME_CAGE in args:
        cage=shared_box_chart(args)
        return tuple(native_shared_box_face(cage,i) for i in range(6)),shared_box_volume(cage)
    patches,volume=box_patches(args)
    return tuple(build_form_plane(patch.arguments,patch.frame).face for patch in patches),volume


def _box_faces(solid, owner, originals):
    faces=tuple(solid.faces())
    if (len(solid.shells()) != 1 or not solid.shells()[0].wrapped.Closed() or len(faces) != 6
            or len(solid.edges()) != 12 or len(solid.vertices()) != 8 or not solid.is_valid):
        raise FormQuiltRejected('box-shell','The saved Form Box is not one closed six-face solid.',features=(owner,))

    def matches(source, target):
        try:
            # Sewed face orientation may differ from the raw chart's.
            # Its directed exterior is checked by the signed solid volume.
            if source.wrapped.Orientation() != target.wrapped.Orientation():
                target=cad.Face(TopoDS.Face_s(target.wrapped.Reversed()))
            return _copy_matches(source,target)
        except (ValueError,Standard_Failure):
            return False

    candidates=[tuple(i for i,face in enumerate(faces) if matches(original,face)) for original in originals]
    unknown=tuple(_owner(owner,side) for side,group in enumerate(candidates) if len(group) != 1)
    if unknown or len({group[0] for group in candidates}) != 6:
        raise FormQuiltRejected('box-chart','The saved Form Box changed one or more original surface charts.',features=unknown)
    return tuple(faces[group[0]] for group in candidates)


def _box_tolerance_findings(solid, faces, face_maps, owner):
    findings=[]
    for edge in solid.edges():
        incidents=tuple((side,direction) for side,row in enumerate(face_maps)
                        for direction,candidate in row.items() if candidate.is_same(edge))
        if (len(incidents) != 2 or incidents[0][0]//2 == incidents[1][0]//2):
            raise FormQuiltRejected('box-edge-ownership','A saved Form Box seam does not join two original adjacent faces.')
        tolerance=BRep_Tool.Tolerance_s(edge.wrapped)
        if not math.isfinite(tolerance) or tolerance < 0.:
            raise FormQuiltRejected('box-edge-measurement','A saved Form Box seam has an invalid native tolerance.')
        if tolerance > _BOX_TOLERANCE:
            boundaries=tuple(FormQuiltBoundary(_owner(owner,side),direction) for side,direction in incidents)
            findings.append(FormToleranceFinding('seam',tolerance,_BOX_TOLERANCE,boundaries=boundaries))
    for vertex in solid.vertices():
        tolerance=BRep_Tool.Tolerance_s(vertex.wrapped)
        if not math.isfinite(tolerance) or tolerance < 0.:
            raise FormQuiltRejected('box-vertex-measurement','A saved Form Box corner has an invalid native tolerance.')
        if tolerance <= _BOX_TOLERANCE:
            continue
        incidents=tuple(side for side,row in enumerate(face_maps)
                        if any(candidate.is_same(vertex) for edge in row.values() for candidate in edge.vertices()))
        if len(incidents) != 3 or len({side//2 for side in incidents}) != 3:
            raise FormQuiltRejected('box-vertex-ownership','A saved Form Box corner does not retain its three original faces.')
        owners=tuple(_owner(owner,side) for side in incidents)
        findings.append(FormToleranceFinding('corner',tolerance,_BOX_TOLERANCE,features=owners,
                                             point=tuple(vertex.center())))
    for side, face in enumerate(faces):
        finding = measured_face_tolerance(face, _owner(owner, side), _BOX_TOLERANCE)
        if finding is not None:
            findings.append(finding)
    findings=ordered_tolerance_findings(findings)
    if not findings:
        return None,(),()
    named_owners=tuple(dict.fromkeys(owner for finding in findings for owner in finding.features))
    boundaries=tuple(side for finding in findings for side in finding.boundaries)
    message = ('The saved Form Box exceeds the reviewed face, seam or corner tolerance.'
               if any(item.kind == 'face' for item in findings) else
               'The saved Form Box exceeds the reviewed seam or corner tolerance.')
    issue=FormQuiltIssue('box-tolerance',message,named_owners,boundaries)
    return issue,tuple(finding.point for finding in findings if finding.point is not None),findings


def _named_box_solid(graph, step_id, identity):
    result=graph.results.get(step_id)
    if not isinstance(result,cad.Shape):
        raise FormQuiltRejected('box-result','The saved Form Box solid must be rebuilt before review.',features=(step_id,))
    solids=tuple(result.solids())
    names=graph.body_names.get(step_id,())
    if len(names) != len(solids) or names.count(identity) != 1:
        raise FormQuiltRejected('box-owner','The saved Form Box has no unique original body identity.',features=(step_id,))
    return solids[names.index(identity)]


def inspect_form_box(graph, step, *, checked_solid=None):
    operands=()
    verified_native = False
    try:
        originals,expected_volume=_original_faces(step.parameters)
        operands=tuple((_owner(step.id,side),label,face)
                       for side,(label,face) in enumerate(zip(FACE_LABELS,originals,strict=True)))
        solid=checked_solid if checked_solid is not None else _named_box_solid(graph,step.id,f'body:{step.id}')
        saved=_box_faces(solid,step.id,originals)
        sides=tuple(_face_sides(face,_owner(step.id,side),code='box-boundary') for side,face in enumerate(saved))
        operands=tuple((_owner(step.id,side),label,face)
                       for side,(label,face) in enumerate(zip(FACE_LABELS,saved,strict=True)))
        verified_native = True
        issue,points,findings=_box_tolerance_findings(solid,saved,sides,step.id)
        if issue is not None:
            return FormBoxPreflight(issue,operands,points,findings=findings,verified_native=True)
        volume=native_form_box_volume(solid)
        if not math.isfinite(volume) or volume <= 0. or not math.isclose(volume,expected_volume,rel_tol=1.e-6,abs_tol=1.e-10):
            raise FormQuiltRejected('box-volume','The saved Form Box volume no longer matches the original native cage.')
    except FormQuiltRejected as error:
        return FormBoxPreflight(error.issue,operands,verified_native=verified_native)
    except FormBoxPatchError as error:
        outlines=((*error.boundary,error.boundary[0]),) if error.boundary else ()
        identity=_owner(step.id,error.side)
        return FormBoxPreflight(FormQuiltIssue('box-patch',str(error),(identity,)),
                                ((identity,FACE_LABELS[error.side],None),),error.markers,outlines)
    except SharedCageFoldError as error:
        edges=tuple((edge.first_point,edge.second_point) for edge in error.review.witnesses)
        return FormBoxPreflight(FormQuiltIssue('box-cage-bound',str(error)),paths=edges,
                                cage_bounds=error.review.component_bounds)
    except (ValueError,RuntimeError,Standard_Failure) as error:
        return FormBoxPreflight(FormQuiltIssue('box-recipe',str(error),(step.id,)),operands,verified_native=verified_native)
    return FormBoxPreflight(operands=operands,verified_native=True)

def inspect_finished_form_box(graph, step):
    """Diagnose the actual ordinary result, not a reconstruction that hides damage."""
    source = graph.feature_step(step.input_id)
    body_id = f'body:{step.input_id}'

    def rejected(code, text, operands=()):
        owner = source.id if source is not None else step.id
        return FormBoxPreflight(FormQuiltIssue(code, text, features=(owner,)), operands)

    if (step.kind != FORM_BOX_SOLID_KIND or step.suppressed or source is None or source.suppressed
            or source.kind != FORM_BOX_KIND or SHARED_VOLUME_CAGE not in source.parameters
            or not graph.feature_precedes(source.id, step.id)
            or step.parameters != {'body_id': body_id}):
        return rejected('box-finish-missing', 'The finished body no longer has its original editable form.')
    try:
        # The panel may be opened from an earlier Timeline entry, but never
        # draw its findings over a different current solid or a moved result.
        finished = _named_box_solid(graph, step.id, body_id)
        current = _named_box_solid(graph, graph.latest_solid_id, body_id)
        if not current.is_same(finished):
            return rejected('box-finish-stale', 'Roll the Timeline back to the finished Form body before checking it.')
        original = _named_box_solid(graph, source.id, body_id)
        original_shapes = _unique_shapes(original.wrapped)
        if any(shape.IsPartner(member) for shape in _unique_shapes(finished.wrapped) for member in original_shapes):
            return rejected('box-finish-alias', 'The finished body still shares native geometry with its editable form.')
        original_review = inspect_form_box(graph, source, checked_solid=original)
        if original_review.issue is not None:
            return rejected('box-finish-source-unverified', 'Check the original Form Box before diagnosing its ordinary copy.')
        measured = inspect_form_box(graph, source, checked_solid=finished)
        if measured.issue is None and _native_record(finished) != _native_record(original):
            return rejected('box-finish-mismatch', 'The finished body no longer matches the original exact Form Box.',
                            measured.operands)
        return measured
    except FormQuiltRejected as error:
        return FormBoxPreflight(error.issue)
    except (ValueError, RuntimeError, Standard_Failure) as error:
        return rejected('box-finish-review', str(error))
