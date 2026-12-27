"""Directed nearest rim arcs of non-transverse native rational splines."""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.Standard import Standard_Failure

from UI.model.cylindrical_surface_offset import cylindrical_rectangle
from UI.model.parallel_sweep_native import _convert_edge
from UI.model.sketch_ellipse_cylinder_closest import RadialTrace
from UI.model.sketch_spline_cylinder_closest import RadialSplineSpan
from UI.model.sketch_spline_polygon_closest import SPLINE_KINDS
from UI.model.sketch_trimmed_round_closest import NativeAxes, _curve_arc, _verify_face


SPLINE_CYLINDER_UPPER_RIM = 'closest_spline_upper_rim_cylinder'
SPLINE_CYLINDER_LOWER_RIM = 'closest_spline_lower_rim_cylinder'
SPLINE_CYLINDER_SECTOR_UPPER_RIM = 'closest_spline_sector_upper_rim_cylinder'
SPLINE_CYLINDER_SECTOR_LOWER_RIM = 'closest_spline_sector_lower_rim_cylinder'
SPLINE_CYLINDER_FULL_RIM_MODES = (SPLINE_CYLINDER_UPPER_RIM, SPLINE_CYLINDER_LOWER_RIM)
SPLINE_CYLINDER_SECTOR_RIM_MODES = (SPLINE_CYLINDER_SECTOR_UPPER_RIM, SPLINE_CYLINDER_SECTOR_LOWER_RIM)
_SIDE_CLAMP_MODE_BY_RECIPE = {
    (rim,side,endpoint): f'closest_spline_{rim}_{side}_clamped_{endpoint}_cylinder'
    for rim in ('upper','lower') for side in ('start','end') for endpoint in ('first','last')
}
SPLINE_CYLINDER_SIDE_CLAMP_RECIPES = {mode:recipe for recipe,mode in _SIDE_CLAMP_MODE_BY_RECIPE.items()}
SPLINE_CYLINDER_SIDE_CLAMP_MODES = tuple(SPLINE_CYLINDER_SIDE_CLAMP_RECIPES)
_BOTH_SIDES_MODE_BY_RECIPE = {
    (rim,first_side): f'closest_spline_{rim}_both_sides_{first_side}_first_cylinder'
    for rim in ('upper','lower') for first_side in ('start','end')
}
SPLINE_CYLINDER_BOTH_SIDES_RECIPES = {mode:recipe for recipe,mode in _BOTH_SIDES_MODE_BY_RECIPE.items()}
SPLINE_CYLINDER_BOTH_SIDES_MODES = tuple(SPLINE_CYLINDER_BOTH_SIDES_RECIPES)
SPLINE_CYLINDER_RIM_MODES = (*SPLINE_CYLINDER_FULL_RIM_MODES, *SPLINE_CYLINDER_SECTOR_RIM_MODES,
                            *SPLINE_CYLINDER_SIDE_CLAMP_MODES,*SPLINE_CYLINDER_BOTH_SIDES_MODES)
SPLINE_CYLINDER_RIM_ARCHIVE = 722
SPLINE_CYLINDER_SECTOR_RIM_ARCHIVE = 723
SPLINE_CYLINDER_SIDE_CLAMP_ARCHIVE = 724
SPLINE_CYLINDER_BOTH_SIDES_ARCHIVE = 725
_TOL = 1.e-7


@dataclass(frozen=True)
class RimSplineChart:
    mode: str
    spans: tuple
    axes: NativeAxes
    height: float
    radius: float
    bounds: tuple


