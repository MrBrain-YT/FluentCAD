"""Re-intersect selected axial planar side walls on a uniform native extrusion.

Unlike the convex half-space editor, this preserves nonconvex corner order
and independent through-hole loops. It never uses the convex hull of a cap
to fill unreviewed features.
"""
from dataclasses import dataclass
from itertools import combinations
import math

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepTools import BRepTools_WireExplorer
from OCP.Standard import Standard_Failure
from OCP.TopoDS import TopoDS

from UI.model.heal_prismatic_openings import _same_volume, verified_uniform_prism
from UI.model.move_prismatic_openings import _prove_layout
from UI.model.prismatic_face_offset import _area_and_topology, _whole_face_area

PRISMATIC_SIDE_WALLS = 'edit_prismatic_side_walls'
PRISMATIC_SIDE_WALLS_VERSION = 297
_MAX_SPAN = 1.e6
_MAX_LOOP_EDGES = 64


@dataclass(frozen=True)
class WallTarget:
    old: cad.Face
    support: cad.Plane
    finite: cad.Face | None = None


@dataclass(frozen=True)
class RebuiltRim:
    wire: cad.Wire
    changed: tuple[tuple[int,cad.Edge], ...]


def _wire_steps(wire, frame):
    walker = BRepTools_WireExplorer(wire.wrapped)
    ordered = []
    while walker.More():
        edge = cad.Edge(TopoDS.Edge_s(walker.Current()))
        vertex = BRep_Tool.Pnt_s(walker.CurrentVertex())
        local = frame.to_local_coords(cad.Vector(vertex.X(),vertex.Y(),vertex.Z()))
        ordered.append((edge,np.array([local.X,local.Y])))
        walker.Next()
    if not 3 <= len(ordered) <= _MAX_LOOP_EDGES or len(ordered) != len(wire.edges()):
        raise ValueError('An edited prismatic loop needs a bounded simple polygonal rim.')
    return ordered


def _xy(point, frame):
    local = frame.to_local_coords(point)
    return np.array([local.X,local.Y])


def _directed_line(first, second, tolerance):
    tangent = second-first
    length = np.linalg.norm(tangent)
    if length <= tolerance:
        raise ValueError('A reviewed prismatic wall has no stable rim length.')
    tangent /= length
    normal = np.array([tangent[1],-tangent[0]])
    return tangent, normal, float(np.dot(normal, first))


def _side_line(plane, frame, previous, tolerance):
    orientation = plane.z_dir
    if abs(orientation.dot(frame.z_dir)) > 1.e-9:
        raise ValueError('Replacement side walls must remain parallel to the extrusion direction.')
    normal = np.array([orientation.dot(frame.x_dir),orientation.dot(frame.y_dir)])
    alignment = float(np.dot(previous,normal))
    if abs(alignment) < .15:
        raise ValueError('A replacement side wall rotates too far from the original support.')
    if alignment < 0:
        normal *= -1.
    station = float(np.dot(normal,_xy(plane.origin,frame)))
    if np.linalg.norm(normal-previous) <= 1.e-9 and abs(station) > _MAX_SPAN:
        raise ValueError('The replacement wall lies outside supported model bounds.')
    return normal,station


def _intersection(left, right):
    matrix = np.array([left[0],right[0]])
    if abs(np.linalg.det(matrix)) <= 1.e-9:
        raise ValueError('Two neighboring walls would become parallel or the rim has a split straight edge.')
    answer = np.linalg.solve(matrix,[left[1],right[1]])
    if not np.all(np.isfinite(answer)) or np.linalg.norm(answer) > _MAX_SPAN:
        raise ValueError('A reviewed wall corner exceeds the supported model bounds.')
    return answer


def _cross(a,b):
    return float(a[0]*b[1]-a[1]*b[0])


def _intersects(a,b,c,d,tol):
    # A degenerate/touching nonadjacent corner is invalid, even if the native
    # sewing step would otherwise regularize the overlapping outline.
    if any(max(min(a[i],b[i]),min(c[i],d[i])) > min(max(a[i],b[i]),max(c[i],d[i]))+tol for i in (0,1)):
        return False
    ab,cd = b-a,d-c
    bound = tol*max(np.linalg.norm(ab),np.linalg.norm(cd))
    p,q = _cross(ab,c-a),_cross(ab,d-a)
    r,s = _cross(cd,a-c),_cross(cd,b-c)
    return ((p >= -bound and q <= bound) or (q >= -bound and p <= bound)) and (
        (r >= -bound and s <= bound) or (s >= -bound and r <= bound))


