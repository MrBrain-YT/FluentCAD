"""Finite exact intersection on two registered native polynomial spline charts."""
from dataclasses import dataclass
import itertools
import math

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepTools import BRepTools
from OCP.Geom import Geom_BezierSurface, Geom_BSplineSurface, Geom_RectangularTrimmedSurface
from OCP.GeomConvert import GeomConvert_BSplineSurfaceToBezierSurface, GeomConvert_CompCurveToBSplineCurve
from OCP.TColStd import TColStd_Array1OfReal

from UI.model.bernstein_section_clipping import _stations, _unique, restrict_controls
from UI.model.curve_spans import make_curve_edge, native_curve
from UI.model.parallel_sweep_native import BezierSpan
from UI.model.spline_iso_vector import _affine_chart, _stations as _native_stations
from UI.model.spline_polynomial_projection import _basis, _homogeneous_basis, _powers, _product
from UI.model.sweep_curved_rail import _casteljau
from UI.model.weighted_spline_chart import _net, certified_weighted_chart, is_weighted_spline


EXACT_SPLINE_SPLINE_SECTION = 'intersection_exact_spline_spline'
EXACT_SPLINE_SPLINE_SECTION_ARCHIVE = 518
EXACT_SPLINE_SPLINE_V_SECTION = 'intersection_exact_spline_spline_v'
EXACT_SPLINE_SPLINE_V_ARCHIVE = 539
EXACT_SPLINE_SPLINE_U_SEAM = 'intersection_exact_spline_spline_u_seam'
EXACT_SPLINE_SPLINE_V_SEAM = 'intersection_exact_spline_spline_v_seam'
EXACT_SPLINE_SPLINE_SEAM_ARCHIVE = 540
EXACT_SPLINE_SPLINE_MIXED = 'intersection_exact_spline_spline_mixed'
EXACT_SPLINE_SPLINE_MIXED_ARCHIVE = 541
EXACT_WEIGHTED_SPLINE_SPLINE_U = 'intersection_exact_weighted_spline_spline_u'
EXACT_WEIGHTED_SPLINE_SPLINE_V = 'intersection_exact_weighted_spline_spline_v'
EXACT_WEIGHTED_SPLINE_SPLINE_ARCHIVE = 542
WEIGHTED_SPLINE_SPLINE_MODES = (EXACT_WEIGHTED_SPLINE_SPLINE_U, EXACT_WEIGHTED_SPLINE_SPLINE_V)
EXACT_DISTINCT_WEIGHT_SPLINE_U = 'intersection_exact_distinct_weight_spline_u'
EXACT_DISTINCT_WEIGHT_SPLINE_V = 'intersection_exact_distinct_weight_spline_v'
EXACT_DISTINCT_WEIGHT_SPLINE_ARCHIVE = 753
DISTINCT_WEIGHT_SPLINE_MODES = (EXACT_DISTINCT_WEIGHT_SPLINE_U, EXACT_DISTINCT_WEIGHT_SPLINE_V)
MIXED_WEIGHT_SPLINE_U_SOURCE = 'intersection_exact_mixed_weight_spline_u_source'
MIXED_WEIGHT_SPLINE_V_SOURCE = 'intersection_exact_mixed_weight_spline_v_source'
MIXED_WEIGHT_SPLINE_U_TARGET = 'intersection_exact_mixed_weight_spline_u_target'
MIXED_WEIGHT_SPLINE_V_TARGET = 'intersection_exact_mixed_weight_spline_v_target'
MIXED_WEIGHT_SPLINE_ARCHIVE = 754
MIXED_WEIGHT_SPLINE_RECIPES = {
    MIXED_WEIGHT_SPLINE_U_SOURCE: ('u','source'),
    MIXED_WEIGHT_SPLINE_V_SOURCE: ('v','source'),
    MIXED_WEIGHT_SPLINE_U_TARGET: ('u','target'),
    MIXED_WEIGHT_SPLINE_V_TARGET: ('v','target'),
}
MIXED_WEIGHT_SPLINE_MODES = tuple(MIXED_WEIGHT_SPLINE_RECIPES)
WEIGHTED_SPLINE_AXIS_SWITCH = 'intersection_exact_weighted_spline_axis_switch'
WEIGHTED_SPLINE_AXIS_SWITCH_ARCHIVE = 755
WEIGHTED_SPLINE_U_SEAM = 'intersection_exact_weighted_spline_u_seam'
WEIGHTED_SPLINE_V_SEAM = 'intersection_exact_weighted_spline_v_seam'
WEIGHTED_SPLINE_SEAM_ARCHIVE = 756
WEIGHTED_SPLINE_SEAM_MODES = (WEIGHTED_SPLINE_U_SEAM, WEIGHTED_SPLINE_V_SEAM)
SPLINE_SPLINE_SEAM_MODES = (EXACT_SPLINE_SPLINE_U_SEAM, EXACT_SPLINE_SPLINE_V_SEAM)
SPLINE_SPLINE_SECTION_MODES = (EXACT_SPLINE_SPLINE_SECTION, EXACT_SPLINE_SPLINE_V_SECTION,
                             *SPLINE_SPLINE_SEAM_MODES, EXACT_SPLINE_SPLINE_MIXED,
                             *WEIGHTED_SPLINE_SPLINE_MODES, *DISTINCT_WEIGHT_SPLINE_MODES,
                             *MIXED_WEIGHT_SPLINE_MODES, WEIGHTED_SPLINE_AXIS_SWITCH, *WEIGHTED_SPLINE_SEAM_MODES)



