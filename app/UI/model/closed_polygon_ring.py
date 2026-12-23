"""Exact periodic Loft of matched convex polygon rims on a circular centerline."""
from bisect import bisect_right
import math

import build123d as cad
from scipy.integrate import quad
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepGProp import BRepGProp
from OCP.Geom import Geom_BezierSurface
from OCP.GProp import GProp_GProps
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.TColStd import TColStd_Array2OfReal

from UI.model.closed_ring_loft import _ring_frame
from UI.model.variable_ring_loft import (
    _oriented_spans, _unit_arc, bernstein_product, hollow_periodic_solid, ring_integrated_volume, sew_periodic_solid,
)


CLOSED_POLYGON_RING = 'closed_polygon_ring'
CLOSED_POLYGON_RING_ARCHIVE = 509
CLOSED_POLYGON_BORE = 'closed_polygon_bore'
CLOSED_POLYGON_BORE_ARCHIVE = 510
CLOSED_POLYGON_MULTI_BORE = 'closed_polygon_multi_bore'
CLOSED_POLYGON_MULTI_BORE_ARCHIVE = 512
CLOSED_POLYGON_CORNERS = 'closed_polygon_corners'
CLOSED_POLYGON_CORNERS_ARCHIVE = 511
CLOSED_POLYGON_RESAMPLE = 'closed_polygon_resampled_sides'
CLOSED_POLYGON_RESAMPLE_ARCHIVE = 513


def closed_polygon_ring_used(args):
    if CLOSED_POLYGON_RING not in args:
        return False
    if args[CLOSED_POLYGON_RING] is not True or args.get('closed') is not True:
        raise ValueError('Closed Polygon Loft requires an explicit closed polygon section mode.')
    return True


def closed_polygon_bore_used(args):
    if CLOSED_POLYGON_BORE not in args:
        return False
    if args[CLOSED_POLYGON_BORE] is not True or not closed_polygon_ring_used(args):
        raise ValueError('The moving polygon bore requires explicit Closed Polygon Loft.')
    return True


def closed_polygon_corners_used(args):
    if CLOSED_POLYGON_CORNERS not in args:
        return False
    if (args[CLOSED_POLYGON_CORNERS] is not True or not closed_polygon_ring_used(args)
            or CLOSED_POLYGON_BORE in args or 'loft_corner_refs' not in args):
        raise ValueError('Closed Polygon Corner Loft needs one named corner per section and no moving bore.')
    return True


def closed_polygon_resample_used(args):
    if CLOSED_POLYGON_RESAMPLE not in args:
        return False
    if args[CLOSED_POLYGON_RESAMPLE] is not True or not closed_polygon_corners_used(args):
        raise ValueError('Resampled closed polygon outlines require explicit named corner correspondence.')
    return True


def closed_polygon_multi_bore_used(args):
    if CLOSED_POLYGON_MULTI_BORE not in args:
        return False
    if args[CLOSED_POLYGON_MULTI_BORE] is not True or not closed_polygon_bore_used(args):
        raise ValueError('Match every native polygon opening across all Closed Loft sections.')
    return True


def resolve_closed_bore_names(refs, profiles, rims_at, *, allow_single=False):
    """Turn complete authored adjacent and closing rim matches into wire indices."""
    count=len(profiles)
    holes=len(profiles[0].inner_wires())
    minimum = 1 if allow_single else 2
    if not minimum <= holes <= 4 or any(len(face.inner_wires()) != holes for face in profiles):
        count_label = "one" if allow_single else "two"
        raise ValueError(f'Match {count_label} to four independent polygon bores at every Loft section.')
    if not isinstance(refs,list) or len(refs)!=count*holes:
        raise ValueError('Match each polygon bore across every section pair, including the closing seam.')
    links=[{} for _ in profiles]
    for ref in refs:
        if (not isinstance(ref,list) or len(ref)!=3 or type(ref[0]) is not int or not 0<=ref[0]<count
                or any(not isinstance(key,str) or not key or key=='outer' for key in ref[1:])):
            raise ValueError('Invalid named Closed Loft bore match.')
        level,source,target=ref
        a=rims_at(level).get(source)
        b=rims_at((level+1)%count).get(target)
        if a is None or b is None or not 1<=a[0]<=holes or not 1<=b[0]<=holes:
            raise ValueError('A named Closed Loft hole is missing or ambiguous.')
        left,right=a[0]-1,b[0]-1
        if left in links[level] or right in links[level].values():
            raise ValueError('Every polygon bore station needs one exact bijective hole match.')
        links[level][left]=right
    initial=tuple(range(holes))
    mapping=[initial]
    for level in range(count):
        try:
            row=tuple(links[level][index] for index in mapping[-1])
        except KeyError as exc:
            raise ValueError('A named Closed Loft hole is unmatched at a section seam.') from exc
        if level==count-1 and row!=initial:
            raise ValueError('The closing seam must reconnect each named bore to itself.')
        mapping.append(row)
    return tuple(mapping[:-1])


