"""Radius points along one straight edge, independent of OCC edge orientation."""
import math

from build123d import GeomType

ARC_RADIUS_LAW = 'arc_radius_law'
ARC_RADIUS_ARCHIVE = 277
NATIVE_RADIUS_LAW='native_radius_law'
NATIVE_RADIUS_ARCHIVE=356
RATIONAL_RADIUS_ARCHIVE=520


def arc_radius_archive_used(args):
    used = False
    for group in args.get('edge_groups') or ():
        if isinstance(group, dict) and ARC_RADIUS_LAW in group:
            if group[ARC_RADIUS_LAW] is not True or group.get('end_radius') is None or 'chord_length' in group:
                raise ValueError('Invalid circular-arc radius law.')
            used = True
    return used


def native_radius_archive_used(args):
    used=False
    for group in args.get('edge_groups') or ():
        if isinstance(group,dict) and NATIVE_RADIUS_LAW in group:
            if (group[NATIVE_RADIUS_LAW] not in ('ellipse','polynomial','rational') or ARC_RADIUS_LAW in group
                    or group.get('end_radius') is None or 'chord_length' in group):
                raise ValueError('Invalid native varying-radius law.')
            used=True
    return used


def rational_radius_archive_used(args):
    native_radius_archive_used(args)
    return any(isinstance(group,dict) and group.get(NATIVE_RADIUS_LAW)=='rational'
               for group in args.get('edge_groups') or ())


MAX_RADIUS_POINTS = 12
POINT_SPACING = .01  # percentage points, also the editor's resolution


def straight_fillet_endpoints(edge):
    if edge.geom_type != GeomType.LINE or edge.length <= 1e-6:
        raise ValueError('Radius points require one straight edge without a tangent chain.')
    endpoints = [tuple(vertex.center()) for vertex in edge.vertices()]
    if len(endpoints) != 2:
        raise ValueError('Radius points require an edge with two distinct ends.')
    # Choose the lower coordinate on the first axis that actually separates
    # the ends, ignoring numerical noise on coordinates that should coincide.
    epsilon = max(1e-8, edge.length * 1e-9)
    axis = next((i for i in range(3) if abs(endpoints[0][i] - endpoints[1][i]) > epsilon), None)
    if axis is None:
        raise ValueError('Radius points require an edge with two distinct ends.')
    return tuple(sorted(endpoints, key=lambda point: point[axis]))


def _local_open_endpoints(shape,edge):
    vertices=list(edge.vertices())
    owners=[unit for unit in shape.solids() if any(e.is_same(edge) for e in unit.edges())]
    if len(owners)!=1 or len(vertices)!=2 or edge.is_closed or edge.length<=1.e-6:
        raise ValueError('Use an open curve on one solid with two distinct ends.')
    local=[tuple(v.moved(owners[0].location.inverse()).center()) for v in vertices]
    eps=max(1.e-8,edge.length*1.e-9)
    axis=next((i for i in range(3) if abs(local[0][i]-local[1][i])>eps),None)
    if axis is None:
        raise ValueError('The radius law curve has indistinguishable ends.')
    order=sorted(range(2),key=lambda i:local[i][axis])
    return tuple(tuple(vertices[i].center()) for i in order)


def circular_endpoints(shape, edge):
    from OCP.BRepAdaptor import BRepAdaptor_Curve

    if edge.geom_type != GeomType.CIRCLE:
        raise ValueError('This radius law requires a native circular arc.')
    curve = BRepAdaptor_Curve(edge.wrapped)
    sweep = curve.LastParameter() - curve.FirstParameter()
    if not 1.e-6 < sweep < math.tau - 1.e-6 or edge.is_closed:
        raise ValueError('Use an open circular arc on one solid with two distinct ends.')
    return _local_open_endpoints(shape,edge)


