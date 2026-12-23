"""Exact directed polynomial projection onto affine native spline charts."""
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
from OCP.Geom import Geom_BezierSurface,Geom_BSplineSurface,Geom_RectangularTrimmedSurface
from OCP.Standard import Standard_Failure

from UI.model.curve_spans import native_curve
from UI.model.parametric_surface_extension import _support
from UI.model.parallel_sweep_native import _convert_edge
from UI.model.surface_body import SurfaceBody

SPLINE_ISO_VECTOR_MODE='vector_iso_spline'
SPLINE_ISO_VECTOR_ARCHIVE=387
RATIONAL_SPLINE_VECTOR_MODE = 'vector_rational_spline'
RATIONAL_SPLINE_VECTOR_ARCHIVE = 418
WEIGHTED_CHART_VECTOR_MODE = 'vector_weighted_spline_chart'
WEIGHTED_CHART_VECTOR_ARCHIVE = 439
CONIC_AFFINE_VECTOR_MODE = 'vector_conic_affine_spline'
CONIC_WEIGHTED_VECTOR_MODE = 'vector_conic_weighted_spline'
CONIC_SPLINE_VECTOR_ARCHIVE = 441
CONIC_SPLINE_VECTOR_MODES = (CONIC_AFFINE_VECTOR_MODE, CONIC_WEIGHTED_VECTOR_MODE)
HOLED_AFFINE_SPLINE_MODE = 'vector_holed_affine_spline'
HOLED_WEIGHTED_SPLINE_MODE = 'vector_holed_weighted_spline'
HOLED_SPLINE_VECTOR_ARCHIVE = 443
HOLED_SPLINE_VECTOR_MODES = (HOLED_AFFINE_SPLINE_MODE, HOLED_WEIGHTED_SPLINE_MODE)
RATIONAL_REPLAY_VECTOR_MODES = (
    RATIONAL_SPLINE_VECTOR_MODE, WEIGHTED_CHART_VECTOR_MODE, *CONIC_SPLINE_VECTOR_MODES, *HOLED_SPLINE_VECTOR_MODES,
)
AFFINE_SPLINE_VECTOR_MODES = (SPLINE_ISO_VECTOR_MODE, *RATIONAL_REPLAY_VECTOR_MODES)
SPLINE_CONIC_KINDS = frozenset((cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE))
SPLINE_ISO_SPLIT='split_spline_iso_vector'
SPLINE_ISO_SPLIT_ARCHIVE=388
RATIONAL_SPLINE_SPLIT = 'split_rational_spline_vector'
RATIONAL_SPLINE_SPLIT_ARCHIVE = 419
WEIGHTED_SPLINE_SPLIT = 'split_weighted_spline_vector'
WEIGHTED_SPLINE_SPLIT_ARCHIVE = 440
CONIC_SPLINE_SPLIT = 'split_conic_spline_chart'
CONIC_SPLINE_SPLIT_ARCHIVE = 442
CONIC_SPLINE_OPENINGS_ARCHIVE = 444
CURVES_SPLINE_OPENINGS_SPLIT = 'split_curves_opened_spline_chart'
CURVES_SPLINE_OPENINGS_ARCHIVE = 445
CURVES_SPLINE_OPENINGS_CHARTS = ('affine', 'weighted')
CONIC_OPENING_SPLIT_CHARTS = ('affine_openings', 'weighted_openings')
CONIC_SPLINE_CHARTS = ('affine', 'weighted', *CONIC_OPENING_SPLIT_CHARTS)
_TARGETS=(cad.GeomType.BEZIER,cad.GeomType.BSPLINE)
_TOL=2.e-7


def spline_iso_target(face):
    return isinstance(face,cad.Face) and face.geom_type in _TARGETS


def _stations(surface,axis):
    count=getattr(surface,'Nb'+axis+'Poles')()
    degree=getattr(surface,axis+'Degree')()
    if not 1<=degree<=12 or not 2<=count<=64:
        raise ValueError('The spline control net exceeds the directed spline projection budget.')
    if isinstance(surface,Geom_BezierSurface):
        return tuple(i/degree for i in range(count))
    knot_count=getattr(surface,'Nb'+axis+'Knots')()
    knot=getattr(surface,axis+'Knot')
    multiplicity=getattr(surface,axis+'Multiplicity')
    if multiplicity(1)!=degree+1 or multiplicity(knot_count)!=degree+1:
        raise ValueError('Choose a clamped, nonperiodic native spline chart.')
    sequence=tuple(knot(i) for i in range(1,knot_count+1) for _ in range(multiplicity(i)))
    if len(sequence)!=count+degree+1:
        raise ValueError('The native spline knot sequence does not match its control net.')
    return tuple(sum(sequence[i+1:i+degree+1])/degree for i in range(count))


