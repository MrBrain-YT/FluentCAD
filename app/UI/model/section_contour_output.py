"""Planar, analytic section contours for review and exact DXF export."""

from dataclasses import dataclass
from math import atan2, degrees, hypot, isfinite, tau
from pathlib import Path
from tempfile import TemporaryDirectory

import build123d as cad
import ezdxf
from ezdxf import units, zoom
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.Standard import Standard_Failure

from UI.model.section_measurement import SectionNativeContours
from UI.model.sketch_dxf import _exact_dxf_spline


_MAX_EDGES = 8192
_MAX_SAMPLE_POINTS = 100_000
_MAX_COORD = 1.e9
_Z_TOL = 1.e-6
_ANGLE_TOL = 1.e-8
_UNIT_DIRECTION_TOL = 1.e-9


@dataclass(frozen=True)
class LocalSectionLoop:
    """One native outline or hole, in section coordinates (millimeters)."""
    body: int | None
    label: str
    region: int
    hole: bool
    edges: tuple[cad.Edge, ...]

    @property
    def layer(self):
        base = f'BODY_{self.body + 1:03d}' if self.body is not None else 'COMBINED'
        return f'{base}_{"HOLES" if self.hole else "OUTER"}'


def section_local_loops(contours, *, combined=False):
    if not isinstance(contours, SectionNativeContours) or type(combined) is not bool:
        raise ValueError('Measure the current cut before reviewing contours.')
    if combined and contours.union is None:
        raise ValueError('Measure the combined section before reviewing its outline.')
    cut = contours.cut
    plane = cad.Plane(cut.origin, x_dir=cut.x_axis, z_dir=cut.normal)
    groups = ((None, '', contours.union),) if combined else (
        (group.identity, group.label, group.faces) for group in contours.bodies)
    loops, count = [], 0
    try:
        for index, label, faces in groups:
            for region, face in enumerate(faces, start=1):
                wires = ((False, face.outer_wire()), *((True, wire) for wire in face.inner_wires()))
                for hole, wire in wires:
                    if not wire.is_closed:
                        raise ValueError('The section contains an open contour.')
                    local = plane.to_local_coords(wire)
                    edges = tuple(local.edges())
                    count += len(edges)
                    if not edges or count > _MAX_EDGES:
                        raise ValueError('The section has too many edges to export reliably.')
                    loops.append(LocalSectionLoop(index, label, region, hole, edges))
    except Standard_Failure as error:
        raise ValueError('Could not transform the native section contours.') from error
    return tuple(loops)


def _xy(value):
    x, y, z = value
    if (not all(isfinite(v) and abs(v) <= _MAX_COORD for v in (x, y, z)) or abs(z) > _Z_TOL):
        raise ValueError('A contour leaves the exact section plane or exceeds planar export bounds.')
    return (float(x), float(y))


def _oriented_parameters(curve, support):
    first, last = curve.FirstParameter(), curve.LastParameter()
    width = last - first
    direction = support.Axis().Direction().Z()
    if (not isfinite(width) or not _ANGLE_TOL < width < tau + _ANGLE_TOL
            or abs(direction) < 1. - _UNIT_DIRECTION_TOL):
        raise ValueError('The section contains an unsupported conic trim.')
    # The DXF normal is +Z. A reflected native basis requires traversing
    # the same locus in the opposite entity direction.
    return (first, last) if direction > 0 else (-last, -first)


