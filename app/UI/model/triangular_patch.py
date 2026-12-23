"""Exact polynomial three-edge spatial Patch on a triangular parameter region."""

import math

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Builder
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.Geom import Geom_BezierCurve, Geom_BezierSurface
from OCP.Geom2d import Geom2d_BezierCurve
from OCP.Standard import Standard_Failure
from OCP.TColgp import TColgp_Array1OfPnt, TColgp_Array1OfPnt2d, TColgp_Array2OfPnt
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Pnt, gp_Pnt2d

from UI.model.spatial_coons_patch import _native_polynomial, _spline_degrees

TRIANGULAR_PATCH_BOUNDARY = 'native_triangular_spatial_boundary'
TRIANGULAR_PATCH_ARCHIVE = 480
TRIANGULAR_POINT_CONSTRAINTS = 'native_triangular_interior_points'
TRIANGULAR_POINT_ARCHIVE = 481

_TOL = 1.e-7
_MAX_DEGREE = 6
_UV_VERTICES = ((0., 0.), (1., 0.), (0., 1.))


def _triangle_heights(poles, degree):
    origin, b, c = tuple(side[0] for side in poles)
    frame = np.column_stack((b-origin, c-origin))
    singular = np.linalg.svd(frame, compute_uv=False)
    if singular[-1] < .01 or singular[0] > 10000. or singular[0] / singular[-1] > 100.:
        raise ValueError('The triangular Patch corner frame is degenerate or too elongated.')
    normal = np.cross(b-origin, c-origin)
    normal /= np.linalg.norm(normal)
    corners = np.asarray((origin, b, c))
    values = []
    t = np.linspace(0., 1., degree + 1)[:, None]
    for index, side in enumerate(poles):
        base = corners[index] * (1.-t) + corners[(index+1) % 3] * t
        delta = side-base
        heights = delta @ normal
        if np.max(np.linalg.norm(delta-heights[:, None]*normal, axis=1)) > _TOL*.5:
            raise ValueError('Triangular Spatial Patch edges must project affinely onto the three corner sides.')
        if max(abs(heights[0]), abs(heights[-1])) > _TOL*.5:
            raise ValueError('Triangular Spatial Patch edges must share their exact corner endpoints.')
        heights[0] = heights[-1] = 0.
        values.append(heights)
    if max(np.max(np.abs(heights)) for heights in values) > singular[-1]:
        raise ValueError('The selected triangular Patch exceeds its bounded height range.')
    if max(np.max(np.abs(heights)) for heights in values) <= _TOL:
        raise ValueError('The selected boundary is planar. Use Patch Boundary Edges.')
    return origin, b-origin, c-origin, normal, values, singular[0]


def _triangle_monomials(sides, degree, interior=()):
    coefficients = np.zeros((degree+1, degree+1))
    # Triangular Bernstein indices (i,j,k) correspond to (1-u-v,u,v).
    # Interior coefficients default to the corner plane; on each edge only
    # its supplied polynomial coefficients survive. Corners are exactly 0.
    boundary = dict(interior)
    for index in range(1, degree):
        boundary[degree-index, index, 0] = sides[0][index]
        boundary[0, degree-index, index] = sides[1][index]
        boundary[index, 0, degree-index] = sides[2][index]
    for (i,j,k), height in boundary.items():
        weight = math.comb(degree,i) * math.comb(degree-i,j) * float(height)
        for r in range(i+1):
            for s in range(i-r+1):
                coefficients[j+r,k+s] += weight * (-1)**(r+s) * math.comb(i,r) * math.comb(i-r,s)
    return coefficients


def _tensor_bezier(monomials, degree):
    # u**k = sum_i>=k choose(i,k)/choose(n,k) B^n_i(u), likewise for v.
    change = np.array([[math.comb(i,k)/math.comb(degree,k) if k<=i else 0.
                        for k in range(degree+1)] for i in range(degree+1)])
    return change @ monomials @ change.T


