"""Directed rational sketch crossings with several original driver knot spans."""

from dataclasses import dataclass, replace

from UI.model.exact_reversing_sketch_section import (
    EXACT_REVERSING_SKETCH_SECTION, _MAX_BRANCHES, _TOL, _SectionEvent, _points, _retained_pieces, _section_frames,
    _transverse_cut_events, valid_reversing_sketch_roles,
)
from UI.model.parallel_sweep_native import _spans
from UI.model.exact_projective_reversing_sketch_section import _station_parameterized


EXACT_MULTI_REVERSING_SKETCH_SECTION = 'curtain_sketch_exact_reversing_knot_spans'
EXACT_MULTI_REVERSING_SKETCH_ARCHIVE = 850
EXACT_MULTI_PROJECTIVE_SKETCH_SECTION = 'curtain_sketch_exact_reversing_knot_spans_projective_guide'
EXACT_MULTI_PROJECTIVE_SKETCH_ARCHIVE = 868


@dataclass(frozen=True, slots=True)
class MultiReversingSketchBranch:
    pieces: tuple
    driver_spans: tuple[int, ...]
    driver_span_count: int
    _first: _SectionEvent
    _last: _SectionEvent

    @property
    def role(self):
        path = ','.join(str(span) for span in self.driver_spans)
        return f'{self._first.token}>{self._last.token}|{path}/{self.driver_span_count}'


def _ranked_events(driver, index, total, guide, axis, forward, counts):
    coordinates = _points(driver) @ axis
    # Do not silently join, assign or re-rank an event at a native knot.
    for i, is_internal in ((0, index > 1), (-1, index < total)):
        if is_internal and min(abs(coordinates[i] - guide.low), abs(coordinates[i] - guide.high)) <= 4. * _TOL:
            raise ValueError('A finite guide crossing coincides with an original driver knot.')
    result = []
    for event in _transverse_cut_events(driver, axis, guide.low, guide.high, forward):
        if event.rank:
            counts[event.owner] += 1
            event = replace(event, rank=counts[event.owner])
        elif event.parameter == 0. and index > 1 or event.parameter == 1. and index < total:
            event = replace(event, owner='knot')
        result.append(event)
    return tuple(result)


def exact_multi_reversing_sketch_intersection(driver_edge, driver_normal, guide_edge, guide_normal):
    """Keep contiguous native pieces at internal knots, never bridge a trim gap."""
    frames = _section_frames(driver_edge, driver_normal, guide_edge, guide_normal, multiple=True)
    return _multi_branches(*frames)


def exact_multi_projective_sketch_intersection(driver_edge, driver_normal, guide_edge, guide_normal):
    """Combine several authored driver spans with one proved projective guide.

    The guide's finite endpoints and the driver's original internal knots
    retain their ownership. Authoring may choose this mode, but a legacy
    affine record is never reinterpreted as this projective composition.
    """
    frames = _section_frames(driver_edge, driver_normal, guide_edge, guide_normal, multiple=True,
                             single_guide_transform=_station_parameterized)
    return _multi_branches(*frames)


def _multi_branches(drivers, guide, forward, axis, n1, n2, magnitude, origin):
    total = len(drivers)
    counts = {'guide-start': 0, 'guide-end': 0}
    branches = []
    for index, driver in enumerate(drivers, 1):
        events = _ranked_events(driver, index, total, guide, axis, forward, counts)
        for edge, start, end in _retained_pieces(driver, guide, events, axis, n1, n2, magnitude, origin):
            previous = branches[-1] if branches else None
            if start.owner == 'knot':
                if (previous is None or previous._last.owner != 'knot'
                        or previous.driver_spans[-1] + 1 != index
                        or (edge.position_at(0.) - previous.pieces[-1].position_at(1.)).length > 3. * _TOL):
                    raise ValueError('A retained reversing spline branch could not be joined at its original knot.')
                branches[-1] = replace(previous, pieces=(*previous.pieces, edge),
                                       driver_spans=(*previous.driver_spans, index), _last=end)
            else:
                if previous is not None and previous._last.owner == 'knot':
                    raise ValueError('The exact reversing branch unexpectedly ends at an internal driver knot.')
                branches.append(MultiReversingSketchBranch((edge,), (index,), total, start, end))
    if (not 1 <= len(branches) <= _MAX_BRANCHES or branches[-1]._last.owner == 'knot'):
        raise ValueError('The reversing section needs a bounded finite set of native branches.')
    multi_reversing_sketch_witness(branches)
    return tuple(branches)


def _read_span_path(text):
    path, slash, count = text.partition('/')
    parts = path.split(',')
    digits = tuple(str(i) for i in range(1, 9))
    if not slash or count not in digits[1:] or not all(part in digits for part in parts):
        return None
    indices, total = tuple(map(int, parts)), int(count)
    if len(indices) > total or indices[-1] > total or any(
            following != previous + 1 for previous, following in zip(indices, indices[1:])):
        return None
    return indices, total


def valid_multi_reversing_sketch_roles(roles, topology):
    """Validate crossing order and original physical span ownership together."""
    if (not isinstance(roles, list) or not isinstance(topology, list)
            or not 1 <= len(roles) == len(topology) <= _MAX_BRANCHES):
        return False
    crossing_roles = []
    previous = 1
    total = None
    for role, branch in zip(roles, topology, strict=True):
        if not isinstance(role, str) or len(role) > 64:
            return False
        crossings, sep, path = role.partition('|')
        decoded = _read_span_path(path) if sep else None
        if decoded is None:
            return False
        spans, size = decoded
        if spans[0] < previous or total is not None and size != total:
            return False
        if branch != {'closed': False, 'types': ['BEZIER'] * len(spans)}:
            return False
        if (crossings.startswith('driver-start>') and spans[0] != 1
                or crossings.endswith('>driver-end') and spans[-1] != size):
            return False
        crossing_roles.append(crossings)
        previous, total = spans[-1], size
    return valid_reversing_sketch_roles(crossing_roles, [{'closed': False, 'types': ['BEZIER']}] * len(roles))


def multi_reversing_sketch_witness(branches):
    roles = [branch.role for branch in branches]
    topology = [{'closed': False, 'types': [edge.geom_type.name for edge in branch.pieces]} for branch in branches]
    if not valid_multi_reversing_sketch_roles(roles, topology):
        raise ValueError('The reversing section lacks a complete original driver span witness.')
    return roles, topology