def _export_edge(space, edge, layer):
    attrs = {'layer': layer}
    kind = edge.geom_type
    if kind == cad.GeomType.LINE:
        adaptor = BRepAdaptor_Curve(edge.wrapped)
        a = _xy(adaptor.Value(adaptor.FirstParameter()).Coord())
        b = _xy(adaptor.Value(adaptor.LastParameter()).Coord())
        if hypot(b[0] - a[0], b[1] - a[1]) <= 1.e-9:
            raise ValueError('The section contains a degenerate line.')
        space.add_line(a, b, dxfattribs=attrs)
        return
    if kind == cad.GeomType.CIRCLE:
        adaptor = BRepAdaptor_Curve(edge.wrapped)
        circle = adaptor.Circle()
        center = _xy(circle.Location().Coord())
        start, end = _oriented_parameters(adaptor, circle)
        radius = circle.Radius()
        if not isfinite(radius) or not 1.e-9 < radius <= _MAX_COORD:
            raise ValueError('The section contains a degenerate circle.')
        if abs(end - start - tau) < _ANGLE_TOL:
            space.add_circle(center, radius, dxfattribs=attrs)
        else:
            origin = atan2(circle.XAxis().Direction().Y(), circle.XAxis().Direction().X())
            space.add_arc(center, radius, degrees((origin + start) % tau), degrees((origin + end) % tau),
                          dxfattribs=attrs)
        return
    if kind == cad.GeomType.ELLIPSE:
        adaptor = BRepAdaptor_Curve(edge.wrapped)
        ellipse = adaptor.Ellipse()
        center = _xy(ellipse.Location().Coord())
        start, end = _oriented_parameters(adaptor, ellipse)
        major, minor = ellipse.MajorRadius(), ellipse.MinorRadius()
        if not 1.e-9 < minor <= major <= _MAX_COORD or minor / major < 1.e-6:
            raise ValueError('The section contains a degenerate ellipse.')
        direction = ellipse.XAxis().Direction()
        major_axis = _xy((major * direction.X(), major * direction.Y(), major * direction.Z()))
        if abs(end - start - tau) < _ANGLE_TOL:
            start, end = 0., tau
        else:
            start, end = start % tau, end % tau
        space.add_ellipse(center, major_axis, ratio=minor / major, start_param=start, end_param=end,
                          dxfattribs=attrs)
        return
    if kind in (cad.GeomType.BSPLINE, cad.GeomType.BEZIER):
        poles, weights, knots, degree, closed = _exact_dxf_spline(edge)
        for pole in poles:
            _xy(pole)
        if len(poles) > 1024:
            raise ValueError('A section spline has too many exact control points.')
        if weights:
            entity = space.add_rational_spline(poles, weights, degree, knots, dxfattribs=attrs)
        else:
            entity = space.add_open_spline(poles, degree, knots, dxfattribs=attrs)
        if closed:
            entity.dxf.flags |= entity.CLOSED
        return
    raise ValueError('An exact DXF representation is not available for a section edge.')


def make_section_dxf(loops):
    if not loops:
        raise ValueError('There are no closed section contours to export.')
    drawing = ezdxf.new('R2010', units=units.MM)
    space = drawing.modelspace()
    total = sum(len(loop.edges) for loop in loops)
    if not 1 <= total <= _MAX_EDGES:
        raise ValueError('The section has too many edges to export reliably.')
    for loop in loops:
        layer = loop.layer
        if layer not in drawing.layers:
            drawing.layers.new(layer, dxfattribs={'color': 1 if loop.hole else 7})
        for edge in loop.edges:
            _export_edge(space, edge, layer)
    if len(space) != total:
        raise ValueError('The DXF does not contain every exact section edge.')
    zoom.extents(space)
    if drawing.audit().has_errors:
        raise ValueError('The DXF failed its native contour checks.')
    return drawing


def write_section_dxf(path, drawing, *, verify_target=lambda: None):
    directory = Path(path).absolute().parent
    target = directory / Path(path).name
    with TemporaryDirectory(prefix='.fluentcad-section-', dir=directory) as work:
        staged = Path(work) / 'section.dxf'
        drawing.saveas(staged)
        verify_target()
        staged.replace(target)


def section_review_paths(loops):
    """Bounded polyline preview; never used as exported contour geometry."""
    paths = []
    remaining = _MAX_SAMPLE_POINTS
    for loop in loops:
        lines = []
        for edge in loop.edges:
            if edge.geom_type == cad.GeomType.LINE:
                segments = 1
            elif edge.geom_type in (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE):
                adaptor = BRepAdaptor_Curve(edge.wrapped)
                fraction = abs(adaptor.LastParameter() - adaptor.FirstParameter()) / tau
                segments = max(4, min(64, round(fraction * 64)))
            else:
                segments = 20
            remaining -= segments + 1
            if remaining < 0:
                raise ValueError('The section contour preview is too detailed.')
            lines.append(tuple(_xy(edge.position_at(index / segments)) for index in range(segments + 1)))
        paths.append((loop, tuple(lines)))
    return tuple(paths)
