"""Conservative solid envelopes for the Design selection-volume command."""
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SolidEnvelope:
    min: tuple[float, float, float]
    max: tuple[float, float, float]

    @classmethod
    def of(cls, body):
        bound = body.bounding_box()
        return cls(tuple(bound.min), tuple(bound.max))


class VolumeBoundaryBounds:
    """One canonical part, no visibility, region, or selection results cached."""

    def __init__(self):
        self.revision = 0
        self.clear()

    def clear(self):
        self.revision += 1
        self._part = None
        self._solids = ()
        self._envelopes = {}

    def visible(self, part, hidden):
        if self._part is not part:
            self.clear()
            self._part = part
            self._solids = tuple(part.solids())
        records = []
        for index, body in enumerate(self._solids):
            if index in hidden:
                continue
            envelope = self._envelopes.get(index)
            if envelope is None:
                envelope = self._envelopes[index] = SolidEnvelope.of(body)
            records.append((index, body, envelope))
        return tuple(records)
