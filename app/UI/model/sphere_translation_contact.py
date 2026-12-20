"""Continuous strict-overlap entry times for spheres and certified box faces."""

from dataclasses import dataclass
from fractions import Fraction


@dataclass(frozen=True)
class ContactSphere:
    center: tuple
    radius: float


def certified_sphere(body):
    import math

    import build123d as cad
    from OCP.BRepAdaptor import BRepAdaptor_Surface

    faces = body.faces()
    if not (body.is_valid and len(faces) == 1 and faces[0].geom_type == cad.GeomType.SPHERE):
        return None
    support = BRepAdaptor_Surface(faces[0].wrapped, True).Sphere()
    center, radius = cad.Vector(support.Location().Coord()), float(support.Radius())
    if (not math.isfinite(radius) or radius <= 1.e-6 or not all(math.isfinite(value) for value in center)
            or not math.isclose(body.volume, 4. / 3. * math.pi * radius ** 3, rel_tol=1.e-9, abs_tol=1.e-10)
            or not math.isclose(faces[0].area, 4. * math.pi * radius ** 2, rel_tol=1.e-9, abs_tol=1.e-10)):
        return None
    return center, radius


def _dot(left, right):
    return sum(a * b for a, b in zip(left, right, strict=True))


def _entry(relative, shift, half, radius, *, domain=None):
    """Solve point-to-box squared distance on intervals with the same nearest feature.

    Sphere-sphere is the zero-half-length special case. Arithmetic and strict
    grazing classification use exact ratios of the certified input values.
    """
    r, v, h = (tuple(map(Fraction, values)) for values in (relative, shift, half))
    limit = Fraction(radius) ** 2

    def distance(t):
        return sum(max(Fraction(0), abs(a + b * t) - extent) ** 2
                   for a, b, extent in zip(r, v, h, strict=True))

    low, high = (Fraction(0), Fraction(1)) if domain is None else (domain.start, domain.end)
    if low == 0 and (domain is None or domain.includes_start) and distance(low) < limit:
        return low, True
    bounds = {low, high}
    for initial, speed, extent in zip(r, v, h, strict=True):
        if speed:
            for face in (-extent, extent):
                cross = (face - initial) / speed
                if low < cross < high:
                    bounds.add(cross)
    ordered = sorted(bounds)
    for lo, hi in zip(ordered, ordered[1:]):
        center = (lo + hi) / 2
        constant, velocity = [], []
        for a, b, extent in zip(r, v, h, strict=True):
            point = a + b * center
            if point < -extent:
                constant.append(a + extent)
                velocity.append(b)
            elif point > extent:
                constant.append(a - extent)
                velocity.append(b)
        speed = _dot(velocity, velocity)
        closest = min(hi, max(lo, -_dot(velocity, constant) / speed)) if speed else lo
        if distance(closest) >= limit:
            continue
        if distance(lo) <= limit:
            return lo, False
        # The distance polynomial is monotone from lo to its minimum. Keep
        # the first outside bound; motion must never step into the obstacle.
        outside, inside = lo, closest
        for _ in range(64):
            mid = (outside + inside) / 2
            if distance(mid) < limit:
                inside = mid
            else:
                outside = mid
        return outside, False
    return None, False


def sphere_contact_entry(moving, stationary, displacement):
    if isinstance(moving, ContactSphere) and isinstance(stationary, ContactSphere):
        center = tuple(Fraction(a) - Fraction(b) for a, b in zip(moving.center, stationary.center, strict=True))
        return _entry(center, displacement, (0, 0, 0), Fraction(moving.radius) + Fraction(stationary.radius))
    if isinstance(moving, ContactSphere):
        sphere, box = moving, stationary
        speed = displacement
    else:
        sphere, box = stationary, moving
        speed = tuple(-value for value in displacement)
    delta = tuple(Fraction(a) - Fraction(b) for a, b in zip(sphere.center, box.center, strict=True))
    frame = tuple(tuple(map(Fraction, axis)) for axis in box.axes)
    return _entry(tuple(_dot(delta, axis) for axis in frame), tuple(_dot(speed, axis) for axis in frame),
                  box.half_lengths, sphere.radius)
