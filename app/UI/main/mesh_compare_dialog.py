"""Inspect a reviewed mesh-to-mesh distance interval and sampled heat map."""
from uuid import uuid4

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.export_overwrite_review import review_export_targets
from UI.main.mesh_scene import apply_mesh_actor_matrix
from UI.model.document_mesh_compare import MAX_COMPARE_TRIANGLES, compare_mesh_surfaces
from UI.model.document_units import LENGTH_UNITS
from UI.model.mesh_compare_csv import mesh_comparison_csv_path, save_mesh_comparison_csv


_TITLE = 'Compare Mesh Surfaces'
_PALETTE = ['#204b82', '#238eb6', '#31aa96', '#c5c847', '#e88b42', '#e14d64']


def comparable_mesh_sources(scene):
    return tuple(source for source in scene.selection_sources()
                 if source.mesh.geometry.triangle_count <= MAX_COMPARE_TRIANGLES)


class MeshCompareOptions(QtWidgets.QDialog):
    def __init__(self, owner, sources, selected, units, text):
        super().__init__(owner.window)
        self.setWindowTitle(text(_TITLE))
        self.setObjectName('meshCompareOptions')
        self.setProperty('anchorUnderCube', True)
        self.factor = LENGTH_UNITS[units]
        self.text = text
        self.sources = {item.mesh.identity: item for item in sources}
        layout = QtWidgets.QFormLayout(self)
        self.left = QtWidgets.QComboBox(self)
        self.right = QtWidgets.QComboBox(self)
        for k, source in enumerate(sources, start=1):
            entry = f'{k}. {source.mesh.name}'
            self.left.addItem(entry, source.mesh.identity)
            self.right.addItem(entry, source.mesh.identity)
        self.left.setObjectName('mesh-compare-source')
        self.right.setObjectName('mesh-compare-reference')
        self.left.setCurrentIndex(0)
        self.right.setCurrentIndex(1)
        if selected:
            chosen = [item.mesh.identity for item in sources if item.mesh.identity in selected]
            if chosen:
                self.left.setCurrentIndex(self.left.findData(chosen[0]))
                second = self.right.findData(chosen[1]) if len(chosen) > 1 else int(not self.left.currentIndex())
                self.right.setCurrentIndex(second)
        layout.addRow(text('Mesh to inspect'), self.left)
        layout.addRow(text('Comparison mesh'), self.right)
        self.tolerance = QtWidgets.QDoubleSpinBox(self)
        self.tolerance.setObjectName('mesh-compare-tolerance')
        self.tolerance.setDecimals(10)
        self.tolerance.setRange(1.e-6 / self.factor, 1.e6 / self.factor)
        self.tolerance.setValue(.15 / self.factor)
        self.tolerance.setSuffix(' ' + units)
        layout.addRow(text('Allowed surface deviation'), self.tolerance)
        explain = QtWidgets.QLabel(text('Compare actual triangles in both directions. The original meshes are not changed.'))
        explain.setWordWrap(True)
        layout.addRow(explain)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.compare = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.compare.setText(text('Compare'))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)
        self.left.currentIndexChanged.connect(self.refresh)
        self.right.currentIndexChanged.connect(self.refresh)
        self.refresh()

    def refresh(self):
        self.compare.setEnabled(self.left.currentData() != self.right.currentData())

    def options(self):
        return (self.sources[self.left.currentData()], self.sources[self.right.currentData()],
                min(1.e6, max(1.e-6, self.tolerance.value() * self.factor)))


