"""Simultaneous normal offsets of stepped, coaxial native turned solids.

Recover one exact closed meridian from full cylindrical/conical walls and
coaxial planar disks or shoulders. Rebuild and compare the original
solid before moving any supports. Intersect the shifted support lines
in native radial/axial coordinates; preserve the boundary graph, axis
and unselected shoulders rather than fitting a new lathe envelope.
"""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy

from UI.model.prismatic_face_offset import _solid_boolean
from UI.model.round_surface_support import support_of

STEPPED_ROUND_PROFILE='stepped_round_offset_profile'
STEPPED_ROUND_ARCHIVE=371
STEPPED_ROUND_REPLACEMENT='stepped_round_replacement'
STEPPED_ROUND_REPLACEMENT_ARCHIVE=372
_TOL=2.e-7


@dataclass(frozen=True)
class MeridianSegment:
    face: object
    first: np.ndarray
    last: np.ndarray
    outward: np.ndarray

    @property
    def station(self):
        return float(self.outward@self.first)

    def reversed(self):
        return MeridianSegment(self.face,self.last,self.first,self.outward)


@dataclass(frozen=True)
class Meridian:
    support: object
    segments: tuple

    def point(self,rz):
        return self.support.point(float(rz[1]))+self.support.x_axis*float(rz[0])


def _distance(a,b):
    return float(np.linalg.norm(a-b))


def _rim_data(edge,support):
    if edge.geom_type!=cad.GeomType.CIRCLE or not edge.is_closed:
        raise ValueError('A stepped round stock requires complete native circular rims.')
    station=support.station(edge.arc_center)
    if (edge.arc_center-support.point(station)).length>_TOL or edge.radius<=_TOL:
        raise ValueError('The selected round stock has noncoaxial or collapsed rims.')
    return np.array((edge.radius,station),dtype=float)


def _wall(face,reference):
    wall=support_of(face)
    if (wall.kind==cad.GeomType.SPHERE or not wall.full_wrap(face)
            or wall.axis.cross(reference.axis).length>1.e-9
            or (wall.center-reference.center).cross(reference.axis).length>_TOL):
        raise ValueError('Stepped round offset needs complete coaxial cylindrical or conical walls.')
    rims=[_rim_data(edge,reference) for edge in face.edges()
          if edge.geom_type==cad.GeomType.CIRCLE]
    if len(rims)!=2 or len(face.edges())!=3:
        raise ValueError('Each turned wall must have two complete circular ends.')
    a,b=sorted(rims,key=lambda p:p[1])
    if b[1]-a[1]<=_TOL:
        raise ValueError('A turned wall has no positive axial length.')
    for rz in (a,b):
        station=wall.station(reference.point(rz[1]))
        if abs(wall.radius(station)-rz[0])>_TOL:
            raise ValueError('A turned wall rim does not match the native support.')
    midpoint=face.position_at(.43,.51)
    z=reference.station(midpoint)
    radial=(midpoint-reference.point(z)).normalized()
    normal=face.normal_at(midpoint).normalized()
    direction=np.array((normal.dot(radial),normal.dot(reference.axis)))
    if (abs(np.linalg.norm(direction)-1.)>1.e-8
            or abs(direction@(b-a))>_TOL):
        raise ValueError('The native turned wall does not have a stable outward meridian normal.')
    return MeridianSegment(face,a,b,direction)


def _cap(face,reference):
    normal=face.normal_at().normalized()
    if abs(normal.dot(reference.axis))<1.-1.e-10:
        raise ValueError('Turned shoulders must be perpendicular to the shared axis.')
    rims=sorted((_rim_data(edge,reference) for edge in face.edges()),key=lambda p:p[0])
    if len(rims) not in (1,2) or len(face.inner_wires())!=len(rims)-1:
        raise ValueError('A turned shoulder must be a complete disk or coaxial annulus.')
    a,b=(np.array((0.,rims[0][1])),rims[0]) if len(rims)==1 else rims
    if (abs(a[1]-b[1])>_TOL or b[0]-a[0]<=_TOL
            or not math.isclose(face.area,math.pi*(b[0]**2-a[0]**2),rel_tol=1.e-8,abs_tol=_TOL)):
        raise ValueError('A turned shoulder contains unrelated cutouts or incomplete material.')
    return MeridianSegment(face,a,b,np.array((0.,normal.dot(reference.axis))))


