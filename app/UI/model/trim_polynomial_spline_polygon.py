"""Exact polygon clipping on a committed spline's affine corner projection."""

from itertools import combinations
import math

import build123d as cad
import numpy as np
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy, BRepBuilderAPI_MakeFace
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepTools import BRepTools_WireExplorer
from OCP.Bnd import Bnd_Box2d
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS

from UI.model.polygonal_spline_range import _determinant,_native_polygonal_range,_remove_collinear_edges
from UI.model.polynomial_surface_chart import finite_polynomial_chart
from UI.model.polynomial_surface_restriction import build_polynomial_polygon,validated_convex_polygon
from UI.model.split_face_review import native_face_area

TRIM_POLYNOMIAL_POLYGON_KIND = 'trim_polynomial_surface_with_sketch'
TRIM_POLYNOMIAL_POLYGON_ARCHIVE = 498
MULTI_POLYGON_TRIM_ARCHIVE = 499
PRESERVE_SPLINE_TRIM_HOLES_ARCHIVE = 500
PRESERVE_SPLINE_TRIM_HOLES = 'preserve_trim_holes'
MAX_TRIM_HOLES = 8
_HOLE_CLEARANCE = 2.e-6
_TOL=4.e-8


def _convex_outside_unit(points):
    coordinates=np.asarray(points,dtype=float)
    if coordinates.ndim!=2 or coordinates.shape[1]!=2 or not np.isfinite(coordinates).all() or np.max(np.abs(coordinates))>100.:
        raise ValueError('The projected sketch exceeds the reviewed spline range.')
    origin=np.min(coordinates,axis=0)
    size=np.max(coordinates,axis=0)-origin
    if np.min(size)<=_TOL:
        raise ValueError('The projected trim sketch does not enclose an area.')
    convex=validated_convex_polygon(np.clip((coordinates-origin)/size,0.,1.))
    return tuple(tuple(np.array(point)*size+origin) for point in convex)


def affine_projection_frame(chart):
    values=tuple(np.array([sum(knots[i+1:i+degree+1])/degree
                          for i in range(len(knots)-degree-1)])
                 for knots,degree in zip(chart.knots,chart.degrees,strict=True))
    grid=np.stack(np.meshgrid(*values,indexing='ij'),axis=-1)
    residual=chart.poles-chart.origin-grid@chart.frame.T
    vectors=residual.reshape((-1,3))
    _,singular,axes=np.linalg.svd(vectors,full_matrices=False)
    if singular[0]<=_TOL:
        normal=np.cross(chart.frame[:,0],chart.frame[:,1])
        normal/=np.linalg.norm(normal)
    else:
        normal=axes[0]
        # The whole native chart is affine after orthogonal projection iff
        # every control of its nonlinear remainder lies along one direction.
        # Verify the control hull rather than estimating from point samples.
        if np.max(np.linalg.norm(vectors-np.outer(vectors@normal,normal),axis=1))>_TOL:
            raise ValueError('The spline needs an affine corner projection to transfer a sketch polygon exactly.')
    frame=chart.frame-np.outer(normal,normal@chart.frame)
    conditioning=np.linalg.svd(frame,compute_uv=False)
    if conditioning[-1]<.01 or conditioning[0]/conditioning[-1]>100.:
        raise ValueError('The spline needs an affine corner projection to transfer a sketch polygon exactly.')
    return frame,normal


def can_trim_polynomial_with_sketch(surface, *, preserve_holes=False):
    """Offer the command only for a supported finite affine chart."""
    try:
        chart, _, _ = _native_polygonal_range(surface, preserve_holes=preserve_holes)
        affine_projection_frame(chart)
    except (ValueError, RuntimeError, np.linalg.LinAlgError):
        return False
    return True


def projected_trim_sketch(chart, face, *, projection=None):
    return _convex_outside_unit(projected_polygon_vertices(chart, face, projection=projection))