def _rim_spline_chart(source, face, expected=None):
    if (source.geom_type not in SPLINE_KINDS or not source.is_valid or source.is_closed
            or source.length <= _TOL or face.geom_type != cad.GeomType.CYLINDER):
        raise ValueError('A cylindrical rim arc needs an open native spline and one cylindrical face.')
    cylinder, _, full, _, _ = cylindrical_rectangle(face)
    if expected in SPLINE_CYLINDER_FULL_RIM_MODES and not full:
        raise ValueError('This spline rim projection requires a complete cylindrical band.')
    if expected in (*SPLINE_CYLINDER_SECTOR_RIM_MODES,*SPLINE_CYLINDER_SIDE_CLAMP_MODES,*SPLINE_CYLINDER_BOTH_SIDES_MODES) and full:
        raise ValueError('This spline rim projection requires its original finite cylindrical sector.')
    support = BRepAdaptor_Surface(face.wrapped,True)
    lo, hi = support.FirstVParameter(),support.LastVParameter()
    radius = cylinder.Radius()
    if not all(math.isfinite(x) and abs(x)<=1.e6 for x in (lo,hi,radius)) or hi-lo<=_TOL or radius<=_TOL:
        raise ValueError('The selected cylinder needs two finite axial rims.')
    axes = NativeAxes.of(cylinder)
    spans = _convert_edge(source)
    if not 1<=len(spans)<=16:
        raise ValueError('Cylindrical spline Closest Point supports up to sixteen native spans.')
    native, heights, previous = [], [], None
    for span in spans:
        coords = np.array([axes.coords(point) for point in span.poles],dtype=float)
        weights = np.asarray(span.weights,dtype=float)
        if (len(weights)!=len(coords) or not 2<=len(weights)<=9
                or not np.isfinite(coords).all() or np.max(np.abs(coords))>1.e6
                or not np.isfinite(weights).all() or not 1.e-6<=float(weights.min())<=float(weights.max())<=1.e6):
            raise ValueError('Spline rim projection needs bounded positive native weights and degree up to eight.')
        if previous is not None and np.linalg.norm(previous-coords[0])>_TOL:
            raise ValueError('The source spline must keep connected native spans.')
        previous = coords[-1]
        heights.extend(float(h) for h in coords[:,2])
        native.append(RadialSplineSpan(coords[:,:2],weights,float(coords[0,2])))
    if max(heights)-min(heights)<=_TOL:
        raise ValueError('Use the transverse spline mode for a constant axial height.')
    # Positive weights make each axial value a convex combination of the
    # native control heights. This certifies the same finite limiter on
    # the whole interval, not just endpoint or sample agreement.
    if min(heights)>hi+_TOL:
        mode,height = (SPLINE_CYLINDER_UPPER_RIM if full else SPLINE_CYLINDER_SECTOR_UPPER_RIM),hi
    elif max(heights)<lo-_TOL:
        mode,height = (SPLINE_CYLINDER_LOWER_RIM if full else SPLINE_CYLINDER_SECTOR_LOWER_RIM),lo
    else:
        raise ValueError('All spline control heights must stay beyond the same axial cylinder rim.')
    return RimSplineChart(mode,tuple(native),axes,height,radius,(support.FirstUParameter(),support.LastUParameter()))


def _interior_sector_lift(trace, bounds, radius):
    lo, hi = bounds
    margin = max(1.e-10,_TOL/radius)
    a, b = sorted((trace.start,trace.start+trace.sweep))
    if not (math.isfinite(lo) and math.isfinite(hi) and 2.*margin < hi-lo < math.tau-margin):
        raise ValueError('The selected cylinder needs one unambiguous bounded angular interval.')
    # The previously certified directed monotone trace has no interior
    # azimuth outside its endpoint range. Test the WHOLE lifted range,
    # never independently mod the two endpoints or clamp them.
    lift = math.ceil((lo+margin-a)/math.tau)
    first, last = a+lift*math.tau,b+lift*math.tau
    if first <= lo+margin or last >= hi-margin:
        raise ValueError('The spline leaves the strictly interior angular span of its cylindrical sector.')
    return RadialTrace(trace.start+lift*math.tau,trace.sweep)


def _directed_trace(chart):
    signs, increments = set(), []
    for span in chart.spans:
        sign,sweep = span.angular_certificate()
        if sign:
            signs.add(sign)
        increments.append(sweep)
    if len(signs)!=1:
        raise ValueError('The complete spline must have one nonzero directed rim azimuth.')
    advance = math.fsum(increments)
    sign, = signs
    if not _TOL < advance*sign < math.tau-1.e-9:
        raise ValueError('The rim arc must preserve two distinct directed endpoints.')
    a,b = (span.position(t) for span,t in ((chart.spans[0],0.),(chart.spans[-1],1.)))
    phase, finish = math.atan2(a[1],a[0]),math.atan2(b[1],b[0])
    if abs(math.remainder(phase+advance-finish,math.tau))>1.e-8:
        raise ValueError('The exact rim arc did not preserve the source endpoints.')
    return RadialTrace(phase,advance),(a,b)


def _sector_end_roles(trace,chart):
    lo,hi = chart.bounds
    margin = max(1.e-10,_TOL/chart.radius)
    if not (math.isfinite(lo) and math.isfinite(hi) and 2.*margin < hi-lo < math.tau-margin):
        raise ValueError('The selected cylinder needs one unambiguous bounded angular interval.')
    cut = lo-(math.tau-(hi-lo))*.5
    start = cut+(trace.start-cut)%math.tau
    angles = start,start+trace.sweep
    if min(angles)<=cut+margin or max(angles)>=cut+math.tau-margin:
        raise ValueError('The spline crosses the ambiguous nearest boundary between sector sides.')

    def side(value):
        if value < lo-margin:
            return 'start'
        if value > hi+margin:
            return 'end'
        if lo+margin < value < hi-margin:
            return 'inside'
        raise ValueError('A source endpoint is too close to a cylindrical sector side.')

    return angles,tuple(side(value) for value in angles),margin


