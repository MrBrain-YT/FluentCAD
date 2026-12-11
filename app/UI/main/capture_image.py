"""Export the rendered CAD canvas, not the application's chrome."""
from pathlib import Path

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets


MAX_CAPTURE_PIXELS = 32_000_000


def capture_canvas(plotter, path, *, scale=1, transparent=False):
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
    if not image.save(output, 'PNG'):
        output.cancelWriting()
        raise OSError('Could not encode the canvas as PNG.')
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
    if not owner.plotter.isVisible():
        owner.report_status('Open a design to capture the model view.')
        return
    dialog = CaptureImageDialog(owner)
    accepted = dialog.exec() == QtWidgets.QDialog.Accepted
    scale, transparent = dialog.scale.currentData(), dialog.transparent.isChecked()
    dialog.deleteLater()
    if not accepted:
        return
    chooser = QtWidgets.QFileDialog(owner.window, 'Save model image', 'FluentCAD.png', 'PNG image (*.png)')
    chooser.setAcceptMode(QtWidgets.QFileDialog.AcceptMode.AcceptSave)
    chooser.setDefaultSuffix('png')
    accepted = chooser.exec() == QtWidgets.QDialog.Accepted
    paths = chooser.selectedFiles() if accepted else ()
    chooser.deleteLater()
    if not paths:
        return
    path = Path(paths[0])
    try:
        capture_canvas(owner.plotter, path, scale=scale, transparent=transparent)
    except (OSError, RuntimeError, ValueError) as exc:
        QtWidgets.QMessageBox.warning(owner.window, 'Capture Image', str(exc))
    else:
        owner.report_status(f'Image saved: {path.name}')
