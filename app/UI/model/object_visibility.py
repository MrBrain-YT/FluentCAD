"""Category gates for canvas props, independent of the Browser eye states."""

from dataclasses import dataclass
from weakref import ref

from vtkmodules.vtkCommonCore import vtkObjectBase, vtkWeakReference

CATEGORY_LABELS = {
    'origin': 'Origins',
    'sketch': 'Sketches',
    'construction': 'Construction',
    'joint_origin': 'Joint Origins',
}

OBJECT_CATEGORIES = {
    'origin': 'origin',
    'sketch': 'sketch',
    'legacy_sketch': 'sketch',
    'construction': 'construction',
    'datum': 'construction',
}


def project_object_category(manager, key):
    kind, identity = key
    if kind == 'datum' and (graph := getattr(manager, 'parametric_graph', None)) is not None:
        from UI.model.joint_origin import JOINT_ORIGIN_KINDS

        if (feature := graph.feature_step(identity)) is not None and feature.kind in JOINT_ORIGIN_KINDS:
            return 'joint_origin'
    return OBJECT_CATEGORIES.get(kind)


def validate_hidden_categories(value):
    """Return canonical category keys for a document (empty is backward-compatible)."""
    if (not isinstance(value, list) or len(value) > len(CATEGORY_LABELS)
            or any(not isinstance(item, str) or item not in CATEGORY_LABELS for item in value)
            or len(set(value)) != len(value)):
        raise ValueError('Invalid object visibility categories.')
    return [key for key in CATEGORY_LABELS if key in value]


@dataclass
class _VisibilityEntry:
    actor: object
    category: str
    visible: bool


def _actor_key(actor):
    # A Python wrapper can die while VTK's renderer still owns the native prop.
    # Its replacement wrapper must resolve to the original Browser intent.
    return actor.GetAddressAsString('') if isinstance(actor, vtkObjectBase) else id(actor)


def _actor_ref(actor):
    if isinstance(actor, vtkObjectBase):
        reference = vtkWeakReference()
        reference.Set(actor)
        return reference.Get
    return ref(actor)


class ObjectVisibility:
    def __init__(self):
        self.hidden = set()
        self._actors = {}
        self._reveals = {}

    def visible(self, category):
        return category not in self.hidden

    def _entry(self, actor):
        entry = self._actors.get(_actor_key(actor))
        # VTK may reuse a native address once that prop is gone.
        return entry if entry is not None and entry.actor() is not None else None

    def intent(self, actor):
        if actor is None:
            return False
        state = self._entry(actor)
        return bool(actor.GetVisibility()) if state is None else state.visible

    def set(self, actor, category, visible):
        if actor is not None:
            key = _actor_key(actor)
            entry = self._entry(actor)
            if entry is None:
                for keys in self._reveals.values():
                    keys.discard(key)
                entry = self._actors[key] = _VisibilityEntry(_actor_ref(actor), category, bool(visible))
            else:
                entry.category, entry.visible = category, bool(visible)
            self._update(key, actor, entry)

    def category_of(self, actor):
        state = self._entry(actor)
        return state.category if state is not None else None

    def _update(self, key, actor, entry):
        revealed = any(key in keys for keys in self._reveals.values())
        effective = revealed or (entry.visible and self.visible(entry.category))
        if bool(actor.GetVisibility()) != effective:
            actor.SetVisibility(effective)

    def refresh(self, categories=None):
        for key, entry in list(self._actors.items()):
            actor = entry.actor()
            if actor is None:
                self._actors.pop(key)
                for keys in self._reveals.values():
                    keys.discard(key)
            elif categories is not None and entry.category in categories:
                self._update(key, actor, entry)

    def set_hidden(self, categories):
        hidden = set(categories)
        changed = self.hidden ^ hidden
        if changed:
            self.hidden = hidden
            self.refresh(changed)
        return changed

    def reveal(self, reason, actors=()):
        """Show temporary geometry until the named interaction releases it."""
        keys = {_actor_key(actor) for actor in actors if actor is not None}
        previous = self._reveals.pop(reason, set())
        if keys:
            self._reveals[reason] = keys
        for key in previous ^ keys:
            entry = self._actors.get(key)
            if entry is not None and (actor := entry.actor()) is not None:
                self._update(key, actor, entry)
        return previous != keys
