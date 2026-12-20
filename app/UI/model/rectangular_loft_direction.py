"""Weighted Direction takeoff for aligned rectangular sections.

Cross-sections remain exact rectangles translated within parallel planes.
Each side uses one ruled tensor-Bezier strip per station interval. A shared
monotone axial parameter permits an analytic, independent area-volume check.
"""
import math

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeSolid, BRepBuilderAPI_Sewing
from OCP.BRepGProp import BRepGProp
from OCP.BRepLib import BRepLib
from OCP.Geom import Geom_BezierSurface
from OCP.GProp import GProp_GProps
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.TopAbs import TopAbs_SHELL
from OCP.TopoDS import TopoDS

from UI.model.closed_rectangular_loft import _CORNER_SIGNS, _dimensions, _rectangle
from UI.model.variable_ring_loft import bernstein_product

RECTANGLE_DIRECTION = 'loft_rectangle_direction'


def _section_geometry(profiles):
    first_center, corners = _rectangle(profiles[0].outer_wire())
    last_center, _ = _rectangle(profiles[-1].outer_wire())
    axis = profiles[0].normal_at().normalized()
    if (last_center - first_center).dot(axis) < 0:
        axis = -axis
    local_x = (corners[1] - corners[0]).normalized()
    local_y = axis.cross(local_x).normalized()
    scale = max(1., *(face.bounding_box().diagonal for face in profiles),
                (last_center - first_center).length)
    tolerance = scale * 1.e-8
    has_hole = bool(profiles[0].inner_wires())
    records = []
    for face in profiles:
        if face.geom_type != cad.GeomType.PLANE or not face.is_valid:
            raise ValueError('Rectangular Direction requires valid planar sections.')
        if abs(face.normal_at().dot(axis)) < 1. - 1.e-8:
            raise ValueError('Rectangular Direction sections must lie in parallel planes.')
        center, corners = _rectangle(face.outer_wire())
        offset = center - first_center
        height = offset.dot(axis)
        if records and height <= records[-1][0] + tolerance:
            raise ValueError('List rectangular sections in order in distinct parallel planes.')
        outside = _dimensions(corners, center, local_x, local_y, tolerance)
        holes = face.inner_wires()
        if len(holes) > 1 or bool(holes) != has_hole:
            raise ValueError('Use at most one consistent rectangular bore in all sections.')
        inside = None
        if has_hole:
            inner_center, inner_corners = _rectangle(holes[0])
            if (inner_center - center).length > tolerance:
                raise ValueError('Each rectangular bore must be concentric with its own section.')
            inside = _dimensions(inner_corners, center, local_x, local_y, tolerance)
            if any(a - b <= tolerance for a, b in zip(outside, inside, strict=True)):
                raise ValueError('Rectangular Direction requires positive wall thickness.')
        records.append((height, offset.dot(local_x), offset.dot(local_y), outside, inside))
    return cad.Plane(first_center, x_dir=local_x, z_dir=axis), records, tolerance


def _axial_controls(length, start_weight, end_weight):
    head = length * .4 * start_weight / (1. + start_weight)
    tail = length * .4 * end_weight / (1. + end_weight)
    return 0., head, .4 * length, .6 * length, length - tail, length


def _width_controls(a, b, z, m0, m1):
    """Quintic endpoint controls enforcing given physical slope and zero second jet."""
    left = z[1] - z[0]
    right = z[-1] - z[-2]
    return a, a + m0 * left, a + m0 * (z[2] - z[0]), b - m1 * (z[-1] - z[-3]), b - m1 * right, b


def _end_controls(records, takeoff, tolerance):
    for i, (a, b) in enumerate(zip(records, records[1:])):
        start = takeoff.get('start') if i == 0 else None
        end = takeoff.get('end') if i == len(records) - 2 else None
        wa, wb = (row[1] if row is not None else 1. for row in (start, end))
        ma = 0. if start is None else 1. / math.tan(math.radians(start[0]))
        mb = 0. if end is None else -1. / math.tan(math.radians(end[0]))
        z = _axial_controls(b[0] - a[0], wa, wb)
        centers = [(u,) * 3 + (v,) * 3 for u, v in zip(a[1:3], b[1:3], strict=True)]
        outside = [_width_controls(u, v, z, ma, mb) for u, v in zip(a[3], b[3], strict=True)]
        if any(min(control) <= tolerance for control in outside):
            raise ValueError('Reduce the angle or the weight: a rectangular Loft side collapses.')
        inside = None
        if a[4] is not None:
            inside = [_width_controls(u, v, z, -ma, -mb) for u, v in zip(a[4], b[4], strict=True)]
            if (any(min(control) <= tolerance for control in inside)
                    or any(min(u - v for u, v in zip(ext, bore, strict=True)) <= tolerance
                           for ext, bore in zip(outside, inside, strict=True))):
                raise ValueError('Reduce the angle or the weight: the rectangular bore or wall collapses.')
        yield tuple(height + a[0] for height in z), centers, outside, inside