def _wire_polygon(wire):
    edges=tuple(wire.order_edges())
    if not 3<=len(edges)<=32 or any(edge.geom_type!=cad.GeomType.LINE for edge in edges):
        raise ValueError('Closed Polygon Loft needs three to 32 exact straight segments per section.')
    points=tuple(edge.position_at(0.) for edge in edges)
    for point,edge in zip((*points[1:],points[0]),edges,strict=True):
        if (point-edge.position_at(1.)).length>1.e-7:
            raise ValueError('A closed Loft polygon must be one directed closed wire.')
    return points


def _normalized(points):
    sx=max(x for x,y in points)-min(x for x,y in points)
    sy=max(y for x,y in points)-min(y for x,y in points)
    if min(sx,sy)<=1.e-6:
        raise ValueError('A closed Loft polygon has a degenerate radial or axial span.')
    points=tuple((x/sx,y/sy) for x,y in points)
    area=.5*math.fsum(x*v-y*u for (x,y),(u,v) in zip(points,(*points[1:],points[0]),strict=True))
    if abs(area)<=1.e-8:
        raise ValueError('A closed Loft polygon needs a nonzero signed area.')
    if area<0.:
        points=points[::-1]
        area=-area
    # Certify strict convexity against the entire control polygon, not an
    # orientation-only test (which may accept self-crossing star polygons).
    n=len(points)
    for i,((x,y),(u,v)) in enumerate(zip(points,(*points[1:],points[0]),strict=True)):
        if any((u-x)*(b-y)-(v-y)*(a-x)<=1.e-8 for j,(a,b) in enumerate(points)
               if j not in (i,(i+1)%n)):
            raise ValueError('Closed Polygon Loft requires a strictly convex distinct-corner outline.')
    return points,(sx,sy),area


def _match(reference, candidate):
    if len(reference)!=len(candidate):
        raise ValueError('Closed Polygon Loft needs matching authored polygon corners at every station.')
    matches=[]
    for j in range(len(reference)):
        shifted=(*candidate[j:],*candidate[:j])
        if max(math.dist(a,b) for a,b in zip(reference,shifted,strict=True))<=5.e-7:
            matches.append(shifted)
    if len(matches)!=1:
        raise ValueError('Closed Polygon Loft needs the same outline with independent positive radial and axial scales.')
    return matches[0]


def _patch_faces(center, radius, axis, directions, outline, sizes, tolerance, offsets=None):
    if offsets is None:
        offsets=((0.,0.),)*len(sizes)
    tracks=tuple(_track_points(outline,scale,shift) for scale,shift in zip(sizes,offsets,strict=True))
    yield from _track_faces(center,radius,axis,directions,tracks,tolerance)


def _track_faces(center, radius, axis, directions, tracks, tolerance, *, world_point=None):
    count=len(directions)
    for i,start in enumerate(directions):
        j=(i+1)%count
        arc,weights=_unit_arc(start,directions[j])
        cols=tuple(zip(*(tuple(p) for p in arc),strict=True))
        denominator=bernstein_product(weights,(1.,)*6)
        corner_rows=[]
        for (x0,y0),(x1,y1) in zip(tracks[i],tracks[j],strict=True):
            radial=(radius+x0,)*3+(radius+x1,)*3
            axial=(y0,)*3+(y1,)*3
            z=bernstein_product(weights,axial)
            xyz=zip(*(bernstein_product(values,radial) for values in cols),strict=True)
            corner_rows.append(tuple((center+(cad.Vector(*point)+axis*height)/d,d)
                                     for point,height,d in zip(xyz,z,denominator,strict=True)))
        for a,b in zip(corner_rows,(*corner_rows[1:],corner_rows[0]),strict=True):
            poles=TColgp_Array2OfPnt(1,2,1,8)
            rational=TColStd_Array2OfReal(1,2,1,8)
            for row,vertices in enumerate((a,b),1):
                for station,(point,weight) in enumerate(vertices,1):
                    if world_point is not None:
                        point=world_point(point)
                    poles.SetValue(row,station,point.to_pnt())
                    rational.SetValue(row,station,weight)
            maker=BRepBuilderAPI_MakeFace(Geom_BezierSurface(poles,rational),0.,1.,0.,1.,tolerance)
            if not maker.IsDone():
                raise ValueError('Could not construct an exact periodic polygon Loft side.')
            yield maker.Face()


