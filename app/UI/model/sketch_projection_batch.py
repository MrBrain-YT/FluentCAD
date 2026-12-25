"""Build an atomic, auditable source-curve and target-face matrix."""
from dataclasses import dataclass


@dataclass(frozen=True)
class ProjectionPairFinding:
    source_number: int
    target_id: str
    face_number: int
    edge_count: int
    reason: str = ''
    source_key: str = ''
    included: bool = True
    point_count: int = 0

    @property
    def usable(self):
        return self.included and not self.reason and self.edge_count + self.point_count > 0

    @property
    def key(self):
        return self.source_key, self.target_id, self.face_number - 1


def review_projection_pairs(sources, targets, build, address, *, limit, excluded=()):
    """Return geometry only if every explicitly included pair is valid."""
    if not sources or not targets:
        return (), ()
    if len(sources) * len(targets) > limit:
        raise ValueError('Select at most 48 curve and face pairs for one projection.')
    excluded = set(excluded)
    entries, findings = [], []
    for source_number, source in enumerate(sources, 1):
        for choice in targets:
            target_id, face_index = address(choice)
            args = source_number, target_id, face_index + 1
            if (source, target_id, face_index) in excluded:
                findings.append(ProjectionPairFinding(*args, 0, source_key=source, included=False))
                continue
            try:
                link, geometry = build(source, choice)
                point_count = len(getattr(geometry, 'points', ()))
                if not geometry.edges and not point_count:
                    raise ValueError('This curve produces no projected edges on the face.')
            except (ValueError, RuntimeError) as exc:
                findings.append(ProjectionPairFinding(*args, 0, str(exc) or 'The projection was rejected.', source))
            else:
                entries.append((link, geometry))
                findings.append(ProjectionPairFinding(*args, len(geometry.edges), source_key=source,
                                                      point_count=point_count))
    failures = any(row.included and not row.usable for row in findings)
    return (() if failures else tuple(entries)), tuple(findings)


class ProjectionPairCache:
    """Reuse exact OCC results while reviewing only inclusion changes."""

    def __init__(self, limit=48):
        self.limit = limit
        self.signature = None
        self.entries = {}

    def reset(self):
        self.signature = None
        self.entries.clear()

    def begin(self, signature):
        if self.signature != signature:
            self.entries.clear()
            self.signature = signature

    def build(self, key, source_geometry, target_geometry, compute):
        saved = self.entries.get(key)
        if saved is not None and saved[0] is source_geometry and saved[1] is target_geometry:
            result, failure = saved[2:]
        else:
            try:
                result, failure = compute(), None
            except (ValueError, RuntimeError) as exc:
                result, failure = None, str(exc) or 'The projection was rejected.'
            if key not in self.entries and len(self.entries) >= self.limit:
                del self.entries[next(iter(self.entries))]
            # Strong shape references disambiguate an object ID reused after a
            # same-graph edit. The CAD graph may reuse the other input shape.
            self.entries[key] = (source_geometry, target_geometry, result, failure)
        if failure is not None:
            raise ValueError(failure)
        return result
