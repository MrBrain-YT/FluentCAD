"""Docked interactive review of a point on two finite original model edges."""

from dataclasses import replace

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.operation_fields import compact_form
from UI.main.timeline_preview import TimelinePreview
from UI.model.edge_selection import nearest_screen_edge
from UI.model.geometry_references import resolve_reference
from UI.model.feature_graph import Feature
from UI.model.document_units import LENGTH_UNITS
from UI.model.construction_geometry import build_construction
from UI.model.finite_edge_point import (
    FINITE_EDGE_POINT_METHODS, REVIEWED_BRANCH_METHODS, NeedsReviewedEdgeBranch, finite_edge_point_parameters,
)


class FiniteEdgePointDialog(QtWidgets.QDialog):
    def __init__(self, manager, parent=None, *, editing=None, translate=None):
        super().__init__(parent)
        self.manager = manager
        self.graph = manager.parametric_graph
        self.tr_text = translate if callable(translate) else str
        tr = self.tr_text
        if not self.graph or manager.interaction_locked or manager.sketch_editing:
            raise ValueError(tr('Finish or cancel the current tool first.'))
        self.editing = editing
        self.history_widget = None
        self.source_graph = self.graph.before(editing.id) if editing else self.graph
        self.source = self.source_graph.latest_solid_id
        self.indices = [None,None]
        if editing:
            parameters = editing.parameters
            refs = parameters.get('references', ())
            if (editing.kind != 'datum_point' or parameters.get('method') not in FINITE_EDGE_POINT_METHODS
                    or not isinstance(refs, list) or len(refs) != 2 or any(not isinstance(ref,dict) for ref in refs)
                    or refs[0].get('feature_id') != refs[1].get('feature_id')):
                raise ValueError(tr('This point does not have two editable edges on one historical stock state.'))
            self.source = refs[0].get('feature_id')
        self.shape = self.source_graph.results.get(self.source)
        if self.shape is None or (not editing and self.shape is not manager.current_part):
            raise ValueError(tr('Select stock in the active model before placing a construction point.'))
        self.edges = tuple(self.shape.edges())
        self.baseline = self.graph.to_data()
        self.feature = editing or Feature.create('Point Through Two Edges', 'datum_point', {})
        if editing:
            for i, reference in enumerate(refs):
                try:
                    self.indices[i] = resolve_reference(reference,self.shape,self.source,
                                                       body_names=self.source_graph.body_names.get(self.source))
                except ValueError:
                    pass
        self.saved_indices = tuple(self.indices)
        if not editing and len(manager.selected_edge_indices) == 2:
            selected = sorted(manager.selected_edge_indices)
            if all(type(index) is int and 0 <= index < len(self.edges) for index in selected):
                self.indices = selected
        self.saved_branch = editing.parameters.get('branch') if editing and editing.parameters.get('method') in REVIEWED_BRANCH_METHODS else None
        self.branch_pair = None
        self.branch_colors = {-1: '#ec9b61', 1: '#54bed9'}
        self.candidate = None
        self.point = None
        self.actors = []
        self.replace_slot = self.indices.index(None) if None in self.indices else 0
        self.colors = ('#54bed9','#ec9b61')
        self.rows = []
        self.removers = []
        self.setWindowTitle(tr('Edit Point Through Two Edges' if editing else 'Point Through Two Edges'))
        self.setProperty('anchorUnderCube', True)
        outer = QtWidgets.QVBoxLayout(self)
        form = compact_form()
        outer.addLayout(form)
        hint = QtWidgets.QLabel(tr('Choose two finite edges. Review the point before adding it.'))
        hint.setWordWrap(True)
        form.addRow(hint)
        self.slots = QtWidgets.QButtonGroup(self)
        for i in range(2):
            row = QtWidgets.QWidget()
            row.setLayout(QtWidgets.QHBoxLayout())
            row.layout().setContentsMargins(0,0,0,0)
            select = QtWidgets.QToolButton(row)
            select.setObjectName(f'finiteEdgePointSlot{i+1}')
            select.setCheckable(True)
            select.setStyleSheet(f'color: {self.colors[i]}')
            self.slots.addButton(select,i)
            row.layout().addWidget(select,1)
            remove = QtWidgets.QPushButton(tr('Clear this edge'),row)
            remove.setObjectName(f'finiteEdgePointClear{i+1}')
            remove.clicked.connect(lambda _checked, slot=i: self.clear_slot(slot))
            row.layout().addWidget(remove)
            form.addRow(tr('Edge {number}').format(number=i+1),row)
            self.rows.append(select)
            self.removers.append(remove)
        self.rows[self.replace_slot].setChecked(True)
        self.slots.idClicked.connect(self.set_slot)
        self.branch_label = QtWidgets.QLabel(tr('Intersection to keep'))
        self.branch = QtWidgets.QComboBox()
        self.branch.setObjectName('finiteEdgeIntersectionBranch')
        self.branch.setAccessibleName(tr('Intersection to keep'))
        self.branch.currentIndexChanged.connect(self.update_preview)
        form.addRow(self.branch_label,self.branch)
        self.branch_label.hide()
        self.branch.hide()
        self.status = QtWidgets.QLabel()
        self.status.setWordWrap(True)
        self.status.setProperty('role','error')
        outer.addWidget(self.status)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok|QtWidgets.QDialogButtonBox.Cancel)
        self.ok = self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.ok.setEnabled(False)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        outer.addWidget(self.buttons)
        self.finished.connect(self.clear)
        if editing:
            self.history_widget = TimelinePreview(manager, graph=self.source_graph)
            try:
                self.history_widget.show_solid(self.source, pickable=True)
            except Exception:
                self.clear()
                raise

    def set_slot(self, slot):
        if slot in (0,1):
            self.replace_slot = slot
            self.rows[slot].setChecked(True)

    def clear_slot(self, slot):
        self.indices[slot] = None
        self.set_slot(slot)
        self.update_preview()

    def _edge_at_cursor(self):
        if self.history_widget is None:
            return self.manager._edge_at_cursor()
        actor = self.history_widget.actor
        if actor is None or not actor.GetVisibility():
            return None
        index, _ = self.manager._get_face_under_mouse(actor)
        faces = self.shape.faces()
        if not 0 <= index < len(faces):
            return None
        eligible = {edge for edge in faces[index].edges()}
        candidates = [i for i, edge in enumerate(self.edges) if edge in eligible]
        renderer = self.manager.plotter.renderer

        def project(p):
            renderer.SetWorldPoint(*p, 1.)
            renderer.WorldToDisplay()
            return renderer.GetDisplayPoint()

        scale = max(1., float(getattr(self.manager.plotter, 'devicePixelRatioF', lambda: 1.)()))
        return nearest_screen_edge(self.edges,candidates,self.manager.plotter.iren.get_event_position(),
                                   project,tolerance=9.*scale,samples=65)

    def scene_click(self):
        index = self._edge_at_cursor()
        if index is None or not 0 <= index < len(self.edges):
            return False
        other = 1-self.replace_slot
        if index == self.indices[other]:
            self.status.setText(self.tr_text('Choose a different edge for this slot.'))
            return True
        self.indices[self.replace_slot] = index
        if self.indices[other] is None:
            self.set_slot(other)
        self.update_preview()
        return True

    def scene_move(self):
        return False

    scene_release = scene_move

    def _branch_options(self, options=None):
        pair = tuple(self.indices)
        selected = self.branch.currentData() if self.branch_pair == pair else (
            self.saved_branch if self.editing and pair == self.saved_indices else None)
        with QtCore.QSignalBlocker(self.branch):
            self.branch.clear()
            if options is not None:
                self.branch.addItem(self.tr_text('Choose one of the two intersections'),None)
                for side, point in sorted(options.items()):
                    unit = self.manager.document_units
                    factor = LENGTH_UNITS[unit]
                    xyz = ', '.join(self.locale().toString(value/factor, 'g', 6) for value in point)
                    label = self.tr_text('Orange point' if side < 0 else 'Blue point')
                    self.branch.addItem(f'{label}: {xyz} {unit}',side)
                self.branch.setCurrentIndex(max(0,self.branch.findData(selected)))
                self.branch_pair = pair
            else:
                self.branch_pair = None
        self.branch.setVisible(options is not None)
        self.branch_label.setVisible(options is not None)
        return self.branch.currentData()

    def _draw_point(self, point, color, size):
        actor = self.manager.plotter.add_points(np.asarray([tuple(point)]),color=color,point_size=size,
                    render_points_as_spheres=True,pickable=False,reset_camera=False,render=False)
        actor.UseBoundsOff()
        self.actors.append(actor)

    def _remove_preview(self):
        for actor in self.actors:
            self.manager.plotter.remove_actor(actor,render=False)
        self.actors.clear()

    def update_preview(self):
        self._remove_preview()
        self.candidate = self.point = None
        self.ok.setEnabled(False)
        tr = self.tr_text
        plotter = self.manager.plotter
        try:
            if (self.manager.parametric_graph is not self.graph
                    or not self.editing and self.manager.current_part is not self.shape
                    or self.graph.to_data() != self.baseline):
                raise ValueError('The model changed. Reopen this tool.')
            for i,index in enumerate(self.indices):
                self.rows[i].setText(tr('Select edge') if index is None
                                     else tr('Model edge {number}').format(number=index+1))
                self.removers[i].setEnabled(index is not None)
                if index is None:
                    continue
                edge = self.edges[index]
                guide = pv.lines_from_points(np.asarray([tuple(edge.position_at(t)) for t in np.linspace(0.,1.,65)]))
                actor = plotter.add_mesh(guide,color=self.colors[i],line_width=3,
                                         pickable=False,reset_camera=False,render=False)
                actor.UseBoundsOff()
                self.actors.append(actor)
            if None in self.indices:
                self._branch_options()
                self.status.setText(tr('Select the first edge.' if self.indices == [None,None] else 'Select the remaining edge.'))
                return
            options = None
            prompt = 'Choose one of the two intersections'
            saved_pair = self.editing and self.saved_branch is not None and tuple(self.indices) == self.saved_indices
            if saved_pair:
                options = {side: build_construction('datum_point', {**self.feature.parameters, 'branch': side},
                              self.source_graph.results, self.source_graph.body_names, float) for side in (-1, 1)}
            else:
                try:
                    params,point = finite_edge_point_parameters(self.source_graph,self.source,self.shape,tuple(self.indices))
                except NeedsReviewedEdgeBranch as error:
                    options = error.options
                    prompt = str(error)
                except ValueError:
                    self._branch_options()
                    raise
            branch = self._branch_options(options)
            if options is not None:
                for side, alternate in options.items():
                    self._draw_point(alternate,self.branch_colors[side],12. if side == branch else 8.)
                if branch is None:
                    self.status.setText(tr(prompt))
                    return
                if saved_pair:
                    params,point = {**self.feature.parameters, 'branch': branch},options[branch]
                else:
                    params,point = finite_edge_point_parameters(self.source_graph,self.source,self.shape,tuple(self.indices),
                                                                branch=branch)
            if (self.editing and tuple(self.indices) == self.saved_indices and branch == self.saved_branch):
                params = self.feature.parameters
                point = self.graph.results.get(self.feature.id)
                if point is None:
                    raise ValueError('The original construction point cannot be rebuilt.')
                trial = self.graph
            else:
                record = replace(self.feature,parameters=params)
                trial = (self.graph.replacing(record) if self.editing
                         else self.graph.inserting(len(self.graph.features),[record]))
            record = replace(self.feature,parameters=params)
            if (record.id not in trial.results or trial.blocked.keys()-self.graph.blocked.keys()
                    or (trial.results[record.id]-point).length > 1.e-7):
                raise ValueError('The reviewed construction no longer produces the same exact point.')
            if options is None:
                self._draw_point(point,'#ecf7ff',11.)
            self.candidate,self.point = trial,point
            self.status.setText(tr('One exact intersection. Press OK to add the point.'))
            self.ok.setEnabled(True)
        except (ValueError,RuntimeError) as error:
            self.status.setText(tr(str(error)))
        finally:
            plotter.render()

    def accept(self):
        self.update_preview()
        if self.candidate:
            super().accept()

    def clear(self,*_):
        self._remove_preview()
        if self.history_widget is not None:
            self.history_widget.close()
            self.history_widget = None
        self.manager.plotter.render()