def _cross(a,b):
    return a[0]*b[1]-a[1]*b[0]


def _subtract(a,b):
    return a[0]-b[0],a[1]-b[1]


def _linear_track_inside(outer_a,outer_b,inner_a,inner_b,tolerance):
    # All vertex and centroid laws are affine in the same quintic ease e;
    # every oriented half-plane clearance is a quadratic in e, not a
    # sequence of sampled distances along the arc.
    for i in range(len(outer_a)):
        j=(i+1)%len(outer_a)
        edge=_subtract(outer_a[j],outer_a[i])
        edge_change=_subtract(_subtract(outer_b[j],outer_b[i]),edge)
        threshold=tolerance*max(math.hypot(*edge),math.dist(outer_b[i],outer_b[j]),1.)
        for first,last in zip(inner_a,inner_b,strict=True):
            offset=_subtract(first,outer_a[i])
            travel=_subtract(_subtract(last,outer_b[i]),offset)
            if _quadratic_clearance(edge,edge_change,offset,travel)<=threshold:
                raise ValueError('The moving polygon bore touches or crosses the outer wall between Loft sections.')


def _quadratic_clearance(edge,edge_change,offset,travel):
    constant=_cross(edge,offset)
    linear=_cross(edge,travel)+_cross(edge_change,offset)
    square=_cross(edge_change,travel)
    tests=[constant,constant+linear+square]
    if square>0.:
        root=-linear/(2.*square)
        if 0.<root<1.:
            tests.append(constant+root*(linear+root*square))
    return min(tests)


def _certify_continuous_convexity(tracks,tolerance, *, collinear=False):
    for first,last in zip(tracks,(*tracks[1:],tracks[0]),strict=True):
        n=len(first)
        if len(last)!=n:
            raise ValueError('Closed Polygon Corner Loft needs the same number of matched corners at every station.')
        for i in range(n):
            j=(i+1)%n
            start_edge=_subtract(first[j],first[i])
            end_edge=_subtract(last[j],last[i])
            edge_change=_subtract(end_edge,start_edge)
            clearance=tolerance*max(1.,math.hypot(*start_edge),math.hypot(*end_edge))
            if collinear:
                square=sum(d*d for d in edge_change)
                station=max(0.,min(1.,-sum(a*b for a,b in zip(start_edge,edge_change,strict=True))/square)) if square>0. else 0.
                if math.hypot(*(a+station*b for a,b in zip(start_edge,edge_change,strict=True)))<=tolerance:
                    raise ValueError('A matched closed polygon subedge collapses between authored sections.')
            for k in range(n):
                if k in (i,j):
                    continue
                start=_subtract(first[k],first[i])
                end=_subtract(last[k],last[i])
                travel=_subtract(end,start)
                minimum=_quadratic_clearance(start_edge,edge_change,start,travel)
                if collinear:
                    # An authored side may contain extra split points. Zero
                    # clearance at an authored station is therefore allowed.
                    # A strictly interior minimum at zero is only permitted
                    # when the complete relation stays collinear.
                    constant=_cross(start_edge,start)
                    linear=_cross(start_edge,travel)+_cross(edge_change,start)
                    square=_cross(edge_change,travel)
                    middle=-linear/(2.*square) if square>0. else 0.
                    persistent=max(abs(constant),abs(linear),abs(square))<=clearance
                    invalid=minimum < -clearance or (1.e-8<middle<1.-1.e-8 and minimum<=clearance and not persistent)
                else:
                    invalid=minimum<=clearance
                if invalid:
                    raise ValueError('The matched closed polygon corners fold or touch between authored sections.')