class SplineSectionAxisError(ValueError):
    """The selected transverse chart parameter has no globally affine difference."""


class SplineSectionSeamError(ValueError):
    """An intersection coincides with a native tile side and requires paired verification."""


_TOL = 1.e-7


@dataclass(frozen=True)
class _Chart:
    surface: object
    first: cad.Vector
    u: cad.Vector
    v: cad.Vector
    trim: tuple
    domain: tuple
    outer_chamfer: tuple = ()


def _native_surface(face):
    if (not isinstance(face,cad.Face) or not face.is_valid
            or face.geom_type not in (cad.GeomType.BEZIER,cad.GeomType.BSPLINE)):
        raise ValueError('Choose two finite native polynomial spline faces.')
    native=BRep_Tool.Surface_s(face.wrapped)
    while isinstance(native,Geom_RectangularTrimmedSurface):
        native=native.BasisSurface()
    if (not isinstance(native,(Geom_BezierSurface,Geom_BSplineSurface))
            or native.IsUPeriodic() or native.IsVPeriodic()
            or not 1<=native.UDegree()<=5 or not 1<=native.VDegree()<=5):
        raise ValueError('The exact spline intersection needs a clamped polynomial chart of degree one through five.')
    return native


def _normalized_cut(surface,trim):
    bounded=surface.Copy()
    if isinstance(bounded,Geom_BezierSurface):
        if trim!=(0.,1.,0.,1.):
            bounded.Segment(*trim)
        return bounded
    if tuple(bounded.Bounds())!=trim:
        bounded.Segment(*trim)
    for axis in ('U','V'):
        get=getattr(bounded,axis+'Knot')
        size=getattr(bounded,'Nb'+axis+'Knots')()
        first,last=get(1),get(size)
        if last-first<=1.e-10:
            raise ValueError('The exact spline intersection contains a degenerate native knot range.')
        knots=TColStd_Array1OfReal(1,size)
        for i in range(1,size+1):
            knots.SetValue(i,(get(i)-first)/(last-first))
        getattr(bounded,'Set'+axis+'Knots')(knots)
    return bounded


