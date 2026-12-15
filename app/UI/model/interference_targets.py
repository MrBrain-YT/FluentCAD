"""Visible solid ownership for an occurrence-scoped interference inspection."""
from dataclasses import dataclass


@dataclass(frozen=True)
class InterferenceTargets:
    components: bool
    groups: tuple

    @classmethod
    def resolve(cls, visible, members, *, components):
        visible = frozenset(visible)
        if not components:
            return cls(False, tuple((index, (index,)) for index in sorted(visible)))
        groups = tuple((identity, tuple(sorted(visible.intersection(indices))))
                       for identity, indices in sorted(members.items()))
        return cls(True, tuple((identity, indices) for identity, indices in groups if indices))

    @property
    def available(self):
        return frozenset(identity for identity, _ in self.groups)

    def selected(self, identities):
        return tuple((identity, indices) for identity, indices in self.groups if identity in identities)

    def body_owners(self, identities):
        # Membership comes from the canonical occurrence index, never the
        # current Browser label or an inferred nearest body.
        selected = self.selected(identities)
        data = {index: identity for identity, indices in selected for index in indices}
        if len(data) != sum(map(lambda group: len(group[1]), selected)):
            raise ValueError('A body belongs to more than one checked target.')
        return data

    def pair_count(self, identities):
        sizes = [len(indices) for _, indices in self.selected(identities)]
        total = sum(sizes)
        return (total * total - sum(size ** 2 for size in sizes)) // 2
