"""Audit the pinned Form Box constituent instead of rebuilding over a stored failure."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.Standard import Standard_Failure
from OCP.TopoDS import TopoDS

from UI.model.form_box import FACE_LABELS, FormBoxPatchError, box_patches, native_form_box_volume
from UI.model.form_bridge_quilt import FormQuiltBoundary, FormQuiltIssue, FormQuiltRejected, _face_sides
from UI.model.form_plane import build_form_plane
from UI.model.form_plane_output import _copy_matches
from UI.model.form_tolerance_findings import FormToleranceFinding, ordered_tolerance_findings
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


def _box_seam_finding(solid, face_maps, owner):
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
    findings=ordered_tolerance_findings(findings)
    if not findings:
        return None,(),()
    vertex_owners=tuple(dict.fromkeys(owner for finding in findings for owner in finding.features))
    boundaries=tuple(side for finding in findings for side in finding.boundaries)
    issue=FormQuiltIssue('box-tolerance','The saved Form Box exceeds the reviewed seam or corner tolerance.',
                         vertex_owners,boundaries)
    return issue,tuple(finding.point for finding in findings if finding.point is not None),findings


def _box_solid(graph, step):
    result=graph.results.get(step.id)
    if not isinstance(result,cad.Shape):
        raise FormQuiltRejected('box-result','The saved Form Box solid must be rebuilt before review.',features=(step.id,))
    solids=tuple(result.solids())
    names=graph.body_names.get(step.id,())
    own=f'body:{step.id}'
    if len(names) != len(solids) or names.count(own) != 1:
        raise FormQuiltRejected('box-owner','The saved Form Box has no unique original body identity.',features=(step.id,))
    return solids[names.index(own)]


def inspect_form_box(graph, step):
    operands=()
    try:
        originals,expected_volume=_original_faces(step.parameters)
        operands=tuple((_owner(step.id,side),label,face)
                       for side,(label,face) in enumerate(zip(FACE_LABELS,originals,strict=True)))
        solid=_box_solid(graph,step)
        saved=_box_faces(solid,step.id,originals)
        sides=tuple(_face_sides(face,_owner(step.id,side),code='box-boundary') for side,face in enumerate(saved))
        issue,points,findings=_box_seam_finding(solid,sides,step.id)
        if issue is not None:
            return FormBoxPreflight(issue,operands,points,findings=findings)
        volume=native_form_box_volume(solid)
        if not math.isfinite(volume) or volume <= 0. or not math.isclose(volume,expected_volume,rel_tol=1.e-6,abs_tol=1.e-10):
            raise FormQuiltRejected('box-volume','The saved Form Box volume no longer matches the original native cage.')
    except FormQuiltRejected as error:
        return FormBoxPreflight(error.issue,operands)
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
        return FormBoxPreflight(FormQuiltIssue('box-recipe',str(error),(step.id,)),operands)
    return FormBoxPreflight(operands=operands)