def _affine_chart(surface,ray):
    """Certify the complete control net transverse to the selected vector.

    Polynomial Bézier and clamped B-spline bases reproduce affine
    coordinates from the Bernstein/Greville stations. Constant weights
    permit the same certificate for the whole native tensor product.
    """
    us,vs=_stations(surface,'U'),_stations(surface,'V')
    if len(us)*len(vs)>1024:
        raise ValueError('The native spline chart exceeds the control-net budget.')
    weight=surface.Weight(1,1)
    if not math.isfinite(weight) or weight<=0.:
        raise ValueError('The spline control net has invalid rational weights.')

    def transverse(vector):
        return vector-ray*vector.dot(ray)

    origin=cad.Vector(surface.Pole(1,1).Coord())
    def offset(i,j):
        return transverse(cad.Vector(surface.Pole(i+1,j+1).Coord())-origin)
    u=offset(len(us)-1,0)/(us[-1]-us[0])
    v=offset(0,len(vs)-1)/(vs[-1]-vs[0])
    uu,vv,uv=u.dot(u),v.dot(v),u.dot(v)
    determinant=uu*vv-uv*uv
    if uu<1.e-12 or vv<1.e-12 or determinant<=uu*vv*1.e-10:
        raise ValueError('The native chart collapses along the chosen projection vector.')
    scale=max(1.,u.length*(us[-1]-us[0]),v.length*(vs[-1]-vs[0]))
    tolerance=min(_TOL,max(1.e-9,1.e-10*scale))
    for i,ui in enumerate(us):
        for j,vj in enumerate(vs):
            w=surface.Weight(i+1,j+1)
            if not math.isfinite(w) or abs(w/weight-1.)>1.e-10:
                raise ValueError('Only constant spline weights certify the affine projection chart.')
            expect=u*(ui-us[0])+v*(vj-vs[0])
            if (offset(i,j)-expect).length>tolerance:
                raise ValueError('The complete spline control net is not affine transverse to this vector.')

    def coordinates(point):
        q=transverse(point-origin)
        a,b=q.dot(u),q.dot(v)
        du=(a*vv-b*uv)/determinant
        dv=(b*uu-a*uv)/determinant
        if (q-u*du-v*dv).length>_TOL:
            raise ValueError('The source ray is not represented by the native spline chart.')
        return (du+us[0],dv+vs[0])

    return coordinates,transverse


def _diagonal_bezier(surface,first,last):
    """Exact Bernstein coefficients of the polynomial diagonal restriction."""
    from OCP.Geom import Geom_BezierCurve
    from OCP.TColgp import TColgp_Array1OfPnt

    patch=surface.Copy()
    a,b=first
    c,d=last
    patch.Segment(min(a,c),max(a,c),min(b,d),max(b,d))
    if a>c:
        patch.UReverse()
    if b>d:
        patch.VReverse()
    m,n=patch.UDegree(),patch.VDegree()
    if m+n>12:
        raise ValueError('The directed spline section exceeds the exact polynomial degree budget.')
    poles=TColgp_Array1OfPnt(1,m+n+1)
    for k in range(m+n+1):
        point=cad.Vector()
        for i in range(max(0,k-n),min(m,k)+1):
            j=k-i
            factor=math.comb(m,i)*math.comb(n,j)/math.comb(m+n,k)
            point+=cad.Vector(patch.Pole(i+1,j+1).Coord())*factor
        poles.SetValue(k+1,point.to_pnt())
    return Geom_BezierCurve(poles)


