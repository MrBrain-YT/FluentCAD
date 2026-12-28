"""Build a replayable four-edge slot in a finite extrusion's native chart."""
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire
from OCP.BRepLib import BRepLib
from OCP.GCE2d import GCE2d_MakeSegment
from OCP.Geom2d import Geom2d_Circle
from OCP.Standard import Standard_Failure
from OCP.TopAbs import TopAbs_FORWARD
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Ax2d, gp_Dir2d, gp_Pnt2d

from UI.model.extrusion_round_slot import native_round_slot
from UI.model.parametric_surface_extension import _support, _uv_scale

TRIM_EXTRUSION_ROUND_SLOT_KIND = 'trim_extrusion_native_round_slot'
TRIM_EXTRUSION_ROUND_SLOT_ARCHIVE = 817
_FIELDS = frozenset(('u','v','angle','length','radius'))


def _slot_parameters(args):
    if (not isinstance(args,dict) or args.keys() != _FIELDS
            or any(type(value) not in (float,int) or not -1.e8 <= value <= 1.e8
                   for value in args.values())
            or not -180. <= args['angle'] <= 180.
            or min(args['length'],args['radius']) <= 0.):
        raise ValueError('Specify a finite UV center, direction, center distance, and positive slot radius.')
    return tuple(float(args[key]) for key in ('u','v','angle','length','radius'))


def extrusion_round_slot_trim(source):
    """Expose the exact UV limits for the create/edit command."""
    from UI.model.surface_body import SurfaceBody

    if (not isinstance(source,SurfaceBody) or source.face.geom_type != cad.GeomType.EXTRUSION
            or not source.face.is_valid or source.face.inner_wires()):
        raise ValueError('Choose a valid native extrusion face without openings.')
    return _support(source,generated=True).trim


def trim_extrusion_round_slot(source, args):
    """Remove one exact opening; preserve the native extrusion and outer trim."""
    from UI.model.surface_body import SurfaceBody
    from UI.model.spline_projection_openings import native_opening_wires

    if (not isinstance(source,SurfaceBody) or source.face.geom_type != cad.GeomType.EXTRUSION
            or source.face.inner_wires() or not source.face.is_valid):
        raise ValueError('Choose a valid native extrusion face without openings.')
    u,v,angle,length,radius = _slot_parameters(args)
    placement = source.face.wrapped.Location()
    orientation = source.face.wrapped.Orientation()
    local = cad.Face(TopoDS.Face_s(source.face.wrapped.Located(TopLoc_Location()).Oriented(TopAbs_FORWARD)))
    support = _support(SurfaceBody(local),generated=True)
    padding = 8.*_uv_scale(support.domain)
    dx,dy = math.cos(math.radians(angle)),math.sin(math.radians(angle))
    half=length*.5
    extents=(abs(half*dx)+radius,abs(half*dy)+radius)
    if (min(length,radius) <= 32.*padding
            or any(not low+padding < center-extent < center+extent < high-padding
                   for low,high,center,extent in zip(support.trim[::2],support.trim[1::2],(u,v),extents,strict=True))):
        raise ValueError('The entire round slot must stay strictly inside the native extrusion trim.')
    a,b=(u-half*dx,v-half*dy),(u+half*dx,v+half*dy)

    def point(c,side):
        return gp_Pnt2d(c[0]-side*dy*radius,c[1]+side*dx*radius)

    def cap(c):
        return Geom2d_Circle(gp_Ax2d(gp_Pnt2d(*c),gp_Dir2d(dx,dy)),radius)

    try:
        surface = BRep_Tool.Surface_s(local.wrapped)
        wires = BRepBuilderAPI_MakeWire()

        def add(curve, first,last):
            edge=BRepBuilderAPI_MakeEdge(curve,surface,first,last)
            if not edge.IsDone():
                raise ValueError('Could not construct an exact round-slot boundary.')
            wires.Add(edge.Edge())
            if not wires.IsDone():
                raise ValueError('Could not join the exact round-slot boundary.')

        def rail(start,stop):
            segment=GCE2d_MakeSegment(start,stop).Value()
            add(segment,segment.FirstParameter(),segment.LastParameter())

        rail(point(a,-1),point(b,-1))
        add(cap(b),-math.pi/2,math.pi/2)
        rail(point(b,1),point(a,1))
        add(cap(a),math.pi/2,3*math.pi/2)
        face=BRepBuilderAPI_MakeFace(local.wrapped)
        face.Add(TopoDS.Wire_s(wires.Wire().Reversed()))
        if not face.IsDone() or not BRepLib.BuildCurves3d_s(native:=face.Face()):
            raise ValueError('Could not construct an exact round-slot boundary.')
        local_result=cad.Face(native)
    except Standard_Failure as exc:
        raise ValueError('Could not construct an exact round-slot boundary.') from exc
    if (not local_result.is_valid or len(local_result.inner_wires()) != 1 or
            not local_result.outer_wire().is_same(local.outer_wire()) or
            not 0. < local_result.area < local.area):
        raise ValueError('The rounded slot did not preserve a valid finite extrusion face.')
    checked_padding, ((_,adaptors),) = native_opening_wires(local_result,support)
    if native_round_slot(adaptors,checked_padding) is None:
        raise ValueError('Could not verify both exact rails and semicircles of the round slot.')
    result=cad.Face(TopoDS.Face_s(native.Located(placement).Oriented(orientation)))
    return SurfaceBody(result,TRIM_EXTRUSION_ROUND_SLOT_KIND)
