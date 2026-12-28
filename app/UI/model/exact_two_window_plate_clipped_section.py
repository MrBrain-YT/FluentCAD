"""Finite plate cuts of the outside arcs in an exact two-window sector."""
from dataclasses import dataclass

import build123d as cad

from UI.model.exact_cylinder_sector_plate_clipped import _plate_sides, _trim_outer_arc, _verify_both_trims
from UI.model.exact_cylinder_two_window_section import (
    SectorSectionEndpoint, _oriented_section_arc, _original_wall_edge, _prepare_two_window_section,
)


@dataclass(frozen=True)
class PlateClippedEndpoint:
    role: SectorSectionEndpoint
    edge: cad.Edge
    on_plate: bool = False


@dataclass(frozen=True)
class PlateClippedTwoWindowArc:
    start: PlateClippedEndpoint
    end: PlateClippedEndpoint
    edge: cad.Edge


def _plate_owner(section, owner, point):
    # The analytic half-plane picked this side. Certify the constructed
    # endpoint on the corresponding finite existing edge, without admitting
    # a competing plate corner or a wall boundary at the same endpoint.
    vertex = cad.Vertex(*point)
    epsilon = section.tolerance
    cut = [edge for edge in section.plate.edges() if edge.distance_to(vertex) <= epsilon]
    if (len(cut) != 1 or not cut[0].is_same(owner)
            or any(edge.distance_to(vertex) <= epsilon for edge in section.wall.edges())
            or len(owner.vertices()) != 2 or any((v.center()-point).length <= 4.*epsilon for v in owner.vertices())):
        raise ValueError('The ellipse must end on only one verified plate edge, clear of the wall boundaries.')
    return PlateClippedEndpoint(SectorSectionEndpoint(None, 'plate-edge'), owner, True)


def exact_plate_clipped_two_window_sector(first, second):
    """Only exterior ends may change owner; every window crossing must survive."""
    section = _prepare_two_window_section(first, second)
    sides = tuple(_plate_sides(section.plate,section.frame,section.cylinder,section.height))
    tolerance = section.tolerance
    eps_u = 4.*tolerance/section.minor
    result = []
    for i, ((lo,start),(hi,end)) in enumerate(section.intervals):
        plate_side = None
        if i in (0,2):
            lo,hi,plate_side = _trim_outer_arc(sides,section.native,section.height,lo,hi,
                                               start=i==0,tolerance=tolerance,eps_u=eps_u)
        elif any(side.clearance.bounds_on(lo,hi)[0] <= tolerance for side in sides):
            raise ValueError('The plate must leave all four window crossings and the middle sector arc intact.')
        arc = _oriented_section_arc(section,lo,hi)
        endpoints = []
        for t,role in ((0,start),(1,end)):
            point = arc.position_at(t)
            if plate_side is not None and (i,t) in ((0,0),(2,1)):
                endpoints.append(_plate_owner(section,plate_side,point))
            else:
                endpoints.append(PlateClippedEndpoint(role,_original_wall_edge(section,role,point)))
        result.append(PlateClippedTwoWindowArc(*endpoints,arc))
    if not any(point.on_plate for arc in result for point in (arc.start,arc.end)):
        raise ValueError('This mode requires the plate to trim at least one exterior two-window sector arc.')
    _verify_both_trims(result,section.wall,section.plate,section.frame,section.major,section.minor,tolerance)
    return tuple(result)