def _diagonal_curve(surface,first,last):
    from OCP.GeomConvert import GeomConvert_BSplineSurfaceToBezierSurface,GeomConvert_CompCurveToBSplineCurve
    if isinstance(surface,Geom_BezierSurface):
        return _diagonal_bezier(surface,first,last)
    u=tuple(surface.UKnot(i) for i in range(1,surface.NbUKnots()+1))
    v=tuple(surface.VKnot(i) for i in range(1,surface.NbVKnots()+1))
    converter=GeomConvert_BSplineSurfaceToBezierSurface(surface)
    if converter.NbUPatches()!=len(u)-1 or converter.NbVPatches()!=len(v)-1:
        raise ValueError('The native Bézier patch decomposition changed the spline knot grid.')
    delta=tuple(b-a for a,b in zip(first,last,strict=True))
    raw=sorted({0.,1.,*((k-first[i])/delta[i] for i,knots in enumerate((u,v))
                       for k in knots[1:-1] if 0.<(k-first[i])/delta[i]<1.)})
    cuts=[]
    for t in raw:
        # A simultaneous U/V grid crossing can differ by roundoff in the
        # two affine equations. Merge only machine-precision duplicates.
        if cuts and t-cuts[-1]<=32.*math.ulp(1.):
            continue
        cuts.append(t)
    cuts[-1]=1.
    if len(cuts)>65:
        raise ValueError('The exact directed section exceeds the native patch budget.')
    pieces=[]
    for a,b in zip(cuts[:-1],cuts[1:],strict=True):
        if b-a<=1.e-10:
            raise ValueError('The directed line crosses indistinguishable native knot stations.')
        mid=tuple(first[i]+delta[i]*(a+b)*.5 for i in range(2))
        indices=[next((j for j in range(len(knots)-1) if knots[j]<mid[i]<knots[j+1]),None)
                 for i,knots in enumerate((u,v))]
        if None in indices:
            raise ValueError('The projected line did not resolve an unambiguous native knot patch.')
        patch=converter.Patch(indices[0]+1,indices[1]+1)
        def local(t):
            return tuple(min(1.,max(0.,(first[i]+delta[i]*t-knots[j])/(knots[j+1]-knots[j])))
                         for i,(knots,j) in enumerate(zip((u,v),indices,strict=True)))
        segment=_diagonal_bezier(patch,local(a),local(b))
        for fraction in (0.,.37,1.):
            t=a+(b-a)*fraction
            expected=surface.Value(first[0]+delta[0]*t,first[1]+delta[1]*t)
            if segment.Value(fraction).Distance(expected)>_TOL:
                raise ValueError('The exact polynomial section changed its native patch support.')
        pieces.append(segment)
    joined=GeomConvert_CompCurveToBSplineCurve(pieces[0])
    for piece in pieces[1:]:
        if not joined.Add(piece,1.e-9,True,True,piece.Degree()):
            raise ValueError('The exact polynomial spline sections did not retain a continuous native curve.')
    return joined.BSplineCurve()


def rational_spline_source(edge):
    if edge.geom_type not in _TARGETS:
        return False
    curve, _, _ = native_curve(edge)
    return curve.IsRational()


def weighted_spline_target(face):
    from UI.model.weighted_spline_chart import is_weighted_spline

    return spline_iso_target(face) and is_weighted_spline(BRep_Tool.Surface_s(face.wrapped))


