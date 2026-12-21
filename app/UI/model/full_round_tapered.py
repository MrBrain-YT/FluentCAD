"""Full Round between planar tapered sides, retaining an exact tangent arc."""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from OCP.Standard import Standard_Failure
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy

from UI.model.full_round_annulus import Cut, _covered, _part
from UI.model.full_round_oblique import End

TAPERED_FULL_ROUND = 'tapered_full_round'
TAPERED_FULL_ROUND_VERSION = 298


@dataclass(frozen=True)
class Side:
    point: cad.Vector
    outward: cad.Vector
    face: cad.Face

    def across(self, depth):
        return self.point.X + (self.point.Y-depth)*self.outward.Y/self.outward.X


def tapered_selection(shape, groups):
    faces = tuple(shape.faces())
    for group in groups:
        if len(group) != 3 or any(type(i) is not int or not 0 <= i < len(faces) for i in group):
            continue
        cap,left,right = (faces[i] for i in group)
        if any(f.geom_type != cad.GeomType.PLANE for f in (cap,left,right)):
            continue
        rims = [tuple(edge for edge in cap.edges() if any(edge.is_same(item) for item in wall.edges()))
                for wall in (left,right)]
        if (any(len(edges)!=1 or edges[0].geom_type!=cad.GeomType.LINE for edges in rims)
                or rims[0][0].is_same(rims[1][0])
                or rims[0][0].tangent_at(.43).cross(rims[1][0].tangent_at(.43)).length>1.e-9):
            # An unrelated end or adjacent cap edge is not a tapered
            # selection. Keep the existing rectangular-strip diagnostic.
            continue
        ny,nx,nw = cap.normal_at(),left.normal_at(),right.normal_at()
        if abs(ny.dot(nx)) > 1.e-8 or abs(ny.dot(nw)) > 1.e-8 or nx.dot(nw) > -1.+1.e-8:
            return True
    return False


def tapered_full_round_used(args):
    if TAPERED_FULL_ROUND not in args:
        return False
    if (args[TAPERED_FULL_ROUND] is not True or args.get('extended_full_round') is not True
            or not ('full_round_sets' in args or 'full_round' in args and args.get('full_round_cap') is True)):
        raise ValueError('Invalid tapered Full Round selection.')
    return True


def _find_adjacent(solid, cap, walls):
    parallel, ends = [], []
    for edge in cap.edges():
        adjacent = [face for face in solid.faces() if not face.is_same(cap)
                    and any(other.is_same(edge) for other in face.edges())]
        if len(adjacent)!=1 or adjacent[0].geom_type!=cad.GeomType.PLANE:
            raise ValueError('A tapered Full Round cap needs four adjacent planar walls and end faces.')
        face, = adjacent
        if any(face.is_same(pick) for pick in walls):
            parallel.append((edge,face))
        else:
            ends.append(face)
    if len(parallel)!=2 or len(ends)!=2 or not all(any(pick.is_same(f) for _,f in parallel) for pick in walls):
        raise ValueError('Select the two opposite tapered side walls, not the end faces.')
    return parallel,ends


def _frame(cap, sides):
    axis = sides[0][0].tangent_at(.43).normalized()
    other = sides[1][0].tangent_at(.43).normalized()
    y = cap.normal_at().normalized()
    if axis.cross(other).length>1.e-9 or abs(y.dot(axis))>1.e-9:
        raise ValueError('The selected tapered side walls must touch opposite parallel cap edges.')
    x = y.cross(axis).normalized()
    return cad.Plane(cap.center(),x_dir=x,z_dir=axis)


def _local_vector(vector, frame):
    return cad.Vector(vector.dot(frame.x_dir),vector.dot(frame.y_dir),vector.dot(frame.z_dir))


