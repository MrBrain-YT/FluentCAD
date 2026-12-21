"""Reviewed independent Draft angles for individual native planar walls."""
from collections import defaultdict
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepOffsetAPI import BRepOffsetAPI_DraftAngle
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.Standard import Standard_Failure
from OCP.StdFail import StdFail_NotDone
from OCP.gp import gp_Dir,gp_Pln,gp_Pnt

from UI.model.draft_operation import _face_angle, _split
from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.prismatic_face_offset import _whole_face_area
from UI.model.round_draft import ROUND_DRAFT_FACES, draft_round_body
from UI.model.solid_operations import _solid_result
from UI.model.transforms import body_index_for_face

DRAFT_FACE_ANGLES = 'draft_face_angles'
DRAFT_FACE_ANGLES_VERSION = 299
_MAX_GROUP_FACES = 48


@dataclass(frozen=True)
class WallAngles:
    first: float
    second: float | None = None

    def for_side(self, index, mode):
        return self.first if index == 0 or mode == 'symmetric' else self.second


def _check_angle(value):
    if type(value) not in (int,float) or not math.isfinite(value) or abs(value)>=89.:
        raise ValueError('Enter Draft angles between -89° and 89°.')
    return float(value)


def draft_angle_rows(rows,source,source_id,names,selected,sides):
    if not isinstance(rows,list) or not 1<=len(rows)<=_MAX_GROUP_FACES:
        raise ValueError('Select valid independent Draft face angles.')
    output = {}
    required = {'face','angle','second_angle'} if sides == 'two' else {'face','angle'}
    for row in rows:
        if not isinstance(row,dict) or set(row)!=required or not isinstance(row['face'],dict):
            raise ValueError('Each reviewed Draft wall needs its own valid angle settings.')
        reference = row['face']
        if (reference.get('kind')!='face' or reference.get('feature_id')!=source_id
                or reference.get('version')!=3 or reference.get('body_frame') is not True
                or reference.get('track_survivors') is not False):
            raise ValueError('Independent Draft faces require pinned body-local references.')
        index = resolve_reference(reference,source,source_id,body_names=names)
        if index not in selected or index in output:
            raise ValueError('Independent Draft angles must refer to distinct selected faces.')
        output[index] = row
    return output


def pack_draft_angle_rows(overrides,source,source_id,names,sides):
    rows = []
    for index,(first,second) in sorted(overrides.items()):
        reference = make_reference(source_id,source,'face',index,names,body_frame=True)
        reference['track_survivors'] = False
        row = {'face':reference,'angle':first}
        if sides == 'two':
            row['second_angle'] = second
        rows.append(row)
    return rows


def _face_fragments(part, original_rows, tolerance):
    matches = []
    for candidate in part.faces():
        if candidate.geom_type != cad.GeomType.PLANE:
            continue
        hits = [(original,angles) for original,angles in original_rows
                if candidate.normal_at().dot(original.normal_at())>=1.-1.e-9
                and abs((candidate.center()-original.center()).dot(original.normal_at()))<=tolerance
                and _whole_face_area(candidate,original,tolerance)]
        if len(hits)>1:
            raise ValueError('A parting wall fragment has multiple original Draft faces.')
        if hits:
            matches.append((candidate,*hits[0]))
    return matches


def _expected_wall(face,datum,direction,desired):
    before = face.normal_at().normalized()
    in_plane = before-direction*before.dot(direction)
    horizontal = in_plane.normalized()
    # The line where the old face met the neutral plane remains fixed.
    point = datum.origin+horizontal*((face.center()-datum.origin).dot(before)/in_plane.length)
    angle = math.radians(desired)
    return point,horizontal*math.cos(angle)+direction*math.sin(angle)


