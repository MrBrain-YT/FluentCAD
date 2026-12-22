"""Exact first-contact Rib termination at certified convex round bodies.

For a monotone open curve, its in-plane extrusion strip is a graph
over the transverse coordinate. The finite sweep is then a solid
interval along each advancing ray. A convex target intersects each ray
in at most one interval. Cutting the sweep by that target must separate
the complete starting and trailing strips into distinct solid components.
This certifies the first-contact envelope without sampling the stop.
"""
import math

import build123d as cad
import numpy as np
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps

from UI.model.cylinder_translation_contact import certified_cylinder
from UI.model.hole_round_limit import _certified_frustum
from UI.model.parallel_sweep_native import _convert_edge
from UI.model.sketch_spline_polygon_closest import _rational_derivative
from UI.model.solid_sweep_linear import full_sphere_tool
from UI.model.solid_operations import _intersection_area

ROUND_RIB_STOP='exact_round_stop'
ROUND_RIB_STOP_ARCHIVE=361
CONVEX_RIB_WEB_STOP='exact_convex_stop'
CONVEX_RIB_WEB_STOP_ARCHIVE=370
_TOL=1.e-7


def round_rib_used(args):
    opts=args.get('reinforcement')
    if not isinstance(opts,dict) or ROUND_RIB_STOP not in opts:
        return False
    if opts[ROUND_RIB_STOP] is not True or args.get('to_next') is not True or 'target' not in opts:
        raise ValueError('Invalid exact round Rib To Next settings.')
    return True


def convex_reinforcement_used(args):
    opts=args.get('reinforcement')
    if not isinstance(opts,dict) or CONVEX_RIB_WEB_STOP not in opts:
        return False
    if (opts[CONVEX_RIB_WEB_STOP] is not True or args.get('to_next') is not True
            or 'target' not in opts or ROUND_RIB_STOP in opts):
        raise ValueError('Invalid exact convex Rib or Web To Next settings.')
    return True


def certified_round_stock(target):
    if not isinstance(target,cad.Solid) or not target.is_valid:
        return False
    if full_sphere_tool(target) is not None or certified_cylinder(target) is not None:
        return True
    cones=[face for face in target.faces() if face.geom_type==cad.GeomType.CONE]
    return len(cones)==1 and _certified_frustum(target,cones[0]) is not None


def certified_convex_planar_stock(target):
    """Certify a closed convex polyhedron from every native support plane.

    Every planar boundary face must support the entire solid on one
    side. In particular any reentrant face or through hole fails, not just
    a sampled ray. A valid single shell with all planar supporting faces
    is the boundary of the intersection of those halfspaces.
    """
    if not isinstance(target,cad.Solid) or not target.is_valid or len(target.shells())!=1:
        return False
    faces=tuple(target.faces())
    vertices=tuple(vertex.center() for vertex in target.vertices())
    if not 4<=len(faces)<=64 or not 4<=len(vertices)<=128:
        return False
    for face in faces:
        if face.geom_type!=cad.GeomType.PLANE or face.inner_wires() or face.area<=_TOL:
            return False
        if any(edge.geom_type!=cad.GeomType.LINE for edge in face.edges()):
            return False
        normal=face.normal_at().normalized()
        anchor=face.center()
        if any((v-anchor).dot(normal)>_TOL for v in vertices):
            return False
    return True


def certified_convex_stock(target):
    return certified_round_stock(target) or certified_convex_planar_stock(target)