def _chart(face, normal, weighted=False, *, allow_outer_chamfer=False):
    native=_native_surface(face)
    certify = certified_weighted_chart if weighted else _affine_chart
    _coordinates,transverse=certify(native,normal)
    u0,u1,v0,v1=BRepTools.UVBounds_s(face.wrapped)
    if not all(map(math.isfinite,(u0,u1,v0,v1))) or min(u1-u0,v1-v0)<=1.e-8:
        raise ValueError('The exact spline intersection needs a nondegenerate finite chart.')
    # An unholed native face is not necessarily a rectangle. Its actual
    # wire may be triangular or oblique; validate all complete UV sides.
    boundaries=[]
    adaptors=[]
    trims=(u0,u1,v0,v1)
    edges=tuple(face.outer_wire().edges())
    chamfer=()
    for edge in edges:
        curve=BRep_Tool.CurveOnSurface_s(edge.wrapped,face.wrapped,0.,0.)
        if curve is None or not edge.is_valid:
            raise ValueError('The exact spline face needs a verified rectangular native trim.')
        from OCP.BRepAdaptor import BRepAdaptor_Curve2d

        row=BRepAdaptor_Curve2d(edge.wrapped,face.wrapped)
        if row.GetType().name!='GeomAbs_Line':
            raise ValueError('The exact spline face needs straight rectangular UV boundaries.')
        adaptors.append(row)
        if allow_outer_chamfer and len(edges)==5:
            continue
        a,b=(row.Value(t).Coord() for t in (row.FirstParameter(),row.LastParameter()))
        matches=[i for i,(axis,bound) in enumerate(((0,u0),(0,u1),(1,v0),(1,v1)))
                 if abs(a[axis]-bound)<=_TOL and abs(b[axis]-bound)<=_TOL]
        if len(matches)!=1:
            raise ValueError('The exact spline face needs a verified rectangular native trim.')
        side=matches[0]
        axis=1-side//2
        expected=(v0,v1) if axis else (u0,u1)
        if any(abs(x-y)>_TOL for x,y in zip(sorted((a[axis],b[axis])),expected,strict=True)):
            raise ValueError('The exact spline face needs four complete native rectangular UV sides.')
        boundaries.append(side)
    if allow_outer_chamfer and len(adaptors)==5:
        from UI.model.spline_section_outer_chamfer import reviewed_chamfer

        chamfer=reviewed_chamfer(adaptors,trims,_TOL)
    elif sorted(boundaries)!=[0,1,2,3]:
        raise ValueError('The exact spline face needs four complete native rectangular UV sides.')
    bounded=_normalized_cut(native,trims)
    origin=cad.Vector(bounded.Value(0.,0.).Coord())
    u=transverse(cad.Vector(bounded.Value(1.,0.).Coord())-origin)
    v=transverse(cad.Vector(bounded.Value(0.,1.).Coord())-origin)
    return _Chart(bounded,transverse(origin),u,v,trims,tuple(native.Bounds()),chamfer)


def _aligned_overlapping_charts(first,second):
    # Register directions under the eight exact parameter orientations.
    # Unlike a world bounding-box overlap, this remains exact on oblique
    # parallelogram charts with nonorthogonal independent U and V.
    matches=[]
    uu,vv,uv=first.u.dot(first.u),first.v.dot(first.v),first.u.dot(first.v)
    determinant=uu*vv-uv*uv
    for swap,ru,rv in itertools.product((False,True),repeat=3):
        x,y=(second.v,second.u) if swap else (second.u,second.v)
        origin=second.first+(x if ru else cad.Vector())+(y if rv else cad.Vector())
        x,y=(-x if ru else x),(-y if rv else y)
        sx,sy=x.dot(first.u)/uu,y.dot(first.v)/vv
        if sx<=_TOL or sy<=_TOL:
            continue
        if max((x-first.u*sx).length,(y-first.v*sy).length)>_TOL:
            continue
        delta=origin-first.first
        du,dv=delta.dot(first.u),delta.dot(first.v)
        off_u,off_v=(du*vv-dv*uv)/determinant,(dv*uu-du*uv)/determinant
        if (delta-first.u*off_u-first.v*off_v).length<=_TOL:
            matches.append(((swap,ru,rv),(off_u,off_v),(sx,sy)))
    if len(matches)!=1:
        raise ValueError('The two exact spline-face charts must register over parallel native directions.')
    alignment,offset,scales=matches[0]
    bounds_a,bounds_b=[],[]
    for shift,scale in zip(offset,scales,strict=True):
        low,high=max(0.,shift),min(1.,shift+scale)
        if high-low<=1.e-8:
            raise ValueError('The registered spline charts have no finite overlapping rectangle.')
        bounds_a.extend((low,high))
        bounds_b.extend((max(0.,(low-shift)/scale),min(1.,(high-shift)/scale)))
    a,b=first.surface.Copy(),second.surface.Copy()
    swap,ru,rv=alignment
    if swap:
        b.ExchangeUV()
    if ru:
        b.UReverse()
    if rv:
        b.VReverse()
    a,b=_normalized_cut(a,tuple(bounds_a)),_normalized_cut(b,tuple(bounds_b))
    return a,b,alignment,tuple(bounds_a),tuple(bounds_b)


def _axis_breaks(surface, axis):
    if isinstance(surface,Geom_BezierSurface):
        return (0.,1.)
    count=getattr(surface,'Nb'+axis+'Knots')()
    get=getattr(surface,axis+'Knot')
    if not 2<=count<=33:
        raise ValueError('The exact spline intersection exceeds the native knot budget.')
    return tuple(get(i) for i in range(1,count+1))


def _grid(a,b):
    axes=[]
    for axis in ('U','V'):
        breaks=_unique((*_axis_breaks(a,axis),*_axis_breaks(b,axis)))
        if breaks[0]!=0. or breaks[-1]!=1. or any(q-p<=1.e-8 for p,q in zip(breaks,breaks[1:])):
            raise ValueError('The exact spline intersection contains ambiguous shared knot stations.')
        axes.append(tuple(zip(breaks[:-1],breaks[1:],strict=True)))
    if len(axes[0])*len(axes[1])>96:
        raise ValueError('The combined spline section chart exceeds the native tile budget.')
    return tuple((*u,*v) for u,v in itertools.product(*axes))