def _interior_constraints(origin,u,v,normal,heights,degree,points):
    if not points:
        return (), ()
    if not 1 <= len(points) <= 2:
        raise ValueError('Triangular Patch supports one or two named construction points.')
    frame = np.column_stack((u,v))
    inverse = np.linalg.pinv(frame)
    span = np.linalg.svd(frame,compute_uv=False)[-1]
    free = tuple((i,j,degree-i-j) for i in range(1,degree-1) for j in range(1,degree-i))
    if len(free) < len(points):
        raise ValueError('The selected triangular points cannot be constrained independently.')
    baseline = _triangle_monomials(heights,degree)
    stations, matrix, residual = [], [], []
    for point in points:
        if not isinstance(point,cad.Vector) or not all(math.isfinite(value) for value in tuple(point)):
            raise ValueError('Choose a finite construction point for Triangular Patch.')
        delta = np.array(tuple(point))-origin
        x,y = tuple(float(c) for c in inverse@delta)
        a = 1.-x-y
        if min(a,x,y) < .08:
            raise ValueError('Triangular Patch points must project at least 8% inside all three sides.')
        if any(math.hypot(x-px,y-py)<.08 for px,py in stations):
            raise ValueError('The selected triangular points cannot be constrained independently.')
        height = float(delta@normal)
        if abs(height) > span:
            raise ValueError('The selected triangular Patch exceeds its bounded height range.')
        stations.append((x,y))
        residual.append(height-np.polynomial.polynomial.polyval2d(x,y,baseline))
        matrix.append([math.comb(degree,i)*math.comb(degree-i,j)*a**i*x**j*y**k
                       for i,j,k in free])
    matrix = np.asarray(matrix)
    singular = np.linalg.svd(matrix,compute_uv=False)
    if singular[-1] < 1.e-7 or singular[0]/singular[-1] > 1.e4:
        raise ValueError('The selected triangular points cannot be constrained independently.')
    values = np.linalg.pinv(matrix,rcond=1.e-12)@np.asarray(residual)
    if (not np.all(np.isfinite(values)) or np.max(np.abs(values)) > span
            or np.max(np.abs(matrix@values-residual)) > _TOL*.25):
        raise ValueError('The selected triangular Patch exceeds its bounded height range.')
    return tuple(zip(free,values,strict=True)), tuple(stations)


def fit_triangular_point_patch(boundary, points, operation):
    from UI.model.surface_body import TWO_POINT_PATCH_KIND, SurfaceBody, TwoPointPatchBody

    if (not isinstance(boundary,SurfaceBody) or boundary.face.geom_type != cad.GeomType.BEZIER
            or len(boundary.face.edges()) != 3 or boundary.face.inner_wires()):
        raise ValueError('Choose an earlier native triangular Spatial Patch.')
    if len(points) != (2 if operation == TWO_POINT_PATCH_KIND else 1):
        raise ValueError('Triangular Patch supports one or two named construction points.')
    original = boundary.face
    result = triangular_spatial_patch(list(original.edges()),points=points).face
    if result.normal_at(.25,.25).dot(original.normal_at(.25,.25)) < 0.:
        result = cad.Face(TopoDS.Face_s(result.wrapped.Reversed()))
    errors = tuple(result.distance_to(cad.Vertex(*point)) for point in points)
    if any(not math.isfinite(error) or error > _TOL for error in errors):
        raise ValueError('Native triangular Patch could not verify an interior point constraint.')
    if operation == TWO_POINT_PATCH_KIND:
        return TwoPointPatchBody(result,operation,errors,max(errors))
    return SurfaceBody(result,operation)


def _point3(vector):
    return gp_Pnt(*(float(component) for component in vector))


def _support(origin, u, v, normal, monomials, degree, span):
    tensor = _tensor_bezier(monomials,degree)
    if not np.all(np.isfinite(tensor)) or np.max(np.abs(tensor)) > 16.*span:
        raise ValueError('The triangular Patch would require excessive polynomial extrapolation.')
    poles = TColgp_Array2OfPnt(1,degree+1,1,degree+1)
    for i in range(degree+1):
        for j in range(degree+1):
            point = origin+(i/degree)*u+(j/degree)*v+tensor[i,j]*normal
            poles.SetValue(i+1,j+1,_point3(point))
    return Geom_BezierSurface(poles)


def _trim_edge(control, start, end, support):
    array = TColgp_Array1OfPnt(1,len(control))
    uv = TColgp_Array1OfPnt2d(1,2)
    for index, point in enumerate(control,1):
        array.SetValue(index,_point3(point))
    uv.SetValue(1,gp_Pnt2d(*start))
    uv.SetValue(2,gp_Pnt2d(*end))
    builder = BRepBuilderAPI_MakeEdge(Geom_BezierCurve(array))
    if not builder.IsDone():
        raise ValueError('Could not build an exact triangular trim edge.')
    edge = builder.Edge()
    pcurve = Geom2d_BezierCurve(uv)
    topology = BRep_Builder()
    location = TopLoc_Location()
    topology.UpdateEdge(edge,pcurve,support,location,_TOL)
    topology.Range(edge,support,location,0.,1.)
    topology.SameRange(edge,True)
    topology.SameParameter(edge,True)
    return cad.Edge(edge)