class MeshCompareReport(QtWidgets.QDialog):
    def __init__(self, owner, left, right, report, render, save, text):
        super().__init__(owner.window)
        self.setWindowTitle(text('Mesh Surface Comparison'))
        self.setObjectName('meshCompareReport')
        self.setProperty('anchorUnderCube', True)
        self.report, self.render, self.save, self.text = report, render, save, text
        self.factor = LENGTH_UNITS[owner.action_manager.document_units]
        self.units = owner.action_manager.document_units
        layout = QtWidgets.QFormLayout(self)
        verdict = {
            'within': 'Both mesh surfaces are within the requested tolerance.',
            'outside': 'At least one measured point exceeds the requested tolerance.',
            'unresolved': 'The current interval overlaps the tolerance; no definitive result was proved.',
        }
        layout.addRow(self._label(text(verdict[report.status])))
        for title, proof in ((text('First mesh to second'), report.forward),
                             (text('Second mesh to first'), report.reverse)):
            interval = text('{lower:.6g} to {upper:.6g} {unit}').format(
                lower=proof.lower_mm / self.factor, upper=proof.upper_mm / self.factor, unit=self.units)
            layout.addRow(title, self._label(interval))
        self.scope = QtWidgets.QComboBox(self)
        self.scope.setObjectName('mesh-compare-heatmap-direction')
        self.scope.addItem(left.mesh.name, 0)
        self.scope.addItem(right.mesh.name, 1)
        layout.addRow(text('Distance heat map'), self.scope)
        row = self.details = QtWidgets.QLabel(self)
        row.setTextFormat(QtCore.Qt.PlainText)
        row.setWordWrap(True)
        layout.addRow(row)
        layout.addRow(self._label(text('Colors show sampled distances, not proven maxima on individual triangles.')))
        layout.addRow(self._label(text('Blue is zero. Red is twice the requested tolerance or higher.')))
        self.status = QtWidgets.QLabel(self)
        self.status.setTextFormat(QtCore.Qt.PlainText)
        self.status.setWordWrap(True)
        layout.addRow(self.status)
        group = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        export = group.addButton(text('Save Comparison CSV…'), QtWidgets.QDialogButtonBox.ActionRole)
        export.setAutoDefault(False)
        export.clicked.connect(self.export)
        group.rejected.connect(self.reject)
        layout.addRow(group)
        self.scope.currentIndexChanged.connect(self.refresh)
        self._exporting = False

    @staticmethod
    def _label(value):
        row = QtWidgets.QLabel(value)
        row.setTextFormat(QtCore.Qt.PlainText)
        row.setWordWrap(True)
        return row

    def refresh(self):
        reverse = self.scope.currentData() == 1
        direction = self.report.reverse if reverse else self.report.forward
        detail = self.text('Largest sampled distance: {value:.6g} {unit} · triangles {first} → {second}').format(
            value=direction.witness.measured_mm / self.factor, unit=self.units,
            first=direction.witness.source_face + 1, second=direction.witness.target_face + 1)
        self.details.setText(detail)
        try:
            self.render(reverse)
        except (ValueError, RuntimeError) as exc:
            self.status.setText(self.text(str(exc)))

    def export(self):
        if self._exporting:
            return
        self._exporting = True
        try:
            if output := self.save():
                self.status.setText(self.text('Saved mesh comparison: {name}').format(name=output.name))
        except (OSError, RuntimeError, ValueError) as exc:
            self.status.setText(self.text(str(exc)))
        finally:
            self._exporting = False


class _HeatMapPreview:
    def __init__(self, plotter, current):
        self.plotter, self.current = plotter, current
        self.mark = uuid4().hex
        self.actors = []

    def clear(self, render=True):
        if getattr(self.plotter, '_closed', False):
            self.actors.clear()
            return
        for key, actor in self.actors:
            if self.plotter.renderer.actors.get(key) is actor:
                self.plotter.remove_actor(actor, reset_camera=False, render=False)
        self.actors.clear()
        if render:
            self.plotter.render()

    def _add(self, dataset, tag, **options):
        key = f'mesh-comparison-{self.mark}-{tag}'
        actor = self.plotter.add_mesh(dataset, name=key, pickable=False, reset_camera=False,
                                      render=False, show_scalar_bar=False, **options)
        self.actors.append((key, actor))
        actor.SetUseBounds(False)
        return actor

    def show(self, source, proof, tolerance):
        self.clear(render=False)
        if not self.current():
            raise ValueError('The compared meshes or their placement changed.')
        geometry = source.mesh.geometry
        cells = np.empty((geometry.triangle_count, 4), dtype=np.int64)
        cells[:, 0], cells[:, 1:] = 3, geometry.faces
        heat = pv.PolyData(geometry.points.copy(), cells)
        heat.cell_data['Sampled distance'] = np.asarray(proof.face_samples)
        actor = self._add(heat, 'heat', scalars='Sampled distance', cmap=_PALETTE,
                          clim=(0., 2. * tolerance), preference='cell', opacity=.80, lighting=False)
        apply_mesh_actor_matrix(actor, source.matrix)

        witness = proof.witness
        a, b = witness.source_position, witness.target_position
        if a != b:
            self._add(pv.Line(a, b), 'distance', color='#ffce62', line_width=3., lighting=False)
        self._add(pv.PolyData(np.asarray([a, b])), 'markers', color='#ffce62', point_size=10.,
                  style='points', render_points_as_spheres=True, lighting=False)
        self.plotter.render()


