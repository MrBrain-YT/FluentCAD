"""Finite prefix of oriented CAD edges measured by native arc length."""
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge

from UI.model.plane_along_path import _native_path_sample, native_path_length

_TOLERANCE = 1e-7


def _trim_end(edge, station):
    adaptor, cut = _native_path_sample(edge, station)
    start = adaptor.FirstParameter() if edge.is_forward else adaptor.LastParameter()
    curve = BRep_Tool.Curve_s(edge.wrapped, adaptor.FirstParameter(), adaptor.LastParameter())
    maker = BRepBuilderAPI_MakeEdge(curve, min(start, cut), max(start, cut))
    if not maker.IsDone():
        raise ValueError('Could not trim the path at the requested distance.')
    trimmed = cad.Edge(maker.Edge())
    if not edge.is_forward:
        trimmed = trimmed.reversed()
    if (trimmed.position_at(0) - edge.position_at(0)).length > _TOLERANCE:
        raise ValueError('Could not retain the selected start of the path.')
    if abs(native_path_length(trimmed) - station) > _TOLERANCE * max(1.0, station):
        raise ValueError('The trimmed pipe path does not match the requested distance.')
    return trimmed


def finite_path_prefix(edges, fraction):
    """Use physical arc length, including partial end segments."""
    if (type(fraction) not in (int, float) or not math.isfinite(fraction) or not 0 < fraction <= 1):
        raise ValueError('Path distance must be greater than zero and at most one.')
    lengths = [native_path_length(edge) for edge in edges]
    station = math.fsum(lengths) * fraction
    if not math.isfinite(station) or station <= _TOLERANCE:
        raise ValueError('The requested path is too short.')
    chosen = []
    for edge, length in zip(edges, lengths, strict=True):
        if station >= length - _TOLERANCE:
            chosen.append(edge)
            station -= length
        elif station > _TOLERANCE:
            chosen.append(_trim_end(edge, station))
            break
        else:
            break
    if not chosen:
        raise ValueError('The requested path is too short.')
    return chosen
