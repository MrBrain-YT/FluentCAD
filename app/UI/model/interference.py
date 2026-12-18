"""Broad-phase filtering and exact OCC interference for solid body pairs."""

from dataclasses import dataclass
from math import isfinite
from typing import Iterator

import build123d as cad
from OCP.Standard import Standard_Failure


CAD_TOLERANCE = 1.e-7


@dataclass(frozen=True)
class Bounds:
    low: tuple[float, float, float]
    high: tuple[float, float, float]

    @classmethod
    def from_shape(cls, shape):
        box = shape.bounding_box()
        low, high = tuple(box.min), tuple(box.max)
        if not all(isfinite(a) and isfinite(b) and a <= b for a, b in zip(low, high)):
            raise ValueError('Body has invalid bounds.')
        return cls(low, high)

    def intersects(self, other, tolerance=CAD_TOLERANCE):
        return all(a <= d + tolerance and c <= b + tolerance
                   for a, b, c, d in zip(self.low, self.high, other.low, other.high))

    def overlap_depths(self, other):
        return tuple(min(b, d) - max(a, c) for a, b, c, d in zip(self.low, self.high, other.low, other.high))


@dataclass(frozen=True)
class InterferenceBody:
    identity: int
    name: str
    solid: cad.Solid


@dataclass(frozen=True)
class _BoundedBody:
    target: InterferenceBody
    bounds: Bounds


@dataclass(frozen=True)
class InterferenceResult:
    bodies: tuple[InterferenceBody, InterferenceBody]
    volume_mm3: float
    contact_area_mm2: float = 0.
    solid: object = None
    faces: tuple = ()
    contact_issue: str | None = None

    @property
    def key(self):
        return tuple(target.identity for target in self.bodies)

    @property
    def kind(self):
        return 'overlap' if self.volume_mm3 > 0. else 'coincident'


@dataclass(frozen=True)
class InterferenceIssue:
    names: tuple[str, ...]
    message: str


@dataclass(frozen=True)
class PairCheck:
    key: tuple[int, int]
    result: InterferenceResult | None = None
    issue: InterferenceIssue | None = None


def _axis_with_spread(bounds):
    # Choose the widest distribution of centers, rather than a fixed X
    # axis, to avoid a quadratic sweep for a long narrow vertical assembly.
    return max(range(3), key=lambda k: (max(box.low[k] + box.high[k] for box in bounds)
                                        - min(box.low[k] + box.high[k] for box in bounds), -k))


def _sweep(bodies, tolerance):
    if len(bodies) < 2:
        return
    axis = _axis_with_spread([item.bounds for item in bodies])
    active = []
    for current in sorted(bodies, key=lambda item: (item.bounds.low[axis], item.target.identity)):
        lower = current.bounds.low[axis]
        active = [previous for previous in active if previous.bounds.high[axis] + tolerance >= lower]
        for previous in active:
            if current.bounds.intersects(previous.bounds, tolerance):
                yield (previous, current) if previous.target.identity < current.target.identity else (current, previous)
        active.append(current)


def _flatten_faces(value):
    if value is None:
        return ()
    if isinstance(value, cad.Face):
        return (value,)
    if isinstance(value, (tuple, list)):
        return tuple(face for entry in value for face in _flatten_faces(entry))
    return tuple(value.faces()) if hasattr(value, 'faces') else ()


class InterferenceProbe:
    """Prepare a scan once and evaluate one real candidate at a time."""

    def __init__(self, targets, *, include_coincident=False, tolerance=CAD_TOLERANCE):
        if type(include_coincident) is not bool:
            raise ValueError('Invalid coincident-face setting.')
        if type(tolerance) not in (int, float) or not 1.e-12 <= tolerance <= .1:
            raise ValueError('Invalid interference tolerance.')
        bodies = tuple(targets)
        if len({body.identity for body in bodies}) != len(bodies):
            raise ValueError('Choose each body only once.')
        self.total_bodies = len(bodies)
        self.total_pairs = len(bodies) * (len(bodies) - 1) // 2
        self.tolerance = float(tolerance)
        self.include_coincident = include_coincident
        self.setup_issues = []
        self._faces = {}
        bounded = []
        for body in bodies:
            try:
                bounded.append(_BoundedBody(body, Bounds.from_shape(body.solid)))
            except (ValueError, RuntimeError, Standard_Failure) as exc:
                self.setup_issues.append(InterferenceIssue((body.name,), str(exc)))
        self._bounded = tuple(bounded)

    def candidate_keys(self):
        return (tuple(item.target.identity for item in pair) for pair in _sweep(self._bounded, self.tolerance))

    def _face_bounds(self, item):
        identity = item.target.identity
        if identity not in self._faces:
            self._faces[identity] = tuple((face, Bounds.from_shape(face)) for face in item.target.solid.faces())
        return self._faces[identity]

    def _intersect_faces(self, first, second):
        common = set()
        for a, box_a in self._face_bounds(first):
            if box_a.intersects(second.bounds, self.tolerance):
                for b, box_b in self._face_bounds(second):
                    if not box_b.intersects(first.bounds, self.tolerance) or not box_a.intersects(box_b, self.tolerance):
                        continue
                    for face in _flatten_faces(a.intersect(b)):
                        if isfinite(face.area) and face.area > self.tolerance ** 2:
                            common.add(face)
        return tuple(common)

    def _check(self, first, second):
        bodies = first.target, second.target
        volume_geometry = None
        # Flat AABB contact cannot have positive volume. Still test face
        # pairs when coincident surfaces were specifically requested.
        if all(depth > 0. for depth in first.bounds.overlap_depths(second.bounds)):
            volume_geometry = bodies[0].solid.intersect(bodies[1].solid)
        volume = float(volume_geometry.volume) if volume_geometry is not None else 0.
        if not isfinite(volume) or volume < -self.tolerance ** 3:
            raise ValueError('The geometry kernel did not return a valid volume.')
        contact_issue = None
        try:
            faces = self._intersect_faces(first, second) if self.include_coincident else ()
        except (ValueError, RuntimeError, Standard_Failure) as exc:
            if volume <= self.tolerance ** 3:
                raise
            faces = ()
            contact_issue = f'Coincident faces could not be evaluated: {exc}'
        contact_area = sum(face.area for face in faces)
        if volume > self.tolerance ** 3:
            return InterferenceResult(bodies, volume, contact_area, solid=volume_geometry, faces=faces,
                                      contact_issue=contact_issue)
        if faces:
            return InterferenceResult(bodies, 0., contact_area_mm2=contact_area, faces=faces)
        return None

    def checks(self, *, pair_filter=None) -> Iterator[PairCheck]:
        for first, second in _sweep(self._bounded, self.tolerance):
            key = first.target.identity, second.target.identity
            if pair_filter is not None and not pair_filter(*key):
                continue
            try:
                result = self._check(first, second)
                issue = (InterferenceIssue((first.target.name, second.target.name), result.contact_issue)
                         if result is not None and result.contact_issue else None)
                yield PairCheck(key, result, issue)
            except (ValueError, RuntimeError, Standard_Failure) as exc:
                issue = InterferenceIssue((first.target.name, second.target.name), str(exc))
                yield PairCheck(key, issue=issue)
