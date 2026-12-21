"""Transactional Full Round face re-selection on its original Timeline input."""
from dataclasses import replace

from PySide6 import QtCore, QtWidgets

from UI.main.full_round_controls import FullRoundControls
from UI.main.operation_fields import compact_form
from UI.main.timeline_preview import TimelinePreview
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.full_round_fillet import EXTENDED_ROUND, full_round_references, preview_full_round_sets
from UI.model.full_round_tapered import TAPERED_FULL_ROUND, tapered_selection
from UI.model.geometry_references import make_reference, resolve_reference

_ROLES = ('center','side_one','side_two')


def full_round_feature(feature):
    return feature.kind == 'fillet' and bool({'full_round', 'full_round_sets'}.intersection(feature.parameters))


def initial_round_sets(graph, feature):
    source = graph.results.get(feature.input_id)
    if source is None or not callable(getattr(source, 'solids', None)):
        raise ValueError('The original Full Round source is unavailable.')
    saved = feature.parameters
    groups = saved.get('full_round_sets', [saved.get('full_round')])
    if not isinstance(groups, list) or not 1 <= len(groups) <= 40:
        raise ValueError('The saved Full Round sets cannot be reviewed.')
    names = graph.body_names[feature.input_id]
    return tuple(tuple(resolve_reference(group[key], source, feature.input_id, body_names=names)
                       for key in _ROLES) for group in groups)


def reselect_full_round(graph, feature, groups):
    """Rebuild with the same source/history identity, refusing lost downstream operations."""
    if not full_round_feature(feature) or graph.feature_step(feature.id) != feature:
        raise ValueError('The model changed. Reopen Full Round.')
    source = graph.results[feature.input_id]
    _, needs_cap = preview_full_round_sets(source, groups)
    refs = [full_round_references(group, lambda i: make_reference(
        feature.input_id, source, 'face', i, graph.body_names[feature.input_id], body_frame=True))
        for group in groups]
    settings = {'full_round_sets': refs, EXTENDED_ROUND: True} if len(refs) > 1 else {'full_round': refs[0]}
    if len(refs) == 1 and needs_cap:
        settings.update(full_round_cap=True, **{EXTENDED_ROUND: True})
    if tapered_selection(source,groups):
        settings[TAPERED_FULL_ROUND] = True
    candidate = graph.replacing(replace(feature, parameters=settings))
    if feature.id not in candidate.results:
        raise ValueError(candidate.blocked.get(feature.id, 'Could not rebuild Full Round.'))
    if candidate.blocked.keys() - graph.blocked.keys():
        raise ValueError('Changing Full Round would block a later operation.')
    if any(k in graph.results and v != graph.body_names.get(k) for k, v in candidate.body_names.items()):
        raise ValueError('Changing Full Round would change an existing body identity.')
    if any(issue != graph.link_issues.get(k) for k, issue in candidate.link_issues.items()):
        raise ValueError('Changing Full Round would break an existing geometry link.')
    return candidate


class FullRoundEditDialog(QtWidgets.QDialog):
    kind = 'fillet_selected'

    def __init__(self, owner, feature):
        super().__init__(owner.window)
        self.manager = owner.action_manager
        self.graph = self.manager.parametric_graph
        self.current = owner._model_edit_baseline(self.manager, self.graph)
        self.feature = feature
        self.original_groups = initial_round_sets(self.graph, self.feature)
        self.result_shape = self.candidate = self.preview_actor = None
        self.closed = self.picking_geometry = False
        text = getattr(getattr(owner, 'shell_language', None), 'text', str)
        self.text = text
        self.setWindowTitle(text('Edit Full Round'))
        self.setProperty('anchorUnderCube', True)
        layout = QtWidgets.QVBoxLayout(self)
        form = compact_form()
        self.controls = FullRoundControls(self, form)
        self.controls.set_language(text)
        self.controls.sets = [list(g) for g in self.original_groups]
        layout.addLayout(form)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.message)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.ok = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.timer = QtCore.QTimer(self, singleShot=True, interval=80)
        self.timer.timeout.connect(self.review)
        self.controls.changed.connect(self.queue_review)
        self.history = TimelinePreview(self.manager)
        self.finished.connect(self.cleanup)
        try:
            self.history.show_solid(feature.input_id, pickable=True)
            if self.history.actor is None:
                raise ValueError('The original Full Round source cannot be displayed.')
            self.review()
        except (ValueError, RuntimeError):
            self.cleanup()
            raise

    def queue_review(self):
        self.controls.update_fields(True)
        self.ok.setEnabled(False)
        self.candidate = self.result_shape = None
        self.timer.start()

    def scene_click(self):
        if self.closed or not self.picking_geometry or not self.current():
            return
        hit = self.history.picked_face(self.manager._pick_actor([self.history.actor], tolerance=.006))
        if hit is not None:
            self.controls.pick(hit[0])

    def clear_preview(self):
        if self.preview_actor is not None:
            self.history.plotter.remove_actor(self.preview_actor, render=False)
            self.preview_actor = None
        if self.history.actor is not None:
            self.history.actor.GetProperty().SetOpacity(1.)

    def review(self):
        self.timer.stop()
        if self.closed:
            return
        self.controls.update_fields(True)
        self.clear_preview()
        self.candidate = self.result_shape = None
        self.ok.setEnabled(False)
        groups = tuple(tuple(group) for group in self.controls.sets)
        try:
            if not self.current():
                raise ValueError('The model changed. Reopen Full Round.')
            if any(None in group for group in groups):
                raise ValueError('Select a center face and both side faces in every set.')
            changed = groups != self.original_groups
            self.candidate = reselect_full_round(self.graph, self.feature, groups) if changed else self.graph
            self.result_shape = self.candidate.results[self.feature.id]
            self.preview_actor = self.history.plotter.add_mesh(
                b123d_to_pro_mesh(self.result_shape), color='#81bedb', opacity=.68,
                name='timeline-full-round-edit', pickable=False, reset_camera=False, render=False)
            self.history.actor.GetProperty().SetOpacity(.30)
            self.ok.setEnabled(changed)
            self.message.clear()
        except (ValueError, RuntimeError) as exc:
            self.candidate = self.result_shape = None
            self.message.setText(self.text(str(exc)))
        self.manager.refresh_camera_clipping()
        self.history.plotter.render()

    def accept(self):
        self.review()
        if self.ok.isEnabled() and self.current():
            super().accept()

    def cleanup(self, *_):
        if self.closed:
            return
        self.closed = True
        self.timer.stop()
        self.clear_preview()
        self.history.close()
