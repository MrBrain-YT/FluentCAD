"""Simultaneous cap and wall offsets of a verified native round solid."""
from dataclasses import replace
import math

import build123d as cad

from UI.model.round_surface_support import axial_bounds, round_band, support_of
from UI.model.solid_operations import _solid_result


def _same(a, b, tol):
    return math.isclose(a, b, rel_tol=2.e-8, abs_tol=tol)


def _radial_sense(face, support):
    p = face.position_at(.43, .49)
    radial = p - support.point(support.station(p))
    if radial.length <= support.tolerance:
        raise ValueError('The round offset face has no stable radial direction.')
    value = face.normal_at(p).dot(radial.normalized())
    if abs(value) <= 1.e-6:
        raise ValueError('The round offset face has no unambiguous material side.')
    return 1. if value > 0 else -1.


def _normalize_wall(reference, other, low, high, tolerance):
    if (other.axis.cross(reference.axis).length > 1.e-9
            or (other.center - reference.center).cross(reference.axis).length > tolerance):
        raise ValueError('Round walls in the same offset must be exactly coaxial.')
    position = other.station(reference.center)
    sense = other.axis.dot(reference.axis)
    bounds = sorted(reference.station(other.point(z)) for z in (other.start, other.end))
    if not (_same(bounds[0], low, tolerance) and _same(bounds[1], high, tolerance)):
        raise ValueError('All round walls must share the same two planar ends.')
    return replace(reference, kind=other.kind, base_radius=other.radius(position),
                   slope=other.slope * sense, start=low, end=high)


def _cap_edges(cap):
    return [edge for wire in cap.wires() for edge in wire.edges()]


def _proved_caps(body, outer, inner, caps, low, high, tolerance):
    if len(caps) != 2:
        raise ValueError('The round offset needs exactly two planar caps.')
    ordered = sorted(caps, key=lambda cap: outer.station(cap.center(cad.CenterOf.MASS)))
    for cap, station, sense in zip(ordered, (low, high), (-1., 1.), strict=True):
        center = outer.point(station)
        if ((cap.center(cad.CenterOf.MASS) - center).length > tolerance
                or cap.normal_at().dot(outer.axis) * sense < 1. - 1.e-9):
            raise ValueError('The round offset caps must be centered on and perpendicular to the shared axis.')
        radii = [outer.radius(station)] + ([inner.radius(station)] if inner is not None else [])
        edges = _cap_edges(cap)
        if (len(edges) != len(radii) or len(cap.inner_wires()) != len(radii) - 1
                or any(edge.geom_type != cad.GeomType.CIRCLE or not edge.is_closed
                       or (edge.arc_center - center).length > tolerance for edge in edges)
                or any(not _same(edge.radius, radius, tolerance)
                       for edge, radius in zip(sorted(edges, key=lambda e: -e.radius), radii, strict=True))
                or not _same(cap.area, math.pi * (radii[0]**2 - (radii[-1]**2 if inner else 0.)),
                             tolerance**2)):
            raise ValueError('The caps must contain only the original outer rim and optional coaxial bore.')
    if len(body.shells()) != 1:
        raise ValueError('Round offset cannot delete an internal shell or an unrelated feature.')
    return ordered


def _volume(support, low, high):
    if support.kind == cad.GeomType.SPHERE:
        return math.pi * (high - low) * (support.base_radius ** 2 - (low * low + low * high + high * high) / 3.)
    a, b = support.radius(low), support.radius(high)
    return math.pi * (high - low) * (a*a + a*b + b*b) / 3.


def _distance(face, assignments):
    hits = [value for selected, value in assignments if face.is_same(selected)]
    if len(hits) > 1:
        raise ValueError('A face cannot belong to two independent offset sets.')
    return hits[0] if hits else 0.


