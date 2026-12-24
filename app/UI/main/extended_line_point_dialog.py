"""Review edge continuations without replacing the finite-edge command."""

from dataclasses import replace

import build123d as cad

import numpy as np
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.operation_fields import compact_form
from UI.main.timeline_preview import TimelinePreview
from UI.model.document_units import LENGTH_UNITS
from UI.model.extended_line_point import POINT_EXTENDED_LINES, pinned_extension_edges, review_extended_lines
from UI.model.extended_line_conic_point import POINT_EXTENDED_LINE_CONIC, review_extended_line_conic
from UI.model.extended_arc_line_point import POINT_EXTENDED_ARC_LINE, review_extended_arc_line
from UI.model.feature_graph import Feature
from UI.model.geometry_references import make_reference


class ExtendedLinePointDialog(QtWidgets.QDialog):
    arc_only = False
    operation_title = 'Extended Edge Intersection'
    editing_title = 'Edit Extended Edge Intersection'

    def __init__(self, manager, parent=None, *, editing=None, translate=None):
        super().__init__(parent)
        self.manager = manager
        self.graph = manager.parametric_graph
        self.editing = editing
        self.tr_text = translate if callable(translate) else str
        tr = self.tr_text
        if self.graph is None or manager.interaction_locked or manager.sketch_editing or manager.pending_sketch:
            raise ValueError(tr('Finish or cancel the current tool first.'))
        self.baseline = self.graph.to_data()
        self.candidate = None
        self.actors = []
        self.history_widget = None
        source_graph = self.graph.before(editing.id) if editing else self.graph
        source = source_graph.latest_solid_id
        if editing:
            self.feature = editing
            references = editing.parameters['references']
            flags = editing.parameters['extend_edges']
            edges = pinned_extension_edges(references, source_graph.results, source_graph.body_names)
        else:
            shape = source_graph.latest_solid
            indices = sorted(manager.selected_edge_indices)
            if shape is None or shape is not manager.current_part or len(indices) != 2:
                raise ValueError(tr('Ctrl-click two model edges, then open Extended Edge Intersection.'))
            available = shape.edges()
            if any(not 0 <= index < len(available) for index in indices):
                raise ValueError(tr('A selected edge is unavailable.'))
            edges = tuple(available[index] for index in indices)
            self.feature = Feature.create(self.operation_title, 'datum_point', {})
            references = [make_reference(source, shape, 'edge', index, source_graph.body_names[source], body_frame=True)
                          for index in indices]
            if any(ref.get('version') != 3 or ref.get('body_frame') is not True for ref in references):
                raise ValueError(tr('Extended intersections require two pinned finite edge references.'))
            references = [{**ref, 'track_survivors': False} for ref in references]
            flags = (False, False)
        try:
            if self.arc_only:
                saved_end = editing.parameters.get('arc_endpoint') if editing else None
                self.review = review_extended_arc_line(*edges, expected_endpoint=saved_end)
                self.method = POINT_EXTENDED_ARC_LINE
            elif all(edge.geom_type == cad.GeomType.LINE for edge in edges):
                self.review = review_extended_lines(*edges)
                self.method = POINT_EXTENDED_LINES
            else:
                self.review = review_extended_line_conic(*edges)
                self.method = POINT_EXTENDED_LINE_CONIC
            if editing and editing.parameters['method'] != self.method:
                raise ValueError('The reviewed construction no longer produces the same exact point.')
        except ValueError as exc:
            raise ValueError(tr(str(exc))) from exc
        self.references = references
        # Only appearance is discretized. The graph uses the actual finite
        # conic and verifies the unaltered OCC parameter window.
        self.guides = tuple(
            pv.Line(tuple(edge.position_at(0.)), tuple(edge.position_at(1.))) if edge.geom_type == cad.GeomType.LINE else
            pv.lines_from_points(np.array([tuple(edge.position_at(t)) for t in np.linspace(0., 1., 65)]))
            for edge in edges
        )
        self.setWindowTitle(tr(self.editing_title if editing else self.operation_title))
        self.setProperty('anchorUnderCube', True)
        form = compact_form()
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(form)
        hint = QtWidgets.QLabel(tr('Only checked edges are extended. The original edges are not modified.'))
        hint.setWordWrap(True)
        form.addRow(hint)
        self.enabled_edges = []
        self.rows = []
        self.colors = ('#54bed9', '#ec9b61')
        unit = manager.document_units
        for index, (edge, enabled) in enumerate(zip(self.review.edges, flags, strict=True), 1):
            finite_only = index - 1 in self.review.finite_only
            finite_label = 'Straight edge {number} (finite)' if self.arc_only else 'Conic edge {number} (finite)'
            toggle = QtWidgets.QCheckBox(tr(finite_label if finite_only else 'Extend edge {number}').format(number=index))
            toggle.setChecked(enabled and not finite_only)
            toggle.setEnabled(not finite_only and bool(edge.travel))
            if finite_only:
                toggle.setToolTip(tr('Only the arc can be extended in this pair.' if self.arc_only else
                                      'Only the straight edge can be extended in this pair.'))
            caption = (tr('Required extension: {distance} {unit}').format(
                distance=f'{abs(edge.travel) / LENGTH_UNITS[unit]:.7g}', unit=unit)
                if edge.travel else tr('Already within the finite edge'))
            if getattr(edge, 'endpoint', None) is not None:
                side = tr('From arc start' if edge.endpoint == 'start' else 'From arc end')
                caption += f' ({edge.degrees:.5g}°). {side}'
            detail = QtWidgets.QLabel(caption)
            detail.setWordWrap(True)
            detail.setStyleSheet(f'color: {self.colors[index - 1]}')
            form.addRow(toggle, detail)
            self.enabled_edges.append(toggle)
            self.rows.append(detail)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setProperty('role', 'error')
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.ok = self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        for toggle in self.enabled_edges:
            toggle.toggled.connect(self.update_preview)
        if editing and source:
            self.history_widget = TimelinePreview(manager)
            self.history_widget.show_solid(source)
        self.finished.connect(self.clear)

    def scene_click(self):
        # The two preselected references are reviewed as authored, with no
        # implicit replacement if the user clicks elsewhere in the viewport.
        return False

    scene_move = scene_click
    scene_release = scene_click

    def _remove_preview(self):
        for actor in self.actors:
            self.manager.plotter.remove_actor(actor, render=False)
        self.actors.clear()

    def update_preview(self):
        self._remove_preview()
        self.candidate = None
        self.ok.setEnabled(False)
        tr = self.tr_text
        plotter = self.manager.plotter
        try:
            if self.manager.parametric_graph is not self.graph or self.graph.to_data() != self.baseline:
                raise ValueError('The model changed. Reopen this tool.')
            flags = [toggle.isChecked() for toggle in self.enabled_edges]
            point = self.review.authorize(flags)
            params = {'method': self.method, 'references': self.references, 'extend_edges': flags}
            if self.arc_only:
                params['arc_endpoint'] = self.review.arc_endpoint
            record = replace(self.feature, parameters=params)
            candidate = (self.graph.replacing(record) if self.editing else
                         self.graph.inserting(len(self.graph.features), [record]))
            if (record.id not in candidate.results or candidate.blocked.keys() - self.graph.blocked.keys()
                    or (candidate.results[record.id] - point).length > 1.e-7):
                raise ValueError('The reviewed construction no longer produces the same exact point.')
            self.candidate = candidate
            self.message.clear()
            self.ok.setEnabled(True)
        except (ValueError, RuntimeError) as exc:
            self.message.setText(tr(str(exc)))

        # Draw the reviewed finite sources before confirmation; requested
        # continuations and the point appear only once fully certified.
        for color, guide, edge in zip(self.colors, self.guides, self.review.edges, strict=True):
            self.actors.append(plotter.add_mesh(guide, color=color,
                                               line_width=3, pickable=False, reset_camera=False, render=False))
            if self.candidate is not None and edge.travel:
                if self.arc_only:
                    path = pv.lines_from_points(np.array([tuple(edge.path.position_at(t))
                                                         for t in np.linspace(0., 1., 65)]))
                else:
                    path = pv.Line(tuple(edge.from_endpoint), tuple(self.review.point))
                self.actors.append(plotter.add_mesh(path, color=color, line_width=2, opacity=.55, pickable=False,
                                                   reset_camera=False, render=False))
        if self.candidate is not None:
            self.actors.append(plotter.add_points(np.array([tuple(self.review.point)]), color='#eef7ff',
                                                  point_size=10, pickable=False, reset_camera=False, render=False))
        plotter.render()

    def accept(self):
        self.update_preview()
        if self.candidate is not None:
            super().accept()

    def clear(self, *_):
        self._remove_preview()
        if self.history_widget is not None:
            self.history_widget.close()
            self.history_widget = None
        self.manager.plotter.render()


class ExtendedArcPointDialog(ExtendedLinePointDialog):
    arc_only = True
    operation_title = 'Arc Extension to Straight Edge'
    editing_title = 'Edit Arc Extension to Straight Edge'