def projected_polygon_vertices(chart, face, *, projection=None):
    if not isinstance(face,cad.Face) or face.geom_type!=cad.GeomType.PLANE or not face.is_valid or face.inner_wires():
        raise ValueError('Choose one closed straight-edged sketch polygon without holes.')
    frame, normal = projection if projection is not None else affine_projection_frame(chart)
    if abs(float(normal@np.asarray(tuple(face.normal_at()))))<1.-1.e-9:
        raise ValueError('The trim sketch plane must be parallel to the spline corner projection.')
    wire=BRepTools_WireExplorer(face.outer_wire().wrapped,face.wrapped)
    points=[]
    inverse=np.linalg.pinv(frame)
    while wire.More():
        edge=cad.Edge(TopoDS.Edge_s(wire.Current()))
        if edge.geom_type!=cad.GeomType.LINE or edge.length<=1.e-7:
            raise ValueError('Choose one closed straight-edged sketch polygon without holes.')
        point=np.asarray(tuple(edge.position_at(0.)))
        points.append(inverse@(point-chart.origin))
        wire.Next()
    if not 3<=len(points)<=32 or len(points)!=len(face.edges()):
        raise ValueError('Choose one closed straight-edged sketch polygon without holes.')
    return tuple(tuple(point) for point in points)


def _side_distance(a,b,point):
    return _determinant(np.asarray(b)-a,np.asarray(point)-a)


def _deduplicate(points):
    result=[]
    for point in points:
        if not result or math.dist(result[-1],point)>_TOL:
            result.append(point)
    if len(result)>1 and math.dist(result[0],result[-1])<=_TOL:
        result.pop()
    return tuple(result)


def convex_chart_intersection(source,cut):
    """Sutherland-Hodgman clipping in certified affine native parameters."""
    region=tuple(cut)
    for a,b in zip(source,source[1:]+source[:1],strict=True):
        if not region:
            return ()
        step=[]
        prior=region[-1]
        dp=_side_distance(a,b,prior)
        for point in region:
            dc=_side_distance(a,b,point)
            pin,cin=dp>=-_TOL,dc>=-_TOL
            if pin!=cin:
                factor=min(1.,max(0.,dp/(dp-dc)))
                step.append(tuple(np.asarray(prior)+factor*(np.asarray(point)-prior)))
            if cin:
                step.append(point)
            prior,dp=point,dc
        region=_deduplicate(step)
    if len(region)<3:
        return ()
    if any(not -_TOL<=value<=1.+_TOL for point in region for value in point):
        raise ValueError('Could not certify the projected spline intersection in its finite domain.')
    return _remove_collinear_edges(tuple(tuple(np.clip(point,0.,1.)) for point in region))


def _contained_hole(source,cut):
    for a,b in zip(source,source[1:]+source[:1],strict=True):
        length=math.dist(a,b)
        if min(_side_distance(a,b,p) for p in cut)<=_HOLE_CLEARANCE*length:
            raise ValueError('The projected trim hole must lie strictly inside the source spline face.')
    return cut


def _separated_polygons(first, second):
    """Prove a positive UV gap along a separating axis of two convex sets."""
    a, b = np.asarray(first), np.asarray(second)
    for polygon in (a, b):
        for edge in np.roll(polygon, -1, axis=0) - polygon:
            axis = np.array([-edge[1], edge[0]]) / np.linalg.norm(edge)
            ta, tb = a @ axis, b @ axis
            gap = max(float(ta.min() - tb.max()), float(tb.min() - ta.max()))
            if gap > _HOLE_CLEARANCE:
                return True
    return False


def _verify_disjoint_polygons(cuts):
    for first, second in combinations(cuts, 2):
        if not _separated_polygons(first, second):
            raise ValueError('Projected trim holes must not intersect, touch, or contain one another.')


