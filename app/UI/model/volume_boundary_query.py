"""Queries on native topology within a world-space rectangular volume."""

from math import isfinite

import build123d as cad
from OCP.BRepBndLib import BRepBndLib
from OCP.Bnd import Bnd_Box

from UI.model.volume_boundary import SolidEnvelope


TOLERANCE = 1.e-7


def broad_envelope(shape):
    """Use OCCT's conservative geometry bounds, never a display triangulation."""
    bounds = Bnd_Box()
    BRepBndLib.Add_s(shape.wrapped, bounds, False)
    coordinates = bounds.Get() if not bounds.IsVoid() and not bounds.IsOpen() else ()
    if len(coordinates) != 6 or not all(isfinite(value) for value in coordinates):
        return SolidEnvelope.of(shape)
    return SolidEnvelope(coordinates[:3], coordinates[3:])


def frame_signature(frame):
    if frame is None:
        return None
    if not isinstance(frame, cad.Plane):
        raise ValueError('Choose a valid user coordinate system for the selection volume.')
    values = tuple(tuple(vector) for vector in (frame.origin, frame.x_dir, frame.y_dir, frame.z_dir))
    if not all(isfinite(coordinate) for vector in values for coordinate in vector):
        raise ValueError('Choose a valid user coordinate system for the selection volume.')
    return values


def _corners(lower, upper):
    return tuple(tuple(upper[i] if mask & (1 << i) else lower[i] for i in range(3)) for mask in range(8))


def local_envelope(bounds, frame):
    if frame is None:
        return bounds
    # The world AABB encloses the shape, so the transformed eight corners
    # conservatively enclose the shape in these axes, even under rotation.
    points = tuple(tuple(frame.to_local_coords(cad.Vector(*point))) for point in _corners(bounds.min, bounds.max))
    return SolidEnvelope(tuple(min(point[i] for point in points) for i in range(3)),
                         tuple(max(point[i] for point in points) for i in range(3)))


class SelectionVolume:
    def __init__(self, lower, upper, *, frame=None):
        self.lower, self.upper = tuple(lower), tuple(upper)
        self.frame = frame
        self.frame_key = frame_signature(frame)
        if (len(self.lower) != 3 or len(self.upper) != 3
                or not all(isfinite(value) for value in (*self.lower, *self.upper))
                or not all(isfinite(high - low) and high - low > TOLERANCE
                           for low, high in zip(self.lower, self.upper))):
            raise ValueError('Set an upper value greater than the lower value on all axes.')
        self._region = None

    def classify(self, bounds):
        """Return disjoint (-1), wholly contained (1) or needs refinement (0)."""
        if any(hi < lo - TOLERANCE or low > high + TOLERANCE
               for low, hi, lo, high in zip(bounds.min, bounds.max, self.lower, self.upper)):
            return -1
        if all(low >= lo - TOLERANCE and hi <= high + TOLERANCE
               for low, hi, lo, high in zip(bounds.min, bounds.max, self.lower, self.upper)):
            return 1
        return 0

    def includes(self, point):
        if self.frame is not None:
            point = self.frame.to_local_coords(cad.Vector(*point))
        return all(lo - TOLERANCE <= value <= hi + TOLERANCE
                   for lo, value, hi in zip(self.lower, point, self.upper))

    @property
    def corners(self):
        local = _corners(self.lower, self.upper)
        if self.frame is None:
            return local
        return tuple(tuple(self.frame.from_local_coords(cad.Vector(*position))) for position in local)

    def conservative_local(self, bounds):
        return local_envelope(bounds, self.frame)

    def exact_local(self, shape):
        return SolidEnvelope.of(shape if self.frame is None else self.frame.to_local_coords(shape))

    @property
    def region(self):
        if self._region is None:
            center = tuple(lo + (hi - lo) / 2 for lo, hi in zip(self.lower, self.upper))
            box = cad.Pos(*center) * cad.Box(*(hi - lo for lo, hi in zip(self.lower, self.upper)))
            self._region = box if self.frame is None else self.frame.from_local_coords(box)
        return self._region

    def matches(self, shape, bounds, *, crossing, solid=False, exact_bounds=None):
        state = self.classify(self.conservative_local(bounds))
        if state == 0:
            if exact_bounds is not None:
                state = self.classify(exact_bounds())
            elif self.frame is not None:
                state = self.classify(self.exact_local(shape))
        if state != 0:
            return state == 1
        if not crossing:
            return False
        return (solid and shape.is_inside(self.region.center(), tolerance=TOLERANCE)
                or shape.distance_to(self.region) <= TOLERANCE)