def _side_records(sides, frame, tolerance):
    records = sorted((Side(frame.to_local_coords(edge.position_at(.43)),
                           _local_vector(face.normal_at().normalized(),frame),face)
                      for edge,face in sides),key=lambda side:side.point.X)
    left,right = records
    if (abs(left.point.Y)>tolerance or abs(right.point.Y)>tolerance
            or right.point.X-left.point.X<=tolerance
            or not left.outward.X<-.12 or not right.outward.X>.12
            or max(abs(side.outward.Z) for side in records)>1.e-9):
        raise ValueError('The chosen sides must bound one finite tapered Full Round strip.')
    return left,right


def _circle(left, right, tolerance):
    normals = [side.outward for side in (left,right)]
    matrix = np.array([(normal.X,1.-normal.Y) for normal in normals])
    if abs(np.linalg.det(matrix))<=1.e-9:
        raise ValueError('The selected side planes cannot define a unique tangent circle.')
    cx,r = np.linalg.solve(matrix,[side.outward.dot(side.point) for side in (left,right)])
    if not math.isfinite(r) or not tolerance<r<=1.e6 or not math.isfinite(cx):
        raise ValueError('The tapered walls do not enclose a positive supported Full Round radius.')
    center = cad.Vector(float(cx),-float(r),0.)
    left_tangent,right_tangent = [center+r*normal for normal in normals]
    if left_tangent.X>=right_tangent.X-tolerance or max(left_tangent.Y,right_tangent.Y)>=-tolerance:
        raise ValueError('The Full Round tangent points collapse or reach the selected center face.')
    return center,float(r),left_tangent,right_tangent


def _ends(ends,frame):
    records = {}
    for face in ends:
        normal = _local_vector(face.normal_at().normalized(),frame)
        direction = -1 if normal.Z<0. else 1
        if abs(normal.Z)<.125 or direction in records:
            raise ValueError('The two Full Round ends must bound the rounding strip on opposite sides.')
        point = frame.to_local_coords(face.center())
        records[direction] = face,End(normal.dot(point)/normal.Z,-normal.X/normal.Z,-normal.Y/normal.Z)
    return records[-1],records[1]


def _cross_area(points):
    return .5*abs(sum(p.X*q.Y-p.Y*q.X for p,q in zip(points,points[1:]+points[:1],strict=True)))


def _prism_band(profile, frame, lo, hi, first, last):
    # All end positions over the whole cross-section lie within [lo,hi].
    output = cad.Solid.extrude(frame.from_local_coords(profile.moved(cad.Location((0.,0.,lo)))),
                               frame.z_dir*(hi-lo))
    for face in (first,last):
        output = _part(output.split(cad.Plane(face),keep=cad.Keep.BOTTOM))
    solids = tuple(output.solids())
    if len(solids)!=1 or not solids[0].is_valid:
        raise ValueError('The Full Round end planes did not produce one valid swept band.')
    return solids[0]


def _face_on(shape,reference,tolerance):
    direction = reference.normal_at()
    point = reference.center()
    return [face for face in shape.faces()
            if face.geom_type==cad.GeomType.PLANE and face.normal_at().dot(direction)>1.-1.e-9
            and abs((face.center()-point).dot(direction))<=tolerance]


