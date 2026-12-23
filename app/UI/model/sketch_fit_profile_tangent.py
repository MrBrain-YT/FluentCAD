"""Fit-point handles on a certified simple profile and its named Extrude consumer.

This mode retains authored fit points, source span indices and the entire
native single boundary. The curve must remain globally monotone along the
endpoint chord; the closing chain must form one simple complete native wire.
No approximation or index-only profile fallback is accepted.
"""
import math
import numpy as np
import build123d as cad

from OCP.BOPAlgo import BOPAlgo_ArgumentAnalyzer
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.GeomConvert import GeomConvert_BSplineCurveToBezierCurve
from OCP.Standard import Standard_Failure

from UI.model.curve_spans import native_curve
from UI.model.fit_profile_apertures import (
    build_native_fit_region, exact_fit_profile_key, is_fit_aperture, named_fit_aperture_wires,
)
from UI.model.profiles import indexed_sketch_edges
from UI.model.split_face_review import native_face_area

MAX_CLOSURE_SEGMENTS=32
WORLD_TOL=2.e-6


_BOUNDARY_CURVES = {
    'line': (cad.GeomType.LINE,),
    'arc': (cad.GeomType.CIRCLE,),
    'spline': (cad.GeomType.BEZIER,),
    'fit_spline': (cad.GeomType.BEZIER, cad.GeomType.BSPLINE),
}


def _declared_boundary_segments(entity):
    kind = entity.get('type')
    points = entity.get('points', [])
    if (kind not in _BOUNDARY_CURVES or not isinstance(points, list)
            or not all(isinstance(point, str) and point for point in points)
            or len(set(points)) != len(points) or entity.get('curve_spans') or entity.get('fit_closed')):
        raise ValueError('The profile boundary needs open curves with persistent named endpoints.')
    if kind == 'arc' and len(points) == 3:
        return ((points[0], points[1]),)
    if kind == 'spline' and len(points) == 4:
        return ((points[0], points[-1]),)
    if kind == 'line' and len(points) >= 2 or kind == 'fit_spline' and len(points) >= 3:
        return tuple(zip(points[:-1], points[1:], strict=True))
    raise ValueError('A closing curve has the wrong named point layout.')


def _closure_chain(entities,index):
    source=entities[index]
    ends=source['points'][0],source['points'][-1]
    segments=[]
    for i,entity in enumerate(entities):
        if i==index or entity.get('construction',False) or is_fit_aperture(entity):
            continue
        segments.extend((i, ordinal, a, b)
                        for ordinal, (a, b) in enumerate(_declared_boundary_segments(entity)))
    if not 1<=len(segments)<=MAX_CLOSURE_SEGMENTS:
        raise ValueError('Choose a single closed profile with up to 32 native closing segments.')
    remaining=list(segments)
    ordered=[]
    current=ends[1]
    seen={current}
    while remaining:
        choices=[segment for segment in remaining if current in segment[2:]]
        if len(choices)!=1:
            raise ValueError('The profile closing chain is branched, disconnected or ambiguous.')
        segment=choices[0]
        remaining.remove(segment)
        i,ordinal,a,b=segment
        other=b if a==current else a
        if other in seen:
            raise ValueError('The closing chain revisits a vertex.')
        seen.add(other)
        ordered.append((i, ordinal, a, b, a == current))
        current=other
        if current==ends[0] and remaining:
            raise ValueError('The profile contains an unrelated closing chain.')
    if current!=ends[0]:
        raise ValueError('The closing chain does not reach the other spline endpoint.')
    return ordered


def _minimum_cubic_progress(controls):
    """Exact minimum of the cubic's quadratic chord derivative, up to scale."""
    if len(controls) != 3 or not np.isfinite(controls).all():
        raise ValueError('A native cubic fit span has invalid chord derivatives.')
    start, middle, end = map(float, controls)
    lower = min(start, end)
    bend = start - 2. * middle + end
    if bend > 0.:
        t = (start - middle) / bend
        if 0. < t < 1.:
            a = (1. - t) * start + t * middle
            b = (1. - t) * middle + t * end
            lower = min(lower, (1. - t) * a + t * b)
    return lower


def prove_fit_chord_progress(edges, points):
    points=np.asarray(points,dtype=float)
    axis=points[-1]-points[0]
    length=np.linalg.norm(axis)
    if not math.isfinite(length) or length<=WORLD_TOL:
        raise ValueError('The spline endpoint chord is degenerate.')
    axis/=length
    if len(edges)!=len(points)-1:
        raise ValueError('The fit profile has an unsupported span subdivision.')
    for edge in edges:
        if edge.geom_type not in (cad.GeomType.BEZIER, cad.GeomType.BSPLINE):
            raise ValueError('The profile spline must retain its exact native cubic spans.')
        curve, first, last = native_curve(edge)
        if curve.Degree() != 3 or curve.IsRational() or not edge.is_forward:
            raise ValueError('The profile spline must retain its directed polynomial cubic spans.')
        if edge.geom_type == cad.GeomType.BSPLINE:
            # Compact handle bases add internal knots, not authored
            # fit-point edges. Certify each exact restricted cubic
            # without splitting the reviewed topological profile key.
            converter = GeomConvert_BSplineCurveToBezierCurve(curve, first, last, 1.e-10)
            count = converter.NbArcs()
            if not 1 <= count <= 8:
                raise ValueError('The fit profile has an unsupported native knot subdivision.')
            cubics = tuple(converter.Arc(i) for i in range(1, count + 1))
        else:
            cubics = (curve,)
        length_along_chord = 0.
        for cubic in cubics:
            poles = np.asarray([cubic.Pole(i).Coord() for i in range(1, cubic.NbPoles() + 1)])
            controls = np.diff(poles, axis=0) @ axis
            if _minimum_cubic_progress(controls) < -WORLD_TOL *.01:
                raise ValueError('The tangent would reverse a spline span along the endpoint chord.')
            length_along_chord += float(np.sum(controls))
        if length_along_chord <= WORLD_TOL:
            raise ValueError('The tangent would collapse a spline span along the endpoint chord.')
    return edges


