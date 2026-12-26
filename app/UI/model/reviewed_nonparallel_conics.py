"""Reviewed pair of exact intersections between two nonparallel finite analytic conics."""

import math

import build123d as cad
from OCP.gp import gp_Dir

from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.reviewed_circle_point import _owner


POINT_REVIEWED_NONPARALLEL_CONICS = 'point_reviewed_nonparallel_conics'
REVIEWED_NONPARALLEL_CONICS_ARCHIVE = 684
REVIEW_NONPARALLEL_CONICS = 'The two angled conic edges meet at two points. Choose the exact intersection to keep.'


def _analytical_conic(edge):
    from UI.model.construction_geometry import CONIC_POINT_EDGES, _conic_curve_and_frame

    if not isinstance(edge,cad.Edge) or edge.geom_type not in CONIC_POINT_EDGES or not edge.is_valid:
        raise ValueError('Select two valid finite circular or elliptical edges.')
    curve, frame, major, minor = _conic_curve_and_frame(edge)
    if not all(map(math.isfinite,(major,minor,curve.FirstParameter(),curve.LastParameter()))) or not 1.e-7 < minor <= major <= 1.e5:
        raise ValueError('The selected conic exceeds the reviewed intersection bounds.')
    if not 1.e-10 < curve.LastParameter()-curve.FirstParameter() <= math.tau+1.e-8:
        raise ValueError('The selected conic edge has no stable parameter range.')
    return curve,frame,major,minor


def _oriented_normal(frame, orientation):
    normal = cad.Vector(frame.Direction().Coord())
    if orientation is None:
        return normal
    if normal.cross(orientation).length > 1.e-7:
        raise ValueError('A reviewed conic edge lost its original oriented support.')
    return -normal if orientation.dot(normal) < 0. else normal


def reviewed_nonparallel_conic_branches(first,second,*, orientation=None):
    from UI.model.construction_geometry import _conic_plane_intersections

    data = [_analytical_conic(edge) for edge in (first,second)]
    frames = [d[1] for d in data]
    origins = [cad.Vector(frame.Location().Coord()) for frame in frames]
    normals = [_oriented_normal(frame, saved) for frame,saved in
               zip(frames,orientation if orientation is not None else (None,None),strict=True)]
    line = normals[0].cross(normals[1])
    if line.length < 1.e-6:
        raise ValueError('The two reviewed conic planes must be nonparallel.')
    direction = line.normalized()
    cuts = [cad.Plane(origins[index],z_dir=normals[index]) for index in (1,0)]
    roots = [_conic_plane_intersections(*entry,cut) for entry,cut in zip(data,cuts,strict=True)]
    pairs = []
    for p in roots[0]:
        for q in roots[1]:
            distance = (p-q).length
            if distance <= 2.e-8:
                center = (p+q)*.5
                marker = cad.Vertex(center)
                if max(first.distance_to(marker),second.distance_to(marker)) > 1.e-7:
                    raise ValueError('Could not verify both exact finite conic intersections.')
                pairs.append(center)
            elif distance <= 2.e-7:
                raise ValueError('The selected conic station match is numerically ambiguous.')
    if len(pairs) != 2 or (pairs[0]-pairs[1]).length <= 1.e-6:
        raise ValueError('The reviewed construction requires both exact intersections on the original finite edges.')
    return dict(zip((-1,1),sorted(pairs,key=lambda p:(p-origins[0]).dot(direction)),strict=True))


def _unit(v):
    return (isinstance(v,list) and len(v)==3 and all(type(x) in (int,float) and math.isfinite(x) for x in v)
            and math.isclose(sum(x*x for x in v),1.,abs_tol=1.e-8,rel_tol=0.))


def review_nonparallel_conics_parameters(source,shape,names,indices,branch):
    if (type(branch) is not int or branch not in (-1,1) or len(indices) != 2
            or indices[0] == indices[1]):
        raise ValueError('Choose an explicit pair of angled conics and intersection branch.')
    edges = shape.edges()
    if any(type(index) is not int or not 0 <= index < len(edges) for index in indices):
        raise ValueError('A reviewed conic edge is unavailable.')
    pair = [edges[i] for i in indices]
    point = reviewed_nonparallel_conic_branches(*pair)[branch]
    refs = [make_reference(source,shape,'edge',i,names,body_frame=True) for i in indices]
    if any(ref.get('version') != 3 or ref.get('body_frame') is not True for ref in refs):
        raise ValueError('Each reviewed conic edge needs one stable body identity.')
    normals=[]
    for edge,ref in zip(pair,refs,strict=True):
        ref['track_survivors']=False
        owner=_owner(shape,names,ref['body_id'])
        axis=_analytical_conic(edge)[1].Direction()
        normals.append(list(axis.Transformed(owner.location.inverse().wrapped.Transformation()).Coord()))
    return {'method':POINT_REVIEWED_NONPARALLEL_CONICS,'references':refs,'branch':branch,
            'local_branch_normals':normals},point


def build_reviewed_nonparallel_conics(kind,args,results,body_names):
    refs, branch, normals = args.get('references'),args.get('branch'),args.get('local_branch_normals')
    if (kind!='datum_point' or set(args)!={'method','references','branch','local_branch_normals'}
            or type(branch) is not int or branch not in (-1,1) or not isinstance(refs,list) or len(refs)!=2
            or not isinstance(normals,list) or len(normals)!=2 or not all(map(_unit,normals))):
        raise ValueError('Invalid reviewed pair of angled conics.')
    if any(not isinstance(ref,dict) or ref.get('kind')!='edge' or ref.get('version')!=3
           or ref.get('body_frame') is not True or ref.get('track_survivors') is not False for ref in refs):
        raise ValueError('Each reviewed conic edge needs one stable body identity.')
    edges, orientations = [], []
    for ref,normal in zip(refs,normals,strict=True):
        source=ref.get('feature_id')
        shape=results.get(source)
        if shape is None or not hasattr(shape,'edges'):
            raise ValueError('A reviewed conic edge is unavailable.')
        names=body_names.get(source)
        index=resolve_reference(ref,shape,source,tolerance=1.e-6,body_names=names)
        edges.append(shape.edges()[index])
        owner=_owner(shape,names,ref['body_id'])
        orientations.append(cad.Vector(gp_Dir(*normal).Transformed(owner.location.wrapped.Transformation()).Coord()))
    return reviewed_nonparallel_conic_branches(*edges,orientation=orientations)[branch]