def prepare_tapered_round(solid,cap,walls):
    if (len(cap.edges())!=4 or len(cap.vertices())!=4 or len(cap.wires())!=1
            or any(edge.geom_type!=cad.GeomType.LINE for edge in cap.edges())):
        raise ValueError('Tapered Full Round needs one intact straight-edged quadrilateral center face.')
    try:
        isolate = BRepBuilderAPI_Copy(solid.wrapped,True,False)
        if not isolate.IsDone() or isolate.Shape().IsNull():
            raise ValueError('Could not isolate the original Full Round strip.')
        native_faces = [isolate.ModifiedShape(face.wrapped) for face in (cap,*walls)]
        solid = cad.Solid(isolate.Shape())
        hits = [[face for face in solid.faces() if face.wrapped.IsSame(native)] for native in native_faces]
        if any(len(group)!=1 for group in hits):
            raise ValueError('Could not map the selected cap and walls to isolated native faces.')
        cap,*walls = [group[0] for group in hits]
        sides,ends = _find_adjacent(solid,cap,walls)
        frame = _frame(cap,sides)
        tol = max(1.e-7,1.e-9*solid.bounding_box().size.length)
        left,right = _side_records(sides,frame,tol)
        center,r,a,b = _circle(left,right,tol)
        tangent_depth = min(a.Y,b.Y)
        depth = tangent_depth-max(r*.001,tol*50.)
        if min(frame.to_local_coords(cad.Vector(v)).Y for v in solid.vertices())>=depth:
            raise ValueError('Full Round needs enough material beyond both tangent points.')
        low,high = left.across(depth),right.across(depth)
        if high-low<=tol:
            raise ValueError('The tapered Full Round sides cross inside the rounding band.')
        l0,r0 = cad.Vector(low,depth,0.),cad.Vector(high,depth,0.)
        points = [l0,r0,cad.Vector(right.point.X,0.,0.),cad.Vector(left.point.X,0.,0.)]
        poly = cad.Face(cad.Wire.make_polygon(points,close=True))
        if not math.isclose(poly.area,_cross_area(points),rel_tol=5.e-8):
            raise ValueError('Could not prove the tapered sweep cross-section.')
        (first,begin),(last,end) = _ends(ends,frame)
        if min(end.station(p.X,p.Y)-begin.station(p.X,p.Y) for p in points)<=tol:
            raise ValueError('The Full Round end planes cross in the tapered strip.')
        margin = max(r,.01)
        lo = min(begin.station(p.X,p.Y) for p in points)-margin
        hi = max(end.station(p.X,p.Y) for p in points)+margin
        band = _prism_band(poly,frame,lo,hi,first,last)
        if not _covered(solid,band,band.volume):
            raise ValueError('Full Round requires intact material throughout the tapered rounding band.')
        for reference in (first,last,left.face,right.face,cap):
            witness = _face_on(band,reference,tol)
            if (len(witness)!=1 or not _covered(reference,witness[0],witness[0].area,area=True)
                    or reference.is_same(cap) and not math.isclose(witness[0].area,cap.area,rel_tol=5.e-8)):
                raise ValueError('The original cap, walls or ends do not cover the complete tapered rounding band.')
        top = center+cad.Vector(0.,r,0.)
        arc = cad.Edge.make_three_point_arc(b,top,a)
        kept = cad.Face(cad.Wire([cad.Edge.make_line(l0,r0),cad.Edge.make_line(r0,b),arc,cad.Edge.make_line(a,l0)]))
        if (not kept.is_valid or not _covered(poly,kept,kept.area,area=True)
                or not math.isclose(arc.radius,r,rel_tol=1.e-9)):
            raise ValueError('The exact tangent arc does not fit inside the tapered strip.')
        sleeve = _prism_band(kept,frame,lo,hi,first,last)
        chips = tuple(_part(band.cut(sleeve)).solids())
        width = lambda pt: end.station(pt.X,pt.Y)-begin.station(pt.X,pt.Y)
        expected = poly.area*width(poly.center(cad.CenterOf.MASS))-kept.area*width(kept.center(cad.CenterOf.MASS))
        if (len(chips)!=2 or expected<=tol**3 or not math.isclose(sum(c.volume for c in chips),expected,rel_tol=5.e-8)
                or not math.isclose(band.volume-sleeve.volume,expected,rel_tol=5.e-8)):
            raise ValueError('The tapered Full Round did not form two verified tangent cuts.')
        return Cut(band,chips,expected,isolate_input=True)
    except (RuntimeError, Standard_Failure, np.linalg.LinAlgError) as exc:
        raise ValueError('OpenCascade could not round the reviewed tapered side walls.') from exc
