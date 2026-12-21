"""Trim an exactly supported rectangular cap to an analytic semicylinder."""
from math import isclose, pi

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common

from UI.model.surface_operations import _validate


_UNSUPPORTED = ('Full Round needs a rectangular box or a rectangular cap with two parallel opposite '
                'sides and planar end faces across the rounding band.')


def _covered(shape, patch, dimension, expected):
    common = BRepAlgoAPI_Common(shape.wrapped, patch.wrapped)
    if not common.IsDone() or common.Shape().IsNull():
        return False
    overlap = cad.Compound(common.Shape())
    measure = sum(face.area for face in overlap.faces()) if dimension == 2 else overlap.volume
    return isclose(measure, expected, rel_tol=5e-8, abs_tol=1e-8)


def _patch(first, second, depth):
    return cad.Face(cad.Wire.make_polygon([first, second, second + depth, first + depth], close=True))


def _planar_cap_cut(shape, indices):
    """Round one locally rectangular cap without replacing its source body.

    No loose midpoint/mesh checks: require exact native overlap with the
    four planar support bands and with the complete cut slab. Material,
    pockets and other solids outside the slab are not rebuilt.
    """
    faces = list(shape.faces())
    if (len(indices) != 3 or len(set(indices)) != 3
            or any(type(i) is not int or not 0 <= i < len(faces) for i in indices) or not shape.is_valid):
        raise ValueError(_UNSUPPORTED)
    center, side_one, side_two = (faces[i] for i in indices)
    if any(face.geom_type != cad.GeomType.PLANE for face in (center, side_one, side_two)):
        raise ValueError(_UNSUPPORTED)
    owners = [solid for solid in shape.solids()
              if all(any(candidate.is_same(face) for candidate in solid.faces())
                     for face in (center, side_one, side_two))]
    if len(owners) != 1:
        raise ValueError(_UNSUPPORTED)
    solid, = owners
    edges = list(center.edges())
    corners = list(center.vertices())
    if len(center.wires()) != 1 or len(edges) != 4 or len(corners) != 4 or any(
            edge.geom_type != cad.GeomType.LINE for edge in edges):
        raise ValueError(_UNSUPPORTED)
    x, y = side_one.normal_at().normalized(), center.normal_at().normalized()
    if abs(x.dot(y)) > 1e-8 or x.dot(side_two.normal_at().normalized()) > -1 + 1e-8:
        raise ValueError(_UNSUPPORTED)
    z = x.cross(y).normalized()
    origin = center.center()
    points = [cad.Vector(vertex) - origin for vertex in corners]
    xs, zs = [p.dot(x) for p in points], [p.dot(z) for p in points]
    xl, xh, zl, zh = min(xs), max(xs), min(zs), max(zs)
    width, length = xh - xl, zh - zl
    tolerance = max(1e-6, max(width, length) * 1e-8)
    if min(width, length) <= tolerance or not isclose(center.area, width * length, rel_tol=5e-8):
        raise ValueError(_UNSUPPORTED)
    radius = width / 2.
    if min((cad.Vector(v) - origin).dot(y) for v in solid.vertices()) >= -radius - tolerance:
        raise ValueError('Full Round needs cap depth greater than half the distance between its side faces.')
    depth = -y * radius
    supports = list(solid.faces())
    expected_normals = {('x', 1): x, ('x', -1): -x, ('z', 1): z, ('z', -1): -z}
    verified = set()

    for edge in edges:
        p, q = (cad.Vector(v) for v in edge.vertices())
        px, qx, pz, qz = (p - origin).dot(x), (q - origin).dot(x), (p - origin).dot(z), (q - origin).dot(z)
        if abs(px - qx) <= tolerance and abs(abs(pz - qz) - length) <= tolerance:
            side = ('x', 1 if abs(px - xh) <= tolerance else -1)
            designated = side_one if side[1] == 1 else side_two
        elif abs(pz - qz) <= tolerance and abs(abs(px - qx) - width) <= tolerance:
            side = ('z', 1 if abs(pz - zh) <= tolerance else -1)
            designated = None
        else:
            raise ValueError(_UNSUPPORTED)
        adjacent = [face for face in supports if not face.is_same(center)
                    and any(witness.is_same(edge) for witness in face.edges())]
        if len(adjacent) != 1 or side in verified:
            raise ValueError(_UNSUPPORTED)
        face, = adjacent
        if (face.geom_type != cad.GeomType.PLANE or face.normal_at().dot(expected_normals[side]) < 1 - 1e-8
                or designated is not None and not face.is_same(designated)
                or not _covered(face, _patch(p, q, depth), 2, edge.length * radius)):
            raise ValueError(_UNSUPPORTED)
        verified.add(side)

    base = origin + z * zl + depth
    box = cad.Solid.make_box(width, radius, length, cad.Plane(base + x * xl, x_dir=x, z_dir=z))
    if not _covered(solid, box, 3, width * radius * length):
        raise ValueError('Full Round requires solid material throughout the rectangular rounding band.')
    arc = cad.Solid.make_cylinder(radius, length, cad.Plane(base + x * ((xl + xh) / 2), x_dir=x, z_dir=z),
                                  angle=180)
    removed = box.cut(arc)
    waste = _validate(cad.Part(list(removed)) if isinstance(removed, cad.ShapeList) else removed)
    expected_loss = (width * radius - pi * radius ** 2 / 2) * length
    if not isclose(waste.volume, expected_loss, rel_tol=5e-8):
        raise ValueError('Full Round could not form the exact semicircular cut.')
    from UI.model.full_round_annulus import Cut

    return solid, Cut(box, tuple(waste.solids()), expected_loss)


def prepare_round_cap(shape, indices, *, extended=False, tapered=False):
    if extended and len(indices) == 3 and len(set(indices)) == 3:
        faces = list(shape.faces())
        if all(type(i) is int and 0 <= i < len(faces) for i in indices):
            cap, *walls = (faces[i] for i in indices)
            owners = [solid for solid in shape.solids() if all(
                any(f.is_same(witness) for f in solid.faces()) for witness in (cap, *walls))]
            if len(owners) != 1 or not shape.is_valid:
                raise ValueError('Select the center and both sides on one valid body.')
            solid, = owners
            if all(wall.geom_type == cad.GeomType.CYLINDER for wall in walls):
                from UI.model.full_round_annulus import prepare_annular_round

                return solid, prepare_annular_round(solid, cap, walls)
            if all(f.geom_type == cad.GeomType.PLANE for f in (cap, *walls)):
                from UI.model.full_round_oblique import prepare_oblique_round
                from UI.model.full_round_tapered import prepare_tapered_round, tapered_selection

                if tapered and tapered_selection(shape,(indices,)):
                    return solid, prepare_tapered_round(solid, cap, walls)
                return solid, prepare_oblique_round(solid, cap, walls)
    return _planar_cap_cut(shape, indices)


def full_round_cap(shape, indices, *, extended=False, tapered=False):
    from UI.model.full_round_annulus import cut_independent_bands

    solid, cut = prepare_round_cap(shape, indices, extended=extended, tapered=tapered)
    rounded = cut_independent_bands(solid, [cut], isolate=tapered)
    return _validate(cad.Part([rounded if member.is_same(solid) else member for member in shape.solids()]))
