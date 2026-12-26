"""Stable source-frame roll for a directed native fit-spline route."""
from dataclasses import dataclass

import build123d as cad
from OCP.GeomAbs import GeomAbs_C1


@dataclass(frozen=True)
class TransportedSpatialPathFrame:
    source: cad.Plane


def _directed_tangent(edge, adaptor, parameter):
    from UI.model.plane_along_path import _native_derivative

    _, direction = _native_derivative(adaptor, parameter)
    return direction if edge.is_forward else -direction


def _move_axis(axis, before, after):
    dot = min(1., max(-1., before.dot(after)))
    if dot < -1. + 1.e-9:
        raise ValueError('The 3D route reverses its tangent too sharply to orient this plane.')
    cross = before.cross(after)
    moved = axis + cross.cross(axis) + cross.cross(cross.cross(axis)) * (1. / (1. + dot))
    return (moved - after * moved.dot(after)).normalized()


def _transport_parameters(edge, adaptor, endpoint):
    first, last = adaptor.FirstParameter(), adaptor.LastParameter()
    start, finish = (first, last) if edge.is_forward else (last, first)
    if edge.geom_type == cad.GeomType.LINE:
        return start, [endpoint]
    intervals = adaptor.NbIntervals(GeomAbs_C1)
    if intervals != 1:
        raise ValueError('A smooth interior tangent is required throughout each 3D spline span.')
    # A fixed parameter grid shared by adjacent stations keeps preview roll stable.
    grid = {start + (finish - start) * index / 48. for index in range(1, 48)}
    spline = adaptor.BSpline() if edge.geom_type == cad.GeomType.BSPLINE else None
    if spline is not None:
        grid.update(spline.Knot(index) for index in range(1, spline.NbKnots() + 1)
                    if first < spline.Knot(index) < last)
    if edge.is_forward:
        return start, [*sorted(value for value in grid if value < endpoint), endpoint]
    return start, [*sorted((value for value in grid if value > endpoint), reverse=True), endpoint]


def transported_route_axis(edges, frame, last_adaptor, last_parameter):
    """Approximate parallel transport while the station and normal remain native."""
    axis, previous = None, None
    for index, edge in enumerate(edges):
        is_last = index == len(edges) - 1
        adaptor = last_adaptor if is_last else edge.geom_adaptor()
        if is_last:
            endpoint = last_parameter
        else:
            endpoint = adaptor.LastParameter() if edge.is_forward else adaptor.FirstParameter()
        start, parameters = _transport_parameters(edge, adaptor, endpoint)
        direction = _directed_tangent(edge, adaptor, start)
        if axis is None:
            plane = frame.source
            seed = min((plane.x_dir, plane.y_dir, plane.z_dir),
                       key=lambda candidate: round(abs(candidate.dot(direction)), 10))
            axis = (seed - direction * seed.dot(direction)).normalized()
        else:
            axis = _move_axis(axis, previous, direction)
        previous = direction
        for parameter in parameters:
            direction = _directed_tangent(edge, adaptor, parameter)
            axis = _move_axis(axis, previous, direction)
            previous = direction
    return axis