def _axial_level(chart):
    return 'upper' if chart.mode==SPLINE_CYLINDER_SECTOR_UPPER_RIM else 'lower'


def _one_side_clamp(trace,chart):
    angles,roles,margin = _sector_end_roles(trace,chart)
    if roles.count('inside') != 1:
        raise ValueError('A one-sided spline arc requires exactly one clamped endpoint.')
    index = int(roles[0]=='inside')
    boundary = roles[index]
    mode = _SIDE_CLAMP_MODE_BY_RECIPE[_axial_level(chart),boundary,('first','last')[index]]
    lo,hi = chart.bounds
    clamped = [*angles]
    clamped[index] = lo if boundary=='start' else hi
    # The plateau sweeps no new edge. Only the monotone interior part
    # contributes a single exact arc, with its source traversal order.
    result = RadialTrace(clamped[0],clamped[1]-clamped[0])
    if abs(result.sweep) <= margin:
        raise ValueError('The nearest cylindrical rim arc has collapsed.')
    return mode,result,index


def _both_sides_clamp(trace,chart):
    _,roles,margin = _sector_end_roles(trace,chart)
    if set(roles) != {'start','end'}:
        raise ValueError('The complete rim needs one directed endpoint beyond each distinct sector side.')
    lo,hi = chart.bounds
    first,last = (lo,hi) if roles[0]=='start' else (hi,lo)
    if abs(last-first) <= margin or (last-first)*trace.sweep <= 0.:
        raise ValueError('The complete sector rim cannot keep its native directed endpoints.')
    # The nearest-angle map is the strictly ordered interior interval
    # plus two stationary endpoints. Both plateaus belong to this same
    # open edge; neither produces a degenerate additional entity.
    return _BOTH_SIDES_MODE_BY_RECIPE[_axial_level(chart),roles[0]],RadialTrace(first,last-first)


def cylinder_rim_spline_mode(source, face):
    try:
        chart = _rim_spline_chart(source, face)
    except (ValueError,RuntimeError,Standard_Failure):
        return None
    if chart.mode in SPLINE_CYLINDER_SECTOR_RIM_MODES:
        trace,_ = _directed_trace(chart)
        try:
            _interior_sector_lift(trace,chart.bounds,chart.radius)
        except ValueError:
            try:
                mode,_,_ = _one_side_clamp(trace,chart)
                return mode
            except ValueError:
                try:
                    mode,_ = _both_sides_clamp(trace,chart)
                    return mode
                except ValueError:
                    # Keep diagnostics in the saved interior recipe, not
                    # a silent switch to a different support.
                    pass
    return chart.mode


def nearest_spline_on_cylinder_rim(source, face, *, mode):
    """Keep the original rim, open topology and directed nearest locus."""
    try:
        chart = _rim_spline_chart(source,face,expected=mode)
        trace,radial_ends = _directed_trace(chart)
        clipped = ()
        if mode in SPLINE_CYLINDER_SIDE_CLAMP_MODES:
            actual,trace,index = _one_side_clamp(trace,chart)
            if actual != mode:
                raise ValueError('The spline no longer keeps the original clamped rim and directed endpoint.')
            clipped = (index,)
        elif mode in SPLINE_CYLINDER_BOTH_SIDES_MODES:
            actual,trace = _both_sides_clamp(trace,chart)
            if actual != mode:
                raise ValueError('The spline no longer keeps the original complete rim and ordered sides.')
            clipped = (0,1)
        elif mode != chart.mode:
            raise ValueError('The spline no longer projects to its original axial cylinder rim.')
        elif mode in SPLINE_CYLINDER_SECTOR_RIM_MODES:
            trace = _interior_sector_lift(trace,chart.bounds,chart.radius)
        axes = chart.axes
        center = axes.center+axes.normal*chart.height
        result = _curve_arc(center,axes.x,axes.y,chart.radius,trace.start,trace.sweep,_TOL)
        for index, xy in enumerate(radial_ends):
            if index in clipped:
                angle = trace.start+index*trace.sweep
                radial = axes.x*math.cos(angle)+axes.y*math.sin(angle)
            else:
                radial = axes.x*float(xy[0])+axes.y*float(xy[1])
            expected = center+radial.normalized()*chart.radius
            if (result.position_at(float(index))-expected).length>_TOL:
                raise ValueError('The projected rim endpoints do not match the closest source endpoints.')
        return _verify_face(result,face,_TOL)
    except Standard_Failure as exc:
        raise ValueError('Could not construct the exact nearest cylinder rim arc.') from exc
