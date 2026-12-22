"""Endpoint handles on a certified simple profile and its named Extrude consumer.

This mode retains authored fit points, source span indices and the entire
native single boundary. The curve must remain globally monotone along the
endpoint chord; the closing line chain must form one simple complete wire.
No approximation or index-only profile fallback is accepted.
"""
import math
import numpy as np
import build123d as cad

from UI.model.curve_spans import native_curve
from UI.model.profiles import indexed_sketch_edges

MAX_CLOSURE_SEGMENTS=32
WORLD_TOL=2.e-6


def _closure_chain(entities,index):
    source=entities[index]
    ends=source['points'][0],source['points'][-1]
    segments=[]
    for i,entity in enumerate(entities):
        if i==index or entity.get('construction',False):
            continue
        if entity.get('type')!='line':
            raise ValueError('A profile tangent requires one fit spline and an exact straight closing chain.')
        points=entity.get('points',[])
        if not isinstance(points,list) or len(points)<2 or any(not isinstance(p,str) for p in points):
            raise ValueError('The closing chain needs persistent named endpoints.')
        segments.extend((i,ordinal,a,b) for ordinal,(a,b) in enumerate(zip(points,points[1:])))
    if not 1<=len(segments)<=MAX_CLOSURE_SEGMENTS:
        raise ValueError('Choose a single closed profile with up to 32 straight closing segments.')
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
        ordered.append((i,ordinal,a==current))
        current=other
        if current==ends[0] and remaining:
            raise ValueError('The profile contains an unrelated closing chain.')
    if current!=ends[0]:
        raise ValueError('The closing chain does not reach the other spline endpoint.')
    return ordered


def _monotone_curve_edges(sketch,index):
    tool=sketch.tools[index]
    points=np.asarray(tool.points,dtype=float)
    axis=points[-1]-points[0]
    length=np.linalg.norm(axis)
    if not math.isfinite(length) or length<=WORLD_TOL:
        raise ValueError('The spline endpoint chord is degenerate.')
    axis/=length
    edges=[edge for _,edge in indexed_sketch_edges(tool,tuple(sketch.plane.z_dir))]
    if len(edges)!=len(points)-1:
        raise ValueError('The fit profile has an unsupported span subdivision.')
    for edge in edges:
        if edge.geom_type!=cad.GeomType.BEZIER:
            raise ValueError('The profile spline must retain its exact native cubic spans.')
        curve,_,_=native_curve(edge)
        poles=np.asarray([curve.Pole(i).Coord() for i in range(1,curve.NbPoles()+1)])
        controls=np.diff(poles,axis=0)@axis
        if (curve.Degree()!=3 or curve.IsRational() or not np.isfinite(controls).all()
                or np.min(controls)<-WORLD_TOL*.01 or np.sum(controls)<=WORLD_TOL):
            raise ValueError('The tangent would reverse a spline span along the endpoint chord.')
    return edges


def certify_profile_tangent(sketch,entities,index,expected_key=None):
    if (len(sketch.profiles)!=1 or len(sketch.profile_keys)!=1
            or not isinstance(sketch.profile_keys[0],str)
            or expected_key is not None and sketch.profile_keys[0]!=expected_key
            or sketch.linked_edges or sketch.detached_edges):
        raise ValueError('The tangent edit requires one unambiguous original profile.')
    native_face=sketch.profiles[0]
    if native_face.inner_wires():
        raise ValueError('The simple fit profile cannot contain holes.')
    edges=_monotone_curve_edges(sketch,index)
    ordered=_closure_chain(entities,index)
    for i,ordinal,forward in ordered:
        by_segment=dict(indexed_sketch_edges(sketch.tools[i],tuple(sketch.plane.z_dir)))
        edge=by_segment.get(ordinal)
        if edge is None or edge.geom_type!=cad.GeomType.LINE:
            raise ValueError('A closing line segment is missing or changed type.')
        edges.append(edge if forward else edge.reversed())
    for first,second in zip(edges,edges[1:]+edges[:1]):
        if (first.position_at(1)-second.position_at(0)).length>WORLD_TOL:
            raise ValueError('The edited native boundary is not a continuous closed wire.')
    wire=cad.Wire(edges)
    if not wire.is_valid or not wire.is_closed or len(wire.edges())!=len(edges):
        raise ValueError('The tangent would invalidate the complete closed profile wire.')
    face=cad.Face(wire)
    perimeter=sum(edge.length for edge in edges)
    native_perimeter=sum(edge.length for edge in native_face.edges())
    if (not face.is_valid or face.area<=WORLD_TOL**2
            or abs(face.area-native_face.area)>max(WORLD_TOL,face.area*1.e-8)
            or abs(perimeter-native_perimeter)>max(WORLD_TOL,perimeter*1.e-8)):
        raise ValueError('The tangent would split or omit part of the original closed boundary.')
    return sketch.profile_keys[0]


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
