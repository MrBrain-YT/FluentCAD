"""Split a selected solid with a referenced plane or planar face."""
import math

import build123d as cad

from UI.model.operation_geometry import extrusion_target
from UI.model.solid_operations import _solid_result


def splitting_plane(selection, offset, source, source_id=None, names=None, results=None):
    if not math.isfinite(offset):
        raise ValueError('Enter a finite plane offset.')
    plane = extrusion_target(selection, source, source_id, names, results)
    if isinstance(plane, cad.Face):
        plane = cad.Plane(plane)
    if not isinstance(plane, cad.Plane):
        raise ValueError('Select a plane or a planar face.')
    return cad.Plane(plane.origin + plane.z_dir * offset, x_dir=plane.x_dir, z_dir=plane.z_dir)


def split_body(shape, index, plane):
    bodies = list(shape.solids())
    if type(index) is not int or not 0 <= index < len(bodies):
        raise ValueError('Select the body to split.')
    body = bodies[index]
    top, bottom = (_solid_result(side) for side in body.split(plane, keep=cad.Keep.BOTH))
    if top is None or bottom is None or not top.solids() or not bottom.solids():
        raise ValueError('The plane must cross the selected body.')
    if not top.is_valid or not bottom.is_valid:
        raise ValueError('The plane did not produce valid solids.')
    pieces = [*top.solids(), *bottom.solids()]
    if any(piece.volume <= 1e-9 for piece in pieces):
        raise ValueError('The split would produce a zero-volume piece.')
    bodies[index:index + 1] = pieces
    return cad.Part(bodies)
