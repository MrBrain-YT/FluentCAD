"""Close complete blind cavities crossing reviewed coplanar mouth seams."""
import math

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.Standard import Standard_Failure

from UI.model.heal_blind_pockets import MAX_REVIEW_FACES,_CURVED,_components,_incidence,heal_blind_pockets
from UI.model.heal_face_partitions import _area_covered,_heal_one,_same_domain

HEAL_PARTITIONED_MOUTHS='heal_partitioned_blind_mouths'
HEAL_PARTITIONED_MOUTHS_ARCHIVE=389
_MAX_MOUTH_REGIONS=12


def _remap(faces,selected,tolerance):
    result=[]
    for witness in selected:
        exact=[face for face in faces if face.is_same(witness)]
        if len(exact)==1:
            result.append(exact[0])
            continue
        matches=[face for face in faces if face.geom_type==witness.geom_type
                 and math.isclose(face.area,witness.area,rel_tol=5.e-8,abs_tol=tolerance**2)
                 and _area_covered(face,witness,tolerance)
                 and _area_covered(witness,face,tolerance)]
        if len(matches)!=1:
            raise ValueError('A reviewed cavity wall did not survive the planar mouth merge uniquely.')
        result.append(matches[0])
    if len(set(result))!=len(selected):
        raise ValueError('Merging the mouth made two cavity wall references ambiguous.')
    return tuple(result)


def _merged_regions(faces,wanted,tolerance,curved):
    owners=_incidence(faces)
    merged=set()
    curved_partition=False
    for cavity in _components(wanted,owners):
        touching=[(edge,neighbors-cavity) for edge,neighbors in owners.items()
                  if neighbors&cavity and neighbors-cavity]
        outside=set().union(*(regions for _,regions in touching))
        if not outside or outside&wanted or len(outside)>_MAX_MOUTH_REGIONS:
            raise ValueError('The selected cavity has no bounded, unambiguous planar mouth.')
        outward=[faces[i] for i in sorted(outside)]
        kind=outward[0].geom_type
        if any(face.geom_type!=kind for face in outward) or (kind!=cad.GeomType.PLANE and not (curved and kind in _CURVED)):
            raise ValueError('A partitioned blind pocket requires one supported native mouth surface.')
        if kind==cad.GeomType.PLANE:
            plane=cad.Plane(outward[0])
            for face in outward[1:]:
                another=cad.Plane(face)
                if another.z_dir.dot(plane.z_dir)<1.-1.e-9 or abs((another.origin-plane.origin).dot(plane.z_dir))>tolerance:
                    raise ValueError('The contacted regions do not lie on one outward-facing mouth plane.')
        if len(outside)==1:
            continue
        # The candidate patches must form one connected native support
        # partition, not merely have the same nominal surface type.
        shared={edge:set(indices) for edge,indices in owners.items() if len(indices)==2 and indices<=outside}
        if len(_components(frozenset(outside),shared))!=1 or any(
                not _same_domain(*(faces[i] for i in sorted(indices)),edge,tolerance,advanced=curved)
                for edge,indices in shared.items()):
            raise ValueError('The contacted mouth regions do not share one removable native support seam.')
        curved_partition|=kind!=cad.GeomType.PLANE
        if any(len({s for s in regions if s in outside})!=1 for _,regions in touching):
            raise ValueError('A cavity boundary edge has ambiguous planar mouth ownership.')
        merged.update(outside)
    if curved and not curved_partition:
        raise ValueError('Select a complete blind pocket that crosses a curved native mouth seam.')
    if not 2<=len(merged)<=_MAX_MOUTH_REGIONS:
        raise ValueError('Select a complete blind pocket that crosses at least one coplanar mouth seam.')
    return tuple(faces[i] for i in sorted(merged))


def heal_partitioned_blind_mouths(body,selected,*,curved=False):
    """Merge only contacted mouth patches, then close reviewed native loops."""
    if not isinstance(body,cad.Solid) or not body.is_valid or not 1<=len(selected)<=MAX_REVIEW_FACES:
        raise ValueError('Choose a valid solid and distinct cavity walls and floors.')
    original=tuple(body.faces())
    wanted={i for i,f in enumerate(original) if any(f.is_same(pick) for pick in selected)}
    if len(wanted)!=len(selected) or len(original)>1024:
        raise ValueError('Every reviewed cavity wall must belong to one bounded solid.')
    try:
        # The unifier and subsequent booleans may adjust OCC tolerances.
        # Isolate all topology before operating on the reviewed candidate.
        copy=BRepBuilderAPI_Copy(body.wrapped,True,False)
        if not copy.IsDone() or copy.Shape().IsNull():
            raise ValueError('Could not isolate the solid with partitioned pocket mouths.')
        picks=[copy.ModifiedShape(original[i].wrapped) for i in sorted(wanted)]
        isolated=cad.Solid(copy.Shape())
        faces=tuple(isolated.faces())
        mapped=frozenset(i for i,f in enumerate(faces) if any(f.wrapped.IsSame(pick) for pick in picks))
        if len(mapped)!=len(wanted):
            raise ValueError('Could not preserve each selected cavity wall during isolation.')
        tolerance=max(4.e-7,2.e-9*isolated.bounding_box().size.length)
        mouths=_merged_regions(faces,mapped,tolerance,curved)
        merged=_heal_one(isolated,mouths,advanced=curved)
        selected_after_merge=_remap(merged.faces(),[faces[i] for i in sorted(mapped)],tolerance)
        # Re-prove the complete inner loops on the merged faces rather
        # than inferring a fill from the original adjacency alone.
        result=heal_blind_pockets(merged,selected_after_merge,curved=curved)
        if not result.is_valid or len(result.shells())!=len(isolated.shells()):
            raise ValueError('Healing did not retain the reviewed closed solid.')
        return result
    except Standard_Failure as error:
        raise ValueError('Could not merge and heal the reviewed native pocket mouth.') from error
