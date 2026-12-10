"""Saved Center of Mass analyses and conservative solid identity resolution."""
from dataclasses import dataclass, replace
from uuid import uuid4

from UI.model.body_visibility import (resolve_body_reference,
                                      resolve_solid_body_reference, solid_body_reference,
                                      validate_body_reference)
from UI.model.mass_properties import MassInput, combined_mass, solid_integrals, validated_density

_MAX_ENTRIES = 64
_MAX_TARGETS = 1024


def _text(value, limit):
    if (not isinstance(value, str) or not value.strip() or len(value.strip()) > limit
            or not all(character.isprintable() for character in value.strip())):
        raise ValueError('Invalid Center of Mass name or identifier.')
    return value.strip()


@dataclass(frozen=True)
class MassTarget:
    """Prefer stable lineage; legacy signatures must match exactly one solid."""
    reference: str | dict
    density_kg_m3: float | None = None

    def __post_init__(self):
        if isinstance(self.reference, str):
            object.__setattr__(self, 'reference', _text(self.reference, 4096))
        else:
            validated = validate_body_reference(self.reference)
            object.__setattr__(self, 'reference', {key: value.copy() if isinstance(value, list) else value
                                                   for key, value in validated.items()})
        if self.density_kg_m3 is not None:
            object.__setattr__(self, 'density_kg_m3', validated_density(self.density_kg_m3))

    @classmethod
    def from_body(cls, bodies, lineage, index, density=None):
        target = cls(solid_body_reference(bodies, list(lineage), index), density)
        # Reject a selection that cannot be safely restored.
        if target.resolve(bodies, lineage) != index:
            raise ValueError('A selected body is ambiguous.')
        return target

    def resolve(self, bodies, lineage):
        if isinstance(self.reference, str):
            # A missing lineage is not permission to guess using body order.
            return resolve_solid_body_reference(self.reference, bodies, lineage)
        return resolve_body_reference(self.reference, bodies)

    @classmethod
    def load(cls, data):
        if not isinstance(data, dict) or set(data) != {'body', 'density_kg_m3'}:
            raise ValueError('Invalid Center of Mass target.')
        return cls(data['body'], data['density_kg_m3'])

    def serialize(self):
        ref = self.reference
        if isinstance(ref, dict):
            ref = {key: value.copy() if isinstance(value, list) else value for key, value in ref.items()}
        return {'body': ref, 'density_kg_m3': self.density_kg_m3}


@dataclass(frozen=True)
class MassAnalysis:
    identity: str
    name: str
    targets: tuple[MassTarget, ...]
    visible: bool = True

    def __post_init__(self):
        object.__setattr__(self, 'identity', _text(self.identity, 64))
        object.__setattr__(self, 'name', _text(self.name, 80))
        targets = tuple(self.targets)
        object.__setattr__(self, 'targets', targets)
        if (type(self.visible) is not bool or not 1 <= len(targets) <= _MAX_TARGETS
                or not all(isinstance(item, MassTarget) for item in targets)):
            raise ValueError('Invalid Center of Mass analysis.')
        if any(t.density_kg_m3 is not None for t in targets) and any(t.density_kg_m3 is None for t in targets):
            raise ValueError('Enter density for every selected body or for none.')

    def resolve(self, bodies, lineage):
        indices = tuple(target.resolve(bodies, lineage) for target in self.targets)
        if len(set(indices)) != len(indices):
            raise ValueError('Some saved targets resolve to the same solid.')
        return indices

    @classmethod
    def load(cls, data):
        if (not isinstance(data, dict) or set(data) != {'id', 'name', 'targets', 'visible'}
                or not isinstance(data['targets'], list) or not 1 <= len(data['targets']) <= _MAX_TARGETS):
            raise ValueError('Invalid Center of Mass analysis.')
        return cls(data['id'], data['name'], tuple(map(MassTarget.load, data['targets'])), data['visible'])

    def serialize(self):
        return {'id': self.identity, 'name': self.name, 'visible': self.visible,
                'targets': [target.serialize() for target in self.targets]}


@dataclass(frozen=True)
class MassBook:
    entries: tuple[MassAnalysis, ...] = ()

    def __post_init__(self):
        entries = tuple(self.entries)
        object.__setattr__(self, 'entries', entries)
        if (len(entries) > _MAX_ENTRIES or not all(isinstance(item, MassAnalysis) for item in entries)
                or len({entry.identity for entry in entries}) != len(entries)
                or len({entry.name.casefold() for entry in entries}) != len(entries)):
            raise ValueError('Invalid Center of Mass analysis list.')

    def find(self, identity):
        return next((entry for entry in self.entries if entry.identity == identity), None)

    def add(self, targets, *, label='Center of Mass'):
        used = {entry.name.casefold() for entry in self.entries}
        name = next((f'{label} {index}' for index in range(1, _MAX_ENTRIES + 1)
                     if f'{label} {index}'.casefold() not in used), None)
        if name is None or len(self.entries) >= _MAX_ENTRIES:
            raise ValueError('Remove a saved analysis before adding another.')
        return MassBook((*self.entries, MassAnalysis(uuid4().hex, name, targets)))

    def edit(self, identity, **updates):
        if self.find(identity) is None:
            raise ValueError('The saved center was not found.')
        return MassBook(tuple(replace(entry, **updates) if entry.identity == identity else entry
                              for entry in self.entries))

    def remove(self, identity):
        return MassBook(tuple(entry for entry in self.entries if entry.identity != identity))

    @classmethod
    def load(cls, data):
        if data is None:
            return cls()
        if not isinstance(data, list) or len(data) > _MAX_ENTRIES:
            raise ValueError('Invalid Center of Mass analysis list.')
        return cls(tuple(map(MassAnalysis.load, data)))

    def serialize(self):
        return [entry.serialize() for entry in self.entries]


class MassCache:
    """Cache per-solid properties, holding shapes to verify identity, not just hash."""
    def __init__(self):
        self._geometry = {}

    def transition(self, bodies):
        previous = self._geometry
        self._geometry = {}
        for body in bodies:
            key = hash(body)
            for original, result in previous.get(key, ()):
                if body.is_same(original):
                    bucket = self._geometry.setdefault(key, [])
                    if not any(body.is_same(old) for old, _ in bucket):
                        bucket.append((body, result))
                    break

    def integrals(self, body):
        bucket = self._geometry.setdefault(hash(body), [])
        for original, result in bucket:
            if body.is_same(original):
                return result
        result = solid_integrals(body)
        bucket.append((body, result))
        return result

    def evaluate(self, analysis, bodies, lineage, *, indices=None):
        if indices is None:
            indices = analysis.resolve(bodies, lineage)
        return combined_mass(MassInput(self.integrals(bodies[index]), target.density_kg_m3)
                             for index, target in zip(indices, analysis.targets))
