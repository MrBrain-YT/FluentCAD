"""Non-destructive Point At Center selection and exact center preview."""

from dataclasses import replace
import math

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.operation_fields import compact_form
from UI.main.timeline_preview import TimelinePreview
from UI.model.conic_screen_pick import screen_edge_segments, unique_screen_edge
from UI.model.conic_center_point import POINT_CENTER_PROMPT, review_center_support
from UI.model.document_units import LENGTH_UNITS
from UI.model.feature_graph import Feature
from UI.model.geometry_references import resolve_reference


class PointCenterDialog(QtWidgets.QDialog):
    def __init__(self, manager, parent=None, *, editing=None, translate=None):
        super().__init__(parent)
        self.manager = manager
        self.plotter = manager.plotter
        self.graph = manager.parametric_graph
        self.translate = translate if callable(translate) else str
        tr = self.translate
        if (self.graph is None or manager.interaction_locked or manager.pending_sketch
                or manager.selecting_sketch_plane or manager.sketch_editing):
            raise ValueError(tr('Finish or cancel the current tool first.'))
        self.live_solid = self.graph.latest_solid
        if self.live_solid is None or self.live_solid is not manager.current_part:
            raise ValueError(tr(POINT_CENTER_PROMPT))
        self.baseline = self.graph.to_data()
        self.editing = editing
        self.support_graph = self.graph if editing is None else self.graph.before(editing.id)
        self.feature = editing or Feature.create('Point At Center', 'datum_point', {})
        self.source_id = self.support_graph.latest_solid_id
        self.review = None
        if editing is not None:
            refs = editing.parameters.get('references', ())
            if self.graph.feature_step(editing.id) != editing or len(refs) != 1:
                raise ValueError(tr('The center support changed. Pick it again.'))
            reference, = refs
            self.source_id = reference.get('feature_id')
            history_solid = self.support_graph.results.get(self.source_id)
            if history_solid is None:
                raise ValueError(tr('The conic edge used to find the center is unavailable.'))
            index = resolve_reference(reference, history_solid, self.source_id,
                                      body_names=self.support_graph.body_names.get(self.source_id))
            self.review = self._review_at(reference['kind'], index)
        self.solid = self.support_graph.results[self.source_id]
        self.candidate = None
        self.actors = []
        self.history = None
        self.hidden_datum = None
        self.setWindowTitle(tr('Edit Point At Center' if editing else 'Point At Center'))
        self.setProperty('anchorUnderCube', True)
        layout = QtWidgets.QVBoxLayout(self)
        form = compact_form()
        layout.addLayout(form)

        self.pick_kind = QtWidgets.QComboBox()
        self.pick_kind.addItem(tr('Edge'), 'edge')
        self.pick_kind.addItem(tr('Face'), 'face')
        if self.review is not None and self.review.kind == 'face':
            self.pick_kind.setCurrentIndex(1)
        self.pick_kind.setAccessibleName(tr('Center support type'))
        form.addRow(tr('Center support type'), self.pick_kind)
        self.source = QtWidgets.QLabel()
        self.source.setTextFormat(QtCore.Qt.PlainText)
        self.source.setWordWrap(True)
        form.addRow(tr('Selected support'), self.source)
        self.xyz = QtWidgets.QLabel()
        self.xyz.setTextFormat(QtCore.Qt.PlainText)
        self.xyz.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        form.addRow(tr('Center coordinates'), self.xyz)
        if editing is not None:
            hint = QtWidgets.QLabel(tr('Choose on the original timeline solid. Dependent features are recalculated.'))
            hint.setWordWrap(True)
            layout.addWidget(hint)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setProperty('role', 'error')
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.confirm = self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.clear_button = self.buttons.addButton(tr('Clear support'), QtWidgets.QDialogButtonBox.ResetRole)
        self.confirm.setText(tr('OK'))
        self.buttons.button(QtWidgets.QDialogButtonBox.Cancel).setText(tr('Cancel'))
        layout.addWidget(self.buttons)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.clear_button.clicked.connect(self.reset_pick)
        self.pick_kind.currentIndexChanged.connect(self.reset_pick)
        self.finished.connect(self.clear)
        self.confirm.setEnabled(False)
        self.clear_button.setEnabled(False)
        if editing is not None:
            self.history = TimelinePreview(manager, graph=self.support_graph)
            marker = self.plotter.actors.get(manager.datum_actor_name(editing.id))
            if marker is not None and marker.GetVisibility():
                marker.SetVisibility(False)
                self.hidden_datum = marker
            try:
                self.history.show_solid(self.source_id, pickable=True)
            except Exception:
                self.clear()
                raise

    def _review_at(self, kind, index):
        return review_center_support(self.support_graph, kind, index, source=self.source_id)

    def alive(self):
        manager = self.manager
        return (manager.parametric_graph is self.graph and manager.current_part is self.live_solid
                and self.graph.to_data() == self.baseline)

    def _build_candidate(self):
        if not self.alive():
            raise ValueError('The model changed. Reopen this tool.')
        prior = self.review
        if prior is None:
            raise ValueError(self._prompt())
        latest = self._review_at(prior.kind, prior.index)
        if (latest.parameters != prior.parameters or not latest.geometry.is_same(prior.geometry)
                or (latest.point - prior.point).length > 1.e-8):
            raise ValueError('The center support changed. Pick it again.')
        params = latest.parameters
        if self.editing is not None:
            stored = self.editing.parameters
            original_ref = stored['references'][0]
            original_index = resolve_reference(original_ref, self.solid, self.source_id,
                                               body_names=self.support_graph.body_names.get(self.source_id))
            # Without a new pick keep old reference bytes and file format.
            if original_ref['kind'] == latest.kind and original_index == latest.index:
                params = stored
        record = replace(self.feature, parameters=params)
        candidate = (self.graph.replacing(record) if self.editing is not None else
                     self.graph.inserting(len(self.graph.features), [record]))
        result = candidate.results.get(record.id)
        if (result is None or candidate.blocked.keys() - self.graph.blocked.keys()
                or any(issues.keys() - self.graph.link_issues.get(owner, {}).keys()
                       for owner, issues in candidate.link_issues.items())
                or (result - latest.point).length > 1.e-7
                or self.editing is None and candidate.latest_solid is not self.live_solid):
            raise ValueError('The reviewed construction no longer produces the same exact point.')
        return candidate

    def _prompt(self):
        if self.pick_kind.currentData() == 'edge':
            return 'Click a circular or elliptical model edge.'
        return 'Click a circular or elliptical face, spherical face or toroidal face.'

    def _clear_actors(self):
        for actor in self.actors:
            self.plotter.remove_actor(actor, render=False)
        self.actors.clear()

    def _draw(self, review):
        if review.kind == 'edge':
            samples = max(24, min(144, math.ceil(review.geometry.length / .4)))
            guide = pv.lines_from_points(np.array([tuple(review.geometry.position_at(value))
                                                   for value in np.linspace(0., 1., samples + 1)]))
        else:
            actor = None if self.history is None else self.history.actor
            guide = self.manager._face_mesh([review.index], actor=actor)
        if guide is None or not guide.n_points:
            raise ValueError('The selected support is not available in the viewport.')
        self.actors.append(self.plotter.add_mesh(guide, color='#56bad8', opacity=.53, line_width=3,
                                                 pickable=False, reset_camera=False, render=False))
        self.actors.append(self.plotter.add_points(np.array([tuple(review.point)]), color='#ffc85a', point_size=14,
                                                  render_points_as_spheres=True, pickable=False,
                                                  reset_camera=False, render=False))

    def update_preview(self, error=None):
        self._clear_actors()
        self.confirm.setEnabled(False)
        self.candidate = None
        self.source.clear()
        self.xyz.clear()
        self.clear_button.setEnabled(self.review is not None)
        tr = self.translate
        try:
            if error is not None:
                raise ValueError(error)
            self.candidate = self._build_candidate()
            review = self.review
            self._draw(review)
            name = self.support_graph.feature_step(self.source_id).name
            selection = tr('Edge {number}' if review.kind == 'edge' else 'Face {number}')
            self.source.setText(selection.format(number=review.index + 1) + ' · ' + name)
            unit = self.manager.document_units
            factor = LENGTH_UNITS[unit]
            locale = self.locale()
            xyz = [label + ': ' + locale.toString(0. if value == 0. else value / factor, 'g', 8)
                   for label, value in zip('XYZ', review.point, strict=True)]
            self.xyz.setText('   '.join(xyz) + ' ' + tr(unit))
            self.confirm.setEnabled(True)
            self.message.clear()
        except (ValueError, KeyError, RuntimeError) as exc:
            self._clear_actors()
            self.candidate = None
            self.message.setText(tr(str(exc)))
        self.plotter.render()

    def reset_pick(self, *_):
        self.review = None
        self.update_preview()

    def _pick_history(self, kind):
        if self.history.actor is None:
            return None
        face, _ = self.manager._get_face_under_mouse(actor=self.history.actor)
        if kind == 'face' or face < 0:
            return face
        edges = self.solid.edges()
        indices = {edge: index for index, edge in enumerate(edges)}
        renderer = self.plotter.renderer
        cursor = self.plotter.iren.get_event_position()

        def project(point):
            renderer.SetWorldPoint(*point, 1.)
            renderer.WorldToDisplay()
            return renderer.GetDisplayPoint()

        choices = ((indices[edge], screen_edge_segments(edge, project))
                   for edge in self.solid.faces()[face].edges() if edge in indices)
        diameter = max(1., self.plotter.devicePixelRatioF()) if hasattr(self.plotter, 'devicePixelRatioF') else 1.
        return unique_screen_edge(choices, cursor, tolerance=12. * diameter, clearance=diameter)

    def scene_click(self):
        kind = self.pick_kind.currentData()
        self.review = None
        try:
            if not self.alive():
                raise ValueError('The model changed. Reopen this tool.')
            if self.history is not None:
                index = self._pick_history(kind)
            elif kind == 'edge':
                index = self.manager._edge_at_cursor()
            else:
                index, _ = self.manager._get_face_under_mouse()
            self.review = self._review_at(kind, index)
        except (ValueError, RuntimeError) as exc:
            self.update_preview(str(exc))
        else:
            self.update_preview()
        # This command owns pointer picks, even when the hit is ineligible.
        return True

    def scene_move(self):
        return False

    scene_release = scene_move

    def accept(self):
        try:
            self.candidate = self._build_candidate() if self.confirm.isEnabled() else None
        except (ValueError, RuntimeError) as exc:
            self.update_preview(str(exc))
        if self.candidate is not None:
            super().accept()

    def clear(self, *_):
        self._clear_actors()
        if self.history is not None:
            self.history.close()
            self.history = None
        if self.hidden_datum is not None:
            self.hidden_datum.SetVisibility(True)
            self.hidden_datum = None
        self.plotter.render()
