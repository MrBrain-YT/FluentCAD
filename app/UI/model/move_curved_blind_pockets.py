"""Reposition complete blind cavities by an isometry of the native mouth."""
from collections import defaultdict
from itertools import combinations
import math

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.Standard import Standard_Failure

from UI.model.heal_blind_pockets import _mouth_patch,_restore_mouth,_volume,_volume_of_common,heal_blind_pockets,review_blind_pockets
from UI.model.move_blind_pockets import _isolated_selection,_group_assignments
from UI.model.replace_spline_cap import _covered_terminal
from UI.model.round_surface_support import ROUND_SUPPORT_TYPES,support_of
from UI.model.split_face_review import native_face_area

MOVE_CURVED_BLIND_POCKETS='move_curved_blind_pockets'
MOVE_CURVED_BLIND_ARCHIVE=404
MOVE_CURVED_BLIND_GROUPS='move_curved_blind_pocket_groups'
MOVE_CURVED_BLIND_GROUPS_ARCHIVE=405


def _rigid_motion(movement,rotation,pivot):
    rotvec=rotation.as_rotvec(degrees=True)
    angle=float(np.linalg.norm(rotvec))
    delta=cad.Vector(*movement)
    axis=cad.Axis(pivot,cad.Vector(*(rotvec/angle))) if angle>1.e-10 else None
    def transform(shape):
        rotated=shape.rotate(axis,angle) if axis is not None else shape
        return rotated.moved(cad.Location(delta))
    def point(vector):
        return cad.Vector(*rotation.apply(tuple(vector-pivot)))+pivot+delta
    return transform,point


def _support_unchanged(face,rotation,point,tolerance):
    if face.geom_type==cad.GeomType.TORUS:
        model=BRepAdaptor_Surface(face.wrapped,True).Torus()
        center=cad.Vector(model.Location().Coord())
        axis=cad.Vector(model.Axis().Direction().Coord())
        if (model.MajorRadius()<=model.MinorRadius()+tolerance
                or (point(center)-center).length>tolerance
                or axis.dot(cad.Vector(*rotation.apply(tuple(axis))))<1.-1.e-9):
            raise ValueError('A ring torus mouth can move only by rotating around its original axis.')
        return
    if face.geom_type not in ROUND_SUPPORT_TYPES:
        raise ValueError('Choose cylindrical, conical or spherical blind pocket mouths for this move.')
    support=support_of(face)
    translation=point(support.center)-support.center
    if support.kind==cad.GeomType.SPHERE:
        if translation.length>tolerance:
            raise ValueError('Move a spherical blind mouth by rotating about the original sphere center.')
        return
    vector=cad.Vector(*rotation.apply(tuple(support.axis)))
    if vector.dot(support.axis)<1.-1.e-9 or translation.cross(support.axis).length>tolerance:
        raise ValueError('The motion must preserve the original round mouth axis.')
    if support.kind==cad.GeomType.CONE and translation.length>tolerance:
        raise ValueError('A conical mouth can rotate around its axis but cannot slide along it.')


def _same_native_domain(first,second,tolerance):
    if first.geom_type!=second.geom_type:
        return False
    if first.geom_type==cad.GeomType.TORUS:
        a,b=(BRepAdaptor_Surface(f.wrapped,True).Torus() for f in (first,second))
        return (a.Location().Distance(b.Location())<=tolerance
                and abs(a.MajorRadius()-b.MajorRadius())<=tolerance
                and abs(a.MinorRadius()-b.MinorRadius())<=tolerance
                and abs(a.Axis().Direction().Dot(b.Axis().Direction()))>=1.-1.e-9)
    a,b=support_of(first),support_of(second)
    if a.kind==cad.GeomType.SPHERE:
        return (a.center-b.center).length<=tolerance and abs(a.base_radius-b.base_radius)<=tolerance
    return (a.axis.cross(b.axis).length<=1.e-9 and (a.center-b.center).cross(a.axis).length<=tolerance
            and abs(a.base_radius-b.radius(b.station(a.center)))<=tolerance
            and abs(a.slope-b.slope*a.axis.dot(b.axis))<=1.e-9)


def _native_common_area(a,b):
    x,y=(BRepBuilderAPI_Copy(f.wrapped,True,False) for f in (a,b))
    if not x.IsDone() or not y.IsDone():
        raise ValueError('Could not isolate two reviewed curved aperture regions.')
    common=BRepAlgoAPI_Common(x.Shape(),y.Shape())
    if not common.IsDone() or common.Shape().IsNull():
        raise ValueError('Could not verify the moved curved aperture regions.')
    return sum(native_face_area(f) for f in cad.Compound(common.Shape()).faces())


def _same_aperture(first,second,tolerance):
    return (math.isclose(native_face_area(first),native_face_area(second),rel_tol=5.e-8,abs_tol=tolerance**2)
            and _covered_terminal(first,second))


