"""Exact volume queries over separately displayed native surface bodies."""
from dataclasses import dataclass

from UI.model.surface_body import SewnSurfaceBody, SurfaceBody
from UI.model.volume_boundary import SolidEnvelope
from UI.model.volume_boundary_query import broad_envelope


@dataclass(frozen=True)
class SurfaceDisplaySource:
    identity: str
    native: SurfaceBody | SewnSurfaceBody
    actor: object
    mesh: object
    mesh_time: int | None = None

    def corresponds(self, other):
        # A rebuilt native result is a different witness, even if its label,
        # feature ID, or rendered bounds are unchanged.
        return (other is not None and self.identity == other.identity and self.native is other.native
                and self.actor is other.actor and self.mesh == other.mesh and self.mesh_time == other.mesh_time)


def native_faces(result):
    if isinstance(result, SurfaceBody):
        return (result.face,)
    if isinstance(result, SewnSurfaceBody):
        return tuple(result.shell.faces())
    raise ValueError('Select a native surface body or open shell.')


def _union(boxes):
    return SolidEnvelope(tuple(min(box.min[i] for box in boxes) for i in range(3)),
                         tuple(max(box.max[i] for box in boxes) for i in range(3)))


class NativeSurfaceVolumeTargets:
    """A shell crosses if one of its *faces* intersects the volume.

    In particular, a box in an empty fold, cutout or seam gap is not a hit
    simply because the model's outer bounding box wraps around it.
    """
    def __init__(self, sources):
        self._faces = {source.identity: [(face, broad_envelope(face)) for face in native_faces(source.native)]
                       for source in sources}
        self._shell_bounds = {identity: _union([bounds for _, bounds in entries])
                              for identity, entries in self._faces.items() if entries}
        self._local_face_bounds = {}

    def envelopes(self):
        return tuple(self._shell_bounds.values())

    def _face_matches(self, volume, identity, index, face, bounds, *, crossing):
        def exact():
            key = identity, index, volume.frame_key
            if key not in self._local_face_bounds:
                self._local_face_bounds[key] = volume.exact_local(face)
            return self._local_face_bounds[key]
        return volume.matches(face, bounds, crossing=crossing, exact_bounds=exact)

    def match(self, volume, *, crossing):
        for identity, bounds in self._shell_bounds.items():
            state = volume.classify(volume.conservative_local(bounds))
            if state == 1:
                yield identity
            elif state == 0:
                matches = (self._face_matches(volume, identity, i, face, bounds, crossing=crossing)
                           for i, (face, bounds) in enumerate(self._faces[identity]))
                if (any if crossing else all)(matches):
                    yield identity
