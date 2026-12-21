"""Conservative exact same-domain proof for selected toroidal and spline patches."""
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

HEAL_ADVANCED_PARTITIONS = 'heal_advanced_partitions'
HEAL_ADVANCED_PARTITIONS_VERSION = 308
ADVANCED_SEAM_TYPES = {cad.GeomType.TORUS,cad.GeomType.BSPLINE,cad.GeomType.BEZIER}
_MAX_POLES = 512


def _native_same_torus(first,second,tolerance):
    a,b=(BRepAdaptor_Surface(face.wrapped,True).Torus() for face in (first,second))
    return ((cad.Vector(a.Location().Coord())-cad.Vector(b.Location().Coord())).length<=tolerance
            and cad.Vector(a.Axis().Direction().Coord()).cross(cad.Vector(b.Axis().Direction().Coord())).length<=1.e-9
            and abs(a.MajorRadius()-b.MajorRadius())<=tolerance and abs(a.MinorRadius()-b.MinorRadius())<=tolerance
            and 0.<a.MinorRadius()<a.MajorRadius()-tolerance)


def _same_spline_knots(a,b):
    if (a.NbUKnots()!=b.NbUKnots() or a.NbVKnots()!=b.NbVKnots()
            or a.IsUPeriodic()!=b.IsUPeriodic() or a.IsVPeriodic()!=b.IsVPeriodic()):
        return False
    for count,left,right,ma,mb in ((a.NbUKnots(),a.UKnot,b.UKnot,a.UMultiplicity,b.UMultiplicity),
                                  (a.NbVKnots(),a.VKnot,b.VKnot,a.VMultiplicity,b.VMultiplicity)):
        for i in range(1,count+1):
            if ma(i)!=mb(i) or not math.isclose(left(i),right(i),rel_tol=0.,abs_tol=1.e-10):
                return False
    return True


def _native_same_spline(first,second,tolerance):
    left,right=(BRepAdaptor_Surface(face.wrapped,True) for face in (first,second))
    if first.geom_type == cad.GeomType.BSPLINE:
        a,b=left.BSpline(),right.BSpline()
        if not _same_spline_knots(a,b):
            return False
    else:
        a,b=left.Bezier(),right.Bezier()
    if (a.UDegree()!=b.UDegree() or a.VDegree()!=b.VDegree() or a.NbUPoles()!=b.NbUPoles()
            or a.NbVPoles()!=b.NbVPoles() or a.IsURational()!=b.IsURational() or a.IsVRational()!=b.IsVRational()
            or a.NbUPoles()*a.NbVPoles()>_MAX_POLES):
        return False
    for i in range(1,a.NbUPoles()+1):
        for j in range(1,a.NbVPoles()+1):
            if (a.Pole(i,j).Distance(b.Pole(i,j))>tolerance or
                    not math.isclose(a.Weight(i,j),b.Weight(i,j),rel_tol=1.e-10,abs_tol=1.e-11)):
                return False
    return True


def advanced_same_domain(first,second,edge,tolerance):
    if first.geom_type not in ADVANCED_SEAM_TYPES or second.geom_type!=first.geom_type:
        return False
    same = (_native_same_torus(first,second,tolerance) if first.geom_type==cad.GeomType.TORUS
            else _native_same_spline(first,second,tolerance))
    if not same:
        return False
    # Coincident supports with reversed or near-fold normals may not be
    # joined through a seam, even when their analytic coefficients match.
    for t in (.23,.49,.77):
        point=edge.position_at(t)
        if first.normal_at(point).dot(second.normal_at(point))<1.-1.e-8:
            return False
    return True