def _bezier_cell(surface,bounds):
    cell=_normalized_cut(surface,bounds)
    if isinstance(cell,Geom_BezierSurface):
        return cell
    converter=GeomConvert_BSplineSurfaceToBezierSurface(cell)
    if converter.NbUPatches()!=1 or converter.NbVPatches()!=1:
        raise ValueError('Could not certify one exact native Bézier tile inside the shared knot grid.')
    return converter.Patch(1,1)


def _subinterval(region,cell):
    a,b,c,d=region
    u0,u1,v0,v1=cell
    return (a+u0*(b-a),a+u1*(b-a),c+v0*(d-c),c+v1*(d-c))


def _original_overlap(trim, normalized, alignment):
    """Convert the overlap rect into the face's original UV coordinates."""
    a,b,c,d=normalized
    swap,ru,rv=alignment
    if ru:
        a,b=1.-b,1.-a
    if rv:
        c,d=1.-d,1.-c
    if swap:
        a,b,c,d=c,d,a,b
    u0,u1,v0,v1=trim
    return (u0+a*(u1-u0),u0+b*(u1-u0),v0+c*(v1-v0),v0+d*(v1-v0))


def _elevated_height(surface, normal, origin, m, n):
    grid=[]
    for i in range(1,surface.NbUPoles()+1):
        row=tuple((cad.Vector(surface.Pole(i,j).Coord())-origin).dot(normal)
                  for j in range(1,surface.NbVPoles()+1))
        grid.append(_product(row,(1.,)*(1+n-surface.VDegree())))
    cols=[_product(column,(1.,)*(1+m-surface.UDegree())) for column in zip(*grid,strict=True)]
    return np.array(tuple(zip(*cols,strict=True)))


def _coefficients(a,b,normal,weighted=False,distinct_weights=False):
    distinct_tile = False
    if weighted:
        from UI.model.weighted_spline_pair_section import common_weight_height_difference, distinct_weight_height_difference

        if distinct_weights:
            delta,distinct_tile = distinct_weight_height_difference(a,b,normal)
        else:
            delta = common_weight_height_difference(a,b,normal)
        m = delta.shape[0]-1
    else:
        m,n=max(a.UDegree(),b.UDegree()),max(a.VDegree(),b.VDegree())
        origin=cad.Vector(a.Pole(1,1).Coord())
        delta=_elevated_height(a,normal,origin,m,n)-_elevated_height(b,normal,origin,m,n)
    numerator=-delta[0]
    denominator=delta[-1]-delta[0]
    tolerance = min(_TOL, max(map(abs,denominator))*2.e-9) if distinct_weights else _TOL
    if np.max(np.abs(delta-(delta[0]+np.linspace(0.,1.,m+1)[:,None]*denominator)))>tolerance:
        raise SplineSectionAxisError('The two native spline surfaces are not affine-different in their shared transverse station.')
    if max(map(abs,denominator))<=_TOL:
        raise SplineSectionAxisError('The two spline sheets must cross transversely, not coincide in the chart.')
    return np.column_stack((numerator,denominator)),distinct_tile


def _windows(data):
    numerator,denominator=data.T
    margins=(numerator,denominator-numerator,denominator)
    if any(max(map(abs,row))<=_TOL for row in margins[:2]):
        raise SplineSectionSeamError('The exact spline intersection coincides with a finite native spline tile boundary.')
    events=_unique((0.,1.,*(r for values in margins for r in _stations(values))))
    for t in events:
        u,w=_casteljau(data,t)
        if abs(w)<=_TOL and abs(u)<=_TOL:
            raise ValueError('The exact spline intersection is ambiguous at a shared zero or tangent station.')
    result=[]
    for a,b in zip(events,events[1:]):
        p,w=_casteljau(data,(a+b)*.5)
        if abs(w)>_TOL and _TOL<p/w<1.-_TOL:
            # Merge across a touch at the rectangle boundary, not a gap.
            if result and abs(result[-1][1]-a)<=1.e-11:
                result[-1]=(result[-1][0],b)
            else:
                result.append((a,b))
    return tuple(result)


