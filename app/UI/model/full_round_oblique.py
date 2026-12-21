"""Exact semicylinder clipped by two oblique planar end faces."""
from dataclasses import dataclass
from math import isclose, pi

import build123d as cad
from OCP.BRepLib import BRepLib

from UI.model.full_round_annulus import Cut, _covered, _part


@dataclass(frozen=True)
class End:
    offset: float
    across: float
    depth: float

    def station(self, x, y):
        return self.offset + self.across * x + self.depth * y


def _patch(points):
    return cad.Face(cad.Wire.make_polygon(points, close=True))


def prepare_oblique_round(solid, cap, walls):
    bad = 'Full Round needs a planar strip with two parallel sides and two planar end faces.'
    if (len(cap.edges()) != 4 or len(cap.vertices()) != 4 or len(cap.wires()) != 1
            or any(e.geom_type != cad.GeomType.LINE for e in cap.edges())):
        raise ValueError(bad)
    origin = cap.center()
    x, y = walls[1].normal_at().normalized(), cap.normal_at().normalized()
    if abs(x.dot(y)) > 1.e-8 or x.dot(walls[0].normal_at().normalized()) > -1. + 1.e-8:
        raise ValueError(bad)
    z = x.cross(y).normalized()
    across = [(cad.Vector(v) - origin).dot(x) for v in cap.vertices()]
    low, high = min(across), max(across)
    width = high - low
    radius, middle = width / 2., (low + high) / 2.
    tol = max(1.e-6, width * 1.e-8)
    if width <= tol or min((cad.Vector(v) - origin).dot(y) for v in solid.vertices()) >= -radius - tol:
        raise ValueError('Full Round needs enough material below the center face.')

    by_side, by_end = {}, {}
    for edge in cap.edges():
        p, q = sorted((cad.Vector(v) - origin).dot(x) for v in edge.vertices())
        neighbors = [f for f in solid.faces() if not f.is_same(cap)
                     and any(e.is_same(edge) for e in f.edges())]
        if len(neighbors) != 1 or neighbors[0].geom_type != cad.GeomType.PLANE:
            raise ValueError(bad)
        face, = neighbors
        normal = face.normal_at().normalized()
        if abs(p - q) <= tol:
            side = -1 if abs(p - low) <= tol else 1
            if abs(p - (low if side < 0 else high)) > tol or side in by_side or not face.is_same(walls[(side + 1)//2]):
                raise ValueError(bad)
            by_side[side] = face
        else:
            dz = normal.dot(z)
            side = -1 if dz < 0 else 1
            if abs(p - low) > tol or abs(q - high) > tol or abs(dz) < .125 or side in by_end:
                raise ValueError(bad)
            end = End((face.center() - origin).dot(normal) / dz, -normal.dot(x) / dz, -normal.dot(y) / dz)
            by_end[side] = face, end
    if set(by_side) != {-1, 1} or set(by_end) != {-1, 1}:
        raise ValueError(bad)
    (left, a), (right, b) = by_end[-1], by_end[1]
    if min(b.station(w, d) - a.station(w, d) for w in (low, high) for d in (-radius, 0.)) <= tol:
        raise ValueError('The Full Round end planes cross in the rounding band.')

    def point(w, d, end):
        return origin + x * w + y * d + z * end.station(w, d)

    def section(d):
        return [point(w, d, end) for w, end in ((low, a), (high, a), (high, b), (low, b))]

    top, bottom = section(0.), section(-radius)
    top_face, bottom_face = _patch(top), _patch(bottom)
    if (not isclose(top_face.area, cap.area, rel_tol=5.e-8)
            or not _covered(cap, top_face, top_face.area, area=True)):
        raise ValueError(bad)
    patches = []
    for i, reference in enumerate((left, by_side[1], right, by_side[-1])):
        j = (i + 1) % 4
        patch = _patch((bottom[i], bottom[j], top[j], top[i]))
        if not _covered(reference, patch, patch.area, area=True):
            raise ValueError('Full Round sides and ends must cover the complete rounding band.')
        patches.append(patch)
    band = cad.Solid(cad.Shell([top_face, bottom_face, *patches]))
    length = lambda d: b.station(middle, d) - a.station(middle, d)
    volume = width * radius * length(-radius / 2.)
    if (not BRepLib.OrientClosedSolid_s(band.wrapped) or not band.is_valid
            or not isclose(band.volume, volume, rel_tol=5.e-8) or not _covered(solid, band, volume)):
        raise ValueError('Full Round requires intact material throughout the rounding band.')
    first = min(a.station(w, d) for w in (low, high) for d in (-radius, 0.)) - radius
    last = max(b.station(w, d) for w in (low, high) for d in (-radius, 0.)) + radius
    cylinder = cad.Solid.make_cylinder(radius, last - first, cad.Plane(
        origin + x * middle - y * radius + z * first, x_dir=x, z_dir=z), angle=180.)
    chips = tuple(_part(band.cut(cylinder)).solids())
    # The end-to-end length varies affinely across the band. Integrating
    # the retained semicircle uses its centroid measured from the diameter.
    loss = volume - .5*pi*radius**2 * length(-radius + 4.*radius/(3.*pi))
    if len(chips) != 2 or not isclose(sum(chip.volume for chip in chips), loss, rel_tol=5.e-8):
        raise ValueError('Could not form the exact oblique Full Round cuts.')
    return Cut(band, chips, loss)