def project_line_to_spline_iso(edge, face, vector, *, allow_rational=False, weighted_chart=False,
                               conic_source=False, preserve_holes=False):
    """Return one finite native iso or spline restriction, never a fitted spatial curve."""
    if conic_source:
        if not isinstance(edge, cad.Edge) or edge.geom_type not in SPLINE_CONIC_KINDS or not edge.is_valid:
            raise ValueError('The directed conic recipe requires a native circular or elliptical source edge.')
        allow_rational = True
    elif (not isinstance(edge, cad.Edge) or edge.geom_type not in (cad.GeomType.LINE, *_TARGETS)
          or not edge.is_valid):
        raise ValueError('Choose a line or native source spline for exact native spline projection.')
    if allow_rational and not (weighted_chart or conic_source or preserve_holes) and edge.geom_type not in _TARGETS:
        raise ValueError('The selected directed spline recipe requires a native source spline.')
    if not spline_iso_target(face):
        raise ValueError('Choose a bounded native Bézier or B-spline face.')
    try:
        if preserve_holes:
            from UI.model.spline_projection_openings import opened_spline_support

            support, openings = opened_spline_support(face)
        else:
            support, openings = _support(SurfaceBody(face), generated=False), ()
        surface=BRep_Tool.Surface_s(face.wrapped)
        while isinstance(surface,Geom_RectangularTrimmedSurface):
            surface=surface.BasisSurface()
        ray=cad.Vector(vector)
        if not math.isfinite(ray.length) or ray.length<=_TOL:
            raise ValueError('Choose a finite nonzero projection vector.')
        ray=ray.normalized()
        if conic_source:
            curve, _first, _last = native_curve(edge)
            axis = cad.Vector(curve.Axis().Direction().Coord())
            if abs(axis.dot(ray)) < 1.e-6:
                raise ValueError('The directed conic would collapse against an edge-on projection vector.')
        if weighted_chart:
            from UI.model.weighted_spline_chart import certified_weighted_chart
            from UI.model.spline_polynomial_projection import project_polynomial_spans

            coordinates, transverse = certified_weighted_chart(surface, ray)
            return project_polynomial_spans(edge, surface, support.trim, coordinates, ray, transverse,
                                            allow_rational=True, weighted_chart=True,
                                            preserve_closure=conic_source, openings=openings)
        coordinates,transverse=_affine_chart(surface,ray)
        if edge.geom_type != cad.GeomType.LINE or openings:
            from UI.model.spline_polynomial_projection import project_polynomial_spans
            return project_polynomial_spans(edge,surface,support.trim,coordinates,ray,transverse,
                                            allow_rational=allow_rational or bool(openings),
                                            preserve_closure=conic_source, openings=openings)
        p,q=edge.position_at(0.),edge.position_at(1.)
        width=transverse(q-p)
        if width.length<=_TOL:
            raise ValueError('The source line collapses along the selected projection vector.')
        first,last=coordinates(p),coordinates(q)
        pairs=tuple(zip(first,last,strict=True))
        u0,u1,v0,v1=support.trim
        limits=((u0,u1),(v0,v1))
        fixed=[i for i,(a,b) in enumerate(pairs) if abs(a-b)<=1.e-8*max(1.,limits[i][1]-limits[i][0])]
        if len(fixed)>1:
            raise ValueError('The directed source collapses in the native parameter chart.')
        for i,(a,b) in enumerate(pairs):
            low,high=limits[i]
            if min(a,b)<low-1.e-8 or max(a,b)>high+1.e-8:
                raise ValueError('The directed curve exceeds the finite native spline trim.')
        if fixed:
            constant,=fixed
            varying=1-constant
            lo,hi=limits[constant]
            station=max(lo,min(hi,(first[constant]+last[constant])*.5))
            curve=surface.UIso(station) if constant==0 else surface.VIso(station)
            lo,hi=limits[varying]
            start=max(lo,min(hi,first[varying]))
            end=max(lo,min(hi,last[varying]))
            maker=BRepBuilderAPI_MakeEdge(curve,min(start,end),max(start,end))
            if not maker.IsDone():
                raise ValueError('Could not retain the exact native spline isocurve.')
            result=cad.Edge(maker.Edge())
            if start>end:
                result=result.reversed()
        else:
            start,end=(tuple(max(lo,min(hi,point[i])) for i,(lo,hi) in enumerate(limits)) for point in (first,last))
            curve=_diagonal_curve(surface,start,end)
            maker=BRepBuilderAPI_MakeEdge(curve)
            if not maker.IsDone():
                raise ValueError('Could not retain the exact polynomial native directed section.')
            result=cad.Edge(maker.Edge())
        # The ray displacement is affine in the source line coordinate
        # and a positive-weight rational curve of the target poles. The
        # complete control hull certifies forward-only travel across it.
        for span in _convert_edge(result):
            for pole in span.poles:
                fraction=transverse(pole-p).dot(width)/width.length**2
                displacement=pole-(p+(q-p)*fraction)
                if transverse(displacement).length>_TOL or displacement.dot(ray)<-_TOL:
                    raise ValueError('The complete native spline curve is not certified first-forward along this vector.')
        for source,target in zip((p,q),(result.position_at(0.),result.position_at(1.)),strict=True):
            if transverse(target-source).length>_TOL or (target-source).dot(ray)<-_TOL:
                raise ValueError('The native spline curve did not retain both source rays.')
        if not result.is_valid or result.length<=_TOL:
            raise ValueError('The projected native spline curve is invalid.')
        return result
    except Standard_Failure as error:
        raise ValueError('Could not construct an exact native spline projection.') from error