def _native_section(surface, data, a, b):
    nu,w=restrict_controls(data,a,b).T
    if w[0]<0.:
        nu,w=-nu,-w
    maximum=max(w)
    if not math.isfinite(maximum) or min(w)<=max(1.e-12,maximum*1.e-8):
        raise ValueError('The exact spline intersection does not have positive rational weights on this interval.')
    m,n=surface.UDegree(),surface.VDegree()
    degree=(len(w)-1)*m+n
    if degree>32:
        raise ValueError('The exact spline intersection exceeds the native rational degree budget.')
    world_origin=cad.Vector(surface.Pole(1,1).Coord())
    ubase=_homogeneous_basis(tuple(nu),tuple(w),m)
    vbase=_basis((a,b),n)
    weights=_net(surface) if is_weighted_spline(surface) else None
    denom=([0.]*(degree+1) if weights else
           _product(_powers(tuple(w),m)[m],(1.,)*(n+1)))
    native=[cad.Vector() for _ in denom]
    for i,ui in enumerate(ubase,1):
        for j,vj in enumerate(vbase,1):
            offset=cad.Vector(surface.Pole(i,j).Coord())-world_origin
            for k,coefficient in enumerate(_product(ui,vj)):
                if weights:
                    coefficient *= weights[i-1][j-1]
                    denom[k] += coefficient
                native[k]+=offset*coefficient
    weight=max(denom)
    if not math.isfinite(weight) or min(denom)<=max(1.e-12,weight*1.e-8):
        raise ValueError('The exact spline intersection does not have positive rational weights on this interval.')
    return BezierSpan(tuple(world_origin+p/wt for p,wt in zip(native,denom,strict=True)),
                      tuple(wt/weight for wt in denom)).edge()


def _conditioned_sections(chart, data, a, b, depth=0):
    try:
        return (_native_section(chart,data,a,b),)
    except ValueError as exc:
        if 'positive rational weights' not in str(exc) or depth>=9:
            raise
        mid=(a+b)*.5
        return _conditioned_sections(chart,data,a,mid,depth+1)+_conditioned_sections(chart,data,mid,b,depth+1)


def _join(edges):
    if len(edges)==1:
        return edges[0]
    convert=GeomConvert_CompCurveToBSplineCurve(native_curve(edges[0])[0])
    for edge in edges[1:]:
        if not convert.Add(native_curve(edge)[0],_TOL,True,True,1):
            raise ValueError('Could not retain all exact native spline intersection spans.')
    return make_curve_edge(convert.BSplineCurve())


def intrinsic_spline_height(first, second):
    """Infer a reproducible height direction from nonlinear control differences."""
    residuals=[]
    for face in (first,second):
        native=_native_surface(face)
        count_u,count_v=native.NbUPoles(),native.NbVPoles()
        if count_u*count_v>1024:
            raise ValueError('The native spline intersection exceeds the control-net budget.')
        grid=np.array([[native.Pole(i,j).Coord() for j in range(1,count_v+1)] for i in range(1,count_u+1)])
        grid-=grid[0,0].copy()
        us,vs=map(np.asarray,(_native_stations(native,'U'),_native_stations(native,'V')))
        u=(us-us[0])/(us[-1]-us[0])
        v=(vs-vs[0])/(vs[-1]-vs[0])
        affine=u[:,None,None]*grid[-1,0]+v[None,:,None]*grid[0,-1]
        residuals.extend(tuple(row) for row in (grid-affine).reshape(-1,3))
    strongest=max(residuals,key=lambda row:sum(x*x for x in row))
    height=cad.Vector(*strongest)
    if not math.isfinite(height.length) or height.length<=_TOL:
        raise ValueError('The two spline surfaces need a nonplanar affine height chart.')
    direction=height.normalized()
    if any((cad.Vector(*row)-direction*cad.Vector(*row).dot(direction)).length>_TOL for row in residuals):
        raise ValueError('The native spline surfaces do not share one affine height direction.')
    return direction


def _join_tile_branches(edges):
    first=[edge.position_at(0.) for edge in edges]
    last=[edge.position_at(1.) for edge in edges]
    next_,previous={},{}
    for i,end in enumerate(last):
        matches=[j for j,start in enumerate(first) if i!=j and (end-start).length<=_TOL]
        if len(matches)>1 or (matches and matches[0] in previous):
            raise ValueError('More than one exact section branch meets at a native tile junction.')
        if matches:
            j=matches[0]
            next_[i]=j
            previous[j]=i
    result=[]
    visited=set()
    for start in range(len(edges)):
        if start in previous:
            continue
        row=[]
        index=start
        while index is not None:
            if index in visited:
                raise ValueError('The native section tile branches contain an ambiguous cycle.')
            visited.add(index)
            row.append(edges[index])
            index=next_.get(index)
        joined=_join(row)
        if (not joined.is_valid or not math.isclose(joined.length,sum(edge.length for edge in row),
                                                    rel_tol=2.e-7,abs_tol=_TOL)):
            raise ValueError('Could not retain all exact spline intersection tile lengths.')
        result.append(joined)
    if len(visited)!=len(edges):
        raise ValueError('The native section tile junctions are not one-to-one.')
    return tuple(result)


