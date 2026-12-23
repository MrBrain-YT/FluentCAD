"""Finite trim events on one rational native intersection span."""
import math

import numpy as np
from scipy.optimize import brentq

from UI.model.sweep_curved_rail import _casteljau, _split_controls
from UI.model.variable_ring_loft import bernstein_product

_PARAMETER_TOL = 4.e-12
_VALUE_TOL = 1.e-7


def _stations(values):
    """Use derivative roots to isolate all monotone Bernstein intervals.

    A root at an extremum is included explicitly; a sign-only scan could
    miss both such a contact and a very short excluded interval. Evaluation
    and restriction remain in Bernstein form, not a power-basis fit.
    """
    scale = float(np.max(np.abs(values)))
    if scale <= 1.e-14 or len(values) == 1:
        return ()
    coefficients = values/scale
    epsilon = 2.5e-12
    # A positive or negative convex hull certifies absence of roots.
    if np.min(coefficients) > epsilon or np.max(coefficients) < -epsilon:
        return ()
    breaks = (0., *_stations((len(coefficients)-1)*np.diff(coefficients)), 1.)
    roots = []

    def value(parameter):
        return float(_casteljau(coefficients,parameter))

    for a,b in zip(breaks,breaks[1:]):
        y,z=value(a),value(b)
        if 0. < a < 1. and abs(y) <= epsilon:
            roots.append(a)
        if y*z < 0.:
            root=brentq(value,a,b,xtol=5.e-15)
            if _PARAMETER_TOL < root < 1.-_PARAMETER_TOL:
                roots.append(root)
    return _unique(roots)


def _unique(values):
    merged = []
    for item in sorted(values):
        if not merged or item-merged[-1] > _PARAMETER_TOL:
            merged.append(item)
    return tuple(merged)


def restrict_controls(controls, start, stop):
    """Native homogeneous de Casteljau restriction to [start,stop]."""
    if not 0. <= start < stop <= 1.:
        raise ValueError('Invalid native section trim interval.')
    if start == 0. and stop == 1.:
        return controls
    prefix,_ = _split_controls(controls,stop)
    _,result = _split_controls(prefix,start/stop)
    return result


def _certify(controls, windows, triangulated):
    stack = [(controls,0)]
    visited = 0
    while stack:
        rows,depth=stack.pop()
        visited += 1
        margins=rows[:,:-1]/rows[:,-1:]
        away=all(np.any(np.max(margins[:,window],axis=0) <= _VALUE_TOL) for window in windows)
        for triangles, boundary in triangulated:
            if not away:
                break
            outside = all(np.any(np.max(margins[:,tri],axis=0) <= _VALUE_TOL) for tri in triangles)
            on_rim = any(np.min(margins[:,edge]) >= -_VALUE_TOL for edge in boundary)
            away = outside or on_rim
        if np.min(margins[:,:4]) >= -_VALUE_TOL and away:
            continue
        if (np.min(margins[[0,-1],:4]) < -_VALUE_TOL or depth >= 14 or visited >= 4096):
            raise ValueError('Could not certify the trimmed crossing inside both finite extrusions.')
        left,right=_split_controls(rows,.5)
        stack.extend(((right,depth+1),(left,depth+1)))


def finite_extrusion_intervals(first, second, weights, extents, openings=(), ellipses=(), concave=()):
    """Intersect closed outer trim windows and subtract open inner ones.

    Each opening contributes four homogeneous signed inequalities. An
    interval is kept if it is inside all outer limits, and for each opening
    is on or outside at least one side. Boundary curves remain material.
    """
    a,b = extents
    if (not math.isfinite(a) or not math.isfinite(b) or min(a,b) <= _VALUE_TOL
            or not np.isfinite(weights).all() or min(weights) <= 0.):
        raise ValueError('Invalid finite extrusion travel or rational weights.')
    outer = (first,a*weights-first,second,b*weights-second)
    if ellipses:
        # A normalized ellipse contributes 1−x²−y² on denominator W².
        # Multiply linear-domain inequalities by positive W to classify
        # every boundary in the same degree and on the same denominator.
        def multiply(column):
            return np.asarray(bernstein_product(column,weights))

        square = multiply(weights)
        outer = tuple(multiply(column) for column in outer)
        openings = tuple(tuple(multiply(column) for column in group) for group in openings)
        openings += tuple((square-np.asarray(bernstein_product(x,x))-bernstein_product(y,y),)
                          for x,y in ellipses)
        concave = tuple((tuple(tuple(multiply(c) for c in triangle) for triangle in triangles),
                         tuple(tuple(multiply(c) for c in edge) for edge in boundary))
                        for triangles,boundary in concave)
        weights = square
    boundaries = []
    def allocate(groups):
        positions = []
        for group in groups:
            if not 1 <= len(group) <= 16:
                raise ValueError('Invalid native extrusion opening boundary count.')
            offset = len(boundaries)+4
            positions.append(slice(offset,offset+len(group)))
            boundaries.extend(group)
        return tuple(positions)
    windows = allocate(openings)
    triangulated = tuple((allocate(triangles),allocate(boundary)) for triangles,boundary in concave)
    constraints = np.column_stack((*outer,*boundaries,weights))
    if not np.isfinite(constraints).all():
        raise ValueError('Invalid native coefficients for finite extrusion trimming.')
    root_events = _unique(root for column in constraints.T[:-1] for root in _stations(column))
    if len(root_events) > 384:
        raise ValueError('The finite extrusion crossing exceeds its trim event budget.')
    cuts = (0.,*root_events,1.)
    included = []
    for left,right in zip(cuts,cuts[1:]):
        sample=_casteljau(constraints,(left+right)*.5)
        margins = sample[:-1]/sample[-1]
        if np.min(margins[:4]) < -_VALUE_TOL or any(
                np.min(margins[window]) > _VALUE_TOL for window in windows):
            continue
        # Artificial triangulation diagonals are interior; only the
        # original finite boundary segments remain visible as material.
        if any(any(np.min(margins[tri]) >= -_VALUE_TOL for tri in triangles)
               and not any(np.min(margins[edge]) >= -_VALUE_TOL for edge in boundary)
               for triangles,boundary in triangulated):
            continue
        _certify(restrict_controls(constraints,left,right),windows,triangulated)
        if included and abs(included[-1][1]-left) <= _PARAMETER_TOL:
            included[-1] = included[-1][0],right
        else:
            included.append((left,right))
    return tuple(included)
