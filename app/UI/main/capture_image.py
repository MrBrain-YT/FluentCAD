"""Export the rendered CAD canvas, not the application's chrome."""
from pathlib import Path

from UI.main.export_overwrite_review import review_export_targets
from UI.main.panel_inputs import run_viewport_tool

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets


MAX_CAPTURE_PIXELS = 32_000_000


def capture_canvas(plotter, path, *, scale=1, transparent=False, before_replace=None):
    """Write a PNG without changing the model, camera, or live window size."""
    if type(scale) is not int or scale not in (1, 2, 3):
        raise ValueError('Choose a supported resolution.')
    width, height = plotter.ren_win.GetSize()
    if not width or not height or width * height * scale**2 > MAX_CAPTURE_PIXELS:
        raise ValueError('The canvas is too large for this resolution.')
    previous_background = plotter.image_transparent_background
    previous_image = plotter.last_image
    try:
        # Flush outstanding camera/scene changes before reading the framebuffer.
        plotter.render()
        frame = np.ascontiguousarray(
            plotter.screenshot(return_img=True, scale=scale, transparent_background=transparent))
    finally:
        plotter.image_transparent_background = previous_background
        plotter.last_image = previous_image
    image_format = QtGui.QImage.Format_RGBA8888 if transparent else QtGui.QImage.Format_RGB888
    image = QtGui.QImage(frame.data, frame.shape[1], frame.shape[0], frame.strides[0], image_format)
    output = QtCore.QSaveFile(str(path))
    if not output.open(QtCore.QIODevice.WriteOnly):
        raise OSError(output.errorString())
    try:
        if not image.save(output, 'PNG'):
            raise OSError('Could not encode the canvas as PNG.')
        if before_replace is not None:
            before_replace()
    except (OSError, RuntimeError, ValueError):
        output.cancelWriting()
        raise
    if not output.commit():
        raise OSError(output.errorString())


class CaptureImageDialog(QtWidgets.QDialog):
    def __init__(self, owner):
        super().__init__(owner.window)
        translate = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
        self.setWindowTitle(translate('Capture Image'))
        form = QtWidgets.QFormLayout(self)
        self.scale = QtWidgets.QComboBox()
        self.transparent = QtWidgets.QCheckBox(translate('Transparent background'))
        width, height = owner.plotter.ren_win.GetSize()
        for scale in (1, 2, 3):
            if width * height * scale**2 <= MAX_CAPTURE_PIXELS:
                self.scale.addItem(f'{width * scale} × {height * scale} px', scale)
        form.addRow(translate('Resolution'), self.scale)
        form.addRow(self.transparent)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel)
        buttons.button(QtWidgets.QDialogButtonBox.Save).setEnabled(bool(self.scale.count()))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)


def capture_image_command(owner):
    tr = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    plotter = owner.plotter
    if not plotter.isVisible():
        owner.report_status(tr('Open a design to capture the model view.'))
        return False

    def pin():
        manager = getattr(owner, 'action_manager', None)
        return (getattr(getattr(owner, 'documents', None), 'current', None),
                manager, getattr(manager, 'current_part', None), getattr(manager, 'parametric_graph', None))

    expected = pin()
    def verify():
        if owner.plotter is not plotter or not plotter.isVisible() or any(
                before is not after for before, after in zip(expected, pin(), strict=True)):
            raise ValueError('The model changed. Reopen Capture Image.')

    panel = CaptureImageDialog(owner)
    try:
        if run_viewport_tool(owner, panel) != QtWidgets.QDialog.Accepted:
            return False
        scale, transparent = panel.scale.currentData(), panel.transparent.isChecked()
    finally:
        panel.deleteLater()
    chooser = QtWidgets.QFileDialog(owner.window, tr('Save model image'), 'FluentCAD.png', tr('PNG image (*.png)'))
    chooser.setAcceptMode(QtWidgets.QFileDialog.AcceptMode.AcceptSave)
    chooser.setDefaultSuffix('png')
    chooser.setOption(QtWidgets.QFileDialog.Option.DontConfirmOverwrite)
    try:
        paths = chooser.selectedFiles() if chooser.exec() == QtWidgets.QDialog.Accepted else ()
    finally:
        chooser.deleteLater()
    if not paths:
        return False
    try:
        verify()
        path = Path(paths[0]).absolute()
        if not path.suffix:
            path = path.with_suffix('.png')
        if path.suffix.casefold() != '.png':
            raise ValueError('Choose a .png filename for the captured image.')
        recheck = review_export_targets(owner, (path,), identity='capturePngOverwriteReview',
                                        title='Save model image', prompt='Replace the existing PNG image?', translate=tr)
        if recheck is None:
            return False
        def before_replace():
            verify()
            recheck()
        before_replace()
        capture_canvas(plotter, path, scale=scale, transparent=transparent, before_replace=before_replace)
    except (OSError, RuntimeError, ValueError) as exc:
        owner.report_status(tr('Could not save model image: {error}').format(error=tr(str(exc))))
        return False
    owner.report_status(tr('Image saved: {name}').format(name=path.name))
    return True
