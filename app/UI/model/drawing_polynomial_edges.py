"""Finite exact vector pieces for polynomial drawing edges from HLR."""

import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.GeomConvert import GeomConvert_BSplineCurveToBezierCurve
from OCP.Standard import Standard_Failure

POLYNOMIAL_KINDS=(cad.GeomType.BSPLINE,cad.GeomType.BEZIER)
MAX_BEZIER_PIECES=256


def _curve_poles(curve):
    poles=tuple(tuple(curve.Pole(i).Coord()) for i in range(1,curve.NbPoles()+1))
    if (curve.IsRational() or len(poles) not in (2,3,4)
            or any(not all(math.isfinite(value) for value in p) or abs(p[2])>1.e-6 for p in poles)):
        raise ValueError('Vector drawings support only planar nonrational polynomial edges up to degree three.')
    return poles


def polynomial_drawing_pieces(edge):
    """Return bounded native Bézier spans over exactly the visible edge range."""
    if edge.geom_type not in POLYNOMIAL_KINDS:
        raise ValueError('Select a polynomial drawing edge.')
    try:
        use=BRepAdaptor_Curve(edge.wrapped)
        if use.IsRational() or not 1<=use.Degree()<=3 or use.NbPoles()>4*MAX_BEZIER_PIECES:
            raise ValueError('This drawing curve exceeds the exact polynomial export limits.')
        first,last=use.FirstParameter(),use.LastParameter()
        if not (math.isfinite(first) and math.isfinite(last) and first<last):
            raise ValueError('The drawing edge has an invalid parameter interval.')
        endpoints=(tuple(use.Value(first).Coord()),tuple(use.Value(last).Coord()))
        # OCCT's adaptor can return the shared curve handle for an identity
        # placement. Trimming that handle would mutate the original drawing.
        if edge.geom_type==cad.GeomType.BEZIER:
            curve=use.Bezier().Copy()
            curve.Segment(first,last)
            result=(_curve_poles(curve),)
        else:
            curve=use.BSpline().Copy()
            bridge=GeomConvert_BSplineCurveToBezierCurve(curve,first,last,1.e-9)
            if not 1<=bridge.NbArcs()<=MAX_BEZIER_PIECES:
                raise ValueError('The projected curve has too many exact vector spans.')
            result=tuple(_curve_poles(bridge.Arc(i)) for i in range(1,bridge.NbArcs()+1))
        if (math.dist(result[0][0],endpoints[0])>1.e-6
                or math.dist(result[-1][-1],endpoints[1])>1.e-6
                or any(math.dist(a[-1],b[0])>1.e-7 for a,b in zip(result,result[1:]))):
            raise ValueError('Could not verify the exact endpoints of the drawing curve.')
        return result
    except (RuntimeError,Standard_Failure) as exc:
        raise ValueError('Could not convert the finite drawing edge to exact vector spans.') from exc


def straight_polynomial_ends(edge):
    """Native degree-one HLR spans are one line only if every control is collinear."""
    try:
        pieces=polynomial_drawing_pieces(edge)
    except ValueError:
        return None
    if any(len(part)!=2 for part in pieces):
        return None
    a,b=pieces[0][0],pieces[-1][-1]
    dx,dy=b[0]-a[0],b[1]-a[1]
    span=math.hypot(dx,dy)
    if span<=1.e-6:
        return None
    u,v=dx/span,dy/span
    for part in pieces:
        for x,y,_ in part:
            x,y=x-a[0],y-a[1]
            if abs(u*y-v*x)>1.e-7 or not -1.e-7<=u*x+v*y<=span+1.e-7:
                return None
    return (a,b)
