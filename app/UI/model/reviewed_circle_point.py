"""Explicit signed branch for two transverse crossings of finite circular edges."""

import math

import build123d as cad
from OCP.gp import gp_Dir

from UI.model.geometry_references import make_reference, resolve_reference


POINT_REVIEWED_CIRCLE_PAIR = 'point_reviewed_circle_pair'
REVIEWED_CIRCLE_PAIR_ARCHIVE = 682
REVIEW = 'These circular edges meet at two points. Choose the exact intersection to keep.'


def circular_intersection_branches(first,second,*, orientation=None):
    from UI.model.construction_geometry import _conic_curve_and_frame, _conic_plane_intersections

    if (not all(isinstance(edge,cad.Edge) and edge.geom_type == cad.GeomType.CIRCLE and edge.is_valid
                for edge in (first,second)) or first.is_same(second)):
        raise ValueError('Choose two different finite circular edges.')
    curve, frame, radius, _ = _conic_curve_and_frame(first)
    _, other_frame, other_radius, _ = _conic_curve_and_frame(second)
    a,b = (cad.Vector(f.Location().Coord()) for f in (frame,other_frame))
    normal, other = (cad.Vector(f.Direction().Coord()) for f in (frame,other_frame))
    geometry_scale = max(radius,other_radius,1.)
    tol = max(1.e-8,64.*math.ulp(max(geometry_scale,*(abs(x) for x in (*a,*b)))))
    if not all(math.isfinite(x) for x in (*a,*b,radius,other_radius)) or tol > 1.e-5:
        raise ValueError('The selected circles exceed the reviewed intersection bounds.')
    relative = b-a
    height = relative.dot(normal)
    if normal.cross(other).length > 1.e-10 or abs(height) > tol:
        raise ValueError('The two reviewed circular edges must share a plane.')
    lateral = relative - height*normal
    distance = lateral.length
    if distance <= 8.*tol:
        raise ValueError('Coincident circular supports do not define two stable intersections.')
    direction = lateral / distance
    station = .5 * (distance + (radius-other_radius)*(radius+other_radius)/distance)
    if not math.isfinite(station) or radius-abs(station) <= 8.*tol:
        raise ValueError('The selected circular edges have no stable transverse branch pair.')
    cut = cad.Plane(a+direction*station,z_dir=direction)
    across = normal.cross(direction)
    if orientation is not None:
        if normal.cross(orientation).length > 1.e-7:
            raise ValueError('The reviewed first circular edge lost its original oriented support.')
        if normal.dot(orientation) < 0.:
            across = -across
    result = {}
    for point in _conic_plane_intersections(curve,frame,radius,radius,cut):
        if second.distance_to(cad.Vertex(point)) > tol:
            continue
        side = (point-a).dot(across)
        if abs(side) <= 8.*tol:
            raise ValueError('The selected circular edges have no stable transverse branch pair.')
        sign = -1 if side < 0. else 1
        if sign in result:
            raise ValueError('The selected circular branches cannot be distinguished.')
        result[sign] = point
    if set(result) != {-1,1}:
        raise ValueError('The reviewed construction requires both exact intersections on the original finite edges.')
    return result


def reviewed_circle_point(first,second,branch):
    if type(branch) is not int or branch not in (-1,1):
        raise ValueError('Choose an explicit circular intersection branch.')
    return circular_intersection_branches(first,second)[branch]

def _local_normal(edge, location):
    native = edge.geom_adaptor().Circle().Axis().Direction()
    local = native.Transformed(location.inverse().wrapped.Transformation())
    return list(local.Coord())


def _owner(shape,names,identity):
    if not isinstance(names,(list,tuple)) or not isinstance(identity,str) or not identity:
        raise ValueError('The reviewed circular edge lost its original body.')
    matches = [i for i,name in enumerate(names) if name == identity]
    bodies = shape.solids()
    if len(matches) != 1 or matches[0] >= len(bodies):
        raise ValueError('The reviewed circular edge lost its original body.')
    return bodies[matches[0]]


def review_circle_branch_parameters(source,shape,names,indices,branch):
    if len(indices) != 2 or indices[0] == indices[1]:
        raise ValueError('Choose two different finite circular edges.')
    edges = shape.edges()
    if any(type(index) is not int or not 0 <= index < len(edges) for index in indices):
        raise ValueError('A reviewed circular edge is unavailable.')
    first,second = (edges[i] for i in indices)
    point = reviewed_circle_point(first,second,branch)
    refs = [make_reference(source,shape,'edge',i,names,body_frame=True) for i in indices]
    if any(ref.get('version') != 3 or ref.get('body_frame') is not True for ref in refs):
        raise ValueError('Each reviewed circular edge needs one stable body identity.')
    for reference in refs:
        reference['track_survivors'] = False
    owner = _owner(shape,names,refs[0]['body_id'])
    normal = _local_normal(first,owner.location)
    return {'method':POINT_REVIEWED_CIRCLE_PAIR,'references':refs,'branch':branch,'local_branch_normal':normal},point


def build_reviewed_circle_point(kind,args,results,body_names):
    refs, branch, normal = args.get('references'),args.get('branch'),args.get('local_branch_normal')
    if (kind != 'datum_point' or set(args) != {'method','references','branch','local_branch_normal'}
            or type(branch) is not int or branch not in (-1,1) or not isinstance(refs,list) or len(refs) != 2
            or not isinstance(normal,list) or len(normal) != 3
            or any(type(v) not in (int,float) or not math.isfinite(v) for v in normal)
            or not math.isclose(sum(v*v for v in normal),1.,abs_tol=1.e-8,rel_tol=0.)):
        raise ValueError('Invalid reviewed circular branch recipe.')
    if any(not isinstance(ref,dict) or ref.get('kind') != 'edge' or ref.get('version') != 3
           or ref.get('body_frame') is not True or ref.get('track_survivors') is not False for ref in refs):
        raise ValueError('Each reviewed circular edge needs one stable body identity.')
    edges = []
    orientation = None
    for i,ref in enumerate(refs):
        source = ref.get('feature_id')
        shape = results.get(source)
        if shape is None or not hasattr(shape,'edges'):
            raise ValueError('A reviewed circular edge is unavailable.')
        names = body_names.get(source)
        index = resolve_reference(ref,shape,source,tolerance=1.e-6,body_names=names)
        edges.append(shape.edges()[index])
        if i == 0:
            owner = _owner(shape,names,ref['body_id'])
            orientation = cad.Vector(gp_Dir(*normal).Transformed(owner.location.wrapped.Transformation()).Coord())
    return circular_intersection_branches(*edges,orientation=orientation)[branch]