def _straight_side_stations(tracks, tolerance):
    lengths=[]
    for row in tracks:
        distances=[math.dist(a,b) for a,b in zip(row,(*row[1:],row[0]),strict=True)]
        perimeter=math.fsum(distances)
        if perimeter<=tolerance or min(distances)<=tolerance:
            raise ValueError('A closed Loft outline has a degenerate authored side.')
        positions=tuple(math.fsum(distances[:i])/perimeter for i in range(len(row)))+(1.,)
        lengths.append((positions,perimeter))
    # Form a common native side partition carrying every real authored
    # corner. Resampling only occurs along exact straight sides.
    events=[]
    epsilon=min(1.e-10,tolerance/max(perimeter for _,perimeter in lengths))
    for station in sorted(p for positions,_ in lengths for p in positions[:-1]):
        if not events or station-events[-1]>epsilon:
            events.append(station)
    if not 3<=len(events)<=64:
        raise ValueError('Resampled closed polygon outlines exceed the exact subedge budget.')
    result=[]
    for row,(positions,perimeter) in zip(tracks,lengths,strict=True):
        points=[]
        for station in events:
            j=bisect_right(positions,station)-1
            a,b=row[j],row[(j+1)%len(row)]
            w=(station-positions[j])/(positions[j+1]-positions[j])
            points.append(tuple(x+(y-x)*w for x,y in zip(a,b,strict=True)))
        if any(min(math.dist(vertex,p) for p in points)>tolerance for vertex in row):
            raise ValueError('A real authored polygon corner was not retained at its exact perimeter station.')
        result.append(tuple(points))
    return tuple(result)


def _anchored(points, corner, origin, radial, axis):
    if corner is None:
        raise ValueError('Select one named corner for every closed polygon section.')
    cursor=cad.Vector(corner)-origin
    target=cursor.dot(radial),cursor.dot(axis)
    order=points
    signed=sum(_cross(a,b) for a,b in zip(order,(*order[1:],order[0]),strict=True))
    if signed<0.:
        order=order[::-1]
    matches=[i for i,point in enumerate(order) if math.dist(point,target)<=1.e-7]
    if len(matches)!=1 or abs(cursor.dot(axis.cross(radial)))>1.e-7:
        raise ValueError('A named closed Loft corner is missing from its exact polygon section.')
    i=matches[0]
    return (*order[i:],*order[:i])


def _polygon_track_volume(radius, tracks, gaps):
    total=0.
    for j,gap in enumerate(gaps):
        start,end=tracks[j],tracks[(j+1)%len(tracks)]
        c,s=math.cos(gap*.5),math.sin(gap*.5)
        ce,se=math.cos(gap),math.sin(gap)
        def integrand(t):
            e=t**3*(10.+t*(-15.+6.*t))
            vertices=tuple((a+(x-a)*e,b+(y-b)*e) for (a,b),(x,y) in zip(start,end,strict=True))
            pairs=tuple(zip(vertices,(*vertices[1:],vertices[0]),strict=True))
            area=.5*math.fsum(_cross(p,q) for p,q in pairs)
            moment=math.fsum((p[0]+q[0])*_cross(p,q) for p,q in pairs)/6.
            x=(1.-t)**2+2*t*(1.-t)*c+t*t*ce
            y=2*t*(1.-t)*s+t*t*se
            dx=-2*(1.-t)+2*(1.-2*t)*c+2*t*ce
            dy=2*(1.-2*t)*s+2*t*se
            return (radius*area+moment)*(x*dy-y*dx)/(x*x+y*y)
        integral,error=quad(integrand,0.,1.,epsabs=1.e-10,epsrel=1.e-10)
        if not math.isfinite(integral) or integral<=0. or error>1.e-7*integral:
            raise ValueError('Could not integrate the polygon corner ring volume.')
        total+=integral
    return total


def _interpolated_polygon(first,last,t):
    return tuple((a+(x-a)*t,b+(y-b)*t) for (a,b),(x,y) in zip(first,last,strict=True))


def _separating_axis_candidates(exterior, interior):
    for row in (exterior,interior):
        for a,b in zip(row,(*row[1:],row[0]),strict=True):
            x,y=_subtract(b,a)
            length=math.hypot(x,y)
            if length>1.e-10:
                yield -y/length,x/length


def _projection_gap(a,b,axis):
    x,y=axis
    aa=tuple(u*x+v*y for u,v in a)
    bb=tuple(u*x+v*y for u,v in b)
    return max(min(bb)-max(aa),min(aa)-max(bb))