def _order_segments(segments):
    nodes=[]
    links=[]
    for segment in segments:
        ids=[]
        for point in (segment.first,segment.last):
            matches=[i for i,p in enumerate(nodes) if _distance(point,p)<=_TOL]
            if len(matches)>1:
                raise ValueError('The turned meridian has ambiguous coincident junctions.')
            if matches:
                ids.append(matches[0])
            else:
                ids.append(len(nodes))
                nodes.append(point)
        if ids[0]==ids[1]:
            raise ValueError('The turned meridian contains a collapsed support.')
        links.append(tuple(ids))
    degree={i:sum(i in link for link in links) for i in range(len(nodes))}
    ends=[i for i in degree if degree[i]==1]
    if ends:
        if len(ends)!=2 or any(abs(nodes[i][0])>_TOL for i in ends):
            raise ValueError('The turned meridian has a non-axis opening or branching boundary.')
        a,b=(nodes[i] for i in ends)
        segments=(*segments,MeridianSegment(None,a,b,np.array((-1.,0.))))
        links.append(tuple(ends))
        degree.update((i,2) for i in ends)
    if any(n!=2 for n in degree.values()):
        raise ValueError('The turned meridian is not one closed nonbranching contour.')
    ordered=[segments[0]]
    used={0}
    first,current=links[0]
    while current!=first:
        next_ids=[i for i,link in enumerate(links) if i not in used and current in link]
        if len(next_ids)!=1:
            raise ValueError('The turned meridian has multiple or disconnected contours.')
        i=next_ids[0]
        a,b=links[i]
        ordered.append(segments[i] if a==current else segments[i].reversed())
        current=b if a==current else a
        used.add(i)
    if len(used)!=len(segments):
        raise ValueError('A turned solid with unrelated internal shells is not supported.')
    for first,last in zip(ordered,(*ordered[1:],ordered[0])):
        determinant=float(np.linalg.det(np.stack((first.outward,last.outward))))
        if abs(determinant)<=1.e-9:
            raise ValueError('Adjacent turned supports must meet at a distinct meridian corner.')
    return tuple(ordered)


def _meridian(body):
    if not isinstance(body,cad.Solid) or not body.is_valid or len(body.shells())!=1:
        raise ValueError('Choose a valid single-shell turned solid.')
    faces=tuple(body.faces())
    walls=[face for face in faces if face.geom_type in (cad.GeomType.CYLINDER,cad.GeomType.CONE)]
    if not walls or not 3<=len(faces)<=48 or any(face.geom_type not in (
                   cad.GeomType.PLANE,cad.GeomType.CYLINDER,cad.GeomType.CONE) for face in faces):
        raise ValueError('Choose a stepped round solid with only cylindrical, conical and planar shoulder faces.')
    support=support_of(walls[0])
    segments=tuple(_cap(face,support) if face.geom_type==cad.GeomType.PLANE else _wall(face,support)
                   for face in faces)
    return Meridian(support,_order_segments(segments))


def _build(meridian,points):
    if any(not np.isfinite(p).all() or p[0]<-_TOL or np.max(np.abs(p))>1.e6 for p in points):
        raise ValueError('The turned offsets would cross the axis or exceed the supported model range.')
    points=[np.array((max(0.,p[0]),p[1])) for p in points]
    wire=cad.Wire.make_polygon([meridian.point(p) for p in points],close=True)
    profile=cad.Face(wire)
    if not wire.is_valid or not profile.is_valid or profile.area<=_TOL:
        raise ValueError('The turned offsets cross or collapse the original meridian.')
    result=cad.Solid.revolve(profile,360.,cad.Axis(meridian.support.center,meridian.support.axis))
    if not result.is_valid or result.volume<=_TOL or len(result.shells())!=1:
        raise ValueError('The turned offsets did not produce one valid solid.')
    return result