def run_mesh_comparison(commands):
    owner = commands.owner
    if not owner._direct_model_allowed():
        return False
    scene, manager, plotter = owner.mesh_scene, owner.action_manager, owner.plotter
    doc = getattr(getattr(owner, 'documents', None), 'current', None)
    units = manager.document_units
    sources = comparable_mesh_sources(scene)
    text = commands.text
    if len(sources) < 2:
        owner.report_status(text('Show two mesh bodies with up to 8,000 triangles each.'))
        return False

    def current():
        return (owner.mesh_scene is scene and owner.action_manager is manager and owner.plotter is plotter
                and getattr(getattr(owner, 'documents', None), 'current', None) is doc and manager.document_units == units
                and left.corresponds(scene.selection_source(left.mesh.identity))
                and right.corresponds(scene.selection_source(right.mesh.identity)))

    preview = _HeatMapPreview(plotter, current)
    try:
        options = MeshCompareOptions(owner, sources, commands.selected_ids(), units, text)
        try:
            if owner.exec_viewport_tool(options) != QtWidgets.QDialog.Accepted:
                return False
            left, right, tolerance = options.options()
        finally:
            options.deleteLater()
        if not current() or not owner._direct_model_allowed() or left.mesh.identity == right.mesh.identity:
            raise ValueError('The compared meshes or their placement changed.')
        _, first = commands.world_edit_source(scene, left.mesh)
        _, second = commands.world_edit_source(scene, right.mesh)
        proof = commands.run_mesh_task(_TITLE, 'Measuring both mesh surfaces…',
                                       lambda stopped: compare_mesh_surfaces(first, second, tolerance, cancelled=stopped))
        if proof is None:
            return False
        if not current():
            raise ValueError('The compared meshes or their placement changed.')

        def write():
            if not current():
                raise ValueError('The compared meshes or their placement changed.')
            filename, _ = QtWidgets.QFileDialog.getSaveFileName(
                owner.window, text('Save Comparison CSV…'), 'mesh-comparison.csv', text('CSV (*.csv)'),
                options=QtWidgets.QFileDialog.Option.DontConfirmOverwrite)
            if not filename:
                return None
            path = mesh_comparison_csv_path(filename)
            checked = review_export_targets(owner, (path,), identity='meshCompareOverwriteReview',
                                            title='Replace export file?', prompt='Replace the existing comparison CSV?',
                                            translate=text)
            if checked is None:
                return None

            def before_replace():
                if not current():
                    raise ValueError('The compared meshes or their placement changed.')
                checked()

            return save_mesh_comparison_csv(path, proof, first, second, before_replace=before_replace)

        dialog = MeshCompareReport(owner, left, right, proof, lambda reverse: preview.show(
            right if reverse else left, proof.reverse if reverse else proof.forward, tolerance), write, text)
        try:
            dialog.refresh()
            owner.exec_viewport_tool(dialog)
        finally:
            dialog.deleteLater()
    except (ValueError, RuntimeError) as exc:
        owner.report_status(text(str(exc)))
        return False
    finally:
        preview.clear()
    return True