def native_radius_endpoints(shape,edge,mode):
    from OCP.BRepAdaptor import BRepAdaptor_Curve

    if mode=='ellipse':
        if edge.geom_type!=GeomType.ELLIPSE:
            raise ValueError('The saved radius law requires a native elliptical arc.')
        adaptor=BRepAdaptor_Curve(edge.wrapped)
        if not 1.e-6<adaptor.LastParameter()-adaptor.FirstParameter()<math.tau-1.e-6 or edge.is_closed:
            raise ValueError('Use an open elliptical arc with two distinct ends.')
    elif mode=='polynomial':
        if edge.geom_type not in (GeomType.BEZIER,GeomType.BSPLINE):
            raise ValueError('The saved radius law requires a native polynomial spline edge.')
        polynomial_radius_bound(edge)
    elif mode=='rational':
        from UI.model.rational_fillet_clearance import rational_radius_bound

        rational_radius_bound(edge)
    else:
        raise ValueError('Invalid native varying-radius law.')
    return _local_open_endpoints(shape,edge)


def polynomial_radius_bound(edge):
    """Conservative curvature-radius lower bound for a C2 polynomial edge."""
    import numpy as np
    from OCP.Geom import Geom_BezierCurve,Geom_BSplineCurve
    from scipy.interpolate import BSpline
    from UI.model.curve_spans import native_curve

    curve,lo,hi=native_curve(edge)
    if (not isinstance(curve,(Geom_BezierCurve,Geom_BSplineCurve)) or curve.IsRational()
            or curve.IsPeriodic() or not 2<=curve.Degree()<=3 or curve.NbPoles()>24):
        raise ValueError('Choose an open nonrational polynomial spline of degree two or three.')
    curve=curve.Copy()
    if isinstance(curve,Geom_BezierCurve):
        if lo!=0. or hi!=1.:curve.Segment(lo,hi)
        degree=curve.Degree()
        knots=(0.,)*(degree+1)+(1.,)*(degree+1)
    else:
        curve.Segment(lo,hi)
        degree=curve.Degree()
        if any(curve.Multiplicity(i)>degree-2 for i in range(2,curve.NbKnots())):
            raise ValueError('A varying-radius spline edge must be C2 across all internal knots.')
        knots=tuple(curve.Knot(i) for i in range(1,curve.NbKnots()+1) for _ in range(curve.Multiplicity(i)))
    poles=np.asarray([curve.Pole(i).Coord() for i in range(1,curve.NbPoles()+1)])
    chord=poles[-1]-poles[0]
    length=np.linalg.norm(chord)
    if length<=1.e-6:
        raise ValueError('The spline radius law needs distinct curve ends.')
    spline=BSpline(knots,poles,degree)
    first,second=spline.derivative(1),spline.derivative(2)
    velocities=first.c[:len(first.t)-first.k-1]
    accelerations=second.c[:len(second.t)-second.k-1]
    minimum=float(np.min(velocities@(chord/length)))
    maximum=float(np.max(np.linalg.norm(accelerations,axis=1)))
    if not math.isfinite(minimum) or minimum<=1.e-9:
        raise ValueError('The spline radius law needs a monotone, nonsingular native edge.')
    # |kappa| <= |C''| / |C'|²; convex hulls bound both terms.
    return math.inf if maximum<=1.e-12 else minimum**2/maximum


def native_radius_bound(edge,mode):
    from OCP.BRepAdaptor import BRepAdaptor_Curve

    if mode=='ellipse':
        ellipse=BRepAdaptor_Curve(edge.wrapped).Ellipse()
        bound=ellipse.MinorRadius()**2/ellipse.MajorRadius()
    elif mode=='rational':
        from UI.model.rational_fillet_clearance import rational_radius_bound

        bound=rational_radius_bound(edge)
    else:
        bound=polynomial_radius_bound(edge)
    return .8*bound


def check_native_radius_bound(edge,mode,values):
    if max(values)>=native_radius_bound(edge,mode):
        raise ValueError('The varying radius exceeds the certified curvature clearance of the selected edge.')


