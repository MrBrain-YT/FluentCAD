"""Weighted principal-axis Direction and exact extrusion support continuity.

The cross sections are exact circles/ellipses in parallel planes, including
offset centers and independently rotated ellipse axes. The native rational
tensor patches use positive-definite section matrices. For Direction, the
takeoff angle is measured in both principal-axis meridians, rather than a
claim of constant dihedral around a general ellipse. Tangent/Smooth support
is certified on a complete cylindrical or elliptical extrusion wall; the
transverse first and second derivatives vanish at its reviewed rim.
"""
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Ellipse

from UI.model.closed_ring_loft import _ring_rim
from UI.model.rectangular_loft_direction import _axial_controls, _width_controls
from UI.model.variable_axial_point_loft import _station_geometry, _caps_and_skins, _span_volume
from UI.model.variable_ring_loft import sew_periodic_solid

ELLIPTICAL_DIRECTION = 'loft_elliptical_direction'
ELLIPTICAL_DIRECTION_ARCHIVE = 338
_TOL = 1.e-6


def _same_conic(a, b, *, allow_axial_offset=None):
    """Check full conic identity including principal axes and plane."""
    center_a, major_a, minor_a, axis_a = a
    center_b, major_b, minor_b, axis_b = b
    delta = center_b - center_a
    if allow_axial_offset is not None:
        delta -= allow_axial_offset * delta.dot(allow_axial_offset)
    if (delta.length > _TOL or abs(major_a - major_b) > _TOL
            or abs(minor_a - minor_b) > _TOL):
        return False
    if axis_a is None or axis_b is None:
        return axis_a is None and axis_b is None
    return axis_a.cross(axis_b).length <= 1.e-8


def _edge_rim(edge, normal):
    if not edge.is_closed or edge.geom_type not in (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE):
        raise ValueError('The elliptical support must have two complete conic rims.')
    curve = edge.geom_adaptor()
    axis = curve.Circle().Axis() if edge.geom_type == cad.GeomType.CIRCLE else curve.Ellipse().Axis()
    if cad.Vector(axis.Direction().Coord()).cross(normal).length > 1.e-8:
        raise ValueError('The elliptical support rims must lie in parallel section planes.')
    return _ring_rim(cad.Wire(edge))


def _basis_rim(curve):
    kind = curve.GetType()
    if kind == GeomAbs_Circle:
        circle = curve.Circle()
        return cad.Vector(circle.Location().Coord()), circle.Radius(), circle.Radius(), None
    if kind == GeomAbs_Ellipse:
        ellipse = curve.Ellipse()
        return (cad.Vector(ellipse.Location().Coord()), ellipse.MajorRadius(), ellipse.MinorRadius(),
                cad.Vector(ellipse.XAxis().Direction().Coord()))
    raise ValueError('Choose a complete cylindrical or elliptical extrusion support.')


def _certified_extrusion_support(profile, support, axis, side):
    if not isinstance(support, cad.Face) or not support.is_valid or support.inner_wires():
        raise ValueError('Choose a valid complete extrusion support without holes.')
    adaptor = BRepAdaptor_Surface(support.wrapped)
    if support.geom_type == cad.GeomType.CYLINDER:
        cylinder = adaptor.Cylinder()
        direction = cad.Vector(cylinder.Axis().Direction().Coord())
        basis = (cad.Vector(cylinder.Location().Coord()), cylinder.Radius(), cylinder.Radius(), None)
    elif support.geom_type == cad.GeomType.EXTRUSION:
        direction = cad.Vector(adaptor.Direction().Coord())
        basis = _basis_rim(adaptor.BasisCurve())
    else:
        raise ValueError('Choose a complete cylindrical or elliptical extrusion support.')
    if direction.cross(axis).length > 1.e-8:
        raise ValueError('The extrusion support must be perpendicular to the Loft section plane.')
    if (abs(adaptor.LastUParameter() - adaptor.FirstUParameter() - math.tau) > 1.e-7
            or not math.isfinite(adaptor.LastVParameter()-adaptor.FirstVParameter())
            or adaptor.LastVParameter()-adaptor.FirstVParameter() <= _TOL):
        raise ValueError('The elliptical support must have two complete conic rims.')
    section_edge, = profile.outer_wire().edges()
    section = _edge_rim(section_edge, axis)
    if not _same_conic(section, basis, allow_axial_offset=axis):
        raise ValueError('The extrusion support must share the exact end-section ellipse.')
    edges = list(support.edges())
    rings = [edge for edge in edges if edge.geom_type in (cad.GeomType.CIRCLE,cad.GeomType.ELLIPSE)]
    seams = [edge for edge in edges if edge.geom_type == cad.GeomType.LINE]
    if len(rings) != 2 or len(seams) != 1 or len(edges) != 3:
        raise ValueError('The elliptical support must have two complete conic rims.')
    rims = [_edge_rim(edge, axis) for edge in rings]
    if not all(_same_conic(section,rim,allow_axial_offset=axis) for rim in rims):
        raise ValueError('The extrusion support must share the exact end-section ellipse.')
    matching = [i for i,rim in enumerate(rims) if _same_conic(section,rim)]
    if len(matching) != 1:
        raise ValueError('The extrusion support must meet the complete end-section rim.')
    other = rims[1-matching[0]]
    height = (other[0]-section[0]).dot(axis)
    if not (height < -_TOL if side == 'start' else height > _TOL):
        raise ValueError('The extrusion support must extend away from the Loft sections.')
    seam = seams[0]
    if (abs(seam.length - abs(height)) > _TOL
            or (seam.position_at(1)-seam.position_at(0)).normalized().cross(axis).length > 1.e-8
            or abs((adaptor.LastVParameter()-adaptor.FirstVParameter()) - abs(height)) > _TOL):
        raise ValueError('The selected support is not one complete conic extrusion wall.')


