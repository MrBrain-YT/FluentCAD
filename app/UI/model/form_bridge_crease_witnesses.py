"""Displayable native crease continuations with independently owned endpoints."""
from dataclasses import dataclass

from OCP.BRep import BRep_Tool

from UI.model.form_bridge_seams import _edge_samples, _native_iso


@dataclass(frozen=True, slots=True)
class FormBridgeCreaseWitness:
    axis: str
    station: float
    start_owner: str | None
    end_owner: str | None
    samples: tuple

    @property
    def owned_points(self):
        points = []
        if self.start_owner is not None:
            points.append(self.samples[0])
        if self.end_owner is not None:
            points.append(self.samples[-1])
        return tuple(points)


def _internal_c0(curve):
    return {curve.Knot(i) for i in range(2, curve.NbKnots()) if curve.Multiplicity(i) == curve.Degree()}


def reviewed_form_bridge_creases(body, source_ids, source_bodies, axis):
    """Use the C0 knots with exact native boundary ownership, never display mesh edges.

    This review accepts only a complete continuation from a source knot.
    A smooth endpoint of a unilateral crease is not a second source
    owner. Conversely, opposite signed donors can cancel the slope jump
    at one interior position without removing either endpoint witness.
    """
    if axis not in ('u', 'v') or len(source_ids) != 2 or len(set(source_ids)) != 2 or len(source_bodies) != 2:
        raise ValueError('Choose two different Form Planes for the bridge.')
    bridge = BRep_Tool.Surface_s(body.face.wrapped)
    sources = tuple(_native_iso(BRep_Tool.Surface_s(source.face.wrapped), axis, at)
                    for source, at in zip(source_bodies, (1., 0.), strict=True))
    bridge_ends = tuple(_native_iso(bridge, axis, at) for at in (0., 1.))
    start_knots, end_knots = map(_internal_c0, sources)
    expected = start_knots | end_knots
    if not expected or any(_internal_c0(boundary) != expected for boundary in bridge_ends):
        raise ValueError('The bridge does not preserve the exact source crease stations.')
    crease_axis = 'v' if axis == 'u' else 'u'
    reviewed = []
    for station in sorted(expected):
        path = _native_iso(bridge, crease_axis, station)
        for source, boundary, end in zip(sources, bridge_ends, (0., 1.), strict=True):
            point = path.Value(end)
            if point.Distance(source.Value(station)) > 2.e-7 or point.Distance(boundary.Value(station)) > 2.e-7:
                raise ValueError('A bridge crease no longer reaches its verified source boundary.')
        reviewed.append(FormBridgeCreaseWitness(
            crease_axis, station, source_ids[0] if station in start_knots else None,
            source_ids[1] if station in end_knots else None, _edge_samples(path),
        ))
    return tuple(reviewed)