def prefill_envelope(bounds):
    """Expand only collapsed axes so flat sketch-only documents start valid."""
    lower = [min(bound.min[i] for bound in bounds) for i in range(3)]
    upper = [max(bound.max[i] for bound in bounds) for i in range(3)]
    width = max(high - low for low, high in zip(lower, upper))
    pad = max(.001, width * .01)
    for i, (low, high) in enumerate(zip(lower, upper)):
        if high - low <= 4 * TOLERANCE:
            lower[i], upper[i] = low - pad, high + pad
    return SolidEnvelope(tuple(lower), tuple(upper))


class ShapeVolumeTargets:
    """Visible native objects whose identity is supplied by the display controller."""

    def __init__(self, targets):
        self.shapes = tuple((identity, shape, broad_envelope(shape)) for identity, shape in targets)
        self._exact = {}

    def envelopes(self):
        return tuple(bounds for _, _, bounds in self.shapes)

    def match(self, volume, *, crossing):
        for index, (identity, shape, bounds) in enumerate(self.shapes):
            key = volume.frame_key, index

            def exact():
                if key not in self._exact:
                    self._exact[key] = volume.exact_local(shape)
                return self._exact[key]

            if volume.matches(shape, bounds, crossing=crossing, exact_bounds=exact):
                yield identity


class NativeVolumeTargets:
    """Snapshot of the displayed canonical topology, independent of Qt and mesh sampling."""

    def __init__(self, faces, edges, face_geometry, component_members):
        self.faces = faces
        self.edges = edges
        self.face_geometry = face_geometry
        self.component_members = component_members
        self._targets = {}
        self._broad = {}
        self._exact = {}

    def _catalog(self, kind, visible_faces):
        key = kind, visible_faces
        if key in self._targets:
            return self._targets[key]
        if kind == 'face':
            targets = tuple((index, self.faces[index]) for index in sorted(visible_faces))
        else:
            geometry = [self.face_geometry(index) for index in sorted(visible_faces)]
            category = 0 if kind == 'edge' else 1
            keys = sorted({value for record in geometry for value in record[category]})
            targets = (tuple((index, self.edges[index]) for index in keys) if kind == 'edge'
                       else tuple((point, None) for point in keys))
        self._targets[key] = targets
        return targets

    def _bounds(self, key, shape):
        if key not in self._broad:
            self._broad[key] = broad_envelope(shape)
        return self._broad[key]

    def _exact_bounds(self, volume, key, shape):
        key = volume.frame_key, key
        if key not in self._exact:
            self._exact[key] = volume.exact_local(shape)
        return self._exact[key]

    def match(self, kind, visible_faces, volume, *, crossing):
        if kind not in ('face', 'edge', 'vertex'):
            raise ValueError('Unknown boundary selection target.')
        for identity, shape in self._catalog(kind, visible_faces):
            if kind == 'vertex':
                if volume.includes(identity):
                    yield identity
                continue
            key = kind, identity
            if volume.matches(shape, self._bounds(key, shape), crossing=crossing,
                              exact_bounds=lambda: self._exact_bounds(volume, key, shape)):
                yield identity

    def components(self, matched_body_indices, visible_body_indices, *, crossing):
        for identity, members in self.component_members.items():
            visible = members & visible_body_indices
            if visible and (bool(visible & matched_body_indices) if crossing else visible <= matched_body_indices):
                yield identity
