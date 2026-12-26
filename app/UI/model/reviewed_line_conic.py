"""Explicit signed branch for two transverse crossings of a finite line and conic."""
import math

import build123d as cad
from OCP.gp import gp_Dir

from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.reviewed_circle_point import _owner


POINT_REVIEWED_LINE_CONIC = 'point_reviewed_line_conic'
REVIEWED_LINE_CONIC_ARCHIVE = 683
REVIEW_LINE_CONIC = 'The straight and curved edges meet at two points. Choose the exact intersection to keep.'


def _ordered(first,second):
    from UI.model.construction_geometry import CONIC_POINT_EDGES

    if not all(isinstance(edge,cad.Edge) and edge.is_valid for edge in (first,second)):
        raise ValueError('Choose two different valid finite edges.')
    if first.geom_type != cad.GeomType.LINE:
        first,second = second,first
    if first.geom_type != cad.GeomType.LINE or second.geom_type not in CONIC_POINT_EDGES:
        raise ValueError('Select one straight edge and one circular or elliptical edge.')
    return first,second


def _line_axis(line):
    a,b = (line.position_at(t) for t in (0.,1.))
    delta = b-a
    if not math.isfinite(delta.length) or delta.length <= 1.e-7:
        raise ValueError('Choose two nondegenerate finite edges.')
    return a,delta.normalized()


def reviewed_line_conic_branches(first,second,*, orientation=None):
    from UI.model.construction_geometry import _conic_curve_and_frame, _conic_plane_intersections

    line,conic = _ordered(first,second)
    origin,direction = _line_axis(line)
    curve, frame, major, minor = _conic_curve_and_frame(conic)
    normal = direction.cross(cad.Vector(frame.Direction().Coord()))
    if normal.length < .5:
        normal = direction.cross(cad.Vector(frame.XDirection().Coord()))
    if normal.length <= 1.e-9 or not 1.e-7 < minor <= major <= 1.e5:
        raise ValueError('The selected conic exceeds the reviewed intersection bounds.')
    cut = cad.Plane(origin,z_dir=normal.normalized())
    results = [point for point in _conic_plane_intersections(curve,frame,major,minor,cut)
               if line.distance_to(cad.Vertex(point)) <= 1.e-8 and conic.distance_to(cad.Vertex(point)) <= 1.e-8]
    if len(results) != 2 or (results[0]-results[1]).length <= 1.e-6:
        raise ValueError('The reviewed construction requires both exact intersections on the original finite edges.')
    if orientation is not None:
        if direction.cross(orientation).length > 1.e-7:
            raise ValueError('The reviewed straight edge lost its original oriented support.')
        if direction.dot(orientation) < 0.:
            direction = -direction
    return dict(zip((-1,1),sorted(results,key=lambda p:(p-origin).dot(direction)),strict=True))


def review_line_conic_parameters(source,shape,names,indices,branch):
    if (type(branch) is not int or branch not in (-1,1) or len(indices) != 2
            or indices[0] == indices[1]):
        raise ValueError('Choose an explicit straight and conic intersection branch.')
    edges = shape.edges()
    if any(type(index) is not int or not 0 <= index < len(edges) for index in indices):
        raise ValueError('A reviewed model edge is unavailable.')
    indices = sorted(indices,key=lambda i:edges[i].geom_type != cad.GeomType.LINE)
    line,conic = _ordered(*(edges[i] for i in indices))
    point = reviewed_line_conic_branches(line,conic)[branch]
    refs = [make_reference(source,shape,'edge',i,names,body_frame=True) for i in indices]
    if any(ref.get('version') != 3 or ref.get('body_frame') is not True for ref in refs):
        raise ValueError('Each reviewed edge needs one stable body identity.')
    for reference in refs:
        reference['track_survivors'] = False
    owner = _owner(shape,names,refs[0]['body_id'])
    direction = _line_axis(line)[1]
    local = gp_Dir(*tuple(direction)).Transformed(owner.location.inverse().wrapped.Transformation())
    return {'method':POINT_REVIEWED_LINE_CONIC,'references':refs,'branch':branch,
            'local_branch_direction':list(local.Coord())},point


def build_reviewed_line_conic(kind,args,results,body_names):
    refs, branch, direction = args.get('references'),args.get('branch'),args.get('local_branch_direction')
    if (kind != 'datum_point' or set(args) != {'method','references','branch','local_branch_direction'}
            or type(branch) is not int or branch not in (-1,1) or not isinstance(refs,list) or len(refs) != 2
            or not isinstance(direction,list) or len(direction) != 3
            or any(type(v) not in (int,float) or not math.isfinite(v) for v in direction)
            or not math.isclose(sum(v*v for v in direction),1.,abs_tol=1.e-8,rel_tol=0.)):
        raise ValueError('Invalid reviewed straight and conic branch recipe.')
    if any(not isinstance(ref,dict) or ref.get('kind') != 'edge' or ref.get('version') != 3
           or ref.get('body_frame') is not True or ref.get('track_survivors') is not False for ref in refs):
        raise ValueError('Each reviewed edge needs one stable body identity.')
    edges = []
    orientation = None
    for i,ref in enumerate(refs):
        source=ref.get('feature_id')
        shape=results.get(source)
        if shape is None or not hasattr(shape,'edges'):
            raise ValueError('A reviewed model edge is unavailable.')
        names=body_names.get(source)
        index=resolve_reference(ref,shape,source,tolerance=1.e-6,body_names=names)
        edge=shape.edges()[index]
        if i == 0:
            if edge.geom_type != cad.GeomType.LINE:
                raise ValueError('The original straight edge is missing.')
            owner=_owner(shape,names,ref['body_id'])
            orientation=cad.Vector(gp_Dir(*direction).Transformed(owner.location.wrapped.Transformation()).Coord())
        edges.append(edge)
    return reviewed_line_conic_branches(*edges,orientation=orientation)[branch]