def _isolate(body):
    copied=BRepBuilderAPI_Copy(body.wrapped,True,False)
    if not copied.IsDone():
        raise ValueError('Could not isolate the original turned solid.')
    return cad.Solid(copied.Shape())


def _match_profiles(expected,actual,reference):
    want=[(a,b,segment.outward) for segment,a,b in expected if segment.face is not None]
    actual_faces=[seg for seg in actual.segments if seg.face is not None]
    if len(want)!=len(actual_faces):
        raise ValueError('The rebuilt turned stock changed the native support count.')
    matched=set()
    result=[]
    for a,b,n in want:
        hits=[]
        for i,segment in enumerate(actual_faces):
            # Express the newly obtained support endpoints and normals
            # in the original shared-axis coordinates, including reversed axes.
            sense=actual.support.axis.dot(reference.axis)
            shift=reference.station(actual.support.center)
            c=np.array((segment.first[0],shift+sense*segment.first[1]))
            d=np.array((segment.last[0],shift+sense*segment.last[1]))
            normal=np.array((segment.outward[0],segment.outward[1]*sense))
            if ((max(_distance(a,c),_distance(b,d))<=_TOL or
                 max(_distance(a,d),_distance(b,c))<=_TOL) and _distance(n,normal)<=1.e-8):
                hits.append(i)
        if len(hits)!=1 or hits[0] in matched:
            raise ValueError('The rebuilt turned stock changed an authored support or material side.')
        matched.add(hits[0])
        result.append(actual_faces[hits[0]].face)
    return tuple(result)


def _proved_meridian(body):
    meridian=_meridian(body)
    segments=meridian.segments
    original=[segment.first for segment in segments]
    baseline=_build(meridian,original)
    if (not math.isclose(baseline.volume,body.volume,rel_tol=1.e-8,abs_tol=1.e-7)
            or not math.isclose(_solid_boolean(BRepAlgoAPI_Common,_isolate(body),baseline).volume,
                                body.volume,rel_tol=1.e-8,abs_tol=1.e-7)):
        raise ValueError('The original turned stock is not the complete reviewed native meridian.')
    return meridian


def offset_stepped_round_stock(body,moves):
    meridian=_proved_meridian(body)
    segments=meridian.segments
    distances=[]
    for segment in segments:
        hits=[distance for face,distance in moves if segment.face is not None and face.is_same(segment.face)]
        if len(hits)>1:
            raise ValueError('A turned support belongs to more than one offset set.')
        distances.append(hits[0] if hits else 0.)
    if sum(value!=0. for value in distances)!=len(moves):
        raise ValueError('Each turned offset needs one distinct original native face.')
    supports=[(segment.outward,segment.station+distance,None) for segment,distance in zip(segments,distances,strict=True)]
    return _rebuild_supports(meridian,supports)