def _apply_angles(body, assignments, datum, direction, mode, side, sides):
    builder = BRepOffsetAPI_DraftAngle(body.wrapped)
    occ_direction = gp_Dir(*tuple(direction))
    neutral = gp_Pln(gp_Pnt(*tuple(datum.origin)),gp_Dir(*tuple(datum.z_dir)))
    reviewed = []
    for face,source,angles in assignments:
        value = angles.for_side(side,sides)
        if value is None:
            continue
        current = _face_angle(face,direction)
        desired = _check_angle(value+current if mode=='relative' else value)
        if abs(desired-current)<=1.e-8:
            continue
        if abs(desired)<1.e-7:
            raise ValueError('This kernel cannot remove an existing draft to exactly 0°. Enter a non-zero angle.')
        builder.Add(face.wrapped,occ_direction,math.radians(desired),neutral)
        if not builder.AddDone():
            raise ValueError('An independent wall angle does not fit the selected geometry.')
        reviewed.append((face,source,desired))
    if not reviewed:
        return body,()
    builder.Build()
    if not builder.IsDone():
        raise ValueError('The independent Draft angles do not fit together.')
    solids = tuple(cad.Compound(builder.Shape()).solids())
    if len(solids)!=1 or not solids[0].is_valid or solids[0].volume<=1.e-9:
        raise ValueError('The independent Draft angles did not retain one valid solid.')
    result, = solids
    tolerance = max(1.e-7,1.e-9*body.bounding_box().size.length)
    for face,_,desired in reviewed:
        point,normal = _expected_wall(face,datum,direction,desired)
        candidates = [patch for patch in result.faces() if patch.geom_type == cad.GeomType.PLANE
                      and patch.normal_at().dot(normal)>1.-1.e-10
                      and abs((patch.center()-point).dot(normal))<=tolerance]
        if len(candidates)!=1:
            raise ValueError('A reviewed Draft wall did not reach its requested inclination at the fixed neutral line.')
    return result,tuple(original for _,original,_ in reviewed)


def _neutral_faces(shape,datum,tol):
    return [face for face in shape.faces() if face.geom_type==cad.GeomType.PLANE
            and abs(face.normal_at().dot(datum.z_dir))>1.-1.e-9
            and abs((face.center()-datum.origin).dot(datum.z_dir))<=tol]


def _verify_interface(before,after,datum,tolerance):
    a,b = _neutral_faces(before,datum,tolerance),_neutral_faces(after,datum,tolerance)
    if len(a)!=len(b) or any(sum(_whole_face_area(old,new,tolerance) and _whole_face_area(new,old,tolerance)
                                for new in b)!=1 for old in a):
        raise ValueError('An independent Draft altered a reviewed parting-plane opening or boundary.')


def _draft_independent_body(body,rows,datum,sides,angle_mode,flip,mode):
    direction = -datum.z_dir if flip else datum.z_dir
    tolerance = max(1.e-7,1.e-9*body.bounding_box().size.length)
    halves = _split(body,datum)
    if not all(halves):
        if mode!='fixed' or sides!='one':
            raise ValueError('The draft plane must cross the body for this side setting.')
        return _apply_angles(body,[(face,face,angles) for face,angles in rows],
                             datum,direction,angle_mode,0,sides)
    if flip:
        halves.reverse()
    modified,reviewed = [],[]
    for side,parts in enumerate(halves):
        for part in parts:
            if side==1 and sides=='one':
                modified.append(part)
                continue
            fragments = _face_fragments(part,rows,tolerance)
            result,touched = _apply_angles(part,fragments,datum,direction if side==0 else -direction,angle_mode,side,sides)
            _verify_interface(part,result,datum,tolerance)
            modified.append(result)
            reviewed.extend(touched)
    if not reviewed:
        return body,()
    joined = _solid_result(modified[0].fuse(*modified[1:]))
    if (joined is None or len(joined.solids())!=1 or not joined.is_valid
            or not math.isclose(joined.volume,sum(piece.volume for piece in modified),rel_tol=5.e-8,abs_tol=1.e-7)):
        raise ValueError('The independently drafted sides could not rejoin at the reviewed parting plane.')
    return joined.solids()[0],tuple(reviewed)


