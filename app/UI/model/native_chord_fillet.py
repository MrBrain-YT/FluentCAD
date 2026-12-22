"""Constant chord on an exact planar cap / native extruded polynomial rim."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
from OCP.TopoDS import TopoDS
from OCP.TopAbs import TopAbs_FACE

from UI.model.fillet_radius_law import native_radius_endpoints,native_radius_bound

NATIVE_CHORD='native_chord'
NATIVE_CHORD_ARCHIVE=357


def native_chord_used(args):
    used=False
    for group in args.get('edge_groups') or ():
        if isinstance(group,dict) and NATIVE_CHORD in group:
            if (group[NATIVE_CHORD] is not True or 'chord_length' not in group or
                    group.get('end_radius') is not None or 'circular_chord' in group):
                raise ValueError('Invalid native chord Fillet selection.')
            used=True
    return used


@dataclass(frozen=True)
class NativeChordRim:
    source_edge: object
    plane: object
    wall: object
    radius: float
    chord: float


def native_chord_rim(shape,edge,supports,chord):
    if len(supports)!=2:
        raise ValueError('Native chord length requires one planar cap and an orthogonal extruded wall.')
    planar=[face for face in supports if face.geom_type==cad.GeomType.PLANE]
    extruded=[face for face in supports if face.geom_type in (cad.GeomType.EXTRUSION,cad.GeomType.CYLINDER)]
    if len(planar)!=1 or len(extruded)!=1:
        raise ValueError('Native chord length requires one planar cap and an orthogonal extruded wall.')
    cap,wall=planar[0],extruded[0]
    plane=cad.Plane(cap)
    adaptor=BRepAdaptor_Surface(wall.wrapped,True)
    if wall.geom_type==cad.GeomType.CYLINDER:
        if edge.geom_type!=cad.GeomType.CIRCLE:
            raise ValueError('Native circular chord needs a cylindrical wall.')
        direction=cad.Vector(adaptor.Cylinder().Axis().Direction().Coord())
    else:
        direction=cad.Vector(adaptor.Direction().Coord())
    if abs(direction.dot(plane.z_dir))<1.-1.e-10:
        raise ValueError('Native chord length requires one planar cap and an orthogonal extruded wall.')
    radius=chord/math.sqrt(2.)
    if edge.geom_type==cad.GeomType.CIRCLE:
        if edge.is_closed:
            raise ValueError('Use Circular Chord for a complete circular rim.')
        bound=.8*edge.radius
    else:
        mode='ellipse' if edge.geom_type==cad.GeomType.ELLIPSE else 'polynomial'
        if not (mode=='ellipse' and edge.is_closed):
            native_radius_endpoints(shape,edge,mode)
        bound=native_radius_bound(edge,mode)
    if radius>=bound:
        raise ValueError('The chord length exceeds the certified curvature clearance of the selected edge.')
    # The boundary is in the cap plane, and the extrusion direction is
    # its normal. Thus all cross sections of these supports have an exact
    # ninety-degree angle, even on an elliptic or polynomial edge.
    for fraction in (0.,.2,.4,.6,.8,1.):
        point=edge.position_at(fraction)
        if abs((point-plane.origin).dot(plane.z_dir))>1.e-7:
            raise ValueError('The selected native edge is not on the planar cap.')
    return NativeChordRim(edge,cap,wall,radius,chord)


def _generated_blend(builder,rim,result):
    faces=[]
    for generated in builder.Generated(rim.source_edge.wrapped):
        if generated.ShapeType()!=TopAbs_FACE:
            continue
        if any(face.wrapped.IsSame(generated) for face in result.faces()):
            faces.append(cad.Face(TopoDS.Face_s(generated)))
    if not faces:
        raise ValueError('The native chord fillet has no generated blend face.')
    return faces


def _normal_section(blend_faces,point,tangent,radius):
    plane=cad.Plane(point,z_dir=tangent)
    extent=4.*radius
    section_face=cad.Face.make_rect(extent,extent,plane)
    nearby=[]
    for face in blend_faces:
        operation=BRepAlgoAPI_Section(face.wrapped,section_face.wrapped,False)
        operation.Approximation(True)
        operation.Build()
        if not operation.IsDone() or operation.Shape().IsNull():
            raise ValueError('Could not inspect the generated native chord section.')
        for part in cad.Compound(operation.Shape()).edges():
            if (part.is_valid and not part.is_closed and part.length>1.e-7 and
                    max((part.position_at(t)-point).length for t in (0.,.5,1.))<=1.5*radius):
                nearby.append(part)
    if len(nearby)!=1:
        raise ValueError('The generated native chord section is missing or ambiguous.')
    return nearby[0]


def verify_native_chord(builder,result,rim):
    """Independently inspect the actual generated cross sections.

    The exact orthogonal extrusion proof determines the radius; the
    native kernel must also return matching section endpoints on both
    original supports and quarter-circle witnesses, not merely a solid.
    """
    blend=_generated_blend(builder,rim,result)
    edge,cap,wall,rad=rim.source_edge,rim.plane,rim.wall,rim.radius
    tolerance=max(2.e-5,rad*2.e-4)
    for station in (.16,.35,.55,.72,.86):
        point=edge.position_at(station)
        tangent=edge.tangent_at(station).normalized()
        section=_normal_section(blend,point,tangent,rad)
        a,b=section.position_at(0.),section.position_at(1.)
        cap_error=lambda p:cad.Vertex(*p).distance_to(cap)
        wall_error=lambda p:cad.Vertex(*p).distance_to(wall)
        if min(max(cap_error(a),wall_error(b)),max(cap_error(b),wall_error(a)))>tolerance:
            raise ValueError('The native chord section does not terminate on both original supports.')
        if (abs((a-b).length-rim.chord)>tolerance or
                max(abs((a-point).length-rad),abs((b-point).length-rad))>tolerance):
            raise ValueError('The generated native fillet does not match the requested chord.')
        center=a+b-point
        for t in (.15,.35,.5,.65,.85):
            if abs((section.position_at(t)-center).length-rad)>tolerance:
                raise ValueError('The native chord section is not the expected constant-radius arc.')