def _prove_apertures(cap,motions,tolerance):
    holes=tuple(cap.inner_wires())
    regions=[_mouth_patch(cap,wire,tolerance) for wire in holes]
    expected=native_face_area(cap)+sum(map(native_face_area,regions))
    complete=_restore_mouth(cap,holes,set(range(len(holes))),tolerance,expected)
    result=[motions[i][1](region) if i in motions else region for i,region in enumerate(regions)]
    changed=set()
    for i,aperture in enumerate(result):
        if i not in motions:
            continue
        if not aperture.is_valid or not _covered_terminal(aperture,complete):
            raise ValueError('The moved curved aperture leaves its native mouth face.')
        if aperture.outer_wire().distance_to(complete.outer_wire())<=tolerance:
            raise ValueError('The moved curved aperture touches an original seam or outside boundary.')
        if not _same_aperture(aperture,regions[i],tolerance):
            changed.add(motions[i][0])
    for (i,a),(j,b) in combinations(enumerate(result),2):
        if {i,j}&motions.keys() and (a.outer_wire().distance_to(b.outer_wire())<=tolerance
                               or _native_common_area(a,b)>tolerance**2):
            raise ValueError('Movements would touch or overlap curved aperture regions.')
    return tuple(result),changed


def _cap_reappears(after,cap,expected,tolerance):
    area=native_face_area(cap)
    for face in after:
        holes=face.inner_wires()
        if (len(holes)!=len(expected) or not _same_native_domain(face,cap,tolerance)
                or not math.isclose(native_face_area(face),area,rel_tol=5.e-8,abs_tol=1.e-7)):
            continue
        # Native domain equality alone can also match an inward or
        # deliberately reversed coincident surface. Verify material side.
        anchor = cap.position_at(.43, .47)
        if cap.normal_at(anchor).dot(face.normal_at(anchor)) < 1. - 1.e-9:
            continue
        regions=[_mouth_patch(face,wire,tolerance) for wire in holes]
        matches=[{i for i,region in enumerate(regions) if _same_aperture(region,wanted,tolerance)}
                 for wanted in expected]
        if all(len(group)==1 for group in matches) and len(set.union(*matches))==len(expected):
            return True
    return False


def move_curved_blind_pocket_groups(body,tasks):
    """Review independent cavity isometries on one final native stock."""
    if not isinstance(tasks,(tuple,list)) or not 1<=len(tasks)<=12 or any(not task[0] for task in tasks):
        raise ValueError('Choose up to twelve distinct curved blind cavity motion groups.')
    try:
        combined=tuple(face for picks,*_ in tasks for face in picks)
        body,selected=_isolated_selection(body,combined)
        faces,pockets,tolerance=review_blind_pockets(body,selected,curved=True)
        if len(faces)>256:
            raise ValueError('Move curved cavities on a solid with at most 256 native faces.')
        assigned=_group_assignments(faces,pockets,selected,tasks)
        by_mouth=defaultdict(dict)
        plugs=[]
        for pocket in pockets:
            key,(movement,rotation,pivot)=assigned[pocket.faces]
            transform,point=_rigid_motion(movement,rotation,pivot)
            _support_unchanged(faces[pocket.mouth],rotation,point,tolerance)
            by_mouth[pocket.mouth][pocket.slot]=(key,transform)
            plugs.append(transform(pocket.plug))
        expected={}
        changed=set()
        for index,motions in by_mouth.items():
            expected[index],moved=_prove_apertures(faces[index],motions,tolerance)
            changed.update(moved)
        if changed!=set(range(len(tasks))):
            raise ValueError('A motion group leaves its reviewed curved cavity layout unchanged.')
        repaired=heal_blind_pockets(body,selected,curved=True)
        for plug in plugs:
            if not math.isclose(_volume_of_common(repaired,plug,curved=True),_volume(plug),rel_tol=5.e-8,abs_tol=1.e-7):
                raise ValueError('A moved cavity would break through a wall or intersect an unreviewed void.')
        if any(a.distance_to(b)<=tolerance for a,b in combinations(plugs,2)):
            raise ValueError('Moved blind cavities would touch or overlap under the surface.')
        output=repaired.cut(*plugs)
        solids=tuple(output.solids()) if output is not None else ()
        if len(solids)!=1 or not solids[0].is_valid:
            raise ValueError('Moving the curved cavities did not produce one valid closed solid.')
        result=solids[0]
        if (len(result.shells())!=len(body.shells()) or len(result.faces())!=len(faces)
                or not math.isclose(_volume(result),_volume(body),rel_tol=5.e-8,abs_tol=1.e-7)):
            raise ValueError('Moving the curved cavities changed the native solid topology or volume.')
        after=tuple(result.faces())
        if not all(_cap_reappears(after,faces[i],patches,tolerance) for i,patches in expected.items()):
            raise ValueError('The reviewed curved mouth and all retained native rims must survive.')
        touched=by_mouth.keys()|set().union(*(pocket.faces for pocket in pockets))
        for i,face in enumerate(faces):
            if i not in touched and sum(_same_aperture(candidate,face,tolerance) for candidate in after
                                        if candidate.geom_type==face.geom_type)!=1:
                raise ValueError('Moving the curved cavity changed an unrelated wall or opening.')
        return result
    except Standard_Failure as error:
        raise ValueError('OpenCascade could not move the reviewed curved blind cavities.') from error


def move_curved_blind_pockets(body,selected,translation,rotation,pivot):
    return move_curved_blind_pocket_groups(body,[(selected,translation,rotation,pivot)])