def _monotone_curve(edge,transverse):
    if edge.is_closed or edge.length<=_TOL or not edge.is_valid:
        raise ValueError('Exact round Rib To Next requires an open monotone curve.')
    spans=_convert_edge(edge)
    if len(spans)>16:
        raise ValueError('Exact round Rib To Next supports at most sixteen native spans.')
    net=(edge.position_at(1.)-edge.position_at(0.)).dot(transverse)
    if abs(net)<=_TOL:
        raise ValueError('The Rib curve folds back across the advancing direction.')
    orient=1. if net>0. else -1.
    origin=edge.position_at(0.)
    for span in spans:
        weights=np.asarray(span.weights,dtype=float)
        numerator=np.asarray([(point-origin).dot(transverse)*orient for point in span.poles])*weights
        speeds=_rational_derivative(numerator,weights)
        if (not np.isfinite(speeds).all()
                or np.min(speeds)<-1.e-10*max(1.,float(np.max(np.abs(speeds))))
                or np.max(speeds)<=1.e-12):
            raise ValueError('The Rib curve folds back across the advancing direction.')
    return True


def _full_face(face,shape):
    area=_intersection_area(face,shape)
    return abs(area-face.area)<=max(_TOL,face.area*1.e-6)


def _disjoint_face(face,shape):
    return _intersection_area(face,shape)<=max(_TOL,face.area*1.e-7)


def _solid_pieces(shape):
    return tuple(shape.solids()) if shape is not None else ()


def exact_round_rib_limit(edge,normal,direction,thickness,start_offset,target,make_prism):
    if not certified_round_stock(target):
        raise ValueError('Exact round Rib To Next needs a complete solid sphere, cylinder or capped frustum.')
    return exact_convex_rib_limit(edge,normal,direction,thickness,start_offset,target,make_prism)


def _depth(start,direction,target):
    frame=cad.Plane(origin=start.center(),z_dir=direction)
    initial=frame.to_local_coords(start).bounding_box(optimal=True)
    bounds=frame.to_local_coords(target).bounding_box(optimal=True)
    if initial.max.Z>=bounds.min.Z-_TOL:
        raise ValueError('The complete profile must start ahead of and clear of the convex target.')
    depth=bounds.max.Z-initial.min.Z
    if not math.isfinite(depth) or not _TOL<depth<=1.e6:
        raise ValueError('Exact convex To Next exceeds its finite travel range.')
    return depth+max(1.e-5,depth*1.e-5)


def exact_convex_rib_limit(edge,normal,direction,thickness,start_offset,target,make_prism,*,directional=False):
    if directional:
        from UI.model.reinforcement_directional_limit import certified_directional_stock
        if not certified_directional_stock(target,direction):
            raise ValueError('The target is not a proven prism or turned solid with one material interval per advancing ray.')
    elif not certified_convex_stock(target):
        raise ValueError('Exact convex To Next requires a reviewed convex solid polyhedron, sphere, cylinder or frustum.')
    normal=cad.Vector(normal).normalized()
    direction=cad.Vector(direction).normalized()
    if abs(normal.dot(direction))>1.e-10 or not math.isfinite(thickness) or thickness<=_TOL:
        raise ValueError('Rib thickness and advancing direction must define a valid planar sweep.')
    transverse=normal.cross(direction).normalized()
    _monotone_curve(edge,transverse)
    start=cad.Face.extrude(edge.translate(normal*start_offset),normal*thickness)
    if not start.is_valid or start.area<=_TOL:
        raise ValueError('The advancing Rib strip is not valid.')
    depth=_depth(start,direction,target)
    trailing=start.translate(direction*depth)
    prism=make_prism(edge,normal,direction,thickness,depth,start_offset)
    if not prism.is_valid or prism.volume<=_TOL or len(prism.solids())!=1:
        raise ValueError('The finite advancing Rib must form one valid solid.')
    # The strip thickness times its projected transverse span times travel
    # is the exact interval-sweep volume; a self-overlap or invalid
    # projection cannot pass this independent native volume certificate.
    span=abs((edge.position_at(1.)-edge.position_at(0.)).dot(transverse))
    expected=span*thickness*depth
    tolerance=max(_TOL,expected*1.e-7)
    if abs(prism.volume-expected)>tolerance:
        raise ValueError('The advancing Rib lost its complete transverse profile.')
    return _partition_first_contact(prism,start,trailing,target,tolerance)


