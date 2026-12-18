"""Bind explicit publication boundaries to an in-memory per-tab journal.

Mixed CAD and mesh edits share one Undo/Redo sequence. Sketch gestures
and tabs without a recorded mesh edit retain their existing context handlers.
"""

from dataclasses import dataclass
import json

from UI.model.document_edit_history import Checkpoint, DocumentEditHistory


_APPEARANCE_KEYS = ('body_appearances', 'face_appearances', 'appearance_palette')


def _appearance_state(state):
    view = state.get('view') or {}
    return {key: view.get(key, []) for key in _APPEARANCE_KEYS}


@dataclass(frozen=True)
class _PublishedEdit:
    document: object
    journal: DocumentEditHistory
    prior_journal: object
    lease: object
    before: Checkpoint
    label: str


def _mesh_key(meshes):
    # The geometry is immutable and shared. Identity avoids rehashing millions
    # of coordinates for an unrelated CAD or face-group edit.
    return tuple((mesh.identity, mesh.name, id(mesh.geometry), mesh.visible, mesh.face_groups) for mesh in meshes)


def _identity(state):
    graph = state.get('graph')
    timeline = state.get('timeline') or {}
    revision = state.get('edit_graph_revision')
    model_key = (('graph', json.dumps(revision, sort_keys=True)) if revision is not None
                 else (id(graph), id(state.get('current'))))
    visibility = state.get('visibility') or {}
    labels = {key: visibility.get(key) for key in ('body_labels', 'origin_labels')}
    legacy = tuple((key, record.get('label')) for key, record in sorted(state.get('legacy_sketches', {}).items()))
    return (model_key, json.dumps(timeline, sort_keys=True) if graph is None else None,
            json.dumps(state.get('planes', []), sort_keys=True),
            json.dumps(labels, sort_keys=True), legacy, json.dumps(_appearance_state(state), sort_keys=True),
            _mesh_key(state.get('meshes', ())))


