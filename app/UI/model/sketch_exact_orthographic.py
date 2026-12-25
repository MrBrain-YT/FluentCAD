"""Directed analytic orthographic images of finite circles and ellipses."""

import math

import build123d as cad
import numpy as np
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
from OCP.Geom import Geom_Circle, Geom_Ellipse
from OCP.Standard import Standard_Failure
from OCP.gp import gp_Ax2, gp_Circ, gp_Dir, gp_Elips


EXACT_ORTHOGRAPHIC_CONIC = 'exact_orthographic_conic'
EXACT_ORTHOGRAPHIC_CONIC_ARCHIVE = 655


def _flatten(plane, point):
    local = plane.to_local_coords(point)
    return plane.from_local_coords((local.X, local.Y, 0.))


def _analytic_axes(edge, target):
    if edge.geom_type not in (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE) or not edge.is_valid:
        raise ValueError('Choose a native circular or elliptical edge for exact orthographic projection.')
    adaptor = edge.geom_adaptor()
    if edge.geom_type == cad.GeomType.CIRCLE:
        datum = adaptor.Circle()
        rx = ry = datum.Radius()
    else:
        datum = adaptor.Ellipse()
        rx, ry = datum.MajorRadius(), datum.MinorRadius()
    datum_axes = datum.Position()
    x = cad.Vector(datum_axes.XDirection().Coord()) * rx
    y = cad.Vector(datum_axes.YDirection().Coord()) * ry
    matrix = np.array([[x.dot(target.x_dir), y.dot(target.x_dir)],
                       [x.dot(target.y_dir), y.dot(target.y_dir)]])
    axes, radii, _ = np.linalg.svd(matrix)
    if radii[1] <= max(1.e-7, 1.e-10 * radii[0]):
        raise ValueError('The selected conic is edge-on in this sketch plane.')
    phase_map = (axes.T @ matrix) / radii[:, None]
    if np.linalg.det(phase_map) < 0.:
        axes[:, 1] *= -1.
        phase_map[1] *= -1.
    if not np.allclose(phase_map.T @ phase_map, np.eye(2), atol=1.e-9, rtol=0.):
        raise ValueError('Could not verify the projected conic phase.')
    center = _flatten(target, cad.Vector(datum.Location().Coord()))
    principal, auxiliary = (target.x_dir * axes[0, i] + target.y_dir * axes[1, i] for i in range(2))
    basis = gp_Ax2(center.to_pnt(), gp_Dir(*tuple(principal.cross(auxiliary))), gp_Dir(*tuple(principal)))
    phase = math.atan2(phase_map[1, 0], phase_map[0, 0])
    return adaptor, basis, radii, phase


def qualifies_exact_orthographic(edge, target):
    """Keep existing parallel-plane and rank-deficient creation behavior."""
    try:
        adaptor, _, _, _ = _analytic_axes(edge, target)
        placement = (adaptor.Circle() if edge.geom_type == cad.GeomType.CIRCLE else adaptor.Ellipse()).Position()
        axis = cad.Vector(placement.Direction().Coord())
        return axis.cross(target.z_dir).length > 1.e-8
    except (ValueError, RuntimeError, Standard_Failure, np.linalg.LinAlgError):
        return False


def exact_orthographic_conic(edge, target):
    """An affine map of conic axes, preserving the original native clock and orientation."""
    try:
        source, basis, radii, phase = _analytic_axes(edge, target)
        begin, end = source.FirstParameter(), source.LastParameter()
        if not 1.e-8 < end - begin <= math.tau + 1.e-8:
            raise ValueError('The native conic does not have a bounded analytic interval.')
        if abs(radii[0] - radii[1]) <= 1.e-12 * radii[0]:
            projected = Geom_Circle(gp_Circ(basis, float(radii[0])))
        else:
            projected = Geom_Ellipse(gp_Elips(basis, *map(float, radii)))
        maker = BRepBuilderAPI_MakeEdge(projected, begin + phase, end + phase)
        if not maker.IsDone():
            raise ValueError('Could not build the exact finite projected conic.')
        image = cad.Edge(maker.Edge())
        if not edge.is_forward:
            image = image.reversed()
        actual = image.geom_adaptor()
        a, b = actual.FirstParameter(), actual.LastParameter()
        if image.is_closed != edge.is_closed:
            raise ValueError('The exact conic projection changed endpoint topology.')
        extent = max(radii)
        for t in (0., .18, .43, .71, 1.):
            direction = t if edge.is_forward else 1. - t
            original = cad.Vector(source.Value(begin + (end - begin) * direction).Coord())
            point = cad.Vector(actual.Value(a + (b - a) * direction).Coord())
            if (point - _flatten(target, original)).length > max(1.e-7, extent * 1.e-10):
                raise ValueError('Could not verify directed native stations on the exact conic projection.')
        return image
    except (Standard_Failure, np.linalg.LinAlgError) as exc:
        raise ValueError('Could not project the exact conic onto this sketch plane.') from exc