def _separate_bore_tracks(a0,a1,b0,b1,tolerance):
    # Positive projection gaps under one fixed separating direction are
    # convex-hull witnesses for the whole interval: each pairwise signed
    # vertex distance along that direction is affine in the common ease.
    # Subdivide only to find another valid direction; never accept samples.
    stack=[(0.,1.,0)]
    visited=0
    while stack:
        lo,hi,depth=stack.pop()
        visited+=1
        mid=(lo+hi)*.5
        a,b=_interpolated_polygon(a0,a1,mid),_interpolated_polygon(b0,b1,mid)
        choices=tuple((axis,_projection_gap(a,b,axis)) for axis in _separating_axis_candidates(a,b))
        usable=[axis for axis,gap in choices if gap>tolerance]
        if not usable:
            raise ValueError('Two moving polygon bores touch or cross between the authored stations.')
        lower=(_interpolated_polygon(a0,a1,lo),_interpolated_polygon(b0,b1,lo))
        upper=(_interpolated_polygon(a0,a1,hi),_interpolated_polygon(b0,b1,hi))

        def gap_sign(pair,axis):
            x,y=axis
            left=[a*x+b*y for a,b in pair[0]]
            right=[a*x+b*y for a,b in pair[1]]
            if min(right)-max(left)>tolerance:
                return 1
            if min(left)-max(right)>tolerance:
                return -1
            return 0

        if any((sign:=gap_sign(lower,axis)) and sign==gap_sign(upper,axis) for axis in usable):
            continue
        if depth>=12 or visited>=4096:
            raise ValueError('Could not certify continuous separation of the two polygon bores.')
        stack.extend(((lo,mid,depth+1),(mid,hi,depth+1)))


def _reviewed_bore_map(mapping,sections,bore, *, allow_single=False):
    if mapping is None:
        return (1,((0,),)*len(sections)) if bore else (0,((),)*len(sections))
    if not bore or not isinstance(mapping,(tuple,list)) or len(mapping)!=len(sections):
        raise ValueError('Match every native polygon opening across all Closed Loft sections.')
    first=mapping[0]
    minimum = 1 if allow_single else 2
    if not isinstance(first, (tuple, list)) or not minimum <= len(first) <= 4:
        count_label = 'one' if allow_single else 'two'
        raise ValueError(f'A matched closed polygon ring needs {count_label} to four independent bores.')
    count=len(first)
    if any(not isinstance(row,(tuple,list)) or len(row)!=count or set(map(type,row))!={int}
           or set(row)!=set(range(count)) for row in mapping):
        raise ValueError('Every polygon bore station needs one exact bijective hole match.')
    return count,tuple(tuple(row) for row in mapping)


def _track_points(outline,scale,shift=(0.,0.)):
    return tuple((x*scale[0]+shift[0],y*scale[1]+shift[1]) for x,y in outline)