class DocumentEditAdapter:
    def __init__(self, documents):
        self.documents = documents
        self._active = None

    @property
    def publishing(self):
        return self._active is not None

    def _checkpoint(self, *, detach_draft=False):
        try:
            owner = self.documents.owner
            state = owner.capture_document_state()
            manager = owner.action_manager
            if detach_draft:
                state['draft'] = None
                legacy = state.get('legacy_sketches', {}).copy()
                legacy.pop(manager.activated_sketch_id, None)
                state['legacy_sketches'] = legacy
            if state.get('draft') is None:
                graph = state.get('graph')
                if callable(to_data := getattr(graph, 'to_data', None)):
                    state['edit_graph_revision'] = to_data()
                return Checkpoint(_identity(state), state, sum(mesh.byte_size for mesh in state.get('meshes', ())))
        except (AttributeError, TypeError, ValueError, RuntimeError):
            # Until every old writer is migrated, recording cannot prevent an
            # otherwise supported edit or reinterpret a partial checkpoint.
            return None
        return None

    def begin(self, label, *, finishing_sketch=False, consuming_sketch=False):
        if self._active is not None or self.documents.switching:
            return None
        owner = self.documents.owner
        manager = owner.action_manager
        finishing = finishing_sketch and manager.sketch_editing
        consuming = (consuming_sketch and not manager.sketch_editing
                     and manager.pending_sketch and manager.parametric_graph is None)
        if (manager.selecting_sketch_plane or (manager.sketch_editing or manager.pending_sketch)
                and not (finishing or consuming)):
            return None
        document = self.documents.current
        before = self._checkpoint(detach_draft=finishing or consuming)
        if before is None:
            return None
        prior_journal = document.edit_history
        journal = prior_journal
        if journal is None or journal.state.identity != before.identity:
            # Unknown or unrecorded predecessor: stage a new safe segment,
            # but keep the prior journal if this action is rejected or a no-op.
            journal = DocumentEditHistory(before)
        self._active = _PublishedEdit(document, journal, prior_journal, journal.lease, before, label)
        return self._active

    def publish(self, edit):
        if edit is None or edit is not self._active:
            return False
        self._active = None
        if (self.documents.switching or self.documents.current is not edit.document
                or edit.document.edit_history is not edit.prior_journal or not edit.journal.is_current(edit.lease)):
            return False
        after = self._checkpoint()
        if after is None:
            return False
        # The host publishes the real CAD/mesh transaction before calling
        # here. Only record that exact observed result, never install again.
        committed = edit.journal.commit(edit.lease, edit.label, after,
                                        lambda old, new: self.documents.current is edit.document
                                        and _identity(old) == edit.before.identity and new is after.state,
                                        observed_before=edit.before)
        if committed:
            edit.document.edit_history = edit.journal
            if edit.before.identity[-2:] != after.identity[-2:]:
                edit.document.mixed_history = True
        return committed

    def abandon(self, edit):
        if edit is not None and edit is self._active:
            self._active = None

    def step(self, *, redo=False):
        """Return None only when the legacy dispatcher still owns this tab."""
        documents = self.documents
        document = documents.current
        owner = documents.owner
        if not document.mixed_history:
            return None
        if self._active is not None or documents.switching or not documents.can_switch():
            owner.report_status('Finish or cancel the current operation before changing history.')
            return False
        journal = document.edit_history
        live = self._checkpoint()
        if journal is None or live is None or live.identity != journal.state.identity:
            # Falling back to CAD Undo here can undo an older operation while
            # leaving a newer mesh on screen. Reject unknown chronology.
            owner.report_status('This edit was not recorded in the shared history.')
            return False

        def install(before, after):
            if documents.current is not document or live.identity != _identity(before):
                return False
            source_key, target_key = _identity(before), _identity(after)
            if source_key[:-1] == target_key[:-1]:
                return self._restore_meshes(after)
            if source_key[:-2] == target_key[:-2] and source_key[-1] == target_key[-1]:
                return self._restore_appearance(document, live.state, after)
            return self._restore_model(document, live.state, before, after)

        label = journal.redo_label if redo else journal.undo_label
        if label is None:
            owner.report_status('Nothing to redo.' if redo else 'Nothing to undo.')
            return False
        handler = journal.redo if redo else journal.undo
        try:
            if not handler(journal.lease, install):
                return False
        except (ValueError, RuntimeError) as exc:
            owner.report_status(str(exc))
            return False
        documents.refresh()
        translate = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
        owner.report_status(translate('Redone: {label}' if redo else 'Undone: {label}').format(label=label))
        return True

    def _restore_meshes(self, target):
        from UI.main.mesh_publication import publish_mesh_collection

        owner = self.documents.owner
        scene = owner.mesh_scene

        def draw():
            owner.action_manager.refresh_camera_clipping()
            owner.plotter.render()

        before, after = scene.meshes, target['meshes']
        visibility_only = len(before) == len(after) and all(
            old.identity == new.identity and old.name == new.name and old.geometry is new.geometry
            and old.face_groups == new.face_groups for old, new in zip(before, after))
        publish_mesh_collection(owner, scene, before, after, display=draw,
                                visibility_only=visibility_only, record=False)
        return True

    def _restore_appearance(self, document, live, target):
        browser = self.documents.owner.model_browser

        def install(state):
            styles = _appearance_state(state)
            browser.finish_appearance_preview(bodies=styles['body_appearances'], faces=styles['face_appearances'],
                                              palette=styles['appearance_palette'])
            actual = self._checkpoint()
            if actual is None or actual.identity != _identity(state):
                raise RuntimeError('The document did not restore the expected appearance checkpoint.')

        try:
            install(target)
        except (ValueError, RuntimeError) as failed:
            try:
                install(live)
            except (ValueError, RuntimeError) as rollback:
                document.edit_history = None
                raise RuntimeError('Could not restore edit history; save a separate recovery copy before continuing.') from rollback
            raise RuntimeError(f'The edit was not restored: {failed}') from failed
        return True

    def _restore_model(self, document, live, source, target):
        documents = self.documents
        owner = documents.owner
        # Derive only changed modeling values from the checkpoint. Opening
        # other panels, navigating the camera or saving a new inspection
        # after an edit must not be undone by restoring unrelated history.
        merged_view = dict(live['view'])
        geometry_keys = {*_APPEARANCE_KEYS, 'hidden_surface_bodies', 'section_analyses',
                         'mass_analyses', 'surface_analyses', 'timeline_groups'}
        for key in geometry_keys:
            if source['view'].get(key) != target['view'].get(key):
                if key in target['view']:
                    merged_view[key] = target['view'][key]
                else:
                    merged_view.pop(key, None)
        source_visibility = source.get('visibility') or {}
        target_visibility = target.get('visibility') or {}
        visibility = dict(live.get('visibility') or {})
        for key in set(source_visibility) | set(target_visibility):
            if source_visibility.get(key) != target_visibility.get(key):
                if key in target_visibility:
                    visibility[key] = target_visibility[key]
                else:
                    visibility.pop(key, None)
        desired = {**target, 'view': merged_view, 'visibility': visibility or target.get('visibility'),
                   'canvas_image': live.get('canvas_image'), 'recovery': live.get('recovery', (None, None)),
                   'units': live.get('units', 'mm')}
        if source.get('active_component_occurrence') == target.get('active_component_occurrence'):
            desired['active_component_occurrence'] = live.get('active_component_occurrence')
        revision = target.get('edit_graph_revision')
        if revision is not None and (desired['graph'] is None or desired['graph'].to_data() != revision):
            from UI.model.feature_graph import FeatureGraph

            desired['graph'] = FeatureGraph.from_data(revision)
            desired['current'] = desired['graph'].latest_solid
        documents.switching = True
        try:
            owner.restore_document_state(desired, document.path)
            actual = self._checkpoint()
            if actual is None or actual.identity != _identity(target):
                raise RuntimeError('The document did not restore the expected edit checkpoint.')
        except Exception as failed:
            try:
                owner.restore_document_state(live, document.path)
                actual = self._checkpoint()
                if actual is None or actual.identity != _identity(live):
                    raise RuntimeError('Unexpected state after restoring the previous checkpoint.')
            except Exception as rollback:
                # The journal must never report an Undo after a failed
                # native rollback, or permit a second restore on stale state.
                document.edit_history = None
                raise RuntimeError('Could not restore edit history; save a separate recovery copy before continuing.') from rollback
            raise RuntimeError(f'The edit was not restored: {failed}') from failed
        finally:
            documents.switching = False
        return True

    def clear(self, document):
        # The reviewed Replace Model command explicitly clears all Undo.
        self.before_switch(document)
        document.edit_history = None
        document.mixed_history = False

    def before_switch(self, document):
        if self._active is not None and self._active.document is document:
            self.abandon(self._active)
        if document.edit_history is not None:
            document.edit_history.invalidate_previews()


def recorded_edit(owner, label, apply, *, finishing_sketch=False, consuming_sketch=False):
    """Wrap a reviewed native transaction; no record on rejection or exception."""
    documents = getattr(owner, 'documents', None)
    adapter = getattr(documents, 'edit_adapter', None)
    if not isinstance(adapter, DocumentEditAdapter):
        return apply()
    edit = adapter.begin(label, finishing_sketch=finishing_sketch, consuming_sketch=consuming_sketch)
    try:
        result = apply()
        if result is not False:
            adapter.publish(edit)
        return result
    finally:
        adapter.abandon(edit)