def _signed_area(vertices):
    return sum(_cross(previous, point) for previous, point in zip(vertices,vertices[1:]+vertices[:1],strict=True))/2.


def _validate_polygon(before, after, tangents, tolerance):
    old_sign,new_sign = _signed_area(before),_signed_area(after)
    if abs(new_sign) <= tolerance**2 or old_sign*new_sign <= 0.:
        raise ValueError('A reviewed prismatic loop would collapse or reverse.')
    spans = list(zip(after,after[1:]+after[:1],strict=True))
    for (first,last),tangent in zip(spans,tangents,strict=True):
        if float(np.dot(last-first,tangent)) <= tolerance:
            raise ValueError('The reviewed wall edits would collapse or reverse a rim edge.')
    for i,j in combinations(range(len(spans)),2):
        if j != i+1 and (i,j) != (0,len(spans)-1) and _intersects(*spans[i],*spans[j],tolerance):
            raise ValueError('The revised prismatic outline would cross or touch itself.')


def _ring(proof, group, targets, frame):
    active = group.walls & targets.keys()
    if not active:
        return RebuiltRim(group.wire,())
    tol = proof.tolerance
    walked = _wire_steps(group.wire,frame)
    if any(edge.geom_type != cad.GeomType.LINE for edge,_ in walked):
        raise ValueError('An edited rim needs straight native edges; unchanged curved loops can stay.')
    points = [point for _,point in walked]
    tangents, lines, mapped = [], [], []
    for i,(edge,point) in enumerate(walked):
        owners = [index for index in group.walls if any(edge.is_same(candidate) for candidate in proof.faces[index].edges())]
        if len(owners) != 1:
            raise ValueError('An edited rim edge needs one exact prismatic side wall.')
        index, = owners
        tangent, normal, station = _directed_line(point,points[(i+1)%len(points)],tol)
        tangents.append(tangent)
        if index in active:
            next_normal,next_station = _side_line(targets[index].support,frame,normal,tol)
            if np.linalg.norm(next_normal-normal) <= 1.e-9 and abs(next_station-station) <= tol:
                raise ValueError('A replacement leaves its reviewed wall support unchanged.')
            lines.append((next_normal,next_station))
        else:
            lines.append((normal,station))
        mapped.append(index)
    if len(set(mapped)) != len(mapped) or set(mapped) != group.walls:
        raise ValueError('Each edited wall must be bounded by one complete rim edge.')
    candidate = [_intersection(lines[i-1],line) for i,line in enumerate(lines)]
    expected = [frame.from_local_coords((float(p[0]),float(p[1]),0.)) for p in candidate]
    _validate_polygon(points,candidate,tangents,tol)
    edges = [cad.Edge.make_line(first,second) for first,second in zip(expected,expected[1:]+expected[:1],strict=True)]
    wire = cad.Wire(edges)
    if not wire.is_valid or not wire.is_closed or len(wire.edges()) != len(walked):
        raise ValueError('The revised prismatic rim is not one valid closed loop.')
    return RebuiltRim(wire,tuple(zip(mapped,edges,strict=True)))


def _check_surviving_wall(result, edge, axis, height, tol, target, original):
    witness = cad.Face.extrude(edge,axis*height)
    survivors = [face for face in result.faces() if face.geom_type == cad.GeomType.PLANE
                 and _area_and_topology(witness,face,tol)]
    if len(survivors) != 1:
        raise ValueError('A rebuilt prismatic wall has no unique exact native witness.')
    actual, = survivors
    if target is not None:
        point = actual.center()
        if (abs((point-target.support.origin).dot(target.support.z_dir)) > tol
                or actual.normal_at().cross(target.support.z_dir).length > 1.e-8
                or actual.normal_at().dot(original.normal_at()) <= .15):
            raise ValueError('An edited wall changed from its reviewed plane or orientation.')
        if target.finite is not None and not _whole_face_area(actual,target.finite,tol):
            raise ValueError('A finite replacement face does not cover the complete new side wall.')
    elif (abs((actual.center()-original.center()).dot(original.normal_at())) > tol
          or actual.normal_at().dot(original.normal_at()) < 1.-1.e-9):
        raise ValueError('A wall outside the selected groups moved off its original support.')