def _validate_conditions(profiles, frame, takeoff, ends, weights):
    if not takeoff and not ends:
        raise ValueError('Choose Direction or an extrusion support for Ellipse End Conditions.')
    if set(takeoff) - {'start','end'} or set(ends) - {'start','end'} or set(weights)-set(ends):
        raise ValueError('Invalid Ellipse End Conditions settings.')
    if set(takeoff) & set(ends):
        raise ValueError('Choose Direction or face continuity at an end, not both.')
    for angle,weight in takeoff.values():
        if not (5. <= angle <= 175. and .1 <= weight <= 5.):
            raise ValueError('Choose valid Direction angles and influence weights.')
    if any(not .1 <= weight <= 5. for weight in weights.values()):
        raise ValueError('Tangency Weight must be between 0.1 and 5.')
    for side,(mode,face) in ends.items():
        if mode not in ('tangent','curvature'):
            raise ValueError('Choose Tangent or Smooth for the extrusion support.')
        _certified_extrusion_support(profiles[0 if side=='start' else -1],face,frame.z_dir,side)


def _controls(stations, takeoff, weights, tolerance, *, inward=False):
    for i, (a,b) in enumerate(zip(stations,stations[1:])):
        start = takeoff.get('start') if i == 0 else None
        end = takeoff.get('end') if i == len(stations)-2 else None
        wa = start[1] if start else weights.get('start',1.) if i==0 else 1.
        wb = end[1] if end else weights.get('end',1.) if i==len(stations)-2 else 1.
        ma = 0. if start is None else 1./math.tan(math.radians(start[0]))
        mb = 0. if end is None else -1./math.tan(math.radians(end[0]))
        if inward:
            ma,mb=-ma,-mb
        height = _axial_controls(b[0]-a[0],wa,wb)
        rx = _width_controls(a[1],b[1],height,ma,mb)
        ry = _width_controls(a[2],b[2],height,ma,mb)
        cx = _width_controls(a[3],b[3],height,0.,0.)
        cy = _width_controls(a[4],b[4],height,0.,0.)
        skew = _width_controls(a[5],b[5],height,0.,0.)
        # All six symmetric control matrices must be strictly positive
        # definite. Convexity of that cone proves the complete span regular.
        for x,y,s in zip(rx,ry,skew,strict=True):
            lower = .5*(x+y-math.hypot(x-y,2*s))
            if not math.isfinite(lower) or lower <= tolerance:
                raise ValueError('Reduce the angle or the weight: an elliptical Loft section collapses.')
        yield tuple(z+a[0] for z in height), rx, ry, cx, cy, skew


def elliptical_direction_loft(profiles, takeoff, ends, weights):
    frame,stations,_,tolerance = _station_geometry(profiles,{},True,True,require_tip=False)
    _validate_conditions(profiles,frame,takeoff,ends,weights)
    controls = tuple(_controls(stations,takeoff,weights,tolerance))
    try:
        solid = sew_periodic_solid(_caps_and_skins(controls,tolerance),tolerance)
    except (ValueError,RuntimeError) as exc:
        raise ValueError(f'Could not form the Ellipse End Conditions solid. {exc}') from exc
    if (any(BRep_Tool.Tolerance_s(edge.wrapped)>5.e-6 for edge in solid.edges())
            or any(BRep_Tool.Tolerance_s(vertex.wrapped)>5.e-6 for vertex in solid.vertices())):
        raise ValueError('The ellipse Loft seam exceeds the native geometry tolerance.')
    output = solid.moved(frame.location)
    expected = math.fsum(_span_volume(*span) for span in controls)
    prop=GProp_GProps()
    BRepGProp.VolumeProperties_s(output.wrapped,prop,1.e-9)
    observed=prop.Mass()
    if (not output.is_valid or len(output.solids())!=1 or not math.isfinite(observed)
            or observed<=1.e-9 or abs(expected-observed)>2.e-6*max(1.,expected)):
        raise ValueError('Ellipse End Conditions did not preserve the requested section law.')
    return output
