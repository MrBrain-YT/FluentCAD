"""Under-ViewCube review for generating independent toroidal sectors."""

from PySide6 import QtCore, QtWidgets

from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.surface_body import SurfaceBody
from UI.model.toroidal_subdivision import MAX_SECTORS_PER_DIRECTION, subdivide_toroidal_surface
from UI.model.toroidal_surface_tools import toroidal_trim


_TONES = ('#f8b968', '#6be2db', '#ad91ed', '#eb8bad', '#b9d77a', '#76afe8')
_PREVIEW = 'toroidal-sector-tile-'


class ToroidalSubdivisionDialog(QtWidgets.QDialog):
    def __init__(self, build, preview, source, parent=None, *, translate=str):
        super().__init__(parent)
        self.setObjectName('toroidalSubdivisionDialog')
        self.setWindowTitle(translate('Divide Toroidal Surface'))
        self.setProperty('anchorUnderCube', True)
        self.build, self.preview, self.text = build, preview, translate
        self.candidate = None
        form = QtWidgets.QFormLayout(self)
        label = QtWidgets.QLabel(source)
        label.setTextFormat(QtCore.Qt.PlainText)
        form.addRow(translate('Source'), label)
        self.ring, self.tube = QtWidgets.QSpinBox(), QtWidgets.QSpinBox()
        for field, default, key, text in ((self.ring, 3, 'ring', 'Sectors around ring'),
                                          (self.tube, 2, 'tube', 'Sectors around tube')):
            field.setRange(1, MAX_SECTORS_PER_DIRECTION)
            field.setObjectName('toroidalSubdivision' + key.title())
            field.setValue(default)
            field.setKeyboardTracking(False)
            field.valueChanged.connect(self.invalidate)
            form.addRow(translate(text), field)
        note = QtWidgets.QLabel(translate(
            'The sectors cover the original face exactly. Each remains editable, and one Undo removes all of them.'))
        note.setWordWrap(True)
        form.addRow(note)
        self.status = QtWidgets.QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(QtCore.Qt.PlainText)
        form.addRow(self.status)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.review = self.buttons.addButton(translate('Preview'), QtWidgets.QDialogButtonBox.ActionRole)
        self.review.setAutoDefault(False)
        self.review.clicked.connect(self.update_preview)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        form.addRow(self.buttons)

    def invalidate(self, *_):
        if self.candidate is not None:
            self.preview(())
        self.candidate = None
        self.status.clear()

    def update_preview(self):
        if self.candidate is not None:
            return True
        try:
            value = self.build(self.ring.value(), self.tube.value())
            self.preview(value.sectors)
            self.candidate = value
        except (ValueError, RuntimeError) as error:
            self.preview(())
            message = str(error)
            _step, separator, reason = message.partition(': ')
            localized = self.text(reason) if separator else reason
            self.status.setText(localized if separator and localized != reason else self.text(message))
            return False
        self.status.setText(self.text('{count} exact toroidal sectors ready.').format(count=len(value.sectors)))
        return True

    def accept(self):
        if self.update_preview():
            super().accept()


def open_toroidal_subdivision(owner, *, surface_id):
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    graph = manager.parametric_graph
    text = getattr(getattr(owner, 'shell_language', None), 'text', str)
    source = graph.results.get(surface_id) if graph is not None else None
    if not isinstance(source, SurfaceBody) or manager.active_component_occurrence is not None:
        owner.report_status(text('Select one toroidal surface body in the Browser.'))
        return False
    try:
        toroidal_trim(source.face)
    except (ValueError, RuntimeError) as error:
        owner.report_status(text(str(error)))
        return False
    current = owner._model_edit_baseline(manager, graph)
    plotter = owner.plotter
    preview_names = []

    def show(parts):
        for name in preview_names:
            plotter.remove_actor(name, render=False)
        preview_names.clear()
        if current():
            for i, patch in enumerate(parts):
                name = _PREVIEW + str(i)
                preview_names.append(name)
                # Opaque review pieces avoid depth-peeling dropping the
                # overlapping front and back sides of a curved sheet.
                actor = plotter.add_mesh(b123d_to_pro_mesh(patch.face), color=_TONES[i % len(_TONES)],
                                         name=name, pickable=False, opacity=1., reset_camera=False,
                                         render=False, smooth_shading=True)
                actor.UseBoundsOff()
                mapper = actor.GetMapper()
                mapper.SetResolveCoincidentTopologyToPolygonOffset()
                mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(-5., -5.)
        plotter.render()

    def build(ring, tube):
        if not current():
            raise ValueError('The model changed while editing the surface.')
        return subdivide_toroidal_surface(graph, surface_id, ring, tube,
                                          label=lambda a, b: text('Toroidal sector {ring}.{tube}').format(ring=a, tube=b))

    dialog = ToroidalSubdivisionDialog(build, show, graph.feature_name(surface_id), owner.window, translate=text)
    try:
        if owner.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None:
            return False
        if not current() or not owner._direct_model_allowed():
            owner.report_status(text('The model changed while editing the surface.'))
            return False
        show(())
        committed = dialog.candidate
        if manager.install_parametric_graph(committed.graph, allow_empty=True, preserve_camera=True) is False:
            return False
    finally:
        dialog.deleteLater()
        show(())
    owner.report_status(text('{count} toroidal sectors added; the source was kept.').format(count=len(committed.sectors)))
    return True