def verify_native_law(builder,edge,contour,spans,mode):
    # OCCT's interpolating law is stored against the native contour's
    # curvilinear abscissa in model units, not the ellipse parameter.
    law=builder.GetLaw(contour,edge.wrapped)
    length=builder.Length(contour)
    if law is None or not math.isfinite(length) or length<=1.e-6:
        raise ValueError('The native varying-radius law could not be verified.')
    if any(not math.isclose(law.Value(p*length),radius,rel_tol=1.e-6,abs_tol=1.e-7)
           for p,radius in spans):
        raise ValueError('The native varying-radius law changed an authored radius station.')
    # The law's convex control hull on the actual contour must remain
    # positive and within the certified source curvature clearance. The
    # kernel may extend the law before/after the contour, so trim a copy.
    from OCP.Law import Law_Linear
    if isinstance(law,Law_Linear):
        radii=(law.Value(0.),law.Value(length))
    elif hasattr(law,'Curve'):
        curve=law.Curve().Copy()
        curve.Segment(0.,length)
        radii=tuple(curve.Pole(i) for i in range(1,curve.NbPoles()+1))
    else:
        raise ValueError('The native varying-radius law has no bounded interpolation certificate.')
    if (not radii or not all(math.isfinite(value) for value in radii) or min(radii)<=1.e-6
            or max(radii)>=native_radius_bound(edge,mode)):
        raise ValueError('The interpolated radius law would exceed its positive curvature clearance.')


def arc_station_positions(shape, index, start, end, percentages):
    edge = shape.edges()[index]
    vertex = tuple(edge.position_at(0.))
    reverse = math.dist(vertex, start) > math.dist(vertex, end)
    return [tuple(edge.position_at(1. - p/100. if reverse else p/100.)) for p in percentages]


def validated_radius_points(points):
    if len(points) > MAX_RADIUS_POINTS:
        raise ValueError(f'Use at most {MAX_RADIUS_POINTS} intermediate radius points.')
    for position, radius in points:
        if not math.isfinite(position) or not POINT_SPACING <= position <= 100 - POINT_SPACING:
            raise ValueError('Radius point positions must be between 0.01% and 99.99%.')
        if not math.isfinite(radius) or radius <= 1e-6:
            raise ValueError('Every radius point must have a positive radius.')
    ordered = tuple(sorted(points))
    if any(b[0] - a[0] < POINT_SPACING - 1e-9 for a, b in zip(ordered, ordered[1:])):
        raise ValueError('Give each radius point a different position.')
    return ordered


def single_edge_contour(builder, edge):
    builder.Add(edge.wrapped)
    contour = builder.Contour(edge.wrapped)
    if not contour or builder.NbEdges(contour) != 1:
        raise ValueError('Radius points require one straight edge without a tangent chain.')
    return contour


def radius_point_endpoints(shape, index, *, circular=False, native=None):
    from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet

    edge = shape.edges()[index]
    endpoints = (native_radius_endpoints(shape,edge,native) if native else
                 circular_endpoints(shape, edge) if circular else straight_fillet_endpoints(edge))
    single_edge_contour(BRepFilletAPI_MakeFillet(shape.wrapped), edge)
    return endpoints


def add_point_radius_law(builder, edge, start_radius, end_radius, points, *, curved_source=None,native=None):
    from OCP.BRep import BRep_Tool
    from OCP.TColgp import TColgp_Array1OfPnt2d
    from OCP.gp import gp_Pnt2d

    start, end = (native_radius_endpoints(curved_source,edge,native) if native else
                  circular_endpoints(curved_source, edge) if curved_source is not None
                  else straight_fillet_endpoints(edge))
    if native:
        check_native_radius_bound(edge,native,[start_radius,end_radius,*[radius for _,radius in points]])
    contour = single_edge_contour(builder, edge)
    vertex = BRep_Tool.Pnt_s(builder.FirstVertex(contour))
    first = vertex.X(), vertex.Y(), vertex.Z()
    spans = ((0., start_radius), *((position / 100, radius) for position, radius in points),
             (1., end_radius))
    if math.dist(first, start) > math.dist(first, end):
        spans = tuple((1. - position, radius) for position, radius in reversed(spans))
    law = TColgp_Array1OfPnt2d(1, len(spans))
    for i, (position, radius) in enumerate(spans, 1):
        law.SetValue(i, gp_Pnt2d(position, radius))
    builder.SetRadius(law, contour, 1)
    return contour,spans
