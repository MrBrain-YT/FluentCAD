"""Move selected complete native blind cavities inside their original cap planes."""
from collections import defaultdict
from itertools import combinations
import math

import build123d as cad
import numpy as np
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.Standard import Standard_Failure

from UI.model.heal_blind_pockets import heal_blind_pockets,review_blind_pockets,_volume_of_common,MAX_REVIEW_FACES
from UI.model.move_prismatic_openings import _motion_values,_move_wire,_prove_layout
from UI.model.prismatic_face_offset import _area_and_topology

MOVE_BLIND_POCKETS='move_blind_pockets'
MOVE_BLIND_POCKETS_ARCHIVE=397
MOVE_BLIND_POCKET_GROUPS='move_blind_pocket_groups'
MOVE_BLIND_POCKET_GROUPS_ARCHIVE=398


def _isolated_selection(body,selected):
    if (not isinstance(body,cad.Solid) or not body.is_valid or not 1<=len(selected)<=MAX_REVIEW_FACES
            or len(set(selected))!=len(selected)
            or any(sum(f.is_same(pick) for f in body.faces())!=1 for pick in selected)):
        raise ValueError('Select distinct complete blind cavity walls and floors on one solid.')
    copier=BRepBuilderAPI_Copy(body.wrapped,True,False)
    if not copier.IsDone() or copier.Shape().IsNull():
        raise ValueError('Could not isolate the selected blind cavities.')
    picks=[copier.ModifiedShape(face.wrapped) for face in selected]
    fresh=cad.Solid(copier.Shape())
    faces=tuple(fresh.faces())
    matched=[[f for f in faces if f.wrapped.IsSame(pick)] for pick in picks]
    if any(len(group)!=1 for group in matched):
        raise ValueError('The cavity face references could not be preserved during isolation.')
    return fresh,tuple(group[0] for group in matched)


def _direction_for_cap(cap,movement,rotation,tolerance):
    normal=cap.normal_at()
    vector=np.asarray(tuple(normal))
    lift=float(movement@vector)
    if abs(lift)>tolerance or np.linalg.norm(rotation.apply(vector)-vector)>1.e-9:
        raise ValueError('Move the blind cavity in its mouth plane or rotate around its normal.')
    return normal,cad.Vector(*(movement-lift*vector))


def _known_layout(faces,pockets,assignments,tolerance):
    caps=defaultdict(list)
    for pocket in pockets:
        caps[pocket.mouth].append(pocket)
    plugs=[]
    updated=[]
    changed=set()
    for mouth,cavities in caps.items():
        cap=faces[mouth]
        wires=list(cap.inner_wires())
        for cavity in cavities:
            key,(movement,rotation,pivot)=assignments[cavity.faces]
            normal,delta=_direction_for_cap(cap,movement,rotation,tolerance)
            original=wires[cavity.slot]
            transformed=_move_wire(original,rotation,delta,pivot,normal)
            if not _area_and_topology(cad.Face(original),cad.Face(transformed),tolerance):
                changed.add(key)
            wires[cavity.slot]=transformed
            plugs.append(_move_wire(cavity.plug,rotation,delta,pivot,normal))
        _prove_layout(cad.Face(cap.outer_wire()),[cad.Face(wire) for wire in wires],tolerance)
        expected=cad.Face(cap.outer_wire(),wires)
        if (not expected.is_valid or len(expected.inner_wires())!=len(wires)
                or not math.isclose(expected.area,cap.area,rel_tol=5.e-8,abs_tol=1.e-7)):
            raise ValueError('The moved cavities did not keep the exact original mouth area.')
        updated.append(expected)
    if changed!={key for key,_ in assignments.values()}:
        raise ValueError('A move group leaves its reviewed blind cavity layout unchanged.')
    return tuple(plugs),tuple(updated)


def _group_assignments(faces,pockets,selection,tasks):
    assigned={}
    cursor=0
    for i,(wanted,translation,rotation,pivot) in enumerate(tasks):
        picked=selection[cursor:cursor+len(wanted)]
        cursor+=len(wanted)
        indices={j for j,f in enumerate(faces) if any(f.is_same(p) for p in picked)}
        cavities=[c for c in pockets if c.faces<=indices]
        if not cavities or set().union(*(c.faces for c in cavities))!=indices:
            raise ValueError('Each motion must include every wall and floor of each reviewed cavity in one group.')
        motion=_motion_values(translation,rotation,pivot)
        for cavity in cavities:
            if cavity.faces in assigned:
                raise ValueError('A reviewed blind cavity cannot belong to two move groups.')
            assigned[cavity.faces]=(i,motion)
    if len(assigned)!=len(pockets):
        raise ValueError('Every reviewed blind cavity needs exactly one motion.')
    return assigned


def move_blind_pocket_groups(body,tasks):
    """Review all moves against one shared original solid and final layout."""
    if not isinstance(tasks,(tuple,list)) or not 1<=len(tasks)<=12 or any(not task[0] for task in tasks):
        raise ValueError('Choose up to twelve distinct blind cavity motion groups.')
    try:
        combined=tuple(face for picks,*_ in tasks for face in picks)
        body,selected=_isolated_selection(body,combined)
        faces,pockets,tolerance=review_blind_pockets(body,selected)
        if len(faces)>256:
            raise ValueError('Move blind cavities on a solid with at most 256 native faces.')
        assigned=_group_assignments(faces,pockets,selected,tasks)
        moved,caps=_known_layout(faces,pockets,assigned,tolerance)
        filled=heal_blind_pockets(body,selected)
        for plug in moved:
            if not math.isclose(_volume_of_common(filled,plug),plug.volume,rel_tol=5.e-8,abs_tol=1.e-7):
                raise ValueError('A moved cavity would break through a wall or intersect an unreviewed void.')
        for first,second in combinations(moved,2):
            if first.distance_to(second)<=tolerance:
                raise ValueError('Moved blind cavities would touch or overlap under the surface.')
        candidate=filled.cut(*moved)
        solids=tuple(candidate.solids()) if candidate is not None else ()
        if len(solids)!=1 or not solids[0].is_valid:
            raise ValueError('Moving the blind cavities did not produce one valid closed solid.')
        result=solids[0]
        if (len(result.shells())!=len(body.shells()) or len(result.faces())!=len(faces)
                or not math.isclose(result.volume,body.volume,rel_tol=5.e-8,abs_tol=1.e-7)):
            raise ValueError('Moving the blind cavities changed the native solid topology or volume.')
        after=tuple(result.faces())
        for cap in caps:
            if sum(f.geom_type==cad.GeomType.PLANE and _area_and_topology(f,cap,tolerance) for f in after)!=1:
                raise ValueError('The rebuilt solid did not retain the reviewed moved cavity rims.')
        touched={pocket.mouth for pocket in pockets}|set().union(*(pocket.faces for pocket in pockets))
        for i,face in enumerate(faces):
            if i not in touched and sum(_area_and_topology(f,face,tolerance) for f in after if f.geom_type==face.geom_type)!=1:
                raise ValueError('Moving the blind cavity changed an unrelated wall or opening.')
        return result
    except Standard_Failure as error:
        raise ValueError('OpenCascade could not move the reviewed native blind cavities.') from error


def move_complete_blind_pockets(body,selected,translation,rotation,pivot):
    return move_blind_pocket_groups(body,[(selected,translation,rotation,pivot)])