ORTHOGRAPHIC_CONIC_SHADOW = 'orthographic_conic_shadow'
ORTHOGRAPHIC_CONIC_SHADOW_ARCHIVE = 657


def _shadow_axis(edge, target):
    if edge.geom_type not in (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE) or not edge.is_valid:
        raise ValueError('Choose a native circular or elliptical edge for a line shadow.')
    adaptor = edge.geom_adaptor()
    if edge.geom_type == cad.GeomType.CIRCLE:
        datum = adaptor.Circle()
        rx = ry = datum.Radius()
    else:
        datum = adaptor.Ellipse()
        rx, ry = datum.MajorRadius(), datum.MinorRadius()
    placement = datum.Position()
    normal = cad.Vector(placement.Direction().Coord())
    if abs(normal.dot(target.z_dir)) > 2.e-12:
        raise ValueError('The selected conic is not edge-on in this sketch plane.')
    main = normal.cross(target.z_dir).normalized()
    x = cad.Vector(placement.XDirection().Coord()) * rx
    y = cad.Vector(placement.YDirection().Coord()) * ry
    # A folded image is a finite set, not a one-to-one station map. Give it
    # the receiver's deterministic positive axis rather than tracing it twice.
    px, py = main.dot(target.x_dir), main.dot(target.y_dir)
    if (px if abs(px) > 1.e-8 else py) < 0.:
        main = -main
    lateral = target.z_dir.cross(main)
    if max(abs(x.dot(lateral)), abs(y.dot(lateral))) > 1.e-8:
        raise ValueError('Could not prove an exact rank-one conic shadow.')
    return adaptor, _flatten(target, cad.Vector(datum.Location().Coord())), main, x.dot(main), y.dot(main)


def qualifies_orthographic_shadow(edge, target):
    try:
        _shadow_axis(edge, target)
    except (ValueError, RuntimeError, Standard_Failure):
        return False
    return True


def orthographic_conic_shadow(edge, target):
    """The finite range of one sinusoid, with interior extrema when the arc folds."""
    try:
        native, center, axis, cosine, sine = _shadow_axis(edge, target)
        start, end = native.FirstParameter(), native.LastParameter()
        if not math.isfinite(start) or not 1.e-8 < end - start <= math.tau + 1.e-8:
            raise ValueError('The native conic does not have a bounded shadow interval.')
        phase = math.atan2(sine, cosine)
        critical = range(math.ceil((start - phase) / math.pi), math.floor((end - phase) / math.pi) + 1)
        parameters = (start, end, *(phase + index * math.pi for index in critical))
        positions = [cosine * math.cos(t) + sine * math.sin(t) for t in parameters]
        low, high = min(positions), max(positions)
        if high - low <= 1.e-7:
            raise ValueError('The conic shadow does not form a nonzero sketch segment.')
        for t, position in zip(parameters, positions, strict=True):
            world = cad.Vector(native.Value(t).Coord())
            if (center + axis * position - _flatten(target, world)).length > 1.e-7:
                raise ValueError('Could not verify the exact projected shadow bounds.')
        return cad.Edge.make_line(center + axis * low, center + axis * high)
    except Standard_Failure as exc:
        raise ValueError('Could not project the exact edge-on conic shadow.') from exc