def _rebuild_supports(meridian,supports):
    segments=meridian.segments
    points=[]
    for i,segment in enumerate(segments):
        previous=supports[i-1]
        selected=supports[i]
        system=np.stack((previous[0],selected[0]))
        if abs(float(np.linalg.det(system)))<=1.e-9:
            raise ValueError('Replacement would make adjacent turned supports parallel or coincident.')
        rhs=np.array((previous[1],selected[1]))
        p=np.linalg.solve(system,rhs)
        points.append(p)
    requested=[]
    finite=[]
    for i,segment in enumerate(segments):
        a,b=points[i],points[(i+1)%len(points)]
        old=segment.last-segment.first
        new=b-a
        if _distance(a,b)<=_TOL or new@old<=_TOL*np.linalg.norm(old):
            raise ValueError('An offset would reverse or collapse an original turned wall or shoulder.')
        if segment.face is not None and segment.face.geom_type in (cad.GeomType.CYLINDER,cad.GeomType.CONE):
            if min(a[0],b[0])<=_TOL:
                raise ValueError('An offset would collapse a turned wall onto the shared axis.')
        normal,_,tool=supports[i]
        requested.append((MeridianSegment(segment.face,a,b,normal),a,b))
        if segment.face is not None:
            finite.append(tool)
    result=_build(meridian,points)
    proof=_meridian(result)
    if (proof.support.axis.cross(meridian.support.axis).length>1.e-9
            or (proof.support.center-meridian.support.center).cross(meridian.support.axis).length>_TOL):
        raise ValueError('The rebuilt turned stock changed the shared axis.')
    matched=_match_profiles(requested,proof,meridian.support)
    for face,tool in zip(matched,finite,strict=True):
        if tool is not None:
            _require_finite_coverage(face,tool)
    return result


def _require_finite_coverage(face,tool):
    from UI.model.native_face_pattern import _FaceCoverage
    copy=BRepBuilderAPI_Copy(tool.wrapped,True,False)
    if not copy.IsDone() or not _FaceCoverage([cad.Face(copy.Shape())]).covers(face):
        raise ValueError('The finite replacement face does not cover the whole rebuilt turned support; enable Extend Replacement.')


def _replacement_line(segment,tool,reference,extend):
    if type(extend) is not bool:
        raise ValueError('Choose whether to use the whole replacement support.')
    is_wall=segment.face.geom_type in (cad.GeomType.CYLINDER,cad.GeomType.CONE)
    finite=tool if isinstance(tool,cad.Face) and not extend else None
    if not is_wall:
        plane=cad.Plane(tool) if isinstance(tool,cad.Face) and tool.geom_type==cad.GeomType.PLANE else tool
        if not isinstance(plane,cad.Plane) or abs(plane.z_dir.normalized().dot(reference.axis))<1.-1.e-10:
            raise ValueError('A turned shoulder replacement must be a plane perpendicular to the shared axis.')
        normal=segment.outward
        return normal,float(normal[1]*reference.station(plane.origin)),finite
    if not isinstance(tool,cad.Face) or tool.geom_type not in (cad.GeomType.CYLINDER,cad.GeomType.CONE):
        raise ValueError('Replace a turned wall with a coaxial cylinder or cone.')
    support=support_of(tool)
    if (support.axis.cross(reference.axis).length>1.e-9
            or (support.center-reference.center).cross(reference.axis).length>_TOL):
        raise ValueError('Turned wall replacement requires the original shared axis.')
    sense=support.axis.dot(reference.axis)
    slope=support.slope*sense
    base=support.radius(support.station(reference.center))
    direction=1. if segment.outward[0]>0. else -1.
    normal=direction*np.array((1.,-slope))/math.hypot(1.,slope)
    return normal,float(normal[0]*base),finite


def replace_stepped_round_stock(body,moves):
    """Replace independent complete turned walls and shoulders together."""
    meridian=_proved_meridian(body)
    supports=[]
    touched=0
    for segment in meridian.segments:
        selected=[(tool,extend) for face,tool,extend in moves
                  if segment.face is not None and face.is_same(segment.face)]
        if len(selected)>1:
            raise ValueError('A turned support belongs to more than one replacement set.')
        if selected:
            tool,extend=selected[0]
            supports.append(_replacement_line(segment,tool,meridian.support,extend))
            touched+=1
        else:
            supports.append((segment.outward,segment.station,None))
    if touched!=len(moves) or not touched:
        raise ValueError('Choose distinct complete native turned supports to replace.')
    return _rebuild_supports(meridian,supports)