def exact_convex_web_limit(profile,direction,target,*,directional=False):
    if directional:
        from UI.model.reinforcement_directional_limit import certified_directional_stock
        if not certified_directional_stock(target,direction):
            raise ValueError('The target is not a proven prism or turned solid with one material interval per advancing ray.')
    elif not certified_convex_stock(target):
        raise ValueError('Exact convex To Next requires a reviewed convex solid polyhedron, sphere, cylinder or frustum.')
    direction=cad.Vector(direction).normalized()
    if (profile.geom_type!=cad.GeomType.PLANE or not profile.is_valid or profile.area<=_TOL
            or abs(profile.normal_at().dot(direction))<1.-1.e-10):
        raise ValueError('Exact convex Web requires a valid planar wall profile and its normal.')
    depth=_depth(profile,direction,target)
    trailing=profile.translate(direction*depth)
    prism=cad.Solid.extrude(profile,direction*depth)
    expected=profile.area*depth
    tolerance=max(_TOL,expected*1.e-7)
    if (not prism.is_valid or len(prism.solids())!=1 or abs(prism.volume-expected)>tolerance):
        raise ValueError('The advancing Web lost its complete planar profile.')
    return _partition_first_contact(prism,profile,trailing,target,tolerance)


def _adaptive_volume(solid):
    props=GProp_GProps()
    error=BRepGProp.VolumeProperties_s(solid.wrapped,props,1.e-10,True,False)
    value=props.Mass()
    if not math.isfinite(error) or not 0.<=error<=1.e-8 or not math.isfinite(value) or value<=0.:
        raise ValueError('Could not verify the native convex partition volume.')
    return value


def _partition_first_contact(prism,start,trailing,target,tolerance):
    # Some OCCT boolean paths update tolerances of shared support edges.
    # Isolate the reviewed target before using it as a cutting argument.
    copier=BRepBuilderAPI_Copy(target.wrapped,True,False)
    if not copier.IsDone():
        raise ValueError('Could not isolate the reviewed convex target.')
    target=cad.Solid(copier.Shape())
    try:
        remainder=prism.cut(target)
        front_back=_solid_pieces(remainder)
        contact=_solid_pieces(prism.intersect(target))
    except RuntimeError as exc:
        raise ValueError('Could not construct the native convex To Next stop.') from exc
    if (len(front_back)!=2 or len(contact)!=1
            or any(not part.is_valid or part.volume<=_TOL for part in (*front_back,*contact))):
        raise ValueError('The convex target must fully separate the advancing profile.')
    error=abs(sum(part.volume for part in (*front_back,*contact))-prism.volume)
    if error>tolerance:
        # Default kernel quadrature occasionally differs across spherical
        # and cylindrical trimmed faces. Verify adaptively rather than
        # weakening the volume-conservation threshold.
        error=abs(sum(_adaptive_volume(part) for part in (*front_back,*contact))-_adaptive_volume(prism))
        if error>tolerance:
            raise ValueError('The convex partition did not preserve the complete advancing volume.')
    starts=[part for part in front_back if _full_face(start,part) and _disjoint_face(trailing,part)]
    ends=[part for part in front_back if _full_face(trailing,part) and _disjoint_face(start,part)]
    if len(starts)!=1 or len(ends)!=1 or starts[0].is_same(ends[0]):
        raise ValueError('The convex target must cover the full advancing profile, not only part of it.')
    front=starts[0]
    # At least one real contact surface must belong to the certified target;
    # all interfaces are native BREP intersections, not a sampled mesh.
    interfaces=[]
    for face in front.faces():
        if _full_face(face,target):
            interfaces.append(face)
    if not interfaces or sum(face.area for face in interfaces)<=_TOL:
        raise ValueError('The advancing profile did not retain a native stopping surface.')
    if sum(part.volume for part in _solid_pieces(front.intersect(target)))>tolerance:
        raise ValueError('The advancing profile exceeded its first-contact stop.')
    return front
