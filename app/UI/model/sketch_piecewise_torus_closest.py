"""Finite line-to-torus projection when every exact piece is a native circle."""
from dataclasses import dataclass
import math

import build123d as cad
from scipy.optimize import brentq

from UI.model.sketch_piecewise_cylinder_closest import (
    RoundClosestPath, RoundClosestPiece, _SourceChart, _merged_events,
)
from UI.model.sketch_trimmed_round_closest import NativeAxes, _coaxial_circle, _curve_arc
from UI.model.toroidal_surface_tools import toroidal_trim


PIECEWISE_TORUS_CLOSEST = 'closest_piecewise_torus'
PIECEWISE_TORUS_ARCHIVE = 534
PIECEWISE_TORUS_ARC_CLOSEST = 'closest_piecewise_torus_arc'
PIECEWISE_TORUS_ARC_ARCHIVE = 538
PIECEWISE_TORUS_MAX_PIECES = 9
_MIN_INTERVAL = 4.e-13
_CORE = 'Closest Point is ambiguous at the toroidal meridian center.'
_MINOR_TIE = 'Closest Point is ambiguous between the two toroidal minor boundaries.'
_NONCIRCLE = 'The nearest path varies in both toroidal angles and is not an exact circular chain.'
_BAD_PATH = 'Could not verify the exact finite toroidal closest path.'
_POINT = 'The segment projects to a single toroidal point.'


@dataclass(frozen=True)
class _TorusChart(_SourceChart):
    minor: float
    full_minor: bool
    _axis_error = 'Closest Point is ambiguous on the torus rotation axis.'
    _ambiguous_error = 'Closest Point is ambiguous between the two toroidal azimuth boundaries.'

    @classmethod
    def from_edge(cls, edge, face):
        ring = toroidal_trim(face)
        u0, u1, v0, v1 = ring.bounds
        return cls._from_native(edge, ring.adaptor, ring.model, ring.major,
                                ((u0, u1), (v0, v1)), ring.full_u, ring.minor, ring.full_v)

    @property
    def arithmetic_tolerance(self):
        return 2.e-12 * max(1., self.radius, self.first.length, self.delta.length)

    @property
    def fixed_azimuth(self):
        p = self.first
        q = p + self.delta
        norm = max(math.hypot(p.X, p.Y), math.hypot(q.X, q.Y))
        return abs(p.X * q.Y - p.Y * q.X) <= self.arithmetic_tolerance * norm

    @property
    def equatorial(self):
        return max(abs(self.first.Z), abs(self.first.Z + self.delta.Z)) <= self.arithmetic_tolerance

    def v_is_stationary(self, angular):
        return self.equatorial

    def azimuth_travel(self, a, b, first, last):
        return math.remainder(last - first, math.tau)

    def ray(self, u):
        return self.x_axis * math.cos(u) + self.y_axis * math.sin(u)

    def meridian(self, t, u=None):
        p = self.coordinates(t)
        rho = math.hypot(p.X, p.Y) if u is None else p.X * math.cos(u) + p.Y * math.sin(u)
        return rho - self.radius, p.Z

    def _rho_derivative(self, t):
        p = self.coordinates(t)
        return (p.X * self.delta.X + p.Y * self.delta.Y) / math.hypot(p.X, p.Y)

    def _roots(self, a, b, u, radial, axial):
        """All zeros of a linear form in meridian coordinates on [a,b].

        At a fixed azimuth the form is affine. Otherwise radial distance
        is sqrt of a positive quadratic and has monotone derivative.
        Thus the form has at most one extremum and each root is isolated
        on an exactly monotone interval, without angular sampling.
        """
        def measure(t):
            depth, z = self.meridian(t, u)
            return radial * depth + axial * z

        intervals = [a, b]
        if u is None and not self.fixed_azimuth and radial != 0.:
            def derivative(t):
                return radial * self._rho_derivative(t) + axial * self.delta.Z

            left, right = derivative(a), derivative(b)
            if (left < 0. < right) or (right < 0. < left):
                intervals.insert(1, brentq(derivative, a, b, xtol=2.e-15))
        signed = tuple(measure(t) for t in intervals)
        tol = self.arithmetic_tolerance
        roots = [t for t, value in zip(intervals, signed, strict=True) if abs(value) <= tol]
        for lo, hi, first, last in zip(intervals[:-1], intervals[1:], signed[:-1], signed[1:], strict=True):
            if first * last < 0.:
                root = brentq(measure, lo, hi, xtol=2.e-15)
                if abs(measure(root)) > tol:
                    raise ValueError(_BAD_PATH)
                roots.append(root)
        return roots

    def _ray_events(self, a, b, u, angle):
        x, y = math.cos(angle), math.sin(angle)
        candidates = self._roots(a, b, u, -y, x)
        return [t for t in candidates
                if (d := self.meridian(t, u))[0] * x + d[1] * y > 0.]

    def _verify_not_core(self, a, b, u):
        tol = self.tolerance * .05
        probes = [a, b]
        if self.equatorial:
            probes.extend(self._roots(a, b, u, 1., 0.))
        elif self.delta.Z != 0.:
            t = -self.first.Z / self.delta.Z
            if a < t < b:
                probes.append(t)
        if any(math.hypot(*self.meridian(t, u)) <= tol for t in probes):
            raise ValueError(_CORE)

    def _minor_angle(self, depth, height):
        tol = self.tolerance * .05
        if math.hypot(depth, height) <= tol:
            raise ValueError(_CORE)
        raw = math.atan2(height, depth)
        if self.full_minor:
            return raw, 'middle'
        lo, hi = self.z
        tie = lo - .5 * (math.tau - (hi - lo))
        if (depth * math.cos(tie) + height * math.sin(tie) > 0.
                and abs(height * math.cos(tie) - depth * math.sin(tie)) <= tol):
            raise ValueError(_MINOR_TIE)
        angle = tie + (raw - tie) % math.tau
        if angle <= lo:
            return lo, 'bottom'
        if angle >= hi:
            return hi, 'top'
        return angle, 'middle'

    def closest_uv(self, t):
        u, angular = self._angle(t)
        v, axial = self._minor_angle(*self.meridian(t, u if angular != 'inside' else None))
        return u, v, angular, axial

    def intervals(self):
        angular_cuts = _merged_events(self._angular_events())
        result = []
        for a, b in zip(angular_cuts[:-1], angular_cuts[1:], strict=True):
            u, angular = self._angle(.5 * (a + b))
            azimuth = None if angular == 'inside' else u
            self._verify_not_core(a, b, azimuth)
            cuts = [a, b]
            if not self.full_minor:
                lo, hi = self.z
                tie = lo - .5 * (math.tau - (hi - lo))
                if self._ray_events(a, b, azimuth, tie):
                    raise ValueError(_MINOR_TIE)
                for rim in (lo, hi):
                    cuts.extend(self._ray_events(a, b, azimuth, rim))
            events = sorted(set(cuts))
            for first, last in zip(events[:-1], events[1:], strict=True):
                if last - first <= _MIN_INTERVAL:
                    continue
                _, _, which, height = self.closest_uv(.5 * (first + last))
                role = which, height
                if result and result[-1][2] == role:
                    result[-1] = result[-1][0], last, role
                else:
                    result.append((first, last, role))
        return result