@dataclass(frozen=True)
class _SectionTile:
    bounds: tuple
    first: object
    second: object
    coefficients: object
    native_charts: tuple
    distinct_weights: bool = False

    @property
    def seam(self):
        numerator, denominator = self.coefficients.T
        sides = tuple(side for side, margin in enumerate((numerator, denominator - numerator))
                      if max(map(abs, margin)) <= _TOL)
        if len(sides) > 1:
            raise ValueError('The native spline tile has no distinguishable transverse seam.')
        return sides[0] if sides else None


def _seam_controls(surface, side, degree):
    index = 1 if side == 0 else surface.NbUPoles()
    points = [surface.Pole(index, i).Coord() for i in range(1, surface.NbVPoles() + 1)]
    elevate = (1.,) * (1 + degree - surface.VDegree())
    return np.array(tuple(zip(*(_product(axis, elevate) for axis in zip(*points, strict=True)), strict=True)))


def _weighted_seam_controls(surface,side,degree,origin):
    index=1 if side==0 else surface.NbUPoles()
    weights=_net(surface)[index-1]
    homogeneous=[tuple((cad.Vector(surface.Pole(index,j).Coord())-origin)*weight)+(weight,)
                 for j,weight in enumerate(weights,1)]
    elevate=(1.,)*(1+degree-surface.VDegree())
    poles=np.asarray(tuple(zip(*(_product(axis,elevate) for axis in zip(*homogeneous,strict=True)),strict=True)))
    return poles/float(poles[:,3].max())


def _same_weighted_seam(owners,degree):
    first,side=owners[0]
    index=1 if side==0 else first.NbUPoles()
    origin=cad.Vector(first.Pole(index,1).Coord())
    reference=_weighted_seam_controls(first,side,degree,origin)
    for surface,side in owners[1:]:
        candidate=_weighted_seam_controls(surface,side,degree,origin)
        if not (np.all(np.isfinite(candidate)) and np.all(np.isfinite(reference))):
            return False
        minimum=np.minimum(reference[:,3],candidate[:,3])
        if (np.max(np.abs(reference[:,3]-candidate[:,3])/minimum)>2.e-10
                or np.max(np.linalg.norm(reference[:,:3]-candidate[:,:3],axis=1)/minimum)>_TOL):
            return False
    return True


def _one_native_seam(first, last, *, weighted=False):
    low, high = first.first, last.first
    surfaces = (low, high, first.second, last.second)
    degree = max(surface.VDegree() for surface in surfaces)
    if weighted:
        return _same_weighted_seam(tuple(zip(surfaces,(1,0,1,0),strict=True)),degree)
    rows = (_seam_controls(low, 1, degree), _seam_controls(high, 0, degree),
            _seam_controls(first.second, 1, degree), _seam_controls(last.second, 0, degree))
    # Control equality proves the complete shared locus, including its
    # orientation in the longitudinal parameter. No sampled join.
    return all(np.max(np.linalg.norm(row - rows[0], axis=1)) <= _TOL for row in rows[1:])


def _seam_owners(tiles, *, weighted=False):
    pairs = {}
    for index, tile in enumerate(tiles):
        side = tile.seam
        if side is None:
            continue
        lo, hi, start, end = tile.bounds
        key = (lo if side == 0 else hi), start, end
        slots = pairs.setdefault(key, {})
        if side in slots:
            raise ValueError('The spline section has more than one owner on a native tile seam.')
        slots[side] = index
    if not pairs:
        raise ValueError('The saved spline section no longer follows a native internal tile seam.')
    owners = set()
    for slots in pairs.values():
        if set(slots) != {0, 1}:
            raise ValueError('A coincident curve must have two adjacent tiles, not an outer trim boundary.')
        left, right = tiles[slots[1]], tiles[slots[0]]
        slope = np.concatenate((left.coefficients[:, 1], right.coefficients[:, 1]))
        if not (np.all(slope > _TOL) or np.all(slope < -_TOL)):
            raise ValueError('The two spline sheets touch or fold at their native tile seam.')
        if not _one_native_seam(left, right,weighted=weighted):
            raise ValueError('Adjacent native tiles disagree on their shared exact spline seam.')
        owners.add(slots[1])
    return owners


