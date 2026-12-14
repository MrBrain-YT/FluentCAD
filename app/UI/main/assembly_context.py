"""Review a source-local context point before writing the explicitly selected file."""

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.external_edit_in_place import _require_source_closed
from UI.model.assembly_context import begin_context, eligible_assembly_points
from UI.model.document_units import LENGTH_UNITS
from UI.model.external_edit_in_place import save_reviewed_source


class AssemblyPointContextDialog(QtWidgets.QDialog):
    def __init__(self, owner, session, points, tr):
        super().__init__(owner.window)
        self.setObjectName('assemblyPointContextReview')
        self.setWindowTitle(tr('Refresh Assembly Context' if session.existing else 'Create Assembly Context Point'))
        self.session, self.points, self.tr = session, points, tr
        self.plotter = owner.action_manager.plotter
        self.marker = 'assembly-context-reviewed-point'
        self.showing_marker = False
        self.candidate = None
        layout = QtWidgets.QVBoxLayout(self)
        self._note(layout, tr('Save changes to this source file: {path}').format(path=str(session.path)))
        self.pick = QtWidgets.QComboBox(self)
        self.pick.setObjectName('assemblyPointContextAnchor')
        for identity, (label, xyz) in points.items():
            self.pick.addItem(f'{label} ({", ".join(f"{n:.6g}" for n in xyz)} mm)', identity)
        layout.addWidget(self.pick)
        self.details = self._note(layout, '')
        self._note(layout, tr('Assembly Undo restores the pinned revision, not the saved source file.'))
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel)
        self.save = buttons.button(QtWidgets.QDialogButtonBox.Save)
        self.save.setText(tr('Save Source and Update Assembly'))
        self.save.setAutoDefault(False)
        buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.pick.currentIndexChanged.connect(self.stage)
        self.stage()

    def _note(self, layout, text):
        label = QtWidgets.QLabel(text, self)
        label.setTextFormat(QtCore.Qt.PlainText)
        label.setWordWrap(True)
        layout.addWidget(label)
        return label

    def stage(self):
        self.clear_marker()
        self.candidate = None
        self.save.setEnabled(False)
        try:
            anchor = self.pick.currentData()
            candidate = self.session.stage(anchor)
            if candidate is None:
                self.details.setText(self.tr('The assembly context point is already up to date.'))
                return
            world = self.points[anchor][1]
            self.showing_marker = True
            self.plotter.add_mesh(pv.PolyData(np.asarray([world], dtype=float)), name=self.marker,
                                  color='#ffcc55', point_size=15, render_points_as_spheres=True,
                                  reset_camera=False, pickable=False, render=False)
            self.plotter.render()
            factor = LENGTH_UNITS[self.session.units]
            local = ", ".join(f'{x / factor:.8g}' for x in candidate.local_point)
            self.details.setText(self.tr('Point in source coordinates: {point} {units}').format(
                point=local, units=self.session.units))
            self.candidate = candidate
            self.save.setEnabled(True)
        except (OSError, RuntimeError, ValueError) as exc:
            self.clear_marker()
            self.details.setText(self.tr(str(exc)))

    def clear_marker(self):
        if self.showing_marker:
            self.showing_marker = False
            self.plotter.remove_actor(self.marker, render=False)
            self.plotter.render()


def review_assembly_context(owner, saved, context, prior, *, refresh):
    from UI.main.external_component_commands import _current_path, _pick_source, _translate, _unchanged

    tr = _translate(owner)
    parent = context[1]
    points = eligible_assembly_points(parent, saved.id)
    if not points:
        raise ValueError('Create a root construction point before inserting the external component.')
    picked = _pick_source(owner, 'Choose the Exact Pinned Source for Assembly Context')
    if not picked:
        return False
    if not _unchanged(owner, context, prior):
        raise ValueError('The assembly changed. Open the external component command again.')
    session = begin_context(parent, saved.id, picked, _current_path(owner), refresh=refresh)
    _require_source_closed(owner, session.path)
    if session.existing is not None:
        anchor = session.existing.parameters['anchor']
        if anchor not in points:
            raise ValueError('The original assembly reference point is missing or unsupported.')
        points = {anchor: points[anchor]}
    dialog = AssemblyPointContextDialog(owner, session, points, tr)
    try:
        if dialog.exec() != QtWidgets.QDialog.Accepted or dialog.candidate is None:
            return False
        candidate = dialog.candidate
    finally:
        dialog.clear_marker()
        dialog.deleteLater()
    if not _unchanged(owner, context, prior):
        raise ValueError('The assembly changed. Open the external component command again.')
    _require_source_closed(owner, session.path)
    save_reviewed_source(session, candidate)
    manager = owner.action_manager
    try:
        manager.install_parametric_graph(candidate.graph, preserve_camera=True)
        if manager.parametric_graph is not candidate.graph or manager.current_part is not candidate.graph.latest_solid:
            raise RuntimeError('The assembly did not install the staged revision.')
    except Exception:
        owner.report_status(tr('The source was saved, but the assembly update did not finish. '
                               'Review the assembly and use Update from File if it still shows the old revision.'))
        return False
    owner.report_status(tr('Saved the assembly context point and updated the pinned source revision.'))
    return True
