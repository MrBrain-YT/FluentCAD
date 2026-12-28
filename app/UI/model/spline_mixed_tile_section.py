"""Assemble exact native intersection segments with locally chosen transverse axes."""
from dataclasses import dataclass
import math

import numpy as np
from OCP.GeomConvert import GeomConvert_CompCurveToBSplineCurve

from UI.model.curve_spans import make_curve_edge, native_curve
from UI.model.exact_spline_spline_section import (
    SplineSectionAxisError, _conditioned_sections, _join, _oriented_section, _windows,
)
from UI.model.spline_spline_openings import clip_section_openings
from UI.model.sweep_curved_rail import _casteljau


_WORLD = 1.e-7
_UV = 1.e-8
_MAX_PIECES = 128
_BAD_JOIN = 'The locally resolved spline sections do not make a unique transverse native tile junction.'


@dataclass(frozen=True)
class _Endpoint:
    position: tuple
    velocity: tuple
    world: object
    boundary: tuple | None


@dataclass(frozen=True)
class _Piece:
    edge: object
    start: _Endpoint
    end: _Endpoint
    cell: tuple
    exchange: bool


def _endpoint_parameter(controls, station, cell, exchange):
    p, w = _casteljau(controls, station)
    dp, dw = _casteljau((len(controls) - 1) * np.diff(controls, axis=0), station)
    if abs(w) <= 1.e-12:
        raise ValueError(_BAD_JOIN)
    transverse = p / w
    slope = (dp - transverse * dw) / w
    x, y = (station, transverse) if exchange else (transverse, station)
    dx, dy = (1., slope) if exchange else (slope, 1.)
    u0,u1,v0,v1 = cell
    return (u0 + x * (u1-u0), v0 + y * (v1-v0)), (dx * (u1-u0), dy * (v1-v0))


def _edge_boundary(position, cell):
    bounds = (cell[:2], cell[2:])
    candidates = [(axis, side) for axis, pair in enumerate(bounds)
                  for side, bound in enumerate(pair) if abs(position[axis]-bound) <= _UV]
    if len(candidates) > 1:
        # A corner can have more than two neighboring tiles. Do not infer
        # a diagonal continuation or resolve a branch by nearest points.
        if not any(abs(x) <= _UV or abs(x-1.) <= _UV for x in position):
            raise ValueError(_BAD_JOIN)
        return None
    return candidates[0] if candidates else None


def _endpoint(controls, station, world, cell, exchange, reversed_direction):
    uv, tangent = _endpoint_parameter(controls, station, cell, exchange)
    if reversed_direction:
        tangent = tuple(-n for n in tangent)
    return _Endpoint(uv, tangent, world, _edge_boundary(uv, cell))


def _join_compatible(a, b):
    left, right = a.end, b.start
    if left.boundary is None or right.boundary is None or a.cell == b.cell:
        return False
    axis, side = left.boundary
    if right.boundary != (axis, 1-side):
        return False
    offset = axis * 2
    border = a.cell[offset + side]
    if b.cell[offset + 1-side] != border or not _UV < border < 1.-_UV:
        return False
    common_axis = 2-offset
    if a.cell[common_axis:common_axis+2] != b.cell[common_axis:common_axis+2]:
        return False
    # Positive projection onto the outgoing direction proves neither
    # section terminates tangentially on the edge or doubles back.
    direction = 1. if side else -1.
    return all(ep.velocity[axis] * direction > _UV * math.hypot(*ep.velocity) for ep in (left,right))


def _needs_neighbor(endpoint):
    return endpoint.boundary is not None and not any(
        abs(value) <= _UV or abs(value-1.) <= _UV for value in endpoint.position)


def _edge_curve(edge):
    curve, _, _ = native_curve(edge)
    return curve if edge.is_forward else curve.Reversed()