@dataclass(frozen=True)
class _TorusArcChart(_TorusChart):
    source_radius: float
    source_z: float
    first_angle: float
    travel: float

    @classmethod
    def from_edge(cls, edge, face):
        ring = toroidal_trim(face)
        axes = NativeAxes.of(ring.model)
        tol = max(1.e-10, ring.accuracy * .002)
        radius, height, start, travel = _coaxial_circle(edge, axes, tol)
        if edge.is_closed:
            raise ValueError('Choose an open coaxial arc for a piecewise toroidal projection.')
        u0, u1, v0, v1 = ring.bounds
        point = cad.Vector(radius * math.cos(start), radius * math.sin(start), height)
        endpoint = cad.Vector(radius * math.cos(start + travel), radius * math.sin(start + travel), height)
        if max(radius, abs(height)) > 1.e6 or radius * abs(travel) <= ring.accuracy:
            raise ValueError('The coaxial source arc is outside the supported toroidal projection range.')
        return cls(ring.adaptor, axes.center, axes.x, axes.y, axes.normal, ring.major,
                   (u0,u1), (v0,v1), ring.full_u, point, endpoint - point, ring.minor, ring.full_v,
                   radius, height, start, travel)

    def coordinates(self, t):
        theta = self.first_angle + self.travel * t
        return cad.Vector(self.source_radius * math.cos(theta), self.source_radius * math.sin(theta), self.source_z)

    @property
    def fixed_azimuth(self):
        return False

    @property
    def equatorial(self):
        return abs(self.source_z) <= self.arithmetic_tolerance

    def v_is_stationary(self, angular):
        return angular == 'inside' or self.equatorial

    def azimuth_travel(self, a, b, first, last):
        return self.travel * (b - a)

    def _station_events(self, angle):
        low, high = sorted((self.first_angle, self.first_angle + self.travel))
        period = math.floor((low - angle) / math.tau)
        for lap in range(period, period + 3):
            event = angle + lap * math.tau
            if low - 1.e-11 <= event <= high + 1.e-11:
                yield min(1., max(0., (event - self.first_angle) / self.travel))

    def _angular_events(self):
        if self.full:
            return [0., 1.]
        tie = self.u[0] - .5 * (math.tau - (self.u[1] - self.u[0]))
        if tuple(self._station_events(tie)):
            raise ValueError(self._ambiguous_error)
        return [0., 1., *(t for bound in self.u for t in self._station_events(bound))]

    def _roots(self, a, b, u, radial, axial):
        if u is None:
            value = radial * (self.source_radius - self.radius) + axial * self.source_z
            return [a, b] if abs(value) <= self.arithmetic_tolerance else []
        # The nearest restricted azimuth can differ from the source by
        # at most half the omitted sector, strictly less than pi. The
        # interval never straddles the chosen azimuth (split earlier).
        # Therefore the restricted projected radial depth is monotone.
        def value(t):
            depth, z = self.meridian(t, u)
            return radial * depth + axial * z

        lo, hi = value(a), value(b)
        roots = [t for t, f in ((a,lo),(b,hi)) if abs(f) <= self.arithmetic_tolerance]
        if lo * hi < 0.:
            event = brentq(value, a, b, xtol=2.e-15)
            if abs(value(event)) > self.arithmetic_tolerance:
                raise ValueError(_BAD_PATH)
            roots.append(event)
        return roots