def _bounded_iso_seam(surface, side, lo, hi):
    # The curve object itself must be bounded, not just its edge. The exact
    # native concatenator consumes the Bezier supports of adjacent pieces.
    curve = surface.UIso(float(side))
    if lo > 0. or hi < 1.:
        curve.Segment(lo, hi)
    return make_curve_edge(curve)


def _make_section_tile(cell, a_surface, b_surface, chart, other, first, second,
                       a_bounds, b_bounds, alignment, normal, exchange, weighted=False, distinct_weights=False):
    aa, bb = _bezier_cell(a_surface, cell), _bezier_cell(b_surface, cell)
    if exchange:
        aa.ExchangeUV()
        bb.ExchangeUV()
    coefficients,distinct_tile = _coefficients(aa, bb, normal, weighted, distinct_weights)
    identity = (False, False, False)
    swap, reverse_u, reverse_v = alignment
    first_uv = (True, False, False) if exchange else identity
    second_uv = (not swap, reverse_v, reverse_u) if exchange else alignment
    native_charts = (
        (first, _original_overlap(chart.trim, _subinterval(a_bounds, cell), identity),
         chart.trim, chart.domain, first_uv, chart.outer_chamfer),
        (second, _original_overlap(other.trim, _subinterval(b_bounds, cell), alignment),
         other.trim, other.domain, second_uv, other.outer_chamfer),
    )
    bounds = (*cell[2:], *cell[:2]) if exchange else cell
    return _SectionTile(bounds, aa, bb, coefficients, native_charts, distinct_tile)


def _oriented_section(section, first, second):
    signs = []
    for t in (.15, .45, .8):
        point = section.position_at(t)
        orientation = first.normal_at(point).cross(second.normal_at(point)).dot(section.tangent_at(t))
        if abs(orientation) <= 1.e-7:
            raise ValueError('The native spline intersection is tangent instead of transverse.')
        signs.append(orientation > 0.)
    if len(set(signs)) != 1:
        raise ValueError('The native spline intersection reverses its signed orientation.')
    return section if signs[0] else section.reversed(), not signs[0]


