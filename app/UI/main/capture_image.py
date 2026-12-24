"""Review and save the rendered CAD canvas, not the application's chrome."""

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.export_overwrite_review import review_export_targets
from UI.main.panel_inputs import run_viewport_tool, viewport_notice


MAX_CAPTURE_PIXELS = 32_000_000


@dataclass(frozen=True)
class CapturedCanvas:
    image: QtGui.QImage = field(repr=False)
    png: bytes = field(repr=False)
    scale: int
    transparent: bool


def _capture_backgrounds(render_window, transparent):
    if not transparent:
        return ()
    renderers = render_window.GetRenderers()
    backgrounds = []
    for index in range(renderers.GetNumberOfItems()):
        renderer = renderers.GetItemAsObject(index)
        if renderer.GetLayer() == 0:
            backgrounds.append((renderer, renderer.GetBackgroundAlpha(), renderer.GetGradientBackground(),
                                renderer.GetTexturedBackground()))
    return tuple(backgrounds)


def prepare_canvas_capture(plotter, *, scale=1, transparent=False):
    """Render one independent image without changing model, camera or window size."""
    if type(scale) is not int or scale not in (1, 2, 3):
        raise ValueError('Choose a supported resolution.')
    width, height = plotter.ren_win.GetSize()
    if not width or not height or width * height * scale**2 > MAX_CAPTURE_PIXELS:
        raise ValueError('The canvas is too large for this resolution.')
    previous_background = plotter.image_transparent_background
    previous_image = plotter.last_image
    backgrounds = _capture_backgrounds(plotter.ren_win, transparent)
    try:
        for renderer, *_ in backgrounds:
            # Gradient or textured clears make even empty pixels opaque.
            # Do not touch overlay renderers, actors or the camera.
            renderer.SetBackgroundAlpha(0.)
            renderer.GradientBackgroundOff()
            renderer.TexturedBackgroundOff()
        # Flush outstanding camera/scene changes before reading the framebuffer.
        plotter.render()
        frame = np.ascontiguousarray(
            plotter.screenshot(return_img=True, scale=scale, transparent_background=transparent))
    finally:
        for renderer, alpha, gradient, textured in backgrounds:
            renderer.SetBackgroundAlpha(alpha)
            renderer.SetGradientBackground(gradient)
            renderer.SetTexturedBackground(textured)
        plotter.image_transparent_background = previous_background
        plotter.last_image = previous_image
        if any(alpha or gradient or textured for _, alpha, gradient, textured in backgrounds):
            plotter.render()
    channels = 4 if transparent else 3
    if (frame.dtype != np.uint8 or frame.ndim != 3 or frame.shape[2] != channels
            or frame.shape[:2] != (height * scale, width * scale)):
        raise ValueError('The renderer did not return the requested canvas resolution and background.')
    image_format = QtGui.QImage.Format_RGBA8888 if transparent else QtGui.QImage.Format_RGB888
    image = QtGui.QImage(frame.data, frame.shape[1], frame.shape[0], frame.strides[0], image_format).copy()
    output = QtCore.QBuffer()
    if not output.open(QtCore.QIODevice.WriteOnly) or not image.save(output, 'PNG'):
        raise OSError('Could not encode the canvas as PNG.')
    return CapturedCanvas(image, bytes(output.data()), scale, transparent)


def save_canvas_capture(path, captured, *, before_commit=None):
    if not isinstance(captured, CapturedCanvas) or not captured.png:
        raise ValueError('Preview the canvas before saving an image.')
    output = QtCore.QSaveFile(str(path))
    if not output.open(QtCore.QIODevice.WriteOnly):
        raise OSError(output.errorString())
    try:
        if output.write(captured.png) != len(captured.png):
            raise OSError(output.errorString())
        if before_commit is not None:
            before_commit()
        if not output.commit():
            raise OSError(output.errorString())
    except BaseException:
        if output.isOpen():
            output.cancelWriting()
        raise


def capture_canvas(plotter, path, *, scale=1, transparent=False):
    save_canvas_capture(path, prepare_canvas_capture(plotter, scale=scale, transparent=transparent))