def _native_piece(chart, a, b, role):
    angular, axial = role
    fixed_u = angular != 'inside' or chart.fixed_azimuth
    fixed_v = axial != 'middle' or chart.v_is_stationary(angular)
    if not fixed_u and not fixed_v:
        raise ValueError(_NONCIRCLE)
    u0, v0, _, _ = chart.closest_uv(a)
    u1, v1, _, _ = chart.closest_uv(b)
    tol = chart.tolerance
    first, last, middle = (chart.foot(t) for t in (a, b, .5 * (a + b)))
    if fixed_u and fixed_v:
        if max((first - last).length, (first - middle).length) <= tol:
            return None
        raise ValueError(_BAD_PATH)
    if fixed_u:
        center_u, _, _, _ = chart.closest_uv(.5 * (a + b))
        ray = chart.ray(center_u)
        center = chart.center + ray * chart.radius
        x, y = ray, chart.axis
        radius, start, travel = chart.minor, v0, math.remainder(v1 - v0, math.tau)
    else:
        _, center_v, _, _ = chart.closest_uv(.5 * (a + b))
        center = chart.center + chart.axis * (chart.minor * math.sin(center_v))
        x, y = chart.x_axis, chart.y_axis
        radius = chart.radius + chart.minor * math.cos(center_v)
        start, travel = u0, chart.azimuth_travel(a, b, u0, u1)
    if radius * abs(travel) <= tol:
        if abs(travel) * radius <= chart.arithmetic_tolerance and (first - middle).length <= tol:
            return None
        raise ValueError(_BAD_PATH)
    edge = _curve_arc(center, x, y, radius, start, travel, tol)
    if ((first - edge.position_at(0.)).length > tol
            or (last - edge.position_at(1.)).length > tol
            or edge.distance_to(cad.Vertex(*middle)) > tol):
        raise ValueError(_BAD_PATH)
    return RoundClosestPiece(f'{angular}-{axial}', (a, b), edge)


def closest_piecewise_torus(edge, face):
    """Project onto a proved regular rectangular toroidal trim.

    For every minor angle the major radius is positive, so maximizing
    azimuth alignment is independent of minor angle. At that azimuth the
    remaining problem is a nearest point on a finite circle in a plane.
    Boundary changes are solved before constructing any native geometry.
    """
    return _path_on_chart(_TorusChart.from_edge(edge, face))


def closest_piecewise_torus_arc(edge, face):
    """Preserve native meridians and parallels of a finite coaxial source arc."""
    return _path_on_chart(_TorusArcChart.from_edge(edge, face))


def _path_on_chart(chart):
    pieces = tuple(piece for a, b, role in chart.intervals()
                   if (piece := _native_piece(chart, a, b, role)) is not None)
    if not pieces:
        raise ValueError(_POINT)
    if (len(pieces) > PIECEWISE_TORUS_MAX_PIECES or any(piece.edge.is_closed for piece in pieces)
            or any((left.edge.position_at(1.) - right.edge.position_at(0.)).length > chart.tolerance
                   for left, right in zip(pieces, pieces[1:]))
            or not cad.Wire(tuple(piece.edge for piece in pieces)).is_valid):
        raise ValueError(_BAD_PATH)
    return RoundClosestPath(pieces)