def draft_independent_angles(shape,faces,datum,default,overrides,*,sides='one',angle_mode='relative',flip=False,mode='fixed',round_pairs=False):
    if (sides not in ('one','two','symmetric') or angle_mode not in ('relative','absolute')
            or mode not in ('fixed','parting') or mode=='parting' and angle_mode!='relative' or type(flip) is not bool):
        raise ValueError('Choose supported Draft type, side and angle settings.')
    stock,scene_faces = tuple(shape.solids()),tuple(shape.faces())
    if (not shape.is_valid or not 1<=len(faces)<=_MAX_GROUP_FACES or len(faces)!=len(set(faces))
            or set(overrides)-set(faces) or any(type(i) is not int or not 0<=i<len(scene_faces) for i in faces)):
        raise ValueError('Select distinct solid faces for independent Draft angles.')
    groups = defaultdict(list)
    for index in faces:
        owner = body_index_for_face(shape,index)
        if owner is None:
            raise ValueError('A reviewed Draft face has no unique solid owner.')
        values = overrides.get(index,default)
        _check_angle(values.first)
        if sides=='two':
            _check_angle(values.second)
        groups[owner].append((scene_faces[index],values))
    output,changed = [],set()
    used_pair = False
    try:
        for i,body in enumerate(stock):
            rows = groups[i]
            if not rows:
                output.append(body)
                continue
            copied = BRepBuilderAPI_Copy(body.wrapped,True,False)
            if not copied.IsDone() or copied.Shape().IsNull():
                raise ValueError('Could not isolate the selected Draft body.')
            isolated = cad.Solid(copied.Shape())
            new_rows,prior = [],{}
            for face,angles in rows:
                native = copied.ModifiedShape(face.wrapped)
                mapped = [patch for patch in isolated.faces() if patch.wrapped.IsSame(native)]
                if len(mapped)!=1:
                    raise ValueError('Could not retain a reviewed Draft face on its isolated body.')
                patch, = mapped
                new_rows.append((patch,angles))
                prior[patch] = face
            rows = new_rows
            if any(face.geom_type in ROUND_DRAFT_FACES for face,_ in rows):
                if any(face.geom_type not in ROUND_DRAFT_FACES for face,_ in rows):
                    raise ValueError('Draft planar and round walls on one body in separate operations.')
                selected = [face for face,_ in rows]
                values = rows[0][1]
                distinct = len({item for _,item in rows})!=1
                if distinct and not round_pairs:
                    raise ValueError('Round walls on one body need one shared angle; use separate Draft operations.')
                if distinct or round_pairs and len(rows)==2:
                    from UI.model.draft_round_pair import draft_round_pair

                    updated,reviewed = draft_round_pair(isolated,rows,datum,sides,angle_mode,flip,mode)
                    used_pair = True
                else:
                    updated,touched = draft_round_body(isolated,selected,datum,values.first,values.second,sides,
                                                       angle_mode,flip,mode)
                    reviewed = selected if touched else ()
            else:
                updated,reviewed = _draft_independent_body(isolated,rows,datum,sides,angle_mode,flip,mode)
            output.append(updated)
            changed.update(prior[patch] for patch in reviewed)
    except (RuntimeError, Standard_Failure, StdFail_NotDone) as exc:
        raise ValueError('OpenCascade could not build the independent Draft angles.') from exc
    if round_pairs and not used_pair:
        raise ValueError('The reviewed independent concentric Draft supports are missing.')
    if not changed or any(scene_faces[i] not in changed for i in overrides):
        raise ValueError('A wall with an independent angle is unchanged or lies off the drafted side.')
    part = cad.Part(output)
    if not part.is_valid or len(part.solids())!=len(stock):
        raise ValueError('Independent Draft did not preserve the resulting bodies.')
    return part