class CanvasCapturePreview(QtWidgets.QWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName('captureImagePreview')
        self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        self.setMinimumSize(40, 150)
        self.setMaximumHeight(240)
        self.frame = None

    def show_frame(self, frame):
        self.frame = frame
        self.setVisible(frame is not None)
        self.update()

    def paintEvent(self, _event):
        if self.frame is None:
            return
        image = self.frame.image
        available = self.contentsRect().adjusted(3, 3, -3, -3)
        if available.isEmpty():
            return
        size = image.size().scaled(available.size(), QtCore.Qt.KeepAspectRatio)
        bounds = QtCore.QRect(QtCore.QPoint(), size)
        bounds.moveCenter(available.center())
        painter = QtGui.QPainter(self)
        try:
            if self.frame.transparent:
                painter.fillRect(bounds, QtGui.QColor('#dddddd'))
                painter.setClipRect(bounds)
                for y in range(bounds.top(), bounds.bottom() + 1, 8):
                    for x in range(bounds.left(), bounds.right() + 1, 8):
                        if ((x - bounds.left()) // 8 + (y - bounds.top()) // 8) % 2:
                            painter.fillRect(x, y, 8, 8, QtGui.QColor('#9a9a9a'))
            painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
            painter.drawImage(bounds, image)
        finally:
            painter.end()


class CaptureImageDialog(QtWidgets.QDialog):
    def __init__(self, owner, *, verify=lambda: None):
        super().__init__(owner.window)
        self.setObjectName('captureModelImage')
        self.setProperty('anchorUnderCube', True)
        self.plotter, self.verify = owner.plotter, verify
        self.translate = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
        self.setWindowTitle(self.translate('Capture Image'))
        self.frame = None
        form = QtWidgets.QFormLayout(self)
        self.scale = QtWidgets.QComboBox()
        self.scale.setObjectName('captureImageResolution')
        self.transparent = QtWidgets.QCheckBox(self.translate('Transparent background'))
        self.transparent.setObjectName('captureImageTransparency')
        self._refresh_resolutions()
        form.addRow(self.translate('Resolution'), self.scale)
        form.addRow(self.transparent)
        self.preview_button = QtWidgets.QPushButton(self.translate('Preview current view'))
        self.preview_button.setObjectName('captureImageRefresh')
        form.addRow(self.preview_button)
        self.summary = QtWidgets.QLabel()
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(QtCore.Qt.PlainText)
        form.addRow(self.summary)
        self.paper = CanvasCapturePreview()
        form.addRow(self.paper)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        form.addRow(self.buttons)
        self.preview_button.clicked.connect(self._capture)
        self.scale.currentIndexChanged.connect(self._invalidate)
        self.transparent.toggled.connect(self._invalidate)
        self._invalidate()

    def _refresh_resolutions(self):
        chosen = self.scale.currentData()
        width, height = self.plotter.ren_win.GetSize()
        with QtCore.QSignalBlocker(self.scale):
            self.scale.clear()
            for scale in (1, 2, 3):
                if width and height and width * height * scale**2 <= MAX_CAPTURE_PIXELS:
                    self.scale.addItem(f'{width * scale} × {height * scale} px', scale)
            index = self.scale.findData(chosen)
            if index >= 0:
                self.scale.setCurrentIndex(index)
        return chosen is None or self.scale.currentData() == chosen

    def _invalidate(self, *_):
        self.frame = None
        self.paper.show_frame(None)
        self.summary.setText(self.translate('Preview the current view before saving.'))
        self.buttons.button(QtWidgets.QDialogButtonBox.Save).setEnabled(False)
        self.preview_button.setEnabled(bool(self.scale.count()))

    def _capture(self):
        self._invalidate()
        if not self._refresh_resolutions() or self.scale.currentData() is None:
            self.summary.setText(self.translate('The canvas size changed. Choose a resolution and preview again.'))
            self.preview_button.setEnabled(bool(self.scale.count()))
            return
        try:
            self.verify()
            frame = prepare_canvas_capture(self.plotter, scale=self.scale.currentData(),
                                           transparent=self.transparent.isChecked())
            self.verify()
        except (ValueError, RuntimeError, OSError) as exc:
            self.summary.setText(self.translate(str(exc)))
            return
        self.frame = frame
        label = self.translate('Reviewed image: {width} × {height} px. This frame will be saved as shown.')
        self.summary.setText(label.format(width=frame.image.width(), height=frame.image.height()))
        self.paper.show_frame(frame)
        self.buttons.button(QtWidgets.QDialogButtonBox.Save).setEnabled(True)

    def accept(self):
        if self.frame is not None:
            super().accept()


def capture_image_command(owner):
    plotter = owner.plotter
    tr = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    if not plotter.isVisible():
        owner.report_status(tr('Open a design to capture the model view.'))
        return False

    manager = getattr(owner, 'action_manager', None)
    part = getattr(manager, 'current_part', None)
    graph = getattr(manager, 'parametric_graph', None)
    document = getattr(getattr(owner, 'documents', None), 'current', None)

    def verify():
        if (owner.plotter is not plotter or getattr(owner, 'action_manager', None) is not manager
                or getattr(manager, 'current_part', None) is not part
                or getattr(manager, 'parametric_graph', None) is not graph
                or getattr(getattr(owner, 'documents', None), 'current', None) is not document):
            raise ValueError('The design changed. Reopen Capture Image to review the current view.')

    dialog = CaptureImageDialog(owner, verify=verify)
    try:
        if run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted or dialog.frame is None:
            return False
        frame = dialog.frame
        verify()
        path, _ = QtWidgets.QFileDialog.getSaveFileName(owner.window, tr('Save model image'), 'FluentCAD.png',
            tr('PNG image (*.png)'), options=QtWidgets.QFileDialog.DontConfirmOverwrite)
        if not path:
            return False
        path = Path(path).absolute()
        if path.suffix.casefold() != '.png':
            path = path.with_suffix('.png')
        verify()
        unchanged = review_export_targets(owner, (path,), identity='captureImageOverwriteReview',
                                          title='Replace canvas image?', prompt='Replace the selected PNG image?',
                                          translate=tr)
        if unchanged is None:
            return False

        def before_commit():
            verify()
            unchanged()

        before_commit()
        save_canvas_capture(path, frame, before_commit=before_commit)
        owner.report_status(tr('Image saved: {name}').format(name=path.name))
        return True
    except (OSError, RuntimeError, ValueError) as exc:
        viewport_notice(owner, 'Capture Image', str(exc), warning=True)
        return False
    finally:
        dialog.deleteLater()