def _monotone_curve_edges(sketch,index):
    tool=sketch.tools[index]
    edges=[edge for _,edge in indexed_sketch_edges(tool,tuple(sketch.plane.z_dir))]
    return prove_fit_chord_progress(edges, tool.points)


def _closing_edges(sketch, entities, chain):
    geometry = {}
    for index, segment, first, last, forward in chain:
        tool = sketch.tools[index]
        if index not in geometry:
            if getattr(tool, 'corner_limits', None):
                raise ValueError('The closing curve has an unsupported corner trim.')
            geometry[index] = dict(indexed_sketch_edges(tool, tuple(sketch.plane.z_dir)))
        edge = geometry[index].get(segment)
        types = _BOUNDARY_CURVES[entities[index]['type']]
        if edge is None or edge.geom_type not in types or edge.is_closed or not edge.is_forward:
            raise ValueError('A closing native segment is missing or changed type or direction.')
        for station, name in ((0., first), (1., last)):
            point = sketch.constraint_status.points.get(name)
            if point is None:
                raise ValueError('A closing curve lost an authored endpoint.')
            target = sketch.plane.from_local_coords(cad.Vector(float(point[0]), float(point[1]), 0.))
            if (edge.position_at(station) - cad.Vector(target)).length > WORLD_TOL:
                raise ValueError('A closing curve no longer meets its exact named endpoint.')
        yield edge if forward else edge.reversed()


def _prove_simple_native_loop(face):
    # The geometric check uses a detached copy: a kernel contact probe
    # cannot change any tolerances on the reviewed sketch or its consumer.
    try:
        copy = BRepBuilderAPI_Copy(face.wrapped, True, False)
        if not copy.IsDone() or copy.Shape().IsNull():
            raise ValueError('Could not isolate the closing curves for a native intersection check.')
        analysis = BOPAlgo_ArgumentAnalyzer()
        analysis.SetShape1(copy.Shape())
        analysis.SelfInterMode = True
        analysis.StopOnFirstFaulty = True
        analysis.SetRunParallel(False)
        analysis.Perform()
        if analysis.HasFaulty():
            raise ValueError('The curved closing boundary would touch or intersect itself.')
    except Standard_Failure as error:
        raise ValueError('Could not certify the complete curved profile boundary.') from error


def certify_profile_tangent(sketch,entities,index,expected_key=None):
    if sketch.linked_edges or sketch.detached_edges:
        raise ValueError('The tangent edit requires one unambiguous original native profile.')
    holes = named_fit_aperture_wires(sketch, entities)
    edges=_monotone_curve_edges(sketch,index)
    closing = tuple(_closing_edges(sketch, entities, _closure_chain(entities, index)))
    edges.extend(closing)
    for first,second in zip(edges,edges[1:]+edges[:1]):
        if (first.position_at(1)-second.position_at(0)).length>WORLD_TOL:
            raise ValueError('The edited native boundary is not a continuous closed wire.')
    wire=cad.Wire(edges)
    if not wire.is_valid or not wire.is_closed or len(wire.edges())!=len(edges):
        raise ValueError('The tangent would invalidate the complete closed profile wire.')
    face=cad.Face(wire)
    if any(edge.geom_type != cad.GeomType.LINE for edge in closing):
        _prove_simple_native_loop(face)
    if not face.is_valid or native_face_area(face) <= WORLD_TOL**2:
        raise ValueError('The tangent would collapse the complete native profile.')
    region = build_native_fit_region(face, holes)
    # The adaptive area comparison accepts equivalent native wires
    # despite different default integration partitions across new knots.
    return exact_fit_profile_key(sketch, region, holes, expected_key)


def validate_profile_consumers(graph,sketch_id,key):
    from UI.model.feature_graph import feature_dependencies
    for step in graph.features:
        if step.id==sketch_id or sketch_id not in feature_dependencies(step):
            continue
        params=step.parameters
        if (step.kind!='extrude' or step.input_id!=sketch_id or 'profiles' in params
                or params.get('profile_key')!=key or params.get('operation','new_body')!='new_body'
                or 'curves' in params or 'profile_faces' in params):
            raise ValueError('The fitted profile has an unsupported dependent operation.')
        if step.id not in graph.results:
            raise ValueError('The dependent Extrude must be rebuilt before changing the tangent.')