def _skin(frame, heights, centers, size, tolerance):
    directions = frame.x_dir, frame.y_dir, frame.z_dir
    for a, b in zip(_CORNER_SIGNS, (*_CORNER_SIGNS[1:], _CORNER_SIGNS[0]), strict=True):
        poles = TColgp_Array2OfPnt(1, 2, 1, 6)
        for u, (sign_x, sign_y) in enumerate((a, b), 1):
            for i, z in enumerate(heights):
                x = centers[0][i] + sign_x * size[0][i]
                y = centers[1][i] + sign_y * size[1][i]
                p = frame.origin + x * directions[0] + y * directions[1] + z * directions[2]
                poles.SetValue(u, i + 1, p.to_pnt())
        maker = BRepBuilderAPI_MakeFace(Geom_BezierSurface(poles), 0., 1., 0., 1., tolerance)
        if not maker.IsDone():
            raise ValueError('Could not construct a rectangular Direction surface.')
        yield maker.Face()


def _span_volume(heights, sizes):
    derivative = tuple(5 * (b - a) for a, b in zip(heights, heights[1:]))
    area_height = bernstein_product(bernstein_product(*sizes), derivative)
    return 4. * math.fsum(area_height) / len(area_height)


def rectangular_direction_loft(profiles, takeoff):
    if not 2 <= len(profiles) <= 24:
        raise ValueError('Rectangular Direction needs between two and 24 sections.')
    if (not takeoff or set(takeoff) - {'start', 'end'}
            or any(not 5. <= angle <= 175. or not .1 <= w <= 5. for angle, w in takeoff.values())):
        raise ValueError('Choose valid Direction angles and influence weights.')
    frame, records, tolerance = _section_geometry(profiles)
    sewing = BRepBuilderAPI_Sewing(tolerance)
    for cap in (profiles[0], profiles[-1]):
        sewing.Add(cap.wrapped)
    expected_parts = []
    for heights, centers, outside, inside in _end_controls(records, takeoff, tolerance):
        for face in _skin(frame, heights, centers, outside, tolerance):
            sewing.Add(face)
        shell_volume = _span_volume(heights, outside)
        if inside:
            for face in _skin(frame, heights, centers, inside, tolerance):
                sewing.Add(face)
            shell_volume -= _span_volume(heights, inside)
        expected_parts.append(shell_volume)
    sewing.Perform()
    shell = sewing.SewedShape()
    if (shell.IsNull() or shell.ShapeType() != TopAbs_SHELL or sewing.NbFreeEdges()
            or sewing.NbMultipleEdges()):
        raise ValueError('Rectangular Direction did not sew the rims and end caps into one shell.')
    native = BRepBuilderAPI_MakeSolid(TopoDS.Shell_s(shell))
    if not native.IsDone():
        raise ValueError('Rectangular Direction did not form a solid.')
    solid = native.Solid()
    if not BRepLib.OrientClosedSolid_s(solid):
        raise ValueError('Rectangular Direction did not form an oriented solid.')
    output = cad.Solid(solid)
    if not output.is_valid or len(output.solids()) != 1:
        raise ValueError('Rectangular Direction did not form one valid solid.')
    prop = GProp_GProps()
    BRepGProp.VolumeProperties_s(output.wrapped, prop, 1.e-9)
    expected = math.fsum(expected_parts)
    volume = prop.Mass()
    if not math.isfinite(volume) or volume <= 1.e-9 or abs(volume - expected) > 2.e-6 * max(1., expected):
        raise ValueError('Rectangular Direction did not preserve the requested wall volume.')
    return output
