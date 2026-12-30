"""Separate sketch elevation from local extrusion geometry during synthesis."""

from copy import deepcopy
from math import isclose
from types import SimpleNamespace

import build123d as cad


def local_coordinates(graph, plan, names):
    """Translate only copies. Input profiles and their selection witnesses stay in world space."""
    local = deepcopy(plan)
    planes = {}
    supports = {}
    shifts = []
    origins = {}
    for step, name in zip(local['steps'], names, strict=True):
        kind = step['kind']
        if kind == 'datum_plane':
            frame = step['frame']
            if 'axis' not in frame or 'face' in frame:
                continue
            axis = frame['axis']
            elevation = frame['origin'][axis]
            frame['origin'][axis] = 0.
            planes[step['id']] = (axis, elevation, name)
        elif kind == 'planar_sketch' and step['source'] in planes:
            axis, amount, label = planes[step['source']]
            origins[step['id']] = (axis, amount)
            supports[name] = (label, amount)
        elif kind in ('primitive', 'extrude'):
            if kind == 'primitive':
                height = step['dims'][-1][0]
                z = step['center'][2][0]
                # Retain a face already coincident with an origin plane.
                if isclose(abs(z), height/2, abs_tol=1e-9, rel_tol=0.):
                    axis, amount = 2, 0.
                else:
                    axis, amount = 2, z - height/2
                    step['center'][2] = [height/2, '']
                    supports[name] = (name + ' (Plane)', amount)
            else:
                axis, amount = origins.get(step['source'], (2, 0.))
            shift = tuple(amount if i == axis else 0. for i in range(3))
            if step['op'] == 'new_body':
                shifts.extend([shift] * (len(step['expected']) - len(shifts)))
    if not any(any(v) for v in shifts):
        return graph, local, supports, ()
    # Boolean edits need the previous state in its own coordinate system.
    if any(s.get('op', 'new_body') != 'new_body' or s['kind'] == 'fillet' for s in local['steps']):
        raise ValueError('Offset sketch supports require independent new bodies.')
    bodies = graph.latest_solid.solids()
    if len(bodies) != len(shifts):
        raise ValueError('Unexpected independent body count.')
    moved = [body.moved(cad.Location(tuple(-v for v in shift)))
             for body, shift in zip(bodies, shifts, strict=True)]
    source = SimpleNamespace(features=graph.features, parameters=graph.parameters,
                             results=graph.results, latest_solid=cad.Compound(moved))
    return source, local, supports, tuple(tuple(v/10 for v in xyz) for xyz in shifts)


def entity_offsets(history, shifts):
    """Associate each generated vertex, edge and surface with its creation state."""
    from UI.model.f3d_asm import _records, _number, _INT

    positions = {}
    if not shifts:
        return positions
    seen = set()
    for name, fields in _records(history, history.index(b'\r\x09asmheader')):
        if name != 'delta_state':
            continue
        state = _number(fields[0], _INT)
        if state == 2:
            continue
        if not 3 <= state <= len(shifts)+2 or state in seen:
            raise ValueError('Inconsistent ASM state for sketch placement.')
        seen.add(state)
        for i in range(14, len(fields)-3, 3):
            obj = _number(fields[i])
            if obj in positions:
                raise ValueError('Overlapping ASM creation states.')
            positions[obj] = shifts[state-3]
    if len(seen) != len(shifts):
        raise ValueError('Missing ASM sketch placement.')
    return positions