def _trim_face(support, controls):
    edges = []
    for index, points in enumerate(controls):
        start = _UV_VERTICES[index]
        end = _UV_VERTICES[(index+1) % 3]
        edge = _trim_edge(points,start,end,support)
        # Independently compare the affine UV restriction with the authored
        # curve at more than the degree's number of distinct parameters.
        for t in np.linspace(0.,1.,2*len(points)+1):
            u, v = (float(a+(b-a)*t) for a,b in zip(start,end,strict=True))
            if support.Value(u,v).Distance(edge.geom_adaptor().Value(float(t))) > _TOL*.8:
                raise ValueError('The native triangular surface changed a selected boundary.')
        edges.append(edge)
    wire = cad.Wire(edges,sequenced=True)
    maker = BRepBuilderAPI_MakeFace(support,wire.wrapped,True)
    if not maker.IsDone():
        raise ValueError('Could not build the exact trimmed triangular Spatial Patch.')
    face = cad.Face(maker.Face())
    if (not BRepCheck_Analyzer(face.wrapped,True,False,True).IsValid()
            or not face.outer_wire().is_closed or len(face.edges()) != 3 or face.inner_wires()
            or not math.isfinite(face.area) or face.area <= _TOL):
        raise ValueError('Could not build the exact trimmed triangular Spatial Patch.')
    return face


def triangular_spatial_patch(edges, *, body_location=None, points=(), rail=None, rails=()):
    from UI.model.surface_body import (
        BOUNDARY_PATCH_KIND, SurfaceBody, _ordered_patch_boundary, _patch_display_normal,
    )

    if len(edges) != 3:
        raise ValueError('Triangular Spatial Patch needs three connected polynomial solid edges.')
    ordered = _ordered_patch_boundary(edges,polynomial=True)
    if rail is not None:
        if rails:
            raise ValueError('Choose one or two compatible triangular rails.')
        rails = (rail,)
    try:
        degree = max(_spline_degrees(ordered))
        if not 2 <= degree <= _MAX_DEGREE:
            raise ValueError('Triangular Spatial Patch requires polynomial edges of degree one to six.')
        degree = max(degree, len(points)+2) if points else degree
        if rails:
            if degree > 5:
                raise ValueError('Triangular Rail Patch needs degree at most five.')
            degree = max(3,degree)
        controls = []
        for edge in ordered:
            knots, control = _native_polynomial(edge,degree,_MAX_DEGREE+1)
            if len(knots) != 2*(degree+1) or len(control) != degree+1:
                raise ValueError('Triangular Spatial Patch needs one polynomial span per side.')
            controls.append(control)
        origin,u,v,normal,heights,span = _triangle_heights(controls,degree)
        interior, stations = _interior_constraints(origin,u,v,normal,heights,degree,points if not rails else ())
        monomials = _triangle_monomials(heights,degree,interior)
        support_degree = degree
        if rails:
            from UI.model.triangular_patch_rail import (
                triangular_rail_family, triangular_rail_point_polynomial, verify_triangular_rail,
            )
            monomials,traces = triangular_rail_family(rails,monomials,origin,u,v,normal,degree)
            monomials,stations = triangular_rail_point_polynomial(monomials,traces,origin,u,v,normal,points)
            support_degree = monomials.shape[0]-1
        support = _support(origin,u,v,normal,monomials,support_degree,span)
        if rails:
            for uu,vv,rail_poles in traces:
                verify_triangular_rail(support,uu,vv,rail_poles)
        face = _trim_face(support,controls)
        for (x,y), point in zip(stations,points,strict=True):
            if support.Value(x,y).Distance(point.to_pnt()) > _TOL:
                raise ValueError('Native triangular Patch could not verify an interior point constraint.')
        if face.normal_at(.25,.25).dot(_patch_display_normal(cad.Vector(tuple(normal)),body_location)) < 0.:
            face = cad.Face(TopoDS.Face_s(face.wrapped.Reversed()))
        return SurfaceBody(face,BOUNDARY_PATCH_KIND)
    except Standard_Failure as error:
        raise ValueError('Could not build the exact trimmed triangular Spatial Patch.') from error