def exact_spline_spline_sections(first, second, normal=None, *, transverse_axis='u', allow_internal_seams=False,
                                 weighted=False, distinct_weights=False, mixed_weighted_side=None,
                                 weighted_axis_switch=False, with_axis_routes=False, weighted_seam=False,
                                 allow_bounded_openings=True, outer_chamfer=False):
    """Return all disjoint finite rational branches without a sampled BRep section."""
    if not isinstance(first,cad.Face) or not isinstance(second,cad.Face) or first.is_same(second):
        raise ValueError('Choose two distinct native spline support faces.')
    if (type(allow_bounded_openings) is not bool or transverse_axis not in ('u', 'v', 'mixed') or type(allow_internal_seams) is not bool
            or transverse_axis == 'mixed' and allow_internal_seams):
        raise ValueError('Choose a supported transverse spline axis.')
    if (type(outer_chamfer) is not bool or outer_chamfer and
            (transverse_axis=='mixed' or allow_internal_seams or weighted_axis_switch or weighted_seam)):
        raise ValueError('Choose a fixed interior spline axis for the native outer chamfer.')
    if mixed_weighted_side is not None:
        if (mixed_weighted_side not in ('source','target') or weighted is not False
                or distinct_weights is not False):
            raise ValueError('Choose the original weighted support of the mixed spline section.')
        weighted=distinct_weights=True
    if (type(weighted_axis_switch) is not bool or type(with_axis_routes) is not bool
            or with_axis_routes and not weighted_axis_switch
            or weighted_axis_switch and (weighted is not True or transverse_axis!='mixed'
                                         or distinct_weights or allow_internal_seams)):
        raise ValueError('Choose a common-weight U/V tile intersection to review its axis route.')
    if (type(weighted_seam) is not bool
            or weighted_seam and (weighted is not True or not allow_internal_seams or distinct_weights)):
        raise ValueError('Choose a common-weight internal spline seam.')
    if (type(weighted) is not bool or type(distinct_weights) is not bool or distinct_weights and not weighted
            or weighted and (allow_internal_seams and not weighted_seam
                             or transverse_axis == 'mixed' and not weighted_axis_switch)):
        raise ValueError('The weighted spline section needs a single strict interior direction.')
    first_weighted=second_weighted=False
    if weighted:
        from UI.model.weighted_spline_pair_section import intrinsic_weighted_height

        a, b = _native_surface(first), _native_surface(second)
        first_weighted,second_weighted=is_weighted_spline(a),is_weighted_spline(b)
        if mixed_weighted_side is None:
            if not (first_weighted and second_weighted):
                raise ValueError('The saved weighted spline section needs two weighted charts.')
        elif (first_weighted,second_weighted)!=(mixed_weighted_side=='source',mixed_weighted_side=='target'):
            raise ValueError('The mixed spline section needs one polynomial chart and the original weighted support.')
        normal=intrinsic_weighted_height(a,b) if normal is None else cad.Vector(normal)
    else:
        normal=intrinsic_spline_height(first,second) if normal is None else cad.Vector(normal)
    if not math.isfinite(normal.length) or normal.length<=1.e-9:
        raise ValueError('Choose a finite sketch normal for the exact spline section.')
    normal=normal.normalized()
    chart=_chart(first,normal,first_weighted,allow_outer_chamfer=outer_chamfer)
    other=_chart(second,normal,second_weighted,allow_outer_chamfer=outer_chamfer)
    if outer_chamfer and not (chart.outer_chamfer or other.outer_chamfer):
        raise ValueError('Choose at least one native spline face with a reviewed outer chamfer.')
    from UI.model.spline_spline_openings import clip_section_openings

    a_surface,b_surface,alignment,a_bounds,b_bounds=_aligned_overlapping_charts(chart,other)
    def tile(cell, exchange):
        return _make_section_tile(cell, a_surface, b_surface, chart, other, first, second,
                                  a_bounds, b_bounds, alignment, normal, exchange, weighted, distinct_weights)

    cells = _grid(a_surface, b_surface)
    if transverse_axis == 'mixed':
        from UI.model.spline_mixed_tile_section import mixed_native_branches

        if weighted_axis_switch:
            branches,routes=mixed_native_branches(cells,tile,first,second,with_axis_routes=True,
                                                   allow_bounded_openings=allow_bounded_openings)
            _verify_finite_crossing(branches,first,second)
            return (branches,routes) if with_axis_routes else branches
        return mixed_native_branches(cells,tile,first,second,allow_bounded_openings=allow_bounded_openings)
    # Certify one shared axis on every native tile before building curves.
    charts = [tile(cell, transverse_axis == 'v') for cell in cells]
    if distinct_weights and not any(chart.distinct_weights for chart in charts):
        from UI.model.weighted_spline_pair_section import SplineDistinctWeightLawRequired

        raise SplineDistinctWeightLawRequired('The reviewed distinct-weight spline section now has a common denominator.')
    owners = _seam_owners(charts,weighted=weighted_seam) if allow_internal_seams else set()
    pieces=[]
    retained_seam=False
    for index, tile in enumerate(charts):
        coefficients = tile.coefficients
        seam = tile.seam if allow_internal_seams else None
        if seam is not None:
            if index not in owners:
                continue
            # The exact boundary is u=0 or u=1, not a division of
            # nearly cancelling controls. Retain the proven native iso.
            weights = coefficients[:, 1]
            coefficients = np.column_stack((seam * weights, weights))
            windows = ((0., 1.),)
        else:
            windows = _windows(coefficients)
        for a,b in windows:
            for lo,hi in clip_section_openings(coefficients,a,b,tile.native_charts,
                                               allow_bounded_openings=allow_bounded_openings):
                section = (_bounded_iso_seam(tile.first, seam, lo, hi) if seam is not None
                           else _join(_conditioned_sections(tile.first, coefficients, lo, hi)))
                if not section.is_valid or section.length<=_TOL:
                    raise ValueError('The exact spline section produced a degenerate branch.')
                pieces.append(section)
                retained_seam |= seam is not None
                if len(pieces)>128:
                    raise ValueError('The exact spline intersection exceeds its native branch span budget.')
    branches = [_oriented_section(section, first, second)[0] for section in _join_tile_branches(pieces)]
    if not branches:
        raise ValueError('The two spline faces have no transverse intersection inside their common finite trim.')
    if weighted_seam and not retained_seam:
        raise ValueError('The common-weight seam is outside both reviewed native trims.')
    if distinct_weights or weighted_seam or outer_chamfer:
        _verify_finite_crossing(branches,first,second)
    return tuple(branches)


def _verify_finite_crossing(branches,first,second):
    for branch in branches:
        for station in (0.,.21,.48,.76,1.):
            witness=cad.Vertex(*branch.position_at(station))
            if any(face.distance_to(witness)>2.e-6 for face in (first,second)):
                raise ValueError('The exact weighted section left a finite native spline face.')
