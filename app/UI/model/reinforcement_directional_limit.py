"""Directional first-contact certificate for a native nonconvex uniform prism.

Only one material interval is permitted on every ray of the selected
direction. A whole prismatic direction has that property by construction.
For any direction with a transverse component, a linear polygon's crossing order can change
only at its finitely many projected vertices; section slabs and exact
event limits jointly certify that there is no hidden earlier contact.
A complete turned meridian admits the same certificate in radius/height
coordinates when the advancing rays are parallel to its native axis.
"""
from itertools import combinations
import math

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy

from UI.model.heal_prismatic_openings import _profile

DIRECTIONAL_PRISM_STOP='exact_directional_prism_stop'
DIRECTIONAL_PRISM_STOP_ARCHIVE=403
_TOL=2.e-7


def directional_prism_used(args):
    opts=args.get('reinforcement')
    if not isinstance(opts,dict) or DIRECTIONAL_PRISM_STOP not in opts:
        return False
    if (opts[DIRECTIONAL_PRISM_STOP] is not True or args.get('to_next') is not True
            or 'target' not in opts or 'exact_round_stop' in opts or 'exact_convex_stop' in opts):
        raise ValueError('Invalid exact directional prism To Next settings.')
    return True


def _ordinates(profile,normal,direction):
    cross=normal.cross(direction).normalized()
    origin=profile.center()
    def point(p):
        displacement=p-origin
        return displacement.dot(cross),displacement.dot(direction)
    result=[]
    for edge in profile.outer_wire().edges():
        if edge.geom_type!=cad.GeomType.LINE or edge.length<=_TOL:
            raise ValueError('Cross-prism To Next requires a simple native straight-edge footprint.')
        a,b=point(edge.position_at(0.)),point(edge.position_at(1.))
        if a[0]>b[0]:
            a,b=b,a
        result.append((a,b))
    return result


def _position(a,b,station):
    return a[1]+(b[1]-a[1])*(station-a[0])/(b[0]-a[0])


def _one_interval(intervals,tolerance):
    if not intervals:
        return False
    sections=sorted((min(a,b),max(a,b)) for a,b in intervals)
    right=sections[0][1]
    for low,high in sections[1:]:
        if low>right+tolerance:
            return False
        right=max(right,high)
    return True


def _monotone_linear_section(profile,normal,direction,tol):
    if profile.inner_wires() or not profile.is_valid:
        return False
    return _one_interval_per_station(_ordinates(profile,normal,direction),tol)


def _one_interval_per_station(edges,tol):
    """Certify the finite intervals including simultaneous vertex events."""
    raw=sorted({point[0] for interval in edges for point in interval})
    snaps=[]
    for station in raw:
        if not snaps or station-snaps[-1]>tol:
            snaps.append(station)
    if not 2<=len(snaps)<=128:
        return False
    # Snap only events whose difference is below the existing native
    # geometry tolerance; reject gaps too small to distinguish robustly.
    indexed=[]
    for a,b in edges:
        ia=min(range(len(snaps)),key=lambda i:abs(snaps[i]-a[0]))
        ib=min(range(len(snaps)),key=lambda i:abs(snaps[i]-b[0]))
        indexed.append(((snaps[ia],a[1]),(snaps[ib],b[1])))
    limits=[[] for _ in snaps]
    for i,(low,high) in enumerate(zip(snaps[:-1],snaps[1:],strict=True)):
        if high-low<=tol:
            return False
        mid=(low+high)*.5
        crossing=[(a,b) for a,b in indexed if a[0]<mid<b[0]]
        if len(crossing)!=2 or abs(_position(*crossing[0],mid)-_position(*crossing[1],mid))<=tol:
            return False
        for index,event in ((i,low),(i+1,high)):
            limits[index].append(tuple(_position(a,b,event) for a,b in crossing))
    for a,b in indexed:
        if a[0]==b[0]:
            limits[snaps.index(a[0])].append((a[1],b[1]))
    return all(_one_interval(parts,tol) for parts in limits)


def certified_directional_prism(stock,direction):
    """Prove complete native prism and one target interval along each ray."""
    if (not isinstance(stock,cad.Solid) or not stock.is_valid or len(stock.shells())!=1
            or not 3<=len(stock.faces())<=64):
        return False
    vector=cad.Vector(direction)
    if not math.isfinite(vector.length) or vector.length<=_TOL:
        return False
    vector=vector.normalized()
    copied=BRepBuilderAPI_Copy(stock.wrapped,True,False)
    if not copied.IsDone() or copied.Shape().IsNull():
        return False
    body=cad.Solid(copied.Shape())
    faces=tuple(body.faces())
    caps=[i for i,f in enumerate(faces) if f.geom_type==cad.GeomType.PLANE]
    if not 2<=len(caps)<=24:
        return False
    tolerance=max(_TOL,body.bounding_box().size.length*1.e-9)
    for i,j in combinations(caps,2):
        aligned=abs(vector.dot(faces[i].normal_at()))
        try:
            candidate=_profile(body,faces,i,j,tolerance) or _profile(body,faces,j,i,tolerance)
            if candidate is None:
                continue
            lateral=vector-candidate.normal*vector.dot(candidate.normal)
            if aligned>=1.-1.e-9 or _monotone_linear_section(candidate.caps[0],candidate.normal,lateral.normalized(),tolerance):
                # The transverse polygon interval and independent height
                # slab interval are each connected, so their intersection
                # on the inclined advancing ray is connected as well.
                return True
        except (ValueError,RuntimeError):
            continue
    return False


def certified_directional_turned(stock,direction):
    """Review every axial interval of a complete stepped turned meridian."""
    from UI.model.stepped_round_offsets import _proved_meridian

    if not isinstance(stock,cad.Solid) or not stock.is_valid:
        return False
    axis=cad.Vector(direction)
    if not math.isfinite(axis.length) or axis.length<=_TOL:
        return False
    try:
        meridian=_proved_meridian(stock)
        if axis.normalized().cross(meridian.support.axis).length>1.e-9:
            return False
        edges=[]
        for segment in meridian.segments:
            a,b=tuple(segment.first),tuple(segment.last)
            if a[0]>b[0]:
                a,b=b,a
            edges.append((a,b))
        return _one_interval_per_station(edges,meridian.support.tolerance)
    except (ValueError,RuntimeError):
        return False


def certified_directional_stock(stock,direction):
    return certified_directional_prism(stock,direction) or certified_directional_turned(stock,direction)