def replace_prismatic_side_walls(body, tasks, *, cap_witnesses=None):
    if not tasks or any(task.old.geom_type != cad.GeomType.PLANE or not isinstance(task.support,cad.Plane)
                        for task in tasks):
        raise ValueError('Choose distinct planar side walls and planar replacements.')
    try:
        proof, wanted = verified_uniform_prism(body, tuple(task.old for task in tasks), side_walls=True, cap_witnesses=cap_witnesses)
        originals = tuple(body.faces())
        mapped = {i:task for i in wanted for task in tasks if originals[i].is_same(task.old)}
        frame = cad.Plane(proof.caps[0].center(),z_dir=proof.normal)
        rings = tuple(_ring(proof,group,mapped,frame) for group in proof.groups)
        outside = cad.Face(rings[0].wire)
        holes = [cad.Face(ring.wire) for ring in rings[1:]]
        _prove_layout(outside,holes,proof.tolerance)
        section = cad.Face(rings[0].wire,[ring.wire for ring in rings[1:]])
        if (not section.is_valid or len(section.inner_wires()) != len(proof.openings)
                or not math.isclose(section.area,outside.area-sum(hole.area for hole in holes),
                                    rel_tol=5.e-8,abs_tol=1.e-7)):
            raise ValueError('The redrawn prismatic section would fill or intersect a retained opening.')
        shift = proof.normal*proof.height
        result = cad.Solid.extrude(section,shift)
        if (not result.is_valid or len(result.shells()) != 1 or len(result.faces()) != len(proof.faces)
                or not _same_volume(result.volume,section.area*proof.height,proof.tolerance)):
            raise ValueError('The prismatic side edit changed the reviewed body topology.')
        checked = {}
        for ring in rings:
            for index,edge in ring.changed:
                _check_surviving_wall(result,edge,proof.normal,proof.height,proof.tolerance,mapped.get(index),proof.faces[index])
                checked[index] = True
        for group in proof.groups:
            for i in group.walls-checked.keys():
                face = proof.faces[i]
                if sum(_area_and_topology(face,other,proof.tolerance) for other in result.faces()) != 1:
                    raise ValueError('A prismatic side edit would alter an unrelated wall or opening.')
        return result
    except (RuntimeError, Standard_Failure, np.linalg.LinAlgError) as exc:
        raise ValueError('OpenCascade could not rebuild the reviewed prismatic side walls.') from exc


def moved_wall_target(face, translation, rotation, pivot):
    from scipy.spatial.transform import Rotation
    from UI.model.move_planar_faces import _triple

    origin = np.array(tuple(face.center()))
    normal = np.array(tuple(face.normal_at()))
    delta = _triple(translation,'translation',_MAX_SPAN)
    around = _triple(pivot,'pivot',1.e8)
    motion = Rotation.from_euler('xyz',_triple(rotation,'rotation',360.),degrees=True)
    moved = around + motion.apply(origin-around)+delta
    direction = motion.apply(normal)
    return WallTarget(face,cad.Plane(origin=tuple(moved),z_dir=tuple(direction)))


def apply_prismatic_wall_targets(source, tasks):
    if source is None or not source.is_valid or not tasks:
        raise ValueError('Select valid solid side walls to edit.')
    faces, bodies = set(), tuple(source.solids())
    jobs = [[] for _ in bodies]
    for task in tasks:
        owners = [i for i, body in enumerate(bodies) if any(task.old.is_same(face) for face in body.faces())]
        if len(owners) != 1 or task.old in faces:
            raise ValueError('Each prismatic wall needs one distinct solid owner.')
        faces.add(task.old)
        jobs[owners[0]].append(task)
    preserved = [replace_prismatic_side_walls(body,rows) if rows else body
                 for body,rows in zip(bodies,jobs,strict=True)]
    result = cad.Part(preserved)
    if not result.is_valid or len(result.solids()) != len(bodies):
        raise ValueError('Prismatic editing did not preserve the resulting bodies.')
    return result