def closed_polygon_ring(sections, *, bore=False, corners=None, resample=False, bore_map=None):
    """Match authored planar convex polygon rims and sew a periodic solid."""
    if type(bore) is not bool or not 3<=len(sections)<=24:
        raise ValueError('Closed Polygon Loft needs three to 24 authored sections.')
    if type(resample) is not bool or resample and corners is None:
        raise ValueError('Resampling closed polygon sides requires named corner correspondence.')
    if corners is not None and (bore or len(corners)!=len(sections)):
        raise ValueError('Closed Polygon Corner Loft needs one named corner per section without a moving bore.')
    count,mapping=_reviewed_bore_map(bore_map,sections,bore)
    authored=[]
    rims=[]
    for face,picks in zip(sections,mapping,strict=True):
        if not isinstance(face,cad.Face) or not face.is_valid or face.geom_type!=cad.GeomType.PLANE:
            raise ValueError('Closed Polygon Loft needs a valid planar convex polygon.')
        holes=face.inner_wires()
        if len(holes)!=count:
            raise ValueError('The selected moving polygon bore mode needs the same opening count at every station.')
        outer=face.outer_wire()
        inners=tuple((_wire_polygon(holes[i]),cad.Face(holes[i]).center(cad.CenterOf.MASS)) for i in picks)
        rims.append((_wire_polygon(outer),cad.Face(outer).center(cad.CenterOf.MASS),inners))
    center,radius,axis_x,axis=_ring_frame([row[1] for row in rims])
    axis_y=axis.cross(axis_x).normalized()
    tolerance=max(1.,radius)*1.e-8
    directions,angles,sizes=[],[],[]
    bore_sizes,bore_offsets=[[] for _ in range(count)],[[] for _ in range(count)]
    bore_outlines,bore_areas=[None]*count,[None]*count
    outline=None
    for index,(face,(wire,station,inners)) in enumerate(zip(sections,rims,strict=True)):
        delta=station-center
        if abs(delta.dot(axis))>tolerance or abs(delta.length-radius)>tolerance:
            raise ValueError('The polygon centroids must lie on one circular centerline.')
        radial=delta.normalized()
        if abs(face.normal_at().normalized().dot(axis.cross(radial)))<1.-1.e-8:
            raise ValueError('Each polygon section plane must be perpendicular to the circular centerline.')
        def local(points,origin):
            return tuple(((p-origin).dot(radial),(p-origin).dot(axis)) for p in points)

        coords=local(wire,station)
        if min(radius+x for x,y in coords)<=tolerance:
            raise ValueError('The closed polygon section touches or crosses the ring axis.')
        polygon,size,area=_normalized(coords)
        if corners is not None:
            authored.append(_anchored(coords,corners[index],station,radial,axis))
        elif outline is None:
            outline,ref_area=polygon,area
        else:
            _match(outline,polygon)
        for number,(hole,hole_station) in enumerate(inners):
            inner,inner_size,inner_area=_normalized(local(hole,hole_station))
            if bore_outlines[number] is None:
                bore_outlines[number],bore_areas[number]=inner,inner_area
            else:
                _match(bore_outlines[number],inner)
            offset=local((hole_station,),station)[0]
            bore_sizes[number].append(inner_size)
            bore_offsets[number].append(offset)
        directions.append(radial)
        angles.append(math.atan2(radial.dot(axis_y),radial.dot(axis_x)))
        sizes.append(size)
    gaps=_oriented_spans(angles)
    if bore:
        shells=tuple(_track_points(outline,scale) for scale in sizes)
        openings=tuple(tuple(_track_points(bore_outline,scale,offset)
                             for scale,offset in zip(radial_sizes,offsets,strict=True))
                       for bore_outline,radial_sizes,offsets in zip(bore_outlines,bore_sizes,bore_offsets,strict=True))
        for i in range(len(shells)):
            j=(i+1)%len(shells)
            for k,opening in enumerate(openings):
                _linear_track_inside(shells[i],shells[j],opening[i],opening[j],tolerance)
                for other in openings[:k]:
                    _separate_bore_tracks(opening[i],opening[j],other[i],other[j],tolerance)
    if corners is not None:
        if resample:
            authored=_straight_side_stations(authored,tolerance)
        _certify_continuous_convexity(authored,tolerance,collinear=resample)
        solid=sew_periodic_solid(_track_faces(center,radius,axis,directions,authored,tolerance),tolerance)
        expected=_polygon_track_volume(radius,authored,gaps)
    else:
        solid=sew_periodic_solid(_patch_faces(center,radius,axis,directions,outline,sizes,tolerance),tolerance)
        expected=ring_integrated_volume(radius,sizes,gaps,ref_area)
    if bore:
        holes=[]
        for bore_outline,radial_sizes,offsets,bore_area in zip(
                bore_outlines,bore_sizes,bore_offsets,bore_areas,strict=True):
            holes.append(sew_periodic_solid(_patch_faces(center,radius,axis,directions,bore_outline,radial_sizes,
                                                         tolerance,offsets),tolerance))
            expected-=ring_integrated_volume(radius,radial_sizes,gaps,bore_area,
                                             radial_offsets=tuple(row[0] for row in offsets))
        solid=hollow_periodic_solid(solid,*holes)
    volume=GProp_GProps()
    BRepGProp.VolumeProperties_s(solid.wrapped,volume,1.e-10)
    if (not solid.is_valid or len(solid.solids())!=1
            or not math.isclose(volume.Mass(),expected,rel_tol=2.e-6,abs_tol=1.e-7)
            or any(BRep_Tool.Tolerance_s(edge.wrapped)>50.*tolerance for edge in solid.edges())):
        raise ValueError('The Closed Polygon Loft did not preserve the exact periodic section volume.')
    return solid
