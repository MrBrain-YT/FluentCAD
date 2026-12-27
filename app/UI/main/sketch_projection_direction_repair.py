"""Live comparison before replacing only the direction of a lost projection."""
from PySide6 import QtCore, QtWidgets
import pyvista as pv

from UI.main.sketch_projection_vector_source import SketchProjectionVectorSource
from UI.model.sketch_links import restore_sketch_geometry
from UI.model.sketch_planar_point_projection import PLANAR_GEOMETRY_VECTOR_MODES
from UI.model.sketch_lost_projections import repair_projection_directions
from UI.model.sketch_projection_direction import construction_projection_directions
from UI.model.sketch_rational_ray_recipes import RATIONAL_SURFACE_RAY_MODES


class SketchProjectionDirectionRepair(QtWidgets.QDialog):
    def __init__(self, manager, graph, sketch_id, identifiers, parent, translate=str):
        super().__init__(parent)
        self.manager, self.graph, self.sketch_id = manager, graph, sketch_id
        self.identifiers, self.translate = tuple(identifiers), translate
        self.original_data = graph.to_data()
        self.candidate = None
        self.actors = []
        self.initial = []
        self.setWindowTitle(translate('Repair Projection Direction'))
        self.setMinimumWidth(370)
        original = graph.feature_step(sketch_id).parameters['links']
        ids = set(self.identifiers)
        selected_modes = {link['direction_mode'] for link in original if link['id'] in ids}
        planar_guide = not selected_modes.isdisjoint(PLANAR_GEOMETRY_VECTOR_MODES)
        self.point_ray = planar_guide or not selected_modes.isdisjoint(RATIONAL_SURFACE_RAY_MODES)
        choices = construction_projection_directions(graph, sketch_id)
        if planar_guide:
            choices = [(step, geometry) for step, axes in choices
                       if (geometry := tuple(axis for axis in axes if isinstance(axis, tuple)))]
        self.source = SketchProjectionVectorSource(choices,lambda: self.manager.history_edit_graph,translate,can_copy_xyz=False)
        self.source.feature.setItemText(0, translate('Choose a replacement direction'))
        self.fixed_vector = QtWidgets.QCheckBox(translate('Use the Last Working Vector'))
        self.fixed_vector.setToolTip(translate(
            'Keep the source and face links, but do not follow a direction guide.'))
        self.note = QtWidgets.QLabel()
        self.note.setTextFormat(QtCore.Qt.PlainText)
        self.note.setWordWrap(True)
        self.compare = QtWidgets.QCheckBox(translate('Compare with the last saved geometry'))
        self.compare.setChecked(True)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Apply | QtWidgets.QDialogButtonBox.Cancel)
        self.apply_button = buttons.button(QtWidgets.QDialogButtonBox.Apply)
        self.apply_button.setText(translate('Apply Repaired Direction'))
        buttons.button(QtWidgets.QDialogButtonBox.Cancel).setText(translate('Cancel'))
        self.apply_button.clicked.connect(self._accept_review)
        buttons.rejected.connect(self.reject)
        self.source.changed.connect(self.refresh)
        self.compare.toggled.connect(self.refresh)
        self.fixed_vector.toggled.connect(self.refresh)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(self.source)
        layout.addWidget(self.fixed_vector)
        layout.addWidget(self.compare)
        layout.addWidget(self.note)
        layout.addWidget(buttons)
        plane = graph.results[sketch_id].plane
        self.previous = [restore_sketch_geometry(link['fallback'], plane, link['id'])
                         for link in original if link['id'] in ids]
        self.refresh()

    def current(self):
        return (self.manager.sketch_editing and self.manager.history_edit_id == self.sketch_id
                and self.manager.history_edit_graph is self.graph and self.graph.to_data() == self.original_data)

    def clear_preview(self):
        deck = self.manager.plotter
        for actor in (*self.actors, *self.initial):
            deck.remove_actor(actor, render=False)
        self.actors.clear()
        self.initial.clear()
        deck.render()

    def refresh(self, *_):
        self.clear_preview()
        self.candidate = None
        self.apply_button.setEnabled(False)
        tr = self.translate
        if not self.current():
            self.note.setText(tr('The sketch changed. Reopen projection direction repair.'))
            return
        if self.compare.isChecked():
            for old in self.previous:
                for _, edge in old.edges:
                    actor = self.manager.draw_sketch_edge(edge, '#d9914c', 3, pickable=False)
                    actor.GetProperty().SetOpacity(.66)
                    self.initial.append(actor)
                for point in old.points:
                    self.initial.append(self.manager._highlight_geometry(pv.PolyData([tuple(point)]),'#d9914c',size=13.))
        use_fixed = self.fixed_vector.isChecked()
        self.source.setEnabled(not use_fixed)
        reference = None if use_fixed else self.source.reference()
        if not use_fixed and reference is None:
            template=('Choose an earlier direction guide. The point source and support face will stay linked.'
                      if self.point_ray else 'Choose an earlier direction. The source curves and faces will stay linked.')
            self.note.setText(tr(template))
        else:
            try:
                self.candidate, repaired = repair_projection_directions(self.graph, self.sketch_id,
                                                                         self.identifiers, reference)
            except (ValueError, RuntimeError) as exc:
                self.note.setText(tr(str(exc)))
            else:
                for _, geometry in repaired:
                    self.actors.extend(self.manager.draw_sketch_edge(edge, '#48bcb4', 5, pickable=False)
                                       for _, edge in geometry.edges)
                    for point in geometry.points:
                        self.actors.append(self.manager._highlight_geometry(pv.PolyData([tuple(point)]),'#48bcb4',size=11.))
                template=('Direction ready for {count} projections. Orange: saved geometry. Turquoise: rebuilt geometry.'
                          if self.point_ray else 'Direction ready for {count} projections. Orange: saved curves. Turquoise: rebuilt curves.')
                self.note.setText(tr(template).format(count=len(repaired)))
                if use_fixed:
                    self.note.setText(self.note.text() + ' ' + tr('The direction will remain fixed in world coordinates.'))
                self.apply_button.setEnabled(True)
        self.manager.plotter.render()

    def _accept_review(self):
        if self.candidate is not None and self.current():
            self.accept()
        else:
            self.refresh()