def _join_oriented(sections):
    if len(sections) == 1:
        return sections[0]
    converter = GeomConvert_CompCurveToBSplineCurve(_edge_curve(sections[0]))
    for edge in sections[1:]:
        if not converter.Add(_edge_curve(edge), _WORLD, True, True, 1):
            raise ValueError(_BAD_JOIN)
    final = make_curve_edge(converter.BSplineCurve())
    if (not final.is_valid or (final.position_at(0.)-sections[0].position_at(0.)).length > _WORLD
            or (final.position_at(1.)-sections[-1].position_at(1.)).length > _WORLD
            or not math.isclose(final.length, sum(edge.length for edge in sections),
                                rel_tol=2.e-7, abs_tol=_WORLD)):
        raise ValueError(_BAD_JOIN)
    return final


def _connect(pieces, *, with_axis_routes=False, allow_bounded_openings=True):
    successors, predecessors = {}, {}
    for i, a in enumerate(pieces):
        candidates = [j for j,b in enumerate(pieces) if j != i
                      and (a.end.world-b.start.world).length <= _WORLD]
        if len(candidates) > 1:
            raise ValueError(_BAD_JOIN)
        if candidates:
            j = candidates[0]
            if (j in predecessors or math.dist(a.end.position,pieces[j].start.position) > _UV
                    or not _join_compatible(a,pieces[j])):
                raise ValueError(_BAD_JOIN)
            successors[i] = j
            predecessors[j] = i
        elif _needs_neighbor(a.end):
            raise ValueError(_BAD_JOIN)
    for i, piece in enumerate(pieces):
        if i not in predecessors and _needs_neighbor(piece.start):
            raise ValueError(_BAD_JOIN)
    result, routes, visited = [], [], set()
    for i in range(len(pieces)):
        if i in predecessors:
            continue
        row, axis = [], []
        while i is not None:
            if i in visited:
                raise ValueError(_BAD_JOIN)
            visited.add(i)
            row.append(pieces[i].edge)
            coordinate = 'v' if pieces[i].exchange else 'u'
            if not axis or axis[-1] != coordinate:
                axis.append(coordinate)
            i = successors.get(i)
        result.append(_join_oriented(row))
        routes.append(''.join(axis))
    if len(visited) != len(pieces):
        raise ValueError('The mixed-axis spline crossing contains a cyclic or unresolved branch.')
    if with_axis_routes:
        if not any(len(route)>1 for route in routes):
            raise SplineSectionAxisError('The weighted spline section needs a connected U/V tile crossing.')
        return tuple(result),tuple(sorted(routes))
    return tuple(result)


def mixed_native_branches(cells, make_tile, first, second, *, with_axis_routes=False, allow_bounded_openings=True):
    pieces = []
    for cell in cells:
        exchange = False
        try:
            tile = make_tile(cell, False)
        except SplineSectionAxisError:
            tile = make_tile(cell, True)
            exchange = True
        coefficients = tile.coefficients
        for a,b in _windows(coefficients):
            for lo,hi in clip_section_openings(coefficients,a,b,tile.native_charts,
                                               allow_bounded_openings=allow_bounded_openings):
                native = _join(_conditioned_sections(tile.first,coefficients,lo,hi))
                if not native.is_valid or native.length <= _WORLD:
                    raise ValueError('The mixed-axis section contains a degenerate native span.')
                edge, reversed_direction = _oriented_section(native,first,second)
                t0,t1 = (hi,lo) if reversed_direction else (lo,hi)
                start = _endpoint(coefficients,t0,edge.position_at(0.),cell,exchange,reversed_direction)
                end = _endpoint(coefficients,t1,edge.position_at(1.),cell,exchange,reversed_direction)
                pieces.append(_Piece(edge,start,end,cell,exchange))
                if len(pieces)>_MAX_PIECES:
                    raise ValueError('The mixed-axis section exceeds its native branch span budget.')
    if {piece.exchange for piece in pieces} != {False,True}:
        raise SplineSectionAxisError('The saved mixed-axis section no longer uses both native directions.')
    return _connect(pieces,with_axis_routes=with_axis_routes)
