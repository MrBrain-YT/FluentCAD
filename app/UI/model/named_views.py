"""Transactional edits to the document's saved camera views."""
from copy import deepcopy

from UI.model.document_view import validate_named_view


KEEP_VIEW_STATE = object()


class NamedViewDraft:
    LIMIT = 100

    def __init__(self, named):
        self._views = deepcopy(named)

    @property
    def names(self):
        return tuple(self._views)

    def data(self):
        return deepcopy(self._views)

    def pose(self, name):
        value = self._views[name]
        return deepcopy(value.get('camera', value))

    def view_state(self, name):
        return deepcopy(self._views[name].get('view_state'))

    @staticmethod
    def _record(pose, view_state):
        if view_state is None:
            return validate_named_view(pose)
        return validate_named_view({'camera': pose, 'view_state': view_state})

    def matching_name(self, name, *, except_name=None):
        folded = name.strip().casefold()
        for existing in self._views:
            if existing != except_name and existing.casefold() == folded:
                return existing
        return None

    def _checked_name(self, name, *, except_name=None):
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 80:
            raise ValueError('Enter a view name from 1 to 80 characters.')
        name = name.strip()
        if self.matching_name(name, except_name=except_name) is not None:
            raise ValueError('A named view with that name already exists.')
        return name

    def add(self, name, pose, *, view_state=None):
        if len(self._views) >= self.LIMIT:
            raise ValueError('A project can contain 100 saved views.')
        name = self._checked_name(name)
        self._views[name] = self._record(pose, view_state)
        return name

    def rename(self, old, updated):
        if old not in self._views:
            raise ValueError('That named view no longer exists.')
        if updated == old:
            return old
        name = self._checked_name(updated, except_name=old)
        self._views = {name if key == old else key: pose for key, pose in self._views.items()}
        return name

    def update(self, name, pose, *, view_state=KEEP_VIEW_STATE):
        if name not in self._views:
            raise ValueError('That named view no longer exists.')
        if view_state is KEEP_VIEW_STATE:
            view_state = self.view_state(name)
        self._views[name] = self._record(pose, view_state)

    def remove(self, names):
        names = set(names)
        if names - self._views.keys():
            raise ValueError('A selected view no longer exists.')
        for name in names:
            self._views.pop(name)

    def duplicate(self, source, name):
        return self.add(name, self.pose(source), view_state=self.view_state(source))