def _add_inner_wires(outer, wires):
    maker = BRepBuilderAPI_MakeFace(outer.wrapped)
    for wire in wires:
        maker.Add(wire)
    if not maker.IsDone():
        raise ValueError('Could not build the exact native spline trim hole.')
    face = cad.Face(maker.Face())
    restored = face.inner_wires()
    if (not BRepCheck_Analyzer(face.wrapped, True, False, True).IsValid()
            or len(restored) != len(wires)
            or any(sum(wire.IsPartner(hole.wrapped) for hole in restored) != 1 for wire in wires)):
        raise ValueError('Could not build the exact native spline trim hole.')
    return face


def _native_hole_wires(chart, cuts):
    # Keep the topological order deterministic even when the user picks the
    # same saved regions in another order.
    tools = tuple(build_polynomial_polygon(chart, cut) for cut in sorted(cuts, key=lambda points: min(points)))
    return (tuple(TopoDS.Wire_s(tool.outer_wire().wrapped.Reversed()) for tool in tools),
            math.fsum(native_face_area(tool) for tool in tools))


def _polygon_holes(chart, outer, cuts):
    _verify_disjoint_polygons(cuts)
    retained = build_polynomial_polygon(chart, outer)
    wires, expected = _native_hole_wires(chart, cuts)
    cut = _add_inner_wires(retained, wires)
    if not math.isclose(native_face_area(retained) - native_face_area(cut), expected, rel_tol=5.e-8, abs_tol=1.e-7):
        raise ValueError('Could not build the exact native spline trim hole.')
    return cut


def original_hole_boxes(source, chart):
    """Proven UV envelopes of exact original wires, never sampled bounds."""
    from UI.model.spline_projection_openings import _bounded_parametric_trim
    from UI.model.parametric_surface_extension import _uv_scale

    padding = 8. * _uv_scale(chart.domain)
    for wire in source.face.inner_wires():
        box = Bnd_Box2d()
        for edge in wire.edges():
            _bounded_parametric_trim(edge, source.face, box, padding)
        if box.IsVoid() or box.IsWhole():
            raise ValueError('An original spline hole has no certifiable enclosing range.')
        u0, v0, u1, v1 = box.Get()
        lo_u, lo_v = chart.normalise(u0, v0)
        hi_u, hi_v = chart.normalise(u1, v1)
        if (not all(math.isfinite(q) and 0. < q < 1. for q in (lo_u, lo_v, hi_u, hi_v))
                or min(hi_u-lo_u, hi_v-lo_v) <= _HOLE_CLEARANCE):
            raise ValueError('An original spline hole has no certifiable enclosing range.')
        yield ((lo_u, lo_v), (hi_u, lo_v), (hi_u, hi_v), (lo_u, hi_v))


def copied_local_trim_chart(source):
    """Keep original pcurves on cloned support; restore world pose after trimming."""
    from UI.model.restore_spline_domain import _local_holes

    copier = BRepBuilderAPI_Copy(source.face.wrapped, True, False)
    if not copier.IsDone() or copier.Shape().IsNull():
        raise ValueError('Could not isolate the original spline trims.')
    copied = cad.Face(TopoDS.Face_s(copier.Shape()))
    location = copied.wrapped.Location()
    local = cad.Face(TopoDS.Face_s(copied.wrapped.Located(TopLoc_Location())))
    return finite_polynomial_chart(local), location, tuple(_local_holes(copied))


def _strictly_inside(polygon, points):
    return all(min(_side_distance(a, b, point) for point in points) > _HOLE_CLEARANCE * math.dist(a, b)
               for a, b in zip(polygon, polygon[1:] + polygon[:1], strict=True))