def _prove_round_stock(body):
    faces = list(body.faces())
    walls = [f for f in faces if f.geom_type in (cad.GeomType.CYLINDER, cad.GeomType.CONE, cad.GeomType.SPHERE)]
    caps = [f for f in faces if f.geom_type == cad.GeomType.PLANE]
    if len(walls) not in (1, 2) or len(walls) + len(caps) != len(faces):
        raise ValueError('Use a regular cylindrical, conical or spherical band without unrelated faces.')
    inside, outside = [], []
    for wall in walls:
        support = support_of(wall)
        if not support.full_wrap(wall):
            raise ValueError('Select complete, unbroken round walls rather than sectors or split supports.')
        (outside if _radial_sense(wall, support) > 0 else inside).append((wall, support))
    if len(outside) != 1 or len(inside) > 1:
        raise ValueError('A round stock offset needs one outer wall and at most one bore.')
    shell_face, outer = outside[0]
    low, high = outer.start, outer.end
    tolerance = outer.tolerance
    bounds = axial_bounds(outer, body)
    if not _same(bounds[0], low, tolerance) or not _same(bounds[1], high, tolerance):
        raise ValueError('The round boundaries do not match the stock height.')
    bore_face, inner = inside[0] if inside else (None, None)
    if inner is not None:
        if cad.GeomType.SPHERE in (outer.kind, inner.kind):
            raise ValueError('The inner and outer walls must be coaxial cylinders or cones.')
        tolerance = max(tolerance, inner.tolerance)
        inner = _normalize_wall(outer, inner, low, high, tolerance)
    if min(outer.radius(z) - (inner.radius(z) if inner else 0.) for z in (low, high)) <= tolerance:
        raise ValueError('The round stock has a collapsed end or intersecting walls.')
    if inner and min(inner.radius(z) for z in (low, high)) <= tolerance:
        raise ValueError('The bore must remain open at both end planes.')
    ends = _proved_caps(body, outer, inner, caps, low, high, tolerance)
    volume = _volume(outer, low, high) - (_volume(inner, low, high) if inner else 0.)
    if not _same(body.volume, volume, tolerance**2):
        raise ValueError('The selected round stock contains unrelated geometry.')
    return shell_face, outer, bore_face, inner, ends, tolerance


def offset_round_stock(body, assignments):
    """Move independent cap and wall supports in an order-independent rebuild."""
    outer_face, outer, inner_face, inner, ends, tol = _prove_round_stock(body)
    min_z = outer.start - _distance(ends[0], assignments)
    max_z = outer.end + _distance(ends[1], assignments)
    outside = _distance(outer_face, assignments) * math.hypot(1., outer.slope)
    outside_model = replace(outer, base_radius=outer.base_radius + outside, start=min_z, end=max_z)
    inside_model = None
    if inner is not None:
        inward = _distance(inner_face, assignments) * math.hypot(1., inner.slope)
        inside_model = replace(inner, base_radius=inner.base_radius - inward, start=min_z, end=max_z)
    return rebuild_round_stock(outside_model, inside_model, min_z, max_z, tol)


def rebuild_round_stock(outside_model, inside_model, min_z, max_z, tol):
    """Build and independently verify the requested two-ended round stock."""
    if max_z - min_z <= tol:
        raise ValueError('The two offset cap planes would cross or collapse.')
    if outside_model.kind == cad.GeomType.SPHERE and (min_z <= -outside_model.base_radius + tol
                                                     or max_z >= outside_model.base_radius - tol):
        raise ValueError('An offset cap would reach or pass a spherical pole.')
    for station in (min_z, max_z):
        bore = inside_model.radius(station) if inside_model else 0.
        if (inside_model and bore <= tol) or outside_model.radius(station) - bore <= tol:
            raise ValueError('The offsets would close the bore, cross the apex, or make the walls intersect.')
    result = round_band(outside_model, min_z, max_z)
    if inside_model:
        tool = round_band(inside_model, min_z, max_z)
        result = _solid_result(result.cut(tool))
        if result is None or len(result.solids()) != 1:
            raise ValueError('The independent wall offsets did not leave one closed solid.')
        result = result.solids()[0]
    if not result.is_valid:
        raise ValueError('Could not rebuild a valid round stock with these offsets.')
    _, checked_outer, _, checked_inner, checked_caps, verify_tol = _prove_round_stock(result)
    if (outside_model.axis.cross(checked_outer.axis).length > 1.e-9
            or (checked_outer.center - outside_model.center).cross(outside_model.axis).length > verify_tol
            or ((inside_model is None) != (checked_inner is None))):
        raise ValueError('The rebuilt round stock did not retain the original axis and bore topology.')
    if any(not _same(outside_model.station(cap.center()), station, verify_tol)
           for cap, station in zip(sorted(checked_caps, key=lambda cap: outside_model.station(cap.center())),
                                   (min_z, max_z), strict=True)):
        raise ValueError('The rebuilt round stock did not preserve the requested cap positions.')
    for requested, verified in ((outside_model, checked_outer), (inside_model, checked_inner)):
        if requested is None:
            continue
        if requested.kind != verified.kind or any(
                not _same(requested.radius(z), verified.radius(verified.station(requested.point(z))), verify_tol)
                for z in (min_z, max_z)):
            raise ValueError('The rebuilt round stock did not preserve the requested radii.')
    return result