def _preserving_trim(source, chart, polygon, projected, operation):
    prior = tuple(original_hole_boxes(source, chart))
    if operation == 'keep':
        outer = convex_chart_intersection(polygon, projected[0])
        if not outer or not all(_strictly_inside(outer, box) for box in prior):
            raise ValueError('The kept overlap must retain every original spline hole with clearance.')
        cuts = ()
    else:
        outer = polygon
        cuts = tuple(_contained_hole(polygon, profile) for profile in projected)
        _verify_disjoint_polygons(cuts)
        if any(not _separated_polygons(cut, box) for cut in cuts for box in prior):
            raise ValueError('A projected cut is too close to an original native spline hole.')
        if len(cuts) + len(prior) > 32:
            raise ValueError('Spline Trim can preserve at most 32 combined holes.')

    chart, location, old_wires = copied_local_trim_chart(source)
    retained = build_polynomial_polygon(chart, outer)
    new_wires, new_area = _native_hole_wires(chart, cuts)
    result = _add_inner_wires(retained, (*old_wires, *new_wires))
    if operation == 'keep':
        before = build_polynomial_polygon(chart, polygon)
        expected = native_face_area(before) - native_face_area(retained)
    else:
        expected = new_area
    if not math.isclose(native_face_area(source.face)-native_face_area(result), expected, rel_tol=5.e-8, abs_tol=1.e-7):
        raise ValueError('The spline trim did not preserve the original holes and exact removed area.')
    return cad.Face(TopoDS.Face_s(result.wrapped.Located(location)))


def polynomial_trim_profiles(args):
    """Read stable sketch and topology IDs, never a profile row index."""
    profiles = args.get('profiles') if isinstance(args, dict) else None
    required = {'profiles', 'operation'}
    if isinstance(args, dict) and args.get(PRESERVE_SPLINE_TRIM_HOLES) is True:
        required.add(PRESERVE_SPLINE_TRIM_HOLES)
    if (not isinstance(profiles, list) or not 1 <= len(profiles) <= MAX_TRIM_HOLES
            or set(args) != required or args['operation'] not in ('remove', 'keep')
            or (args['operation'] == 'keep' and len(profiles) != 1)):
        raise ValueError('Choose one profile to keep or one to eight separate profiles to remove.')
    references = []
    for entry in profiles:
        if (not isinstance(entry, dict) or set(entry) != {'sketch_id', 'profile_key'}
                or not all(isinstance(value, str) and value for value in entry.values())):
            raise ValueError('Choose an unambiguous saved closed profile.')
        references.append((entry['sketch_id'], entry['profile_key']))
    if len(set(references)) != len(references):
        raise ValueError('Choose distinct saved trim profiles.')
    return tuple(references)


def trim_polynomial_with_polygon(source, profile, operation):
    """Keep the overlap or remove one contained sketch polygon."""
    return trim_polynomial_with_polygons(source, (profile,), operation)


def trim_polynomial_with_polygons(source, profiles, operation, *, preserve_holes=False):
    """Retain one convex overlap or remove disjoint holes on one exact support."""
    from UI.model.surface_body import SurfaceBody

    if operation not in ('keep', 'remove'):
        raise ValueError('Choose Keep or Remove for the projected spline trim.')
    if (not isinstance(profiles, (list, tuple)) or not 1 <= len(profiles) <= MAX_TRIM_HOLES
            or (operation == 'keep' and len(profiles) != 1)):
        raise ValueError('Choose one profile to keep or one to eight separate profiles to remove.')
    chart, polygon, _ = _native_polygonal_range(source, preserve_holes=preserve_holes)
    projection = affine_projection_frame(chart)
    projected = tuple(projected_trim_sketch(chart, face, projection=projection) for face in profiles)
    if preserve_holes:
        cut = _preserving_trim(source, chart, polygon, projected, operation)
    elif operation == 'keep':
        selected = convex_chart_intersection(polygon, projected[0])
        if not selected:
            raise ValueError('The projected sketch does not enclose an area on the source spline.')
        cut = build_polynomial_polygon(chart, selected)
    else:
        contained = tuple(_contained_hole(polygon, points) for points in projected)
        cut = _polygon_holes(chart, polygon, contained)
    if native_face_area(cut) >= native_face_area(source.face) - 1.e-8:
        raise ValueError('The projected sketch does not remove any source spline area.')
    cut = cad.Face(TopoDS.Face_s(cut.wrapped.Oriented(source.face.wrapped.Orientation())))
    return SurfaceBody(cut, TRIM_POLYNOMIAL_POLYGON_KIND)
